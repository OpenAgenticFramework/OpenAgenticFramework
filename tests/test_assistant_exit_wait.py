# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""How long the assistant exit test waits for an agent to be built, and why it stops (#76).

The wait was a flat 1200 s bound on the publish. On glue main 17b4931 the support assistant's run
used it as ten working minutes and ten silent ones, and the silence was the harness's own: it read
one page of 200 turns, so from turn 201 on it never saw another reply and never answered again.

These drive `converse()` against a fake platform with a fake clock, so nothing here needs a stack,
a key or real time. Each scenario is shaped like a measured run: events by type, turns by `seq`,
pages of 200 with an opaque cursor.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("assistant_exit_for_wait",
                                               ROOT / "tests/exit/assistant/run_assistant_exit.py")
exitmod = importlib.util.module_from_spec(_spec)
sys.modules["assistant_exit_for_wait"] = exitmod
_spec.loader.exec_module(exitmod)

SPEC = {"name": "Support assistant", "answers": [], "tests": []}
CID, RUN, AGENT = "asc_1", "run_1", "agt_1"


class FakePlatform:
    """The routes `converse` reads, answered as oaf-api answers them.

    * turns: oldest first, at most `limit` a page, `next_cursor` only when more remain;
    * run events: `?after=<epoch>.<seq>`, at most 100 a page;
    * the conversation names its agent directly (`target_id`), so `built_agent` needs one call.

    `on_poll(fake)` runs once per harness sleep and is where a scenario makes the run do things.
    """

    def __init__(self, on_poll=None, reply=None, status: str = "running") -> None:
        self.now = 0.0
        self.turns: list[dict] = []
        self.events: list[dict] = []
        self.published = False
        self.status = status
        self.event_status = 200
        self.on_poll = on_poll or (lambda fake: None)
        # What the assistant says to each message the person sends; None says nothing.
        self.reply = reply or (lambda fake, text: None)
        self.sent: list[str] = []
        self.actions: list[dict] = []  # pending actions, open until approved
        self.memory_on = True

    # -- what a scenario uses
    def turn(self, role: str, text: str) -> None:
        self.turns.append({"seq": len(self.turns) + 1, "run_id": RUN,
                           "message": {"role": role, "parts": [{"type": "text", "text": text}]}})

    def event(self, kind: str) -> None:
        self.events.append({"epoch": 1, "seq": len(self.events) + 1, "type": kind})

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.on_poll(self)

    # -- the Api surface
    def ok(self, method, path, body=None, expect=(200,)):
        status, out = self.call(method, path, body)
        if status not in expect:
            raise RuntimeError(f"{method} {path}: {status}")
        return out

    def call(self, method, path, body=None, headers=None):
        route, _, query = path.partition("?")
        params = dict(p.split("=", 1) for p in query.split("&") if p)
        if method == "POST" and route == f"/v1/assistant/conversations/{CID}/messages":
            self.sent.append(body["text"])
            self.turn("user", body["text"])
            said = self.reply(self, body["text"])
            if said:
                self.turn("assistant", said)
            return 202, {"seq": len(self.sent)}
        if method == "GET" and route == "/v1/pending-actions":
            return 200, {"items": [a for a in self.actions
                                   if a["kind"] == params.get("kind") and a["answered_at"] is None]}
        if method == "POST" and route.startswith("/v1/pending-actions/") \
                and route.endswith("/approve"):
            for a in self.actions:
                if route == f"/v1/pending-actions/{a['id']}/approve":
                    a["answered_at"] = self.now
            return 200, {}
        if method == "GET" and route == f"/v1/assistant/conversations/{CID}":
            return 200, {"id": CID, "run_id": RUN, "target_id": AGENT}
        if method == "GET" and route == f"/v1/agents/{AGENT}":
            return 200, {"id": AGENT, "current_version": 1 if self.published else None,
                         "memory": {"conversation": self.memory_on}}
        if method == "GET" and route == f"/v1/runs/{RUN}":
            return 200, {"id": RUN, "status": self.status, "status_reason": None}
        if method == "GET" and route == f"/v1/runs/{RUN}/events":
            if self.event_status != 200:
                return self.event_status, {"error": {"code": "platform.unavailable"}}
            after = int(params["after"].split(".")[1]) if "after" in params else 0
            new = [e for e in self.events if e.get("seq") is None or e["seq"] > after]
            return 200, {"items": new[:100]}
        if method == "GET" and route == f"/v1/assistant/conversations/{CID}/turns":
            limit, start = int(params.get("limit", 50)), int(params.get("cursor", 0))
            page = self.turns[start:start + limit]
            more = start + limit < len(self.turns)
            return 200, {"items": page, "next_cursor": str(start + limit) if more else None}
        raise AssertionError(f"the fake does not answer {method} {path}")


