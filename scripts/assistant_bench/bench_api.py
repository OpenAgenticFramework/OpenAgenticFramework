# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The benchmark's driver: the public API, called the way the UI calls it, as the setup admin.

A task is a conversation with the builder assistant (``createAssistantConversation`` in
``build_agent`` or ``build_workflow`` mode, the customer's request as the first message), every
card it raises approved as the person (``approvePendingAction``), every question it asks answered
with a canned answer or a go-ahead. The build is done once what it made is **published** and the
assistant has gone quiet. The bench then *exercises* the published agent or workflow itself (an
agent run, a webhook call, a trigger's test firing, a manual start) and the task's check judges
what came back: a file's bytes, a webhook's answer, the published graph. The assistant's words
decide nothing.

Standard library only. The provider key goes in ``createProvider``'s body and in the
``Authorization`` header of the provider's own usage endpoint, nowhere else; it is never printed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

POLL_S = 3.0
#: How often the conversation loop looks at the conversation: the platform is local, so this is
#: not the GitHub limit's business, but every look reads the run's events.
LOOK_S = 4.0
OUTAGE_S = 120
RUN_TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out"})
LIVE_HOSTS = {"anthropic": "api.anthropic.com", "openai": "api.openai.com", "openrouter": "openrouter.ai",
              "gemini": "generativelanguage.googleapis.com"}
#: The route kinds a task's own hosts are admitted for: what a tool, a watcher, a connection or an
#: outgoing webhook fetches through (oaf-kernel ``m10_runner.RouteKind``). Never the provider's.
TASK_ROUTE_KINDS = ["watcher", "connection", "credential_free", "mcp", "webhook_delivery"]
HOOK_KEY_HEADER = "OAF-Webhook-Key"
GO_AHEAD = ("Yes, go ahead with your best judgement; I have nothing to add. Build it, test it, fix "
            "whatever fails and publish it.")
GO_AHEAD_PUBLISHED = "Thanks, that is all I need."
M11_TRIGGER_KINDS = {"trigger.webhook": "webhook", "trigger.schedule": "schedule",
                     "trigger.watcher": "watcher", "trigger.email": "email"}


class Fail(Exception):
    """A task's failure; the message is its report row's reason."""


#: Every secret value of this run (the key, the admin's password and second factor), registered by
#: run.py. An error's details are redacted against them BEFORE they are cut to length: a cut taken
#: first can split a secret, and the half left over no longer matches anything.
SECRETS: list[str] = []


def scrub(text: str) -> str:
    for s in sorted({s for s in SECRETS if s and len(s) >= 4}, key=len, reverse=True):
        text = text.replace(s, "[redacted]")
    return text


def _code(out: object) -> str:
    if isinstance(out, dict) and isinstance(out.get("error"), dict):
        err = out["error"]
        details = err.get("details")
        return f"{err.get('code')}" + (f" {scrub(json.dumps(details))[:240]}" if details else "")
    return ""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class Api:
    """The admin's session. A 401 signs in again (second factor included) and retries once; a call
    the platform did not answer (0, 502, 503, a read's 500) is retried for up to ``OUTAGE_S``."""

    def __init__(self, api_port: str, ui_port: str, admin: dict[str, str]) -> None:
        self.url = f"http://localhost:{api_port}"
        self.ui = f"http://localhost:{ui_port}"
        self._admin = admin
        self._bearer = ""

    def _raw(self, method: str, path: str, body: object | None, bearer: bool,
             headers: dict[str, str] | None = None, timeout: float = 60) -> tuple[int, object]:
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
            with urllib.request.urlopen(req, timeout=timeout) as resp:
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
        totp_dir = str(ROOT / "e2e" / "first_run")  # totp.py; put on the path only when signing in,
        if totp_dir not in sys.path:               # since that directory also holds a run.py
            sys.path.append(totp_dir)
        from totp import from_uri

        totp = from_uri(self._admin["otpauth"])
        last = ""
        for attempt in range(3):
            status, first = self._raw("POST", "/v1/auth/login/password",
                                      {"email": self._admin["email"], "password": self._admin["password"]}, False)
            if status != 200 or not isinstance(first, dict):
                raise Fail(f"sign-in: {status} {_code(first)}")
            if "access_token" not in first:
                if attempt:
                    time.sleep(totp.seconds_left(time.time()) + 1.0)
                status, first = self._raw("POST", "/v1/auth/login/second-factor",
                                          {"attempt_id": first.get("attempt_id"), "code": totp.fresh()}, False)
                if status != 200 or not isinstance(first, dict) or "access_token" not in first:
                    last = f"second factor: {status} {_code(first)}"
                    continue
            self._bearer = str(first["access_token"])
            return
        raise Fail(f"sign-in: {last} on 3 attempts")

    def call(self, method: str, path: str, body: object | None = None,
             headers: dict[str, str] | None = None) -> tuple[int, object]:
        deadline = time.monotonic() + OUTAGE_S
        while True:
            status, out = self._raw(method, path, body, True, headers)
            if status == 401:
                self.sign_in()
                status, out = self._raw(method, path, body, True, headers)
            transient = status in (0, 502, 503) or (status == 500 and method == "GET")
            if not transient or time.monotonic() >= deadline:
                return status, out
            time.sleep(5)

    def ok(self, method: str, path: str, body: object | None = None,
           expect: tuple[int, ...] = (200, 201, 202), headers: dict[str, str] | None = None) -> dict:
        status, out = self.call(method, path, body, headers)
        if status not in expect:
            raise Fail(f"{method} {path.split('?')[0]}: {status} {_code(out)}")
        return out if isinstance(out, dict) else {}

    def pages(self, path: str, limit: int = 200, max_pages: int = 20, strict: bool = False) -> list[dict]:
        """Every item of a listing, page by page, up to ``max_pages``. With ``strict``, a listing
        that still has a next page at the bound raises rather than stopping quietly short."""
        sep = "&" if "?" in path else "?"
        items, cursor = [], ""
        for _ in range(max_pages):
            page = self.ok("GET", f"{path}{sep}limit={limit}" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""))
            items += page.get("items", [])
            cursor = page.get("next_cursor") or ""
            if not cursor:
                return items
        if strict:
            raise Fail(f"{path.split('?')[0]}: more than {max_pages} pages of {limit}; the listing was not read whole")
        return items

    def wait_ready(self, bound_s: float) -> None:
        deadline = time.monotonic() + bound_s
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(self.url + "/readyz", timeout=3) as resp:
                    if resp.status == 200:
                        return
            except OSError:
                pass
            time.sleep(2)
        raise Fail(f"the platform was not ready within {bound_s:.0f} s")


# ---------------------------------------------------------------------------- the install's setup


def admit_hosts(api: Api, tenant: str, hosts: list[str], route_kinds: list[str], reason: str) -> None:
    """Each host on port 443 for these route kinds, for this workspace: what an operator does before
    a builder asks for a workflow that reads that site. Entries already present are kept."""
    current = api.ok("GET", "/v1/operator/egress-allowlist").get("entries", [])
    added = []
    for host in hosts:
        if any(e.get("target") == host and e.get("port") == 443 and tenant in (e.get("tenants") or [])
               and set(route_kinds) <= set(e.get("route_kinds") or []) for e in current + added):
            continue
        added.append({"target": host, "port": 443, "tenants": [tenant], "route_kinds": route_kinds,
                      "reason": reason})
    if added:
        api.ok("PUT", "/v1/operator/egress-allowlist", {"entries": [*current, *added]})


def live_provider(api: Api, tenant: str, key: str, kind: str, model: str | None) -> dict:
    """The live provider on the key, its host admitted, and the model defaults set to it with no
    fallback (a fallback could answer for a failing model and every task would read as its)."""
    host = os.environ.get("OAF_LIVE_HOST") or LIVE_HOSTS.get(kind)
    if not host:
        raise Fail(f"no host known for provider kind {kind}; set OAF_LIVE_HOST")
    admit_hosts(api, tenant, [host], ["key_test", "provider"], "Assistant benchmark: the live provider")
    deadline = time.monotonic() + 60
    while True:  # a new allowlist entry reaches the egress path a few seconds after the PUT
        status, created = api.call("POST", "/v1/providers", {"kind": kind, "name": f"Bench {uuid.uuid4().hex[:6]}",
                                                             "key": key})
        if status == 502 and _code(created).startswith("provider.unreachable") and time.monotonic() < deadline:
            time.sleep(3)
            continue
        if status not in (200, 201) or not isinstance(created, dict):
            code = created.get("error", {}).get("code") if isinstance(created, dict) else None
            raise Fail(f"createProvider: {status} {code}")  # its details may echo the request's key
        break
    tested = api.ok("POST", f"/v1/providers/{created['id']}/test")
    if not tested.get("ok"):
        raise Fail(f"the {kind} provider's key test failed ({tested.get('error_code')})")
    names = [m.get("model_name") for m in api.pages(f"/v1/providers/{created['id']}/models", limit=100)]
    chosen = model or (names[0] if names else None)
    if not chosen or chosen not in names:
        raise Fail(f"model {chosen!r} is not in the {kind} provider's catalogue of {len(names)} model(s)")
    ref = {"provider_id": created["id"], "model_name": chosen}
    api.ok("PUT", "/v1/model-defaults", {"assistant_model": ref, "new_agent_model": ref, "fallback_order": []})
    return ref


def reserve_refusal(info: dict, reserve_usd: float) -> str | None:
    """Why a task may not start under the key's reserve, or None. **Fails closed**: when the
    provider's account says nothing numeric about what is left (its endpoint did not answer, the
    key has no limit, the provider has no such endpoint), the reserve cannot be honoured, so the
    task does not start. ``reserve_usd`` of 0 or less turns the guard off, deliberately."""
    if reserve_usd <= 0:
        return None
    left = info.get("limit_remaining") if isinstance(info, dict) else None
    if isinstance(left, bool) or not isinstance(left, (int, float)):
        return (f"the key's remaining credit could not be read, so the ${reserve_usd:.2f} reserve cannot "
                "be kept (set OAF_BENCH_RESERVE_USD=0 to run without it)")
    if left < reserve_usd:
        return f"the key has ${left:.2f} left, under the ${reserve_usd:.2f} reserve"
    return None


def budget_refusal(start: float | None, now: float | None, budget_usd: float | None) -> str | None:
    """Why a build must stop at its spend cap, or None. **Fails closed**: a spend that cannot be
    read (at the start or now) stops the build, since the cap could not hold. A budget of 0 or
    less (or None) turns the cap off, deliberately."""
    if budget_usd is None or budget_usd <= 0:
        return None
    if start is None or now is None:
        return (f"the spend could not be read, so the ${budget_usd:.2f} cap cannot hold "
                "(set OAF_BENCH_TASK_BUDGET_USD=0 to run without it)")
    if now - start >= budget_usd:
        return f"stopped at the ${budget_usd:.2f} spend cap"
    return None


def provider_key(kind: str, key: str) -> dict:
    """The provider's own account of the key (OpenRouter ``GET /api/v1/key``: ``usage`` and
    ``limit_remaining`` in dollars); empty when the provider has none or it did not answer."""
    if kind != "openrouter":
        return {}
    req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read()).get("data") or {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def provider_usage_usd(kind: str, key: str) -> float | None:
    """What the key has spent so far, in dollars, from the provider's own account (OpenRouter's
    ``GET /api/v1/key``); None when the provider has no such endpoint or it did not answer. A delta
    of two reads is the spend between them, including any other use of the same key meanwhile."""
    data = provider_key(kind, key)
    usage = data.get("usage")
    return float(usage) if isinstance(usage, (int, float)) else None


def platform_usage(api: Api, since: str, until: str) -> dict:
    """The install's own model accounting over a window (``getUsage`` by provider): tokens and the
    estimated spend. The bench is the only user of its install, so the window is the task's."""
    q = urllib.parse.urlencode({"group_by": "provider", "from": since, "to": until})
    status, page = api.call("GET", f"/v1/usage?{q}&limit=200")
    if status != 200 or not isinstance(page, dict):
        return {}
    rows = page.get("items", [])
    out = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "estimated_spend": 0.0, "unknown_usage_calls": 0}
    for r in rows:
        # One policy for every field: a malformed value never ends the bench and never reads as free.
        # The fields that can be read still count, and all of the row's calls (at least one) count
        # as unpriced, so `priced_spend` charges them.
        row, malformed = {}, False
        for k in out:
            try:
                row[k] = type(out[k])(r.get(k) or 0)
                ok = math.isfinite(row[k])  # a NaN spend would make every cap comparison false
            except (TypeError, ValueError, OverflowError):
                ok = False
            if not ok:
                row[k], malformed = 0, True
        if malformed:
            row["calls"] = max(row["calls"], 1)
            row["unknown_usage_calls"] = max(row["unknown_usage_calls"], row["calls"])
        for k in out:
            out[k] += row[k]
    return out


