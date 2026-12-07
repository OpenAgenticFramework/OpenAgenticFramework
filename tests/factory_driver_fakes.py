# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""In-process fakes for the factory driver's tests: a GitHub REST API and an OAF public API.

Both are real HTTP servers on 127.0.0.1, so the driver's own HTTP layer -- timeouts, pagination by
``Link`` header, error codes, redirects -- is what the tests exercise, not a stand-in for it.
Each keeps its state in plain Python the tests read and change directly.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


class _Server:
    """A threaded HTTP server whose handler calls ``self.handle(method, path, query, headers, body)``."""

    def __init__(self) -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:  # quiet
                pass

            def _do(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                parts = urllib.parse.urlsplit(self.path)
                query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
                with owner.lock:
                    owner.requests.append((self.command, parts.path, dict(self.headers)))
                status, payload, headers = owner.handle(self.command, parts.path, query, self.headers, body)
                data = b"" if payload is None else json.dumps(payload).encode()
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the client timed out first; the work above is done all the same

            do_GET = do_POST = do_PATCH = do_DELETE = _do

        self.lock = threading.RLock()
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def handle(self, method, path, query, headers, body):  # pragma: no cover - overridden
        raise NotImplementedError


def _error(status: int, code: str) -> tuple[int, dict, dict]:
    return status, {"error": {"code": code, "message": code, "message_key": code, "details": {},
                              "request_id": "req"}}, {}


class FakeGitHub(_Server):
    """Issues, labels, issue events, comments, collaborator permissions and pull requests."""

    def __init__(self, repository: str, token: str, driver_login: str = "factory-bot",
                 page_size: int = 2) -> None:
        self.repository, self.token, self.driver_login = repository, token, driver_login
        self.page_size = page_size
        self.issues: dict[int, dict[str, Any]] = {}
        self.events: dict[int, list[dict[str, Any]]] = {}
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.permissions: dict[str, str] = {}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.fail: Callable[[str, str, dict], int | None] = lambda method, path, query: None
        self.redirect_to: str | None = None
        self.junk_on: str | None = None  # a path suffix whose page 2 carries a non-object entry
        self.on_comment: Callable[[int, str], None] | None = None  # runs after the driver comments
        self._ids = itertools.count(1000)
        super().__init__()

    # ------------------------------------------------------------ test helpers

    def add_issue(self, number: int, title: str = "Add a greeting", body: str = "Please add HELLO.md.",
                  pull_request: bool = False) -> None:
        issue = {"number": number, "title": title, "body": body, "state": "open", "labels": [],
                 "html_url": f"https://github.com/{self.repository}/issues/{number}"}
        if pull_request:
            issue["pull_request"] = {"url": f"https://api.github.com/repos/{self.repository}/pulls/{number}"}
        self.issues[number] = issue
        self.events.setdefault(number, [])
        self.comments.setdefault(number, [])

    def label(self, number: int, name: str, actor: str | None) -> int:
        with self.lock:
            if name not in self.issues[number]["labels"]:
                self.issues[number]["labels"].append(name)
            return self._event(number, "labeled", name, actor)

    def unlabel(self, number: int, name: str, actor: str | None) -> int:
        with self.lock:
            if name in self.issues[number]["labels"]:
                self.issues[number]["labels"].remove(name)
            return self._event(number, "unlabeled", name, actor)

    def comment(self, number: int, login: str, body: str) -> int:
        with self.lock:
            cid = next(self._ids)
            self.comments[number].append({"id": cid, "user": {"login": login}, "body": body})
            return cid

    def labels(self, number: int) -> set[str]:
        return set(self.issues[number]["labels"])

    def own_comments(self, number: int) -> list[str]:
        return [c["body"] for c in self.comments[number] if c["user"]["login"] == self.driver_login]

    def open_pull(self, number: int, head_ref: str, repo: str | None = None) -> None:
        full = repo or self.repository
        self.pulls[number] = {"number": number, "state": "open",
                              "head": {"ref": head_ref, "repo": {"full_name": full}},
                              "base": {"ref": "main", "repo": {"full_name": self.repository}}}

    def _event(self, number: int, kind: str, name: str, actor: str | None) -> int:
        eid = next(self._ids)
        self.events[number].append({"id": eid, "event": kind, "label": {"name": name},
                                    "actor": None if actor is None else {"login": actor}})
        return eid

    # ------------------------------------------------------------ the API

    def _page(self, path: str, query: dict, items: list) -> tuple[int, list, dict]:
        page = int(query.get("page", 1))
        size = min(int(query.get("per_page", 30)), self.page_size)
        chunk = items[(page - 1) * size: page * size]
        if self.junk_on and path.endswith(self.junk_on) and page == 2:
            chunk = chunk + ["not an object"]  # a malformed entry in the middle of a list
        headers = {}
        if page * size < len(items):
            q = dict(query, page=str(page + 1))
            headers["Link"] = f'<{self.url}{path}?{urllib.parse.urlencode(q)}>; rel="next"'
        return 200, chunk, headers

    def handle(self, method, path, query, headers, body):
        if headers.get("Authorization") != f"Bearer {self.token}":
            return _error(401, "bad credentials")
        failed = self.fail(method, path, query)
        if failed:
            return _error(failed, "planted failure")
        if self.redirect_to:
            return 302, None, {"Location": self.redirect_to + path}
        repo = f"/repos/{self.repository}"
        with self.lock:
            if (method, path) == ("GET", "/user"):
                return 200, {"login": self.driver_login}, {}
            if (method, path) == ("GET", f"{repo}/issues"):
                wanted = query.get("labels")
                items = [i for n, i in sorted(self.issues.items())
                         if i["state"] == "open" and wanted in i["labels"]]
                shown = [dict(i, labels=[{"name": n} for n in i["labels"]]) for i in items]
                return self._page(path, query, shown)
            parts = path[len(repo):].strip("/").split("/") if path.startswith(repo + "/") else []
            if len(parts) >= 3 and parts[0] == "issues" and parts[1].isdigit():
                number = int(parts[1])
                if number not in self.issues:
                    return _error(404, "not found")
                if parts[2] == "events" and method == "GET":
                    return self._page(path, query, list(self.events[number]))
                if parts[2] == "comments" and method == "GET":
                    return self._page(path, query, list(self.comments[number]))
                if parts[2] == "comments" and method == "POST":
                    if len(body["body"]) > 65536:  # GitHub refuses a longer body
                        return _error(422, "body is too long")
                    cid = self.comment(number, self.driver_login, body["body"])
                    if self.on_comment:
                        self.on_comment(number, body["body"])
                    return 201, {"id": cid}, {}
                if parts[2] == "labels" and method == "POST":
                    for name in body["labels"]:
                        self.label(number, name, self.driver_login)
                    return 200, [{"name": n} for n in self.issues[number]["labels"]], {}
                if parts[2] == "labels" and method == "DELETE" and len(parts) == 4:
                    name = urllib.parse.unquote(parts[3])
                    if name not in self.issues[number]["labels"]:
                        return _error(404, "label not found")
                    self.unlabel(number, name, self.driver_login)
                    return 200, [], {}
            if len(parts) == 3 and parts[:2] == ["issues", "comments"] and method == "PATCH":
                cid = int(parts[2])
                for comments in self.comments.values():
                    for c in comments:
                        if c["id"] == cid:
                            if c["user"]["login"] != self.driver_login:
                                return _error(403, "not yours")
                            c["body"] = body["body"]
                            return 200, c, {}
                return _error(404, "not found")
            if len(parts) == 3 and parts[0] == "collaborators" and parts[2] == "permission":
                login = urllib.parse.unquote(parts[1])
                if login not in self.permissions:
                    return _error(404, "not a collaborator")
                return 200, {"permission": self.permissions[login], "user": {"login": login}}, {}
            if len(parts) == 2 and parts[0] == "pulls" and parts[1].isdigit() and method == "GET":
                pr = self.pulls.get(int(parts[1]))
                return (200, pr, {}) if pr else _error(404, "not found")
        return _error(404, f"fake GitHub does not serve {method} {path}")


class FakeOaf(_Server):
    """``getAgent``, ``startRun`` (with the S33 idempotency rules), ``getRun`` and ``listRunEvents``."""

    TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.agents: dict[str, int | None] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.keys: dict[str, tuple[str, str]] = {}
        self.start_calls: list[dict[str, Any]] = []
        self.scripts: dict[str, Callable[["FakeOaf", dict[str, Any]], None]] = {}
        self.start_delays: list[float] = []  # seconds to stall each startRun answer, consumed in order
        self.event_page = 2
        self.list_calls: list[dict[str, str]] = []
        self.start_error: tuple[int, str] | None = None  # every startRun answers this error
        super().__init__()

    def created(self, agent_id: str | None = None) -> list[dict[str, Any]]:
        return [r for r in self.runs.values() if agent_id is None or r["definition"]["id"] == agent_id]

    def finish(self, run_id: str, status: str, events: list[dict[str, Any]] = ()) -> None:
        with self.lock:
            run = self.runs[run_id]
            for payload_type, payload in events:
                run["events"].append({"run_id": run_id, "epoch": 1, "seq": len(run["events"]) + 1,
                                      "type": payload_type, "payload": payload})
            run["status"] = status

    def handle(self, method, path, query, headers, body):
        if headers.get("Authorization") != f"Bearer {self.api_key}":
            return _error(401, "auth.unauthenticated")
        delay = 0.0
        with self.lock:
            if method == "GET" and path.startswith("/v1/agents/"):
                agent_id = path.rsplit("/", 1)[1]
                if agent_id not in self.agents:
                    return _error(404, "agent.not_found")
                return 200, {"id": agent_id, "current_version": self.agents[agent_id]}, {}
            if (method, path) == ("POST", "/v1/runs"):
                key = headers.get("Idempotency-Key")
                self.start_calls.append({"key": key, "body": body})
                if self.start_error:
                    return _error(*self.start_error)
                if not key:
                    return _error(400, "request.validation")
                digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
                if key in self.keys:
                    kept_digest, run_id = self.keys[key]
                    if kept_digest != digest:
                        return _error(409, "run.idempotency_conflict")
                    answer = (201, self._public(self.runs[run_id]), {})
                else:
                    run_id = "run_" + uuid.uuid4().hex
                    run = {"id": run_id, "status": "queued", "definition": body["definition"],
                           "input": body["input"], "events": [], "key": key, "body": body,
                           "started_at": datetime.now(timezone.utc)}
                    self.runs[run_id] = run
                    self.keys[key] = (digest, run_id)
                    script = self.scripts.get(body["definition"]["id"])
                    if script:
                        script(self, run)
                    answer = (201, self._public(run), {})
                if self.start_delays:
                    delay = self.start_delays.pop(0)
            elif (method, path) == ("GET", "/v1/runs"):
                self.list_calls.append(dict(query))
                after = datetime.fromisoformat(query["started_after"].replace("Z", "+00:00"))
                rows = [r for r in reversed(list(self.runs.values()))
                        if r["definition"]["id"] == query.get("agent_id") and r["started_at"] > after]
                start = int(query.get("cursor", 0))
                size = min(int(query.get("limit", 50)), self.event_page)
                more = start + size < len(rows)
                return 200, {"items": [{"id": r["id"], "status": r["status"]} for r in rows[start:start + size]],
                             "next_cursor": str(start + size) if more else None}, {}
            elif method == "GET" and path.startswith("/v1/runs/"):
                parts = path.split("/")
                run = self.runs.get(parts[3])
                if run is None:
                    return _error(404, "run.not_found")
                if len(parts) == 4:
                    return 200, self._public(run), {}
                if len(parts) == 5 and parts[4] == "events":
                    after = query.get("after")
                    seq = int(after.split(".")[1]) if after else 0
                    limit = min(int(query.get("limit", 50)), self.event_page)
                    return 200, {"items": run["events"][seq:seq + limit], "reset": False}, {}
                return _error(404, "not found")
            else:
                return _error(404, "not found")
        time.sleep(delay)  # outside the lock: the run exists already, only the answer is late
        return answer

    @staticmethod
    def _public(run: dict[str, Any]) -> dict[str, Any]:
        return {"id": run["id"], "status": run["status"], "definition": run["definition"],
                "input": run["input"]}
