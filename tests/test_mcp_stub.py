# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the MCP stub, tests/fixtures/mcp-stub/stub.py, and for how ``phase3`` mode wires
it in. Run from the repository root:

    python3 -I -m unittest discover -s tests -v

The stub is a test device for the live MCP tool check (tests/integration/test_mcp_tool_live.py),
and that check's verdict rests on two of its properties: it speaks the transport the platform's
import and the box's client speak, and its marker cannot be produced without a call reaching it.
So both are held here, over a real socket, along with the shape oaf-api's import requires of a
listing (a tool name that is already its own pin segment).

What these do NOT cover: TLS (the stub's ``ssl`` wrapping is exercised only by the live check), and
whether a real install's egress proxy and broker admit the stub (that is the live check itself).
"""

import importlib.util
import json
import re
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUB = ROOT / "tests" / "fixtures" / "mcp-stub" / "stub.py"
COMPOSE = ROOT / "tests" / "fixtures" / "mcp-stub" / "compose.yaml"
FIRST_RUN = ROOT / "scripts" / "first_run.sh"
LIVE = ROOT / "tests" / "integration" / "test_mcp_tool_live.py"

_spec = importlib.util.spec_from_file_location("mcp_stub", STUB)
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)

KEY = b"k" * 32


class _Server(unittest.TestCase):
    def setUp(self) -> None:
        server = stub.serve("127.0.0.1", 0, key=KEY, quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(self, body: object, path: str = "/mcp", raw: bytes | None = None) -> tuple[int, dict | None]:
        data = raw if raw is not None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                text = resp.read()
                return resp.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as exc:
            text = exc.read()
            return exc.code, (json.loads(text) if text else None)

    def rpc(self, method: str, params: object = None, rid: int = 1) -> dict:
        body = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            body["params"] = params
        status, out = self.post(body)
        self.assertEqual(status, 200, out)
        assert out is not None
        return out


class TheTransport(_Server):
    def test_initialize_answers_the_asked_version_when_it_knows_it(self):
        out = self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                      "clientInfo": {"name": "t", "version": "1"}})
        self.assertEqual(out["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", out["result"]["capabilities"])

    def test_initialize_answers_its_newest_version_for_one_it_does_not_know(self):
        out = self.rpc("initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(out["result"]["protocolVersion"], stub.VERSIONS[0])

    def test_a_notification_is_accepted_with_no_body(self):
        status, out = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((status, out), (202, None))

    def test_ping_answers_an_empty_result(self):
        self.assertEqual(self.rpc("ping")["result"], {})

    def test_an_unknown_method_is_method_not_found(self):
        self.assertEqual(self.rpc("resources/list")["error"]["code"], -32601)

    def test_a_body_that_is_not_one_request_object_is_refused(self):
        status, out = self.post([{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
        self.assertEqual(out["error"]["code"], -32600)
        status, out = self.post(None, raw=b"{not json")
        self.assertEqual((status, out["error"]["code"]), (400, -32700))

    def test_only_the_mcp_path_answers(self):
        status, _ = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, path="/other")
        self.assertEqual(status, 404)

    def test_get_offers_no_stream(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(self.base + "/mcp", timeout=10)
        self.assertEqual(caught.exception.code, 405)


class TheTool(_Server):
    def test_the_listing_is_one_tool_whose_name_is_its_own_pin_segment(self):
        tools = self.rpc("tools/list", {})["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["echo_marker"])
        name = tools[0]["name"]
        # oaf-api's name rule, and its segment rule (mcp_tool_id): the broker admits a call only
        # when params.name IS the segment, so the two must be the same string.
        self.assertRegex(name, r"^[A-Za-z0-9_.-]{1,128}$")
        segment = re.sub(r"[^a-z0-9_]", "_", name.lower())
        self.assertEqual(segment, name)
        schema = tools[0]["inputSchema"]
        self.assertEqual((schema["type"], schema["required"]), ("object", ["text"]))
        self.assertIs(schema["additionalProperties"], False)

    def test_a_call_answers_the_marker_and_the_text(self):
        out = self.rpc("tools/call", {"name": "echo_marker", "arguments": {"text": "kite42"}})
        text = out["result"]["content"][0]["text"]
        self.assertFalse(out["result"]["isError"])
        self.assertEqual(text, f"{stub.marker(KEY, 'kite42')} kite42")
        self.assertRegex(text, r"^mcpmark-[0-9a-f]{12} kite42$")

    def test_the_marker_is_stable_per_text_and_depends_on_the_key(self):
        self.assertEqual(stub.marker(KEY, "a"), stub.marker(KEY, "a"))
        self.assertNotEqual(stub.marker(KEY, "a"), stub.marker(KEY, "b"))
        self.assertNotEqual(stub.marker(KEY, "a"), stub.marker(b"x" * 32, "a"))

    def test_another_tool_name_is_refused(self):
        out = self.rpc("tools/call", {"name": "Echo_Marker", "arguments": {"text": "a"}})
        self.assertEqual(out["error"]["code"], -32602)

    def test_a_call_without_text_is_a_tool_error_not_a_marker(self):
        out = self.rpc("tools/call", {"name": "echo_marker", "arguments": {}})
        self.assertTrue(out["result"]["isError"])
        self.assertNotIn("mcpmark-", json.dumps(out))


class TheLogLines(unittest.TestCase):
    """The live check reads these with ``docker logs``; their shape is its input."""

    def test_a_call_logs_its_request_and_the_marker_it_issued(self):
        lines: list[str] = []
        stub.answer({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "echo_marker", "arguments": {"text": "kite"}}}, KEY, lines.append)
        self.assertEqual(lines[0], "MCP-STUB-REQUEST tools/call")
        self.assertTrue(lines[1].startswith("MCP-STUB-CALL "))
        logged = json.loads(lines[1][len("MCP-STUB-CALL "):])
        self.assertEqual(logged, {"name": "echo_marker", "text": "kite",
                                  "marker": stub.marker(KEY, "kite")})

    def test_a_refused_call_logs_no_marker(self):
        lines: list[str] = []
        stub.answer({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "other", "arguments": {"text": "kite"}}}, KEY, lines.append)
        self.assertFalse([x for x in lines if x.startswith("MCP-STUB-CALL ")])


class ThePhase3Wiring(unittest.TestCase):
    """Text properties of the install script and the overlay: they say the stub is passed and its
    certificate made, not that either works on a host."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.script = FIRST_RUN.read_text(encoding="utf-8")
        cls.compose = COMPOSE.read_text(encoding="utf-8")

    def test_phase3_mode_passes_the_overlay(self):
        block = re.search(r"\n  phase3\) TEST_NAME=.*?;;", self.script, re.S)
        self.assertIsNotNone(block, "the phase3 case is no longer in scripts/first_run.sh")
        self.assertIn("-f tests/fixtures/mcp-stub/compose.yaml", block.group(0))
        self.assertIn("--profile e2e", block.group(0))

    def test_the_certificate_is_signed_before_the_ca_key_is_removed(self):
        signed = self.script.find('-out "$t/mcp-stub.pem"')
        self.assertGreater(signed, 0, "the MCP stub's certificate is not made in first_run.sh")
        removed = self.script.find('rm -f "$t/ca.key"', signed)
        self.assertGreater(removed, signed, "the CA key is removed before the MCP certificate is signed")
        # The GitHub stub's CA, not the Mattermost one: the runner and the broker both trust it.
        github_ca = self.script.rfind('"/CN=oaf repo slice test CA"', 0, signed)
        self.assertGreater(github_ca, 0, "the MCP certificate is not signed by the GitHub stub's CA")

    def test_the_overlay_mounts_what_the_script_writes(self):
        for name in ("mcp-stub.pem", "mcp-stub.key"):
            self.assertIn(f"$t/{name}", self.script)
            self.assertIn(f"{{OAF_SLICE2_TLS_DIR:?set by the script that runs the phase 3 exit}}/{name}",
                          self.compose)
        self.assertIn("profiles: [smoke, e2e]", self.compose)
        self.assertIn("networks: [github-stub]", self.compose)

    def test_the_live_check_disables_the_inherited_gate_test(self):
        source = LIVE.read_text(encoding="utf-8")
        self.assertIn(
            "test_a_person_builds_an_agent_gives_it_knowledge_runs_it_and_undoes_a_change = None",
            source)
        self.assertIn('"route_kinds": ["key_test", "mcp"]', source)


if __name__ == "__main__":
    unittest.main()
