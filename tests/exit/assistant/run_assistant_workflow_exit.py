# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The assistant's workflow exit test (phase 4 plan Task 8b, OpenAgenticFramework#85, exit line 3),
against a live model on a real install.

    OAF_EXIT_KEEP_DIR=~/.oaf-firstrun/<project> OAF_LIVE_KEY=... OAF_LIVE_MODEL=... \
      python3 -I tests/exit/assistant/run_assistant_workflow_exit.py

Given the three descriptions in ``workflows/`` (adapted from oaf-engines'
``tests/assistant_tools/descriptions/``, which the CI version replays against a recorded model and
a fake platform), the assistant builds each workflow, every expression checks, and each workflow
passes the tests written for it. The phase 3 analogue is ``run_assistant_exit.py``, and this follows
it step for step; where it differs, it says why.

**Who acts.** Everything goes under the setup admin's **session** (signed in here from the kept
install's ``admin.txt``, second factor included): the assistant is admitted only under a person's
session (ruling R12), and the provider, the model defaults, the copy and its tests are that same
person's. A 401 signs in again and retries once, as ``test_phase4_workflows_live.py`` does.

For each description (a JSON front matter with ``name``, ``answers`` and ``tests``, then the
description itself), through the public API only:

1. ``createAssistantConversation`` in ``build_workflow`` mode (oaf-api#67), the description as the
   first message;
2. every assistant turn answered with the first unused canned answer whose ``match`` is found in
   it, else a go-ahead -- no human;
3. every pending action it asks for (its test runs and the publish, ``assistant_change``, and any
   ``tool_approval``) approved as the person; the build is done when the workflow it created
   (``listAssistantChanges``) is **published**;
4. **every expression checks**, two ways, both required: the published graph's own ``problems``
   list (M08's ``graph.validate``, read back with ``getWorkflow``) is empty, **and** every
   expression found in the graph's expression settings (the kernel's slot table, mirrored in
   ``SLOTS``; a holed text is checked hole by hole) is sent to ``checkExpression`` and comes back
   with no problem. A node kind this table does not know fails the line, because its expressions
   could not be enumerated;
5. **its own triggers start it** (OpenAgenticFramework#562): one enabled trigger per trigger node of
   the published version, each webhook called at its URL as an outside sender, and a manual start,
   each run read to ``succeeded`` (``fire_triggers``);
6. the tests: a published workflow is read-only and a test is a draft write, so they go on a copy
   (``copyWorkflow``, whose lock this caller then takes), are added (``createWorkflowTest``) and run
   (``runWorkflowTests``), and their recorded outcomes read (``listWorkflowTestResults``).

**The assistant tests before it publishes.** A workflow is published only after a passing test
of that version, or with a person's reason (#628, oaf-ui#158), so each description asks it to build,
test and publish, and its test-run requests are approved like any other. Its own test is the
platform's precondition, not the line's verdict: the tests that decide the line are the
description's, run by this script as the person on the published copy in step 6. Until #795 the
descriptions told it not to test, a workaround for oaf-api#594 (its test-run request refused
``run.child_not_pinned``), which is closed; with the gate in place that instruction left every
draft unpublishable.

**The test format.** A workflow run's own output is only its last node's items, so each test names
the node its assertions read (``node_id``; the assertions then see ``{"items": [...]}``): the
description names the nodes for that reason. The engines tests also assert that a branch did **not**
produce output (``not required``); a platform test on a node that never ran fails
``run.step_not_found`` rather than passing, so those are kept as ``absent_nodes``, checked by this
script from the same test run's steps (``listRunSteps``): no succeeded step with items for them.

**The input's shape is the entry's** (OpenAgenticFramework#768, #801). Only a run entering at a
``trigger.api`` or ``trigger.manual`` node splits ``{"items": [...]}`` into several items; a webhook,
schedule, watcher or email entry takes the input as one item. So a webhook description's test input
is the body one caller posts, unwrapped, and one test is one request; a description whose tests need
a batch (Daily digest) enters at ``trigger.api``. A schedule run carries only its ``slot``, so no
description may say a schedule hands in data.

Prints ``PASS <workflow>`` / ``FAIL <workflow> <why>`` per description, and last ``RESULT: PASS``,
``RESULT: FAIL -- <why>`` or ``RESULT: NOT RUN -- <why>``. Exits 0 only on PASS. The key goes in
``createProvider``'s body and nowhere else; it is never printed.
"""

from __future__ import annotations

import hashlib
import hmac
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

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DESCRIPTIONS = HERE / "workflows"
sys.path.insert(0, str(ROOT / "e2e" / "first_run"))

DEFAULT_BUDGET_S = 2400
REPORT_MARGIN_S = 60
MIN_SHARE_S = 120
WORKING_CAP_S = 1500
#: Kept back from each description's share for its expression checks and its tests: a test run
#: is one workflow run per test on the platform's own nodes, measured well under a minute. The
#: rest is the build's, because the build is where the time goes: every tool call the assistant
#: makes parks its run for a person's approval and resumes it in a fresh box (``tool_approval``),
#: about 25 to 40 s a call on 26 Nov, so a 30-call build is over ten minutes.
TEST_RESERVE_S = 150
TEST_BOUND_S = 300
STALL_S = 300
NUDGE_LIMIT = 10
POLL_S = 3
#: How long one call keeps retrying while the platform is away (`Api.call`).
OUTAGE_S = 180
TURN_PAGES = 50
EVENT_PAGES = 50
CATALOGUE_PAGES = 20
#: The go-ahead asks for a test before the publish, because the platform will not publish a draft
#: without a passing test of it (#628) and the assistant may not give a reason on a person's behalf.
#: It used to forbid a test run, for oaf-api#594, and built three drafts that could not be published
#: (#795).
GO_AHEAD = ("Yes, go ahead: build it, check every expression, test it, and publish it once its test "
            "passes.")
GO_AHEAD_PUBLISH = "Yes, the publish is approved: publish it now, using the approval I gave."
PROGRESS_TYPES = frozenset({
    "run.llm_call.started", "run.llm_call.completed",
    "run.tool_call.started", "run.tool_call.completed",
    "run.operation.intended", "run.operation.succeeded", "run.operation.failed",
    "run.pending_action.created", "run.engine.started",
})
ASK_TYPES = frozenset({"run.operation.intended", "run.pending_action.created"})
LIVE_HOSTS = {"anthropic": "api.anthropic.com", "openai": "api.openai.com", "openrouter": "openrouter.ai",
              "gemini": "generativelanguage.googleapis.com"}
DEFAULT_LIVE_PROVIDER = "openrouter"

#: Every node kind's expression settings, as oaf-kernel's ``CATALOGUE_V1`` declares them
#: (``oaf_kernel.workflows.node_kinds``, the ``expressions=`` of each kind). The API's
#: ``listNodeKinds`` leaves the slots out on purpose (they are ``graph.validate``'s business), so
#: they are mirrored here; a kind not listed fails rather than being read as having none.
SLOTS: dict[str, tuple[tuple[str, str], ...]] = {
    "trigger.manual": (), "trigger.webhook": (), "trigger.schedule": (), "trigger.watcher": (),
    "trigger.email": (), "trigger.api": (), "trigger.workflow": (),
    "agent.published": (("thread_key", "holed"),), "agent.quick": (),
    "logic.if": (("condition", "cel"),), "logic.switch": (("cases", "cel_list"),),
    "logic.loop": (), "logic.merge": (),
    "logic.wait": (("until", "cel"), ("event_key", "holed")), "logic.subworkflow": (),
    "logic.stop_error": (("message", "holed"),),
    "data.set": (("fields", "mapping"),), "data.map": (("fields", "mapping"),),
    "data.filter": (("keep", "cel"),), "data.sort": (("key", "cel"),),
    "data.aggregate": (("value", "cel"), ("group_by", "cel")), "data.code": (),
    "tool.call": (("args", "mapping"),),
    "human.approval": (("description", "holed"), ("deadline", "cel")),
    "human.form": (("description", "holed"), ("deadline", "cel")),
    "output.respond_webhook": (("body", "mapping_or_cel"),),
    "output.webhook": (("path", "holed"), ("body", "mapping")),
    "output.write_file": (("name", "holed"), ("content", "cel")),
    "output.artifact": (("name", "holed"), ("content", "cel")),
    "output.message": (("to", "holed"), ("subject", "holed"), ("body", "holed")),
}
HOLE = re.compile(r"\{\{(.*?)\}\}", re.S)


class Fail(Exception):
    """One description's failure, with the reason printed on its FAIL line."""


# ---------------------------------------------------------------------------- the API


class Api:
    """The admin's session. A 401 signs in again (second factor included) and retries once."""

    def __init__(self, url: str, ui: str, admin: dict[str, str]) -> None:
        self.url, self.ui, self._admin = url.rstrip("/"), ui.rstrip("/"), admin
        self._bearer = ""
        self.sign_ins = 0
        self.outages = 0

    def _raw(self, method: str, path: str, body: object | None, bearer: bool,
             headers: dict[str, str] | None = None) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method)
        if bearer:
            req.add_header("Authorization", f"Bearer {self._bearer}")
        else:
            req.add_header("X-OAF-Auth", "1")
        req.add_header("Origin", self.ui)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError:
            return 0, None
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    def sign_in(self) -> None:
        """Password, then the second factor. **A code is accepted once**: another session on the
        same kept install signing in inside the same 30 s window spends it, and this one is then
        ``auth.second_factor_invalid``. So a refused code waits for the next window and tries again,
        three attempts in all, each a fresh password step."""
        from totp import from_uri  # e2e/first_run/totp.py, standard library only

        totp = from_uri(self._admin["otpauth"])
        last = ""
        for attempt in range(3):
            status, first = self._raw("POST", "/v1/auth/login/password",
                                      {"email": self._admin["email"], "password": self._admin["password"]},
                                      bearer=False)
            if status != 200 or not isinstance(first, dict):
                raise RuntimeError(f"sign-in: {status} {_code(first)}")
            if "access_token" not in first:
                if attempt:
                    time.sleep(totp.seconds_left(time.time()) + 1.0)
                code = totp.fresh()
                status, first = self._raw("POST", "/v1/auth/login/second-factor",
                                          {"attempt_id": first.get("attempt_id"), "code": code}, bearer=False)
                if status != 200 or not isinstance(first, dict) or "access_token" not in first:
                    last = f"second factor: {status} {_code(first)}"
                    print(f"workflow exit: sign-in attempt {attempt + 1}: {last}", flush=True)
                    continue
            self._bearer = str(first["access_token"])
            self.sign_ins += 1
            return
        raise RuntimeError(f"{last} on 3 attempts")

    def call(self, method: str, path: str, body: object | None = None,
             headers: dict[str, str] | None = None) -> tuple[int, object]:
        """One call, retried while the platform is briefly away, and said each time.

        **Why a retry at all.** A kept install is shared: the restore drill on the same stack
        recreates its Postgres twice per run (a documented maintenance session), and every call in
        those seconds is a 500 ``platform.internal`` (connection refused) that says nothing about
        the assistant. Measured on 26 Nov: two whole passes lost that way in under five minutes.
        **What is retried:** no answer, 502 and 503 on any method (none of them committed), and a
        500 on a read only -- a write's 500 is returned, because whether it committed is unknown.
        Bounded at ``OUTAGE_S``; past it the last answer stands."""
        deadline = time.monotonic() + OUTAGE_S
        while True:
            status, out = self._raw(method, path, body, True, headers)
            if status == 401:
                self.sign_in()
                status, out = self._raw(method, path, body, True, headers)
            transient = status in (0, 502, 503) or (status == 500 and method == "GET")
            if not transient or time.monotonic() >= deadline:
                return status, out
            self.outages += 1
            print(f"workflow exit: {method} {path.split('?')[0]} answered {status} {_code(out)[:80]}; "
                  f"the platform is away, retrying", flush=True)
            time.sleep(5)

    def ok(self, method: str, path: str, body: object | None = None,
           expect: tuple[int, ...] = (200,), headers: dict[str, str] | None = None) -> dict:
        status, out = self.call(method, path, body, headers)
        if status not in expect:
            raise RuntimeError(f"{method} {path.split('?')[0]}: {status} {_code(out)}")
        return out if isinstance(out, dict) else {}


def _code(out: object) -> str:
    if isinstance(out, dict) and isinstance(out.get("error"), dict):
        err = out["error"]
        details = err.get("details")
        return f"{err.get('code')}" + (f" {json.dumps(details)[:300]}" if details else "")
    return ""


def wait_ready(api: Api, bound_s: float) -> None:
    deadline = time.monotonic() + bound_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(api.url + "/readyz", timeout=3) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
        time.sleep(2)
    raise RuntimeError(f"the platform was not ready within {bound_s:.0f} s")


# ---------------------------------------------------------------------------- the live model


def provider(api: Api, key: str) -> dict:
    """The live provider, its host admitted for this tenant, and the model defaults set to it (as
    ``run_assistant_exit.provider``)."""
    kind = os.environ.get("OAF_LIVE_PROVIDER") or DEFAULT_LIVE_PROVIDER
    host = os.environ.get("OAF_LIVE_HOST") or LIVE_HOSTS.get(kind)
    if not host:
        raise RuntimeError(f"no host known for provider kind {kind}; set OAF_LIVE_HOST")
    tenant = api.ok("GET", "/v1/tenant")
    current = api.ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
    if not any(e.get("target") == host and e.get("port") == 443 for e in current):
        entry = {"target": host, "port": 443, "tenants": [tenant["id"]], "route_kinds": ["key_test", "provider"],
                 "reason": "Assistant workflow exit test: the live provider's host"}
        api.ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})
    created = api.ok("POST", "/v1/providers", {"kind": kind, "name": f"Live {uuid.uuid4().hex[:6]}", "key": key},
                     expect=(200, 201))
    tested = api.ok("POST", f"/v1/providers/{created['id']}/test")
    if not tested.get("ok"):
        raise RuntimeError(f"the {kind} provider's key test failed ({tested.get('error_code')})")
    names: list[str] = []
    cursor = ""
    for _ in range(CATALOGUE_PAGES):
        query = "limit=100" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        page = api.ok("GET", f"/v1/providers/{created['id']}/models?{query}")
        names += [m["model_name"] for m in page.get("items", []) if isinstance(m, dict) and m.get("model_name")]
        cursor = page.get("next_cursor") or ""
        if not cursor:
            break
    if not names:
        raise RuntimeError(f"the {kind} provider passed its key test and lists no model")
    model = os.environ.get("OAF_LIVE_MODEL") or names[0]
    if model not in names:
        raise RuntimeError(f"OAF_LIVE_MODEL {model!r} is not in the {kind} provider's catalogue "
                           f"of {len(names)} model(s)")
    ref = {"provider_id": created["id"], "model_name": model}
    api.ok("PUT", "/v1/model-defaults", {"assistant_model": ref, "new_agent_model": ref, "fallback_order": []})
    return ref


