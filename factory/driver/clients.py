# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The two APIs the driver speaks: GitHub REST (its own token) and the OAF public API (an API key).

Every list read here follows **every** page or raises: a list that could not be read in full is
an error, never a shorter answer, because the permission check and the claim lookup both decide
on what is *absent* from a list (a later ``unlabeled`` event, an earlier claim).
"""

from __future__ import annotations

import urllib.parse
from typing import Any

from .web import HttpError, JsonHttp, TransportError, next_link

MAX_PAGES = 100  # 100 pages of 100: past this the list is "not read in full" and the caller fails closed
TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


class IncompleteList(Exception):
    """A paged list stopped before its last page."""


class GitHub:
    def __init__(self, base_url: str, token: str, repository: str, timeout_s: float) -> None:
        self.repository = repository
        self._http = JsonHttp(base_url, f"Bearer {token}", timeout_s,
                              {"X-GitHub-Api-Version": "2022-11-28"})
        self._repo = "/repos/" + repository

    def _all(self, path: str) -> list[dict[str, Any]]:
        sep = "&" if "?" in path else "?"
        url: str | None = f"{path}{sep}per_page=100"
        items: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            resp = self._http.request("GET", url)
            if not isinstance(resp.body, list):
                raise IncompleteList(f"GET {path}: not a list")
            if not all(isinstance(i, dict) for i in resp.body):
                # A page we cannot read entirely is a partial read, never a shorter list.
                raise IncompleteList(f"GET {path}: a page holds an entry that is not an object")
            items.extend(resp.body)
            url = next_link(resp.headers)
            if url is None:
                return items
        raise IncompleteList(f"GET {path}: more than {MAX_PAGES} pages")

    def login(self) -> str:
        body = self._http.request("GET", "/user").body
        if not isinstance(body, dict) or not isinstance(body.get("login"), str):
            raise TransportError("GET /user: no login in the answer")
        return body["login"]

    def open_issues_labelled(self, label: str) -> list[dict[str, Any]]:
        return self._all(f"{self._repo}/issues?state=open&labels={urllib.parse.quote(label, safe='')}")

    def issue_events(self, number: int) -> list[dict[str, Any]]:
        return self._all(f"{self._repo}/issues/{number}/events")

    def comments(self, number: int) -> list[dict[str, Any]]:
        return self._all(f"{self._repo}/issues/{number}/comments")

    def permission(self, login: str) -> str:
        path = f"{self._repo}/collaborators/{urllib.parse.quote(login, safe='')}/permission"
        body = self._http.request("GET", path).body
        perm = body.get("permission") if isinstance(body, dict) else None
        # GitHub folds maintain into ``write`` here; the caller still accepts ``maintain`` should
        # a server spell it out. ``role_name`` is not read: a custom role's name means nothing.
        return perm if isinstance(perm, str) else "none"

    def pull_request(self, number: int) -> dict[str, Any]:
        body = self._http.request("GET", f"{self._repo}/pulls/{number}").body
        if not isinstance(body, dict):
            raise TransportError("GET pull request: not an object")
        return body

    def add_comment(self, number: int, body: str) -> int:
        resp = self._http.request("POST", f"{self._repo}/issues/{number}/comments", {"body": body})
        if not isinstance(resp.body, dict) or not isinstance(resp.body.get("id"), int):
            raise TransportError("POST comment: no id in the answer")
        return resp.body["id"]

    def edit_comment(self, comment_id: int, body: str) -> None:
        self._http.request("PATCH", f"{self._repo}/issues/comments/{comment_id}", {"body": body})

    def add_labels(self, number: int, labels: list[str]) -> None:
        self._http.request("POST", f"{self._repo}/issues/{number}/labels", {"labels": labels})

    def remove_label(self, number: int, label: str) -> None:
        try:
            self._http.request("DELETE", f"{self._repo}/issues/{number}/labels/"
                               + urllib.parse.quote(label, safe=""))
        except HttpError as exc:
            if exc.status != 404:  # already absent is the state we wanted
                raise


class Oaf:
    def __init__(self, base_url: str, api_key: str, timeout_s: float) -> None:
        self._http = JsonHttp(base_url, f"Bearer {api_key}", timeout_s)

    def current_version(self, agent_id: str) -> int | None:
        body = self._http.request("GET", f"/v1/agents/{urllib.parse.quote(agent_id, safe='')}").body
        version = body.get("current_version") if isinstance(body, dict) else None
        return version if isinstance(version, int) and not isinstance(version, bool) and version >= 1 else None

    def start_run(self, body: dict[str, Any], idempotency_key: str) -> str:
        """``startRun`` with the body exactly as given: the driver records it before the first call."""
        run = self._http.request("POST", "/v1/runs", body, {"Idempotency-Key": idempotency_key}).body
        if not isinstance(run, dict) or not isinstance(run.get("id"), str):
            raise TransportError("POST /v1/runs: no run id in the answer")
        return run["id"]

    def run(self, run_id: str) -> dict[str, Any]:
        run = self._http.request("GET", f"/v1/runs/{urllib.parse.quote(run_id, safe='')}").body
        if not isinstance(run, dict) or not isinstance(run.get("status"), str):
            raise TransportError("GET /v1/runs/<id>: no status in the answer")
        return run

    def run_status(self, run_id: str) -> str:
        return self.run(run_id)["status"]

    def run_ids(self, agent_id: str, started_after: str) -> list[str]:
        """Every run of ``agent_id`` started after the instant, all pages, or an error."""
        query = {"agent_id": agent_id, "started_after": started_after, "limit": "100"}
        ids: list[str] = []
        for _ in range(MAX_PAGES):
            page = self._http.request("GET", "/v1/runs?" + urllib.parse.urlencode(query)).body
            if not isinstance(page, dict) or not isinstance(page.get("items"), list):
                raise TransportError("GET /v1/runs: not a page")
            if not all(isinstance(i, dict) and isinstance(i.get("id"), str) for i in page["items"]):
                raise IncompleteList("GET /v1/runs: a page holds an entry without a run id")
            ids.extend(i["id"] for i in page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                return ids
            query["cursor"] = cursor
        raise IncompleteList(f"GET /v1/runs: more than {MAX_PAGES} pages")

    def events(self, run_id: str) -> list[dict[str, Any]]:
        """Every event of a run, oldest first. A ``reset`` batch restarts the collection."""
        base = f"/v1/runs/{urllib.parse.quote(run_id, safe='')}/events?limit=100"
        items: list[dict[str, Any]] = []
        after: str | None = None
        for _ in range(MAX_PAGES):
            batch = self._http.request("GET", base + (f"&after={after}" if after else "")).body
            if not isinstance(batch, dict) or not isinstance(batch.get("items"), list):
                raise TransportError("GET events: not an event batch")
            if batch.get("reset"):
                items = []
            if not all(isinstance(e, dict) for e in batch["items"]):
                raise IncompleteList(f"run {run_id}: an events page holds an entry that is not an object")
            page = batch["items"]
            if not page:
                return items
            items.extend(page)
            last = page[-1]
            after = f"{last.get('epoch')}.{last.get('seq')}"
        raise IncompleteList(f"run {run_id}: more than {MAX_PAGES} pages of events")
