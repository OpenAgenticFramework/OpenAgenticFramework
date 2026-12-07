# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""How the assistant exit test grades the agents it built, and what it says when one fails (#76).

On the 25 Nov Sonnet run all three agents published and failed their tests the same way as on a
small model. Read from the kept stack: every test run had **succeeded** within five seconds, the
support assistant answering "You have 30 days ..." and "La tienda abre a las 9:00 ...", the lead
extractor `{"name": "Ana Ruiz", "email": "ana@acme.example", ...}`. None was ever recorded: oaf-api's
event worker never subscribed the consumer that grades a finished test run, so each result stayed
`pending` and the harness reported it as "not passed", indistinguishable from a wrong answer.

Two things here, both without a stack or a key:

* the lead extractor's `matches_schema` describes the run's whole output, which is what the
  kernel's `evaluate` validates. An agent with an output schema answers `{"data": {...}}` (the
  minimal engine's structured envelope), so the four fields belong under `data` -- the same place
  the test's own `contains` reads `data.email` from. Requiring them at the top level could never
  pass for any agent;
* `run_tests` names why each test did not pass, so a result that was never recorded is not read as
  the agent's mistake.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "tests/exit/assistant"
_spec = importlib.util.spec_from_file_location("assistant_exit_for_grading", HERE / "run_assistant_exit.py")
exitmod = importlib.util.module_from_spec(_spec)
sys.modules["assistant_exit_for_grading"] = exitmod
_spec.loader.exec_module(exitmod)

FIELDS = ["name", "email", "company", "intent"]


def _types(value: object) -> set[str]:
    if value is None:
        return {"null"}
    return {"string"} if isinstance(value, str) else {"object"} if isinstance(value, dict) else {"other"}


def conforms(schema: dict, value: object) -> bool:
    """The subset of JSON Schema these specs use (`type`, `required`, `properties`), enough to say
    whether an output shape can satisfy the assertion. CI runs on the bare interpreter."""
    allowed = schema.get("type")
    if allowed is not None:
        allowed = {allowed} if isinstance(allowed, str) else set(allowed)
        if not (_types(value) & allowed):
            return False
    if isinstance(value, dict):
        if any(key not in value for key in schema.get("required", [])):
            return False
        for key, sub in (schema.get("properties") or {}).items():
            if key in value and not conforms(sub, value[key]):
                return False
    return True


class LeadExtractorAssertions(unittest.TestCase):
    def setUp(self) -> None:
        spec, _ = exitmod.load(HERE / "data_extractor.md")
        [self.test] = spec["tests"]
        self.schema = next(a for a in self.test["assertions"] if a["type"] == "matches_schema")["schema"]
        self.contains = next(a for a in self.test["assertions"] if a["type"] == "contains")

    def test_the_schema_accepts_the_structured_envelope(self):
        """An agent with the output schema answers `{"data": {...}}`: that passes."""
        output = {"data": {"name": "Ana Ruiz", "email": "ana@acme.example", "company": "Acme Corp",
                           "intent": "Requests a demo next week."}}
        self.assertTrue(conforms(self.schema, output))

    def test_the_schema_refuses_a_free_text_answer(self):
        """The measured answer of an agent with no output schema: the JSON as text under `answer`.
        A fixed-schema extractor that answers this has not met its schema, and fails."""
        output = {"answer": json.dumps({"name": "Ana Ruiz", "email": "ana@acme.example",
                                        "company": "Acme Corp", "intent": "Requests a demo."})}
        self.assertFalse(conforms(self.schema, output))

    def test_the_schema_requires_all_four_fields_under_data(self):
        data_schema = self.schema["properties"]["data"]
        self.assertEqual(sorted(data_schema["required"]), sorted(FIELDS))
        partial = {"data": {"name": "Ana Ruiz", "email": "ana@acme.example"}}
        self.assertFalse(conforms(self.schema, partial))

    def test_the_schema_and_the_contains_read_the_same_place(self):
        """`contains` reads `data.email`; the schema must put the fields there too, not at the top
        level, or the two assertions describe two different outputs and no agent passes both."""
        self.assertEqual(self.contains["path"].split(".")[0], "data")
        self.assertIn("data", self.schema.get("required", []))
        self.assertFalse(set(FIELDS) & set(self.schema.get("required", [])))


class SaysWhyATestDidNotPass(unittest.TestCase):
    SPEC = {"name": "Support assistant", "tests": [{"name": "t1", "input": {"message": "a"}, "assertions": []},
                                                  {"name": "t2", "input": {"message": "b"}, "assertions": []}]}

    def run_with(self, results: list[dict]) -> tuple[list[str], str]:
        class Fake:
            def ok(self, method, path, body=None, expect=(200,)):
                if path.endswith("/copy"):
                    return {"id": "agt_copy"}
                if method == "POST" and path.endswith("/tests"):
                    return {"id": f"tst_{body['name']}"}
                if path.endswith("/tests/run"):
                    return {}
                return {"items": results}

        clock = iter(range(0, 10_000, 10))
        out = io.StringIO()
        with mock.patch.object(exitmod.time, "sleep", lambda s: None), \
                mock.patch.object(exitmod.time, "monotonic", lambda: next(clock)), redirect_stdout(out):
            failing = exitmod.run_tests(Fake(), "agt_pub", self.SPEC, bound_s=25)
        return failing, out.getvalue()

    def test_a_result_still_pending_at_the_bound_is_named_as_unrecorded(self):
        """The 25 Nov shape: runs ended, results never recorded. The last look survives the bound,
        so the line says pending and names the run, rather than only "not passed"."""
        failing, said = self.run_with([
            {"test_id": "tst_t1", "status": "pending", "run_id": "run_a"},
            {"test_id": "tst_t2", "status": "pending", "run_id": "run_b"},
        ])
        self.assertEqual(failing, ["t1", "t2"])
        self.assertIn("'t1': still pending at the bound (run run_a)", said)
        self.assertIn("never recorded", said)

    def test_a_graded_failure_names_its_reasons(self):
        failing, said = self.run_with([
            {"test_id": "tst_t1", "status": "passed"},
            {"test_id": "tst_t2", "status": "failed",
             "details": [{"index": 0, "passed": False, "reason_key": "testformat.schema_mismatch"},
                         {"index": 1, "passed": True}]},
        ])
        self.assertEqual(failing, ["t2"])
        self.assertIn("'t2': failed (testformat.schema_mismatch)", said)
        self.assertNotIn("'t1'", said)

    def test_a_test_with_no_result_says_it_never_ran(self):
        failing, said = self.run_with([{"test_id": "tst_t1", "status": "passed"}])
        self.assertEqual(failing, ["t2"])
        self.assertIn("'t2': no result at all", said)


if __name__ == "__main__":
    unittest.main()