# ---------------------------------------------------------------------------- the build


def load(path: Path) -> tuple[dict, str]:
    _, front, body = path.read_text().split("---\n", 2)
    return json.loads(front), body.strip()


def texts(turn: dict) -> str:
    msg = turn.get("message") or {}
    return " ".join(p.get("text", "") for p in msg.get("parts", []) if p.get("type") == "text")


def all_turns(api: Api, cid: str) -> list[dict]:
    items: list[dict] = []
    cursor = ""
    for _ in range(TURN_PAGES):
        query = "limit=200" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        page = api.ok("GET", f"/v1/assistant/conversations/{cid}/turns?{query}")
        items += page.get("items", [])
        cursor = page.get("next_cursor") or ""
        if not cursor:
            return items
    raise RuntimeError(f"conversation {cid} has more than {TURN_PAGES} pages of turns")


def built_workflow(api: Api, cid: str) -> str | None:
    """The workflow this conversation built: a ``build_workflow`` conversation starts with no
    target, so it is the one its recorded changes name (the oldest, the create)."""
    conv = api.ok("GET", f"/v1/assistant/conversations/{cid}")
    if conv.get("target_id"):
        return conv["target_id"]
    changes = api.ok("GET", f"/v1/assistant/changes?conversation_id={cid}&limit=200").get("items", [])
    found = [c["target_id"] for c in changes if c.get("target_kind") == "workflow" and c.get("target_id")]
    return found[-1] if found else None


