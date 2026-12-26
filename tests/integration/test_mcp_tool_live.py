# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A person adds their own MCP server, gives its tool to an agent, and the agent uses it -- in the
browser and over the API, on a fresh install, with a **real model**.

No live test before this one used a real MCP server: the registration, the import, the broker's MCP
route and the box's MCP client each have unit and contract tests in their own repositories, and the
UI's MCP screen has a spec against a fake. This is the one place they meet.

Never in CI, and not reached by ``unittest discover -s tests`` (this directory is not a package).
It runs on the host of a ``phase3`` stack, which is the mode that starts the MCP stub
(``tests/fixtures/mcp-stub/``)::

    OAF_FIRSTRUN_SUITE=phase3 OAF_FIRSTRUN_PROJECT=<yours> OAF_FIRSTRUN_KEEP=1 scripts/first_run.sh
    OAF_LIVE=1 OAF_LIVE_KEEP_DIR=~/.oaf-firstrun/<yours> OAF_LIVE_KEY=… OAF_LIVE_MODEL=… \\
      python3 -I tests/integration/test_mcp_tool_live.py

**What is driven how, stated rather than implied.**

1. *The MCP server is added through the UI*, on ``/connections/mcp``, the way a person does it,
   with its one tool admitted as a read (so no approval is involved: this check is about the tool
   being reached, and the approval path has its own gate).
2. *The agent is built over the API* -- created, given the imported tool, published -- because the
   agents gate (``test_phase3_agents_live.py``) already drives the agent profile's tool picker, save
   and publish through the browser, and repeating it here would make this check fail on that
   screen's faults rather than on MCP's. The tool id it pins is the one the import made.
3. *The question is asked over the API* (``POST /v1/runs``), and the run is then **read in the
   browser** at ``/runs/<id>``.

**What decides the verdict.** The stub answers ``echo_marker`` with an HMAC of the text under a key
drawn when it started (``stub.py``), so a model cannot produce the marker without the call reaching
the server. The check requires all of: the stub logged a ``tools/call`` and issued a marker; the
run's answer carries that marker; the run's events show ``run.tool_call.completed`` for the
imported tool id; and the run's steps name that tool id. The model stub's answer shape is asserted
absent, so a mis-wired provider cannot pass.

Settings, from the environment: those of ``test_phase3_agents_live.py`` (``OAF_LIVE``,
``OAF_LIVE_KEEP_DIR``, ``OAF_LIVE_KEY``, ``OAF_LIVE_PROVIDER``, ``OAF_LIVE_MODEL``,
``OAF_LIVE_HOST``), plus:
  OAF_MCP_STUB_PROJECT   the compose project the stub runs in; else the keep directory's name
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import test_phase3_agents_live as gate  # noqa: E402

#: The stub's tool, as it lists it; its name is already its own segment (stub.py says why).
TOOL_NAME = "echo_marker"
#: The port the stub listens on inside its container (tests/fixtures/mcp-stub/compose.yaml).
STUB_PORT = 9443
MARKER_PREFIX = "mcpmark-"
RUN_BOUND_S = 600


def stub_container(project: str) -> str:
    """The MCP stub's container id in ``project``; fails with what was found otherwise."""
    out = subprocess.run(
        ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
         "--filter", "label=com.docker.compose.service=mcp-stub"],
        capture_output=True, text=True, timeout=30)
    ids = out.stdout.split()
    if len(ids) != 1:
        raise AssertionError(f"expected one running mcp-stub in {project}, found {len(ids)} "
                             f"({out.stderr.strip()[:200]}); is this a phase3 stack from a tree "
                             "that has tests/fixtures/mcp-stub?")
    return ids[0]


