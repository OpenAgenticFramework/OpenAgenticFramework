# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The packages suite's API steps (oaf-kernel#185), shared by `test_packages.py` and nothing else.

`call(method, path, body=None, headers=None) -> (status, body)` is the operator's session, with a
recent second factor (the setup drive's own sign-in). `fixture(op, **fields) -> dict` asks
`pkg_fixture.py` on the host. Every step asserts through `check(condition, message)`.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

PUBLISHER = "acme"
PINNED = {"name": "acme/echo", "version": "1.0.0", "tool": "acme.echo"}
UNPINNED = {"name": "acme/other", "version": "1.0.0", "tool": "acme.other"}
# Never installed: its digest is one no tree has.
ABSENT = {"package": "acme/ghost", "version": "1.0.0", "identity_digest": "sha256:" + "ab" * 32}
RUN_TIMEOUT_S = 120


class PackageFlow:
    def __init__(self, call: Callable[..., tuple[int, Any]], fixture: Callable[..., dict],
                 xchg: Path, api: str, check: Callable[[bool, str], None]) -> None:
        self.call, self.fixture, self.xchg, self.api, self.check = call, fixture, xchg, api, check

    def _code(self, body: Any) -> str:
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            return str(body["error"].get("code"))
        return str(body)[:200]

    def _ok(self, status: int, body: Any, want: tuple[int, ...], what: str) -> Any:
        self.check(status in want, f"{what}: {status} {self._code(body)}")
        return body

    # --- the packages ------------------------------------------------------------------------

    def build(self) -> dict:
        built = self.fixture("build", publisher=PUBLISHER, packages=[PINNED, UNPINNED])
        self.check(built.get("ok") is True, f"building the packages: {built.get('error')}")
        return built

    def trust(self, fingerprint: str) -> None:
        self._ok(*self.call("POST", "/v1/operator/trust-roots",
                            {"fingerprint": fingerprint, "name": "Packages E2E root"}),
                 (200, 201), "POST /v1/operator/trust-roots")
        self._ok(*self.call("POST", "/v1/operator/approved-publishers",
                            {"publisher": PUBLISHER, "root_fingerprint": fingerprint}),
                 (200, 201), "POST /v1/operator/approved-publishers")

    def _upload(self, path: Path, agent_id: str) -> str:
        # Owned by the agent that will pin the package. The pinned api admits an upload only for
        # an owner whose module can say who may read it; `extension_package` and `installation`
        # owners answer `file.owner_not_found` to the operator there, so the files the install
        # reads once are the agent's, which the operator created.
        data = path.read_bytes()
        created = self._ok(*self.call("POST", "/v1/files", {
            "owner": {"kind": "agent", "id": agent_id}, "name": path.name,
            "content_type": "application/octet-stream", "size": len(data)}),
            (200, 201), f"POST /v1/files ({path.suffix})")
        link = created["upload"]["url"]
        # The link's own origin may be the API's public one; the path and query are what count.
        parts = urlsplit(link)
        req = urllib.request.Request(self.api + parts.path + ("?" + parts.query if parts.query else ""),
                                     data=data, method="PUT")
        req.add_header("Content-Type", "application/octet-stream")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        self.check(status == 200, f"PUT the {path.suffix} file's content: {status}")
        return created["file"]["id"]

    def install(self, built: dict, name: str, agent_id: str) -> dict:
        pkg = next(p for p in built["packages"] if p["name"] == name)
        files = self.xchg / "build"
        ids = {ext: self._upload(files / f"{pkg['stem']}.{ext}", agent_id)
               for ext in ("oafx", "sig", "cert")}
        installed = self._ok(*self.call("POST", "/v1/extension-packages", {
            "scope": "installation", "archive_file_id": ids["oafx"],
            "signature_file_ids": [ids["sig"]], "certificate_file_ids": [ids["cert"]]}),
            (200, 201), f"POST /v1/extension-packages ({name})")
        return {**pkg, "installed": installed}

    # --- the agent and its runs --------------------------------------------------------------

    def provider(self) -> str:
        status, page = self.call("GET", "/v1/providers")
        self._ok(status, page, (200,), "GET /v1/providers")
        stub = [p for p in page.get("items", []) if p.get("name") == "Stub"]
        self.check(len(stub) == 1, f"one provider named Stub, found {len(stub)}")
        return stub[0]["id"]

    def create_agent(self) -> dict:
        return self._ok(*self.call("POST", "/v1/agents", {"name": f"Packages {uuid.uuid4().hex[:6]}"}),
                        (200, 201), "POST /v1/agents")

    def publish(self, agent: dict, provider_id: str, engine: dict) -> dict:
        drafted = self._ok(*self.call("PATCH", f"/v1/agents/{agent['id']}", {
            "prompt": "Answer the question.",
            "model": {"provider_id": provider_id, "model_name": "stub-1"},
            "engine": engine,
            "tools": [{"tool_id": PINNED["tool"]}],
        }, {"If-Match": f'"{agent["revision"]}"'}), (200,), "PATCH /v1/agents/<id>")
        version = self._ok(*self.call("POST", f"/v1/agents/{agent['id']}/publish", None,
                                      {"If-Match": f'"{drafted["revision"]}"'}),
                           (200, 201), "POST /v1/agents/<id>/publish")
        return version

    def start(self, agent_id: str, version: int) -> str:
        run = self._ok(*self.call("POST", "/v1/runs", {
            "definition": {"kind": "agent", "id": agent_id, "version": version},
            "input": {"message": "What is 2+2?"}}, {"Idempotency-Key": str(uuid.uuid4())}),
            (200, 201, 202), "POST /v1/runs")
        return run["id"]

    def wait(self, run_id: str, timeout_s: float = RUN_TIMEOUT_S) -> dict:
        end = time.monotonic() + timeout_s
        run: dict = {}
        while time.monotonic() < end:
            status, run = self.call("GET", f"/v1/runs/{run_id}")
            self._ok(status, run, (200,), f"GET /v1/runs/{run_id}")
            if run.get("status") in ("succeeded", "failed", "cancelled"):
                return run
            time.sleep(2)
        self.check(False, f"run {run_id} still {run.get('status')} after {timeout_s}s")
        return run
