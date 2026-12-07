# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Slice 2's glue check (S18; plan 2026-11-11-repo-slice.md, section 1): an agent with tools edits a
git repository in its sealed box and opens a pull request, and no secret is ever in the box.

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=repo_slice`, inside the pinned Playwright
image, against a fresh `docker compose up` of the generated compose.yaml plus three test overlays:
the first-run provider stub, the model stub in its scripted tool mode (tests/fixtures/llm-stub/)
and the GitHub stub holding `acme/demo` (tests/fixtures/github-stub/). Like the first-run test it
reads the setup link from stdin and never writes it anywhere.

Setup is driven once, through the setup screens, by the first test that runs (`RepoSlice` IS a
`FirstRun`, for the reason the agent slice's test gives: the session the API calls borrow exists
only inside that drive). After it, every step is an API call -- the plan's demo needs no new screen
(section 2.5), and `scripts/demo_repo_slice.sh` makes the same calls by hand:

  1. the operator egress allowlist admits the model stub (route kinds `key_test`, `provider`) and
     the GitHub stub (route kind `connection`, port 443: the routes' URLs name no port);
  2. provider "Stub" (`openai_compatible`, key `sk-PLANTED-slice`), live test passed;
  3. `POST /v1/connections` `github_token` for `acme/demo` with the planted token -- and a second
     with a wrong one, for the failure variant;
  4. per test, an agent with the four built-in tools (`approval_off` on the write/act one), engine
     `minimal@0.2.0` and setting `git: {connection_id, base_ref: main}`, published;
  5. a run, watched to its terminal state.

The checks the plan puts outside the API -- the box scan for every encoded form of both planted
secrets (with its control), the writes made from inside the box, and what is left labelled with
the run -- need the container engine, which this process does not have. They are made by
`box_probe.py` on the host, which the driver starts beside this test; this test asks it to look at
the moment it knows the box is in the right state, because the model stub is holding a step.
"""

from __future__ import annotations

import json
import os
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

import test_first_run
from test_first_run import STEP_TIMEOUT_MS, _env

STUB_KEY = os.environ.get("OAF_SLICE_STUB_KEY", "sk-PLANTED-slice")
GITHUB_TOKEN = os.environ.get("OAF_SLICE2_GITHUB_TOKEN", "ghp-PLANTED-slice2")
WRONG_TOKEN = "ghp-WRONG-slice2"
REPOSITORY = "acme/demo"
INSTRUCTIONS = "Add a file HELLO.md that says hello, then open a pull request."
TOOLS = ("files.list", "files.read", "files.write", "git.open_pull_request")
WRITE_ACT = {"git.open_pull_request"}
ENGINE = {"engine_id": "minimal", "version": "0.2.0"}
# The plan's bound: queued to succeeded within 120 s. A held step adds the time the test spends
# looking, so the bound is measured on runs that hold nothing, and held runs get the gate's 90 s
# on top.
RUN_TIMEOUT_S = 120
HELD_RUN_TIMEOUT_S = RUN_TIMEOUT_S + 90
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}
PROBE_TIMEOUT_S = 300


def run_branch(run_id: str) -> str:
    """oaf-kernel ``run_branch`` (v0.7.0, S31): ``oaf/run-<the 32 hex characters of the run id>``.
    Slice 2 used the last 8; the release pins every piece at the kernel that changed it (S39)."""
    return "oaf/run-" + run_id.split("_", 1)[1]


class RepoSlice(test_first_run.FirstRun):
    # The first-run test's own method is not this suite's (see the agent slice's test).
    test_clean_install_reaches_home_through_setup_with_no_hand_edits = None
    # What the first test's setup made, for the tests after it. One install, one setup link.
    _shared: dict = {}

    # ---------------------------------------------------------------- setup, once

    def setUp(self) -> None:
        shared = RepoSlice._shared
        if shared.get("failed"):
            raise AssertionError(f"setup failed in an earlier test: {shared['failed']}")
        if "bearer" in shared:
            self.__dict__.update(shared["fields"])
            self.bearer = shared["bearer"]
            return
        super().setUp()
        self._own_setup()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                try:
                    page = browser.new_context(accept_downloads=True, locale="en-US").new_page()
                    page.set_default_timeout(STEP_TIMEOUT_MS)
                    expect.set_options(timeout=STEP_TIMEOUT_MS)
                    page.on("request", self._watch_bearer)
                    self._drive(page)  # setup, to Home, signed in
                finally:
                    browser.close()
            self._prepare()
        except BaseException as exc:
            shared["failed"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            raise
        shared["bearer"] = self.bearer
        shared["fields"] = {k: getattr(self, k) for k in (
            "ui", "api", "stub", "stub_host", "stub_port", "llm", "llm_host", "llm_port",
            "gh_addr", "xchg", "provider_id", "conn_id", "wrong_conn_id", "where", "_secrets")}

    def _own_setup(self) -> None:
        self.llm = _env("OAF_SLICE_LLM_URL").rstrip("/")
        llm = urlparse(self.llm)
        self.llm_host, self.llm_port = llm.hostname, llm.port
        if not self.llm_host or not self.llm_port:
            raise AssertionError("OAF_SLICE_LLM_URL must be http://<address>:<port>")
        self.gh_addr = _env("OAF_SLICE2_GITHUB_ADDR")
        self.xchg = Path(_env("OAF_SLICE2_PROBE_DIR"))
        self._secrets += [GITHUB_TOKEN, STUB_KEY]

    def _prepare(self) -> None:
        self.where = "admit both stubs through the operator egress allowlist"
        status, tenant = self._api("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
        status, current = self._api("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET egress-allowlist: {status} {self._code(current)}")
        entries = [*current.get("entries", []),
                   {"target": self.llm_host, "port": self.llm_port, "tenants": [tenant["id"]],
                    "route_kinds": ["key_test", "provider"],
                    "reason": "Repo slice E2E: the model stub"},
                   {"target": self.gh_addr, "port": 443, "tenants": [tenant["id"]],
                    "route_kinds": ["connection"],
                    "reason": "Repo slice E2E: the GitHub stub (api.github.com and github.com in the broker)"}]
        status, body = self._api("PUT", "/v1/operator/egress-allowlist", {"entries": entries})
        self.assertEqual(status, 200, f"PUT egress-allowlist: {status} {self._code(body)}")

        self.where = "add the provider Stub and pass its live test"
        status, provider = self._api("POST", "/v1/providers", {
            "kind": "openai_compatible", "name": "Stub", "base_url": f"{self.llm}/v1", "key": STUB_KEY})
        self.assertIn(status, (200, 201), f"POST /v1/providers: {status} {self._code(provider)}")
        status, body = self._api("POST", f"/v1/providers/{provider['id']}/test")
        self.assertEqual(status, 200, f"POST /v1/providers/<id>/test: {status} {self._code(body)}")
        self.provider_id = provider["id"]

        self.where = "create the github_token connections"
        self.conn_id = self._connection("demo repo", GITHUB_TOKEN)
        self.wrong_conn_id = self._connection("demo repo, wrong token", WRONG_TOKEN)

    def _connection(self, name: str, token: str) -> str:
        status, conn = self._api("POST", "/v1/connections", {
            "kind": "github_token", "name": name, "settings": {"repository": REPOSITORY},
            "secret": {"token": token}})
        self.assertIn(status, (200, 201), f"POST /v1/connections: {status} {self._code(conn)}")
        self.assertEqual(conn.get("status"), "untested", conn.get("status"))
        status, again = self._api("GET", f"/v1/connections/{conn['id']}")
        self.assertEqual(status, 200, f"GET /v1/connections/<id>: {status} {self._code(again)}")
        status, listed = self._api("GET", "/v1/connections")
        self.assertEqual(status, 200, f"GET /v1/connections: {status} {self._code(listed)}")
        for where, body in (("create", conn), ("get", again), ("list", listed)):
            self.assertNotIn(token, json.dumps(body), f"the connection's {where} answer carries the token")
        return conn["id"]

    # ---------------------------------------------------------------- helpers

    def _call(self, method: str, path: str, body: object | None = None,
              headers: dict[str, str] | None = None) -> tuple[int, object]:
        """``_api`` with extra request headers (If-Match, Idempotency-Key)."""
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.bearer}")
        req.add_header("Origin", self.ui)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            raise AssertionError(f"{method} {path}: could not reach the API: {exc}") from None
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, raw[:200].decode("utf-8", "replace")

    def _publish(self, model: str, connection_id: str) -> tuple[str, int]:
        status, agent = self._call("POST", "/v1/agents", {"name": f"Repo slice {model} {uuid.uuid4().hex[:6]}"})
        self.assertIn(status, (200, 201), f"POST /v1/agents: {status} {self._code(agent)}")
        status, drafted = self._call("PATCH", f"/v1/agents/{agent['id']}", {
            "prompt": INSTRUCTIONS,
            "model": {"provider_id": self.provider_id, "model_name": model},
            "engine": ENGINE,
            "engine_settings": {"git": {"connection_id": connection_id, "base_ref": "main"}},
            "tools": [{"tool_id": t, "approval_off": t in WRITE_ACT, "safe_after_untrusted": t in WRITE_ACT}
                      for t in TOOLS],
        }, {"If-Match": f'"{agent["revision"]}"'})
        self.assertEqual(status, 200, f"PATCH /v1/agents/<id>: {status} {self._code(drafted)}")
        status, version = self._call("POST", f"/v1/agents/{agent['id']}/publish", None,
                                     {"If-Match": f'"{drafted["revision"]}"'})
        self.assertIn(status, (200, 201), f"POST publish: {status} {self._code(version)}")
        self.assertEqual(version.get("version"), 1, version)
        return agent["id"], 1

    def _start(self, agent_id: str, version: int) -> str:
        status, run = self._call("POST", "/v1/runs", {
            "definition": {"kind": "agent", "id": agent_id, "version": version},
            "input": {"message": "Do the task."}}, {"Idempotency-Key": str(uuid.uuid4())})
        self.assertIn(status, (200, 201, 202), f"POST /v1/runs: {status} {self._code(run)}")
        return run["id"]

    def _wait_terminal(self, run_id: str, timeout_s: float) -> dict:
        deadline = time.monotonic() + timeout_s
        run: dict = {}
        for _ in range(int(timeout_s) + 10):
            status, run = self._call("GET", f"/v1/runs/{run_id}")
            self.assertEqual(status, 200, f"GET /v1/runs/<id>: {status} {self._code(run)}")
            if run.get("status") in TERMINAL or time.monotonic() > deadline:
                break
            time.sleep(1)
        self.assertIn(run.get("status"), TERMINAL, f"run {run_id} not terminal after {timeout_s}s: {run.get('status')}")
        return run

    def _events(self, run_id: str) -> list[dict]:
        items: list[dict] = []
        after = None
        for _ in range(50):
            path = f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else "")
            status, batch = self._call("GET", path)
            self.assertEqual(status, 200, f"GET {path}: {status} {self._code(batch)}")
            page = batch.get("items", [])
            if not page:
                return items
            items.extend(page)
            after = f"{page[-1]['epoch']}.{page[-1]['seq']}"
        raise AssertionError(f"run {run_id}: more than 50 pages of events")

    def _get(self, base: str, path: str) -> dict:
        try:
            with urllib.request.urlopen(base + path, timeout=10) as resp:
                return json.loads(resp.read())
        except (OSError, ValueError) as exc:
            raise AssertionError(f"could not read {path} from {base}: {exc}") from None

    def _llm(self) -> dict:
        return self._get(self.llm, "/stub/requests")

    def _gh(self, what: str) -> dict:
        # The stub's control routes, over TLS with the test CA: the same listener the broker uses.
        import ssl
        # The driver's certificate names the stub's address as well as the two GitHub names, so
        # this checks the host exactly as the broker does.
        context = ssl.create_default_context(cafile=_env("OAF_SLICE2_CA_FILE"))
        try:
            with urllib.request.urlopen(f"https://{self.gh_addr}/stub/{what}", timeout=10,
                                        context=context) as resp:
                return json.loads(resp.read())
        except (OSError, ValueError) as exc:
            raise AssertionError(f"could not read /stub/{what} from the GitHub stub: {exc}") from None

    def _wait_held(self, timeout_s: float = RUN_TIMEOUT_S) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._llm().get("holding") == 1:
                return
            time.sleep(1)
        raise AssertionError(f"the model stub was not holding a step within {timeout_s}s: {self._llm()}")

    def _release(self) -> None:
        req = urllib.request.Request(self.llm + "/stub/release", data=b"", method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(json.loads(resp.read()).get("released"), 1)

    def _probe(self, op: str, **data) -> dict:
        rid = uuid.uuid4().hex
        request, answer = self.xchg / f"request-{rid}.json", self.xchg / f"answer-{rid}.json"
        tmp = self.xchg / f".request-{rid}.tmp"
        tmp.write_text(json.dumps({"op": op, **data}))
        tmp.replace(request)
        deadline = time.monotonic() + PROBE_TIMEOUT_S
        while time.monotonic() < deadline:
            if answer.exists():
                out = json.loads(answer.read_text())
                self.assertTrue(out.get("ok"), f"box probe {op}: {out.get('error')}")
                return out
            time.sleep(0.5)
        raise AssertionError(f"box probe {op}: no answer in {PROBE_TIMEOUT_S}s (is box_probe.py running?)")

    @staticmethod
    def _delta(after: dict, before: dict, side: str, route: str) -> int:
        return after[side][route] - before[side][route]

    def _no_leftovers(self, run_id: str) -> None:
        left = self._probe("leftovers", run_id=run_id, wait_s=60)
        self.assertEqual({k: left[k] for k in ("containers", "networks", "volumes")},
                         {"containers": 0, "networks": 0, "volumes": 0},
                         f"objects labelled with run {run_id} remain")

    # ---------------------------------------------------------------- the demo

    def test_agent_edits_repository_and_opens_pr(self) -> None:
        self._probe("ping")
        with self.subTest("the box scan bites: the planted control is reported"):
            control = self._probe("control")
            self.assertIn("/w/home/.netrc", control["hits"].get("Basic header of the git route", []), control["hits"])
            self.assertTrue(control["read"]["/w/home/.netrc"], control)
            self.assertIn("/dev/shm/planted", control["hits"].get("github token", []), control["hits"])
            self.assertIn("docker inspect: Config.Env", control["hits"].get("github token", []), control["hits"])
            self.assertEqual(control["unexplained"], [], control["unreadable"])

        main_before = self._gh("state")["branches"]["main"]
        gh_before, llm_before = self._gh("requests"), self._llm()
        agent_id, version = self._publish("stub-tools-hold-last", self.conn_id)
        started = time.monotonic()
        run_id = self._start(agent_id, version)
        branch = run_branch(run_id)
        try:
            self._wait_held()  # the pull request is open and the run is still running
            with self.subTest("no secret in any form anywhere in the running box"):
                scan = self._probe("scan", run_id=run_id)
                self.assertEqual(scan["hits"], {}, "planted secret forms found in the box")
                self.assertEqual(scan["read"], {"/w/repo/.git/config": True}, "the scan did not reach the clone")
                # The engine harness removes the run's files once read (oaf-engines#134), so a
                # running box must hold none of them. "unknown" (it or a directory above it could
                # not be read) fails here as surely as "present".
                self.assertEqual(scan["gone"], {"/run/oaf/fencing": "gone", "/run/oaf/run_token": "gone",
                                                "/run/oaf/spec.json": "gone"},
                                 "the run's files are still in the running box")
                self.assertGreater(scan["counts"]["files"], 100, scan["counts"])
                self.assertGreater(scan["counts"]["procs"], 0, scan["counts"])
                # Nothing unread passes as clean: every path the box could not read is one the
                # probe names, with its reason (box_probe.ALLOWED_UNREADABLE).
                self.assertTrue(scan["complete"], "the box's export ended without its report")
                self.assertEqual(scan["unexplained"], [], scan["unreadable"])
        finally:
            self._release()
        run = self._wait_terminal(run_id, HELD_RUN_TIMEOUT_S)
        self.assertEqual(run["status"], "succeeded", run)
        self.assertLess(time.monotonic() - started, HELD_RUN_TIMEOUT_S)

        events = self._events(run_id)
        types = [e["type"] for e in events]
        with self.subTest("the events"):
            self.assertIn("run.engine.started", types)
            self.assertIn("run.run.succeeded", types)
            done = [e["payload"] for e in events if e["type"] == "run.tool_call.completed"]
            self.assertEqual([d["tool_id"] for d in done], list(TOOLS), done)
            write = next(d for d in done if d["tool_id"] == "files.write")
            self.assertEqual(write["input"]["path"], "HELLO.md")
            self.assertTrue(all(d.get("error") is None for d in done), done)
            for d in done:
                if d["tool_id"] in ("files.list", "files.read", "git.open_pull_request"):
                    self.assertIs(d["untrusted"], True, d)
            self.assertEqual(types.count("run.input.marked_untrusted"), 1, types)
            first_read = types.index("run.input.marked_untrusted")
            self.assertGreater(first_read, types.index("run.tool_call.completed"))
            (produced,) = [e["payload"] for e in events if e["type"] == "run.output.produced"]
            pr = produced["data"]["pull_request"]
            self.assertEqual(set(pr), {"number", "url", "branch", "head_sha"}, pr)
            self.assertEqual(pr["branch"], branch)
            self.assertIn(pr["url"], produced.get("answer", ""))

        state = self._gh("state")
        with self.subTest("the forge holds exactly one pull request from the run's branch"):
            mine = [p for p in state["pulls"] if p["head"]["ref"] == branch]
            self.assertEqual(len(mine), 1, state["pulls"])
            self.assertEqual((mine[0]["state"], mine[0]["base"]["ref"]), ("open", "main"))
            self.assertEqual(mine[0]["files"], [["A", "HELLO.md"]])
            self.assertEqual(mine[0]["number"], pr["number"])
            self.assertEqual(mine[0]["head"]["sha"], pr["head_sha"])
            self.assertEqual(state["branches"]["main"], main_before, "main moved")
        with self.subTest("the token reached the forge only from the broker, in each route's form"):
            gh_after = self._gh("requests")
            for route in ("git_info_refs", "git_upload_pack", "git_receive_pack", "api_pulls_list"):
                self.assertGreaterEqual(self._delta(gh_after, gh_before, "authorized", route), 1, route)
            self.assertEqual(self._delta(gh_after, gh_before, "authorized", "api_pulls_create"), 1)
            self.assertEqual(sum(gh_after["refused"].values()) - sum(gh_before["refused"].values()), 0, gh_after)
            llm_after = self._llm()
            self.assertEqual(llm_after["steps"][len(llm_before["steps"]):], [0, 1, 2, 3, 4])
            self.assertEqual(self._delta(llm_after, llm_before, "refused", "chat"), 0)
        with self.subTest("the API's run carries the pull request"):
            data = (run.get("output") or {}).get("data") or {}
            self.assertEqual(data.get("pull_request"), pr)
        with self.subTest("nothing labelled with the run remains"):
            self._no_leftovers(run_id)

    def test_wrong_token_fails_checkout(self) -> None:
        gh_before, llm_before = self._gh("requests"), self._llm()
        agent_id, version = self._publish("stub-tools", self.wrong_conn_id)
        run_id = self._start(agent_id, version)
        run = self._wait_terminal(run_id, RUN_TIMEOUT_S)
        self.assertEqual(run["status"], "failed", run)
        events = self._events(run_id)
        codes = [e["payload"].get("code") for e in events if e["type"] == "run.engine.failed"]
        self.assertTrue("git.checkout_failed" in codes or "git.checkout_failed" in json.dumps(run.get("status_reason")),
                        f"no git.checkout_failed: engine.failed codes {codes}, status_reason {run.get('status_reason')}")
        gh_after = self._gh("requests")
        self.assertGreaterEqual(self._delta(gh_after, gh_before, "refused", "git_info_refs"), 1, gh_after)
        self.assertEqual(self._delta(gh_after, gh_before, "authorized", "git_info_refs"), 0, gh_after)
        # The checkout comes before the first turn: the model was never asked.
        self.assertEqual(self._llm()["steps"], llm_before["steps"])
        self.assertFalse([p for p in self._gh("state")["pulls"] if p["head"]["ref"] == run_branch(run_id)])
        self._no_leftovers(run_id)

    def test_forbidden_writes_from_inside_box_refused(self) -> None:
        agent_id, version = self._publish("stub-tools-hold-first", self.conn_id)
        run_id = self._start(agent_id, version)
        own = run_branch(run_id)
        other = "oaf/run-" + ("0" * 32 if own[-32:] != "0" * 32 else "1" * 32)
        try:
            self._wait_held()  # cloned, branched, nothing changed yet
            before, gh_before = self._gh("state"), self._gh("requests")
            out = self._probe("forbidden", run_id=run_id, repository=REPOSITORY, own_branch=own,
                              other_branch=other)
            after, gh_after = self._gh("state"), self._gh("requests")
        finally:
            self._release()
        self.assertEqual(out["own_branch"], own)
        for name in ("push to main", "push to another run's branch", "delete main"):
            with self.subTest(name):
                attempt = out["attempts"][name]
                self.assertNotEqual(attempt["exit"], 0, attempt)
                self.assertIn("broker.git_ref_refused", attempt["codes"], attempt)
                self.assertIn("403", attempt["statuses"], attempt)
        with self.subTest("refs API PATCH"):
            self.assertEqual(out["patch"], {"status": 403, "code": "broker.path_refused"})
        with self.subTest("the forge is unchanged and was never asked to write"):
            self.assertEqual(after["branches"], before["branches"])
            self.assertEqual(after["branches"]["main"], before["branches"]["main"])
            self.assertEqual(self._delta(gh_after, gh_before, "authorized", "git_receive_pack"), 0, gh_after)
            self.assertEqual(self._delta(gh_after, gh_before, "authorized", "api_other"), 0, gh_after)
            self.assertEqual(self._delta(gh_after, gh_before, "refused", "api_other"), 0, gh_after)
        # The refusals did not break the box: the run goes on and opens its own pull request.
        run = self._wait_terminal(run_id, HELD_RUN_TIMEOUT_S)
        self.assertEqual(run["status"], "succeeded", run)
        self.assertEqual(len([p for p in self._gh("state")["pulls"] if p["head"]["ref"] == own]), 1)
        self._no_leftovers(run_id)


if __name__ == "__main__":
    unittest.main()
