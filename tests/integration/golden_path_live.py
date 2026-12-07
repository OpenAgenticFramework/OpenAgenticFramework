# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The golden path: a ten-minute live check of a kept install, run before a tester is upgraded.

It replaces the 30-60 minute live suites as the per-batch check. It drives the public API only
(stdlib ``urllib``, no browser), with a **real model**, and stops at the first failure:

1. sign in (password, then the second factor);
2. a provider on the live key, its host admitted, and the model defaults set to it with no
   fallback. This rewrites the install's model defaults (they stay pointed at the new provider,
   with an empty fallback list), which is why it runs only against a throwaway stack;
3. the assistant answers one message in a ``build_agent`` conversation (a failed assistant run
   prints its ``run.engine.failed`` payload -- the check that would have caught 27 Nov's
   ``CodeMismatch``);
4. an agent built and published through the API, and a run of it that succeeds with the real
   model's answer;
5. a webhook workflow published through the API, called with its key (200 and the greeting) and
   without it (401);
6. only with ``--yolo``: "act without asking" on, the assistant builds and publishes a tiny agent
   with no pending action left open, and the setting turned off again whatever happened;
7. only with ``--workflow`` (OpenAgenticFramework#628): in a ``build_workflow`` conversation with
   *Build and publish without asking* on, the assistant builds "Hacker News feed -> published agent
   -> code -> artifact" from one request, and **the first test run of that workflow succeeds** --
   no hand edits -- and the workflow is published. The step adds the feed's host to the egress
   allowlist for watcher fetches. It fails when the build makes more than one workflow.

Step 5 tests its workflow before publishing: a workflow is published only after a passing test of
what is published (M08 publish step 10b, OpenAgenticFramework#628).

Never in CI, and not reached by ``unittest discover -s tests`` (this directory is not a package).
Run it on the host of a stack kept by ``scripts/first_run.sh``::

    OAF_FIRSTRUN_PROJECT=<yours> OAF_FIRSTRUN_KEEP=1 scripts/first_run.sh
    OAF_LIVE_KEEP_DIR=~/.oaf-firstrun/<yours> OAF_LIVE_KEY="$(cat ~/.oaf-live-key)" \\
      OAF_LIVE_MODEL=<model> python3 -I tests/integration/golden_path_live.py [--yolo] [--workflow]

Settings, from the environment:
  OAF_LIVE_KEEP_DIR   the kept stack's directory (admin.txt, stack.env)
  OAF_LIVE_KEY        a tenant test key for the provider (environment only; never printed)
  OAF_LIVE_MODEL      the model, in the provider's spelling; else its first listed one
  OAF_LIVE_PROVIDER   the provider kind, default ``openrouter`` (the key on this fleet)
  OAF_LIVE_HOST       the provider's host for the egress allowlist, when the kind is unknown

Each step prints ``PASS`` or ``FAIL`` with its time; the exit status is 0 only when every step
passed, 1 on the first failure, 2 when the settings are missing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "e2e" / "first_run"))

from totp import from_uri  # noqa: E402

HOSTS = {"openrouter": "openrouter.ai", "anthropic": "api.anthropic.com",
         "openai": "api.openai.com", "openai_compatible": os.environ.get("OAF_LIVE_HOST", "")}
#: The engine an agent gets when it is created with none (as the phase 4 live suite pins it).
ENGINE = {"engine_id": "minimal", "version": "0.3.0"}
HOOK_KEY_HEADER = "OAF-Webhook-Key"
#: Every answer of the install's model stub starts with one of these; a real model's never does.
STUB_SHAPES = ("STUB-ANSWER:", "ASSISTANT-TOOL-RAN:", "ASSISTANT-TOOL-FAILED:")
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}
POLL_S = 2.0
READY_BOUND_S = 60
ALLOWLIST_SETTLE_S = 60
ASSISTANT_BOUND_S = 180
RUN_BOUND_S = 180
TRIGGER_BOUND_S = 30
WEBHOOK_TIMEOUT_S = 30
YOLO_BOUND_S = 360
WORKFLOW_BOUND_S = 900
LAST_TEST_BOUND_S = 60
FEED_URL = "https://news.ycombinator.com/rss"
FEED_HOST = "news.ycombinator.com"
WORKFLOW_PROMPT = (
    "Build a workflow named exactly \"{name}\": watch the Hacker News front page RSS feed "
    f"({FEED_URL}). For each new story, a published agent classifies it into exactly one of AI, "
    "programming, security, business or other, and answers with that one word only. Then a code "
    "step makes the JSON object {{\"stories\": [{{\"title\": ..., \"link\": ..., "
    "\"topic\": ...}}]}} from the story and the agent's answer (topic is that one word). Then save "
    "that JSON as an artifact named digest.json. Test it with the feed's newest story, fix "
    "whatever fails, and publish it once a test passes. Do not ask me anything."
)
TOPICS = {"ai", "programming", "security", "business", "other"}
SETTLE_BOUND_S = 60
ASSISTANT_PROMPT = "Reply with the single word ready. Do not create or change anything."