class Progress:
    """What the conversation's run has done, from its own events (as ``run_assistant_exit``)."""

    def __init__(self) -> None:
        self.started = self._prev = time.monotonic()
        self.run_id = self.after = self.last_type = ""
        self.model_calls = self.tool_calls = self.asks = self.unreadable = 0
        self.quiet_s = 0.0

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def _new_events(self, api: Api) -> list[dict] | None:
        out: list[dict] = []
        for _ in range(EVENT_PAGES):
            query = f"?after={self.after}" if self.after else ""
            status, page = api.call("GET", f"/v1/runs/{self.run_id}/events{query}")
            if status != 200 or not isinstance(page, dict):
                return out or None
            items = page.get("items") or []
            if not items:
                return out
            last = items[-1]
            if last.get("epoch") is None or last.get("seq") is None:
                return out or None
            out += items
            self.after = f"{last['epoch']}.{last['seq']}"
        return out

    def look(self, api: Api, run_id: str | None) -> None:
        now = time.monotonic()
        if not run_id:
            self._prev = now
            return
        if run_id != self.run_id:
            self.run_id, self.after = run_id, ""
        events = self._new_events(api)
        if events is None:
            self.unreadable += 1
            self._prev = now
            return
        moved = False
        for event in events:
            kind = event.get("type")
            if kind in PROGRESS_TYPES:
                moved, self.last_type = True, kind
            if kind == "run.llm_call.started":
                self.model_calls += 1
            elif kind == "run.tool_call.started":
                self.tool_calls += 1
            if kind in ASK_TYPES:
                self.asks += 1
        self.quiet_s = 0.0 if moved else self.quiet_s + (now - self._prev)
        self._prev = now

    def summary(self) -> str:
        return (f"{self.elapsed():.0f} s, {self.model_calls} model call(s), {self.tool_calls} tool "
                f"call(s), {self.asks} request(s), last activity {self.last_type or 'none'}"
                + (f", {self.unreadable} unreadable look(s)" if self.unreadable else ""))


