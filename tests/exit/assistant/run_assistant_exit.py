# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The assistant's own exit test (OpenAgenticFramework#76): the assistant builds the three sample
agents from their descriptions, and each passes its tests.

    OAF_API_URL=... OAF_UI_URL=... OAF_API_KEY=... OAF_SESSION=... OAF_LIVE_KEY=... \
      python3 -I tests/exit/assistant/run_assistant_exit.py

The assistant acts for a person and is admitted only under that person's session, never an API key
(ruling R12, M15), so the conversation, its turns and changes, and the approvals of what it asks for
go under `OAF_SESSION` (the setup admin's session); the provider, the model defaults and the
agent's tests go under `OAF_API_KEY`.

Run by tests/integration/test_phase3_exit.py on the phase 3 exit stack (scripts/first_run.sh,
`OAF_FIRSTRUN_SUITE=phase3`), on demand only: it needs a tenant test key (`OAF_LIVE_KEY`, with
`OAF_LIVE_PROVIDER` its provider kind, default `openrouter` like every other live gate here, and
`OAF_LIVE_MODEL` the model in that provider's own spelling, default the provider's first listed),
never AInvirion's own account key on a tenant's behalf. The key goes
in a request body to `createProvider` and nowhere else.

For each description (`*.md` here: a JSON front matter with `name`, `answers` and `tests`, then the
description itself), through the public API only:

1. `createAssistantConversation` in `build_agent` mode, and the description as the first message;
2. every assistant question answered with the first canned answer whose `match` (a regular
   expression) is found in it -- no human;
3. every pending action the assistant asks for (its test runs and the publish, kind
   `assistant_change`) approved as the user;
4. a copy of the built agent made (`copyAgent`: a published agent is read-only, and a test is
   a draft write), and the description's tests added to it (`createAgentTest`) and run
   (`runAgentTests`).

Prints `PASS <agent>` only when all of its tests pass, else `FAIL <agent> <failing tests>`, and
`NOT RUN` (a failure) when the key or the stack is missing. Exits 1 unless all three pass.
"""

from __future__ import annotations

import atexit
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
TURN_BOUND_S = 300
TEST_BOUND_S = 600
#: The whole wait for one agent, **while its run keeps working** (#76). This was a flat 1200 s
#: bound on the publish, which could not tell a run still building from one that had stopped: on
#: glue main 17b4931 the support assistant's run spent its 1200 s as ten working minutes (112 model
#: calls, 31 approvals at about 7 s each) and ten silent ones. The wait now ends on what the run is
#: doing; a cap only stops a run that keeps working without ever publishing.
#:
#: **The cap is a share of the time this process has, not a constant.** The parent kills this
#: process at `OAF_P3_TIMEOUT_S - 300` and hands that budget over as `OAF_ASSISTANT_BUDGET_S`; a
#: fixed 2700 s per agent was three times longer than that over three agents, so a run that kept
#: looping ended as the parent's timeout with no verdict for any agent. Each agent now gets the time
#: left divided by the agents left (`agent_share`), and its build gets `BUILD_FRACTION` of that
#: share, its tests the rest. A healthy build measured 113 s (the lead extractor on 17b4931).
WORKING_CAP_S = 2700
#: The budget when the parent names none: its own default, `OAF_P3_TIMEOUT_S` 2400 less 300.
DEFAULT_BUDGET_S = 2100
#: Kept back from the budget so the last agent's verdict is printed before the parent's kill.
REPORT_MARGIN_S = 60
#: The least an agent is given, however little budget is left: enough to say what it saw.
MIN_SHARE_S = 120
BUILD_FRACTION = 0.8
#: How long the run may make no model call, tool call or operation before the wait gives up. An
#: approval round trip (approve, claim, a fresh box, the engine, the next call) measured 7 s at the
#: median and 8.4 s at p90, and a model call 3 s, so five quiet minutes is a run that has stopped.
STALL_S = 300
#: Go-aheads in a row the harness may give while the assistant asks for nothing in between. Each
#: canned answer is given once; after that the fallback is repeated, and an assistant that answers
#: it with prose and no request is talking in a circle that model calls alone would keep "busy".
NUDGE_LIMIT = 10
POLL_S = 3
#: What the harness answers once every canned answer is spent.
GO_AHEAD = "Yes, go ahead: build it, test it and publish it."
#: What it answers once the publish has been approved. "Test it and publish it" after that
#: re-instructs a test on every turn, and the assistant (rightly) starts another test round instead
#: of using the publish approval it was given -- measured on 17b4931, where the approved publish
#: was never used.
GO_AHEAD_PUBLISH = "Yes, the publish is approved: publish it now, using the approval I gave."
#: The run's own events that mean it is doing something. Inputs are left out on purpose: the
#: harness sends them, so counting them would let the harness keep its own wait alive.
PROGRESS_TYPES = frozenset({
    "run.llm_call.started", "run.llm_call.completed",
    "run.tool_call.started", "run.tool_call.completed",
    "run.operation.intended", "run.operation.succeeded", "run.operation.failed",
    "run.pending_action.created", "run.engine.started",
})
#: The subset that means the assistant asked the platform for something, as opposed to talking.
ASK_TYPES = frozenset({"run.operation.intended", "run.pending_action.created"})
#: Pages read before giving up, for the turns (200 a page) and a run's events.
TURN_PAGES = 50
EVENT_PAGES = 50
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}


class Api:
    def __init__(self, url: str, ui: str, key: str, refresh: str = "") -> None:
        self.url, self.ui, self._key = url.rstrip("/"), ui.rstrip("/"), key
        # The refresh token, for a session bearer only (OpenAgenticFramework#413). This script is
        # the longest single step of the phase 3 exit run -- three agents built by a real model --
        # so its session reliably outlives `access_token_minutes` (1 to 15, default 15; ADR 0009
        # amendment 6). Empty for the API-key caller, which never expires and must never try.
        self._refresh = refresh
        self.refreshes = 0

    def _renew(self) -> bool:
        """Swap the refresh token for a new access token; True when the bearer moved on.

        Rotating: the response's cookie replaces the one just used, because reusing a spent refresh
        token is what revokes the whole family (ADR 0009 point 2).
        """
        if not self._refresh:
            return False
        req = urllib.request.Request(self.url + "/v1/auth/refresh", data=b"", method="POST")
        req.add_header("Cookie", f"__Secure-oaf_refresh={self._refresh}")
        # Required together by the cookie-reading endpoints (ADR 0009 point 4); without the custom
        # header the call is refused and the renewal silently does nothing.
        req.add_header("Origin", self.ui)
        req.add_header("X-OAF-Auth", "1")
        req.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read() or b"{}")
                cookies = resp.headers.get_all("Set-Cookie") or []
        except (urllib.error.HTTPError, OSError, ValueError):
            return False
        token = body.get("access_token") or body.get("session") or body.get("token")
        if not isinstance(token, str) or not token:
            return False
        rotated = ""
        for raw in cookies:
            if raw.startswith("__Secure-oaf_refresh="):
                rotated = raw.split("=", 1)[1].split(";", 1)[0]
                break
        self._key = token
        self.refreshes += 1
        # No successor cookie: the grace path, so the token just used is spent. Keep the access
        # token, drop the refresh token rather than risk revoking the family with a second use.
        self._refresh = rotated
        return True

    def call(self, method: str, path: str, body: object | None = None,
             headers: dict[str, str] | None = None, _renew: bool = True) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self._key}")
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
        # Renew on the 401 and retry once: no clock to get wrong, and a 401 that is not an expiry is
        # still answered as a 401 rather than looping.
        if status == 401 and _renew and self._refresh and self._renew():
            return self.call(method, path, body, headers, _renew=False)
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    def ok(self, method: str, path: str, body: object | None = None, expect: tuple[int, ...] = (200,)) -> dict:
        status, out = self.call(method, path, body)
        if status not in expect:
            code = out.get("error", {}).get("code") if isinstance(out, dict) and isinstance(out.get("error"), dict) else ""
            raise RuntimeError(f"{method} {path.split('?')[0]}: {status} {code}")
        return out if isinstance(out, dict) else {}


def load(path: Path) -> tuple[dict, str]:
    _, front, body = path.read_text().split("---\n", 2)
    return json.loads(front), body.strip()


def texts(turn: dict) -> str:
    msg = turn.get("message") or {}
    return " ".join(p.get("text", "") for p in msg.get("parts", []) if p.get("type") == "text")


#: The host each live provider kind is reached at, for its egress allowlist entry.
LIVE_HOSTS = {"anthropic": "api.anthropic.com", "openai": "api.openai.com", "openrouter": "openrouter.ai",
              "gemini": "generativelanguage.googleapis.com"}


def admit(operator: Api, kind: str) -> None:
    """The operator's allowlist entry for the live provider's host, as an operator adds one.

    The runner refuses a host when any address it resolves to is a public IPv6 address no entry
    names (ruling RA2, oaf-runner#23), and every hosted provider publishes IPv6 addresses, so a key
    test and the model calls are `provider.unreachable` until the host has an entry. The entry is
    by host name, for this tenant, on route kinds `key_test` and `provider` only, and made under the
    setup admin's session, the operator (the operator's operations take no API key)."""
    host = os.environ.get("OAF_LIVE_HOST") or LIVE_HOSTS.get(kind)
    if not host:
        raise RuntimeError(f"no host known for provider kind {kind}; set OAF_LIVE_HOST")
    tenant = operator.ok("GET", "/v1/tenant")
    current = operator.ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
    if any(e.get("target") == host and e.get("port") == 443 for e in current):
        return
    entry = {"target": host, "port": 443, "tenants": [tenant["id"]], "route_kinds": ["key_test", "provider"],
             "reason": "Assistant exit test: the live provider's host"}
    operator.ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})


#: Where the RSS digest's feed lives (tests/fixtures/feed-stub/): the host its description names,
#: served on the exit stack by the feed stub at `OAF_P3_FEED_ADDR` (scripts/first_run.sh).
FEED_HOST = "feeds.example.org"


def admit_feed(operator: Api) -> bool:
    """The operator's allowlist entry for the feed stub's address, so the RSS digest's `rss.read`
    can reach `feeds.example.org` (#76): port 443, this tenant, route kind `credential_free` only
    -- the kind the broker checks a builder's allowed host under, which a provider or connection
    entry never admits (R30). The stub's address is private and outside the platform networks, so
    without an entry the broker refuses it as an unlisted private address.

    False, with a line saying so, when the stack serves no feed stub (`OAF_P3_FEED_ADDR` unset):
    the RSS digest then fails its test on an unreachable feed, which is the truth about that stack.
    """
    addr = os.environ.get("OAF_P3_FEED_ADDR", "").strip()
    if not addr:
        print(f"assistant exit: no feed stub on this stack (OAF_P3_FEED_ADDR unset); {FEED_HOST} "
              f"is unreachable and the RSS digest's test cannot pass", flush=True)
        return False
    tenant = operator.ok("GET", "/v1/tenant")
    current = operator.ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
    if any(e.get("target") == addr and e.get("port") == 443
           and "credential_free" in (e.get("route_kinds") or []) for e in current):
        return True
    entry = {"target": addr, "port": 443, "tenants": [tenant["id"]], "route_kinds": ["credential_free"],
             "reason": f"Assistant exit test: the feed stub that serves {FEED_HOST}"}
    operator.ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, entry]})
    print(f"assistant exit: {FEED_HOST} admitted at the feed stub ({addr}:443, credential_free)",
          flush=True)
    return True


#: The provider kind when `OAF_LIVE_PROVIDER` is unset: the kind of the key this fleet holds, and the
#: default of every other live gate (`test_phase3_agents_live.py`, `test_phase4_workflows_live.py`).
#: This script alone defaulted to `anthropic`, so a pass that set only the key and the model created
#: an `anthropic` provider with an OpenRouter key: the key test was refused, the catalogue stayed
#: empty, and the run reported `PUT /v1/model-defaults: 404 model.not_found` three times.
DEFAULT_LIVE_PROVIDER = "openrouter"
#: Pages of a provider's catalogue read before giving up (100 models each; OpenRouter lists ~440).
CATALOGUE_PAGES = 20


def catalogue(api: Api, provider_id: str) -> list[str]:
    """Every model name the platform stored for one provider (`listProviderModels`), in its order.

    **The field is `model_name`**, as oaf-api's `ModelInfo` names it (the same spelling a
    `ModelRef` uses). The first version read `name`, which no item has, so every name was dropped:
    the provider passed its key test with its models stored and this reported "lists no model" on
    every install. An item without the field is refused by name rather than filtered away, so a
    renamed field cannot read as an empty catalogue again.
    """
    names: list[str] = []
    cursor = ""
    for _ in range(CATALOGUE_PAGES):
        query = "limit=100" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        page = api.ok("GET", f"/v1/providers/{provider_id}/models?{query}")
        items = page.get("items", [])
        unnamed = [m for m in items if not (isinstance(m, dict) and m.get("model_name"))]
        if unnamed:
            first = unnamed[0]
            fields = sorted(first) if isinstance(first, dict) else type(first).__name__
            raise RuntimeError(f"listProviderModels returned {len(unnamed)} item(s) with no model_name "
                               f"(the first one's fields: {fields})")
        names += [m["model_name"] for m in items]
        cursor = page.get("next_cursor") or ""
        if not cursor:
            return names
    raise RuntimeError(f"the catalogue of {provider_id} has more than {CATALOGUE_PAGES} pages")


def provider(api: Api, person: Api, key: str) -> dict:
    kind = os.environ.get("OAF_LIVE_PROVIDER") or DEFAULT_LIVE_PROVIDER
    admit(person, kind)
    created = api.ok("POST", "/v1/providers", {"kind": kind, "name": f"Live {uuid.uuid4().hex[:6]}", "key": key},
                     expect=(200, 201))
    tested = api.ok("POST", f"/v1/providers/{created['id']}/test")
    # **A refused key is a 200 with `ok: false`, not an error**, and it leaves the catalogue empty.
    # Unchecked, it surfaced one call later as `model.not_found`, which names the model, not the key.
    if not tested.get("ok"):
        raise RuntimeError(f"the {kind} provider's key test failed ({tested.get('error_code')}): "
                           f"OAF_LIVE_PROVIDER must be the kind the key belongs to")
    # The model is chosen from what the provider actually lists, as the screens offer it: the
    # catalogue is the provider's own listing (M04), and setModelDefaults accepts nothing else.
    names = catalogue(api, created["id"])
    if not names:
        raise RuntimeError(f"the {kind} provider passed its key test and lists no model")
    model = os.environ.get("OAF_LIVE_MODEL") or names[0]
    if model not in names:
        near = [n for n in names if model.rsplit("/", 1)[-1].split(":")[0] in n][:5]
        raise RuntimeError(f"OAF_LIVE_MODEL {model!r} is not in the {kind} provider's catalogue of "
                           f"{len(names)} model(s); write it in the provider's own spelling"
                           + (f" (close: {near})" if near else ""))
    ref = {"provider_id": created["id"], "model_name": model}
    # setModelDefaults replaces all three together and requires fallback_order.
    api.ok("PUT", "/v1/model-defaults", {"assistant_model": ref, "new_agent_model": ref, "fallback_order": []})
    return ref


def built_agent(person: Api, cid: str) -> str | None:
    """The agent this conversation works on. A `build_agent` conversation starts with no target and
    keeps none (M15 never sets one after creation), so the agent is the one its recorded changes
    (`listAssistantChanges`) name."""
    conv = person.ok("GET", f"/v1/assistant/conversations/{cid}")
    if conv.get("target_id"):
        return conv["target_id"]
    changes = person.ok("GET", f"/v1/assistant/changes?conversation_id={cid}&limit=200").get("items", [])
    agents = [c["target_id"] for c in changes if c.get("target_kind") == "agent" and c.get("target_id")]
    return agents[-1] if agents else None  # newest first: the last is the one it created


def end_conversation(api: Api, person: Api, cid: str) -> None:
    """Cancel the conversation's assistant run when its build ends. An assistant run stays
    up waiting for the next message, and a person's next conversation queues behind it, so the next
    description would wait forever."""
    run_id = person.ok("GET", f"/v1/assistant/conversations/{cid}").get("run_id")
    if run_id:
        status, _ = api.call("POST", f"/v1/runs/{run_id}/cancel", {})
        if status not in (200, 202, 409):
            # Said, not raised: raising here would hide the build's own failure, and the next
            # description's timeout names the queue if this run is left up.
            print(f"note: cancelRun {run_id} answered {status}; the next conversation may queue behind it")


def announce(person: Api, cid: str, label: str) -> None:
    """Print the conversation and its run, so a hang can be diagnosed from the output alone.

    This process polls a conversation for an answer; when the answer never comes, its captured
    output is all the parent has. Without the ids there is nothing to ask the platform about, and a
    58-minute wedge in this lane was investigated through container logs and `docker inspect` when
    the parent's own events would have said it in one call (`run.child.started` present or absent).
    Ids are not secrets; nothing else here is printed.
    """
    run_id = ""
    try:
        run_id = person.ok("GET", f"/v1/assistant/conversations/{cid}").get("run_id") or ""
    except RuntimeError:
        pass
    print(f"assistant exit: {label}: conversation {cid} run {run_id or '<none yet>'}", flush=True)


def build(api: Api, person: Api, spec: dict, description: str,
          cap_s: float = WORKING_CAP_S) -> str:
    """The conversation, answered and approved without a human; the built agent's id."""
    conv = person.ok("POST", "/v1/assistant/conversations", {"mode": "build_agent"}, expect=(200, 201))
    announce(person, conv["id"], spec.get("name") or "agent")
    cid = conv["id"]
    try:
        return converse(api, person, spec, description, cid, cap_s)
    finally:
        # Published, failed or timed out: the next description must not queue behind this run.
        # A failure here is said, never raised, so it cannot replace the build's own outcome.
        try:
            end_conversation(api, person, cid)
        except RuntimeError as exc:
            print(f"note: ending conversation {cid}: {exc}")


def all_turns(person: Api, cid: str) -> list[dict]:
    """Every turn of the conversation, oldest first, **following the cursor**.

    The loop read one page, `?limit=200`, and counted what it had seen by position in it. Once the
    conversation passed 200 turns the page stopped growing, `turns[seen:]` was empty on every poll,
    and the harness never answered again. Measured on glue main 17b4931: the support assistant's
    conversation reached 202 turns at 02:27:45, and the run then sat silent for the last 599 s of
    the 1200 s wait with nobody writing to it.
    """
    items: list[dict] = []
    cursor = ""
    for _ in range(TURN_PAGES):
        query = "limit=200" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        page = person.ok("GET", f"/v1/assistant/conversations/{cid}/turns?{query}")
        items += page.get("items", [])
        cursor = page.get("next_cursor") or ""
        if not cursor:
            return items
    raise RuntimeError(f"conversation {cid} has more than {TURN_PAGES} pages of turns")


class Progress:
    """What the conversation's run has done, read from its own events (`listRunEvents`).

    Each look reads only the events after the last one seen. `quiet_s` is how long the run has gone
    without a `PROGRESS_TYPES` event, counted across looks that **could** read: a look that could
    not is neither progress nor silence, so it neither resets the count nor adds to it. An
    instrument that cannot see must not be the reason a working run is failed.
    """

    def __init__(self, clock=None) -> None:
        # Looked up when the wait starts, not when this module loads.
        self.clock = clock or time.monotonic
        self.started = self._prev = self.clock()
        self.run_id = ""
        self.after = ""
        self.model_calls = self.tool_calls = self.asks = 0
        self.last_type = ""
        self.quiet_s = 0.0
        self.unreadable = 0

    def elapsed(self) -> float:
        return self.clock() - self.started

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
                # No position to continue from: every later read would be `None.None` and refused,
                # and the stall clock would stop without saying so. Unreadable, and counted.
                return out or None
            out += items
            self.after = f"{last['epoch']}.{last['seq']}"
        return out

    def look(self, api: Api, run_id: str | None) -> None:
        now = self.clock()
        if not run_id:
            # No run yet: the conversation is still starting, which is time the run has not had.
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
                moved = True
                self.last_type = kind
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
                + (f", {self.unreadable} unreadable look(s) not counted" if self.unreadable else ""))


