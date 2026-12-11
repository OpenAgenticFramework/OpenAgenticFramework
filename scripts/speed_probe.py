#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Where an assistant chat's time goes, measured on a live install through its public API.

    OAF_PROBE_URL=https://app.example.com OAF_PROBE_CREDS_FILE=~/.oaf-probe-user \\
        python3 -I scripts/speed_probe.py [--json] [--bound 180]

It signs in as an ordinary user, opens a builder conversation (``build_agent``), sends a message
that makes the assistant call at least one read tool, then one short follow-up, approves any card
the assistant raises (the user is the person here), and ends the conversation so it holds no box.
It then reads the conversation's run events and prints, in seconds:

* request -> ``run.run.queued``, queued -> ``run.run.started`` (box start),
  started -> ``run.engine.started`` (engine start);
* each ``run.input.received`` -> ``run.input.accepted`` (message pickup);
* each model call (``run.llm_call.started`` -> ``.completed``), each tool call
  (``run.tool_call.started`` -> ``.completed``) and the gap from a tool's completion to the next
  model call;
* each message's total: the user's send -> the ``run.output.produced`` that answered it.

Every span is taken from the install's own timestamps (the conversation's ``created_at`` and the
events' ``time``; a message counts as sent when its ``run.input.received`` is written, during the
send request), so the probe's own clock and network do not skew it. The round trip of each
request, and each answer as seen from here, are reported beside them. A run's assistant tool
events are written when the call returns, so a tool's own span can read near zero; the gap after
it, up to the next model call, is where the box's work then shows.

Settings, from the environment:
  OAF_PROBE_URL         the install's base address (required); its ``/v1`` is the API
  OAF_PROBE_CREDS_FILE  a file holding ``email: ...`` and ``password: ...`` lines (or those two
                        values on two lines); an ``otpauth: ...`` line too if the user has a second
                        factor. Read, never printed
  OAF_PROBE_MESSAGE     the first message (default: one that needs a read tool)
  OAF_PROBE_FOLLOW_UP   the follow-up (default: a short thanks that needs no tool)
  OAF_PROBE_ORIGIN      the ``Origin`` sent (default: OAF_PROBE_URL; set it when the UI is served
                        from another address than the API)

Exit 0 when both messages were answered within the bound; 1 when the chat failed or ran past it
(what was measured is still printed); 2 on missing settings. Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

DEFAULT_MESSAGE = ("Before we build anything: look up which agents and connections this workspace "
                   "already has, and tell me in two sentences what you found. Do not create or "
                   "change anything yet.")
DEFAULT_FOLLOW_UP = "Thanks, that is all for now. Reply in one short sentence and do not build anything."
DEFAULT_BOUND_S = 180.0
POLL_S = 1.0
OUTAGE_S = 30
RUN_TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


class Fail(Exception):
    """The chat could not be completed; the message says where."""


# ---------------------------------------------------------------------------- the timing math