def converse(fake: FakePlatform, spec: dict = SPEC,
             cap_s: float = exitmod.WORKING_CAP_S) -> tuple[str | None, str, str]:
    """Run `converse` on the fake; (the agent it returned or None, the error, what it printed)."""
    out = io.StringIO()
    with mock.patch.object(exitmod.time, "monotonic", lambda: fake.now), \
            mock.patch.object(exitmod.time, "sleep", fake.sleep), contextlib.redirect_stdout(out):
        try:
            return (exitmod.converse(fake, fake, spec, "a support assistant", CID, cap_s), "",
                    out.getvalue())
        except RuntimeError as exc:
            return None, str(exc), out.getvalue()


def working(fake: FakePlatform) -> None:
    """A run that makes a model call on every poll."""
    fake.event("run.llm_call.started")
    fake.event("run.llm_call.completed")


class TheWaitFollowsTheRun(unittest.TestCase):

    def test_a_run_still_working_past_the_old_flat_bound_is_waited_for(self):
        # The measured case: model calls and approvals still going at 1200 s. Publishes at 1500 s.
        def on_poll(fake):
            working(fake)
            if fake.now >= 1500:
                fake.published = True
        agent, err, said = converse(FakePlatform(on_poll=on_poll))
        self.assertEqual(agent, AGENT, err)
        self.assertIn("published agt_1 after 15", said)
        self.assertIn("model call(s)", said, "the stop line does not say what the run did")

    def test_a_run_that_goes_quiet_stops_at_the_stall_bound_and_says_so(self):
        def on_poll(fake):
            if fake.now <= 60:
                working(fake)
        fake = FakePlatform(on_poll=on_poll)
        agent, err, said = converse(fake)
        self.assertIsNone(agent)
        self.assertIn("no model call, tool call or operation", err)
        # Quiet from about 60 s, so it stops near 60 + STALL_S, far inside the cap.
        self.assertGreaterEqual(fake.now, 60 + exitmod.STALL_S)
        self.assertLess(fake.now, 60 + exitmod.STALL_S + 2 * exitmod.POLL_S)
        self.assertIn("wait stopped:", said)
        self.assertIn("the run is running", said)
        self.assertIn("last activity run.llm_call.completed", said)

    def test_a_run_that_ended_without_publishing_fails_at_once(self):
        fake = FakePlatform(status="failed")
        agent, err, said = converse(fake)
        self.assertIsNone(agent)
        self.assertIn("ended failed", err)
        self.assertEqual(fake.now, 0, "a run that has ended was waited on")
        self.assertIn("wait stopped: the run ended failed", said)

    def test_a_succeeded_run_between_turns_is_not_a_failure(self):
        # Ordinary between turns; only silence on top of it ends the wait.
        def on_poll(fake):
            working(fake)
            if fake.now >= 30:
                fake.published = True
        agent, err, _ = converse(FakePlatform(on_poll=on_poll, status="succeeded"))
        self.assertEqual(agent, AGENT, err)

    def test_a_run_that_never_stops_working_is_capped(self):
        fake = FakePlatform(on_poll=working)
        agent, err, said = converse(fake)
        self.assertIsNone(agent)
        self.assertIn(f"{exitmod.WORKING_CAP_S} s cap", err)
        self.assertGreaterEqual(fake.now, exitmod.WORKING_CAP_S)
        self.assertLess(fake.now, exitmod.WORKING_CAP_S + 2 * exitmod.POLL_S)
        self.assertIn("wait stopped:", said)

    def test_the_cap_is_about_forty_five_minutes(self):
        self.assertGreaterEqual(exitmod.WORKING_CAP_S, 40 * 60)
        self.assertLessEqual(exitmod.WORKING_CAP_S, 50 * 60)
        self.assertLess(exitmod.STALL_S, exitmod.WORKING_CAP_S)


