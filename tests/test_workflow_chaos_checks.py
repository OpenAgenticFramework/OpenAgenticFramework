# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The workflow chaos suite's verdicts (tests/chaos/workflow_checks.py, OpenAgenticFramework#83),
each fed a planted violation. Run from the repository root:

    python3 -I -m unittest discover -s tests -v

The live suite can only show these checks passing; a verdict that never fires would pass every
repetition. So each is shown here firing on the reading that breaks its invariant, and quiet on
the one that keeps it.
"""

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

CHECKS = Path(__file__).resolve().parent / "chaos" / "workflow_checks.py"
_spec = importlib.util.spec_from_file_location("workflow_checks", CHECKS)
wc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wc)

RUN = "run_" + "a" * 32
CHILD = "run_" + "b" * 32


def kinds(lines: list[str]) -> list[str]:
    return [line.split(":", 1)[0].removeprefix("CHAOS VIOLATION ") for line in lines]


class End(unittest.TestCase):
    def test_a_run_still_running_after_the_bound_is_stuck(self):
        self.assertEqual(kinds(wc.end_violations(RUN, {"status": "running"}, 300)), ["not_ended"])
        self.assertEqual(kinds(wc.end_violations(RUN, {"status": "waiting"}, 300)), ["not_ended"])
        self.assertEqual(kinds(wc.end_violations(RUN, None, 300)), ["not_ended"])

    def test_a_failure_needs_a_reason(self):
        self.assertEqual(kinds(wc.end_violations(RUN, {"status": "failed", "status_reason": ""}, 300)),
                         ["no_reason"])
        self.assertEqual(wc.end_violations(RUN, {"status": "failed", "status_reason": "step_failed"}, 300), [])

    def test_cancelled_or_timed_out_is_not_a_defined_end_of_a_fault(self):
        for status in ("cancelled", "timed_out"):
            self.assertEqual(kinds(wc.end_violations(RUN, {"status": status, "status_reason": "x"}, 300)),
                             ["undefined_end"])

    def test_succeeded_is_a_defined_end(self):
        self.assertEqual(wc.end_violations(RUN, {"status": "succeeded"}, 300), [])


class Effects(unittest.TestCase):
    def test_two_is_a_duplicate_whatever_the_end(self):
        for succeeded in (True, False):
            self.assertEqual(kinds(wc.effect_violations("the child", RUN, 2, succeeded)), ["duplicate_effect"])

    def test_a_success_with_no_effect_is_missing_one(self):
        self.assertEqual(kinds(wc.effect_violations("the child", RUN, 0, True)), ["missing_effect"])

    def test_a_failure_may_have_made_none_or_one(self):
        self.assertEqual(wc.effect_violations("the child", RUN, 0, False), [])
        self.assertEqual(wc.effect_violations("the child", RUN, 1, False), [])
        self.assertEqual(wc.effect_violations("the child", RUN, 1, True), [])


class Children(unittest.TestCase):
    def test_a_child_still_running_is_reported(self):
        self.assertEqual(kinds(wc.children_violations(RUN, [{"id": CHILD, "status": "running"}])),
                         ["child_not_ended"])
        self.assertEqual(wc.children_violations(RUN, [{"id": CHILD, "status": "succeeded"}]), [])

    def test_a_failed_child_needs_a_reason_like_its_parent(self):
        self.assertEqual(kinds(wc.children_violations(RUN, [{"id": CHILD, "status": "failed", "status_reason": ""}])),
                         ["child_no_reason"])
        self.assertEqual(wc.children_violations(RUN, [{"id": CHILD, "status": "failed", "status_reason": "box_lost"}]),
                         [])


def row(sid, node, item, attempt, status):
    return {"id": sid, "node_id": node, "item_index": item, "attempt": attempt, "status": status}


def ev(kind, sid, **pl):
    return {"type": f"run.step.{kind}", "payload": {"step_id": sid, **pl}}


class Steps(unittest.TestCase):
    CLEAN_ROWS = [row("stp_1", "hook", None, 1, "succeeded"), row("stp_2", "ask", 0, 1, "failed"),
                  row("stp_3", "ask", 0, 2, "succeeded")]
    CLEAN_EVENTS = [ev("started", "stp_2", node_id="ask", item_index=0, attempt=1), ev("failed", "stp_2"),
                    ev("started", "stp_3", node_id="ask", item_index=0, attempt=2), ev("succeeded", "stp_3")]

    def test_a_retry_under_a_new_attempt_is_not_a_second_run(self):
        self.assertEqual(wc.step_violations(RUN, self.CLEAN_ROWS, self.CLEAN_EVENTS), [])

    def test_two_ended_rows_for_one_node_item_and_attempt(self):
        rows = self.CLEAN_ROWS + [row("stp_4", "ask", 0, 2, "succeeded")]
        self.assertEqual(kinds(wc.step_violations(RUN, rows, self.CLEAN_EVENTS)), ["duplicate_step"])

    def test_two_completion_events_for_one_step(self):
        events = self.CLEAN_EVENTS + [ev("succeeded", "stp_3")]
        self.assertEqual(kinds(wc.step_violations(RUN, self.CLEAN_ROWS, events)), ["duplicate_step"])

    def test_two_completions_of_one_key_under_two_step_ids(self):
        # A second step id the rows never showed, started for the same node, item and attempt.
        events = self.CLEAN_EVENTS + [ev("started", "stp_9", node_id="ask", item_index=0, attempt=2),
                                      ev("succeeded", "stp_9")]
        self.assertEqual(kinds(wc.step_violations(RUN, self.CLEAN_ROWS, events)), ["duplicate_step"])

    def test_a_failed_run_is_checked_too(self):
        # A fail then a success of the same attempt: the step ran twice whatever the run's end.
        events = [ev("failed", "stp_2"), ev("succeeded", "stp_2")]
        self.assertEqual(kinds(wc.step_violations(RUN, self.CLEAN_ROWS[:2], events)), ["duplicate_step"])


class Orphans(unittest.TestCase):
    IDS = {"a" * 32: RUN, "b" * 32: CHILD}

    def test_a_box_of_the_run_or_its_child_left_on_the_daemon(self):
        for hexid in ("a" * 32, "b" * 32):
            box = {"id": "c" * 64, "name": "oaf-box-x", "run": hexid, "state": "running"}
            got = wc.orphan_violations(self.IDS, [box], [{"run": hexid, "status": "running", "ref": "c" * 64}])
            self.assertIn("orphan_box", kinds(got))
            self.assertIn("box_row_not_gone", kinds(got))

    def test_a_box_of_another_run_with_no_live_row(self):
        box = {"id": "d" * 64, "name": "oaf-box-y", "run": "e" * 32, "state": "exited"}
        self.assertEqual(kinds(wc.orphan_violations(self.IDS, [box], [{"run": "e" * 32, "status": "gone",
                                                                        "ref": "d" * 64}])), ["orphan_box"])

    def test_another_runs_live_box_and_gone_rows_are_fine(self):
        box = {"id": "d" * 64, "name": "oaf-box-y", "run": "e" * 32, "state": "running"}
        rows = [{"run": "e" * 32, "status": "running", "ref": "d" * 12},
                {"run": "a" * 32, "status": "gone", "ref": "f" * 64}]
        self.assertEqual(wc.orphan_violations(self.IDS, [box], rows), [])


class Landed(unittest.TestCase):
    def test_a_fault_that_landed_late_or_never_fails(self):
        self.assertEqual(kinds(wc.landed_violations("the hold ended", 10.5, 10.0)), ["not_in_flight"])
        self.assertEqual(kinds(wc.landed_violations("the hold ended", None, 10.0)), ["not_in_flight"])

    def test_a_fault_in_time_passes(self):
        self.assertEqual(wc.landed_violations("the hold ended", 9.0, 10.0), [])
        self.assertEqual(wc.landed_violations("the approval", 9.0, None), [])


def load_chaos():
    """tests/chaos/test_workflow_chaos.py without pytest, which CI's unit job does not install."""
    path = CHECKS.with_name("test_workflow_chaos.py")
    names = {"pytest": mock.MagicMock()}
    with mock.patch.dict(sys.modules, names), mock.patch.object(sys, "path", list(sys.path)):
        spec = importlib.util.spec_from_file_location("workflow_chaos_for_test", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class Clock:
    """`time` for the chaos module: sleeping only moves it on."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class TimerCase(unittest.TestCase):
    """OpenAgenticFramework#30: a kill slower than the timer proved nothing, and failed the night."""

    def run_case(self, kill_s: list[float], broken: list[str] | None = None, left_s: float = 25.0) -> int:
        """The case with a platform whose kills take `kill_s` in turn and whose timer has `left_s`
        to go when the run is first seen waiting. Returns the attempts made."""
        mod, clock = load_chaos(), Clock()
        attempts = []

        def kill(rep) -> None:
            attempts.append(rep)
            clock.sleep(kill_s[len(attempts) - 1])
            rep.landed()

        def judge(rep, _run) -> None:
            rep.violations += broken or []

        platform = mock.Mock()
        platform.sql.return_value = [[str(left_s)]]
        with mock.patch.multiple(mod, time=clock, workflow=mock.Mock(), _kill_platform=kill, _up_platform=mock.Mock()), \
                mock.patch.multiple(mod.Rep, start=lambda rep, _wf: setattr(rep, "run_id", RUN),
                                    wait_for=lambda *_: clock.now, wait_end=mock.Mock(), judge=judge):
            try:
                mod.test_wf_restart_platform_while_timer_due(platform, 1)
            finally:
                self.attempts = len(attempts)
        return self.attempts

    def test_a_fault_in_time_is_made_once(self):
        self.assertEqual(self.run_case([5.0]), 1)

    def test_a_late_fault_is_made_again(self):
        self.assertEqual(self.run_case([33.6, 5.0]), 2)

    def test_the_due_time_is_the_timers_own(self):
        # 26 s is inside the 30 s wait counted from the poll that saw it, and past the real due time.
        self.assertEqual(self.run_case([26.0, 5.0]), 2)

    def test_never_landing_in_time_fails_and_stops(self):
        with self.assertRaisesRegex(AssertionError, "never exercised"):
            self.run_case([33.6] * 9)
        self.assertEqual(self.attempts, 3)

    def test_a_violation_on_a_late_attempt_is_not_retried_away(self):
        with self.assertRaisesRegex(AssertionError, "duplicate_step"):
            self.run_case([33.6, 5.0], broken=[wc.violation("duplicate_step", "planted")])
        self.assertEqual(self.attempts, 1)


DIGEST = "d" * 64
FILE = "fil_" + "c" * 32
KEY = "e" * 64


def stored(**over) -> dict:
    row = {"id": "c" * 8 + "-" + "c" * 4 + "-" + "c" * 4 + "-" + "c" * 4 + "-" + "c" * 12,
           "state": "stored", "write_key": KEY, "digest": DIGEST, "size": 42}
    row.update(over)
    return row


class OneFilePerKey(unittest.TestCase):
    """OpenAgenticFramework#655: the artifact step made again after a lost box keeps one file."""

    def check(self, rows, produced=(FILE,), dead="same"):
        # `dead`: the row the killed box's write left, read before any retry could run.
        dead = stored(state="pending", digest=None, size=None) if dead == "same" else dead
        return kinds(wc.file_violations(RUN, rows, DIGEST, 42, list(produced), dead))

    def test_the_one_stored_file_the_run_produced_passes(self):
        self.assertEqual(self.check([stored()]), [])

    def test_a_second_row_is_a_duplicate_whatever_its_state(self):
        # The retry reserved a new row instead of the key's: the pending one is left behind.
        other = stored(id="f" * 8 + "-" + "f" * 4 + "-" + "f" * 4 + "-" + "f" * 4 + "-" + "f" * 12)
        self.assertIn("duplicate_effect", self.check([stored(state="pending", digest=None), other]))
        self.assertIn("duplicate_effect", self.check([stored(), other]))

    def test_no_file_is_missing(self):
        self.assertEqual(self.check([], produced=()), ["missing_effect"])

    def test_a_file_never_stored_is_reported(self):
        self.assertIn("file_not_stored", self.check([stored(state="pending", digest=None, size=None)]))

    def test_other_bytes_are_reported(self):
        self.assertEqual(self.check([stored(digest="0" * 64)]), ["file_corrupt"])
        self.assertEqual(self.check([stored(size=41)]), ["file_corrupt"])

    def test_a_file_saved_without_its_key_is_reported(self):
        self.assertEqual(self.check([stored(write_key=None)], dead=None), ["file_unkeyed"])
        # Against a keyed dead row it has also lost that row's key.
        self.assertEqual(self.check([stored(write_key=None)]), ["file_unkeyed", "file_rekeyed"])

    def test_the_file_kept_must_be_the_row_the_killed_box_left(self):
        # A dead write that left a row, and a retry that made its own instead and somehow lost the first.
        other = "f" * 8 + "-" + "f" * 4 + "-" + "f" * 4 + "-" + "f" * 4 + "-" + "f" * 12
        self.assertEqual(self.check([stored(id=other)], produced=("fil_" + "f" * 32,)), ["file_replaced"])

    def test_the_file_kept_must_carry_the_killed_boxs_write_key(self):
        # The retry took the row but under another key: M18 would let a third attempt add a second file.
        self.assertEqual(self.check([stored(write_key="9" * 64)]), ["file_rekeyed"])

    def test_with_no_dead_row_only_the_kept_file_is_judged(self):
        # The case reports `no_dead_row` itself; here there is nothing to compare with.
        self.assertEqual(self.check([stored()], dead=None), [])

    def test_the_run_must_report_that_file_and_only_it(self):
        self.assertEqual(self.check([stored()], produced=()), ["produced_mismatch"])
        self.assertEqual(self.check([stored()], produced=(FILE, "fil_" + "1" * 32)), ["produced_mismatch"])
        self.assertEqual(self.check([stored()], produced=("fil_" + "1" * 32,)), ["produced_mismatch"])


class Produced(unittest.TestCase):
    """A workflow run's own `output` holds only its items: the artifact step reports its files as
    `run.output.produced` events (`{step_id, file_ids}`), and those are what the check reads."""

    def test_every_file_id_of_every_produced_event_in_order(self):
        events = [{"type": "run.step.started", "payload": {"step_id": "s1"}},
                  {"type": "run.output.produced", "payload": {"step_id": "s1", "file_ids": [FILE]}},
                  {"type": "run.output.produced", "payload": {"step_id": "s2", "file_ids": ["fil_" + "1" * 32]}}]
        self.assertEqual(wc.produced_file_ids(events), [FILE, "fil_" + "1" * 32])

    def test_no_event_is_no_file(self):
        self.assertEqual(wc.produced_file_ids([{"type": "run.step.succeeded", "payload": {}}]), [])


def unknown(tool_id: str = "output.artifact") -> dict:
    return {"type": "run.operation.outcome_unknown",
            "payload": {"run_id": RUN, "step_id": "s1", "key": KEY, "tool": {"tool_id": tool_id}}}


class MadeAgainNotAsked(unittest.TestCase):
    def test_an_unknown_outcome_retried_without_a_person_passes(self):
        self.assertEqual(wc.retry_violations(RUN, [unknown()], 0), [])

    def test_no_unknown_outcome_means_the_kill_tested_nothing(self):
        # The ledger was told before the box died: the retry was a replay, not the #655 path.
        self.assertEqual(kinds(wc.retry_violations(RUN, [], 0)), ["not_in_flight"])
        self.assertEqual(kinds(wc.retry_violations(RUN, [unknown("http.request")], 0)), ["not_in_flight"])

    def test_a_person_asked_about_the_file_is_the_defect(self):
        self.assertEqual(kinds(wc.retry_violations(RUN, [unknown()], 1)), ["asked_a_person"])


if __name__ == "__main__":
    unittest.main()