def _ts(value: object) -> float | None:
    """An ISO 8601 timestamp as epoch seconds, or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _span(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else round(b - a, 3)


def analyse(events: list[dict], created_at: str | None, message_seqs: list[int]) -> list[dict]:
    """The rows of the table, from a run's events, when the conversation was created and the
    input ``seq`` each user message was queued as.

    A message is sent when M9 writes its ``run.input.received`` (in the transaction that queues
    it, during the send request), so every span here is on the install's clock. Each row is
    ``{"phase", "step", "seconds"}``; ``seconds`` is None when one end is missing. Model and tool
    calls are paired in order (an engine runs one call at a time) and each is filed under the
    message it follows."""
    evs = sorted(((_ts(e.get("time")), e) for e in events if _ts(e.get("time")) is not None),
                 key=lambda p: p[0])

    def first(kind: str, after: float | None = None, seq: object = None) -> float | None:
        return next((t for t, e in evs if e.get("type") == kind and (after is None or t >= after)
                     and (seq is None or (e.get("payload") or {}).get("seq") == seq)), None)

    sent = [first("run.input.received", seq=s) for s in message_seqs]

    def phase_of(t: float) -> str:
        n = 0
        for i, s in enumerate(sent):
            if s is not None and t >= s:
                n = i + 1
        return f"message {n}" if n else "start"

    rows: list[dict] = []

    def row(phase: str, step: str, seconds: float | None) -> None:
        rows.append({"phase": phase, "step": step, "seconds": seconds})

    queued = first("run.run.queued")
    started = first("run.run.started", queued)
    engine = first("run.engine.started", started)
    row("start", "request -> run.run.queued", _span(_ts(created_at), queued))
    row("start", "run.run.queued -> run.run.started (box start)", _span(queued, started))
    row("start", "run.run.started -> run.engine.started (engine start)", _span(started, engine))

    # Pickup: each input M9 queued (a message, or an approved card's answer) to the box's
    # acceptance of the same seq.
    for t, e in evs:
        if e.get("type") == "run.input.received":
            seq = (e.get("payload") or {}).get("seq")
            what = "message" if seq in message_seqs else "other"
            row(phase_of(t), f"{what} input {seq} received -> accepted (pickup)",
                _span(t, first("run.input.accepted", t, seq)))

    # Model and tool calls in order, and the gap from each tool's end to the next step.
    llm_open: list[float] = []
    tool_open: list[tuple[float, str]] = []
    n_llm = n_tool = 0
    tool_end: tuple[float, str] | None = None
    for t, e in evs:
        kind, payload = e.get("type"), e.get("payload") or {}
        if kind in ("run.llm_call.started", "run.tool_call.started") and tool_end is not None:
            nxt = "model call" if kind == "run.llm_call.started" else "tool call"
            row(phase_of(tool_end[0]), f"{tool_end[1]} done -> next {nxt}", _span(tool_end[0], t))
            tool_end = None
        if kind == "run.llm_call.started":
            llm_open.append(t)
        elif kind == "run.llm_call.completed" and llm_open:
            began = llm_open.pop(0)
            n_llm += 1
            latency = payload.get("latency_ms")
            note = f" (box timed {latency / 1000:.2f})" if isinstance(latency, (int, float)) else ""
            row(phase_of(began), f"model call {n_llm}{note}", _span(began, t))
        elif kind == "run.tool_call.started":
            tool_open.append((t, str(payload.get("tool_id") or "tool")))
        elif kind == "run.tool_call.completed" and tool_open:
            began, name = tool_open.pop(0)
            n_tool += 1
            label = f"tool call {n_tool} {name}"
            row(phase_of(began), label, _span(began, t))
            tool_end = (t, label)

    # Each message's total: its send to the first output produced after the box took it.
    for i, (seq, s) in enumerate(zip(message_seqs, sent)):
        took = first("run.input.accepted", s, seq) if s is not None else None
        row(f"message {i + 1}", "total: user send -> run.output.produced",
            _span(s, first("run.output.produced", took) if took is not None else None))
    # Grouped by phase (start, message 1, message 2...), event order kept within each.
    return sorted(rows, key=lambda r: 0 if r["phase"] == "start" else int(r["phase"].split()[-1]))


def render(rows: list[dict], header: str = "") -> str:
    """The table as text: phase, step, seconds."""
    width = max([len(r["step"]) for r in rows] + [4])
    lines = [header] if header else []
    lines.append(f"{'phase':<10}  {'step':<{width}}  {'seconds':>8}")
    for r in rows:
        secs = "-" if r["seconds"] is None else f"{r['seconds']:.2f}"
        lines.append(f"{r['phase']:<10}  {r['step']:<{width}}  {secs:>8}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- the API


def read_creds(path: str) -> dict[str, str]:
    """``email``, ``password`` and, if given, ``otpauth`` from the creds file."""
    text = Path(path).expanduser().read_text(encoding="utf-8")
    out: dict[str, str] = {}
    bare: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        key, sep, value = line.partition(":")
        if sep and key.strip().lower() in ("email", "password", "otpauth"):
            out[key.strip().lower()] = value.strip()
        else:
            bare.append(line)
    if "email" not in out and len(bare) >= 2:
        out["email"], out["password"] = bare[0], bare[1]
    if not out.get("email") or not out.get("password"):
        raise Fail("the creds file holds no email and password")
    return out


def totp_now(otpauth: str) -> str:
    """The current six-digit code of an ``otpauth://totp/...?secret=...`` URI (RFC 6238)."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(otpauth).query)
    secret = q.get("secret", [""])[0].upper()
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


