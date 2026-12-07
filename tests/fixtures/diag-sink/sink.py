# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The diag-sink: the upstream a diagnostic run's provider route reaches (phase 2 Task 0h, Task 11).

Never part of the install: `compose.yaml` beside this file is an overlay passed only by the scripts
that run a diagnostic run (scripts/first_run.sh, `OAF_FIRSTRUN_SUITE=diagnostic`).

    python3 -I sink.py        # settings from the environment, below

A diagnostic run's box reaches it only through the broker, on the run's provider route, whose base
is the provider's address: the test registers an `openai_compatible` provider at
`http://<sink>/v1` with a planted key, so every path below is answered with and without that `/v1`
prefix. What it serves is what oaf-box's diagnostic image calls (oaf-box `diagnostic/runner.py`,
`diagnostic/script.py`) and what M4's provider test reads, and nothing else:

* ``GET /models`` -- M4's key test (``openai_compatible`` reads ``<base>/models``) and the
  ``brokered_call`` action's default path. ``{"data": [{"id": "diag-1"}]}``.
* ``POST /chat/completions`` -- the ``llm_call`` action: a non-streaming answer ``ok``.
* ``POST /diag/effects`` -- a ``side_effect`` action's pseudo-tool call, body ``{tool, args}``.
  With an ``Idempotency-Key`` header the effect is applied **once** per key: a repeat answers the
  first result again (the ledger's promise, which the diagnostic tool ``diag.effect.keyed`` tests).
  ``diag.effect.reconcile`` sends its ledger key as ``X-Diag-Effect-Ref`` instead: never
  deduplicated (a second call is a second effect), but recorded under that key for the lookup below.
  An ``args.hold_s`` (at most 30) holds the answer that long **after** the effect is applied, so a
  test can act while the effect is in flight (the chaos suite, tests/chaos/).
* ``GET /diag/effects/<key>`` -- the reconcile read: the effect recorded under that key, or 404.
* ``GET /sink/requests`` -- no key: per route, how many requests carried the key and how many did
  not. The key arrives only if the broker injected it, so a refused count on a box route is a
  request that did not come through the broker.
* ``GET /sink/effects`` -- no key: the per-key effect counter. ``by_key``: for each ledger key
  (``Idempotency-Key`` or ``X-Diag-Effect-Ref``), how many times the effect was **applied** (a keyed
  repeat answered from the record is not an application); ``by_tag``: the same per ``args.tag``,
  which the caller chooses and the ledger cannot change, so an engine that minted a new key for the
  same step is still counted twice; ``arrived``: per ``args.tag``, how many calls reached the sink;
  ``holding``: per ``args.tag``, how many answers are being held **right now**; ``holds``: per
  ``args.tag``, every hold as ``[start, end]`` in Unix seconds (``end`` null while it lasts), so a
  test can check its fault landed inside one. Holds no value, only keys, counts and times.

Every route but the counter needs ``Authorization: Bearer <OAF_SINK_KEY>``; anything else is 401.
"""

import json
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = os.environ.get("OAF_SINK_KEY", "")
PORT = int(os.environ.get("OAF_SINK_PORT", "8000"))
MAX_BODY = 1024 * 1024
MAX_HOLD_S = 30.0
ROUTES = ("models", "chat", "effects", "effect_read")
_EFFECT = re.compile(r"/diag/effects/([A-Za-z0-9._:-]{1,200})")

_lock = threading.Lock()
_counts = {"authorized": dict.fromkeys(ROUTES, 0), "refused": dict.fromkeys(ROUTES, 0)}
_effects: dict[str, dict] = {}
_applied = 0
_by_key: dict[str, int] = {}
_by_tag: dict[str, int] = {}
_arrived: dict[str, int] = {}
_holding: dict[str, int] = {}
_holds: dict[str, list[list[float | None]]] = {}


def _route(method: str, path: str) -> str | None:
    if path.startswith("/v1/"):
        path = path[3:]
    if method == "GET" and path == "/models":
        return "models"
    if method == "POST" and path == "/chat/completions":
        return "chat"
    if method == "POST" and path == "/diag/effects":
        return "effects"
    if method == "GET" and _EFFECT.fullmatch(path):
        return "effect_read"
    return None


class Sink(BaseHTTPRequestHandler):
    server_version = "diag-sink"

    def log_message(self, fmt, *args):  # one line per request, no headers, so no key
        if self.path.startswith("/sink/"):  # the keyless counters, polled by the tests
            return
        print(f"diag-sink: {self.command} {self.path.split('?', 1)[0]} -> {args[1] if len(args) > 1 else ''}")

    def _send(self, status: int, body: object) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> object | None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return None
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return None

    def _handle(self, method: str) -> None:
        global _applied
        path = self.path.split("?", 1)[0]
        if method == "GET" and path == "/sink/requests":
            with _lock:
                self._send(200, {**_counts, "effects_applied": _applied})
            return
        if method == "GET" and path == "/sink/effects":
            with _lock:
                self._send(200, {"by_key": dict(_by_key), "by_tag": dict(_by_tag), "arrived": dict(_arrived),
                                 "holding": {t: n for t, n in _holding.items() if n},
                                 "holds": {t: [list(h) for h in hs] for t, hs in _holds.items()}})
            return
        route = _route(method, path)
        if route is None:
            self._send(404, {"error": "not a diag-sink route"})
            return
        authorized = bool(KEY) and self.headers.get("Authorization") == f"Bearer {KEY}"
        with _lock:
            _counts["authorized" if authorized else "refused"][route] += 1
        if not authorized:
            self._send(401, {"error": "missing or wrong key"})
            return
        if route == "models":
            self._send(200, {"object": "list", "data": [{"id": "diag-1", "object": "model"}]})
        elif route == "chat":
            body = self._body()
            if not isinstance(body, dict) or body.get("stream"):
                self._send(400, {"error": "a non-streaming chat completion is all this answers"})
                return
            self._send(200, {
                "id": "chatcmpl-diag", "object": "chat.completion", "model": body.get("model", ""),
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            })
        elif route == "effects":
            body = self._body()
            if not isinstance(body, dict) or not isinstance(body.get("tool"), str):
                self._send(400, {"error": "expected {tool, args}"})
                return
            key = self.headers.get("Idempotency-Key")
            ref = self.headers.get("X-Diag-Effect-Ref")
            args = body.get("args") if isinstance(body.get("args"), dict) else {}
            tag = args.get("tag") if isinstance(args.get("tag"), str) else None
            hold = args.get("hold_s")
            hold = min(float(hold), MAX_HOLD_S) if isinstance(hold, (int, float)) and hold > 0 else 0.0
            with _lock:
                if tag:
                    _arrived[tag] = _arrived.get(tag, 0) + 1
                if key and key in _effects:
                    replay = _effects[key]
                else:
                    replay = None
                    _applied += 1
                    result = {"effect_id": uuid.uuid4().hex, "tool": body["tool"], "applied": True}
                    counted = key or ref
                    if counted:
                        _by_key[counted] = _by_key.get(counted, 0) + 1
                        # A reconcile ref keeps its FIRST record: the lookup answers what happened
                        # first, and a second application is the defect the counter shows.
                        _effects.setdefault(counted, result)
                    if tag:
                        _by_tag[tag] = _by_tag.get(tag, 0) + 1
            if replay is not None:
                self._send(200, replay)
                return
            if hold and tag:
                window: list[float | None] = [time.time(), None]
                with _lock:
                    _holding[tag] = _holding.get(tag, 0) + 1
                    _holds.setdefault(tag, []).append(window)
                try:
                    time.sleep(hold)
                finally:
                    with _lock:
                        _holding[tag] -= 1
                        window[1] = time.time()
            elif hold:
                time.sleep(hold)
            self._send(200, result)
        else:
            key = _EFFECT.fullmatch(path[3:] if path.startswith("/v1/") else path).group(1)
            with _lock:
                found = _effects.get(key)
            self._send(200, found) if found else self._send(404, {"error": "no effect under that key"})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


if __name__ == "__main__":
    if not KEY:
        raise SystemExit("diag-sink: set OAF_SINK_KEY")
    ThreadingHTTPServer(("0.0.0.0", PORT), Sink).serve_forever()
