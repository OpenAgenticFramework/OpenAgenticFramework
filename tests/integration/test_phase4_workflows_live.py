# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The phase 4 workflows gate (OpenAgenticFramework#412): a person builds, publishes, runs and
approves a workflow **in the browser**, and its agent step answers from a **real model**.

Never in CI, and not reached by ``unittest discover -s tests`` (this directory is not a package).
It runs on the host of a stack brought up by::

    OAF_FIRSTRUN_SUITE=phase4 OAF_FIRSTRUN_PROJECT=<yours> OAF_FIRSTRUN_KEEP=1 scripts/first_run.sh
    OAF_LIVE=1 OAF_LIVE_KEEP_DIR=~/.oaf-firstrun/<yours> OAF_LIVE_KEY=$(cat ~/.oaf-live-key) \
      python3 -I tests/integration/test_phase4_workflows_live.py

``OAF_FIRSTRUN_KEEP=1`` is not a convenience: the admin's sign-in (email, password, two-factor
secret) is written to the 0600 ``admin.txt`` under the kept directory **only** under ``KEEP``, and
the phase 4 handoff carries an API key but no sign-in. A browser cannot be a real user without it.

**Why this exists when three tests already look like it.**
``tests/integration/test_phase4_workflows.py`` drives the same flows through the **API** against the
**model stub**; ``oaf-ui``'s Playwright specs drive the real screens against **planted data**; the
phase 4 setup (``e2e/phase4/``) is a real browser doing the **install**. The gate is the
combination none of them is: a fresh install, a real model, and the workflow driven in the browser.

**What the two halves each claim.** ``live_workflow_browser.py`` asserts what the pages must show:
the builder saved and published, the run's canvas lit up, the approval was answerable, the run
ended ``succeeded``. This file then asserts through the API what actually happened: the run, its
steps, the agent step's own output, and that the answer carries the marker only the real model
could have produced. A green page and a correct run are two different claims, and the second one is
the one a defect hides in.

**The marker.** The agent is told to answer with one word built here out of a random hex string. The
model stub answers a fixed sentence, so an answer carrying the marker cannot have come from it --
which is what stops this test passing against the stub if the provider is ever mis-wired. The
control is explicit: the stub's own answer is asserted **absent**.

Settings, from the environment:
  OAF_LIVE=1              opt in; without it the test prints NOT RUN and skips
  OAF_LIVE_KEEP_DIR       the kept stack's directory (admin.txt, stack.env, teardown.sh)
  OAF_LIVE_KEY            a tenant test key for the provider (never an argument, never logged)
  OAF_LIVE_PROVIDER       the provider kind, default `openrouter` (the key on this fleet)
  OAF_LIVE_MODEL          the model, in the provider's spelling; else its first listed one
  OAF_LIVE_HOST           the provider's host for the egress allowlist, when the kind is not known

The admin's session is refreshed on a 401 rather than captured once: see ``_call``.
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
ENGINE = {"engine_id": "minimal", "version": "0.3.0"}
HOOK_KEY_HEADER = "OAF-Webhook-Key"
#: Each provider kind and the host its key may reach, as ``run_assistant_exit.py``'s ``LIVE_HOSTS``
#: has them. The default kind is **openrouter**, because that is what the key on this fleet is: the
#: plan (#58, comment 7053218638) says "the OpenRouter key on the runner host", and the file itself begins
#: ``sk-or-`` and not ``sk-ant-`` -- checked as a boolean against the published prefix, never by
#: reading the value. Leaving the kind at an ``anthropic`` default would admit api.anthropic.com to
#: the allowlist and then present an OpenRouter key to Anthropic, so the provider test would fail
#: for a reason that has nothing to do with the workflow under test.
HOSTS = {"openrouter": "openrouter.ai", "anthropic": "api.anthropic.com",
         "openai": "api.openai.com", "openai_compatible": os.environ.get("OAF_LIVE_HOST", "")}