def agent_share(remaining_s: float, agents_left: int) -> float:
    """This agent's share of the time left: the remainder less `REPORT_MARGIN_S`, split evenly over
    the agents still to build, never more than `WORKING_CAP_S` nor less than `MIN_SHARE_S`."""
    share = (remaining_s - REPORT_MARGIN_S) / max(1, agents_left)
    return max(MIN_SHARE_S, min(WORKING_CAP_S, share))


def budget_s() -> float:
    """What the parent gives this process (`OAF_ASSISTANT_BUDGET_S`), else its default's."""
    raw = os.environ.get("OAF_ASSISTANT_BUDGET_S", "").strip()
    try:
        return float(raw) if raw else float(DEFAULT_BUDGET_S)
    except ValueError:
        print(f"assistant exit: OAF_ASSISTANT_BUDGET_S={raw!r} is not a number; using "
              f"{DEFAULT_BUDGET_S} s", flush=True)
        return float(DEFAULT_BUDGET_S)


def is_publish(action: dict) -> bool:
    """A publish approval, by the subject M15 gives it ("Publish this agent: <name>")."""
    return bool(re.match(r"\s*publish\b", str(action.get("subject") or ""), re.I))


def stop_reason(progress: Progress, nudges: int, cap_s: float = WORKING_CAP_S) -> str | None:
    """Why the wait should end now without a publish, or None to keep waiting.

    A run that has ended is decided in `converse` itself, from its status; this is the rest:
    working too long, gone quiet, or talking in a circle.
    """
    if progress.elapsed() >= cap_s:
        return (f"the run was still working at this agent's {cap_s:.0f} s cap and had not "
                f"published")
    if progress.quiet_s >= STALL_S:
        return (f"the run made no model call, tool call or operation for {progress.quiet_s:.0f} s "
                f"(the stall bound is {STALL_S} s)")
    if nudges >= NUDGE_LIMIT:
        return (f"the assistant answered {nudges} go-aheads in a row without asking the platform "
                f"for anything")
    return None


