# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Where and when the assistant exit test adds the description's tests (#76).

On the 25 Nov run (glue cddd04d) both agents the assistant published failed the gate with
`POST /v1/agents/<id>/tests: 409 agent.published_read_only`: the harness added its tests after the
publish, and M06 makes a test a draft write (`test_a_test_is_a_draft_write`), refused on a
published agent. These drive `run_tests()` against a fake M06 that answers as oaf-api does, so
nothing here needs a stack or a key.
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("assistant_exit_for_order",
                                               ROOT / "tests/exit/assistant/run_assistant_exit.py")
exitmod = importlib.util.module_from_spec(_spec)
sys.modules["assistant_exit_for_order"] = exitmod
_spec.loader.exec_module(exitmod)

PUBLISHED = "agt_published"
SPEC = {
    "name": "Lead extractor",
    "tests": [
        {"name": "finds the email", "input": {"message": "a"}, "assertions": [{"kind": "contains"}]},
        {"name": "leaves a gap empty", "input": {"message": "b"}, "assertions": [{"kind": "contains"}]},
    ],
}


class FakeM06:
    """`copyAgent`, `createAgentTest`, `runAgentTests` and `listAgentTestResults`, as M06 serves
    them: a published agent refuses a test with 409 `agent.published_read_only`; a copy is a new
    draft whose lock is the caller's; results exist only for tests that were run."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.published = {PUBLISHED}
        self.drafts: set[str] = set()
        self.tests: dict[str, str] = {}  # test id -> agent id
        self.ran: set[str] = set()

    def ok(self, method, path, body=None, expect=(200,)):
        self.calls.append((method, path))
        route = path.partition("?")[0]
        parts = route.strip("/").split("/")  # v1 agents <id> [tests [run|results]]
        agent = parts[2]
        if method == "POST" and parts[3:] == ["copy"]:
            assert agent in self.published | self.drafts
            new = f"agt_copy{len(self.drafts) + 1}"
            self.drafts.add(new)
            return {"id": new, "name": body["name"], "state": "draft"}
        if method == "POST" and parts[3:] == ["tests"]:
            if agent in self.published:
                raise RuntimeError(f"{method} {path}: 409 agent.published_read_only")
            tid = f"tst_{len(self.tests) + 1}"
            self.tests[tid] = agent
            return {"id": tid}
        if method == "POST" and parts[3:] == ["tests", "run"]:
            assert all(self.tests[t] == agent for t in body["test_ids"])
            self.ran.update(body["test_ids"])
            return {"id": "trn_1"}
        if method == "GET" and parts[3:] == ["tests", "results"]:
            return {"items": [{"test_id": t, "status": "passed"}
                              for t in sorted(self.ran) if self.tests[t] == agent]}
        raise AssertionError(f"unexpected {method} {path}")


class TestsGoOnANewDraft(unittest.TestCase):
    def run_it(self, fake: FakeM06) -> list[str]:
        with mock.patch.object(exitmod.time, "sleep", lambda s: None):
            return exitmod.run_tests(fake, PUBLISHED, SPEC, bound_s=5)

    def test_the_fake_refuses_a_test_on_a_published_agent(self):
        """Negative control: the 409 the run measured is what the fake answers, so the passing
        test below passes because the harness avoids it, not because nothing refuses."""
        with self.assertRaisesRegex(RuntimeError, "409 agent.published_read_only"):
            FakeM06().ok("POST", f"/v1/agents/{PUBLISHED}/tests", {"name": "x"})

    def test_tests_pass_on_a_published_agent(self):
        self.assertEqual(self.run_it(FakeM06()), [])

    def test_no_test_is_added_to_the_published_agent(self):
        fake = FakeM06()
        self.run_it(fake)
        self.assertNotIn(("POST", f"/v1/agents/{PUBLISHED}/tests"), fake.calls)
        self.assertEqual(set(fake.tests.values()), {"agt_copy1"})

    def test_the_copy_comes_first_then_every_test_then_one_run(self):
        fake = FakeM06()
        self.run_it(fake)
        posts = [p for m, p in fake.calls if m == "POST"]
        self.assertEqual(posts, [f"/v1/agents/{PUBLISHED}/copy",
                                 "/v1/agents/agt_copy1/tests",
                                 "/v1/agents/agt_copy1/tests",
                                 "/v1/agents/agt_copy1/tests/run"])

    def test_the_copy_is_named_for_the_description(self):
        fake = FakeM06()
        seen = []
        real = fake.ok

        def spy(method, path, body=None, expect=(200,)):
            if path.endswith("/copy"):
                seen.append(body)
            return real(method, path, body, expect)

        with mock.patch.object(exitmod.time, "sleep", lambda s: None):
            exitmod.run_tests(mock.Mock(ok=spy), PUBLISHED, SPEC, bound_s=5)
        self.assertEqual(seen, [{"name": "Lead extractor (exit tests)"}])

    def test_a_failing_result_is_reported_by_name(self):
        fake = FakeM06()
        real = fake.ok

        def failing(method, path, body=None, expect=(200,)):
            out = real(method, path, body, expect)
            if path.partition("?")[0].endswith("/tests/results"):
                out["items"][0]["status"] = "failed"
            return out

        with mock.patch.object(exitmod.time, "sleep", lambda s: None):
            got = exitmod.run_tests(mock.Mock(ok=failing), PUBLISHED, SPEC, bound_s=5)
        self.assertEqual(got, ["finds the email"])


if __name__ == "__main__":
    unittest.main()