def is_publish(action: dict) -> bool:
    return bool(re.match(r"\s*publish\b", str(action.get("subject") or ""), re.I))


def build(api: Api, spec: dict, description: str, cap_s: float) -> str:
    conv = api.ok("POST", "/v1/assistant/conversations", {"mode": "build_workflow"}, expect=(200, 201))
    cid = conv["id"]
    label = spec["name"]
    print(f"workflow exit: {label}: conversation {cid}", flush=True)
    try:
        return converse(api, spec, description, cid, cap_s)
    finally:
        try:
            run_id = api.ok("GET", f"/v1/assistant/conversations/{cid}").get("run_id")
            if run_id:
                status, _ = api.call("POST", f"/v1/runs/{run_id}/cancel", {})
                if status not in (200, 202, 409):
                    print(f"note: cancelRun {run_id} answered {status}", flush=True)
        except RuntimeError as exc:
            print(f"note: ending conversation {cid}: {exc}", flush=True)


def converse(api: Api, spec: dict, description: str, cid: str, cap_s: float) -> str:
    label = spec["name"]
    api.ok("POST", f"/v1/assistant/conversations/{cid}/messages", {"text": description}, expect=(200, 202))
    last_seq, given = 0, set()
    progress = Progress()
    nudges, asks_at_nudge = 0, -1
    publish_approved = False
    announced = ""
    while True:
        for kind in ("assistant_change", "tool_approval"):
            page = api.ok("GET", f"/v1/pending-actions?kind={kind}&status=open")
            for action in page.get("items", []):
                if action.get("answered_at") is None:
                    api.ok("POST", f"/v1/pending-actions/{action['id']}/approve", {"comment": "exit test"})
                    print(f"workflow exit: {label}: approved {kind} {action['id']} "
                          f"({str(action.get('subject') or '')[:80]})", flush=True)
                    publish_approved = publish_approved or is_publish(action)
        target = built_workflow(api, cid)
        if target:
            wf = api.ok("GET", f"/v1/workflows/{target}")
            if wf.get("state") == "published" or wf.get("published_version"):
                print(f"workflow exit: {label}: published {target} v{wf.get('published_version')} "
                      f"after {progress.summary()}", flush=True)
                return target
        current = api.ok("GET", f"/v1/assistant/conversations/{cid}").get("run_id")
        if current and current != announced:
            print(f"workflow exit: {label}: assistant run {current}", flush=True)
            announced = current
        progress.look(api, current)
        state = None
        if current:
            _, run = api.call("GET", f"/v1/runs/{current}")
            state = run.get("status") if isinstance(run, dict) else None
            if state in ("failed", "cancelled", "timed_out"):
                reason = run.get("status_reason") if isinstance(run, dict) else None
                raise Fail(f"the assistant run {current} ended {state} ({reason}) with no published "
                           f"workflow (conversation {cid}, workflow {target or 'none'}) after "
                           f"{progress.summary()}")
        turns = all_turns(api, cid)
        new = [t for t in turns if int(t.get("seq") or 0) > last_seq
               and (t.get("message") or {}).get("role") == "assistant" and texts(t)]
        last_seq = max([last_seq, *(int(t.get("seq") or 0) for t in turns)])
        if new:
            question = texts(new[-1])
            print(f"workflow exit: {label}: assistant said: {question[:240]!r}", flush=True)
            fallback = GO_AHEAD_PUBLISH if publish_approved else GO_AHEAD
            answer = next((a["text"] for a in spec["answers"]
                           if a["text"] not in given and re.search(a["match"], question, re.I)), fallback)
            given.add(answer)
            if answer == fallback:
                nudges = nudges + 1 if progress.asks == asks_at_nudge else 1
                asks_at_nudge = progress.asks
            else:
                nudges = 0
            api.ok("POST", f"/v1/assistant/conversations/{cid}/messages", {"text": answer}, expect=(200, 202))
        why = None
        if progress.elapsed() >= cap_s:
            why = f"still working at its {cap_s:.0f} s cap and not published"
        elif progress.quiet_s >= STALL_S:
            why = f"no model call, tool call or operation for {progress.quiet_s:.0f} s"
        elif nudges >= NUDGE_LIMIT:
            why = f"{nudges} go-aheads in a row answered without asking the platform for anything"
        if why:
            raise Fail(f"no published workflow: {why} (conversation {cid}, run {current or 'none'}, "
                       f"workflow {target or 'none'}, run state {state or 'unknown'}; {progress.summary()})")
        time.sleep(POLL_S)