#: What one call the install could not price is charged: a call whose provider reported no usage
#: (a failed call, an answer with no usage block) still cost something, and a cap that skipped it
#: would undercount. A FIXED amount, never derived from the window: a charge that followed the
#: window's other calls could fall as cheaper calls arrive, and a reading could then drop, so the
#: build's spend (a later reading minus an earlier one) could understate or go negative. With a
#: constant, every later reading of a window is at least every earlier one.
UNPRICED_CALL_USD = float(os.environ.get("OAF_BENCH_UNPRICED_CALL_USD") or 0.25)


def unpriced_charge(usage: dict) -> float:
    """What each unpriced call of a window is charged: ``UNPRICED_CALL_USD``, whatever else the
    window holds."""
    return UNPRICED_CALL_USD


def priced_spend(usage: dict) -> float:
    """A window's spend with its unpriced calls charged (``unpriced_charge``): never less than the
    install's own estimate, and higher by a margin when some calls carried no usage."""
    return float(usage.get("estimated_spend") or 0.0) + int(usage.get("unknown_usage_calls") or 0) * unpriced_charge(usage)


def install_spend(api: Api, since: str) -> float | None:
    """What the install itself has spent on models since ``since``, by its own accounting
    (``getUsage``'s estimated spend). The bench is the only user of its install, so this is the
    task's own spend and nobody else's -- unlike the provider key's account, which every install
    on the same key moves. A call the install could not price is charged high (``priced_spend``)
    rather than left out. None (so a cap on it fails closed) when the usage could not be read."""
    usage = platform_usage(api, since, utc_now())
    if not usage:
        return None
    return priced_spend(usage)


