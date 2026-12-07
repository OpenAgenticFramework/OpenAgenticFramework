# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for e2e/exit_phase1/scan.py, the exit run's leak-scan reader (glue#36).

Review round 1 (3): an operation the scan did not read must fail the line, never be counted as
clean. Driven with a fake API; no browser and no stack. Run from the repository root:

    python3 -I -m unittest discover -s tests -v
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("exit_scan", ROOT / "e2e" / "exit_phase1" / "scan.py")
scan = importlib.util.module_from_spec(spec)
sys.modules["exit_scan"] = scan
spec.loader.exec_module(scan)


def doc(*paths, enum=None):
    out = {"paths": {}}
    for p in paths:
        params = [{"in": "path", "name": n, "schema": ({"enum": enum} if enum and n == "target_kind" else {})}
                  for n in scan.names_in(p)]
        out["paths"][p] = {"get": {"operationId": p, "parameters": params}}
    return out


class FakeApi:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, path):
        self.calls.append(path)
        for prefix, answer in self.routes.items():
            if path == prefix or (prefix.endswith("*") and path.startswith(prefix[:-1])):
                status, body = answer
                return status, body if isinstance(body, str) else json.dumps(body), {}
        return 404, json.dumps({"error": {"code": "request.not_found"}}), {}


class Scan(unittest.TestCase):
    def test_every_read_covered_has_no_problem(self):
        api = FakeApi({"/v1/providers": (200, {"items": [{"id": "prv_1"}]}), "/v1/providers/prv_1": (200, {"id": "prv_1"})})
        s = scan.run_scan(doc("/v1/providers", "/v1/providers/{provider_id}"), api, {"provider_id": "prv_1"})
        self.assertEqual(s.problems(), [])
        self.assertEqual(len(s.read), 2)

    def test_a_timed_out_read_fails(self):
        api = FakeApi({"/v1/events": (-1, "<unread: timeout>")})
        s = scan.run_scan(doc("/v1/events"), api, {})
        self.assertEqual(s.problems(), ["/v1/events: unread"])

    def test_an_unfillable_parameter_fails(self):
        s = scan.run_scan(doc("/v1/things/{gizmo_ref}"), FakeApi({}), {})
        self.assertEqual(len(s.problems()), 1)
        self.assertIn("not covered", s.problems()[0])
        self.assertEqual(s.read, {})

    def test_an_unreadable_collection_is_not_empty(self):
        api = FakeApi({"/v1/teams": (500, "boom")})
        s = scan.run_scan(doc("/v1/teams", "/v1/teams/{team_id}"), api, {})
        self.assertIn("/v1/teams/{team_id}", s.uncovered)

    def test_an_id_is_read_from_its_collection(self):
        api = FakeApi({"/v1/teams": (200, {"items": [{"id": "team_7"}]}), "/v1/teams/team_7": (200, {"id": "team_7"})})
        s = scan.run_scan(doc("/v1/teams", "/v1/teams/{team_id}"), api, {})
        self.assertEqual(s.problems(), [])
        self.assertIn("/v1/teams/team_7", api.calls)
        self.assertEqual(s.probed_absent, [])

    def test_an_empty_collection_is_probed_and_listed(self):
        api = FakeApi({"/v1/agents": (200, {"items": []})})
        s = scan.run_scan(doc("/v1/agents", "/v1/agents/{agent_id}"), api, {})
        self.assertEqual(s.problems(), [])
        self.assertEqual(s.probed_absent, ["/v1/agents/{agent_id}"])
        self.assertIn("/v1/agents/{agent_id}", s.read)

    def test_a_nested_empty_collection_is_empty_too(self):
        api = FakeApi({"/v1/agents": (200, {"items": []})})
        d = doc("/v1/agents", "/v1/agents/{agent_id}/threads", "/v1/threads/{thread_id}/messages")
        s = scan.run_scan(d, api, {})
        self.assertEqual(s.problems(), [])
        self.assertIn("/v1/threads/{thread_id}/messages", s.probed_absent)

    def test_a_parameter_declared_empty_is_probed_and_listed(self):
        s = scan.run_scan(doc("/v1/tenant/exports/{export_id}"), FakeApi({}), {}, {"export_id": ("create refused", 503)})
        self.assertEqual(s.problems(), [])
        self.assertEqual(s.probed_absent, ["/v1/tenant/exports/{export_id}"])

    def test_a_declared_empty_parameter_may_answer_the_refusal_status_and_nothing_else(self):
        api = FakeApi({"/v1/tenant/exports/*": (503, {"error": {"code": "platform.unavailable"}})})
        ok = scan.run_scan(doc("/v1/tenant/exports/{export_id}"), api, {}, {"export_id": ("create 503", 503)})
        self.assertEqual(ok.problems(), [])
        bad = scan.run_scan(doc("/v1/tenant/exports/{export_id}"), api, {}, {"export_id": ("create 409", 409)})
        self.assertEqual(len(bad.problems()), 1)

    def test_without_the_declaration_the_same_parameter_fails(self):
        s = scan.run_scan(doc("/v1/tenant/exports/{export_id}"), FakeApi({}), {})
        self.assertEqual(len(s.problems()), 1)

    def test_an_absent_id_answered_2xx_fails(self):
        api = FakeApi({"/v1/agents": (200, {"items": []}), "/v1/agents/*": (200, {"id": "x"})})
        s = scan.run_scan(doc("/v1/agents", "/v1/agents/{agent_id}"), api, {})
        self.assertEqual(len(s.problems()), 1)
        self.assertIn("cannot exist", s.problems()[0])

    def test_an_enum_parameter_prefers_the_provider_the_run_holds(self):
        api = FakeApi({"/v1/access/provider/prv_1": (200, {"ok": True})})
        s = scan.run_scan(doc("/v1/access/{target_kind}/{target_id}", enum=["agent", "provider"]), api, {"provider_id": "prv_1"})
        self.assertEqual(s.problems(), [])
        self.assertIn("/v1/access/provider/prv_1", api.calls)

    def test_a_real_read_that_is_not_2xx_is_not_covered(self):
        # Review round 2 (3): an error body is not the operation's data.
        api = FakeApi({"/v1/providers/prv_1": (404, {"error": {"code": "provider.not_found"}})})
        s = scan.run_scan(doc("/v1/providers/{provider_id}"), api, {"provider_id": "prv_1"})
        self.assertEqual(s.read, {})
        self.assertEqual(len(s.problems()), 1)
        self.assertIn("answered 404", s.problems()[0])

    def test_a_server_error_on_a_list_is_not_covered(self):
        s = scan.run_scan(doc("/v1/usage"), FakeApi({"/v1/usage": (500, "boom")}), {})
        self.assertEqual(len(s.problems()), 1)

    def test_an_auth_refusal_is_listed_as_refused_and_not_read(self):
        api = FakeApi({"/v1/operator/health": (403, {"error": {"code": "auth.operator_required"}})})
        s = scan.run_scan(doc("/v1/operator/health"), api, {})
        self.assertEqual(s.refused, ["/v1/operator/health"])
        self.assertEqual(s.read, {})
        self.assertEqual(s.problems(), [])

    def test_a_403_that_is_not_an_auth_refusal_is_not_covered(self):
        api = FakeApi({"/v1/x": (403, {"error": {"code": "tenant.suspended"}})})
        s = scan.run_scan(doc("/v1/x"), api, {})
        self.assertEqual(s.refused, [])
        self.assertEqual(len(s.problems()), 1)

    def test_the_e2e_counts_refusals_against_the_operator(self):
        text = (ROOT / "e2e" / "exit_phase1" / "test_exit_phase1.py").read_text()
        self.assertIn('problems += [f"{op}: refused" for op in scan.refused]', text)
        self.assertEqual(text.count("may_be_refused=True"), 1)

    def test_the_e2e_plants_returned_keys_before_formatting_the_response(self):
        # Review round 2 (2).
        text = (ROOT / "e2e" / "exit_phase1" / "test_exit_phase1.py").read_text()
        self.assertLess(text.index('self._plant_from(key, ("value",))'), text.index('f"createApiKey as P: {status}'))
        self.assertLess(text.index('self._plant_from(created.get("api_key")'), text.index('f"createBuyerTenant with'))

    def test_the_e2e_never_declares_a_created_export_empty(self):
        # Review round 2 (4).
        text = (ROOT / "e2e" / "exit_phase1" / "test_exit_phase1.py").read_text()
        block = text[text.index("def _export("):text.index("def _line4(")]
        self.assertIn("if 200 <= status < 300:", block)
        self.assertIn("with no export id", block)
        self.assertLess(block.index("with no export id"), block.index('empty["export_id"]'))

    def test_the_whole_body_is_scanned(self):
        body = "x" * (5 * 1024 * 1024) + "sk-PLANTED-at-the-end"
        s = scan.run_scan(doc("/v1/big"), FakeApi({"/v1/big": (200, body)}), {})
        self.assertEqual(s.hits("sk-PLANTED-at-the-end"), ["/v1/big"])

    def test_the_e2e_reads_responses_whole(self):
        text = (ROOT / "e2e" / "exit_phase1" / "test_exit_phase1.py").read_text()
        self.assertIn("resp.read()", text)
        self.assertNotRegex(text, r"\.read\([^)]")
        self.assertIn("scan.problems()", text)


if __name__ == "__main__":
    unittest.main()