# ---------------------------------------------------------------------------- every expression checks


def expressions_of(node: dict) -> list[tuple[str, str]]:
    """``(setting path, CEL text)`` for every expression in a node, as the kernel's
    ``expression_settings`` finds them; a holed text gives one entry per hole."""
    slug = ((node.get("kind") or {}).get("slug")) or ""
    if slug not in SLOTS:
        raise Fail(f"node {node.get('id')!r} is of kind {slug!r}, which this test's slot table does not "
                   f"know, so its expressions cannot be enumerated")
    settings = node.get("settings") or {}
    found: list[tuple[str, str]] = []

    def holed(path: str, text: str) -> None:
        for i, hole in enumerate(HOLE.findall(text)):
            found.append((f"{path}{{{{{i}}}}}", hole.strip()))

    for name, slot in SLOTS[slug]:
        value = settings.get(name)
        if value is None:
            continue
        if slot == "cel" and isinstance(value, str):
            found.append((name, value))
        elif slot == "holed" and isinstance(value, str):
            holed(name, value)
        elif slot == "cel_list" and isinstance(value, list):
            found += [(f"{name}.{i}", v) for i, v in enumerate(value) if isinstance(v, str)]
        elif slot in ("mapping", "mapping_or_cel"):
            if isinstance(value, str) and slot == "mapping_or_cel":
                found.append((name, value))
            elif isinstance(value, dict) and isinstance(value.get("fields"), dict):
                for k, v in value["fields"].items():
                    if isinstance(v, str):
                        # A mapping value is a whole CEL expression or a holed text.
                        if "{{" in v:
                            holed(f"{name}.fields.{k}", v)
                        else:
                            found.append((f"{name}.fields.{k}", v))
    return found


def check_expressions(api: Api, workflow_id: str, label: str) -> dict:
    """The published workflow read back: its ``problems`` empty and every expression checked by
    ``checkExpression`` with no problem. Returns the workflow."""
    wf = api.ok("GET", f"/v1/workflows/{workflow_id}")
    graph = wf.get("graph") or {}
    nodes = graph.get("nodes") or []
    shape = ", ".join(f"{n.get('id')}:{(n.get('kind') or {}).get('slug')}" for n in nodes)
    print(f"workflow exit: {label}: graph {shape}; {len(graph.get('edges') or [])} edge(s)", flush=True)
    if wf.get("problems"):
        raise Fail(f"the published graph lists problems: {json.dumps(wf['problems'])[:400]}")
    checked, bad = 0, []
    for node in nodes:
        for path, text in expressions_of(node):
            # Each expression goes in the log: a test that fails on a valid graph is most often a
            # condition the model wrote, and the stack that held the graph is gone by the time
            # anyone reads the log (OpenAgenticFramework#555).
            print(f"workflow exit: {label}: expression {node.get('id')}.{path} = {text!r}", flush=True)
            answer = api.ok("POST", "/v1/expressions/check", {"expression": text})
            checked += 1
            if answer.get("problems"):
                bad.append(f"{node.get('id')}.{path} {text!r}: {json.dumps(answer['problems'])[:200]}")
    if not checked:
        raise Fail("the built graph holds no expression at all, so 'every expression checks' proves nothing")
    if bad:
        raise Fail(f"{len(bad)} of {checked} expression(s) did not check: {'; '.join(bad)[:600]}")
    print(f"workflow exit: {label}: {checked} expression(s) checked, no problem; graph problems []", flush=True)
    return wf


# ---------------------------------------------------------------------------- the tests


#: Trigger node kinds M11 owns a trigger for on publish (M08 ``trigger_nodes``); a manual, api or
#: workflow trigger has none.
M11_TRIGGER_KINDS = {"trigger.webhook": "webhook", "trigger.schedule": "schedule",
                     "trigger.watcher": "watcher", "trigger.email": "email"}
#: The entry node a description's ``trigger`` names, by kind. Which one it is decides the shape of
#: every input (OpenAgenticFramework#768, oaf-orchestrator ``input_items``): an ``api`` or ``manual``
#: entry splits ``{"items": [...]}`` into its items; a webhook, schedule, watcher or email entry
#: takes the input as **one** item, so a webhook test's input is the body a caller posts, unwrapped.
ENTRY_KINDS = {"webhook": "trigger.webhook", "schedule": "trigger.schedule", "watcher": "trigger.watcher",
               "email": "trigger.email", "api": "trigger.api", "manual": "trigger.manual"}
