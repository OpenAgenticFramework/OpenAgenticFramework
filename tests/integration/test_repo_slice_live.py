# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Slice 2's live run (S20, glue#255): the demo against a real provider and a real repository.

Never in CI. It runs only when ``OAF_LIVE=1``, on the host of a stack someone brought up by hand
with ``OAF_FIRSTRUN_KEEP=1 scripts/first_run.sh``, whose sign-in it reads from the kept directory.
CI's ``unittest discover -s tests`` does not reach this directory (it is not a package), and the
class skips without the opt-in.

Two runs, each with the four built-in tools, each checked on GitHub itself: exactly one pull request
from the run's own branch, against ``main``, with ``HELLO.md`` in it.

* **Direct:** an ``openai`` provider, key-tested through the platform's egress like any operator's.
* **Held:** the same model through a relay on this host (an ``openai_compatible`` provider) that
  forwards every call to OpenAI unchanged but holds each model call after the first. At each hold
  the test reads the run's events and scans the box the first time ``files.write`` has completed
  (repository cloned and edited) and the first time ``git.open_pull_request`` has (pushed), whatever
  the model did in between; the test fails unless both scans happened. The scan is the repo slice E2E's own
  (e2e/repo_slice/box_probe.py, imported): every ``/proc/*/environ`` and ``cmdline``, every file
  and tmpfs in the box, and its engine spec, for every form of both real secrets. A control box
  with the forms planted is scanned first, so a scan that cannot see them fails the test.

Then both secrets, in every form, in every container's logs and ``docker inspect`` output.

Settings, from the environment (the two secrets come from a 0600 file, never an argument):
  OAF_LIVE=1                 opt in
  OAF_LIVE_KEEP_DIR          the kept stack's directory (~/.oaf-firstrun/<project>), which holds
                             admin.txt and stack.env
  OAF_LIVE_SECRETS_FILE      a 0600 file with OAF_LIVE_GITHUB_TOKEN=... and OAF_LIVE_OPENAI_KEY=...
  OAF_LIVE_REPO              owner/name of the sandbox repository the token reaches
  OAF_LIVE_MODEL             the OpenAI model (default gpt-4.1-mini)

Run it from the repository root: ``python3 -I tests/integration/test_repo_slice_live.py``.
"""

from __future__ import annotations

import argparse
import http.server
import io
import ipaddress
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tarfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "e2e" / "first_run"))
sys.path.insert(0, str(ROOT / "e2e" / "repo_slice"))
sys.path.insert(0, str(ROOT / "scripts"))
import box_probe  # noqa: E402
from totp import from_uri  # noqa: E402

TOOLS = ("files.list", "files.read", "files.write", "git.open_pull_request")
ENGINE = {"engine_id": "minimal", "version": "0.2.0"}
INSTRUCTIONS = "Add a file HELLO.md that says hello, then open a pull request."
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}
RUN_TIMEOUT_S = 600
HOLD_TIMEOUT_S = 300
OPENAI = "https://api.openai.com"
LIVE = os.environ.get("OAF_LIVE") == "1"


def _read_secrets(path: str) -> dict[str, str]:
    if os.stat(path).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise AssertionError(f"{path} must be mode 0600")
    out = {}
    for line in Path(path).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _read_stack_env(keep: Path) -> dict[str, str]:
    out = {}
    for line in (keep / "stack.env").read_text().splitlines():
        m = re.match(r"export (\w+)=(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip("'\"")
    return out


def _read_admin(keep: Path) -> dict[str, str]:
    out = {}
    for line in (keep / "admin.txt").read_text().splitlines():
        if line.startswith(("email: ", "password: ", "otpauth: ")):
            k, v = line.split(": ", 1)
            out[k] = v
    return out


def _host_private_address() -> str:
    """Where the relay listens: the host's own LAN address, as first_run.sh picks the stubs'."""
    out = subprocess.run(["ip", "-4", "route", "get", "1.1.1.1"], capture_output=True, text=True,
                         timeout=10).stdout
    m = re.search(r" src ([0-9.]+)", out)
    if not m or not ipaddress.ip_address(m.group(1)).is_private:
        raise AssertionError(f"no private host address for the relay: {out.strip()!r}")
    return m.group(1)


def _one_file_export(form: str) -> io.BytesIO:
    """An export as the box streams it (box_probe EXPORT_SOURCE): one file holding ``form`` inside
    other bytes, cut across a read boundary, then the report."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in (("fs/w/leak", b"x" * (box_probe.CHUNK - 3) + form.encode() + b"\n"),
                           (box_probe.REPORT, json.dumps({"errors": [], "gone": 0}).encode())):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    buf.seek(0)
    return buf


class HoldingRelay:
    """Forwards each request to OpenAI unchanged, holding every chat call after the first until
    released, so the test can look at the box between any two tool steps.

    It never reads or stores the key: the Authorization header the platform sends is passed on.
    """

    def __init__(self, host: str) -> None:
        self.calls = 0
        self.held = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()
        relay = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _forward(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else None
                if self.command == "POST" and self.path.endswith("/chat/completions"):
                    with relay._lock:
                        relay.calls += 1
                        n = relay.calls
                    if n > 1:
                        relay.release.clear()
                        relay.held.set()
                        relay.release.wait(HOLD_TIMEOUT_S)
                req = urllib.request.Request(OPENAI + self.path, data=body, method=self.command)
                for k, v in self.headers.items():
                    if k.lower() not in ("host", "accept-encoding", "connection", "content-length"):
                        req.add_header(k, v)
                try:
                    with urllib.request.urlopen(req, timeout=120) as resp:
                        status, headers, data = resp.status, resp.headers, resp.read()
                except urllib.error.HTTPError as exc:
                    status, headers, data = exc.code, exc.headers, exc.read()
                self.send_response(status)
                self.send_header("Content-Type", headers.get("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _forward

        self.server = http.server.ThreadingHTTPServer((host, 0), Handler)
        self.host, self.port = host, self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(LIVE, "live run: set OAF_LIVE=1 (never in CI)")
class RepoSliceLive(unittest.TestCase):
    def setUp(self) -> None:
        keep = Path(os.environ["OAF_LIVE_KEEP_DIR"]).expanduser()
        self.project = keep.name
        env = _read_stack_env(keep)
        self.api = f"http://localhost:{env['OAF_API_PORT']}"
        self.ui = f"http://localhost:{env['OAF_UI_PORT']}"
        secrets = _read_secrets(os.environ["OAF_LIVE_SECRETS_FILE"])
        self.token = secrets["OAF_LIVE_GITHUB_TOKEN"]
        self.key = secrets["OAF_LIVE_OPENAI_KEY"]
        self.repo = os.environ["OAF_LIVE_REPO"]
        self.model = os.environ.get("OAF_LIVE_MODEL", "gpt-4.1-mini")
        # The probe reads the secrets it matches from its own environment (box_probe.configured_forms).
        os.environ["OAF_SLICE2_GITHUB_TOKEN"] = self.token
        os.environ["OAF_SLICE_STUB_KEY"] = self.key
        self.forms = box_probe.forms(self.token, self.key)
        from gen_compose import load
        self.probe_args = argparse.Namespace(
            project=self.project, engine_image=load(str(ROOT / "release.yaml"))["pieces"]["engines-minimal"]["image"])
        self.bearer = self._sign_in(_read_admin(keep))
        self.tenant = self._ok("GET", "/v1/tenant")["id"]

    # ---------------------------------------------------------------- helpers

    def _call(self, method, path, body=None, headers=None, bearer=True):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method)
        if bearer:
            req.add_header("Authorization", f"Bearer {self.bearer}")
        else:
            req.add_header("X-OAF-Auth", "1")  # the sign-in routes' second half of the CSRF guard
        req.add_header("Origin", self.ui)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        return status, json.loads(raw) if raw else None

    def _ok(self, method, path, body=None, headers=None, bearer=True):
        status, out = self._call(method, path, body, headers, bearer)
        code = out.get("error", {}).get("code") if isinstance(out, dict) else None
        self.assertLess(status, 300, f"{method} {path}: {status} {code}")
        return out

    def _sign_in(self, admin: dict[str, str]) -> str:
        self.bearer = None
        first = self._ok("POST", "/v1/auth/login/password",
                         {"email": admin["email"], "password": admin["password"]}, bearer=False)
        if "access_token" in first:
            return first["access_token"]
        code = from_uri(admin["otpauth"]).fresh()
        done = self._ok("POST", "/v1/auth/login/second-factor",
                        {"attempt_id": first["attempt_id"], "code": code}, bearer=False)
        return done["access_token"]

    def _github(self, path: str):
        req = urllib.request.Request("https://api.github.com" + path)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    def _admit(self, target: str, port: int, reason: str) -> None:
        """Adds one entry for this tenant; every entry already there is kept as it is."""
        current = self._ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
        mine = {"target": target, "port": port, "tenants": [self.tenant],
                "route_kinds": ["key_test", "provider"], "reason": reason}
        if not any(all(e.get(k) == v for k, v in mine.items()) for e in current):
            self._ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, mine]})

    def _no_secret(self, where: str, blob: str | bytes) -> None:
        data = blob if isinstance(blob, bytes) else blob.encode()
        hits = [label for label, form in self.forms.items() if form.encode() in data]
        self.assertEqual(hits, [], f"secret forms in {where}")

    def _publish_and_start(self, provider_id: str, conn_id: str) -> str:
        agent = self._ok("POST", "/v1/agents", {"name": f"Live repo {uuid.uuid4().hex[:6]}"})
        drafted = self._ok("PATCH", f"/v1/agents/{agent['id']}", {
            "prompt": INSTRUCTIONS,
            "model": {"provider_id": provider_id, "model_name": self.model},
            "engine": ENGINE,
            "engine_settings": {"git": {"connection_id": conn_id, "base_ref": "main"}},
            "tools": [{"tool_id": t, "approval_off": t == "git.open_pull_request",
                       "safe_after_untrusted": t == "git.open_pull_request"} for t in TOOLS],
        }, {"If-Match": f'"{agent["revision"]}"'})
        version = self._ok("POST", f"/v1/agents/{agent['id']}/publish", None,
                           {"If-Match": f'"{drafted["revision"]}"'})
        run = self._ok("POST", "/v1/runs", {
            "definition": {"kind": "agent", "id": agent["id"], "version": version["version"]},
            "input": {"message": "Do the task."}}, {"Idempotency-Key": str(uuid.uuid4())})
        print(f"live: run {run['id']}", flush=True)
        return run["id"]

    def _finish(self, run_id: str) -> None:
        """Events until terminal, then the pull request, checked on GitHub."""
        after, state = None, {}
        deadline = time.monotonic() + RUN_TIMEOUT_S
        while time.monotonic() < deadline:
            batch = self._ok("GET", f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else ""))
            for e in batch.get("items", []):
                p = e.get("payload") or {}
                print(f"live: event {e['type']} {p.get('tool_id') or p.get('code') or ''}".rstrip(), flush=True)
                self._no_secret(f"event {e['type']}", json.dumps(e))
                after = f"{e['epoch']}.{e['seq']}"
            state = self._ok("GET", f"/v1/runs/{run_id}")
            if state.get("status") in TERMINAL and not batch.get("items"):
                break
            time.sleep(2)
        else:
            self.fail(f"the run did not end within {RUN_TIMEOUT_S} s")
        self._no_secret("the run", json.dumps(state))
        self.assertEqual(state["status"], "succeeded", json.dumps(state.get("error"))[:300])
        pr = ((state.get("output") or {}).get("data") or {}).get("pull_request")
        self.assertTrue(pr, "the run's output names no pull request")
        # oaf-kernel v0.7.0 (S31): the whole 32-hex id; the release pins every piece at it (S39).
        branch = "oaf/run-" + run_id.split("_", 1)[1]
        self.assertEqual(pr["branch"], branch)
        owner = self.repo.split("/")[0]
        on_github = self._github(f"/repos/{self.repo}/pulls?state=all&head={owner}:{branch}")
        self.assertEqual(len(on_github), 1, [p["html_url"] for p in on_github])
        self.assertEqual(on_github[0]["html_url"], pr["url"])
        self.assertEqual(on_github[0]["base"]["ref"], "main")
        files = self._github(f"/repos/{self.repo}/pulls/{on_github[0]['number']}/files")
        self.assertIn("HELLO.md", [f["filename"] for f in files])
        print(f"live: pull request {pr['url']} from {branch}", flush=True)

    def _completed_tools(self, run_id: str) -> set[str]:
        events = self._ok("GET", f"/v1/runs/{run_id}/events").get("items", [])
        return {(e.get("payload") or {}).get("tool_id") for e in events
                if e["type"] == "run.tool_call.completed"}

    def _box_clean(self, result: dict, where: str) -> None:
        self.assertEqual(result["hits"], {}, f"secret forms in the box {where}")
        self.assertEqual(result["unexplained"], [], f"unreadable paths in the box {where}")

    # ---------------------------------------------------------------- the runs

    def test_live_agent_opens_pull_requests_and_no_secret_leaks(self) -> None:
        conn = self._ok("POST", "/v1/connections", {
            "kind": "github_token", "name": "sandbox", "settings": {"repository": self.repo},
            "secret": {"token": self.token}})
        self._no_secret("the connection", json.dumps(conn))

        # Direct. api.openai.com resolves to IPv6 addresses too, and an IPv6 destination needs an
        # entry even when it is public (ruling RA2), so the host is admitted by name.
        self._admit("api.openai.com", 443, "Live run: OpenAI, which resolves to IPv6 as well")
        direct = self._ok("POST", "/v1/providers", {"kind": "openai", "name": "OpenAI live", "key": self.key})
        self._no_secret("the provider", json.dumps(direct))
        self._ok("POST", f"/v1/providers/{direct['id']}/test")
        self._finish(self._publish_and_start(direct["id"], conn["id"]))

        # Held, with the box scanned while it holds the cloned repository and the pushed branch.
        # The control box proves the scan reads where a leak would sit (a file, /dev/shm, the
        # engine spec); the matcher it uses is then shown to name every form of both secrets.
        control = box_probe.op_control({}, self.probe_args)
        for label in ("Basic header of the git route", "github token"):
            self.assertIn(label, control["hits"], "the box scan cannot see a planted form")
        for label, form in self.forms.items():
            found = box_probe.match_inspect({"Config": {"Env": [f"X={form}"]}}, self.forms)
            self.assertIn(label, found, f"the inspect matcher misses the form {label!r}")
            exported = box_probe.match_export(_one_file_export(form), self.forms)
            self.assertIn(label, exported["hits"], f"the file matcher misses the form {label!r}")
        relay = HoldingRelay(_host_private_address())
        try:
            self._admit(relay.host, relay.port, "Live run: relay to OpenAI that holds model calls")
            held = self._ok("POST", "/v1/providers", {
                "kind": "openai_compatible", "name": "OpenAI held", "base_url": f"http://{relay.host}:{relay.port}/v1",
                "key": self.key})
            self._ok("POST", f"/v1/providers/{held['id']}/test")
            run_id = self._publish_and_start(held["id"], conn["id"])
            pending = ["files.write", "git.open_pull_request"]
            deadline = time.monotonic() + RUN_TIMEOUT_S
            while pending and time.monotonic() < deadline:
                if not relay.held.wait(5):
                    if self._ok("GET", f"/v1/runs/{run_id}").get("status") in TERMINAL:
                        break
                    continue
                relay.held.clear()
                done = self._completed_tools(run_id)
                for tool in [t for t in pending if t in done]:
                    result = box_probe.op_scan({"run_id": run_id}, self.probe_args)
                    print(f"live: box scanned after {tool}: {len(result['hits'])} hits, "
                          f"{len(result['unreadable'])} unreadable ({len(result['unexplained'])} unexplained)",
                          flush=True)
                    self._box_clean(result, f"after {tool}")
                    pending.remove(tool)
                relay.release.set()
            self.assertEqual(pending, [], "the box was not scanned after each of these tools")
            self._finish(run_id)
        finally:
            relay.close()
        self._scan_stack()

    def _scan_stack(self) -> None:
        """Every form of both secrets, in every container of the stack: logs and inspect."""
        names = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True,
                               text=True, check=True, timeout=60).stdout.split()
        mine = [n for n in names if n.startswith(f"{self.project}-")]
        self.assertGreater(len(mine), 5, mine)
        scanned = 0
        for name in mine:
            for cmd in (["docker", "logs", name], ["docker", "inspect", name]):
                r = subprocess.run(cmd, capture_output=True, timeout=120)
                self.assertEqual(r.returncode, 0, f"{' '.join(cmd)}: {r.stderr[-200:]!r}")
                self._no_secret(" ".join(cmd[1:]), r.stdout + r.stderr)
                scanned += 1
        print(f"live: scanned {scanned} logs and inspects across {len(mine)} containers", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