# ---------------------------------------------------------------------------- the conversation


def turn_text(turn: dict) -> str:
    msg = turn.get("message") or {}
    return " ".join(p.get("text", "") for p in msg.get("parts", []) if p.get("type") == "text").strip()


class Conversation:
    """One builder conversation and what it cost: turns, approvals, model and tool calls."""

    def __init__(self, api: Api, mode: str, label: str) -> None:
        self.api, self.label = api, label
        conv = api.ok("POST", "/v1/assistant/conversations", {"mode": mode})
        self.id = conv["id"]
        self.messages_sent = 0
        self.approvals = 0
        self.human_answers = 0
        self.approved: list[str] = []
        self.model_calls = self.tool_calls = 0
        self.run_id = ""
        self._after = ""
        self._last_seq = 0
        self.quiet_s = 0.0
        self._prev = time.monotonic()
        self.log: list[str] = []

    def say(self, text: str) -> None:
        self.api.ok("POST", f"/v1/assistant/conversations/{self.id}/messages", {"text": text})
        self.messages_sent += 1
        self.log.append(f"user: {text[:300]}")

    def turns(self) -> list[dict]:
        return self.api.pages(f"/v1/assistant/conversations/{self.id}/turns")

    def assistant_turns(self) -> int:
        return sum(1 for t in self.turns() if (t.get("message") or {}).get("role") == "assistant" and turn_text(t))

    def new_assistant_texts(self) -> list[str]:
        turns = self.turns()
        new = [turn_text(t) for t in turns if int(t.get("seq") or 0) > self._last_seq
               and (t.get("message") or {}).get("role") == "assistant" and turn_text(t)]
        self._last_seq = max([self._last_seq, *(int(t.get("seq") or 0) for t in turns)])
        for t in new:
            self.log.append(f"assistant: {t[:600]}")
        return new

    def card_runs(self) -> set[str]:
        """The runs whose cards the person answers during the build, all of them unfinished: the
        assistant's own run, every unfinished run of each agent and workflow the conversation made
        (a test run of what it built), and their unfinished descendants (``CHILD_DEPTH`` levels:
        an agent node's run inside a workflow test, an agent test run waiting on a tool approval).
        A finished run's open card is left alone: nothing waits on it."""
        runs: set[str] = set()
        if self.run_id:
            runs.add(self.run_id)
        # Both kinds: a workflow build often makes the agent its agent node calls, and tests it.
        for made, field in (("agent", "agent_id"), ("workflow", "workflow_id")):
            for t in self.targets(made):
                for r in self.api.pages(f"/v1/runs?{field}={urllib.parse.quote(t)}", limit=100, max_pages=5,
                                        strict=True):
                    if r.get("id") and r.get("status") not in RUN_TERMINAL:
                        runs.add(str(r["id"]))
        runs |= descendants(self.api, runs, unfinished_only=True)
        return runs

    def approve_open(self) -> int:
        """Every open card of the build's runs (``card_runs``) approved as the person, as the
        UI's approve does (two clicks there, one call here). Asked run by run, each listing read
        whole (a listing too long to read raises), so nothing else on the install is in the way."""
        n = 0
        for run_id in sorted(self.card_runs()):
            for kind in ("assistant_change", "tool_approval"):
                q = urllib.parse.urlencode({"kind": kind, "status": "open", "run_id": run_id})
                for action in self.api.pages(f"/v1/pending-actions?{q}", limit=50, max_pages=10, strict=True):
                    if action.get("answered_at") is not None or action["id"] in self.approved:
                        continue
                    if str(action.get("run_id") or run_id) != run_id:
                        continue  # a listing that ignored its filter must not approve another run's card
                    status, _ = self.api.call("POST", f"/v1/pending-actions/{action['id']}/approve",
                                              {"comment": "benchmark"})
                    if status in (200, 201, 202):
                        self.approved.append(action["id"])
                        self.approvals += 1
                        n += 1
                        where = "" if run_id == self.run_id else f" (in run {run_id})"
                        self.log.append(f"approved {kind}{where}: {str(action.get('subject') or '')[:160]}")
        return n

    def refresh_run(self) -> str | None:
        """The conversation's current run and its state; reads its new events for activity."""
        conv = self.api.ok("GET", f"/v1/assistant/conversations/{self.id}")
        run_id = conv.get("run_id") or ""
        now = time.monotonic()
        if run_id != self.run_id:
            self.run_id, self._after = run_id, ""
        moved = False
        if run_id:
            for _ in range(50):
                q = f"?after={self._after}" if self._after else ""
                status, page = self.api.call("GET", f"/v1/runs/{run_id}/events{q}")
                items = page.get("items", []) if status == 200 and isinstance(page, dict) else []
                if not items:
                    break
                for e in items:
                    kind = e.get("type") or ""
                    if kind.startswith(("run.llm_call", "run.tool_call", "run.operation", "run.pending_action")):
                        moved = True
                    if kind == "run.llm_call.started":
                        self.model_calls += 1
                    elif kind == "run.tool_call.started":
                        self.tool_calls += 1
                last = items[-1]
                if last.get("epoch") is None or last.get("seq") is None:
                    break
                self._after = f"{last['epoch']}.{last['seq']}"
        self.quiet_s = 0.0 if moved else self.quiet_s + (now - self._prev)
        self._prev = now
        if not run_id:
            return None
        _, run = self.api.call("GET", f"/v1/runs/{run_id}")
        return run.get("status") if isinstance(run, dict) else None

    def targets(self, kind: str) -> list[str]:
        """What this conversation created of ``kind`` (``agent`` / ``workflow``), oldest first."""
        changes = self.api.pages(f"/v1/assistant/changes?conversation_id={self.id}")
        seen: list[str] = []
        for c in reversed(changes):
            if c.get("target_kind") == kind and c.get("target_id") and c["target_id"] not in seen:
                seen.append(c["target_id"])
        return seen

    def end(self) -> None:
        """Cancel the conversation's run: it would otherwise stay up for a next message, and the
        next task's conversation queues behind it. Said, never raised."""
        try:
            conv = self.api.ok("GET", f"/v1/assistant/conversations/{self.id}")
            if conv.get("run_id"):
                self.api.call("POST", f"/v1/runs/{conv['run_id']}/cancel", {})
        except Fail as exc:
            self.log.append(f"note: ending the conversation: {exc}")