HOOK_KEY_HEADER = "OAF-Webhook-Key"
RUN_TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


def _kind_slug(node: dict) -> str:
    kind = node.get("kind")
    return str(kind.get("slug") if isinstance(kind, dict) else kind or "")


def _wait_run(api: Api, run_id: str, bound_s: float) -> dict:
    deadline, run = time.monotonic() + bound_s, {}
    while time.monotonic() < deadline:
        status, got = api.call("GET", f"/v1/runs/{run_id}")
        if status == 200 and isinstance(got, dict):
            run = got
            if run.get("status") in RUN_TERMINAL:
                return run
        time.sleep(POLL_S)
    return run


def _hook_call(api: Api, url: str, secret: str, auth_mode: str, item: object,
               delivery: str) -> tuple[int, dict]:
    """One call to the webhook's own URL as an outside sender: no session, only the key or the
    ``oaf`` signature profile (oaf-triggers ``webhooks/signature.py``). ``delivery`` is the
    delivery key, the same on every retry so a retry is the same firing."""
    path = urllib.parse.urlparse(url).path
    raw = json.dumps(item).encode()
    headers = {"Content-Type": "application/json", "Idempotency-Key": delivery}
    if auth_mode == "header_key":
        headers[HOOK_KEY_HEADER] = secret
    else:
        stamp = str(int(time.time()))
        message = b"v1:" + stamp.encode() + b":" + delivery.encode() + b":" + raw
        headers["OAF-Webhook-Timestamp"] = stamp
        headers["OAF-Webhook-Signature"] = "v1=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    request = urllib.request.Request(api.url + path, data=raw, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            body, status = answer.read(), answer.status
    except urllib.error.HTTPError as err:
        body, status = err.read(), err.code
    try:
        parsed = json.loads(body or b"{}")
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def _latest_firing_run(api: Api, trigger_id: str) -> str:
    page = api.ok("GET", f"/v1/triggers/{trigger_id}/firings?limit=5")
    items = sorted(page.get("items", []), key=lambda f: str(f.get("created_at")), reverse=True)
    return str(items[0].get("run_id") or "") if items else ""


def _fire_webhook(api: Api, trigger: dict, item: object) -> tuple[int, str]:
    secret = str(api.ok("POST", f"/v1/triggers/{trigger['id']}/rotate-secret", {}).get("secret") or "")
    view = trigger.get("spec_view") or {}
    auth_mode = str(view.get("auth_mode") or "signature")
    if not secret or "/v1/hooks/" not in str(trigger.get("url") or ""):
        raise Fail(f"webhook trigger {trigger['id']} shows no key or no /v1/hooks/ address")
    delivery = f"exit-{uuid.uuid4().hex}"
    status, body = 0, {}
    for _ in range(4):
        status, body = _hook_call(api, str(trigger["url"]), secret, auth_mode, item, delivery)
        if status != 503:  # retried under the same delivery key: the same firing, never a second
            break
        time.sleep(5)
    run_id = str(body.get("run_id") or "")
    if not run_id and 200 <= status < 300 and view.get("response_mode") == "with_result":
        run_id = _latest_firing_run(api, str(trigger["id"]))  # its answer is the run's own body
    if not 200 <= status < 300 or not run_id:
        raise Fail(f"calling webhook {trigger['id']} ({auth_mode}) answered {status} {_code(body)}, "
                   "not a started run")
    return status, run_id


def fire_triggers(api: Api, workflow_id: str, spec: dict, bound_s: float) -> None:
    """**Published is not live** (OpenAgenticFramework#562): the line once passed on workflows the
    assistant had published with no trigger at all, because it read only ``state`` and ran its tests
    on a copy. So the published version's own triggers are checked: its node ``start`` is the
    entry kind the description asks for (``trigger`` in its front matter, ``ENTRY_KINDS``), and there
    is one enabled M11 trigger per trigger node of that version (none for an api entry alone). Each webhook is called at its URL as an
    outside sender with a freshly rotated key; any other trigger (a schedule, a watcher, an email)
    is fired with ``testTrigger``, since its own clock or source cannot be waited for here; then a
    manual start (``startRun``) of the published version. Every run is read to ``succeeded``."""
    label = spec["name"]
    wf = api.ok("GET", f"/v1/workflows/{workflow_id}")
    version = wf.get("published_version")
    frozen = api.ok("GET", f"/v1/workflows/{workflow_id}/versions/{version}")
    nodes = (frozen.get("frozen") or frozen).get("nodes") or []
    wanted = {n.get("id"): M11_TRIGGER_KINDS[_kind_slug(n)] for n in nodes
              if _kind_slug(n) in M11_TRIGGER_KINDS}
    expected = ENTRY_KINDS[spec["trigger"]]
    start = next((_kind_slug(n) for n in nodes if n.get("id") == "start"), None)
    if start != expected:
        raise Fail(f"published v{version} has node 'start' of kind {start or 'none'} (trigger node(s) "
                   f"M11 serves: {wanted or 'none'}); the description asks for a {expected} node 'start'")
    query = urllib.parse.urlencode({"target_id": workflow_id, "limit": 200})
    mine = [t for t in api.ok("GET", f"/v1/triggers?{query}").get("items", [])
            if (t.get("target") or {}).get("kind") == "workflow" and t["target"].get("id") == workflow_id]
    print(f"workflow exit: {label}: {len(mine)} trigger(s) for {len(wanted)} trigger node(s): "
          + ", ".join(f"{t.get('id')} {t.get('kind')} enabled={t.get('enabled')} "
                      f"v{(t.get('target') or {}).get('version')}" for t in mine), flush=True)
    live = [t for t in mine if t.get("enabled") is True
            and (t.get("target") or {}).get("version") == version]
    if sorted(t.get("kind") for t in live) != sorted(wanted.values()):
        raise Fail(f"published v{version} with trigger node(s) {sorted(wanted.values())} but enabled "
                   f"trigger(s) {sorted(str(t.get('kind')) for t in live)} on that version: "
                   "published but nothing can start it")
    # The first test's input as it is: for a webhook entry that is the body a caller posts, one
    # item (#768); a schedule, watcher or email firing carries its own item and takes no input.
    item = spec["tests"][0]["input"]
    for t in live:
        if t.get("kind") == "webhook":
            status, run_id = _fire_webhook(api, t, item)
            how = f"webhook answered {status}"
        else:
            run_id = str(api.ok("POST", f"/v1/triggers/{t['id']}/test", {}, expect=(202,)).get("run_id") or "")
            how = "test firing"
        run = _wait_run(api, run_id, bound_s) if run_id else {}
        print(f"workflow exit: {label}: {t.get('kind')} {t['id']} {how}, run {run_id} "
              f"{run.get('status')}", flush=True)
        if run.get("status") != "succeeded":
            raise Fail(f"the run {t.get('kind')} trigger {t['id']} started ended {run.get('status')} "
                       f"({run.get('status_reason')})")
    started = api.ok("POST", "/v1/runs", {"definition": {"kind": "workflow", "id": workflow_id,
                                                         "version": version},
                                          "input": spec["tests"][0]["input"]},
                     expect=(200, 201, 202))
    run_id = str(started.get("id") or started.get("run_id") or "")
    run = _wait_run(api, run_id, bound_s) if run_id else {}
    print(f"workflow exit: {label}: manual start run {run_id} {run.get('status')}", flush=True)
    if run.get("status") != "succeeded":
        raise Fail(f"a manual start of published v{version} ended {run.get('status')} "
                   f"({run.get('status_reason')})")