def converse(api: Api, person: Api, spec: dict, description: str, cid: str,
             cap_s: float = WORKING_CAP_S) -> str:
    label = spec.get("name") or "agent"
    person.ok("POST", f"/v1/assistant/conversations/{cid}/messages", {"text": description}, expect=(200, 202))
    # `last_seq` and not a position: turns are numbered by the platform, so a page boundary cannot
    # make one look new or old (`all_turns`).
    last_seq, given = 0, set()
    progress = Progress()
    # The go-aheads given in a row with no request from the assistant in between (`NUDGE_LIMIT`).
    nudges, asks_at_nudge = 0, -1
    publish_approved = False
    while True:
        # Approve whatever the assistant asked for, as the person: its test runs, its publish, and
        # **every write/act tool call it makes**.
        #
        # ``tool_approval`` is the one this missed. A write/act call parks the run and asks a person
        # (M09 *Waiting*), and until an assistant run could be put waiting at all that question was
        # never reached -- so asking only for ``assistant_change`` was enough by accident. With
        # oaf-orchestrator#129 the run does park, and a harness that answers one kind leaves it
        # waiting until the bound expires. Measured: one ``tool_approval`` open, the run
        # ``waiting``, and nothing to answer it.
        for kind in ("assistant_change", "tool_approval"):
            page = person.ok("GET", f"/v1/pending-actions?kind={kind}&status=open")
            for action in page.get("items", []):
                if action.get("answered_at") is None:
                    person.ok(
                        "POST",
                        f"/v1/pending-actions/{action['id']}/approve",
                        {"comment": "exit test"},
                    )
                    publish_approved = publish_approved or is_publish(action)
        # A run that has already **failed** can never publish, and waiting out the bound hides why.
        # The trail is there to be read -- `run.run.failed` with `reason=box_exited` -- so a caller
        # watching only for a publish spends its whole bound on a question the platform answered
        # in seconds. Measured: two agents died this way (oaf-kernel#252's second sighting). A
        # **succeeded** run is ordinary between turns and is not a failure.
        # **Success is read BEFORE failure.** A publish that already happened wins over a run that
        # has since failed: the conversation's `run_id` is whichever run is current, not necessarily
        # the turn that published, so checking the run first can abort on a finished job.
        target = built_agent(person, cid)
        if target:
            agent = api.ok("GET", f"/v1/agents/{target}")
            if agent.get("current_version") or agent.get("state") == "published":
                # **A published agent a person cannot chat to does not pass this gate.**
                # `memory.conversation` is off by default, and an agent built with it off refuses
                # the chat screen's Send with `agent.memory_off` (409) -- and because a thread's
                # turns are written by a *succeeded* run, a refused one writes none, so the
                # conversation renders completely empty, without even the person's own message.
                # That is indistinguishable from a broken chat screen, and it is what three passes
                # reported. Measured on the kept phase 3 stack: `memory_conversation` false on all
                # nine agents the assistant had built.
                #
                # Read here rather than left to the chat step, because this is the moment the agent
                # is declared built: a gate that accepts an unchattable agent has already passed
                # the thing the next step will fail on, and will blame the screen.
                # **Only for an agent a person chats to** (`"chat": true` in its description). The
                # lead extractor is run on inputs, never chatted to, and conversation memory off
                # is the right build for it; requiring it failed a correct agent on 17b4931.
                memory = (agent.get("memory") or {})
                if spec.get("chat") and not memory.get("conversation"):
                    raise AssertionError(
                        f"{target} published with conversation memory off "
                        f"(memory={memory!r}), so a person cannot chat to it: Send is refused "
                        f"agent.memory_off and the conversation shows nothing, not even their own "
                        f"message. The assistant must turn it on (oaf-api m15 prompts)."
                    )
                print(f"assistant exit: {label}: published {target} after {progress.summary()}",
                      flush=True)
                return target
        # Only then: a run that has already failed can never publish, and waiting out the bound
        # hides why. The trail is there to be read -- `run.run.failed` with `reason=box_exited` --
        # so a caller watching only for a publish spends its whole bound on a question the
        # platform answered in seconds. Measured: two agents died this way (oaf-kernel#252's
        # second sighting).
        #
        # `run_id` is the conversation's CURRENT run, which between turns may be absent or still the
        # previous one, so this says "the run this conversation is on", never "the publishing turn".
        # A **succeeded** run is ordinary between turns and deliberately does not trip it.
        current = person.ok("GET", f"/v1/assistant/conversations/{cid}").get("run_id")
        state = None
        # What the run did since the last look: the wait is on this, not on a clock alone.
        progress.look(person, current)
        if current:
            status, run = person.call("GET", f"/v1/runs/{current}")
            state = run.get("status") if isinstance(run, dict) else None
            if state in ("failed", "cancelled", "timed_out"):
                # ABORTED_ON_FAILED_RUN -- the launcher greps the source it is about to run for
                # this marker, so a tree predating the fix cannot be launched unnoticed (#76 Item 1).
                reason = run.get("status_reason") if isinstance(run, dict) else None
                print(f"assistant exit: {label}: wait stopped: the run ended {state} after "
                      f"{progress.summary()}", flush=True)
                raise RuntimeError(
                    f"the run this conversation is on, {current}, ended {state} ({reason}) and no "
                    f"agent is published, so nothing is coming (conversation {cid}); aborted after "
                    f"{progress.elapsed():.0f} s rather than waiting it out")
        turns = all_turns(person, cid)
        new = [t for t in turns if int(t.get("seq") or 0) > last_seq
               and (t.get("message") or {}).get("role") == "assistant" and texts(t)]
        last_seq = max([last_seq, *(int(t.get("seq") or 0) for t in turns)])
        # Every assistant turn hands the conversation back to the person, whether or not it ends
        # in a question mark ("paste the text, or tell me what to draft" waits as a question does).
        if new:
            question = texts(new[-1])
            fallback = GO_AHEAD_PUBLISH if publish_approved else GO_AHEAD
            # Each canned answer is given once, so a repeated question moves the conversation on
            # rather than receiving the same text again.
            answer = next((a["text"] for a in spec["answers"]
                           if a["text"] not in given and re.search(a["match"], question, re.I)),
                          fallback)
            given.add(answer)
            if answer == fallback:
                nudges = nudges + 1 if progress.asks == asks_at_nudge else 1
                asks_at_nudge = progress.asks
            else:
                nudges = 0
            person.ok("POST", f"/v1/assistant/conversations/{cid}/messages", {"text": answer}, expect=(200, 202))
        why = stop_reason(progress, nudges, cap_s)
        if why:
            print(f"assistant exit: {label}: wait stopped: {why}; the run is {state or 'unknown'} "
                  f"after {progress.summary()}", flush=True)
            raise RuntimeError(f"the assistant did not publish an agent: {why} "
                               f"(conversation {cid}, run {current or 'none'})")
        time.sleep(POLL_S)