CHILD_DEPTH = 4


def descendants(api: Api, roots: set[str], unfinished_only: bool, depth: int = CHILD_DEPTH) -> set[str]:
    """The runs below ``roots``, ``depth`` levels down (a workflow test -> its agent node's run ->
    that agent's tool sub-run), each listing read whole; with ``unfinished_only``, a finished run
    is neither kept nor looked under."""
    found: set[str] = set()
    level = set(roots)
    for _ in range(depth):
        nxt: set[str] = set()
        for parent in level:
            for r in api.pages(f"/v1/runs?parent_run_id={urllib.parse.quote(parent)}", limit=100, max_pages=5,
                               strict=True):
                rid = str(r.get("id") or "")
                if not rid or rid in found or rid in roots:
                    continue
                if unfinished_only and r.get("status") in RUN_TERMINAL:
                    continue
                found.add(rid)
                nxt.add(rid)
        if not nxt:
            break
        level = nxt
    return found


def published(api: Api, kind: str, target: str) -> int | None:
    """The published version of an agent or workflow, or None while it has none."""
    status, obj = api.call("GET", f"/v1/{kind}s/{target}")
    if status != 200 or not isinstance(obj, dict):
        return None
    obj = obj.get(kind, obj)
    v = obj.get("current_version") if kind == "agent" else obj.get("published_version")
    if isinstance(v, dict):
        v = v.get("version")
    return int(v) if isinstance(v, int) and v >= 1 else None