class StepFailed(Exception):
    pass


def check(cond: object, message: str) -> None:
    if not cond:
        raise StepFailed(message)


def _read_kv(path: Path, pattern: str) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        m = re.match(pattern, line)
        if m:
            out[m.group(1)] = m.group(2).strip("'\"")
    return out


class Api:
    """The API as the UI calls it, under the admin's session. A 401 signs in again, once."""

    def __init__(self, keep: Path) -> None:
        env = _read_kv(keep / "stack.env", r"export (\w+)=(.*)$")
        self.admin = _read_kv(keep / "admin.txt", r"(email|password|otpauth): (.*)$")
        check(env.get("OAF_API_PORT") and env.get("OAF_UI_PORT"), f"{keep}/stack.env names no ports")
        check(len(self.admin) == 3, f"{keep}/admin.txt lacks email, password or otpauth")
        self.base = f"http://localhost:{env['OAF_API_PORT']}"
        self.ui = f"http://localhost:{env['OAF_UI_PORT']}"
        self.bearer: str | None = None

    def call(self, method: str, path: str, body: object | None = None,
             headers: dict[str, str] | None = None, bearer: bool = True,
             timeout: float = 30, _retried: bool = False) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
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
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            raise StepFailed(f"{method} {path.split('?')[0]}: could not reach the API: "
                             f"{type(exc).__name__}") from None
        if status == 401 and bearer and not _retried:
            self.sign_in()
            return self.call(method, path, body, headers, bearer, timeout, _retried=True)
        try:
            return status, (json.loads(raw) if raw else None)
        except ValueError:
            return status, None

    def ok(self, method: str, path: str, body: object | None = None,
           headers: dict[str, str] | None = None, bearer: bool = True) -> dict:
        status, out = self.call(method, path, body, headers, bearer)
        code = out.get("error", {}).get("code") if isinstance(out, dict) else None
        check(status < 300, f"{method} {path.split('?')[0]}: {status} {code}")
        return out if isinstance(out, dict) else {}

    def sign_in(self) -> None:
        self.bearer = None
        first = self.ok("POST", "/v1/auth/login/password",
                        {"email": self.admin["email"], "password": self.admin["password"]},
                        bearer=False)
        if "access_token" not in first:
            totp = from_uri(self.admin["otpauth"])
            body = {"attempt_id": first["attempt_id"], "code": totp.fresh()}
            status, done = self.call("POST", "/v1/auth/login/second-factor", body, bearer=False)
            if status == 401:
                # A code is accepted once: a sign-in by anyone else in this 30 s period (another
                # script on the same admin, a person in the browser) spends it, and this one is
                # refused `auth.second_factor_invalid`. The next period's code is not spent.
                time.sleep(totp.seconds_left(time.time()) + 1)
                body["code"] = totp.fresh()
                status, done = self.call("POST", "/v1/auth/login/second-factor", body,
                                         bearer=False)
            code = done.get("error", {}).get("code") if isinstance(done, dict) else None
            check(status < 300 and isinstance(done, dict),
                  f"POST /v1/auth/login/second-factor: {status} {code}")
            first = done
        check(first.get("access_token"), "sign-in answered no access token")
        self.bearer = str(first["access_token"])

    def wait_ready(self, bound_s: float) -> None:
        deadline = time.monotonic() + bound_s
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(self.base + "/readyz", timeout=3) as resp:
                    if resp.status == 200:
                        return
            except OSError:
                pass
            time.sleep(1)
        raise StepFailed(f"{self.base}/readyz was not 200 within {bound_s:g}s")

    def events(self, run_id: str) -> list[dict]:
        out, after = [], None
        for _ in range(50):
            status, page = self.call("GET", f"/v1/runs/{run_id}/events?limit=200"
                                     + (f"&after={after}" if after else ""))
            check(status == 200 and isinstance(page, dict), f"GET /v1/runs/<id>/events: {status}")
            items = page.get("items", [])
            if not items:
                return out
            out.extend(items)
            after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
        raise StepFailed(f"run {run_id}: more than 50 pages of events")

    def wait_run(self, run_id: str, bound_s: float) -> dict:
        deadline, last = time.monotonic() + bound_s, {}
        while time.monotonic() < deadline:
            status, run = self.call("GET", f"/v1/runs/{run_id}")
            if status == 200 and isinstance(run, dict):
                last = run
                if run.get("status") in TERMINAL:
                    return run
            time.sleep(POLL_S)
        raise StepFailed(f"run {run_id} still {last.get('status')!r} after {bound_s:g}s")

    def cancel(self, run_id: str | None) -> None:
        """End an assistant run: it stays up for the next message, and the next conversation
        queues behind it. Said, never raised, so it cannot replace a step's own outcome."""
        if run_id:
            status, _ = self.call("POST", f"/v1/runs/{run_id}/cancel", {})
            if status not in (200, 202, 409):
                print(f"  note: cancelling run {run_id} answered {status}", flush=True)