def test_draft(api: Api, agent_id: str, spec: dict) -> str:
    """A new draft of the published agent, for the description's tests to go on.

    **A test is a draft write** (M06 `test_a_test_is_a_draft_write`): creating one needs the edit
    lock and is `agent.published_read_only` on a published agent. The harness can only add its
    tests once the assistant has published, so adding them to the built agent was refused every
    time (409 on both published agents of the 25 Nov run). M06's answer to that refusal is "stop it
    or make a copy first"; stopping would turn off the agent the assistant just published, so the
    tests go on a copy (`copyAgent`): the original's draft content, which for a published agent is
    what it published, under a new draft whose edit lock is the caller's.
    """
    made = api.ok("POST", f"/v1/agents/{agent_id}/copy",
                  {"name": f"{spec['name']} (exit tests)"[:120]}, expect=(200, 201))
    return made["id"]


def run_tests(api: Api, agent_id: str, spec: dict, bound_s: float = TEST_BOUND_S) -> list[str]:
    """The description's tests on a copy of the built agent (`test_draft`); the names of those
    that did not pass. Every test is added before any is run, and none to the published agent."""
    agent_id = test_draft(api, agent_id, spec)
    ids = {}
    for t in spec["tests"]:
        made = api.ok("POST", f"/v1/agents/{agent_id}/tests",
                      {"name": t["name"], "input": t["input"], "assertions": t["assertions"]}, expect=(200, 201))
        ids[made["id"]] = t["name"]
    api.ok("POST", f"/v1/agents/{agent_id}/tests/run", {"test_ids": list(ids)})
    # **The last look is kept, not cleared, when the bound runs out.** It was reset before every
    # sleep, so a bound that expired reported each test only as "not passed", and a test whose
    # outcome was never recorded read exactly like one whose answer was graded wrong. On the
    # 25 Nov Sonnet run all four were the first kind: every test run succeeded within five seconds
    # with an answer its assertions accept, and the result stayed `pending` for good, because
    # oaf-api's event worker never subscribed the consumer that records it (#76).
    deadline, latest = time.monotonic() + bound_s, {}
    while time.monotonic() < deadline:
        seen: dict[str, dict] = {}
        for r in api.ok("GET", f"/v1/agents/{agent_id}/tests/results?limit=200").get("items", []):
            if r.get("test_id") in ids:
                seen.setdefault(r["test_id"], r)
        latest = seen
        if len(latest) == len(ids) and all(r.get("status") != "pending" for r in latest.values()):
            break
        time.sleep(3)
    failing = [name for tid, name in ids.items() if (latest.get(tid) or {}).get("status") != "passed"]
    for tid, name in ids.items():
        if name in failing:
            print(f"assistant exit: {spec['name']}: test {name!r}: {verdict_of(latest.get(tid))}",
                  flush=True)
    return failing