def build(api: Api, task, conv: Conversation, cap_s: float, stall_s: float, settle_s: float,
          spent=None, budget_usd: float | None = None) -> tuple[str, int]:
    """Converse until what the request asked for is published and the assistant has settled.
    Returns the published target and its version; raises ``Fail`` otherwise. The conversation is
    the caller's, so its counts survive a failure.

    **The person answers only when the assistant waits for them**: the run is ``waiting`` and no
    card of it was open this look. Its progress notes while it works get no reply, as a person in
    the UI would let it finish. ``spent()`` (the key's spend so far, or None) bounds the build at
    ``budget_usd`` above where it started: the key is shared, and a build that loops must not
    empty it."""
    began = time.monotonic()
    target, version, published_at = "", None, None

    def stop(why: str) -> tuple[str, int]:
        """A bound reached: a failure when nothing is published; when something is, the build's
        answer stands and the bound is noted (the assistant was still at work after publishing)."""
        if published_at is None:
            raise Fail(f"build: {why}")
        conv.stopped_after_publish = why
        conv.log.append(f"bench: stopped after the publish: {why}")
        return target, int(version)

    try:  # from here on, whatever happens, conv.end() runs: no conversation is left active
        humans = answer_humans(api, task.human, []) if getattr(task, "human", None) else None
        start_spend = spent() if spent else None
        refused = budget_refusal(start_spend, start_spend, budget_usd) if spent else None
        if refused:
            raise Fail(f"build: not started: {refused}")
        next_spend_look = began + 30
        conv.say(task.prompt)
        given: set[str] = set()
        nudges = 0
        unanswered: list[str] = []
        waiting_looks = 0
        while True:
            state = conv.refresh_run()
            approved = conv.approve_open()
            if humans:
                # The person fills in the forms and answers the approvals the assistant's own test
                # runs wait on, as they would in the run's page; each counts as an approval.
                answered = humans(None)
                conv.approvals += answered
                conv.human_answers += answered
                approved += answered
            if approved:
                nudges = 0
            ids = conv.targets(task.kind)
            for t in reversed(ids):  # the newest published one is the build's answer
                v = published(api, task.kind, t)
                if v:
                    if (t, v) != (target, version):
                        target, version, published_at = t, v, time.monotonic()
                    break
            unanswered += conv.new_assistant_texts()
            waiting_looks = waiting_looks + 1 if state == "waiting" and not approved else 0
            if published_at is not None:
                # Done when the assistant has finished its turn: waiting for the person (twice
                # running, no card answered) or its run ended. Not "quiet" and not a clock since
                # the publish: one long model call writes no event, and a fix after the publish
                # would be cut. The time, stall and spend bounds below still hold.
                if waiting_looks >= 2 or state in RUN_TERMINAL:
                    return target, int(version)
            elif waiting_looks >= 1 and (unanswered or waiting_looks >= 3):
                last = unanswered[-1] if unanswered else ""
                answer = next((a["text"] for a in task.answers
                               if a["text"] not in given and re.search(a["match"], last, re.I)), None)
                if answer:
                    given.add(answer)
                else:
                    answer, nudges = GO_AHEAD, nudges + 1
                conv.say(answer)
                unanswered, waiting_looks = [], 0
            elapsed = time.monotonic() - began
            if state in ("failed", "cancelled", "timed_out"):
                _, run = api.call("GET", f"/v1/runs/{conv.run_id}")
                why = run.get("status_reason") if isinstance(run, dict) else None
                raise Fail(f"build: the assistant run ended {state} ({why}) with nothing published "
                           f"({len(ids)} {task.kind}(s) made)")
            if elapsed >= cap_s:
                return stop(f"still working at the {cap_s:.0f} s cap ({len(ids)} {task.kind}(s) made, "
                            f"{conv.model_calls} model call(s), {conv.approvals} approval(s))")
            if conv.quiet_s >= stall_s and state != "waiting":
                return stop(f"the assistant did nothing for {conv.quiet_s:.0f} s "
                            f"({len(ids)} {task.kind}(s) made)")
            if nudges >= 6:
                return stop(f"{nudges} go-aheads answered with no publish ({len(ids)} {task.kind}(s) made)")
            if spent and time.monotonic() >= next_spend_look:
                next_spend_look = time.monotonic() + 30
                refused = budget_refusal(start_spend, spent(), budget_usd)
                if refused:
                    return stop(f"{refused} ({len(ids)} {task.kind}(s) made, "
                                f"{conv.model_calls} model call(s), {conv.approvals} approval(s))")
            time.sleep(LOOK_S)
    finally:
        conv.end()


