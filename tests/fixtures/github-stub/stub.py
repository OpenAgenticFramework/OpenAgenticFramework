# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The GitHub stub for slice 2's smoke and E2E runs (S18). Never part of the install:
`compose.yaml` beside this file is an overlay passed only by the scripts that use it.

    python3 -I stub.py        # settings from the environment, below

It is the kernel's fake forge, served. ``oaf_kernel.testing.fake_github.FakeGitHub`` (oaf-kernel
v0.6.0, S11) already is the slice's GitHub: a bare repository behind ``git http-backend`` with
``receive.denyNonFastForwards`` and ``receive.denyDeletes``, and the REST subset ``GET
/repos/{o}/{r}``, ``GET /repos/{o}/{r}/pulls`` (``head``, ``state``) and ``POST
/repos/{o}/{r}/pulls``, answering 404 for any repository a token does not reach. This file adds only
what a service needs around it:

* **One seeded repository**, ``acme/demo``, one commit on ``main`` holding ``README.md``, and one
  token that reaches it (``OAF_GITHUB_STUB_TOKEN``; refuses to start without one).
* **The token, exactly as GitHub takes it, per surface.** The API takes ``Authorization: Bearer
  <token>`` and git takes ``Authorization: Basic base64("x-access-token:<token>")``; this checks the
  whole header in constant time before the fake sees the request, so a request carrying the token in
  the other surface's form, or the fake's looser ``token <t>``, is refused 401 and counted refused.
  That is what makes the counter evidence: the broker is the only thing that holds the token, and
  the only thing that encodes it as the route says (M10 ``inject_encoding``).
* ``GET /stub/requests`` -- counts per route (``ROUTES``), never a header: ``authorized`` for
  requests that carried the box's token (which only the broker holds), ``driver`` for requests that
  carried the factory driver's own token, and ``refused`` for everything else.
* ``GET /stub/state`` -- the seeded repository as the forge holds it: ``branches`` (``{name: sha}``)
  and ``pulls`` (each pull request's number, state, head and base refs and shas, link, and the
  files its diff touches as ``[status, path]``). How a test checks the pull request and that a
  refused push left ``main`` and the ref list unchanged.
