# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The phase 3 exit's in-box call script (`BOX_CALLS` in tests/integration/test_phase3_exit.py) runs
with no `/run/oaf/spec.json`, which the engine harness removes once read (oaf-engines#134), and
calls the connection's API route on the box's own broker.

The script is lifted out of the suite by its assignment (ast, not text slicing) and run here in a
child Python, with the box's environment, against a local HTTP server standing in for the broker,
so where its requests went is read from the server rather than from the script.
"""

from __future__ import annotations

import ast
import http.server
import json
import os
import pathlib
import subprocess
import sys
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SUITE = ROOT / "tests" / "integration" / "test_phase3_exit.py"
BOOT = ("import json,sys;m=json.load(sys.stdin);g={'DATA':m['data']};exec(m['code'],g);"
        "sys.stdout.write(json.dumps(g['RESULT']))")


def _box_calls_source() -> str:
    tree = ast.parse(SUITE.read_text(encoding="utf-8"))
    found = [n.value.value for n in tree.body if isinstance(n, ast.Assign)
             and [getattr(t, "id", None) for t in n.targets] == ["BOX_CALLS"]
             and isinstance(n.value, ast.Constant)]
    assert len(found) == 1, f"expected one BOX_CALLS string in {SUITE.name}, found {len(found)}"
    return found[0]


class BoxCallsNeedNoRunFiles(unittest.TestCase):
    def setUp(self) -> None:
        self.seen: list[tuple[str, str | None]] = []
        seen = self.seen

        class Broker(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Authorization")))
                body = b'{"login": "x"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Broker)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_calls_go_to_the_connections_api_route_on_the_boxs_broker(self) -> None:
        self.assertFalse(pathlib.Path("/run/oaf/spec.json").exists(), "this host has a /run/oaf/spec.json")
        broker = f"http://127.0.0.1:{self.server.server_address[1]}/"
        done = subprocess.run(
            [sys.executable, "-I", "-c", BOOT],
            input=json.dumps({"code": _box_calls_source(),
                              "data": {"connection_id": "conn_abc", "path": "/user", "calls": 2}}),
            capture_output=True, text=True, timeout=60,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OAF_BROKER_URL": broker,
                 "OAF_BROKER_TOKEN": "broker-token-of-the-box"})
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        out = json.loads(done.stdout)
        self.assertEqual([c["status"] for c in out["calls"]], [200, 200])
        self.assertEqual(self.seen, [("/c/conn_abc.github_api/user", "Bearer broker-token-of-the-box")] * 2)


if __name__ == "__main__":
    unittest.main()