# ---------------------------------------------------------------------------- exercising what was built


def wait_run(api: Api, run_id: str, bound_s: float, on_waiting=None) -> dict:
    """A run read to its end. ``on_waiting(run_id)`` is called on each look while it is not over,
    so a caller can answer the forms and approvals it waits on."""
    deadline, run = time.monotonic() + bound_s, {}
    while time.monotonic() < deadline:
        status, got = api.call("GET", f"/v1/runs/{run_id}")
        if status == 200 and isinstance(got, dict):
            run = got
            if run.get("status") in RUN_TERMINAL:
                return run
        if on_waiting:
            on_waiting(run_id)
        time.sleep(POLL_S)
    return run


def run_files(api: Api, run_id: str) -> list[tuple[str, bytes]]:
    """Every stored file a run owns, with its bytes (``listFiles`` by owner, then each file's signed
    download link). Agents' files are owned by the run that saved them (oaf-box agent client)."""
    q = urllib.parse.urlencode({"owner_kind": "run", "owner_id": run_id})
    out = []
    for f in api.pages(f"/v1/files?{q}", limit=100, max_pages=5):
        if f.get("state") not in (None, "stored"):
            continue
        link = api.ok("POST", f"/v1/files/{f['id']}/download-link", {})
        url = str(link.get("url") or "")
        if url.startswith("/"):
            url = api.url + url
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                out.append((str(f.get("name") or f["id"]), resp.read()))
        except OSError as exc:
            raise Fail(f"exercise: downloading file {f['id']}: {type(exc).__name__}") from None
    return out


def child_runs(api: Api, run_id: str) -> list[str]:
    return [r["id"] for r in api.pages(f"/v1/runs?parent_run_id={run_id}", limit=100, max_pages=3)]


def run_events(api: Api, run_id: str) -> list[dict]:
    out, after = [], ""
    for _ in range(50):
        status, page = api.call("GET", f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else ""))
        items = page.get("items", []) if status == 200 and isinstance(page, dict) else []
        if not items:
            return out
        out += items
        last = items[-1]
        if last.get("epoch") is None:
            return out
        after = f"{last['epoch']}.{last['seq']}"
    return out


def failure_detail(api: Api, run_id: str) -> str:
    """Why a run failed, from its own events: the box's last "could not go on" log line, an engine
    failure's code, or a failed step's error. Empty when the events say nothing more."""
    found = []
    for e in run_events(api, run_id):
        t, p = e.get("type") or "", e.get("payload") or {}
        if t == "run.log.appended" and "could not" in str(p.get("line", "")):
            found.append(str(p["line"]))
        elif t in ("run.engine.failed", "run.step.failed", "run.tool_call.failed"):
            err = p.get("error") or p.get("code") or p.get("reason") or p
            found.append(f"{t} {json.dumps(err)[:200]}")
    return "; ".join(found[-2:])[:400]