class Api:
    def __init__(self, base: str, origin: str) -> None:
        self.base, self.origin, self.bearer = base.rstrip("/"), origin.rstrip("/"), ""
        self.round_trips: list[tuple[str, float]] = []

    def raw(self, method: str, path: str, body: object | None = None, auth: bool = True) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if auth:
            req.add_header("Authorization", f"Bearer {self.bearer}")
        else:
            req.add_header("X-OAF-Auth", "1")
        req.add_header("Origin", self.origin)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "oaf-speed-probe")
        if data is not None:
            req.add_header("Content-Type", "application/json")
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

    def call(self, method: str, path: str, body: object | None = None) -> tuple[int, object]:
        """A call, retried for up to ``OUTAGE_S`` while the install does not answer (0, 502, 503)."""
        deadline = time.monotonic() + OUTAGE_S
        while True:
            status, out = self.raw(method, path, body)
            if status not in (0, 502, 503) or time.monotonic() >= deadline:
                return status, out
            time.sleep(2)

    def ok(self, method: str, path: str, body: object | None = None) -> dict:
        status, out = self.call(method, path, body)
        if status not in (200, 201, 202):
            code = out.get("error", {}).get("code") if isinstance(out, dict) and isinstance(out.get("error"), dict) else ""
            raise Fail(f"{method} {path.split('?')[0]}: {status} {code}".strip())
        return out if isinstance(out, dict) else {}

    def timed(self, label: str, method: str, path: str, body: object | None = None) -> dict:
        began = time.monotonic()
        out = self.ok(method, path, body)
        self.round_trips.append((label, round(time.monotonic() - began, 3)))
        return out

    def sign_in(self, creds: dict[str, str]) -> None:
        status, out = self.raw("POST", "/v1/auth/login/password",
                               {"email": creds["email"], "password": creds["password"]}, auth=False)
        if status != 200 or not isinstance(out, dict):
            raise Fail(f"sign-in: {status}")
        if "access_token" not in out:
            if not creds.get("otpauth"):
                raise Fail("sign-in: the user has a second factor; add an otpauth: line to the creds file")
            status, out = self.raw("POST", "/v1/auth/login/second-factor",
                                   {"attempt_id": out.get("attempt_id"), "code": totp_now(creds["otpauth"])},
                                   auth=False)
            if status != 200 or not isinstance(out, dict) or "access_token" not in out:
                raise Fail(f"sign-in: second factor: {status}")
        self.bearer = str(out["access_token"])

    def events(self, run_id: str, after: str = "") -> tuple[list[dict], str]:
        """The run's events after the cursor, every page, and the new cursor."""
        out: list[dict] = []
        for _ in range(100):
            status, page = self.call("GET", f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else ""))
            items = page.get("items", []) if status == 200 and isinstance(page, dict) else []
            if not items:
                break
            out += items
            last = items[-1]
            if last.get("epoch") is None or last.get("seq") is None:
                break
            after = f"{last['epoch']}.{last['seq']}"
        return out, after


# ---------------------------------------------------------------------------- the chat