class GoldenPath:
    def __init__(self, api: Api, key: str) -> None:
        self.api = api
        self.key = key
        self.tag = uuid.uuid4().hex[:6]
        self.provider_id = ""
        self.model = ""

    # 1 ----------------------------------------------------------------------------------------
    def sign_in(self) -> str:
        self.api.wait_ready(READY_BOUND_S)
        self.api.sign_in()
        self.tenant = self.api.ok("GET", "/v1/tenant")["id"]
        return f"tenant {self.tenant}"

    # 2 ----------------------------------------------------------------------------------------
    def provider(self) -> str:
        kind = os.environ.get("OAF_LIVE_PROVIDER", "openrouter")
        host = HOSTS.get(kind) or os.environ.get("OAF_LIVE_HOST", "")
        check(host, f"no host known for provider kind {kind}; set OAF_LIVE_HOST")
        current = self.api.ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
        needed = {"key_test", "provider"}
        if not any(e.get("target") == host and e.get("port") == 443
                   and self.tenant in (e.get("tenants") or [])
                   and needed <= set(e.get("route_kinds") or []) for e in current):
            entry = {"target": host, "port": 443, "tenants": [self.tenant],
                     "route_kinds": ["key_test", "provider"],
                     "reason": "Golden path: the live provider's host"}
            self.api.ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})
        # A new allowlist entry reaches the egress path a few seconds after the PUT answers:
        # measured on a fresh install, the create right after it answered 502
        # `provider.unreachable` and the same create a minute later 201. So that one answer is
        # retried, within a bound; anything else fails at once.
        deadline = time.monotonic() + ALLOWLIST_SETTLE_S
        while True:
            status, created = self.api.call("POST", "/v1/providers",
                                            {"kind": kind, "name": f"Golden {self.tag}",
                                             "key": self.key})
            code = (created.get("error", {}).get("code") if isinstance(created, dict) else None)
            if status == 502 and code == "provider.unreachable" and time.monotonic() < deadline:
                time.sleep(3)
                continue
            check(status < 300 and isinstance(created, dict),
                  f"POST /v1/providers: {status} {code}")
            break
        tested = self.api.ok("POST", f"/v1/providers/{created['id']}/test")
        # Necessary, not sufficient: OpenRouter lists its models without checking the key, so a
        # rejected key passes this test and is caught by step 3's run.engine.failed instead.
        check(tested.get("ok") is True, f"the {kind} provider's key test failed "
                                      f"({tested.get('error_code')})")
        model = os.environ.get("OAF_LIVE_MODEL") or (created.get("models") or [{}])[0].get("name")
        check(model, "the live provider lists no model; set OAF_LIVE_MODEL")
        self.provider_id, self.model = str(created["id"]), str(model)
        ref = {"provider_id": self.provider_id, "model_name": self.model}
        # No fallback: with one, a rejected live key or a failing model can be answered by another
        # provider, and every later step would pass without the live provider having worked.
        self.api.ok("PUT", "/v1/model-defaults",
                    {"assistant_model": ref, "new_agent_model": ref, "fallback_order": []})
        return f"provider {self.provider_id} ({kind}, {self.model})"

    # 3 ----------------------------------------------------------------------------------------
    def _assistant_text(self, cid: str) -> list[str]:
        page = self.api.ok("GET", f"/v1/assistant/conversations/{cid}/turns?limit=200")
        out = []
        for turn in page.get("items", []):
            msg = turn.get("message") or {}
            if msg.get("role") == "assistant":
                text = " ".join(p.get("text", "") for p in msg.get("parts", [])
                                if p.get("type") == "text").strip()
                if text:
                    out.append(text)
        return out

    def _engine_failed(self, run_id: str) -> None:
        failed = [e for e in self.api.events(run_id) if e.get("type") == "run.engine.failed"]
        if failed:
            raise StepFailed(f"assistant run {run_id}: run.engine.failed "
                             f"{json.dumps(failed[-1].get('payload'))[:1500]}")

    def _converse(self, mode: str, text: str, bound_s: float, until) -> tuple[str, str]:
        """A conversation in ``mode``, one message, and a wait until ``until(cid, run_id)`` is
        true. Fails on run.engine.failed or a run that ends without ``until``. Returns the
        conversation and its run, and the caller cancels the run; on any failure here the run is
        cancelled before the failure is raised, so it cannot keep acting after the step failed."""
        conv = self.api.ok("POST", "/v1/assistant/conversations", {"mode": mode})
        cid, run_id = conv["id"], conv.get("run_id")
        try:
            sent = self.api.ok("POST", f"/v1/assistant/conversations/{cid}/messages",
                               {"text": text})
            run_id = run_id or sent.get("run_id")
            deadline = time.monotonic() + bound_s
            while time.monotonic() < deadline:
                if not run_id:
                    run_id = self.api.ok("GET", f"/v1/assistant/conversations/{cid}").get("run_id")
                if run_id:
                    self._engine_failed(run_id)
                    if until(cid, run_id):
                        return cid, run_id
                    status, run = self.api.call("GET", f"/v1/runs/{run_id}")
                    if isinstance(run, dict) and run.get("status") in TERMINAL:
                        if until(cid, run_id):
                            return cid, run_id
                        raise StepFailed(f"assistant run {run_id} ended {run.get('status')} "
                                         f"({run.get('status_reason')}) before it was done")
                time.sleep(POLL_S)
            raise StepFailed(f"conversation {cid} (run {run_id or '<none>'}) not done within "
                             f"{bound_s:g}s; last assistant text: "
                             f"{(self._assistant_text(cid) or ['<none>'])[-1][:300]!r}")
        except BaseException:
            try:
                self.api.cancel(run_id or self.api.ok(
                    "GET", f"/v1/assistant/conversations/{cid}").get("run_id"))
            except StepFailed as exc:
                print(f"  note: could not cancel conversation {cid}'s run: {exc}", flush=True)
            raise

    def assistant_answers(self) -> str:
        cid, run_id = self._converse("build_agent", ASSISTANT_PROMPT, ASSISTANT_BOUND_S,
                                     lambda c, r: bool(self._assistant_text(c)))
        try:
            answer = self._assistant_text(cid)[-1]
            check(not answer.startswith(STUB_SHAPES), f"the model stub answered: {answer[:160]!r}")
            return f"run {run_id} answered {answer[:60]!r}"
        finally:
            self.api.cancel(run_id)

    # 4 ----------------------------------------------------------------------------------------
    def agent_runs(self) -> str:
        marker = f"golden{uuid.uuid4().hex[:8]}"
        agent = self.api.ok("POST", "/v1/agents", {"name": f"Golden agent {self.tag}"})
        change: dict = {"prompt": f"Reply with exactly this one word and nothing else: {marker}",
                        "model": {"provider_id": self.provider_id, "model_name": self.model}}
        if not agent.get("engine"):
            change["engine"] = ENGINE
        drafted = self.api.ok("PATCH", f"/v1/agents/{agent['id']}", change,
                              {"If-Match": f'"{agent["revision"]}"'})
        version = self.api.ok("POST", f"/v1/agents/{agent['id']}/publish", None,
                              {"If-Match": f'"{drafted["revision"]}"'})
        v = version.get("version")
        v = v.get("version") if isinstance(v, dict) else v
        check(isinstance(v, int) and v >= 1, f"publish answered no version: {sorted(version)}")
        run = self.api.ok("POST", "/v1/runs",
                          {"definition": {"kind": "agent", "id": agent["id"], "version": v},
                           "input": {"message": "Go."}},
                          {"Idempotency-Key": str(uuid.uuid4())})
        done = self.api.wait_run(str(run["id"]), RUN_BOUND_S)
        check(done.get("status") == "succeeded",
              f"run {run['id']} {done.get('status')} ({done.get('status_reason')})")
        output = json.dumps(done.get("output") or {})
        check(not any(s in output for s in STUB_SHAPES), f"the model stub answered: {output[:200]}")
        check(marker in output, f"run {run['id']}'s output lacks {marker}: {output[:300]}")
        return f"agent {agent['id']} v{v}, run {run['id']} answered {marker}"

    # 5 ----------------------------------------------------------------------------------------
    def _hook(self, path: str, key: str | None, body: dict) -> tuple[int, object]:
        req = urllib.request.Request(self.api.base + path, data=json.dumps(body).encode(),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        if key is not None:
            req.add_header(HOOK_KEY_HEADER, key)
        try:
            with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT_S + 30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            raise StepFailed(f"POST /v1/hooks/<token>: could not reach the API: "
                             f"{type(exc).__name__}") from None
        try:
            return status, (json.loads(raw) if raw else {})
        except ValueError:
            return status, raw[:200]

    def webhook(self) -> str:
        greeting = f"hello from golden {self.tag}"

        def node(nid, slug, settings, x):
            return {"id": nid, "kind": {"slug": slug, "version": 1}, "settings": settings,
                    "mode": "all_items", "position": {"x": x, "y": 0}}

        graph = {
            "nodes": [
                node("hook", "trigger.webhook", {"auth_mode": "header_key",
                                                 "response_mode": "with_result",
                                                 "timeout_s": WEBHOOK_TIMEOUT_S}, 0),
                node("reply", "output.respond_webhook",
                     {"status": 200, "headers": {"Content-Type": "application/json"},
                      "body": json.dumps({"greeting": greeting})}, 200),
            ],
            "edges": [{"from_node": "hook", "from_port": "main", "to_node": "reply",
                       "to_port": "main"}],
        }
        created = self.api.ok("POST", "/v1/workflows",
                              {"name": f"Golden greeting {self.tag}", "graph": graph})
        wf = created.get("workflow", created)
        problems = created.get("problems") or wf.get("problems")
        check(not problems, f"the draft has graph problems: {problems}")
        # Publish needs a passing test of the draft (M08 step 10b, OpenAgenticFramework#628).
        self._pass_a_test(wf["id"], {"who": "golden"})
        wf = self._workflow(wf["id"])
        self.api.ok("POST", f"/v1/workflows/{wf['id']}/publish", {},
                    {"If-Match": f'"{wf["revision"]}"'})
        deadline, mine = time.monotonic() + TRIGGER_BOUND_S, []
        while time.monotonic() < deadline:
            page = self.api.ok("GET", "/v1/triggers?limit=200")
            mine = [t for t in page.get("items", [])
                    if (t.get("target") or {}).get("kind") == "workflow"
                    and t["target"].get("id") == wf["id"]]
            if mine:
                break
            time.sleep(1)
        check(len(mine) == 1, f"publish made {len(mine)} triggers for workflow {wf['id']}")
        trigger = mine[0]
        check(trigger.get("enabled") is True, "the published workflow's trigger is disabled")
        secret = self.api.ok("POST", f"/v1/triggers/{trigger['id']}/rotate-secret", {}).get("secret")
        path = urllib.parse.urlparse(trigger.get("url") or "").path
        check(secret, "the webhook trigger shows no key")
        check(path.startswith("/v1/hooks/"), f"the trigger's url is {trigger.get('url')!r}")
        status, body = self._hook(path, str(secret), {"who": "golden"})
        check(status == 200 and body == {"greeting": greeting},
              f"signed call: {status} {json.dumps(body)[:300] if not isinstance(body, bytes) else body}")
        status, body = self._hook(path, None, {"who": "golden"})
        check(status == 401, f"unsigned call: {status}, not 401")
        return f"workflow {wf['id']}: signed 200 with the greeting, unsigned 401"

    def _workflow(self, wf_id: str) -> dict:
        found = self.api.ok("GET", f"/v1/workflows/{wf_id}")
        return found.get("workflow", found)

    def _file_json(self, file_id: str) -> object:
        """A file's bytes, read through its signed download link, parsed as JSON."""
        link = self.api.ok("POST", f"/v1/files/{file_id}/download-link", {})
        url = str(link.get("url") or "")
        check(url, f"file {file_id}: no download link")
        if url.startswith("/"):
            url = self.api.base + url
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                raw = resp.read()
        except (urllib.error.URLError, OSError) as exc:
            raise StepFailed(f"file {file_id}: download failed: {type(exc).__name__}") from None
        try:
            return json.loads(raw)
        except ValueError:
            raise StepFailed(f"file {file_id} is not JSON: {raw[:200]!r}") from None

    def _pass_a_test(self, wf_id: str, given: dict) -> None:
        """A test run of the draft with ``given`` that succeeds, and the draft's ``last_test``
        showing it passed (written by the run-end job a moment after the run ends). An install
        whose workflow answers no ``last_test`` (before OpenAgenticFramework#628) only needs the
        run."""
        started = self.api.ok("POST", f"/v1/workflows/{wf_id}/test-runs", {"input": given})
        run_id = str(started["run_id"])
        done = self.api.wait_run(run_id, RUN_BOUND_S)
        check(done.get("status") == "succeeded",
              f"test run {run_id} {done.get('status')} ({done.get('status_reason')})")
        deadline = time.monotonic() + LAST_TEST_BOUND_S
        while True:
            wf = self._workflow(wf_id)
            if "last_test" not in wf:
                return
            last = wf.get("last_test") or {}
            if last.get("run_id") == run_id and last.get("outcome") == "passed":
                return
            check(time.monotonic() < deadline,
                  f"workflow {wf_id}'s last_test is {last} {LAST_TEST_BOUND_S}s after run "
                  f"{run_id} succeeded")
            time.sleep(POLL_S)

    # 7 ----------------------------------------------------------------------------------------
    def _allow_feed(self) -> None:
        current = self.api.ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
        if any(e.get("target") == FEED_HOST and e.get("port") == 443
               and self.tenant in (e.get("tenants") or [])
               and "watcher" in (e.get("route_kinds") or []) for e in current):
            return
        entry = {"target": FEED_HOST, "port": 443, "tenants": [self.tenant],
                 "route_kinds": ["watcher"], "reason": "Golden path: the Hacker News feed"}
        self.api.ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})

    def workflow_first_test(self) -> str:
        """The assistant builds the Hacker News classifier digest from one request; the first test
        run of the workflow it made succeeds, and the workflow is published."""
        self._allow_feed()
        name = f"Golden digest {self.tag}"
        conv = self.api.ok("POST", "/v1/assistant/conversations", {"mode": "build_workflow"})
        cid, run_id = conv["id"], conv.get("run_id")
        made: dict = {}

        def workflows_made() -> list[str]:
            changes = self.api.ok("GET", f"/v1/assistant/changes?conversation_id={cid}&limit=200")
            return sorted({c["target_id"] for c in changes.get("items", [])
                           if c.get("target_kind") == "workflow" and c.get("target_id")
                           and c.get("operation_id") == "createWorkflow"})

        try:
            # This build only: the assistant publishes its own new workflow without a card.
            self.api.ok("PUT", f"/v1/assistant/conversations/{cid}/settings",
                        {"build_without_asking": True})
            sent = self.api.ok("POST", f"/v1/assistant/conversations/{cid}/messages",
                               {"text": WORKFLOW_PROMPT.format(name=name)})
            run_id = run_id or sent.get("run_id")
            deadline = time.monotonic() + WORKFLOW_BOUND_S
            while time.monotonic() < deadline:
                if run_id:
                    self._engine_failed(run_id)
                ids = workflows_made()
                check(len(ids) <= 1, f"conversation {cid} created {len(ids)} workflows: {ids}")
                if ids:
                    wf = self._workflow(ids[0])
                    if wf.get("published_version"):
                        made.update(wf)
                        break
                if run_id:
                    status, run = self.api.call("GET", f"/v1/runs/{run_id}")
                    if isinstance(run, dict) and run.get("status") in TERMINAL:
                        raise StepFailed(f"assistant run {run_id} ended {run.get('status')} "
                                         "before the workflow was published")
                time.sleep(POLL_S * 3)
            check(made, f"conversation {cid}: no published workflow within {WORKFLOW_BOUND_S}s; "
                        f"last assistant text: "
                        f"{(self._assistant_text(cid) or ['<none>'])[-1][:300]!r}")
            wf_id = str(made["id"])
            # Watch a little longer: a second create or a failed engine after the publish still
            # fails the build.
            time.sleep(POLL_S * 5)
            if run_id:
                self._engine_failed(run_id)
            ids = workflows_made()
            check(ids == [wf_id], f"conversation {cid} created workflows {ids}, not only {wf_id}")
            # What was published is the digest asked for: the four kinds of step.
            version = self.api.ok(
                "GET", f"/v1/workflows/{wf_id}/versions/{made.get('published_version')}")
            frozen = version.get("frozen") or {}
            kinds = {(n.get("kind") or {}).get("slug")
                     for n in frozen.get("nodes", [])}
            wanted = {"trigger.watcher", "agent.published", "data.code", "output.artifact"}
            check(wanted <= kinds, f"workflow {wf_id}'s published version lacks "
                                   f"{sorted(wanted - kinds)} (has {sorted(k for k in kinds if k)})")
            check(_connected_in_order(frozen, ["trigger.watcher", "agent.published", "data.code",
                                               "output.artifact"]),
                  f"workflow {wf_id}'s published edges do not lead watcher -> agent -> code -> "
                  f"artifact: {frozen.get('edges')}")
            # The test that let it publish ran what is published: the draft's latest completed
            # test passed, and the draft is the published version (no unpublished change).
            now = self._workflow(wf_id)
            if "last_test" in now:
                last = now.get("last_test") or {}
                check(last.get("outcome") == "passed" and now.get("unpublished_changes") is False,
                      f"workflow {wf_id}: the published version's latest test is {last}, "
                      f"unpublished changes {now.get('unpublished_changes')}")
            page = self.api.ok("GET", f"/v1/runs?workflow_id={urllib.parse.quote(wf_id)}&limit=200")
            tests = sorted((r for r in page.get("items", []) if r.get("test")),
                           key=lambda r: r.get("started_at") or "")
            check(tests, f"workflow {wf_id} was published with no test run")
            first = tests[0]
            check(first.get("status") == "succeeded",
                  f"workflow {wf_id}'s first test run {first.get('id')} "
                  f"{first.get('status')}; {len(tests)} test run(s) in all")
            ran = self.api.ok("GET", f"/v1/runs/{first['id']}")
            produced = ((ran.get("output") or {}).get("produced") or {}).get("file_ids") or []
            check(produced, f"workflow {wf_id}'s first test run {first['id']} produced no artifact")
            digest = self._file_json(str(produced[0]))
            stories = digest.get("stories") if isinstance(digest, dict) else None
            check(isinstance(stories, list) and stories,
                  f"the artifact {produced[0]} has no stories: {str(digest)[:300]}")
            bad = [s for s in stories if not isinstance(s, dict) or not s.get("title")
                   or str(s.get("topic", "")).strip().lower() not in TOPICS]
            check(not bad, f"the artifact {produced[0]} has stories without a title or a known "
                           f"topic: {str(bad)[:300]}")
            return (f"workflow {wf_id} v{made.get('published_version')}: first test run "
                    f"{first.get('id')} succeeded ({len(tests)} test run(s)), built by run {run_id}")
        finally:
            try:
                self.api.cancel(run_id)
            except StepFailed as exc:
                print(f"  note: could not cancel conversation {cid}'s run: {exc}", flush=True)

    # 6 ----------------------------------------------------------------------------------------
    def yolo(self) -> str:
        name = f"Golden yolo {self.tag}"
        prompt = (f"Build an agent named exactly \"{name}\" whose only job is to reply with the "
                  "word hello. Use the default model and no tools, connections or knowledge. "
                  "Do not ask me anything: publish it as soon as it is built.")
        built: dict = {}

        def published(cid: str, _run: str) -> bool:
            changes = self.api.ok("GET", f"/v1/assistant/changes?conversation_id={cid}&limit=200")
            ids = [c["target_id"] for c in changes.get("items", [])
                   if c.get("target_kind") == "agent" and c.get("target_id")]
            for agent_id in ids:
                agent = self.api.ok("GET", f"/v1/agents/{agent_id}")
                if agent.get("current_version"):
                    built.update(agent)
                    return True
            return False

        failure: BaseException | None = None
        try:
            # Inside the try: a PUT the server applied but whose answer was lost still gets the
            # turn-off below.
            self.api.ok("PUT", "/v1/assistant/settings", {"act_without_asking": True})
            cid, run_id = self._converse("build_agent", prompt, YOLO_BOUND_S, published)
            # Count only once the run has settled: counted while it is still active, an action
            # it creates after the query is missed. And count every status but `approved`, not
            # only `open`: cancelling a run may close its open actions as cancelled, which would
            # hide them. `approved` is what act-without-asking itself leaves -- measured, the
            # publish is recorded as an `assistant_change` action already approved -- and nobody
            # here approves anything, so any other status is an action that waited on a person.
            self.api.cancel(run_id)
            settled = self.api.wait_run(run_id, SETTLE_BOUND_S)
            page = self.api.ok("GET", f"/v1/pending-actions?run_id={run_id}&limit=50")
            items = page.get("items", [])
            asked = [(a.get("kind"), a.get("status"), a.get("subject"))
                     for a in items if a.get("status") != "approved"]
            check(not asked, f"assistant run {run_id} left {len(asked)} pending action(s) not "
                             f"applied with act-without-asking on: {asked[:5]}")
            return (f"agent {built.get('id')} published by run {run_id} (settled "
                    f"{settled.get('status')}); {len(items)} action(s), all applied without "
                    "asking, none open")
        except BaseException as exc:
            failure = exc
            raise
        finally:
            # Always, and a setting that is not confirmed off fails the step: a kept install
            # must never be left acting without asking because this check ran.
            try:
                status, body = self.api.call("PUT", "/v1/assistant/settings",
                                             {"act_without_asking": False})
                off = (status < 300 and isinstance(body, dict)
                       and body.get("act_without_asking") is False)
                why = f"{status}"
            except StepFailed as exc:
                off, why = False, str(exc)
            print(f"  act-without-asking turned off: {'yes' if off else 'NO'} ({why})", flush=True)
            if not off:
                msg = (f"act-without-asking could NOT be confirmed off ({why}); turn it off by "
                       "hand (PUT /v1/assistant/settings)")
                if failure is not None:
                    msg += f"; the step had already failed: {failure}"
                raise StepFailed(msg) from None