* **TLS** when ``OAF_GITHUB_STUB_CERT`` and ``OAF_GITHUB_STUB_KEY`` name a certificate and its key:
  the connection's route templates name ``https://api.github.com`` and ``https://github.com``
  (oaf-api's ``connection_kinds.json``), so the E2E points those names at this stub and gives the
  broker the test CA (``compose.yaml`` beside this file says how).

**Slice 4's issue surface** (S39), for the factory driver (``factory/driver``), which talks to
GitHub directly with a token of its own (``OAF_GITHUB_STUB_DRIVER_TOKEN``, optional; acting as
``DRIVER_LOGIN``). The kernel's fake has no issues, so ``Issues`` below serves what the driver reads
and writes, on the API surface and with either token: open issues by label, an issue's events and
comments (paged, with GitHub's ``Link`` header), a comment created or edited, labels added or
removed (each recorded as a ``labeled``/``unlabeled`` event by the token's login), a collaborator's
permission (from ``OAF_GITHUB_STUB_COLLABORATORS``, ``login:permission,...``; 404 for anyone else,
as for a user who is not a collaborator), and ``GET /repos/{o}/{r}/pulls/{n}``, which the fake does
not serve, built from the fake's own pull request with ``head.repo`` and ``base.repo``. Issue numbers
start at ``FIRST_ISSUE`` so they never meet a pull request number. The kernel's fake serves the
rest of slice 4 itself: ``GET /user``, ``pulls/{n}/files`` and ``pulls/{n}/reviews``.

And the test's controls for it: ``POST /stub/issues`` ``{title, body, author}`` opens an issue;
``POST /stub/issues/{n}/labels`` ``{label, actor}`` applies a label as ``actor`` would (the
maintainer's action that starts the factory); ``GET /stub/issues/{n}`` reads the issue with its
labels, comments and events; ``GET /stub/pulls/{n}/reviews`` reads a pull request's reviews.

**Phase 3's connection checks** (oaf-runner#5, glue ``tests/integration/test_phase3_connections.py``):

* **A ``github_oauth`` provider** (``OAuth``), on when ``OAF_GITHUB_STUB_OAUTH_CLIENT_ID`` and
  ``OAF_GITHUB_STUB_OAUTH_CLIENT_SECRET`` are both set. ``POST /login/oauth/access_token`` (GitHub's
  token endpoint, the one oaf-api's ``PROVIDERS["github"]`` names) takes a form body with that
  client id and secret, compared in constant time, and grant ``authorization_code`` (any non-empty
  code) or ``refresh_token`` (one this stub issued and has not rotated away); it answers JSON with a
  new ``access_token``, ``refresh_token`` and ``expires_in``. Tokens start ``OAUTH_ACCESS_PREFIX`` /
  ``OAUTH_REFRESH_PREFIX`` so a scan can look for any of them. On the API surface ``GET /user`` with
  ``Bearer <issued access token>`` answers a login; after ``POST /stub/oauth/revoke`` every issued
  access token, earlier or later, answers 401 (the user removed the app's access: the token endpoint
  still mints, the API refuses). ``GET /stub/oauth`` counts ``exchanged``, ``refreshed``,
  ``token_refused``, ``api_ok`` and ``api_refused``, never a token.
* **An echoing upstream.** After ``POST /stub/echo`` ``{"on": true}``, every API request that carries
  the box's token is answered 400 with that ``Authorization`` value inside the error message, as a
  careless service does; ``GET /stub/requests`` counts them under ``echoed``. ``{"on": false}`` stops it.

No control route needs a token: they are the test's. The box never reaches one, because the broker
admits only its exact allowlist of GitHub routes.

Where the fake comes from: imported from the installed ``oaf_kernel`` (the minimal engine's image
carries it, at the kernel version that image was built against), or loaded from the file
``OAF_FAKE_GITHUB_PATH`` names. It is loaded **by file**, not through ``oaf_kernel.testing``, whose
``__init__`` imports the contract suites and everything they need; ``fake_github.py`` itself is
standard library only. Needs ``git`` (with ``http-backend``) on ``PATH``.
"""

from __future__ import annotations

import base64
import hmac
import importlib.util
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

REPOSITORY = "acme/demo"
SEED_FILES = {"README.md": "# demo\n\nThe slice 2 E2E repository.\n"}
# The routes counted, by method and path. Anything else is `other` (404 from the fake for a
# request it has no route for, 401 here first when the path is under one surface's prefix).
ROUTES = ("api_repo", "api_pulls_list", "api_pulls_create", "api_other",
          "git_info_refs", "git_upload_pack", "git_receive_pack", "other",
          # Slice 4 (S39): the reviewer's routes and the factory driver's.
          "api_user", "api_pull", "api_pull_files", "api_reviews_list", "api_reviews_create",
          "api_issues", "api_collaborators")
_API = re.compile(r"^/repos/[^/]+/[^/]+(/.*)?$")
_PULL_PART = re.compile(r"^pulls/[1-9][0-9]{0,9}(/files|/reviews)?$")
DRIVER_LOGIN = "oaf-factory-driver"
FIRST_ISSUE = 101
PER_PAGE_DEFAULT, PER_PAGE_MAX = 30, 100
_GIT = re.compile(r"^/[^/]+/[^/]+\.git/(info/refs|git-upload-pack|git-receive-pack)$")
# A request body above this is refused before it is read. A demo push is a few kilobytes.
MAX_BODY = 32 * 1024 * 1024


def load_fake_github(path: str | None = None) -> ModuleType:
    """The kernel's ``fake_github`` module, by file: ``path``, or the installed ``oaf_kernel``'s."""
    if not path:
        found = importlib.util.find_spec("oaf_kernel")
        if found is None or not found.submodule_search_locations:
            raise RuntimeError("oaf_kernel is not installed and OAF_FAKE_GITHUB_PATH is not set")
        path = str(Path(next(iter(found.submodule_search_locations))) / "testing" / "fake_github.py")
    spec = importlib.util.spec_from_file_location("oaf_fake_github", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load the fake forge from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def route_of(method: str, path: str) -> tuple[str, str | None]:
    """``(route, surface)``: the counter a request lands in, and ``api``, ``git`` or ``None``."""
    if m := _GIT.match(path):
        return {"info/refs": "git_info_refs", "git-upload-pack": "git_upload_pack",
                "git-receive-pack": "git_receive_pack"}[m.group(1)], "git"
    if path == "/user":
        return ("api_user" if method == "GET" else "api_other"), "api"
    if _API.match(path):
        rest = path.split("/", 4)[4] if path.count("/") >= 4 else ""
        if rest == "":
            return ("api_repo" if method == "GET" else "api_other"), "api"
        if rest == "pulls":
            return {"GET": "api_pulls_list", "POST": "api_pulls_create"}.get(method, "api_other"), "api"
        if m := _PULL_PART.match(rest):
            if m.group(1) is None:
                return ("api_pull" if method == "GET" else "api_other"), "api"
            if m.group(1) == "/files":
                return ("api_pull_files" if method == "GET" else "api_other"), "api"
            return {"GET": "api_reviews_list", "POST": "api_reviews_create"}.get(method, "api_other"), "api"
        if rest == "issues" or rest.startswith("issues/"):
            return "api_issues", "api"
        if rest.startswith("collaborators/"):
            return "api_collaborators", "api"
        return "api_other", "api"
    return "other", None


def expected_headers(token: str) -> dict[str, bytes]:
    """The one ``Authorization`` value each surface accepts."""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    return {"api": f"Bearer {token}".encode(), "git": f"Basic {basic}".encode()}


class Counts:
    """Requests per route, shared by every handler thread: ``authorized`` with the box's token,
    ``driver`` with the factory driver's, ``refused`` otherwise."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.authorized = dict.fromkeys(ROUTES, 0)
        self.driver = dict.fromkeys(ROUTES, 0)
        self.refused = dict.fromkeys(ROUTES, 0)

    def hit(self, route: str, authorized: bool, who: str = "box") -> None:
        with self._lock:
            side = self.refused if not authorized else (self.driver if who == "driver" else self.authorized)
            side[route] += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {"authorized": dict(self.authorized), "driver": dict(self.driver),
                    "refused": dict(self.refused)}


OAUTH_ACCESS_PREFIX = "gho-PLANTED-oauth-"
OAUTH_REFRESH_PREFIX = "ghr-PLANTED-oauth-"
OAUTH_TOKEN_PATH = "/login/oauth/access_token"
OAUTH_LOGIN = "oaf-oauth-user"
OAUTH_LIFETIME_S = 28800


class OAuth:
    """The ``github_oauth`` kind's provider: the token endpoint and which access tokens the API
    takes. Shared by every handler thread."""

    def __init__(self, client_id: str, client_secret: str) -> None:
        if not client_id or not client_secret:
            raise ValueError("the OAuth provider needs both a client id and a client secret")
        self._client = (client_id.encode(), client_secret.encode())
        self._lock = threading.Lock()
        self._access: set[str] = set()
        self._refresh: set[str] = set()
        self._issued = 0
        self.revoked = False
        self.counts = dict.fromkeys(("exchanged", "refreshed", "token_refused", "api_ok", "api_refused"), 0)

    def _pair(self) -> dict:
        self._issued += 1
        tag = f"{self._issued}-{os.urandom(8).hex()}"
        access, refresh = OAUTH_ACCESS_PREFIX + tag, OAUTH_REFRESH_PREFIX + tag
        self._access.add(access)
        self._refresh.add(refresh)
        return {"access_token": access, "refresh_token": refresh, "expires_in": OAUTH_LIFETIME_S,
                "token_type": "bearer", "scope": "repo,read:user"}

    def token(self, body: bytes) -> tuple[int, dict]:
        """``POST /login/oauth/access_token``: ``(status, answer)``."""
        form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8", "replace")).items() if v}
        client_ok = (hmac.compare_digest(form.get("client_id", "").encode(), self._client[0])
                     & hmac.compare_digest(form.get("client_secret", "").encode(), self._client[1]))
        with self._lock:
            grant = form.get("grant_type")
            if not client_ok:
                self.counts["token_refused"] += 1
                return 401, {"error": "invalid_client"}
            if grant == "authorization_code" and form.get("code"):
                self.counts["exchanged"] += 1
                return 200, self._pair()
            if grant == "refresh_token" and form.get("refresh_token", "") in self._refresh:
                self._refresh.discard(form["refresh_token"])  # rotated, as GitHub does
                self.counts["refreshed"] += 1
                return 200, self._pair()
            self.counts["token_refused"] += 1
            return 400, {"error": "bad_verification_code" if grant == "authorization_code" else "bad_refresh_token"}

    def bearer(self, header: bytes) -> bool | None:
        """``None`` when ``header`` is not an issued access token's; else whether the API takes it."""
        value = header.decode("utf-8", "replace")
        if not value.startswith("Bearer " + OAUTH_ACCESS_PREFIX):
            return None
        with self._lock:
            known = value[len("Bearer "):] in self._access
            ok = known and not self.revoked
            if known:
                self.counts["api_ok" if ok else "api_refused"] += 1
            return ok if known else None

    def revoke(self) -> None:
        with self._lock:
            self.revoked = True

    def snapshot(self) -> dict:
        with self._lock:
            return {**self.counts, "revoked": self.revoked}


class Echo:
    """Whether API answers to the box's token echo its ``Authorization`` value, and how many did."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.on = False
        self.echoed = 0

    def set(self, on: bool) -> None:
        with self._lock:
            self.on = on

    def take(self) -> bool:
        with self._lock:
            if self.on:
                self.echoed += 1
            return self.on


def parse_collaborators(text: str) -> dict[str, str]:
    """``login:permission,...`` (``OAF_GITHUB_STUB_COLLABORATORS``) as a mapping."""
    out: dict[str, str] = {}
    for item in filter(None, (part.strip() for part in text.split(","))):
        login, sep, permission = item.partition(":")
        if not sep or not login or permission not in ("read", "triage", "write", "maintain", "admin"):
            raise ValueError(f"OAF_GITHUB_STUB_COLLABORATORS: {item!r} is not login:permission")
        out[login] = permission
    return out


def _page(query: str) -> tuple[int, int] | None:
    """``(page, per_page)`` as GitHub reads them, or ``None`` for one that is not a number."""
    params = dict(urllib.parse.parse_qsl(query, keep_blank_values=True))
    try:
        size = int(params.get("per_page", PER_PAGE_DEFAULT))
        page = int(params.get("page", 1))
    except ValueError:
        return None
    return max(page, 1), min(max(size, 1), PER_PAGE_MAX)


class Issues:
    """The issues, comments, labels, events and collaborators of the one seeded repository.

    The factory driver decides on what is ABSENT from these lists (a later ``unlabeled`` event, an
    earlier claim comment), so each is served whole, in order, and paged exactly as GitHub pages
    it: ``per_page`` (default 30, at most 100), ``page``, and a ``Link`` header with ``rel="next"``
    while there is more.
    """

    def __init__(self, fake: Any, repository: str, collaborators: dict[str, str],
                 base_url: str = "https://github.com") -> None:
        self._fake = fake
        self.repository = repository
        self.collaborators = dict(collaborators)
        self.base_url = base_url
        self._lock = threading.Lock()
        self._issues: dict[int, dict] = {}
        self._comments: list[dict] = []
        self._events: list[dict] = []
        self._next_issue = FIRST_ISSUE
        self._next_comment = 1
        self._next_event = 1

    # ---------------------------------------------------------------- controls (the test's)

    def add_issue(self, title: str, body: str, author: str) -> int:
        with self._lock:
            number = self._next_issue
            self._next_issue += 1
            self._issues[number] = {"number": number, "title": title, "body": body, "state": "open",
                                    "user": {"login": author}, "labels": [],
                                    "html_url": f"{self.base_url}/{self.repository}/issues/{number}"}
            return number

    def apply_label(self, number: int, label: str, actor: str) -> bool:
        with self._lock:
            return self._label(number, label, actor)

    def view(self, number: int) -> dict | None:
        with self._lock:
            issue = self._issues.get(number)
            if issue is None:
                return None
            return {"issue": self._issue_json(issue),
                    "labels": list(issue["labels"]),
                    # In the API's own shapes, as the driver reads them.
                    "comments": [self._comment_json(c) for c in self._comments if c["issue"] == number],
                    "events": [self._event_json(e) for e in self._events if e["issue"] == number]}

    # ---------------------------------------------------------------- the API

    def handle(self, method: str, rest: str, query: str, body: bytes, login: str,
               link_base: str) -> tuple[int, object, tuple[tuple[str, str], ...]]:
        """``rest`` is the path after ``/repos/{o}/{r}/``; ``(status, JSON body, headers)``."""
        try:
            data = json.loads(body) if body else {}
        except ValueError:
            return 400, {"message": "Problems parsing JSON"}, ()
        parts = rest.split("/")
        with self._lock:
            if parts[0] == "collaborators" and len(parts) == 3 and parts[2] == "permission" and method == "GET":
                permission = self.collaborators.get(urllib.parse.unquote(parts[1]))
                if permission is None:
                    return 404, {"message": "Not Found"}, ()
                return 200, {"permission": permission, "role_name": permission,
                             "user": {"login": urllib.parse.unquote(parts[1])}}, ()
            if parts[0] == "pulls" and len(parts) == 2 and method == "GET":
                return self._pull(int(parts[1]))
            if parts[0] != "issues":
                return 404, {"message": "Not Found"}, ()
            if len(parts) == 1 and method == "GET":
                return self._list(self._open_issues(query), query, link_base, rest)
            if len(parts) == 3 and parts[1] == "comments" and parts[2].isdigit() and method == "PATCH":
                return self._edit_comment(int(parts[2]), data)
            if len(parts) < 3 or not parts[1].isdigit() or int(parts[1]) not in self._issues:
                return 404, {"message": "Not Found"}, ()
            number, what = int(parts[1]), parts[2]
            if what == "events" and len(parts) == 3 and method == "GET":
                events = [self._event_json(e) for e in self._events if e["issue"] == number]
                return self._list(events, query, link_base, rest)
            if what == "comments" and len(parts) == 3 and method == "GET":
                comments = [self._comment_json(c) for c in self._comments if c["issue"] == number]
                return self._list(comments, query, link_base, rest)
            if what == "comments" and len(parts) == 3 and method == "POST":
                text = data.get("body") if isinstance(data, dict) else None
                if not isinstance(text, str) or not text:
                    return 422, {"message": "Validation Failed"}, ()
                comment = {"id": self._next_comment, "issue": number, "body": text, "user": {"login": login}}
                self._next_comment += 1
                self._comments.append(comment)
                return 201, self._comment_json(comment), ()
            if what == "labels" and len(parts) == 3 and method == "POST":
                labels = data.get("labels") if isinstance(data, dict) else None
                if not isinstance(labels, list) or not all(isinstance(x, str) and x for x in labels):
                    return 422, {"message": "Validation Failed"}, ()
                for label in labels:
                    self._label(number, label, login)
                return 200, [{"name": x} for x in self._issues[number]["labels"]], ()
            if what == "labels" and len(parts) == 4 and method == "DELETE":
                label = urllib.parse.unquote(parts[3])
                issue = self._issues[number]
                if label not in issue["labels"]:
                    return 404, {"message": "Label does not exist"}, ()
                issue["labels"].remove(label)
                self._event(number, "unlabeled", label, login)
                return 200, [{"name": x} for x in issue["labels"]], ()
        return 404, {"message": "Not Found"}, ()

    # ---------------------------------------------------------------- inside the lock

    def _label(self, number: int, label: str, actor: str) -> bool:
        issue = self._issues.get(number)
        if issue is None:
            return False
        if label not in issue["labels"]:
            issue["labels"].append(label)
            self._event(number, "labeled", label, actor)
        return True

    def _event(self, number: int, kind: str, label: str, actor: str) -> None:
        self._events.append({"id": self._next_event, "issue": number, "event": kind,
                             "label": label, "actor": actor})
        self._next_event += 1

    def _open_issues(self, query: str) -> list[dict]:
        params = dict(urllib.parse.parse_qsl(query, keep_blank_values=True))
        wanted = [x for x in params.get("labels", "").split(",") if x]
        state = params.get("state", "open")
        return [self._issue_json(i) for n, i in sorted(self._issues.items())
                if (state == "all" or i["state"] == state) and all(w in i["labels"] for w in wanted)]

    def _issue_json(self, issue: dict) -> dict:
        out = {k: v for k, v in issue.items() if k != "labels"}
        out["labels"] = [{"name": x} for x in issue["labels"]]
        return out

    def _event_json(self, e: dict) -> dict:
        return {"id": e["id"], "event": e["event"], "actor": {"login": e["actor"]},
                "label": {"name": e["label"]}}

    def _comment_json(self, c: dict) -> dict:
        return {"id": c["id"], "body": c["body"], "user": dict(c["user"]),
                "html_url": f"{self.base_url}/{self.repository}/issues/{c['issue']}#issuecomment-{c['id']}"}

    def _edit_comment(self, comment_id: int, data: object) -> tuple[int, object, tuple]:
        text = data.get("body") if isinstance(data, dict) else None
        comment = next((c for c in self._comments if c["id"] == comment_id), None)
        if comment is None:
            return 404, {"message": "Not Found"}, ()
        if not isinstance(text, str) or not text:
            return 422, {"message": "Validation Failed"}, ()
        comment["body"] = text
        return 200, self._comment_json(comment), ()

    def _pull(self, number: int) -> tuple[int, object, tuple]:
        pr = next((p for p in self._fake.pull_requests(self.repository) if p["number"] == number), None)
        if pr is None:
            return 404, {"message": "Not Found"}, ()
        out = dict(pr)
        out["head"] = dict(pr["head"], repo={"full_name": self.repository})
        out["base"] = dict(pr["base"], repo={"full_name": self.repository})
        return 200, out, ()

    @staticmethod
    def _list(items: list, query: str, link_base: str, rest: str) -> tuple[int, object, tuple]:
        paged = _page(query)
        if paged is None:
            return 422, {"message": "Validation Failed"}, ()
        page, size = paged
        chunk = items[(page - 1) * size: page * size]
        headers: tuple[tuple[str, str], ...] = ()
        if page * size < len(items):
            params = dict(urllib.parse.parse_qsl(query, keep_blank_values=True))
            params.update(page=str(page + 1), per_page=str(size))
            headers = (("Link", f'<{link_base}/{rest}?{urllib.parse.urlencode(params)}>; rel="next"'),)
        return 200, chunk, headers


def _git(git_dir: Path, *args: str) -> str:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(git_dir),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C"}
    done = subprocess.run(["git", "--git-dir", str(git_dir), *args], env=env,
                          capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed")
    return done.stdout


def state(fake: Any, repository: str = REPOSITORY) -> dict:
    """The repository as the forge holds it: branches, and each pull request with its diff's files."""
    owner, name = repository.split("/", 1)
    git_dir = Path(fake.root) / owner / f"{name}.git"
    pulls = []
    for pr in fake.pull_requests(repository):
        base_sha, head_sha = pr["base"]["sha"], pr["head"]["sha"]
        files = [line.split("\t", 1) for line in
                 _git(git_dir, "diff", "--name-status", "--no-renames", base_sha, head_sha).splitlines() if line]
        pulls.append({"number": pr["number"], "state": pr["state"], "title": pr["title"],
                      "html_url": pr["html_url"], "head": {"ref": pr["head"]["ref"], "sha": head_sha},
                      "base": {"ref": pr["base"]["ref"], "sha": base_sha}, "files": files})
    return {"branches": fake.branches(repository), "pulls": pulls}


def make_handler(fake: Any, token: str, counts: Counts, quiet: bool = False,
                 issues: Issues | None = None, driver_token: str = "",
                 scheme: str = "http", oauth: OAuth | None = None,
                 echo: Echo | None = None) -> type[BaseHTTPRequestHandler]:
    expected = expected_headers(token)
    echo = echo or Echo()
    driver_header = f"Bearer {driver_token}".encode() if driver_token else None
    # The box token's login is asked of the fake when the issue surface first needs it, not here:
    # a request made at start-up would be one the forge saw that no client sent.
    logins = {"driver": DRIVER_LOGIN}

    def login_of(who: str) -> str:
        if who not in logins:
            logins[who] = fake_login(fake, token)
        return logins[who]

    class Stub(BaseHTTPRequestHandler):
        server_version = "oaf-github-stub"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: object) -> None:
            # The request line's path only: never a header or a query, so no token is ever logged.
            if not quiet:
                sys.stderr.write(f"github-stub: {self.command} {self.path.split('?', 1)[0]}\n")

        def _send(self, status: int, body: bytes, headers: tuple[tuple[str, str], ...] = ()) -> None:
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: object) -> None:
            self._send(status, json.dumps(data).encode(), (("Content-Type", "application/json"),))

        def _body(self) -> bytes | None:
            """The request body, or ``None`` after answering 413/400 for one this will not read."""
            if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                chunks, total = [], 0
                while True:
                    try:
                        size = int(self.rfile.readline().split(b";")[0].strip(), 16)
                    except ValueError:
                        self._json(400, {"message": "bad chunk"})
                        return None
                    if size == 0:
                        while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                            pass
                        return b"".join(chunks)
                    total += size
                    if total > MAX_BODY:
                        self.close_connection = True
                        self._json(413, {"message": "request body too large"})
                        return None
                    chunks.append(self.rfile.read(size))
                    self.rfile.readline()
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._json(400, {"message": "bad Content-Length"})
                return None
            if not 0 <= length <= MAX_BODY:
                self.close_connection = True
                self._json(413, {"message": "request body too large"})
                return None
            return self.rfile.read(length)

        def _control(self, path: str) -> bool:
            """The test's own routes (no token); ``True`` when ``path`` was one of them."""
            if self.command == "GET" and path == "/stub/requests":
                self._json(200, {**counts.snapshot(), "echoed": echo.echoed})
                return True
            if path == "/stub/echo" and self.command == "POST":
                body = self._body()
                if body is None:
                    return True
                try:
                    on = json.loads(body or b"{}").get("on")
                except (ValueError, AttributeError):
                    on = None
                if not isinstance(on, bool):
                    self._json(400, {"message": "{\"on\": true|false}"})
                    return True
                echo.set(on)
                self._json(200, {"on": on})
                return True
            if oauth is not None and self.command == "GET" and path == "/stub/oauth":
                self._json(200, oauth.snapshot())
                return True
            if oauth is not None and self.command == "POST" and path == "/stub/oauth/revoke":
                oauth.revoke()
                self._json(200, {"revoked": True})
                return True
            if self.command == "GET" and path == "/stub/state":
                self._json(200, state(fake))
                return True
            if issues is None or not path.startswith("/stub/"):
                return False
            parts = path.split("/")[2:]
            if self.command == "GET" and len(parts) == 3 and parts[0] == "pulls" and parts[2] == "reviews" \
                    and parts[1].isdigit():
                try:
                    self._json(200, fake.reviews(REPOSITORY, int(parts[1])))
                except KeyError:
                    self._json(404, {"message": "no such pull request"})
                return True
            if parts[:1] != ["issues"]:
                return False
            if self.command == "GET" and len(parts) == 2 and parts[1].isdigit():
                found = issues.view(int(parts[1]))
                self._json(200 if found else 404, found or {"message": "no such issue"})
                return True
            body = self._body()
            if body is None:
                return True
            try:
                data = json.loads(body or b"{}")
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self._json(400, {"message": "a JSON object is required"})
                return True
            if self.command == "POST" and len(parts) == 1:
                fields = (data.get("title"), data.get("body", ""), data.get("author"))
                if not all(isinstance(v, str) for v in fields) or not fields[0] or not fields[2]:
                    self._json(422, {"message": "title, body and author"})
                    return True
                self._json(201, {"number": issues.add_issue(*fields)})
                return True
            if self.command == "POST" and len(parts) == 3 and parts[1].isdigit() and parts[2] == "labels":
                label, actor = data.get("label"), data.get("actor")
                if not (isinstance(label, str) and label and isinstance(actor, str) and actor):
                    self._json(422, {"message": "label and actor"})
                    return True
                ok = issues.apply_label(int(parts[1]), label, actor)
                self._json(200 if ok else 404, {"applied": ok})
                return True
            self._json(404, {"message": "not a control route"})
            return True

        def _any(self) -> None:
            path = self.path.split("?", 1)[0]
            if self._control(path):
                return
            if oauth is not None and self.command == "POST" and path == OAUTH_TOKEN_PATH:
                body = self._body()
                if body is not None:
                    status, data = oauth.token(body)
                    self._json(status, data)
                return
            route, surface = route_of(self.command, path)
            who = "box"
            if surface == "api" and oauth is not None:
                taken = oauth.bearer(self.headers.get("Authorization", "").encode())
                if taken is not None:
                    self.close_connection = True
                    if not taken:
                        self._json(401, {"message": "Bad credentials"})
                    elif self.command == "GET" and path == "/user":
                        self._json(200, {"login": OAUTH_LOGIN, "id": 4242})
                    else:
                        self._json(404, {"message": "Not Found"})
                    return
            if surface is not None:
                got = self.headers.get("Authorization", "").encode()
                if surface == "api" and driver_header is not None and hmac.compare_digest(got, driver_header):
                    who = "driver"
                elif not hmac.compare_digest(got, expected[surface]):
                    counts.hit(route, False)
                    # Refused before the body is read; the connection is not reused after an
                    # unread body.
                    self.close_connection = True
                    if surface == "git":
                        self._send(401, b"", (("WWW-Authenticate", 'Basic realm="GitHub"'),))
                    else:
                        self._json(401, {"message": "Bad credentials"})
                    return
            body = self._body()
            if body is None:
                return
            counts.hit(route, surface is not None, who)
            if surface == "api" and who == "box" and echo.take():
                # A careless service: the credential it was sent, back in its error message.
                self._json(400, {"message": "Bad request for credentials "
                                 + self.headers.get("Authorization", "")})
                return
            if issues is not None and route in ("api_issues", "api_collaborators", "api_pull"):
                rest = path.split("/", 4)[4]
                query = self.path.split("?", 1)[1] if "?" in self.path else ""
                link_base = f"{scheme}://{self.headers.get('Host', 'localhost')}/repos/{REPOSITORY}"
                status, data, headers = issues.handle(self.command, rest, query, body, login_of(who), link_base)
                self._send(status, json.dumps(data).encode(), (("Content-Type", "application/json"), *headers))
                return
            response = fake.handle(self.command, self.path, dict(self.headers.items()), body)
            self._send(response.status, response.body, tuple(response.headers))

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _any

    return Stub


def fake_login(fake: Any, token: str) -> str:
    """The login the fake gives ``token`` (its ``GET /user``), so the issue surface agrees with it."""
    response = fake.handle("GET", "/user", {"Authorization": f"Bearer {token}"}, b"")
    try:
        login = json.loads(response.body).get("login") if response.status == 200 else None
    except (ValueError, AttributeError):
        login = None
    return login if isinstance(login, str) and login else "unknown"


def serve(host: str, port: int, token: str, fake: Any, *, cert: str | None = None,
          key: str | None = None, quiet: bool = False, issues: Issues | None = None,
          driver_token: str = "", oauth: OAuth | None = None,
          echo: Echo | None = None) -> tuple[ThreadingHTTPServer, Counts]:
    """A started-but-not-serving server and its counters; the caller runs ``serve_forever``."""
    if not token:
        raise ValueError("OAF_GITHUB_STUB_TOKEN is empty; a stub that requires no token proves nothing")
    if bool(cert) != bool(key):
        raise ValueError("TLS needs both OAF_GITHUB_STUB_CERT and OAF_GITHUB_STUB_KEY")
    if driver_token and driver_token == token:
        raise ValueError("the driver's token must differ from the box's, or the counters cannot tell them apart")
    counts = Counts()
    server = ThreadingHTTPServer((host, port), make_handler(
        fake, token, counts, quiet, issues, driver_token, "https" if cert else "http", oauth, echo))
    server.daemon_threads = True
    if cert and key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server, counts


def seeded_fake(module: ModuleType, token: str, root: Path | None = None,
                driver_token: str = "") -> Any:
    """A fake forge holding ``acme/demo`` and the token that reaches it (and the driver's, when
    given, acting as ``DRIVER_LOGIN``)."""
    fake = module.FakeGitHub(root=root)
    fake.add_repository(REPOSITORY, files=SEED_FILES)
    fake.add_token(token, [REPOSITORY])
    if driver_token:
        fake.add_token(driver_token, [REPOSITORY], login=DRIVER_LOGIN)
    return fake


def main() -> int:
    token = os.environ.get("OAF_GITHUB_STUB_TOKEN", "")
    try:
        if not token:
            raise ValueError("OAF_GITHUB_STUB_TOKEN is empty; a stub that requires no token proves nothing")
        driver_token = os.environ.get("OAF_GITHUB_STUB_DRIVER_TOKEN", "")
        collaborators = parse_collaborators(os.environ.get("OAF_GITHUB_STUB_COLLABORATORS", ""))
        module = load_fake_github(os.environ.get("OAF_FAKE_GITHUB_PATH"))
        root = Path(tempfile.mkdtemp(prefix="github-stub-", dir=os.environ.get("OAF_GITHUB_STUB_ROOT")))
        fake = seeded_fake(module, token, root, driver_token)
        client = (os.environ.get("OAF_GITHUB_STUB_OAUTH_CLIENT_ID", ""),
                  os.environ.get("OAF_GITHUB_STUB_OAUTH_CLIENT_SECRET", ""))
        oauth = OAuth(*client) if any(client) else None
        server, _ = serve(os.environ.get("OAF_GITHUB_STUB_HOST", "0.0.0.0"),
                          int(os.environ.get("OAF_GITHUB_STUB_PORT", "8443")), token, fake,
                          cert=os.environ.get("OAF_GITHUB_STUB_CERT"),
                          key=os.environ.get("OAF_GITHUB_STUB_KEY"),
                          issues=Issues(fake, REPOSITORY, collaborators), driver_token=driver_token,
                          oauth=oauth)
    except (ValueError, RuntimeError, OSError, ssl.SSLError) as exc:
        print(f"github-stub: refusing to start: {exc}", file=sys.stderr)
        return 78
    scheme = "https" if os.environ.get("OAF_GITHUB_STUB_CERT") else "http"
    print(f"github-stub: {REPOSITORY} on {scheme}://{server.server_address[0]}:{server.server_address[1]}",
          file=sys.stderr)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