class Chat:
    def __init__(self, api: Api, bound_s: float) -> None:
        self.api = api
        self.deadline = time.monotonic() + bound_s
        self.bound_s = bound_s
        self.events: list[dict] = []
        self._after = ""
        self.approved: set[str] = set()
        conv = api.timed("create conversation", "POST", "/v1/assistant/conversations", {"mode": "build_agent"})
        self.id = str(conv["id"])
        self.created_at = conv.get("created_at")
        self.run_id = str(conv.get("run_id") or "")
        self.message_seqs: list[int] = []

    def _read(self) -> None:
        if not self.run_id:
            conv = self.api.ok("GET", f"/v1/assistant/conversations/{self.id}")
            self.run_id = str(conv.get("run_id") or "")
        if self.run_id:
            new, self._after = self.api.events(self.run_id, self._after)
            self.events += new

    def _approve(self) -> int:
        """Every open card of the run approved, as the person would in the UI; how many."""
        n = 0
        for kind in ("assistant_change", "tool_approval"):
            q = urllib.parse.urlencode({"kind": kind, "status": "open", "run_id": self.run_id, "limit": 50})
            status, page = self.api.call("GET", f"/v1/pending-actions?{q}")
            for action in (page.get("items", []) if status == 200 and isinstance(page, dict) else []):
                aid = str(action.get("id") or "")
                if not aid or aid in self.approved or str(action.get("run_id") or self.run_id) != self.run_id:
                    continue
                status, _ = self.api.call("POST", f"/v1/pending-actions/{aid}/approve", {"comment": "speed probe"})
                if status in (200, 201, 202):
                    self.approved.add(aid)
                    n += 1
        return n

    def _seqs(self, kind: str) -> dict[int, float]:
        out: dict[int, float] = {}
        for e in self.events:
            seq = (e.get("payload") or {}).get("seq")
            if e.get("type") == kind and isinstance(seq, int):
                out.setdefault(seq, _ts(e.get("time")) or 0.0)
        return out

    def say(self, text: str) -> None:
        """Send one message and wait until the assistant has answered it: an output produced after
        the box took the newest input (the message, or a card's answer), with no card left open."""
        n = len(self.message_seqs) + 1
        self._read()
        before = max(self._seqs("run.input.received"), default=0)
        began = time.monotonic()
        self.api.timed(f"send message {n}", "POST", f"/v1/assistant/conversations/{self.id}/messages", {"text": text})
        while True:
            self._read()
            approved = self._approve()
            received = self._seqs("run.input.received")
            if len(self.message_seqs) < n:
                mine = [s for s in received if s > before]
                if mine:
                    self.message_seqs.append(min(mine))
            accepted = self._seqs("run.input.accepted")
            newest = max(received, default=0)
            answered = (len(self.message_seqs) == n and newest in accepted and not approved
                        and any(e.get("type") == "run.output.produced"
                                and (_ts(e.get("time")) or 0) >= accepted[newest] for e in self.events))
            if answered:
                self.api.round_trips.append((f"message {n}: send -> answer seen here", round(time.monotonic() - began, 3)))
                return
            status, run = self.api.call("GET", f"/v1/runs/{self.run_id}")
            state = run.get("status") if status == 200 and isinstance(run, dict) else None
            if state in RUN_TERMINAL:
                raise Fail(f"message {n}: the assistant's run ended {state} ({run.get('status_reason')})")
            if time.monotonic() >= self.deadline:
                raise Fail(f"message {n}: not answered within the {self.bound_s:.0f} s bound (run {state})")
            time.sleep(POLL_S)

    def end(self) -> str:
        """The conversation discarded and its run cancelled, so it holds no box. Said, never raised."""
        notes = []
        status, _ = self.api.call("POST", f"/v1/assistant/conversations/{self.id}/discard", {})
        if status not in (200, 201, 202):
            notes.append(f"discard answered {status}")
        if self.run_id:
            _, run = self.api.call("GET", f"/v1/runs/{self.run_id}")
            if isinstance(run, dict) and run.get("status") not in RUN_TERMINAL:
                status, _ = self.api.call("POST", f"/v1/runs/{self.run_id}/cancel", {})
                if status not in (200, 201, 202, 409):  # 409: already ending (the discard's cancel)
                    notes.append(f"cancel answered {status}")
            for _ in range(15):
                _, run = self.api.call("GET", f"/v1/runs/{self.run_id}")
                if isinstance(run, dict) and run.get("status") in RUN_TERMINAL:
                    return f"run {self.run_id} {run['status']}" + (f" ({'; '.join(notes)})" if notes else "")
                time.sleep(2)
            notes.append("the run was not seen to end")
        return "; ".join(notes) or "ended"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--bound", type=float, default=DEFAULT_BOUND_S, help="seconds the whole chat may take")
    ap.add_argument("--events-out", help="also write the run's raw events (the conversation and tool results), as JSON lines, to this file, readable only by you")
    args = ap.parse_args(argv)

    url, creds_file = os.environ.get("OAF_PROBE_URL", ""), os.environ.get("OAF_PROBE_CREDS_FILE", "")
    if not url or not creds_file:
        print("speed-probe: set OAF_PROBE_URL and OAF_PROBE_CREDS_FILE", file=sys.stderr)
        return 2
    message = os.environ.get("OAF_PROBE_MESSAGE") or DEFAULT_MESSAGE
    follow_up = os.environ.get("OAF_PROBE_FOLLOW_UP") or DEFAULT_FOLLOW_UP
    api = Api(url, os.environ.get("OAF_PROBE_ORIGIN") or url)
    chat, error, ended = None, "", ""
    try:
        api.sign_in(read_creds(creds_file))
        chat = Chat(api, args.bound)
        chat.say(message)
        chat.say(follow_up)
    except (Fail, OSError) as exc:
        error = str(exc)
    finally:
        if chat is not None:
            ended = chat.end()
            try:
                chat._read()  # the events written while it ended
            except Fail:
                pass
    rows = analyse(chat.events, chat.created_at, chat.message_seqs) if chat else []
    tools = sum(1 for e in (chat.events if chat else []) if e.get("type") == "run.tool_call.completed")
    if chat and not error and tools == 0:
        error = "the assistant used no tool, so the tool timings are missing (try OAF_PROBE_MESSAGE)"
    if args.events_out and chat:
        # The raw events hold the conversation and tool results: owner-only, like a credential.
        fd = os.open(args.events_out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for e in chat.events:
                f.write(json.dumps(e, default=str) + "\n")
    result = {"url": url, "conversation_id": chat.id if chat else None, "run_id": chat.run_id if chat else None,
              "ok": not error, "error": error or None, "ended": ended or None, "approved_cards": len(chat.approved) if chat else 0,
              "rows": rows, "round_trips": [{"step": s, "seconds": v} for s, v in api.round_trips]}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(render(rows, f"speed probe: {url}  run {result['run_id']}  (install's clock)"))
        print()
        print("as seen from here (request round trips, seconds):")
        for s, v in api.round_trips:
            print(f"  {s:<40} {v:>8.2f}")
        print(f"cards approved: {result['approved_cards']}; end: {ended or '-'}")
        if error:
            print(f"speed-probe: FAIL: {error}", file=sys.stderr)
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main())