def verdict_of(result: dict | None) -> str:
    """Why a test did not pass, in words that tell the three causes apart: never run, graded and
    failed (with the assertions' reason keys), or run and never recorded."""
    if not result:
        return "no result at all: the test was never run"
    status = result.get("status")
    if status == "pending":
        return (f"still pending at the bound (run {result.get('run_id') or 'none'}): its outcome "
                f"was never recorded, which is the platform's, not the agent's answer")
    reasons = [d.get("reason_key") for d in result.get("details") or []
               if isinstance(d, dict) and not d.get("passed", False)]
    return f"{status}" + (f" ({', '.join(str(r) for r in reasons)})" if reasons else "")


def _hand_back(api: "Api") -> None:
    """Write the refresh token this process ended with, for the parent to carry on from.

    The refresh cookie ROTATES on every use, and a token used after its successor was issued
    **revokes the whole family** (ADR 0009 point 2; the 10-second grace issues no new cookie and is
    logged). So once this process renews, the copy the parent still holds is spent: its next renewal
    would revoke the family and leave the suite with no session at all -- worse than the 401 this
    whole mechanism exists to avoid. Handing the current one back is what keeps one chain in one
    place.

    Through a file, not stdout: the parent prints this process's output.
    """
    path = os.environ.get("OAF_SESSION_REFRESH_OUT", "").strip()
    if not path or not api._refresh or not api.refreshes:
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as out:
            out.write(api._refresh)
    except OSError as exc:
        print(f"assistant exit: could not hand the refresh token back ({exc.__class__.__name__}); "
              f"the rest of the suite cannot renew", flush=True)
        return
    print(f"assistant exit: renewed the session {api.refreshes} time(s); "
          f"handed the current refresh token back", flush=True)