def present_nodes(api: Api, run_id: str) -> dict[str, str]:
    """Each node of a run that has a succeeded step with output items, and the status of the rest."""
    page = api.ok("GET", f"/v1/runs/{run_id}/steps?limit=200")
    seen: dict[str, str] = {}
    for step in page.get("items", []):
        node = step.get("node_id")
        if not node:
            continue
        status = str(step.get("status"))
        output = step.get("output")
        produced = status == "succeeded" and not (isinstance(output, list) and not output)
        if produced or node not in seen:
            seen[node] = "produced" if produced else status
    return seen


def run_tests(api: Api, workflow_id: str, spec: dict, bound_s: float) -> list[str]:
    """The description's tests on a copy of the built workflow; the failures, each with why."""
    label = spec["name"]
    copy = api.ok("POST", f"/v1/workflows/{workflow_id}/copy", {"name": f"{label} (exit tests)"[:120]},
                  expect=(200, 201))
    cid = copy["id"]
    api.ok("POST", f"/v1/workflows/{cid}/lock", expect=(200, 201))
    ids: dict[str, dict] = {}
    for t in spec["tests"]:
        body = {"name": t["name"], "input": t["input"], "assertions": t["assertions"]}
        if t.get("node_id"):
            body["node_id"] = t["node_id"]
        made = api.ok("POST", f"/v1/workflows/{cid}/tests", body, expect=(200, 201))
        ids[made["id"]] = t
    started = api.ok("POST", f"/v1/workflows/{cid}/tests/run", expect=(200, 202))
    print(f"workflow exit: {label}: {len(ids)} test(s) on copy {cid}, snapshot "
          f"{started.get('test_snapshot_id')}, runs {started.get('run_ids')}", flush=True)
    deadline, latest = time.monotonic() + bound_s, {}
    while time.monotonic() < deadline:
        seen: dict[str, dict] = {}
        for r in api.ok("GET", f"/v1/workflows/{cid}/tests/results?limit=100").get("items", []):
            if r.get("test_id") in ids:
                seen.setdefault(r["test_id"], r)
        latest = seen
        if len(latest) == len(ids):
            break
        time.sleep(3)
    failing = []
    for tid, t in ids.items():
        r = latest.get(tid)
        if not r:
            failing.append(f"{t['name']!r}: no outcome recorded within {bound_s:.0f} s "
                           f"(runs {started.get('run_ids')})")
            continue
        why = []
        if not r.get("passed"):
            # A run that did not succeed is judged `run.run.<status>` with no more said; its own
            # reason (`engine.not_found`, a failed node) is what tells a platform fault from a
            # wrong workflow, so it is read and printed.
            ended = ""
            if any(str(f).startswith("run.run.") for f in r.get("failures") or []) and r.get("run_id"):
                _, run = api.call("GET", f"/v1/runs/{r['run_id']}")
                if isinstance(run, dict):
                    ended = (f", the run {run.get('status')} reason {run.get('status_reason')!r}"
                             f" node {run.get('failed_node')!r}")
            why.append(f"failed {r.get('failures')} (run {r.get('run_id')}{ended})")
            if "run.step_not_found" in (r.get("failures") or []) and r.get("run_id") and t.get("node_id"):
                # What the graded node's step did: `skipped` is a branch the run did not take (the
                # workflow's answer, #555); `failed` or no step at all is worth reading further.
                try:
                    state = present_nodes(api, r["run_id"]).get(t["node_id"], "no step at all")
                except RuntimeError as exc:
                    state = f"unknown, its steps could not be read ({exc})"
                why.append(f"graded node {t['node_id']!r}: {state}")
        absent = t.get("absent_nodes") or []
        if absent and not r.get("run_id"):
            # Nothing to read the absence from is not an absence shown.
            why.append(f"node(s) {absent} must produce no output, but the result names no run to check")
        elif absent:
            nodes = present_nodes(api, r["run_id"])
            produced = [n for n in absent if nodes.get(n) == "produced"]
            if produced:
                why.append(f"node(s) {produced} produced output and must not (run {r.get('run_id')})")
        state = "PASS" if not why else "FAIL"
        print(f"workflow exit: {label}: test {t['name']!r} {state} run {r.get('run_id')}"
              + (f": {'; '.join(why)}" if why else ""), flush=True)
        if why:
            failing.append(f"{t['name']!r}: {'; '.join(why)}")
    return failing