class TheHarnessKeepsAnswering(unittest.TestCase):

    def test_a_reply_past_turn_200_is_answered(self):
        # The measured failure: the conversation reached 202 turns and the reply at 202 was never
        # answered, because only the first page of 200 was read. Here every message gets a reply
        # that asks the platform for something, and the agent publishes once the harness has
        # answered 110 times -- which is only reachable past turn 200.
        def reply(f, text):
            working(f)
            f.event("run.pending_action.created")
            if len(f.sent) >= 110:
                f.published = True
            return f"Requested step {len(f.sent)}; shall I continue?"
        fake = FakePlatform(reply=reply)
        agent, err, _ = converse(fake)
        self.assertEqual(agent, AGENT, err)
        self.assertGreater(len(fake.turns), 200)

    def test_every_page_of_turns_is_read(self):
        fake = FakePlatform()
        for i in range(450):
            fake.turn("assistant", f"t{i}")
        turns = exitmod.all_turns(fake, CID)
        self.assertEqual([t["seq"] for t in turns], list(range(1, 451)))

    def test_go_aheads_answered_with_talk_alone_end_the_wait(self):
        # The measured tail: the assistant answers each go-ahead in prose and asks for nothing.
        fake = FakePlatform(reply=lambda f, text: (working(f), "I haven't sent anything.")[1])
        fake.on_poll = lambda f: None
        fake.turn("assistant", "Shall I go ahead?")
        agent, err, said = converse(fake)
        self.assertIsNone(agent)
        self.assertIn(f"{exitmod.NUDGE_LIMIT} go-aheads in a row", err)
        self.assertEqual(fake.sent.count(exitmod.GO_AHEAD), exitmod.NUDGE_LIMIT)
        self.assertIn("wait stopped:", said)

    def test_a_go_ahead_that_leads_to_a_request_resets_the_count(self):
        # Asking the platform for something between go-aheads is progress, not a circle.
        def reply(f, text):
            working(f)
            f.event("run.pending_action.created")
            if len(f.sent) >= 3 * exitmod.NUDGE_LIMIT:
                f.published = True
            return "Asked for approval."
        fake = FakePlatform(reply=reply)
        fake.turn("assistant", "Shall I go ahead?")
        agent, err, _ = converse(fake)
        self.assertEqual(agent, AGENT, err)


class ProgressReadsOnlyTheRunsOwnWork(unittest.TestCase):

    def look(self, fake: FakePlatform, progress) -> None:
        with mock.patch.object(exitmod.time, "monotonic", lambda: fake.now):
            progress.look(fake, RUN)

    def make(self, fake: FakePlatform):
        with mock.patch.object(exitmod.time, "monotonic", lambda: fake.now):
            return exitmod.Progress()

    def test_inputs_the_harness_sends_are_not_progress(self):
        fake = FakePlatform()
        progress = self.make(fake)
        for _ in range(5):
            fake.now += 10
            fake.event("run.input.received")
            fake.event("run.input.accepted")
            fake.event("run.progress.reported")
            self.look(fake, progress)
        self.assertEqual(progress.quiet_s, 50)

    def test_a_model_call_resets_the_quiet_time_and_is_counted(self):
        fake = FakePlatform()
        progress = self.make(fake)
        fake.now = 100
        self.look(fake, progress)
        self.assertEqual(progress.quiet_s, 100)
        fake.event("run.llm_call.started")
        fake.event("run.tool_call.started")
        fake.event("run.operation.intended")
        fake.now = 110
        self.look(fake, progress)
        self.assertEqual(progress.quiet_s, 0)
        self.assertEqual((progress.model_calls, progress.tool_calls, progress.asks), (1, 1, 1))

    def test_events_are_read_once_each(self):
        fake = FakePlatform()
        progress = self.make(fake)
        for _ in range(250):
            fake.event("run.llm_call.started")
        self.look(fake, progress)
        self.look(fake, progress)
        self.assertEqual(progress.model_calls, 250)
        self.assertEqual(progress.after, "1.250")

    def test_an_event_without_a_position_is_unreadable_not_silence(self):
        fake = FakePlatform()
        progress = self.make(fake)
        fake.events.append({"type": "run.llm_call.started"})  # no epoch, no seq
        fake.now = 50
        self.look(fake, progress)
        self.assertEqual(progress.unreadable, 1)
        self.assertEqual(progress.after, "")

    def test_a_look_that_cannot_read_is_neither_progress_nor_silence(self):
        fake = FakePlatform()
        progress = self.make(fake)
        fake.now = 100
        self.look(fake, progress)
        fake.event_status = 503
        for _ in range(100):
            fake.now += 10
            self.look(fake, progress)
        self.assertEqual(progress.quiet_s, 100, "an unreadable look moved the stall clock")
        self.assertEqual(progress.unreadable, 100)
        self.assertIn("100 unreadable look(s) not counted", progress.summary())