def agent_input(schema: object, text: str) -> dict:
    """The input to run an agent with: ``{"message": text}``, or, when the agent declares an input
    schema, ``text`` in the property that fits it best (a URL to a url/link/page/address property,
    else the first required string property, else the first string property)."""
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict) or not schema["properties"]:
        return {"message": text}
    props = schema["properties"]
    strings = [k for k, v in props.items() if isinstance(v, dict) and v.get("type") in ("string", None)]
    if not strings:
        return {"message": text}
    is_url = bool(re.match(r"https?://", text.strip()))
    if is_url:
        for k in strings:
            if re.search(r"url|link|page|address|site|source", k, re.I):
                return {k: text}
    required = [k for k in schema.get("required") or [] if k in strings]
    return {(required or strings)[0]: text}


def run_agent(api: Api, agent_id: str, version: int, text: str, bound_s: float) -> dict:
    agent = api.ok("GET", f"/v1/agents/{agent_id}")
    agent = agent.get("agent", agent)
    status, got = api.call("GET", f"/v1/agents/{agent_id}/versions/{version}")
    frozen = got if status == 200 and isinstance(got, dict) else {}
    schema = (frozen.get("frozen") or frozen).get("input_schema", agent.get("input_schema"))
    run = api.ok("POST", "/v1/runs", {"definition": {"kind": "agent", "id": agent_id, "version": version},
                                      "input": agent_input(schema, text)},
                 headers={"Idempotency-Key": str(uuid.uuid4())})
    done = wait_run(api, str(run["id"]), bound_s)
    if done.get("status") != "succeeded":
        detail = failure_detail(api, str(run["id"]))
        raise Fail(f"exercise: the agent's run {run['id']} ended {done.get('status')} ({done.get('status_reason')})"
                   + (f": {detail}" if detail else ""))
    return done


def workflow_graph(api: Api, wf_id: str, version: int) -> dict:
    got = api.ok("GET", f"/v1/workflows/{wf_id}/versions/{version}")
    return got.get("frozen") or got.get("graph") or got


def workflow_triggers(api: Api, wf_id: str, version: int) -> list[dict]:
    q = urllib.parse.urlencode({"target_id": wf_id})
    return [t for t in api.pages(f"/v1/triggers?{q}")
            if (t.get("target") or {}).get("kind") == "workflow" and t["target"].get("id") == wf_id
            and t.get("enabled") is True and (t.get("target") or {}).get("version") == version]


def call_webhook(api: Api, trigger: dict, body: object) -> tuple[int, object]:
    """The webhook called at its own address as an outside sender would: a freshly rotated key in
    its header, or the ``oaf`` signature (oaf-triggers ``webhooks/signature.py``)."""
    secret = str(api.ok("POST", f"/v1/triggers/{trigger['id']}/rotate-secret", {}).get("secret") or "")
    view = trigger.get("spec_view") or {}
    auth_mode = str(view.get("auth_mode") or "signature")
    path = urllib.parse.urlparse(str(trigger.get("url") or "")).path
    if not secret or not path.startswith("/v1/hooks/"):
        raise Fail(f"exercise: webhook trigger {trigger['id']} shows no key or no /v1/hooks/ address")
    raw = json.dumps(body).encode()
    delivery = f"bench-{uuid.uuid4().hex}"
    headers = {"Content-Type": "application/json", "Accept": "application/json", "Idempotency-Key": delivery}
    if auth_mode == "header_key":
        headers[HOOK_KEY_HEADER] = secret
    else:
        stamp = str(int(time.time()))
        msg = b"v1:" + stamp.encode() + b":" + delivery.encode() + b":" + raw
        headers["OAF-Webhook-Timestamp"] = stamp
        headers["OAF-Webhook-Signature"] = "v1=" + hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()
    status, answer = 0, None
    for _ in range(4):
        req = urllib.request.Request(api.url + path, data=raw, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=150) as resp:
                text, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            text, status = exc.read(), exc.code
        except OSError as exc:
            raise Fail(f"exercise: calling the webhook: {type(exc).__name__}") from None
        try:
            answer = json.loads(text) if text else None
        except ValueError:
            answer = text.decode("utf-8", errors="replace")
        if status != 503:  # the same delivery key on a retry: the same firing, never a second
            break
        time.sleep(5)
    return status, answer


def webhook_of(api: Api, wf_id: str, version: int) -> dict:
    hooks = [t for t in workflow_triggers(api, wf_id, version) if t.get("kind") == "webhook"]
    if not hooks:
        raise Fail("exercise: the published workflow has no enabled webhook trigger to call")
    return hooks[0]


def fire(api: Api, wf_id: str, version: int, given: dict, bound_s: float, on_waiting=None,
         manual: bool = False) -> list[dict]:
    """Start the published workflow the way its own triggers would: each enabled non-webhook
    trigger test-fired (``testTrigger``: its own clock or feed cannot be waited for), each webhook
    called with ``given``; with no trigger M11 serves (or ``manual``), a manual start of the
    published version with ``given``. Every run is read to its end and returned."""
    run_ids = []
    triggers = [] if manual else workflow_triggers(api, wf_id, version)
    for t in triggers:
        if t.get("kind") == "webhook":
            continue
        got = api.ok("POST", f"/v1/triggers/{t['id']}/test", {}, expect=(200, 202))
        if got.get("run_id"):
            run_ids.append(str(got["run_id"]))
    if not run_ids:
        started = api.ok("POST", "/v1/runs", {"definition": {"kind": "workflow", "id": wf_id, "version": version},
                                               "input": given},
                         headers={"Idempotency-Key": str(uuid.uuid4())})
        run_ids.append(str(started.get("id") or started.get("run_id")))
    return [wait_run(api, r, bound_s, on_waiting) for r in run_ids]