def which_copy() -> str:
    """A digest of this file **as it is on disk now**, to identify the tree that launched it.

    A child process holds what it read at startup, and this file is launched by path -- so a suite
    whose tree predates a fix runs the old behaviour while every log line looks ordinary, and the
    only symptom is the wait.

    **What this does and does not establish.** It is read here, after the interpreter loaded the
    module, so a file replaced in between would be described by the newer bytes: this is not proof
    of what executed. What it does identify is the **tree** -- which is the failure that happened,
    a checkout older than the fix -- and that is worth a line in the log rather than being inferred
    from how long a wait took.
    """
    import hashlib

    source = pathlib.Path(__file__).read_bytes()
    return f"{pathlib.Path(__file__).name} sha={hashlib.sha256(source).hexdigest()[:12]}"


def main() -> int:
    # The parent's clock started before this process did, so this one starts first thing.
    ends = time.monotonic() + budget_s()
    print(f"exit script: {which_copy()}", flush=True)
    need = [n for n in ("OAF_API_URL", "OAF_UI_URL", "OAF_API_KEY", "OAF_SESSION", "OAF_LIVE_KEY")
            if not os.environ.get(n)]
    files = sorted(HERE.glob("*.md"))
    if need or len(files) != 3:
        for f in files or [Path("tooling_agent.md"), Path("data_extractor.md"), Path("conversational.md")]:
            print(f"NOT RUN {f.stem}: missing {need or 'the three descriptions'}")
        return 1
    api = Api(os.environ["OAF_API_URL"], os.environ["OAF_UI_URL"], os.environ["OAF_API_KEY"])
    person = Api(os.environ["OAF_API_URL"], os.environ["OAF_UI_URL"], os.environ["OAF_SESSION"],
                 refresh=os.environ.get("OAF_SESSION_REFRESH", ""))
    # Whatever happens below, the parent must not be left holding a spent refresh token.
    atexit.register(_hand_back, person)
    try:
        ref = provider(api, person, os.environ["OAF_LIVE_KEY"])
    except RuntimeError as exc:
        for f in files:
            print(f"NOT RUN {f.stem}: the live provider: {exc}")
        return 1
    print(f"assistant exit: model {ref['model_name']}")
    try:
        admit_feed(person)
    except RuntimeError as exc:
        print(f"assistant exit: the feed stub could not be admitted ({exc}); the RSS digest's test "
              f"cannot pass", flush=True)
    if not person._refresh:
        print("assistant exit: no refresh token given; this run fails 401 if it outlives the session",
              flush=True)
    bad = 0
    for i, f in enumerate(files):
        spec, description = load(f)
        share = agent_share(ends - time.monotonic(), len(files) - i)
        agent_ends = time.monotonic() + share
        print(f"assistant exit: {spec['name']}: {share:.0f} s for its build and tests "
              f"({share * BUILD_FRACTION:.0f} s to build)", flush=True)
        try:
            agent_id = build(api, person, spec, description, share * BUILD_FRACTION)
            failing = run_tests(api, agent_id, spec,
                                min(TEST_BOUND_S, max(30.0, agent_ends - time.monotonic())))
        # **AssertionError too.** The memory check raises it, and only RuntimeError was caught,
        # so on 17b4931 the lead extractor's verdict was a traceback and the third agent never
        # ran. Every agent gets its own line, whatever ended it.
        except (RuntimeError, AssertionError) as exc:
            print(f"FAIL {spec['name']} ({exc})")
            bad += 1
            continue
        if failing:
            print(f"FAIL {spec['name']} {failing}")
            bad += 1
        else:
            print(f"PASS {spec['name']} (agent {agent_id})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