# ---------------------------------------------------------------------------- main


def read_keep(keep: Path) -> tuple[dict[str, str], dict[str, str]]:
    env: dict[str, str] = {}
    for line in (keep / "stack.env").read_text().splitlines():
        m = re.match(r"(?:export )?(\w+)=(.*)$", line)
        if m:
            env[m.group(1)] = m.group(2).strip("'\"")
    admin: dict[str, str] = {}
    for line in (keep / "admin.txt").read_text().splitlines():
        if line.startswith(("email: ", "password: ", "otpauth: ")):
            k, v = line.split(": ", 1)
            admin[k] = v
    return env, admin


def budget_s() -> float:
    raw = os.environ.get("OAF_EXIT_BUDGET_S", "").strip()
    try:
        return float(raw) if raw else float(DEFAULT_BUDGET_S)
    except ValueError:
        print(f"workflow exit: OAF_EXIT_BUDGET_S={raw!r} is not a number; using {DEFAULT_BUDGET_S} s")
        return float(DEFAULT_BUDGET_S)


def which_copy() -> str:
    source = Path(__file__).read_bytes()
    return f"{Path(__file__).name} sha={hashlib.sha256(source).hexdigest()[:12]}"


def main() -> int:
    began = time.monotonic()
    ends = began + budget_s()
    print(f"exit script: {which_copy()}", flush=True)
    keep_raw = os.environ.get("OAF_EXIT_KEEP_DIR", "").strip()
    keep = Path(keep_raw).expanduser() if keep_raw else None
    files = sorted(DESCRIPTIONS.glob("*.md"))
    missing = []
    if not os.environ.get("OAF_LIVE_KEY"):
        missing.append("OAF_LIVE_KEY")
    if keep is None or not (keep / "admin.txt").is_file() or not (keep / "stack.env").is_file():
        missing.append("OAF_EXIT_KEEP_DIR (a kept install's dir with admin.txt and stack.env)")
    if len(files) != 3:
        missing.append(f"the three descriptions in {DESCRIPTIONS} (found {len(files)})")
    if missing:
        print(f"RESULT: NOT RUN -- missing {', '.join(missing)}")
        return 2
    env, admin = read_keep(keep)
    if not all(admin.get(k) for k in ("email", "password", "otpauth")) or "OAF_API_PORT" not in env:
        print("RESULT: NOT RUN -- the keep dir's admin.txt or stack.env is incomplete")
        return 2
    api = Api(f"http://localhost:{env['OAF_API_PORT']}", f"http://localhost:{env.get('OAF_UI_PORT', '')}", admin)
    try:
        wait_ready(api, 180)
        api.sign_in()
        ref = provider(api, os.environ["OAF_LIVE_KEY"])
    except RuntimeError as exc:
        print(f"RESULT: FAIL -- setup: {exc}")
        return 1
    print(f"workflow exit: model {ref['model_name']} on provider {ref['provider_id']}", flush=True)
    bad: list[str] = []
    for i, f in enumerate(files):
        spec, description = load(f)
        label = spec["name"]
        share = max(MIN_SHARE_S, min(WORKING_CAP_S, (ends - time.monotonic() - REPORT_MARGIN_S) / (len(files) - i)))
        item_ends = time.monotonic() + share
        print(f"workflow exit: {label}: {share:.0f} s for its build and tests", flush=True)
        try:
            wf_id = build(api, spec, description, max(MIN_SHARE_S, share - TEST_RESERVE_S))
            check_expressions(api, wf_id, label)
            fire_triggers(api, wf_id, spec, min(TEST_BOUND_S, max(30.0, item_ends - time.monotonic())))
            failing = run_tests(api, wf_id, spec, min(TEST_BOUND_S, max(30.0, item_ends - time.monotonic())))
        except (Fail, RuntimeError) as exc:
            print(f"FAIL {label} {exc}", flush=True)
            bad.append(label)
            continue
        if failing:
            print(f"FAIL {label} {len(failing)} test(s) failed: {' | '.join(failing)[:800]}", flush=True)
            bad.append(label)
        else:
            print(f"PASS {label} (workflow {wf_id}, {len(spec['tests'])} test(s))", flush=True)
    print(f"workflow exit: {time.monotonic() - began:.0f} s, signed in {api.sign_ins} time(s), {api.outages} retried answer(s) while the platform was away", flush=True)
    if bad:
        print(f"RESULT: FAIL -- {len(bad)} of {len(files)} workflow(s) failed: {', '.join(bad)}")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # a last line is owed whatever happened
        print(f"RESULT: FAIL -- unexpected {exc.__class__.__name__}: {str(exc)[:300]}")
        sys.exit(1)