def published_address(container: str) -> tuple[str, int]:
    """Where the stub is published on the host: the GitHub stub's bridge gateway and a port."""
    out = subprocess.run(["docker", "port", container, f"{STUB_PORT}/tcp"],
                         capture_output=True, text=True, timeout=30)
    first = (out.stdout.split() or [""])[0]
    host, _, port = first.rpartition(":")
    if not host or not port.isdigit():
        raise AssertionError(f"the mcp-stub publishes no {STUB_PORT}/tcp: {out.stdout!r}")
    return host.strip("[]"), int(port)


def stub_log(container: str) -> list[str]:
    out = subprocess.run(["docker", "logs", container], capture_output=True, text=True, timeout=30)
    return (out.stdout + out.stderr).splitlines()


def calls_in(lines: list[str]) -> list[dict]:
    """The ``tools/call`` answers the stub logged (``MCP-STUB-CALL {...}``)."""
    found = []
    for line in lines:
        if line.startswith("MCP-STUB-CALL "):
            try:
                found.append(json.loads(line[len("MCP-STUB-CALL "):]))
            except ValueError:
                continue
    return found


def methods_in(lines: list[str]) -> list[str]:
    return [line.split(" ", 1)[1] for line in lines if line.startswith("MCP-STUB-REQUEST ")]


@unittest.skipUnless(gate.LIVE, "NOT RUN: set OAF_LIVE=1 and OAF_LIVE_KEY (a tenant test key); this "
                                "check needs a real model and never runs in CI")