class TheOldBoundIsGone(unittest.TestCase):

    def test_no_flat_build_bound_remains(self):
        source = (ROOT / "tests/exit/assistant/run_assistant_exit.py").read_text()
        self.assertFalse("BUILD_BOUND_S" in source, "the flat build bound is back")
        self.assertFalse('turns?limit=200")' in source, "the single-page turns read is back")


class TheCapIsAShareOfTheBudget(unittest.TestCase):
    """The parent kills the child at `OAF_P3_TIMEOUT_S - 300`; each agent must end before that."""

    def test_the_share_splits_what_is_left_over_the_agents_left(self):
        self.assertEqual(exitmod.agent_share(3900, 3), (3900 - exitmod.REPORT_MARGIN_S) / 3)
        self.assertEqual(exitmod.agent_share(1300, 1), 1300 - exitmod.REPORT_MARGIN_S)

    def test_three_shares_fit_inside_the_budget(self):
        for budget in (600, 2100, 3900, 9000):
            left, used = float(budget), 0.0
            for agents_left in (3, 2, 1):
                share = exitmod.agent_share(left, agents_left)
                used += share
                left -= share
            if budget >= 3 * exitmod.MIN_SHARE_S + exitmod.REPORT_MARGIN_S:
                self.assertLessEqual(used, budget - exitmod.REPORT_MARGIN_S + 1e-6, budget)

    def test_the_share_is_bounded_both_ways(self):
        self.assertEqual(exitmod.agent_share(10, 3), exitmod.MIN_SHARE_S)
        self.assertEqual(exitmod.agent_share(10 ** 6, 1), exitmod.WORKING_CAP_S)

    def test_the_budget_comes_from_the_parent(self):
        with mock.patch.dict(exitmod.os.environ, {"OAF_ASSISTANT_BUDGET_S": "3900"}):
            self.assertEqual(exitmod.budget_s(), 3900)
        with mock.patch.dict(exitmod.os.environ, {}, clear=True):
            self.assertEqual(exitmod.budget_s(), exitmod.DEFAULT_BUDGET_S)

    def test_the_parent_hands_its_bound_over(self):
        body = (ROOT / "tests/integration/test_phase3_exit.py").read_text()
        self.assertIn('env["OAF_ASSISTANT_BUDGET_S"] = str(child_timeout)', body)

    def test_converse_stops_at_the_cap_it_is_given(self):
        fake = FakePlatform(on_poll=working)
        agent, err, _ = converse(fake, cap_s=600)
        self.assertIsNone(agent)
        self.assertIn("600 s cap", err)
        self.assertLess(fake.now, 600 + 2 * exitmod.POLL_S)


class AfterThePublishIsApproved(unittest.TestCase):

    def test_the_go_ahead_asks_only_for_the_publish(self):
        def reply(f, text):
            working(f)
            f.event("run.pending_action.created")
            if len(f.sent) == 3:
                f.actions.append({"id": "pact_pub", "kind": "assistant_change", "answered_at": None,
                                  "subject": "Publish this agent: Support assistant"})
            if len(f.sent) >= 6:
                f.published = True
            return "Anything else?"
        fake = FakePlatform(reply=reply)
        agent, err, _ = converse(fake)
        self.assertEqual(agent, AGENT, err)
        at = next(i for i, a in enumerate(fake.sent) if a == exitmod.GO_AHEAD_PUBLISH)
        self.assertTrue(all(a == exitmod.GO_AHEAD for a in fake.sent[1:at]))
        self.assertTrue(all(a == exitmod.GO_AHEAD_PUBLISH for a in fake.sent[at:]))
        self.assertNotIn("test", exitmod.GO_AHEAD_PUBLISH.lower())

    def test_a_test_approval_does_not_switch_it(self):
        self.assertFalse(exitmod.is_publish({"subject": "Run a test of this agent: X"}))
        self.assertFalse(exitmod.is_publish({"subject": "Approve agents.request_publish"}))
        self.assertTrue(exitmod.is_publish({"subject": "Publish this agent: X"}))


