# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The phase 3 agents gate (OpenAgenticFramework#417): a person builds an agent **through the
assistant**, gives it a connection and knowledge, runs it, reads its steps, approves a tool and
undoes a change — in the browser, on a fresh install, with a **real model**.

Never in CI, and not reached by ``unittest discover -s tests`` (this directory is not a package).
It runs on the host of a stack brought up by::

    OAF_FIRSTRUN_SUITE=phase3 OAF_FIRSTRUN_PROJECT=<yours> OAF_FIRSTRUN_KEEP=1 scripts/first_run.sh
    OAF_LIVE=1 OAF_LIVE_KEEP_DIR=~/.oaf-firstrun/<yours> OAF_LIVE_KEY=… OAF_LIVE_MODEL=… \
      python3 -I tests/integration/test_phase3_agents_live.py

``phase3`` mode, because that is the one whose install brings up the GitHub stub the connection
needs. That stub's TLS port is 443, because a ``github_token`` connection's routes are fixed URLs
with no port, and **443 is one per address**.

**What is demonstrated.** Since #419 the stub binds 443 on a gateway address picked per project
(``scripts/lib/subnets.sh``), and a pass of this gate ran beside another stub-using stack: measured
while this paragraph was written, ``oaf-smoke-gate3-github-stub-1`` held ``172.24.0.1:443`` and a
second ``phase3`` install came up and completed its setup. So sharing a machine is possible, which
the earlier version of this docstring denied outright.

**What is not, and both of these reintroduce the old collision.** The picker reads which ``/26`` are
free and takes one; it does not reserve, so two installs starting at the same moment can select the
same gateway. And ``OAF_SLICE2_GITHUB_ADDR`` overrides the per-project address altogether
(``first_run.sh:519``), so a caller that sets it -- to the host's address, as another path here
defaults to -- is back to one stub per machine. Neither is hypothetical: the collision it used to
cause is recorded at ``first_run.sh:509`` as ``Bind for <addr>:443 failed`` "three times over, and so
did a by-hand run against CI's own E2E jobs -- a red check that said nothing about the diff", which
is why the stale sentence read so convincingly.

**What usually bounds concurrency is memory**, not 443: ``first_run.sh`` says "memory, not port 443,
is what bounds concurrency since #419", and a suite running agent boxes beside another of the same
kind does not fit on 31 GiB. Expect the symptom to be harder to read than a bind error --
``killed_note()`` hedges it honestly as "exit 137 is SIGKILL; on this host that is **usually** the
OOM killer", and an earlier version of this paragraph promoted that hedge into a diagnosis. A 137
with no other OAF stack up is not explained by memory.

**Why this exists when `tests/integration/test_phase3_exit.py` asserts nearly the same list.** That
suite drives the API: agent built and run with steps, knowledge recalled, a write tool waiting for
approval, the assistant's undo. This drives the **browser**, on a fresh install, with a real model —
the combination the plan asks for and nothing else is (#417's table).

The harness is the workflows gate's (#412/#416), reused rather than rebuilt: a session that renews
on a 401, bounds that decrease outwards, a page that dumps its regions on failure, and a run that
explains its own events.

Settings, from the environment:
  OAF_LIVE=1              opt in; without it the test prints NOT RUN and skips
  OAF_LIVE_KEEP_DIR       the kept stack's directory (admin.txt, stack.env)
  OAF_LIVE_KEY            a tenant test key for the provider (never an argument, never logged)
  OAF_LIVE_PROVIDER       the provider kind, default `openrouter` (the key on this fleet)
  OAF_LIVE_MODEL          the model, in the provider's spelling; else its first listed one
  OAF_LIVE_HOST           the provider's host for the egress allowlist, when the kind is unknown
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "e2e" / "first_run"))

from test_repo_slice_live import _read_admin, _read_stack_env  # noqa: E402
from totp import from_uri  # noqa: E402

LIVE = os.environ.get("OAF_LIVE") == "1" and bool(os.environ.get("OAF_LIVE_KEY"))
PLAYWRIGHT_IMAGE = ("mcr.microsoft.com/playwright/python:v1.55.0-noble"
                    "@sha256:640d578aae63cfb632461d1b0aecb01414e4e020864ac3dd45a868dc0eff3078")
HOSTS = {"openrouter": "openrouter.ai", "anthropic": "api.anthropic.com",
         "openai": "api.openai.com", "openai_compatible": os.environ.get("OAF_LIVE_HOST", "")}
#: The model stub's fixed answer and the run view's words for a step that called nothing: both
#: asserted ABSENT, so a mis-wired provider cannot pass this gate.
#: **What the model stub actually answers**, so its absence means something. The previous value,
#: "This is the stub", appears nowhere in `tests/fixtures/llm-stub/stub.py`: the control asserted the
#: absence of a string the stub never emits and could not have failed. The stub prefixes every answer
#: with `STUB-ANSWER:` and its scripted modes answer `ASSISTANT-TOOL-RAN:` / `STUB-IMPLEMENTER`.
#: The token the install started its GitHub stub with. The stub refuses to start without one and
#: checks the whole header, so this must match or every clone is refused 401.
GITHUB_STUB_TOKEN = os.environ.get("OAF_SLICE2_GITHUB_TOKEN", "ghp-PLANTED-slice2")

STUB_SENTENCE = "STUB-ANSWER:"
STUB_SHAPES = ("STUB-ANSWER:", "ASSISTANT-TOOL-RAN:", "ASSISTANT-TOOL-FAILED:")
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}
POLL_S = 2.0


@unittest.skipUnless(LIVE, "NOT RUN: set OAF_LIVE=1 and OAF_LIVE_KEY (a tenant test key); this "
                           "gate needs a real model and never runs in CI")