def _connected_in_order(frozen: dict, slugs: list[str]) -> bool:
    """Whether the graph has a path through a node of each kind in ``slugs``, in that order."""
    kind = {n.get("id"): (n.get("kind") or {}).get("slug") for n in frozen.get("nodes", [])}
    nexts: dict[str, set[str]] = {}
    for e in frozen.get("edges", []):
        nexts.setdefault(e.get("from_node"), set()).add(e.get("to_node"))

    def reaches(start: str, slug: str) -> set[str]:
        seen, todo, found = {start}, [start], set()
        while todo:
            for n in nexts.get(todo.pop(), ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
                    if kind.get(n) == slug:
                        found.add(n)
        return found

    frontier = {n for n, k in kind.items() if k == slugs[0]}
    for slug in slugs[1:]:
        frontier = set().union(*(reaches(n, slug) for n in frontier)) if frontier else set()
    return bool(frontier)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yolo", action="store_true",
                        help="also check the assistant building and publishing with "
                             "act-without-asking on (turned off again afterwards)")
    parser.add_argument("--workflow", action="store_true",
                        help="also check that the assistant builds the Hacker News classifier "
                             "digest and its first test run succeeds (OpenAgenticFramework#628)")
    args = parser.parse_args()
    key = os.environ.get("OAF_LIVE_KEY", "")
    keep_s = os.environ.get("OAF_LIVE_KEEP_DIR", "")
    if not key or not keep_s:
        print("NOT RUN: set OAF_LIVE_KEEP_DIR and OAF_LIVE_KEY", file=sys.stderr)
        return 2
    keep = Path(keep_s).expanduser()
    if not keep.is_dir():
        print(f"NOT RUN: {keep} is not a kept stack's directory", file=sys.stderr)
        return 2

    def redact(text: str) -> str:
        for secret in (key, *api.admin.values()):
            if secret:
                text = text.replace(secret, "[redacted]")
        return text

    try:
        api = Api(keep)
    except (StepFailed, OSError) as exc:
        print(f"NOT RUN: {exc}", file=sys.stderr)
        return 2
    path = GoldenPath(api, key)
    steps = [("sign in", path.sign_in), ("live provider", path.provider),
             ("the assistant answers", path.assistant_answers),
             ("agent built, published and run", path.agent_runs),
             ("webhook workflow", path.webhook)]
    if args.yolo:
        steps.append(("act without asking (--yolo)", path.yolo))
    if args.workflow:
        steps.append(("assistant-built workflow passes its first test (--workflow)",
                      path.workflow_first_test))
    started = time.monotonic()
    for n, (label, fn) in enumerate(steps, 1):
        t0 = time.monotonic()
        try:
            detail = fn()
        except (StepFailed, KeyError, TypeError, ValueError) as exc:
            took = time.monotonic() - t0
            print(f"FAIL {n}. {label} ({took:.1f}s): {redact(f'{type(exc).__name__}: {exc}')}",
                  flush=True)
            print(f"golden path: FAILED at step {n} after {time.monotonic() - started:.1f}s",
                  flush=True)
            return 1
        print(f"PASS {n}. {label} ({time.monotonic() - t0:.1f}s): {redact(detail)}", flush=True)
    print(f"golden path: PASSED {len(steps)} steps in {time.monotonic() - started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
