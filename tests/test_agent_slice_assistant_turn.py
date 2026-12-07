# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The control for the agent slice's assistant turn (e2e/agent_slice/test_agent_slice.py,
``AgentSlice._assistant_turn``), at unit level. Run from the repository root:

    python3 -I -m unittest discover -s tests -v

The E2E itself needs a full install and a browser. These run the same method against a fake API and
a fake model-stub counter that replay what each kind of stack answers: the 3 Dec 2026 stack, whose
assistant run ended ``failed`` / ``engine_spec_invalid`` at its claim with no model call, must FAIL
naming that reason; a healthy one, whose run called the stub and answered, must pass; and the
shapes in between (a model call but no answer, an answer that is not the stub's, no run at all) must
fail too. What they cannot show is that a live stack answers these shapes; the request paths and
bodies are the ones scripts/upgrade_e2e.py drives against the same API.
"""

import importlib.util
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    # The browser test imports Playwright, which this suite does not install: a stand-in module
    # carrying the three names it imports, never called by the method under test.
    pw = types.ModuleType("playwright")
    api = types.ModuleType("playwright.sync_api")
    api.Page, api.expect, api.sync_playwright = object, (lambda *a, **k: None), (lambda: None)
    api.expect.set_options = lambda **k: None
    saved = {k: sys.modules.get(k) for k in ("playwright", "playwright.sync_api")}
    sys.modules["playwright"], sys.modules["playwright.sync_api"] = pw, api
    sys.path[:0] = [str(ROOT / "e2e" / "first_run"), str(ROOT / "e2e" / "agent_slice")]
    try:
        spec = importlib.util.spec_from_file_location(
            "agent_slice_under_test", ROOT / "e2e" / "agent_slice" / "test_agent_slice.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        del sys.path[:2]
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


slice_mod = _load()


class FakeStack:
    """The API and the stub counter as one stack answers them. ``script`` gives, per poll, the run's
    status and reason, how many keyed chat calls the stub has counted, and the turns' answer."""

    def __init__(self, script: list[tuple[str, str | None, int, str | None]], run_id: str | None = "run_a1") -> None:
        self.script, self.run_id, self.polls, self.calls = script, run_id, 0, []
        self.default, self.sent = None, False

    def _state(self):
        return self.script[min(self.polls, len(self.script) - 1)]

    def api(self, method: str, path: str, body=None):
        self.calls.append((method, path, body))
        if (method, path) == ("GET", "/v1/providers"):
            return 200, {"items": [{"id": "prv_1", "name": "Stub"}, {"id": "prv_2", "name": "First run"}]}
        if (method, path) == ("PUT", "/v1/model-defaults"):
            self.default = body
            return 200, body
        if (method, path) == ("POST", "/v1/assistant/conversations"):
            return 201, {"id": "conv_1", "run_id": None}
        if method == "POST" and path == "/v1/assistant/conversations/conv_1/messages":
            self.sent = True
            return 202, {}
        if (method, path) == ("GET", "/v1/assistant/conversations/conv_1"):
            return 200, {"id": "conv_1", "run_id": self.run_id}
        if method == "GET" and path == f"/v1/runs/{self.run_id}":
            status, reason, _, _ = self._state()
            return 200, {"id": self.run_id, "status": status, "status_reason": reason}
        if method == "GET" and path.startswith("/v1/assistant/conversations/conv_1/turns"):
            _, _, _, answer = self._state()
            self.polls += 1
            items = [{"message": {"role": "user", "parts": [{"type": "text", "text": "Which agents do I have?"}]}}]
            if answer is not None:
                items.append({"message": {"role": "assistant", "parts": [{"type": "text", "text": answer}]}})
            return 200, {"items": items}
        raise AssertionError(f"unexpected call {method} {path}")

    def counts(self):
        # Three keyed chat calls from the agent part of the slice, before the conversation.
        # Its calls count only once the message is sent.
        return {"authorized": {"chat": 3 + (self._state()[2] if self.sent else 0)}, "refused": {"chat": 0}}


def run_turn(stack: FakeStack, timeout_s: int = 5) -> None:
    case = slice_mod.AgentSlice.__new__(slice_mod.AgentSlice)
    unittest.TestCase.__init__(case)
    case._api, case._stub_counts = stack.api, stack.counts
    old = slice_mod.ASSISTANT_TIMEOUT_S, slice_mod.time.sleep
    slice_mod.ASSISTANT_TIMEOUT_S, slice_mod.time.sleep = timeout_s, (lambda s: None)
    try:
        case._assistant_turn()
    finally:
        slice_mod.ASSISTANT_TIMEOUT_S, slice_mod.time.sleep = old


ANSWER = "ASSISTANT-TOOL-RAN: 1 agent(s): Try an agent"


class AssistantTurn(unittest.TestCase):
    def test_the_3_dec_stack_fails_naming_engine_spec_invalid(self) -> None:
        stack = FakeStack([("queued", None, 0, None), ("failed", "engine_spec_invalid", 0, None)])
        with self.assertRaises(AssertionError) as caught:
            run_turn(stack)
        self.assertIn("did not reach its model: run run_a1 failed (engine_spec_invalid), 0 model call(s)",
                      str(caught.exception))
        # It stopped at the failed run rather than polling to the deadline.
        self.assertEqual(stack.polls, 2)

    def test_a_healthy_stack_passes_and_set_the_assistant_model_to_the_stub_script(self) -> None:
        stack = FakeStack([("running", None, 0, None), ("running", None, 2, ANSWER)])
        run_turn(stack)
        self.assertEqual(stack.default, {"assistant_model": {"provider_id": "prv_1",
                                                             "model_name": "stub-assistant-tool"},
                                         "fallback_order": []})

    def test_a_model_call_with_no_answer_fails(self) -> None:
        with self.assertRaisesRegex(AssertionError, r"1 model call\(s\), answer 'None'"):
            run_turn(FakeStack([("running", None, 1, None)]), timeout_s=1)

    def test_an_answer_that_is_not_the_stubs_fails(self) -> None:
        stack = FakeStack([("running", None, 1, "ASSISTANT-TOOL-FAILED: platform.unavailable")])
        with self.assertRaisesRegex(AssertionError, "ASSISTANT-TOOL-FAILED"):
            run_turn(stack, timeout_s=1)

    def test_an_answer_with_no_model_call_fails(self) -> None:
        # Not reachable on a real stub (its answer IS a model reply); held so the count is not
        # dead weight that a future answer check could quietly lean on.
        with self.assertRaisesRegex(AssertionError, r"0 model call\(s\)"):
            run_turn(FakeStack([("running", None, 0, ANSWER)]), timeout_s=1)

    def test_no_run_at_all_fails(self) -> None:
        with self.assertRaisesRegex(AssertionError, r"run None None \(None\)"):
            run_turn(FakeStack([("queued", None, 0, None)], run_id=None), timeout_s=1)


if __name__ == "__main__":
    unittest.main()