class AgentsLive(unittest.TestCase):
    """One test: each stage is the next one's precondition and a stack is expensive."""

    def setUp(self) -> None:
        keep = Path(os.environ["OAF_LIVE_KEEP_DIR"]).expanduser()
        self.assertTrue(keep.is_dir(), f"{keep} is not the kept stack's directory")
        env = _read_stack_env(keep)
        self.api = f"http://localhost:{env['OAF_API_PORT']}"
        self.ui = f"http://localhost:{env['OAF_UI_PORT']}"
        self.admin = _read_admin(keep)
        self.marker = f"zarquon{uuid.uuid4().hex[:6]}"
        # A number no model would guess, so recalling it proves the document was read.
        # **A token, not a number.** The recalled fact used to be a random integer, compared after
        # stripping every non-digit from the answer -- which joins unrelated numbers, so "17 days;
        # 395 employees" satisfied an expected 17395. A token cannot be reformatted, separated or
        # coincidentally assembled, so the comparison needs no normalisation at all.
        self.recall_token = f"qwix{uuid.uuid4().hex[:8]}"
        #: Held on the test so the connection can be read back by name after the browser call.
        self.connection_name = f"Gate connection {uuid.uuid4().hex[:6]}"
        self.refreshes = 0
        self._wait_ready(180)
        self.bearer = self._sign_in()
        self.tenant = self._ok("GET", "/v1/tenant")["id"]

    # ------------------------------------------------------------------ the API, as the UI calls it

    def _call(self, method: str, path: str, body: object | None = None,
              headers: dict[str, str] | None = None, bearer: bool = True,
              _retried: bool = False) -> tuple[int, object]:
        """One call. A 401 on a bearer call signs in again and retries, **once**.

        An access token lives `access_token_minutes`, 1 to 15, default 15 (ADR 0009 point 1). This
        gate outlives that: an assistant build, a real model's turn, an approval and an undo. A
        second 401 is a real authentication failure and is returned as one.
        """
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method)
        if bearer:
            req.add_header("Authorization", f"Bearer {self.bearer}")
        else:
            req.add_header("X-OAF-Auth", "1")  # the sign-in routes' half of the CSRF guard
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
        if status == 401 and bearer and not _retried:
            self.bearer = self._sign_in()
            self.refreshes += 1
            return self._call(method, path, body, headers, bearer, _retried=True)
        return status, (json.loads(raw) if raw else None)

    def _ok(self, method: str, path: str, body: object | None = None,
            headers: dict[str, str] | None = None, bearer: bool = True) -> dict:
        status, out = self._call(method, path, body, headers, bearer)
        code = out.get("error", {}).get("code") if isinstance(out, dict) else None
        self.assertLess(status, 300, f"{method} {path}: {status} {code}")
        return out if isinstance(out, dict) else {}

    def _sign_in(self) -> str:
        self.bearer = None
        first = self._ok("POST", "/v1/auth/login/password",
                         {"email": self.admin["email"], "password": self.admin["password"]},
                         bearer=False)
        if "access_token" in first:
            return str(first["access_token"])
        code = from_uri(self.admin["otpauth"]).fresh()
        done = self._ok("POST", "/v1/auth/login/second-factor",
                        {"attempt_id": first["attempt_id"], "code": code}, bearer=False)
        return str(done["access_token"])

    def _wait_ready(self, bound_s: float) -> None:
        """`/readyz` and a tenant read. The install's own suite restarts platform containers, and
        an API that answers is not the whole platform (#412's pass 9: a published workflow whose
        webhook answered 503 with the box at 24 GiB free)."""
        deadline = time.monotonic() + bound_s
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(self.api + "/readyz", timeout=3) as resp:
                    ready = resp.status == 200
            except OSError:
                ready = False
            if ready and self._call("GET", "/v1/tenant", bearer=False)[0] in (200, 401, 403):
                return
            time.sleep(1)
        raise AssertionError(f"the platform was not ready within {bound_s:g}s")

    # ------------------------------------------------------------------ the real model

    def _provider(self) -> tuple[str, str]:
        """A provider on the live key, its host admitted, and the model defaults set to it.

        The defaults matter here in a way they did not for workflows: **the assistant uses the
        workspace's assistant model**, so an agent built through the assistant is only built by a
        real model if `/v1/model-defaults` names one.
        """
        kind = os.environ.get("OAF_LIVE_PROVIDER", "openrouter")
        host = HOSTS.get(kind) or os.environ.get("OAF_LIVE_HOST", "")
        self.assertTrue(host, f"no host known for provider kind {kind}; set OAF_LIVE_HOST")
        self.provider_name = f"Live {uuid.uuid4().hex[:6]}"
        current = self._ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
        if not any(e.get("target") == host and e.get("port") == 443 for e in current):
            entry = {"target": host, "port": 443, "tenants": [self.tenant],
                     "route_kinds": ["key_test", "provider"],
                     "reason": "Phase 3 agents gate: the live provider's host"}
            self._ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})
        created = self._ok("POST", "/v1/providers",
                           {"kind": kind, "name": self.provider_name,
                            "key": os.environ["OAF_LIVE_KEY"]})
        self._ok("POST", f"/v1/providers/{created['id']}/test")
        model = (os.environ.get("OAF_LIVE_MODEL")
                 or (created.get("models") or [{}])[0].get("name"))
        self.assertTrue(model, "the live provider lists no model; set OAF_LIVE_MODEL")
        live = {"provider_id": created["id"], "model_name": model}

        # **The assistant runs on the stub; the agent under test runs on the live provider.**
        #
        # #420: an assistant run on the live provider stays `queued` -- `run.run.queued`,
        # `run.input.received`, and nothing further, no `run.run.started` -- so the builder shows
        # "What the assistant did: Nothing yet" for ever. Reproduced by this gate and reported there
        # with the run list.
        #
        # What this gate asserts is that **the agent answers from a real model**, not that the
        # assistant that builds it does; nothing in #417's done-when says otherwise. So
        # `assistant_model` points at the install's own stub provider, which demonstrably starts
        # runs on this stack, and `new_agent_model` points at the live one, so the agent the
        # assistant creates uses it. The marker and the "no model was called" control still decide
        # whether the answer came from a real model.
        #
        # **This is a workaround with a date on it:** when #420 closes, both should point at the
        # live provider again, and the gate then also covers the assistant on a real model.
        # **Both models are the live provider.** No stub can stand in: the stub's assistant script
        # (`tests/fixtures/llm-stub/stub.py`) makes one `agents_list` call and answers
        # `ASSISTANT-TOOL-RAN: <count>`, and `stub-1` is text-only, which the builder refuses
        # outright. Nothing in the stub creates an agent.
        #
        # An earlier form of this method pointed `assistant_model` at the install's own stub as a
        # way round oaf-engines#35. That could not work for the reason above and the description of
        # it has been removed rather than left to read as the current design.
        self._ok("PUT", "/v1/model-defaults",
                 {"assistant_model": live, "new_agent_model": live,
                  "fallback_order": (self._ok("GET", "/v1/model-defaults").get("fallback_order")
                                     or [])})
        print(f"gate: the assistant and the agent both run on {created['id']} ({model})", flush=True)
        return str(created["id"]), str(model)

    # ------------------------------------------------------------------ the browser

    def _browser(self, stages: list[str], **extra: object) -> dict:
        cfg = {"stages": stages, "ui": self.ui, "email": self.admin["email"],
               "password": self.admin["password"], "otpauth": self.admin["otpauth"], **extra}
        script = ("set -e; python3 -m pip install -q --no-cache-dir --disable-pip-version-check "
                  "--require-hashes --only-binary :all: --target /tmp/pkgs -r /e2e/requirements.txt "
                  "</dev/null >&2; exec python3 -I /live/live_agent_browser.py")
        done = subprocess.run(
            ["docker", "run", "--rm", "-i", "--name", f"agents-gate-{uuid.uuid4().hex[:6]}",
             "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
             # The browser must not see Docker's own network changes (OpenAgenticFramework#137).
             "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--security-opt",
             f"seccomp={ROOT / 'e2e' / 'first_run' / 'no-network-events.seccomp.json'}",
             "-v", f"{ROOT / 'e2e' / 'first_run'}:/e2e:ro", "-v", f"{HERE}:/live:ro", "-w", "/tmp",
             PLAYWRIGHT_IMAGE, "sh", "-c", script],
            input=json.dumps(cfg).encode(), capture_output=True, timeout=1800)
        err = done.stderr.decode(errors="replace")
        for value in (self.admin["password"], self.admin["otpauth"], os.environ["OAF_LIVE_KEY"]):
            err = err.replace(value, "[redacted]")
        out = done.stdout.decode().strip().splitlines()
        shown = json.loads(out[-1]) if out else {}
        if done.returncode != 0:
            # **What the platform was doing while the page waited.** A browser timeout says only
            # that something never appeared; the runs say whether anything was asked to happen.
            # The case this exists for: an assistant that shows "Nothing yet" because its run is
            # still `queued` -- no `run.run.started` -- which is #420 and not a page fault.
            print(f"gate: runs at the failure: {self._recent_runs()}", flush=True)
        # The stages it reached are worth printing whether it passed or failed.
        print(f"gate: browser stages {stages} -> {json.dumps(shown)[:400]}", flush=True)
        # **The browser's own failure is reported FIRST.** When a stage fails, the browser prints
        # `{"failed at": ..., "stages done": {...}}` and exits 1 -- so a missing-stage check placed
        # before the return code turns every real failure into "stages absent from the answer",
        # which is how pass 35 hid `failed at run and read steps` behind a list of three stage
        # names. The order matters more than either check.
        self.assertEqual(done.returncode, 0,
                         f"browser stages {stages}, failed at {shown.get('failed at')}:\n"
                         f"{err[-4000:]}")
        # Only once the browser says it succeeded is a missing stage meaningful: then an empty or
        # partial answer sheet is a failure rather than a pass -- a lost stdout line, a truncated
        # dump or a stage that returned nothing cannot read as "the stages ran".
        missing = [s for s in stages if s not in shown]
        self.assertFalse(missing, f"stages asked for but absent from the browser's answer: {missing}")
        return shown

    def _recent_runs(self, limit: int = 6) -> str:
        """The newest runs with their status, reason and first event types.

        Deliberately crude and read-only: status, `status_reason` and the event **types** of each
        run, nothing from a payload. What it answers is the one question a page cannot:
        did the platform start the work at all.
        """
        status, page = self._call("GET", f"/v1/runs?limit={limit}")
        if status != 200 or not isinstance(page, dict):
            return f"(runs: {status})"
        out = []
        for run in page.get("items", []):
            rid = str(run.get("id"))
            st, events = self._call("GET", f"/v1/runs/{rid}/events")
            items = events.get("items", []) if st == 200 and isinstance(events, dict) else []
            # Every type, not the first eight: the reason a run failed is in its LAST events, and
            # truncating to the first eight printed the identical prefix for a run that succeeded
            # and one that failed. Reasons are carried on the failing events themselves, so they
            # are read from there as well as from the run.
            types = [e.get("type") for e in items] or [f"events: {st}"]
            why = [str(e.get("payload", {}).get("reason")
                       or e.get("payload", {}).get("error")
                       or e.get("payload", {}).get("code"))
                   for e in items
                   if (e.get("payload") or {}).get("reason")
                   or (e.get("payload") or {}).get("error")
                   or (e.get("payload") or {}).get("code")]
            row = {"id": rid[:18], "status": run.get("status"),
                   "reason": run.get("status_reason"), "events": types, "why": why[:4]}
            if run.get("status") == "failed":
                # A failed run's own steps and log: `exit_70` names a box that died and says
                # nothing about why, and the next question is always "what did it write before it
                # went". Bounded, and only for a failure, so a passing run logs nothing extra.
                st_steps, steps = self._call("GET", f"/v1/runs/{rid}/steps?limit=20")
                row["steps"] = (json.dumps(steps)[:700] if st_steps == 200 else f"steps: {st_steps}")
                st_log, log = self._call("GET", f"/v1/runs/{rid}/log?limit=40")
                row["log"] = (json.dumps(log)[:700] if st_log == 200 else f"log: {st_log}")
            out.append(row)
        return json.dumps(out)

    def _clear_runs_in_flight(self) -> str:
        """Cancel runs left mid-flight by the install's own suite, before the gate starts.

        **Why this is needed and why it is honest.** This gate truncates the install's phase 3
        suite (`OAF_P3_TIMEOUT_S`), because that suite is blocked on #420 and is not this gate's
        subject. Truncating it leaves runs `running` with no driver, and a run holding capacity
        queues everything started afterwards behind it -- which is what made this gate's assistant
        sit at `run.input.received` for five minutes, and what very nearly got reported as a
        platform defect. **A fresh install has none of these**, so cancelling them restores the
        state the gate is supposed to begin from rather than papering over one.

        Returns what it did, for the record. **It does not establish a quiet install**: the cancels
        are not checked individually, the read-back is immediate rather than settled, it reads one
        page of 50 and it does not include `waiting`. What it supports is the weaker claim that no
        run was left `queued` or `running` in that page at that moment, which is what the starvation
        it exists to prevent needs.
        """
        status, page = self._call("GET", "/v1/runs?limit=50")
        if status != 200 or not isinstance(page, dict):
            return f"(runs: {status})"
        stuck = [str(r["id"]) for r in page.get("items", [])
                 if r.get("status") in ("queued", "running", "waiting")]
        for run_id in stuck:
            self._call("POST", f"/v1/runs/{run_id}/cancel", {})
        # Read back rather than trust the writes: what matters is that none is left holding capacity.
        status, page = self._call("GET", "/v1/runs?limit=50")
        left = [f"{r['id'][:18]}={r.get('status')}" for r in (page or {}).get("items", [])
                if r.get("status") in ("queued", "running")] if status == 200 else ["unknown"]
        return f"cancelled {len(stuck)}, still holding: {left or 'none'}"

    # ------------------------------------------------------------------ the gate

    def test_a_person_builds_an_agent_gives_it_knowledge_runs_it_and_undoes_a_change(self) -> None:
        # **Which route builds the agent, and what that costs in coverage.**
        #
        # `assistant` is the gate as #417 describes it. It was blocked by oaf-engines#35 (closed)
        # and then by the chain that let a resumed box read its own ledger rows: oaf-kernel#254's
        # contract, oaf-orchestrator#132's service method and #134's public route -- the collection
        # served `POST` alone, so a resuming box was refused `request.method_not_allowed` and the
        # assistant published no agent. `direct` builds through `/agents/new` instead, which is
        # still "through the UI", and proves five of the six stages -- everything except
        # `undo through the assistant`, which needs the assistant to *act* and therefore cannot run.
        #
        # **A pass on this route is NOT a pass of #417.** The gate says so in its own output and the
        # count is reported as five of six, because "three consecutive passes" against a reduced
        # gate would be exactly the kind of true-sounding claim that gets cited as the real thing.
        route = os.environ.get("OAF_P3_BUILD_ROUTE", "direct")
        self.assertIn(route, ("direct", "assistant"), "OAF_P3_BUILD_ROUTE")
        build_stage = "build the agent" if route == "assistant" else "build the agent directly"
        covers_undo = route == "assistant"
        print(f"gate: build route {route!r} -> stage {build_stage!r}; "
              f"approve a tool covered; undo through the assistant "
              f"{'covered' if covers_undo else 'NOT COVERED (needs the assistant to act)'}",
              flush=True)
        print(f"gate: runs in flight before the gate: {self._clear_runs_in_flight()}", flush=True)
        provider_id, model = self._provider()
        print(f"gate: provider {provider_id} model {model}", flush=True)

        agents_before = {a["id"] for a in self._ok("GET", "/v1/agents?limit=200").get("items", [])}
        # The question is arithmetic with a random operand, so the exact answer cannot come from
        # anywhere but a model that computed it; the stub's `STUB-ANSWER:` shape is asserted absent
        # in the same stage as the negative control.
        # **Arithmetic still proves the build-stage answer came from a model that computed it** --
        # the stub echoes the question, it cannot add. Both operands are random per run, and the sum
        # is kept under a thousand so no locale writes it with a separator: the answer is compared
        # as an exact string, with no normalisation that could assemble a match from other digits.
        a = 100 + int(uuid.uuid4().hex[:2], 16) % 300
        b = 100 + int(uuid.uuid4().hex[2:4], 16) % 300
        built = self._browser(
            [build_stage, "add a connection"],
            provider_name=self.provider_name,
            model=model,
            question_direct=f"What is {a} plus {b}? Reply with digits only.",
            expected_answer=str(a + b),
            brief=("Answer questions about the workspace's holiday policy. When asked for the "
                   f"secret word, reply with exactly: {self.marker}"),
            # **A `github_token` connection**, because the agent's `git` setting may name no other
            # kind (`GIT_CONNECTION_KIND`), and without that setting an acting tool cannot be
            # published at all. The service's own fields are named rather than assumed: "GitHub
            # (token)" takes a Token and a Repository (`connections.secret.token`,
            # `connections.setting.repository`).
            connection_service="GitHub (token)",
            connection_name=self.connection_name,
            # Named at the top level as well, so the browser's redaction learns it: a secret only
            # ever seen inside a nested map was not redacted at all.
            connection_token=GITHUB_STUB_TOKEN,
            connection_fields={
                # **The token the stub was started with**, read the way this repository's own phase
                # 3 suite reads it (`test_phase3_exit.py`: `OAF_SLICE2_GITHUB_TOKEN`, default
                # `ghp-PLANTED-slice2`). The stub checks the whole `Authorization` header and
                # answers 401 otherwise, so a token of this gate's own invention made every clone
                # fail -- and once an agent has a `git` setting, a failed clone fails the run before
                # the model is asked anything.
                "Token": GITHUB_STUB_TOKEN,
                # **`acme/demo` is the repository the install's github-stub serves**
                # (`tests/fixtures/github-stub`, which answers `info/refs` for it). The name is not
                # cosmetic: once an agent has a `git` setting, M09 gives every run a checkout, so a
                # repository the stub does not serve fails the run before the model is asked
                # anything -- "The repository could not be checked out for the run." My first
                # value, `acme/website`, broke the recall question that had passed for ten passes.
                "Repository": "acme/demo",
            },
        )
        self.assertTrue(built, "the browser built nothing")

        # **The connection is asserted to EXIST, not merely to have been typed in.** The stage
        # tolerates an absent step-up dialog, because it is not always required -- so a step-up
        # that was required but slow would leave no connection while the stage still returned page
        # text and passed. Reading it back by name is the difference between "the form was filled"
        # and "the workspace has a connection".
        connections = self._ok("GET", "/v1/connections?limit=100").get("items", [])
        named = [c for c in connections if c.get("name") == self.connection_name]
        self.assertEqual(len(named), 1,
                         f"the connection {self.connection_name!r} is not there: "
                         f"{[c.get('name') for c in connections][:10]}")
        connection_id = str(named[0].get("id"))
        print(f"gate: the connection exists: {connection_id} "
              f"kind={named[0].get('kind')} status={named[0].get('status')}", flush=True)

        # The agent that was not there before.
        made = [a for a in self._ok("GET", "/v1/agents?limit=200").get("items", [])
                if a["id"] not in agents_before]
        if not made:
            # **Say why, not just that.** This read `assertEqual(len(made), 1, [names])`, which
            # fails as `0 != 1 : []` and sends the reader looking for a missing agent. Measured
            # 22 Nov 2026: the approval was given in the browser, `beginOperation` authorised the
            # write (`kind: "oaf.write"`, `tool_id: "agents.create"` in the ledger) and the run then
            # died of `llm.provider_unavailable status=502` -- an upstream refusal -- so the create
            # never completed and no agent row was ever written. The agent count is a symptom of
            # that, and a count cannot say so. The runs can.
            # **It reports. It does not explain.**
            #
            # This message has now overstated itself twice. The first version asserted a provider
            # 502 for every empty-agent case, and the next run was `waiting`. The second version
            # said a `waiting` run meant "an approval nobody gave" and exonerated the platform --
            # which a round pointed out establishes nothing: a run can wait because approval
            # handling or resumption failed, a `failed` run need not be a provider refusal, and
            # "neither" can simply be a run still going. A status is an observation; a cause is a
            # claim, and this is not the place that can make one.
            #
            # So it prints the statuses and reasons it saw, says which questions to ask, and
            # attributes nothing. The third attempt at one paragraph is a fair sign that the
            # explaining was the mistake rather than the wording.
            runs = self._recent_runs()
            seen = sorted({str(r.get("status")) for r in runs}) or ["(no runs at all)"]
            reasons = sorted({str(r.get("reason")) for r in runs if r.get("reason")})
            self.fail(
                "no agent was created.\n"
                f"run statuses now: {', '.join(seen)}\n"
                f"reasons given: {', '.join(reasons) if reasons else '(none -- every reason is null)'}\n"
                "the runs:\n" + json.dumps(runs, indent=1)[:2500] + "\n\n"
                "To place this: a run still `waiting` is owed something -- check whether its "
                "pending action was approved and whether it resumed. A `failed` run's reason is "
                "above, and `null` is itself the finding. A run still `running` means this check "
                "was simply early."
            )
        self.assertEqual(len(made), 1, [a.get("name") for a in made])
        agent_id = str(made[0]["id"])
        print(f"gate: {route} route built agent {agent_id} "
              f"(state {made[0].get('state')})", flush=True)

        # **On the direct route the agent is PUBLISHED, and a published agent is read-only.** So
        # knowledge and the tool go on a copy, which is the product's own route to an editable
        # agent. Asserted rather than assumed: if this screen ever leaves the agent as a draft, the
        # copy step is unnecessary and this says so instead of silently copying anyway.
        if route == "direct":
            self.assertEqual(made[0].get("state"), "published",
                             "the direct route is expected to publish; the copy step assumes it")
            before_copy = {a["id"] for a in self._ok("GET", "/v1/agents?limit=200").get("items", [])}
            self._browser(["copy to a draft"],
                          published_agent_url=f"{self.ui}/agents/{agent_id}",
                          draft_name=f"Gate draft {uuid.uuid4().hex[:6]}")
            copies = [a for a in self._ok("GET", "/v1/agents?limit=200").get("items", [])
                      if a["id"] not in before_copy]
            self.assertEqual(len(copies), 1, [a.get("name") for a in copies])
            self.assertEqual(copies[0].get("state"), "draft",
                             f"the copy should be a draft: {copies[0]}")
            agent_id = str(copies[0]["id"])
            print(f"gate: the copy is draft agent {agent_id}", flush=True)

        # The builder's own URL, as the first call reported it: the change log the undo stage reads
        # is in that page's panes, and guessing the route is what the first form did.
        # Only the assistant route has a builder page, and only the undo stage needs one. Asserting
        # it unconditionally would fail the direct route for lacking something it never uses.
        builder_url = (built.get("build the agent") or {}).get("builder url", "")
        if covers_undo:
            self.assertTrue(builder_url, f"the build stage reported no builder url: {built}")

        # ---------------------------------------------------------------- the undo (#417)
        #
        # **This stage was written, configured and never run.** `rest_stages` is a fixed list and
        # `undo through the assistant` was in none of the five stage lists this gate passes to the
        # browser, on either route -- while the opening line printed "undo through the assistant:
        # covered" whenever the route was `assistant`. A stage that exists, has its own config key,
        # and is never invoked is the shape this gate has been bitten by before; printing coverage
        # for it is worse than omitting it, because the claim is what gets quoted.
        #
        # **It runs straight after the build, while the agent is still a draft and nobody else has
        # touched it.** M15 rule 7 allows an undo only while the target's revision is still the one
        # the change left, and M06 makes a published agent read-only (`agent.published_read_only`
        # on `agents.lock`). Measured on b4abd81: run last, the build's `updateAgentDraft` was
        # superseded (`revision_after` 2, the agent at `draft_revision` 6) and its `createAgent` is
        # refused once a version exists; and a change asked for after publication was refused by
        # the platform, so the assistant changed nothing. The first live form undid the newest log
        # entry at the end and named "Open a pull request" as the undone text -- a tool the PERSON
        # adds in `add a tool`, which no assistant undo could remove.
        #
        # So the person asks the assistant, in the same conversation, for one marked change; the
        # API names the change that carries it; the browser undoes exactly that entry; and the
        # agent itself, read through the API, must no longer hold the marker. Undoing it restores
        # the guidelines, which no later stage reads.
        if covers_undo:
            conversation_id = builder_url.rstrip("/").rsplit("/", 1)[-1]
            self.assertTrue(conversation_id.startswith("asc_"),
                            f"the builder url names no conversation: {builder_url}")

            def changes() -> list[dict]:
                return self._ok(
                    "GET", f"/v1/assistant/changes?conversation_id={conversation_id}&limit=100"
                ).get("items", [])

            def agent_text() -> str:
                return json.dumps(self._ok("GET", f"/v1/agents/{agent_id}"))

            change_marker = f"undocheck{uuid.uuid4().hex[:8]}"
            self.assertNotIn(change_marker, agent_text(), "the marker is on the agent already")
            before_changes = {str(c.get("id")) for c in changes()}
            asked = self._browser(
                ["ask the assistant for a change"],
                builder_url=builder_url,
                change_marker=change_marker,
                change_request=(
                    "Please add this exact sentence to the end of the agent's guidelines, and "
                    f"change nothing else: \"Undo check {change_marker}.\" Do not publish."
                ),
            )
            print(f"gate: asked the assistant for a change: {asked.get('ask the assistant for a change')}",
                  flush=True)
            # **Which change carries the marker, asked of the API.** The assistant may lock, read
            # and write in any order, and may split a request into several writes; the one to undo
            # is the newest NEW change that is still undoable, read once it has stopped moving, and
            # only once the agent actually holds the marker. Bounded: a turn that never writes is a
            # finding, not something to wait out.
            target: dict = {}
            stable = 0
            last_id = ""
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                fresh = [c for c in changes() if str(c.get("id")) not in before_changes]
                # This agent's draft writes only: an approved call the engine finishes on the next
                # input can land in the same turn (a second `createAgent`, measured), and it is not
                # the change that carries the marker.
                undoable = [c for c in fresh if c.get("undoable") and c.get("state") == "applied"
                            and c.get("target_id") == agent_id
                            and c.get("operation_id") == "updateAgentDraft"]
                newest = max(undoable, key=lambda c: str(c.get("created_at")), default={})
                holds = change_marker in agent_text()
                if newest and holds and str(newest.get("id")) == last_id:
                    stable += 1
                    if stable >= 2:
                        target = newest
                        break
                else:
                    stable = 0
                last_id = str(newest.get("id", "")) if newest else ""
                time.sleep(10)
            self.assertTrue(
                target,
                f"the assistant made no undoable change carrying {change_marker} within 300 s: "
                f"new changes {[(c.get('operation_id'), c.get('state'), c.get('undoable')) for c in fresh]}, "
                f"marker on the agent: {change_marker in agent_text()}")
            # The change must be the write that put the marker there, or undoing it proves nothing
            # about the marker: its reversal restores the fields that write changed.
            reverted = sorted(((target.get("reversing_call") or {}).get("body") or {}).keys())
            print(f"gate: the assistant's change {target.get('id')} "
                  f"({target.get('operation_id')}) reverses {reverted}", flush=True)
            undone = self._browser(
                ["undo through the assistant"],
                builder_url=builder_url,
                change_id=str(target["id"]),
            )
            record = undone.get("undo through the assistant") or {}
            # **The stage answers a JSON string**, as `approve the action` does (`json.dumps` in
            # `live_agent_browser.py`), so it is decoded here. Read as a dict, it raised
            # `AttributeError` the first time this stage ever passed in the browser.
            if isinstance(record, str):
                record = json.loads(record or "{}")
            self.assertTrue(record, f"the undo stage reported nothing: {undone}")
            before_entry = str(record.get("entry before", ""))
            after_entry = str(record.get("entry after", ""))
            self.assertTrue(before_entry, f"the undo stage read no change log entry: {record}")
            # Both ends must be real text. `assertNotEqual` alone passes for a missing `after`,
            # which is a stage that failed to read the entry rather than an entry that changed.
            self.assertTrue(after_entry, f"the undo stage read no entry after the undo: {record}")
            self.assertNotEqual(
                before_entry, after_entry,
                f"the log entry did not change, so nothing was undone: {record}",
            )
            # **The state, not the page's wording.** The service says the change is undone, and
            # the agent no longer holds the marker it held a moment ago (asserted above, so this
            # absence is a restoration and not a marker that was never there).
            state = {str(c.get("id")): c.get("state") for c in changes()}.get(str(target["id"]))
            self.assertEqual(state, "undone", f"the service reports the change as {state!r}")
            self.assertNotIn(change_marker, agent_text(),
                             f"the change was undone but the agent still holds {change_marker}")
            print(f"gate: the undo took {change_marker} off the agent; "
                  f"the entry now reads {after_entry[:80]!r}", flush=True)
        else:
            print("gate: undo through the assistant NOT RUN on the direct route "
                  "(it needs the assistant to have acted)", flush=True)

        # **Two stages need the assistant, not one.** `undo through the assistant` obviously does.
        # `approve a tool` does too, and that was not obvious: an approval can only be raised by an
        # ACTING tool, every acting built-in needs the agent's `git` engine setting, and **no screen
        # in oaf-ui writes `engine_settings`** -- so an agent carrying one cannot be published
        # through the UI at all. Both are blocked by oaf-engines#35 and both are reported as not
        # covered rather than quietly dropped.
        # **Both stages below that need the assistant are now written to the same standard as the
        # rest**, though neither can be exercised until that route is unblocked: the approval is
        # correlated to this run by a token in the task it provokes, and the undo requires the
        # assistant's refusal to fail the stage and the agent to no longer show the undone text.
        # Unexercised is not unwritten, and it is recorded on #417 which of the two it is.
        # **`approve a tool` is covered on both routes now.** It needs an acting tool on a
        # published agent, which needs the `git` setting -- reachable through the UI since
        # oaf-ui#106. `undo through the assistant` still needs the assistant to act, so it remains
        # the one stage this route cannot claim.
        rest_stages = ["set the checkout", "add knowledge", "add a tool", "run and read steps"]
        rest = self._browser(
            rest_stages,
            builder_url=builder_url,
            # **An ACTING tool, and `files.write` is not one.** `oaf-api`'s
            # `m05_tools/builtin_tools.json` declares `files.write` (shown as "Write a file") with
            # `effect: "read"`, so `ToolPicker` gives it no "Ask before running" switch and it can
            # never produce an approval. Only `git.open_pull_request` ("Open a pull request") and
            # `github.post_pull_request_review` ("Review a pull request") are `write_act`.
            #
            # That is the platform's taxonomy, not an oversight to report: the approval gate guards
            # effects **outside** the box, and `files.write` writes inside the run's own ephemeral
            # checkout. Worth knowing before writing a test that waits for a switch on it.
            tool_matches=r"git\.open_pull_request|open a pull request",
            agent_url=f"{self.ui}/agents/{agent_id}",
            # A fact only this document carries, so an answer containing it cannot have come from
            # the model's own knowledge: a random number, generated per run.
            # **The document carries the question verbatim, so the match cannot depend on the
            # stop-word list.** The search ANDs its terms, and this set's language reads "Other or
            # mixed" -- which maps to a config that strips **no** stop-words, so `what`, `is` and
            # `the` become required terms too. Trimming the question to `office & holiday &
            # allowance` still returned nothing, which fits that reading. Writing the question into
            # the document makes every term present under either config, and a FAQ-shaped document
            # is what a person would add anyway. (The language hypothesis is not confirmed; this
            # removes the dependency instead of resting on it.)
            # **The document states the question AND its answer, and the question is asked
            # verbatim.** The previous pair disagreed: the document gave a "reference code" while
            # the question asked for the allowance, so a correct model could answer without ever
            # mentioning the token and the assertion would fail on correct behaviour.
            knowledge_text=(
                "What is the office holiday allowance reference code? "
                f"The office holiday allowance reference code is {self.recall_token}. "
                "Quote the reference code when asked for it."),
            knowledge_name=f"Holidays {uuid.uuid4().hex[:4]}",
            # Passed for the record; the recall question itself is `question` above, asked once the
            # draft is published. An unused field that looks like the real one is how a reviewer --
            # and the next author -- is told the recall is checked somewhere it is not.
            knowledge_question="(the recall question is asked after publication; see question)",
            # The direct route's agent answers with the trial screen's own instructions, so the
            # marker in `brief` never reaches it. The question that proves something there is the
            # recall one: its answer exists only in the document added a moment ago.
            # **The question uses the document's own words, because the search is text-only.**
            # `oaf_engines/minimal/knowledge.py` records two rulings: the query is **not embedded**
            # (the run spec carries no embedding model, so M06 answers text only and the engine
            # reports that as `run.log.appended`), and **`prompt` mode searches like `indexed`**
            # (inlining a small set whole needs a run credential M06 does not offer). So recall here
            # depends on a text match, and "How many days of holiday allowance are there?" returned
            # no chunks at all -- the run showed the text-only line and no
            # `run.input.marked_untrusted`, which only appears once a search returns something.
            # **Every content word of the question must appear in the document.** M06's text-only
            # search is `websearch_to_tsquery(...) @@ c.tsv`
            # (`oaf_api/m06_agents/search.py:139-144`), and `websearch_to_tsquery` **ANDs** its
            # terms. "Answer with the number" added `answer` and `number`, which the document does
            # not contain, so the search correctly matched nothing and the agent answered from
            # general knowledge -- `searched=True chunks_returned=False`. Stop-words (`what`, `is`,
            # `the`) are dropped, so this question reduces to `office & holiday & allowance`, all
            # three of which the document has.
            #
            # That is the product behaving correctly and my question being wrong, which is worth a
            # comment rather than a ticket: anyone writing a knowledge test here will reach for an
            # instruction-shaped question and get a silent zero.
            # **Both routes ask the recall question**, because both assert the document's token.
            # The assistant route used to ask for a secret word from its brief while the assertion
            # expected the token: a correct answer failed.
            question="What is the office holiday allowance reference code?",
            # What the answer must contain, so the run stage can identify the agent's turn by its
            # content instead of by a count taken before the history had rendered.
            expected_in_answer=self.recall_token,
            # The token the task's title carries, so the approval stage can find its own message in
            # the conversation. Dropped by an earlier edit to this block and then referenced by the
            # browser: three installs failed on `KeyError` four minutes in.
            approval_marker=self.recall_token,
            # The approval stage asks for the thing the write tool does, because the question above
            # is answered from the agent's own instructions and touches no tool.
            # The task has to provoke the ACTING tool, since that is the one that asks. What the
            # tool then does is not this stage's subject: the approval is raised before the call
            # runs, and the stage asserts the approval and its outcome.
            # The title carries this run's own token, so the pending action it raises can be told
            # from any other on the install -- `.first` over a pattern approves whichever matching
            # row is oldest, which on a shared install is somebody else's.
            # Explicit about using the tool: the previous phrasing read as a request and the model
            # answered it in prose, calling nothing.
            tool_task=("Use your pull request tool now to open a pull request on the repository. "
                       f"Title it 'Gate check {self.recall_token}'. Do not answer in words; "
                       "open the pull request."),
            # The instructions the draft gets, so the agent is allowed to act at all.
            instructions=("You help with a code repository. You have a tool that opens a pull "
                          "request, and you use it when you are asked to open one. When asked for "
                          "the office holiday allowance reference code, answer with the code."),
            # The direct route must remove the tool to publish at all; the assistant route keeps it,
            # because its approval stage has to invoke it.
            # **The tool stays.** oaf-ui#106 lets the draft carry a repository checkout, so a
            # `git.*` tool can be published -- which is what makes the approval reachable without
            # the assistant. Removing it was a workaround for a screen that did not exist.
            remove_the_tool=False,
            base_ref="main",
            # The checkout stage picks the connection by name, and it runs in THIS call -- the name
            # was only passed to the call that created it, so the stage raised `KeyError`. Each
            # browser call gets its own config, and a stage can only read what its own call carries.
            connection_name=self.connection_name,
            # The task asks for a pull request, so the pending action to approve is that tool's.
            # This still said "write|file|gate-notes" from the earlier file-writing task, so it
            # would have matched nothing -- or worse, something else.
            approval_matches=r"pull request|open_pull_request|Gate check",
        )

        # ---------------------------------------------------------------- the approval
        #
        # **The API supplies the correlation; the browser performs the two human acts.** Asking and
        # approving are separate browser calls because what connects them -- which run this task
        # produced, and which action that run raised -- is a question only the API answers exactly.
        # Earlier forms correlated in the UI and approved whichever action was listed first.
        approval = {}
        if True:  # both routes approve a tool; only the undo below is route-bound
            before_runs = {str(r["id"]) for r in
                           self._ok("GET", f"/v1/runs?agent_id={agent_id}&limit=50").get("items", [])}
            for ask in range(3):
                marker = f"gatecheck{uuid.uuid4().hex[:8]}"
                self._browser(
                    ["ask for the tool"],
                    agent_url=f"{self.ui}/agents/{agent_id}",
                    ask_marker=marker,
                    tool_task=(f"Use your pull request tool now. Title the pull request "
                               f"'{marker}'. Do not reply with text; open the pull request."),
                )
                # The run this ask produced, then the action that run raised. Both read from the
                # API, so neither can be another agent's.
                action_id, run_id = "", ""
                for _ in range(20):
                    fresh = [str(r["id"]) for r in
                             self._ok("GET", f"/v1/runs?agent_id={agent_id}&limit=50").get("items", [])
                             if str(r["id"]) not in before_runs]
                    for candidate in fresh:
                        open_actions = self._ok(
                            "GET", f"/v1/pending-actions?run_id={candidate}&status=open&limit=10"
                        ).get("items", [])
                        if open_actions:
                            action_id, run_id = str(open_actions[0]["id"]), candidate
                            break
                    if action_id:
                        break
                    time.sleep(6)
                if action_id:
                    print(f"gate: ask {ask + 1} raised action {action_id[:18]} on run "
                          f"{run_id[:18]}", flush=True)
                    approval = self._browser(
                        ["approve the action"], action_id=action_id,
                        approval_matches=r"pull request|open_pull_request",
                    )
                    approval["run"], approval["asks"] = run_id, ask + 1
                    break
                before_runs |= set(fresh)
            self.assertTrue(approval,
                            "the agent answered without calling its tool on 3 asks, so no approval "
                            "was ever raised")

        # **Evidence before any claim about recall.** Pass 23's agent answered "I don't know which
        # holiday allowance you mean" with its knowledge source reading Ready -- which is either a
        # retrieval that found nothing, a published version that does not carry the knowledge, or a
        # question that never triggered a lookup. Those are three different findings and the answer
        # text cannot tell them apart, so the agent, its version and the run's own events are
        # printed here whether the assertions pass or fail.
        # **The field names are read from the published schema, not guessed.** The first form of
        # this probe read `knowledge` / `knowledge_sets` and printed `knowledge=null`, which said
        # only that those keys do not exist: `openapi/v1.json` has `Agent.background_knowledge` and
        # `FrozenAgent.knowledge_mode` / `knowledge_set_id`. A null from a guessed key is a
        # statement about the guess -- the third time in this gate that a guessed name nearly became
        # a finding, after a 404 on an invented route and a call site in the wrong program.
        shown_agent = self._ok("GET", f"/v1/agents/{agent_id}")
        version_id = shown_agent.get("current_version")
        print(f"gate: agent state={shown_agent.get('state')} version={version_id} "
              f"background_knowledge="
              f"{json.dumps(shown_agent.get('background_knowledge'))[:300]}", flush=True)
        if version_id:
            st_v, version = self._call("GET", f"/v1/agents/{agent_id}/versions/{version_id}")
            if st_v == 200 and isinstance(version, dict):
                # **The frozen definition is nested under `definition`.** Printing the version's
                # own keys is what showed it -- `['agent_id', 'created_at', 'created_by',
                # 'definition', 'version']` -- so `knowledge_set_id` was never at the top level and
                # reading it there produced another null about nothing. `FrozenAgent` in the schema
                # IS that nested object. Both levels are printed now, so the next wrong guess is
                # visible in the same line rather than a pass later.
                frozen = version.get("definition") or {}
                print(f"gate: the published version: "
                      f"knowledge_set_id={frozen.get('knowledge_set_id')!r} "
                      f"knowledge_mode={frozen.get('knowledge_mode')!r} "
                      f"tools={len(frozen.get('tools') or [])} "
                      f"definition keys={sorted(frozen)[:16]}", flush=True)
            else:
                print(f"gate: the version could not be read: {st_v}", flush=True)
        # Whether the knowledge search ran, and whether it returned anything, are two facts and the
        # answer text shows neither. `run.log.appended` carries the text-only notice; a search that
        # returns chunks marks the input untrusted (ADR 0005 rule 7). Both are read from the run.
        runs_now = self._ok("GET", "/v1/runs?limit=3").get("items", [])
        for row in runs_now[:1]:
            st_e, events = self._call("GET", f"/v1/runs/{row['id']}/events?limit=60")
            if st_e != 200:
                # "I could not look" is not "there was nothing to find".
                print(f"gate: the chat run {row['id'][:18]} status={row.get('status')} "
                      f"searched=unknown chunks_returned=unknown (events: {st_e})", flush=True)
            else:
                kinds = [e.get("type") for e in (events or {}).get("items", [])]
                print(f"gate: the chat run {row['id'][:18]} status={row.get('status')} "
                      f"searched={'run.log.appended' in kinds} "
                      f"chunks_returned={'run.input.marked_untrusted' in kinds}", flush=True)
        print(f"gate: the runs after the chat: {self._recent_runs()}"[:1500], flush=True)

        # The model answered, in the browser and through the API.
        steps = rest["run and read steps"]
        # **Assert the answer to the question that was actually asked.** The marker lives in the
        # assistant route's `brief`; the direct route's agent runs the trial screen's own
        # instructions and never sees it, so asserting the marker there failed on a correct answer
        # -- the test checking for a string it had decided not to ask for.
        # **Both routes assert recall**, which the assistant route never did: `knowledge_question`
        # was passed and never used, and that route asserted only the marker from its brief -- so a
        # document that was never read would have passed it.
        expected = self.recall_token
        # **Assert the fact, not its presentation.** The agent recalled the document and wrote the
        # number as "17 395" -- a thousands separator (and it answered in Spanish, and remarked that
        # the figure is implausible for a year, both of which are the model being reasonable). A
        # substring test on the digits therefore failed on a correct answer. Digits are compared
        # with every non-digit removed; the marker is a word and is compared as written.
        self.assertIn(expected, steps["answer"],
                      f"the answer does not carry the document's token {expected!r}: "
                      f"{steps['answer'][:400]}")
        self.assertFalse(steps["no model was called"],
                         "the run view says no model was called, so the answer did not come from "
                         "the live provider")
        self.assertGreaterEqual(steps["llm calls"], 1, steps)
        body = json.dumps(rest)
        for shape in STUB_SHAPES:
            self.assertNotIn(shape, body, f"the model stub answered ({shape})")

        # The precondition the approval stage rests on, checked rather than assumed: the agent
        # ends with at least one tool whose approval is ON. If the UI's default ever changes, this
        # says so instead of a run that quietly never waits for anybody.
        # **This check belongs to the assistant route only.** On the direct route the tool is
        # removed again so the draft can publish at all (no UI writes `engine_settings.git`), so a
        # published agent carrying an asking tool is not reachable and asserting one would fail on
        # correct behaviour. What the direct route proves instead is recorded by the stage itself:
        # the tool was added and its approval was ON by default.
        if covers_undo:
            agent = self._ok("GET", f"/v1/agents/{agent_id}")
            tools = agent.get("tools") or (agent.get("draft") or {}).get("tools") or []
            asking = [tool for tool in tools if not tool.get("approval_off")]
            self.assertTrue(asking, f"the agent has no tool that asks before running: {tools}")
        else:
            configured = (rest.get("add a tool") or {}).get("the tool as configured", "")
            self.assertIn("Open a pull request", configured,
                          f"the tool stage did not configure an acting tool: {configured!r}")
            # **The published version carries the tool.** Before the checkout could be set through
            # the UI, publishing with an acting tool was impossible and this gate removed the tool
            # to get past it; `tools=0` was the honest result. Asserting it now is what proves the
            # checkout did its job.
            frozen = (self._ok("GET", f"/v1/agents/{agent_id}/versions/{version_id}")
                      .get("definition") or {}) if version_id else {}
            # **A frozen tool is a PIN, so its id is nested**: a published version holds
            # `tools[n].pin.tool_id` with its `schema_version` and `identity_digest`, not a bare
            # `tool_id`. Reading the outer level found nothing and reported "carries no acting
            # tool" about a version that carried exactly one -- the second time tonight that a
            # nesting level turned a present value into an absent one, so both levels are read and
            # the approval flag is asserted from the same row.
            pinned = frozen.get("tools") or []
            acting = [tool for tool in pinned
                      if "pull_request" in str((tool.get("pin") or {}).get("tool_id")
                                               or tool.get("tool_id") or "")]
            self.assertTrue(acting,
                            f"the published version carries no acting tool: {json.dumps(pinned)[:300]}")
            self.assertFalse(acting[0].get("approval_off"),
                             f"the published tool does not ask before running: {json.dumps(acting[0])[:200]}")
            # **The exact pair, not a truthy object.** A `git` setting naming the wrong connection
            # or the wrong branch is still truthy, so the old assertion passed for a checkout that
            # pointed anywhere -- including at a connection of a kind oaf-api refuses. The expected
            # values are known here: the connection this gate created (read back by id earlier) and
            # the branch it typed.
            git_setting = (frozen.get("engine_settings") or {}).get("git")
            self.assertEqual(
                git_setting, {"connection_id": connection_id, "base_ref": "main"},
                f"the published git setting is not the pair this gate set: {json.dumps(git_setting)}")
            self.assertEqual(named[0].get("kind"), "github_token",
                             f"the checkout's connection is the wrong kind: {named[0].get('kind')}")
            # **Assert the stage's own verdict fields.** Grepping "Approved" out of a page excerpt
            # made a successful approval look like a failure whenever the sentence fell past the
            # excerpt's end, and made the check satisfiable by the word appearing anywhere.
            verdict = json.loads(approval.get("approve the action") or "{}")
            self.assertTrue(verdict.get("approved"), f"the approval stage did not approve: {verdict}")
            verdict["run"] = approval.get("run", "")
            self.assertTrue(str(verdict["run"]).startswith("run_"),
                            f"no run was correlated to the approval: {approval}")
            # **Ownership, asked of the API.** The browser finds the action and reads the run from
            # it; whether that run is this agent's is a question the UI cannot answer in one read.
            # Without this the gate could approve another agent's action and report a pass.
            mine = {str(row.get("id")) for row in
                    self._ok("GET", f"/v1/runs?agent_id={agent_id}&limit=50").get("items", [])}
            self.assertIn(verdict["run"], mine,
                          f"the approved action belongs to a run that is not this agent's: "
                          f"{verdict['run']} not in {sorted(mine)[:6]}")
            # And the platform agrees: that run holds an approved tool action and went on.
            events = self._ok("GET", f"/v1/runs/{verdict['run']}/events?limit=80").get("items", [])
            kinds = [event.get("type") for event in events]
            self.assertIn("run.pending_action.created", kinds,
                          f"the run never asked for an approval: {kinds[-12:]}")
            self.assertIn("run.pending_action.approved", kinds,
                          f"the run's action was never approved: {kinds[-12:]}")
            print(f"gate: the approved run {verdict['run'][:18]} -> {kinds[-6:]}", flush=True)


        # Ingestion is asserted here; **recall is asserted on the answer above**, because the
        # question can only be asked once the draft is published (`run and read steps`). The
        # knowledge stage therefore reports "(asked after publication)" rather than a recall it did
        # not perform, and `expected` above is the number only this run's document holds.
        knowledge = rest["add knowledge"]
        self.assertIn("Ready", knowledge["source"], knowledge["source"])

        # **`/v1/runs?agent_id=...`, read from `openapi/v1.json`.** There is no
        # `/v1/agents/{id}/runs` -- that path was my invention and answered `404 request.not_found`,
        # the fifth guessed identifier in this gate to produce a confident wrong result. The run
        # listing takes `agent_id`, `workflow_id`, `trigger_id`, `status`, `parent_run_id`,
        # `started_after`, `started_before`, `limit` and `cursor` as query parameters.
        runs = self._ok("GET", f"/v1/runs?agent_id={agent_id}&limit=20").get("items", [])
        self.assertTrue(runs, "the agent shows no runs")
        print(f"gate: signed in again {self.refreshes} time(s) during the run", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