class ConversationMemoryIsRequiredOnlyOfAChatAgent(unittest.TestCase):

    def published(self) -> FakePlatform:
        fake = FakePlatform(on_poll=lambda f: setattr(f, "published", True))
        fake.memory_on = False
        return fake

    def test_an_extractor_with_memory_off_passes(self):
        agent, err, _ = converse(self.published(), spec={**SPEC, "name": "Lead extractor"})
        self.assertEqual(agent, AGENT, err)

    def test_a_chat_agent_with_memory_off_still_fails(self):
        with self.assertRaises(AssertionError):
            converse(self.published(), spec={**SPEC, "chat": True})

    def test_only_the_support_assistant_is_marked_chat(self):
        marked = {p.stem: exitmod.load(p)[0].get("chat", False)
                  for p in (ROOT / "tests/exit/assistant").glob("*.md")}
        self.assertEqual(marked, {"conversational": True, "data_extractor": False,
                                  "tooling_agent": False})


class MainGivesEveryAgentAVerdict(unittest.TestCase):

    def test_an_assertion_in_one_agent_does_not_stop_the_next(self):
        env = {n: "x" for n in ("OAF_API_URL", "OAF_UI_URL", "OAF_API_KEY", "OAF_SESSION",
                                "OAF_LIVE_KEY")}
        out = io.StringIO()
        with mock.patch.dict(exitmod.os.environ, env, clear=True), \
                mock.patch.object(exitmod, "provider", return_value={"model_name": "m"}), \
                mock.patch.object(exitmod, "build", side_effect=[
                    AssertionError("memory off"), "agt_2", "agt_3"]) as b, \
                mock.patch.object(exitmod, "run_tests", return_value=[]), \
                mock.patch.object(exitmod.atexit, "register"), contextlib.redirect_stdout(out):
            code = exitmod.main()
        said = out.getvalue()
        self.assertEqual(code, 1)
        self.assertEqual(b.call_count, 3)
        self.assertEqual(said.count("FAIL "), 1, said)
        self.assertIn("memory off", said)
        self.assertEqual(said.count("PASS "), 2, said)

    def test_each_build_is_given_less_than_the_budget(self):
        env = {n: "x" for n in ("OAF_API_URL", "OAF_UI_URL", "OAF_API_KEY", "OAF_SESSION",
                                "OAF_LIVE_KEY")}
        env["OAF_ASSISTANT_BUDGET_S"] = "3900"
        # The worst case: every build runs to its cap and every test run to its bound.
        clock = [0.0]

        def build(api, person, spec, description, cap_s):
            clock[0] += cap_s
            return "agt"

        def run_tests(api, agent_id, spec, bound_s):
            clock[0] += bound_s
            return []
        with mock.patch.dict(exitmod.os.environ, env, clear=True), \
                mock.patch.object(exitmod.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(exitmod, "provider", return_value={"model_name": "m"}), \
                mock.patch.object(exitmod, "build", side_effect=build), \
                mock.patch.object(exitmod, "run_tests", side_effect=run_tests), \
                mock.patch.object(exitmod.atexit, "register"), \
                contextlib.redirect_stdout(io.StringIO()):
            exitmod.main()
        # Every agent got its verdict before the parent's kill, with the margin to print it.
        self.assertLessEqual(clock[0], 3900 - exitmod.REPORT_MARGIN_S + 1e-6)


class TheChildsRenewalsAreCounted(unittest.TestCase):

    def test_the_count_is_read_from_the_childs_output(self):
        sys.path.insert(0, str(ROOT / "e2e" / "repo_slice"))
        from held_bounds import child_renewals
        self.assertEqual(child_renewals("x\nassistant exit: renewed the session 1 time(s); handed"
                                        " the current refresh token back\n"), 1)
        self.assertEqual(child_renewals(""), 0)
        self.assertEqual(child_renewals(None), 0)

    def test_the_suite_adds_them_on_both_paths(self):
        body = (ROOT / "tests/integration/test_phase3_exit.py").read_text()
        self.assertEqual(body.count("p.refreshes += child_renewals("), 2)


if __name__ == "__main__":
    unittest.main()