class TriggersLeftOn(Exception):
    """A workflow's trigger could not be confirmed off. A published schedule or watcher left on
    keeps running, and spending the shared key, after the bench has moved on: the run stops here
    and names what may still be enabled."""


def disable_triggers(api: Api, wf_id: str) -> int:
    """Every trigger of the workflow turned off once its task is over, each answer checked and the
    list read again to confirm none is still enabled. Raises ``TriggersLeftOn`` (naming the
    workflow and its triggers) on any refusal or anything it could not read."""
    q = urllib.parse.urlencode({"target_id": wf_id})

    def mine() -> list[dict]:
        try:
            return [t for t in api.pages(f"/v1/triggers?{q}") if (t.get("target") or {}).get("id") == wf_id]
        except Fail as exc:
            raise TriggersLeftOn(f"workflow {wf_id}: its triggers could not be listed ({exc})") from None

    n, refused = 0, []
    for t in mine():
        if t.get("enabled") is not False:
            status, out = api.call("POST", f"/v1/triggers/{t['id']}/disable", {})
            if status in (200, 201, 202, 204):
                n += 1
            else:
                refused.append(f"{t['id']} ({status} {_code(out)})")
    still = [t["id"] for t in mine() if t.get("enabled") is not False]
    if refused or still:
        raise TriggersLeftOn(f"workflow {wf_id}: trigger(s) {sorted(set(still) | {r.split()[0] for r in refused})} "
                             f"may still be enabled" + (f"; disable answered {', '.join(refused)}" if refused else ""))
    return n


def workflow_test_runs(api: Api, wf_id: str) -> int:
    return sum(1 for r in api.pages(f"/v1/runs?workflow_id={urllib.parse.quote(wf_id)}") if r.get("test"))


def agent_runs(api: Api, agent_id: str) -> int:
    return len(api.pages(f"/v1/runs?agent_id={urllib.parse.quote(agent_id)}"))


def run_steps(api: Api, run_id: str) -> dict[str, str]:
    """Each node of a run: ``produced`` when a step of it succeeded with output, else its status."""
    seen: dict[str, str] = {}
    for step in api.pages(f"/v1/runs/{run_id}/steps"):
        node = step.get("node_id")
        if not node:
            continue
        status = str(step.get("status"))
        output = step.get("output")
        produced = status == "succeeded" and not (isinstance(output, list) and not output)
        if produced or node not in seen:
            seen[node] = "produced" if produced else status
    return seen


def answer_humans(api: Api, values: dict[str, object], answered: list[str], approve: bool = True):
    """An ``on_waiting`` that submits each open form of the run with ``values`` (by field name,
    matched loosely to the form's own fields) and approves (or, ``approve=False``, rejects) each
    open approval."""

    def look(run_id: str | None) -> int:
        """Answers what is open (of ``run_id``, or of any run when None); returns how many."""
        n = 0
        for kind in ("form", "workflow_approval"):
            q = urllib.parse.urlencode({"kind": kind, "status": "open", **({"run_id": run_id} if run_id else {})})
            for a in api.pages(f"/v1/pending-actions?{q}", limit=50, max_pages=1):
                if a["id"] in answered:
                    continue
                if kind == "form":
                    body = {"values": fill_form(a.get("form_schema") or (a.get("details") or {}).get("form_schema"),
                                                values), "comment": "benchmark"}
                    path = f"/v1/pending-actions/{a['id']}/submit"
                else:
                    body = {"comment": "benchmark"}
                    path = f"/v1/pending-actions/{a['id']}/{'approve' if approve else 'reject'}"
                status, _ = api.call("POST", path, body)
                if status in (200, 201, 202):
                    answered.append(a["id"])
                    n += 1
        return n
    return look


def fill_form(schema: object, values: dict[str, object]) -> dict[str, object]:
    """The form's own field names filled from ``values``: a field takes the value whose key it
    contains or is contained in (``employee_name`` takes ``name``), else the first unused value of
    a matching type. With no readable schema, ``values`` as given."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not props:
        return dict(values)
    out: dict[str, object] = {}
    unused = dict(values)
    for field, spec in props.items():
        f = field.lower()
        key = next((k for k in unused if k.lower() in f or f in k.lower()), None)
        if key is None:
            want = (spec or {}).get("type") if isinstance(spec, dict) else None
            key = next((k for k, v in unused.items()
                        if (want in ("number", "integer")) == isinstance(v, (int, float))), None)
        if key is not None:
            out[field] = unused.pop(key)
    return out
