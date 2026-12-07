# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The diag-sink's per-key effect counter, which the chaos suite measures "a step ran twice" on.

tests/fixtures/diag-sink/sink.py, served in-process on a free port. What the chaos suite relies on:

* a keyed repeat (same `Idempotency-Key`) is answered from the record and is NOT a second effect;
* a reconcile call (`X-Diag-Effect-Ref`) is never deduplicated: a second call IS a second effect,
  counted under its key and under its `args.tag`, and the lookup finds the first record;
* `arrived` counts a call before its held answer is sent, `holding` says a hold is in progress
  right now, and `holds` records each hold's start and end, so a test can strike while a call is
  held and prove afterwards that it did.
"""

import importlib.util
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

SINK = Path(__file__).resolve().parent / "fixtures" / "diag-sink" / "sink.py"
KEY = "sk-PLANTED-test"


def _load():
    os.environ["OAF_SINK_KEY"] = KEY
    spec = importlib.util.spec_from_file_location("diag_sink_under_test", SINK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DiagSinkCounter(unittest.TestCase):
    def setUp(self) -> None:
        self.sink = _load()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.sink.Sink)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _call(self, method, path, body=None, headers=None, key=True):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if key:
            req.add_header("Authorization", f"Bearer {KEY}")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def _effects(self):
        return self._call("GET", "/sink/effects", key=False)[1]

    def test_keyed_repeat_is_one_effect(self):
        body = {"tool": "diag.effect.keyed", "args": {"tag": "t:k"}}
        first = self._call("POST", "/v1/diag/effects", body, {"Idempotency-Key": "k1"})
        again = self._call("POST", "/v1/diag/effects", body, {"Idempotency-Key": "k1"})
        self.assertEqual(first, again)
        effects = self._effects()
        self.assertEqual(effects["by_key"], {"k1": 1})
        self.assertEqual(effects["by_tag"], {"t:k": 1})
        self.assertEqual(effects["arrived"], {"t:k": 2})

    def test_reconcile_repeat_is_two_effects_and_lookup_finds_the_first(self):
        body = {"tool": "diag.effect.reconcile", "args": {"tag": "t:r"}}
        _, first = self._call("POST", "/diag/effects", body, {"X-Diag-Effect-Ref": "r1"})
        _, second = self._call("POST", "/diag/effects", body, {"X-Diag-Effect-Ref": "r1"})
        self.assertNotEqual(first["effect_id"], second["effect_id"])
        effects = self._effects()
        self.assertEqual(effects["by_key"], {"r1": 2})
        self.assertEqual(effects["by_tag"], {"t:r": 2})
        status, found = self._call("GET", "/v1/diag/effects/r1")
        self.assertEqual((status, found["effect_id"]), (200, first["effect_id"]))
        self.assertEqual(self._call("GET", "/diag/effects/nope")[0], 404)

    def test_a_new_key_for_the_same_tag_is_still_counted_twice(self):
        body = {"tool": "diag.effect.keyed", "args": {"tag": "t:x"}}
        self._call("POST", "/diag/effects", body, {"Idempotency-Key": "a"})
        self._call("POST", "/diag/effects", body, {"Idempotency-Key": "b"})
        self.assertEqual(self._effects()["by_tag"], {"t:x": 2})

    def test_arrival_is_counted_before_the_held_answer(self):
        body = {"tool": "diag.effect.reconcile", "args": {"tag": "t:h", "hold_s": 1.5}}
        started = time.monotonic()
        threading.Thread(target=self._call, args=("POST", "/diag/effects", body,
                                                  {"X-Diag-Effect-Ref": "h1"}), daemon=True).start()
        deadline = started + 1.0
        while time.monotonic() < deadline and self._effects()["arrived"].get("t:h") != 1:
            time.sleep(0.05)
        effects = self._effects()
        self.assertEqual(effects["arrived"].get("t:h"), 1)
        self.assertEqual(effects["holding"].get("t:h"), 1, "the hold in progress is not reported")
        [[start, end]] = effects["holds"]["t:h"]
        self.assertIsNone(end)
        self.assertLess(time.monotonic() - started, 1.5, "arrival was not visible while the answer was held")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self._effects()["holding"].get("t:h"):
            time.sleep(0.05)
        effects = self._effects()
        self.assertNotIn("t:h", effects["holding"], "a finished hold is still reported as in progress")
        [[start2, end2]] = effects["holds"]["t:h"]
        self.assertEqual(start2, start)
        self.assertGreaterEqual(end2 - start2, 1.4)

    def test_unkeyed_effect_route_is_refused_and_not_counted(self):
        status, _ = self._call("POST", "/diag/effects", {"tool": "diag.effect.plain", "args": {"tag": "t:n"}},
                               key=False)
        self.assertEqual(status, 401)
        self.assertEqual(self._effects(), {"by_key": {}, "by_tag": {}, "arrived": {}, "holding": {}, "holds": {}})


if __name__ == "__main__":
    unittest.main()