#: No model name is written here. Two reasons, and the second is the stronger one:
#:
#: * a hardcoded model rots -- a delisted one makes this gate fail for a reason that is nobody's
#:   defect, and the operator running it knows better than this file which model to spend;
#: * the repository scans its own diffs for the names of AI tools, and a model identifier can
#:   contain one. Introducing the first such string into this repository would trip that scan for
#:   everyone afterwards, and the usual repair is to loosen the pattern until it stops scanning.
#:
#: So: ``OAF_LIVE_MODEL`` names the model, in the provider's own spelling (OpenRouter namespaces
#: its models, so a bare name will not resolve there). Without it the provider's first listed model
#: is used, and if the provider lists none the gate says so rather than guessing.
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}
#: The model stub's fixed answer: asserted ABSENT, so a mis-wired provider cannot pass this test.
STUB_SENTENCE = "This is the stub"
POLL_S = 2.0
RUN_BOUND_S = 420.0


@unittest.skipUnless(LIVE, "NOT RUN: set OAF_LIVE=1 and OAF_LIVE_KEY (a tenant test key); this "
                           "gate needs a real model and never runs in CI")
class WorkflowsLive(unittest.TestCase):
    """One test, because each step is the next one's precondition and a stack is expensive."""

    def setUp(self) -> None:
        keep = Path(os.environ["OAF_LIVE_KEEP_DIR"]).expanduser()
        self.assertTrue(keep.is_dir(), f"{keep} is not the kept stack's directory")
        env = _read_stack_env(keep)
        self.api = f"http://localhost:{env['OAF_API_PORT']}"
        self.ui = f"http://localhost:{env['OAF_UI_PORT']}"
        self.admin = _read_admin(keep)
        self.marker = f"zarquon{uuid.uuid4().hex[:6]}"
        self.refreshes = 0
        self._wait_ready(180)
        self.bearer = self._sign_in()
        self.tenant = self._ok("GET", "/v1/tenant")["id"]

    # ------------------------------------------------------------------ the API, as the UI calls it

    def _call(self, method: str, path: str, body: object | None = None,
              headers: dict[str, str] | None = None, bearer: bool = True,
              _retried: bool = False) -> tuple[int, object]:
        """One call. **A 401 on a bearer call signs in again and retries, once.**

        An access token's ``expires_at`` is issue + ``access_token_minutes``, 1 to 15, default 15
        (ADR 0009 point 1, amended 2026-11-05). This test outlives that window easily: a real
        model's turn, two browser steps and a run that waits for a person. A session captured in
        ``setUp`` and never refreshed makes every later call answer ``401
        auth.unauthenticated`` -- and the failure lands on whatever check happened to be past the
        fifteenth minute, which reads as a defect in the thing under test rather than in the
        harness. That is exactly how it presented in the phase 3 exit suite on 20 Nov 2026: four
        failures, one cause, and the checks that passed were simply the ones inside the window.

        Retried **once**: a second 401 is a real authentication failure and is returned as one, so
        this cannot turn a genuine auth defect into an endless loop of sign-ins.

        **Why a full re-sign-in is safe here, and what would break it.** This renews by signing in
        again, second factor included, rather than by renewing a cookie. ``totp.fresh()`` returns
        the **current** 30-second window's code (it waits only when under five seconds remain), so
        two sign-ins inside one window submit the *same* code, and a platform that refuses a
        replayed code would refuse the second. That cannot happen on this path because a renewal
        fires only on a 401, which is at least ``access_token_minutes`` after the previous sign-in
        -- safe by arithmetic, not by construction. **Moving this to a timer would break it**, and a
        timer is the obvious-looking design, so it is written down rather than left to be
        rediscovered.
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
        """Wait for `/readyz` and a tenant read, as the API-driven suite's `wait_ready` does.

        **Why this gate needs it:** the install's own phase 4 suite **restarts the api and the
        orchestrator** for its resume check, near the end of its run, and this gate starts
        immediately afterwards. An API that answers is not the whole platform: pass 9 published a
        workflow and its webhook answered `503 platform.unavailable` with the box at 24 GiB free
        and load 1.4, so it was settling, not starving.
        """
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
        """A provider on the real key, its host admitted for this tenant, and a model to use."""
        kind = os.environ.get("OAF_LIVE_PROVIDER", "openrouter")
        host = HOSTS.get(kind) or os.environ.get("OAF_LIVE_HOST", "")
        self.assertTrue(host, f"no host known for provider kind {kind}; set OAF_LIVE_HOST")
        current = self._ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
        if not any(e.get("target") == host and e.get("port") == 443 for e in current):
            entry = {"target": host, "port": 443, "tenants": [self.tenant],
                     "route_kinds": ["key_test", "provider"],
                     "reason": "Phase 4 workflows gate: the live provider's host"}
            self._ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})
        created = self._ok("POST", "/v1/providers",
                           {"kind": kind, "name": f"Live {uuid.uuid4().hex[:6]}",
                            "key": os.environ["OAF_LIVE_KEY"]})
        self._ok("POST", f"/v1/providers/{created['id']}/test")
        model = (os.environ.get("OAF_LIVE_MODEL")
                 or (created.get("models") or [{}])[0].get("name"))
        self.assertTrue(model, "the live provider lists no model; set OAF_LIVE_MODEL")
        return str(created["id"]), str(model)

    def _agent(self, provider_id: str, model: str) -> str:
        """A published agent on the real model, told to answer with this run's marker.

        The instruction is deliberately trivial: this gate is about the workflow reaching a real
        model and carrying its answer, not about the model's ability. A hard task here would make
        the gate flaky for a reason that is nobody's defect.
        """
        agent = self._ok("POST", "/v1/agents", {"name": f"Gate agent {uuid.uuid4().hex[:6]}"})
        drafted = self._ok("PATCH", f"/v1/agents/{agent['id']}", {
            "prompt": f"Reply with exactly this one word and nothing else: {self.marker}",
            "model": {"provider_id": provider_id, "model_name": model},
            "engine": ENGINE,
        }, {"If-Match": f'"{agent["revision"]}"'})
        self._ok("POST", f"/v1/agents/{agent['id']}/publish", None,
                 {"If-Match": f'"{drafted["revision"]}"'})
        return str(agent["id"])

    # ------------------------------------------------------------------ the browser

    def _browser(self, step: str, **extra: object) -> dict:
        cfg = {"step": step, "ui": self.ui, "email": self.admin["email"],
               "password": self.admin["password"], "otpauth": self.admin["otpauth"], **extra}
        script = ("set -e; python3 -m pip install -q --no-cache-dir --disable-pip-version-check "
                  "--require-hashes --only-binary :all: --target /tmp/pkgs -r /e2e/requirements.txt "
                  "</dev/null >&2; exec python3 -I /live/live_workflow_browser.py")
        done = subprocess.run(
            ["docker", "run", "--rm", "-i", "--name", f"gate-browser-{step}-{uuid.uuid4().hex[:6]}",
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
        self.assertEqual(done.returncode, 0, f"browser step {step}:\n{err[-4000:]}")
        return json.loads(done.stdout.decode().strip().splitlines()[-1])

    # ------------------------------------------------------------------ the run

    def _workflow_by_name(self, name: str) -> dict:
        page = self._ok("GET", "/v1/workflows?limit=200")
        mine = [w for w in page.get("items", []) if w.get("name") == name]
        self.assertEqual(len(mine), 1, f"the builder left {len(mine)} workflows named {name!r}")
        return mine[0]

    def _webhook(self, workflow_id: str) -> tuple[str, str]:
        page = self._ok("GET", "/v1/triggers?limit=200")
        mine = [t for t in page.get("items", [])
                if (t.get("target") or {}).get("kind") == "workflow"
                and t["target"].get("id") == workflow_id]
        self.assertEqual(len(mine), 1, f"publish made {len(mine)} triggers for {workflow_id}")
        trigger = mine[0]
        self.assertIs(trigger.get("enabled"), True, "the published workflow's trigger is disabled")
        secret = self._ok("POST", f"/v1/triggers/{trigger['id']}/rotate-secret", {}).get("secret")
        path = urllib.parse.urlparse(trigger.get("url") or "").path
        self.assertTrue(secret, "the webhook trigger shows no key")
        self.assertTrue(path.startswith("/v1/hooks/"), f"the trigger's url is {trigger.get('url')!r}")
        return path, str(secret)

    def _wait(self, run_id: str, until, bound_s: float = RUN_BOUND_S) -> dict:
        """Wait for a run to satisfy `until`, and **say what it saw** when it does not.

        The run's status alone is not enough to act on: pass 13 waited 420s for the approval step
        and failed with `'waiting' after 420s`, which is both true and useless -- the run WAS
        waiting, and what did not match was this test's idea of the step's status. A wait that
        prints the steps it kept reading, and the run's events, names the mismatch instead.
        """
        deadline, last = time.monotonic() + bound_s, None
        while time.monotonic() < deadline:
            status, run = self._call("GET", f"/v1/runs/{run_id}")
            if status == 200 and isinstance(run, dict):
                last = run
                if until(run):
                    return run
                if run.get("status") in TERMINAL:
                    break
            time.sleep(POLL_S)
        steps = {node: step.get("status") for node, step in self._steps(run_id).items()}
        raise AssertionError(
            f"run {run_id}: {(last or {}).get('status')!r} after {bound_s:.0f}s "
            f"(reason {(last or {}).get('status_reason')!r}); steps {steps}; "
            f"{self._explain(run_id)}"
        )

    def _child_of(self, run_id: str) -> str:
        """The run this one started, from its own events (`child_run_id`).

        An `agent.published` node runs the agent as a **child run**, and that is where the model is
        called: the parent's step panel reads "Tokens: No model was called", correctly, because the
        parent step only waited. Anything about the model -- the answer, the tokens, the trace --
        is the child's.
        """
        status, page = self._call("GET", f"/v1/runs/{run_id}/events")
        if status != 200 or not isinstance(page, dict):
            return ""
        for event in page.get("items", []):
            payload = event.get("payload") or {}
            for key in ("child_run_id", "child_id"):
                child = payload.get(key)
                if isinstance(child, str) and child:
                    return child
        return ""

    def _explain(self, run_id: str, depth: int = 0) -> str:
        """What a run's events say happened, and its children's: types, node ids and reasons only.

        A failed run answers the webhook with a 500 and a `run_id`, and nothing else — so without
        this a pass costs an install and reports only "the run failed". An event payload carries no
        credential, and only these three fields are read. The same shape as the API-driven suite's
        own `_explain`, because the question is identical.
        """
        status, page = self._call("GET", f"/v1/runs/{run_id}/events")
        if status != 200 or not isinstance(page, dict):
            return f"events of {run_id}: {status}"
        out, children = [], []
        for event in page.get("items", [])[:60]:
            payload = event.get("payload") or {}
            out.append((event.get("type"), payload.get("node_id"),
                        payload.get("reason") or payload.get("error") or payload.get("code")))
            for key in ("child_run_id", "child_id"):
                child = payload.get(key)
                if isinstance(child, str) and child not in children:
                    children.append(child)
        text = f"events of {run_id}: {out}"
        if depth < 2:
            for child in children[:3]:
                status, run = self._call("GET", f"/v1/runs/{child}")
                if isinstance(run, dict):
                    text += (f"; child {child} {run.get('status')} "
                             f"({run.get('status_reason')}) " + self._explain(child, depth + 1))
        return text

    def _steps(self, run_id: str) -> dict:
        page = self._ok("GET", f"/v1/runs/{run_id}/steps?limit=200")
        return {s["node_id"]: s for s in page.get("items", []) if s.get("node_id")}

    # ------------------------------------------------------------------ the gate

    def test_a_person_builds_and_approves_a_workflow_whose_agent_answers_from_a_real_model(self) -> None:
        provider_id, model = self._provider()
        print(f"gate: provider {provider_id} model {model}", flush=True)
        agent_id = self._agent(provider_id, model)

        name = f"Gate workflow {uuid.uuid4().hex[:6]}"
        # The task the connection passes the agent: a constant, because the builder has no sample
        # to pick a field from before the workflow's first run. The agent's own prompt is what
        # makes the answer checkable; this only has to be a message.
        built = self._browser("build", workflow_name=name, agent_id=agent_id,
                              approval_subject="Send the reply",
                              task="Answer with the one word your instructions name.")
        print(f"gate: the builder published at {built['url']}", flush=True)

        workflow = self._workflow_by_name(name)
        path, key = self._webhook(str(workflow["id"]))

        # **A 503 is retryable by contract and nothing else is.** M11's rule: "503 only when the
        # start is known not to have committed" -- so a retry cannot double-start a run, and a
        # caller that gives up on one has given up early. 429 is a limit and 4xx is a refusal;
        # neither is retried here. Bounded at three attempts, each reported.
        for attempt in (1, 2, 3):
            status, replied = self._call("POST", path, {"ask": "anything"},
                                         {HOOK_KEY_HEADER: key}, bearer=False)
            if status != 503:
                break
            print(f"gate: the hook answered 503 (attempt {attempt}); the start did not commit",
                  flush=True)
            time.sleep(5)
        if status not in (200, 201):
            # A failed run answers 500 with its run_id and nothing else; say what it did.
            started = replied.get("run_id") if isinstance(replied, dict) else None
            self.fail(f"POST {path}: {status} {json.dumps(replied)[:300]}"
                      + (f"\n{self._explain(str(started))}" if started else ""))

        runs = self._ok("GET", f"/v1/runs?workflow_id={workflow['id']}&limit=20").get("items", [])
        self.assertTrue(runs, "the webhook answered but no run was started")
        run_id = str(runs[0]["id"])
        # The run reaches its approval in seconds once the agent has answered, so this wait is
        # short: a long one here only delays the report of a mismatch.
        self._wait(run_id, lambda r: r.get("status") == "waiting", bound_s=180.0)

        child_id = self._child_of(run_id)
        self.assertTrue(child_id, "the agent node started no child run, so no model was called")
        print(f"gate: the agent ran as child {child_id}", flush=True)
        shown = self._browser("approve", run_id=run_id, nodes=list(built["nodes"]),
                              child_run_id=child_id)
        print(f"gate: the run, as the pages showed it: {json.dumps(shown)[:600]}", flush=True)

        run = self._wait(run_id, lambda r: r.get("status") == "succeeded")
        self.assertEqual(run.get("status"), "succeeded", run.get("status_reason"))
        steps = self._steps(run_id)
        self.assertEqual({n: steps.get(n, {}).get("status") for n in built["nodes"]},
                         {n: "succeeded" for n in built["nodes"]}, steps.keys())

        # The real model's answer, in the agent step's own output and on the page.
        # Through the API: the child run's own steps carry the model's answer.
        child = json.dumps(self._steps(child_id)) + json.dumps(self._ok("GET", f"/v1/runs/{child_id}"))
        self.assertIn(self.marker, child, "the child run does not carry the marker")
        agent_step = json.dumps(steps["published"])
        self.assertNotIn(STUB_SENTENCE, agent_step,
                         "the agent answered with the model stub's sentence: the workflow ran "
                         "against the stub, not the live provider, and this gate proves nothing")
        # The answer, on the page a person reads it from: the child run's own view.
        self.assertIn(self.marker, shown["child page"],
                      "the child run's page did not show the model's answer")
        self.assertNotIn("No model was called", shown["child page"],
                         "the child run's page says no model was called, so the answer did not "
                         "come from the live provider")
        # And the parent's step panel is asserted for what it does say: the step finished.
        self.assertIn("Done", shown["agent step"], shown["agent step"][:200])
        self.assertRegex(shown["asked"], re.compile("Send the reply", re.I))
        # **Two vocabularies, deliberately asserted apart.** The canvas marks a finished node
        # `data-state="done"`; the API calls a finished step `succeeded`, and the run itself
        # `succeeded` (`run-status`). Mixing them is how this read `'done' != 'succeeded'` on a run
        # that was entirely correct -- so the page is held to the page's word and the API to its
        # own, and every node is checked rather than just the approval.
        self.assertEqual(shown["states"], {node: "done" for node in built["nodes"]},
                         shown["states"])
        # Not an assertion, a fact worth printing: how many times this run outlived a session. A
        # zero here on a run over fifteen minutes would mean the refresh never fired and something
        # else is keeping the session alive, which is worth knowing before trusting the next run.
        print(f"gate: signed in again {self.refreshes} time(s) during the run", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