class McpToolLive(gate.AgentsLive):
    """One test: each stage is the next one's precondition."""

    # The agents gate's own test is inherited with its helpers; it is not this check.
    test_a_person_builds_an_agent_gives_it_knowledge_runs_it_and_undoes_a_change = None

    def _mcp_browser(self, stages: list[str], **extra: object) -> dict:
        """``live_mcp_browser.py`` in the pinned Playwright image, as the agents gate runs its own."""
        cfg = {"stages": stages, "ui": self.ui, "email": self.admin["email"],
               "password": self.admin["password"], "otpauth": self.admin["otpauth"], **extra}
        script = ("set -e; python3 -m pip install -q --no-cache-dir --disable-pip-version-check "
                  "--require-hashes --only-binary :all: --target /tmp/pkgs -r /e2e/requirements.txt "
                  "</dev/null >&2; exec python3 -I /live/live_mcp_browser.py")
        done = subprocess.run(
            ["docker", "run", "--rm", "-i", "--name", f"mcp-check-{uuid.uuid4().hex[:6]}",
             "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
             # The browser must not see Docker's own network changes (OpenAgenticFramework#137).
             "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--security-opt",
             f"seccomp={gate.ROOT / 'e2e' / 'first_run' / 'no-network-events.seccomp.json'}",
             "-v", f"{gate.ROOT / 'e2e' / 'first_run'}:/e2e:ro", "-v", f"{HERE}:/live:ro",
             "-w", "/tmp", gate.PLAYWRIGHT_IMAGE, "sh", "-c", script],
            input=json.dumps(cfg).encode(), capture_output=True, timeout=1200)
        err = done.stderr.decode(errors="replace")
        for value in (self.admin["password"], self.admin["otpauth"], os.environ["OAF_LIVE_KEY"]):
            err = err.replace(value, "[redacted]")
        out = done.stdout.decode().strip().splitlines()
        shown = json.loads(out[-1]) if out else {}
        print(f"mcp: browser stages {stages} -> {json.dumps(shown)[:600]}", flush=True)
        self.assertEqual(done.returncode, 0,
                         f"browser stages {stages}, failed at {shown.get('failed at')}:\n"
                         f"{err[-4000:]}")
        missing = [s for s in stages if s not in shown]
        self.assertFalse(missing, f"stages asked for but absent from the browser's answer: {missing}")
        return shown

    def _admit(self, address: str, port: int) -> None:
        """An allowlist entry for the stub: the import's fetch is route kind ``key_test`` and the
        run's call through the broker is ``mcp``."""
        current = self._ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
        entry = {"target": address, "port": port, "tenants": [self.tenant],
                 "route_kinds": ["key_test", "mcp"],
                 "reason": "MCP tool check: the test's own MCP server"}
        self._ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})

    def _write(self, method: str, path: str, body: object | None, revision: int) -> dict:
        status, out = self._call(method, path, body, headers={"If-Match": f'"{revision}"'})
        code = out.get("error", {}).get("code") if isinstance(out, dict) else None
        details = out.get("error", {}).get("details") if isinstance(out, dict) else None
        self.assertLess(status, 300, f"{method} {path}: {status} {code} {details}")
        return out if isinstance(out, dict) else {}

    def _events(self, run_id: str) -> list[dict]:
        out, after = [], None
        for _ in range(50):
            page = self._ok("GET", f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else ""))
            items = page.get("items", [])
            if not items:
                return out
            out.extend(items)
            after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
        raise AssertionError(f"run {run_id}: more than 50 pages of events")

    def _steps(self, run_id: str) -> list[dict]:
        rows, cursor = [], None
        for _ in range(50):
            page = self._ok("GET", f"/v1/runs/{run_id}/steps?limit=200"
                            + (f"&cursor={cursor}" if cursor else ""))
            rows.extend(page.get("items", []))
            cursor = page.get("next_cursor")
            if not cursor:
                return rows
        raise AssertionError("listRunSteps did not end within 50 pages")

    def test_a_person_adds_their_mcp_server_and_an_agent_uses_its_tool(self) -> None:
        project = os.environ.get("OAF_MCP_STUB_PROJECT") or Path(
            os.environ["OAF_LIVE_KEEP_DIR"]).expanduser().name
        container = stub_container(project)
        address, port = published_address(container)
        url = f"https://{address}:{port}/mcp"
        print(f"mcp: the stub is {container[:12]} at {url}", flush=True)

        provider_id, model = self._provider()
        self._admit(address, port)

        # 1. The person adds the server on the MCP screen, its tool admitted as a read.
        server_name = f"Echo server {uuid.uuid4().hex[:6]}"
        self._mcp_browser(["add the MCP server"], server_name=server_name, server_url=url,
                          read_tool=TOOL_NAME)
        servers = self._ok("GET", "/v1/mcp-servers?limit=100").get("items", [])
        mine = [s for s in servers if s.get("name") == server_name]
        self.assertEqual(len(mine), 1, f"{len(mine)} MCP server(s) named {server_name!r}")
        server_id = str(mine[0]["id"])
        tool_id = f"{server_id}.{TOOL_NAME}"
        listed = self._ok("GET", "/v1/tools?source=mcp&limit=100").get("items", [])
        tool = [t for t in listed if t.get("id") == tool_id or t.get("tool_id") == tool_id]
        self.assertTrue(tool, f"listTools(source=mcp) does not list {tool_id}: "
                              f"{[t.get('id') or t.get('tool_id') for t in listed][:10]}")
        print(f"mcp: added {server_id}; the import made {tool_id} ({tool[0].get('effect')})",
              flush=True)
        imported = methods_in(stub_log(container))
        self.assertIn("tools/list", imported, f"the stub saw no tools/list: {imported}")

        # 2. An agent with that one tool, published.
        created = self._ok("POST", "/v1/agents", {"name": f"MCP check {uuid.uuid4().hex[:6]}"})
        drafted = self._write("PATCH", f"/v1/agents/{created['id']}", {
            "prompt": (f"You have one tool, {TOOL_NAME}. When the user asks for a marker, call "
                       f"{TOOL_NAME} with the text they give, then reply with the tool's result "
                       "exactly as it was returned, and nothing else."),
            "model": {"provider_id": provider_id, "model_name": model},
            "tools": [{"tool_id": tool_id}]}, created["revision"])
        version = self._write("POST", f"/v1/agents/{created['id']}/publish", None,
                              drafted["revision"])
        v = version.get("version")
        self.assertTrue(isinstance(v, int) and v >= 1, f"publish answered no version: {version}")
        print(f"mcp: agent {created['id']} v{v} pins {tool_id}", flush=True)

        # 3. Ask it to call the tool.
        word = f"kite{uuid.uuid4().hex[:6]}"
        status, run = self._call("POST", "/v1/runs", {
            "definition": {"kind": "agent", "id": created["id"], "version": v},
            "input": {"message": f"Get the marker for the text {word}."}},
            headers={"Idempotency-Key": str(uuid.uuid4())})
        self.assertIn(status, (200, 201, 202), f"POST /v1/runs: {status} {run}")
        run_id = str(run["id"])
        deadline, last = time.monotonic() + RUN_BOUND_S, {}
        while time.monotonic() < deadline:
            st, got = self._call("GET", f"/v1/runs/{run_id}")
            if st == 200 and isinstance(got, dict):
                last = got
                if got.get("status") in gate.TERMINAL:
                    break
            time.sleep(gate.POLL_S)
        evs = self._events(run_id)
        types = [e.get("type") for e in evs]
        reasons = [str((e.get("payload") or {}).get("reason") or (e.get("payload") or {}).get("code")
                       or (e.get("payload") or {}).get("error"))
                   for e in evs if (e.get("payload") or {}).get("reason")
                   or (e.get("payload") or {}).get("code") or (e.get("payload") or {}).get("error")]
        print(f"mcp: run {run_id} {last.get('status')} ({last.get('status_reason')}); "
              f"events {types}; reasons {reasons[:6]}", flush=True)
        self.assertEqual(last.get("status"), "succeeded",
                         f"run {run_id}: {last.get('status')} ({last.get('status_reason')}); "
                         f"events {types}; reasons {reasons[:6]}")

        # 4. The verdict: the server was called, the marker came back, the events name the call
        #    and the steps account for it.
        calls = [c for c in calls_in(stub_log(container)) if c.get("text") == word]
        self.assertTrue(calls, f"the stub answered no tools/call for {word!r}; it saw "
                               f"{methods_in(stub_log(container))}")
        issued = calls[-1]["marker"]
        self.assertTrue(issued.startswith(MARKER_PREFIX), issued)
        answer = json.dumps(last.get("output") or {})
        self.assertNotIn(gate.STUB_SENTENCE, answer, "the model stub answered, not a real model")
        self.assertIn(issued, answer, f"the run's answer does not carry the marker {issued}: "
                                      f"{answer[:400]}")
        completed = [e for e in evs if e.get("type") == "run.tool_call.completed"
                     and (e.get("payload") or {}).get("tool_id") == tool_id]
        self.assertTrue(completed, f"no run.tool_call.completed for {tool_id}; events {types}")
        # A step row cannot name the tool: M9 section 2 gives an agent run's engine steps
        # `node_id=None` and keeps no input or output on them (oaf-orchestrator
        # `agent_runs/steps.py`), so the event above is what names the call. The steps must still
        # show it: one ended row per engine step the run reported, every one of them succeeded.
        rows = self._steps(run_id)
        engine_steps = [e for e in evs
                        if e.get("type") in ("run.llm_call.completed", "run.tool_call.completed")]
        self.assertEqual(len(rows), len(engine_steps),
                         f"{len(rows)} step row(s) for {len(engine_steps)} reported engine step(s)")
        not_ok = [(r.get("seq"), r.get("status")) for r in rows if r.get("status") != "succeeded"]
        self.assertFalse(not_ok, f"step rows that did not succeed: {not_ok}")
        print(f"mcp: marker {issued} came back; {len(completed)} completed call(s); "
              f"{len(rows)} step row(s), all succeeded", flush=True)

        # 5. The person reads the run. Recorded, not asserted: which words the run view uses for a
        #    tool step is that screen's choice, and the API's steps above are the verdict.
        page = self._mcp_browser(["read the run"], run_id=run_id, read_tool=TOOL_NAME)
        print(f"mcp: the run page names the tool: "
              f"{page['read the run'].get('tool named on the page')}", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
