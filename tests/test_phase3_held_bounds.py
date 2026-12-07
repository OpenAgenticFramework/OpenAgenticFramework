# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The held-call bounds and the dead-run message the phase 3 exit suite uses (#76).

**These import the helper, not the suite.** The exit suite imports `pytest`, and this repository's
unit gate is `python3 -I -m unittest discover -s tests`, where pytest is not installed -- so a
control that imported the suite failed the whole job for every test in it, 1311 of them. I found
that by running the project's own command instead of the one I happened to have.

The suite's own use of these is checked by reading its source, which needs no import at all.
"""

from __future__ import annotations

import ast
import builtins
import re
import symtable
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "e2e" / "repo_slice"))

from held_bounds import (  # noqa: E402
    ACCESS_TOKEN_MAX_MIN,
    DEAD,
    HELD_CALL_BOUND_S,
    HELD_MARGIN_S,
    Hold,
    HoldSpent,
    check_released,
    dead_run_message,
    renewal_verdict,
    wait_until_held,
)


class HoldBounds(unittest.TestCase):
    def test_a_probe_is_never_given_more_than_the_hold_has_left(self) -> None:
        hold = Hold(bound_s=100.0)
        budget = hold.left()
        # The budget is the bound less the margin, never the bound: a probe handed the whole bound
        # finishes exactly when the box gives up.
        self.assertLessEqual(budget, 100.0 - HELD_MARGIN_S + 0.01)
        self.assertGreater(budget, 0.0)

    def test_elapsed_time_is_charged_against_the_budget_at_full_rate(self) -> None:
        # **"It decreased" is not enough.** A form that subtracted a tenth of the elapsed time, or a
        # constant, would also decrease -- and would hand a probe a budget outliving the hold. So
        # this asserts the budget fell by **as much as** the time that passed.
        hold = Hold(bound_s=100.0)
        first = hold.left()
        time.sleep(0.25)
        charged = first - hold.left()
        self.assertGreaterEqual(charged, 0.2, "elapsed time is not fully charged to the budget")
        self.assertLessEqual(charged, 0.6, "the budget fell by more than the time that passed")

    def test_a_bound_must_be_a_finite_positive_number(self) -> None:
        # `Hold(inf).left()` returned infinity and a NaN bound returned NaN, because `NaN < floor`
        # is false -- the refusal bypassed, and a probe handed an unusable deadline.
        for bad in (float("inf"), float("-inf"), float("nan"), 0.0, -1.0):
            with self.assertRaises(ValueError):
                Hold(bound_s=bad)

    def test_a_spent_hold_refuses_rather_than_granting_time(self) -> None:
        # **The control for the fault the first form of this had.** Returning a floor handed out
        # five fresh seconds on EVERY call, so a spent hold granted time without limit and the
        # total was unbounded again. Refusing is the only safe answer.
        # A hold is spent by time passing, not by an invalid bound -- those are refused at
        # construction now, which is a different fault with its own test.
        for bound in (HELD_MARGIN_S + 1.0, 60.0, HELD_CALL_BOUND_S):
            spent = Hold(bound_s=bound)
            spent.started -= bound + 1.0
            with self.assertRaises(HoldSpent):
                spent.left()

    def test_a_spent_hold_keeps_refusing_however_often_it_is_asked(self) -> None:
        # The specific shape that was wrong: repeated calls must not keep yielding a usable budget.
        spent = Hold(bound_s=60.0)
        spent.started -= 120.0
        for _ in range(5):
            with self.assertRaises(HoldSpent):
                spent.left()

    def test_the_refusal_says_how_much_of_the_bound_was_spent(self) -> None:
        spent = Hold(bound_s=60.0)
        spent.started -= 120.0
        with self.assertRaises(HoldSpent) as caught:
            spent.left()
        said = str(caught.exception)
        self.assertIn("left of its", said)
        self.assertIn("dead run", said)

    def test_the_measured_bound_is_recorded_not_guessed(self) -> None:
        # From two runs that died at exactly 181 s; widening it means changing the comment too.
        self.assertEqual(HELD_CALL_BOUND_S, 180.0)
        self.assertGreater(HELD_MARGIN_S, 0.0)
        self.assertLess(HELD_MARGIN_S, HELD_CALL_BOUND_S)


class DeadRun(unittest.TestCase):
    def test_the_message_names_the_run_its_state_and_what_was_about_to_be_measured(self) -> None:
        said = dead_run_message("run_1", "failed", "the echo count is read", "events: [failed]")
        for part in ("run_1", "failed", "the echo count is read", "events: [failed]"):
            self.assertIn(part, said)
        # It must not read as a statement about the thing that was going to be counted.
        self.assertIn("nothing downstream of it can be measured", said)

    def test_every_terminal_state_a_run_can_reach_is_treated_as_dead(self) -> None:
        for state in ("failed", "cancelled", "expired", "timed_out"):
            self.assertIn(state, DEAD)
        # `succeeded` is ordinary between turns and must NOT abort a wait (#76's own ruling).
        self.assertNotIn("succeeded", DEAD)
        self.assertNotIn("running", DEAD)
        self.assertNotIn("waiting", DEAD)


class TheSuiteUsesThem(unittest.TestCase):
    """Read as source, so this needs no import of a module that wants pytest."""

    def suite(self) -> str:
        return (ROOT / "tests/integration/test_phase3_exit.py").read_text()

    def test_both_held_checks_bound_their_probes_by_the_hold(self) -> None:
        body = self.suite()
        # Each `box_calls` inside a hold must pass it; a bare call takes the old generous bound.
        self.assertEqual(body.count("hold=hold"), 4,
                         "every box_calls inside a hold must take the hold's budget")

    def test_box_calls_requires_a_hold_rather_than_accepting_none(self) -> None:
        # An optional hold meant a `hold is not None` branch, and inverting it restored the old
        # generous bounds while every call site still passed a hold -- invisible to a control that
        # reads the call sites. A required parameter removes the branch entirely.
        body = self.suite()
        start = body.index("def box_calls(")
        signature = body[start:body.index(")", start) + 1]
        fn_all = function_body(body, "box_calls")
        self.assertIn("hold: Hold", signature, "box_calls must require a hold")
        self.assertNotIn("= None", signature)
        self.assertNotIn("hold is not None", fn_all)

    def test_box_calls_actually_uses_the_hold_for_both_of_its_bounds(self) -> None:
        # **Counting `hold=hold` at the call sites proves nothing about what `box_calls` does with
        # it.** It could accept the hold and still wait `RUN_BOUND_S` for the box and give its exec
        # 300 s -- which is the fault, untouched, with the argument passed. So this reads the
        # function itself: both bounds must come from the hold, and neither old figure may remain.
        body = self.suite()
        fn = function_body(body, "box_calls")
        self.assertIn("hold.left()", fn)
        self.assertEqual(fn.count("hold.left()"), 2,
                         "both the box wait and the exec timeout must come from the hold")
        self.assertNotIn("timeout=300", fn)
        self.assertNotIn("wait_s=RUN_BOUND_S", fn)

    def test_the_hold_is_started_where_the_run_is_started(self) -> None:
        # The clock must not start at the first probe: the time a run spends reaching its held call
        # is time the box has already spent waiting.
        body = self.suite()
        fn = function_body(body, "held_run")
        self.assertIn("Hold()", fn, "held_run must hand back a hold started with the run")

    def test_every_liveness_check_the_two_held_paths_need_is_present(self) -> None:
        # **Named one by one, because a count would miss a removal.** The previous control read only
        # the echo path's pre-release call, so deleting the revoke path's final check -- or the echo
        # path's own -- left it passing. Each is identified by what it says it guards.
        body = self.suite()
        for guards in ("the hold is released",
                       "the call after the revoke",
                       "the call after that",
                       "the revoke counts are compared"):
            self.assertIn(f'still_running(p, run_id, "{guards}', body.replace("f\"", "\""),
                          f"the liveness check before {guards!r} is missing")

    def test_the_dead_run_check_runs_before_the_counts_it_guards(self) -> None:
        body = self.suite()
        # **Slice to the function, not to a character count.** A fixed 3000-character window broke
        # the moment a liveness check and its comment were added inside the test -- a control
        # measuring its own window rather than the code.
        echo = function_body(body, "test_echoed_connection_secret_absent_from_events_trace_output_and_logs")
        # **Index on the code, not on prose.** `echo.index("echoed >= 2")` matched the sentence in
        # the comment above the assertion, so this control was comparing against its own
        # explanation -- the marker-in-a-comment fault, in the control written to catch it.
        alive_at = echo.index("still_running(")
        count_at = echo.index("assert echoed >= 2")
        self.assertLess(alive_at, count_at,
                        "the run's state must be checked before the echo count is asserted")
        # And the tool's own event is asserted before the count, which is what made the motivating
        # failure reachable through the old status gate.
        self.assertLess(echo.index("assert tool,"), count_at)

    def test_the_launcher_requires_the_abort_behaviour_not_a_marker_in_a_comment(self) -> None:
        # **The first form of this guard grepped for a marker that lives in a comment**, so
        # inverting the condition or deleting the raise left it passing while the behaviour was
        # gone. The launcher must test for the terminal-state tuple and a raise that follows it.
        body = self.suite()
        start = body.index("script = ROOT /")
        guard = body[start:start + 1600]
        self.assertIn('("failed", "cancelled", "timed_out")', guard)
        self.assertIn("raise RuntimeError", guard,
                      "the launcher must require that the terminal check leads to a raise")
        self.assertNotIn('assert "ABORTED_ON_FAILED_RUN" in source', guard,
                         "a marker in a comment is not the behaviour")

    def test_the_startup_line_actually_interpolates_the_digest(self) -> None:
        # `print("exit script:")` with `which_copy` left unused would satisfy a search for either
        # string on its own.
        source = (ROOT / "tests/exit/assistant/run_assistant_exit.py").read_text()
        self.assertIn("exit script: {which_copy()}", source)
        fn = function_body(source, "which_copy")
        # And it must be derived from the file's own bytes, not a constant.
        self.assertIn("read_bytes()", fn)
        self.assertIn("sha256", fn)


class RenewalOutcome(unittest.TestCase):
    """The session-renewal check asserts an **outcome** and only where one exists (#76)."""

    def test_a_short_run_asserts_nothing_however_many_times_it_renewed(self) -> None:
        # **The half the original assertion got wrong.** A count pins the suite to how long it
        # happened to take; a run shorter than a token's life must say nothing at all.
        for refreshes in (0, 1, 5):
            for minutes in (0, 1, 10, ACCESS_TOKEN_MAX_MIN):
                self.assertIsNone(renewal_verdict(refreshes, minutes * 60))

    def test_a_long_run_that_never_renewed_is_a_failure_that_names_both_facts(self) -> None:
        said = renewal_verdict(0, (ACCESS_TOKEN_MAX_MIN + 5) * 60)
        self.assertIsNotNone(said)
        assert said is not None
        self.assertIn("20 min", said)
        self.assertIn(f"{ACCESS_TOKEN_MAX_MIN} min", said)
        # It must name what zero means, not merely report a number.
        self.assertIn("dead code", said)

    def test_a_long_run_that_renewed_passes(self) -> None:
        for refreshes in (1, 2, 9):
            self.assertIsNone(renewal_verdict(refreshes, (ACCESS_TOKEN_MAX_MIN + 30) * 60))

    def test_the_boundary_is_a_grace_minute_past_the_token_not_the_token_itself(self) -> None:
        # Exactly at the lifetime: silent, because a renewal may be due but not yet attempted.
        self.assertIsNone(renewal_verdict(0, ACCESS_TOKEN_MAX_MIN * 60))
        self.assertIsNone(renewal_verdict(0, (ACCESS_TOKEN_MAX_MIN + 1) * 60))
        # A minute past the grace: the run outlived any possible token and must have renewed.
        self.assertIsNotNone(renewal_verdict(0, (ACCESS_TOKEN_MAX_MIN + 1) * 60 + 1))

    def test_the_suite_asserts_through_the_predicate_rather_than_inline(self) -> None:
        body = (ROOT / "tests/integration/test_phase3_exit.py").read_text()
        self.assertIn("renewal_verdict(p.refreshes, ran_for)", body)
        # And the count is still printed: zero on a long run is the signal, and a reader wants it
        # even when the assertion does not fire.
        self.assertIn("the session was renewed", body)


#: The files whose global references must resolve. Each is read as SOURCE, never imported: the exit
#: suite imports pytest, which this gate does not have, and that is exactly why the defect these
#: controls exist for was never executed here.
#:
#: **This file is in the list.** Writing these controls, a splice removed `RESOLVED_FILES` and left
#: its caller -- the same deleted-definition-with-live-callers fault, in the change that fixes it.
#: A checker that does not check itself is one more file nothing covers.
#:
#: **The *act without asking* driver and its gate are here for the same reason the exit suite is**
#: (OpenAgenticFramework#572): they import Playwright and a sibling gate, so no gate on this fleet
#: executes a line of either, and a name that stopped existing surfaces as a `NameError` ten
#: minutes into a live run on a kept install. Writing #572's driver fixes, `FIRST_LOOK_MS` was
#: referenced in two stages one edit before it was defined, and nothing here could have said so.
RESOLVED_FILES = (
    "tests/integration/test_phase3_exit.py",
    "tests/exit/assistant/run_assistant_exit.py",
    "tests/integration/live_yolo_browser.py",
    "tests/integration/test_yolo_live.py",
    "e2e/repo_slice/held_bounds.py",
    "tests/test_phase3_held_bounds.py",
)


def function_body(source: str, name: str) -> str:
    """One top-level definition's text, located by the PARSER rather than by a pattern.

    Four regex forms of this failed, each on its own cleverness: a fixed 3000-character window broke
    when a check was added inside the function it read; `index("\\ndef ", ...)` raised on the last
    definition in a file; a bare `index(name)` accepted a COMMENT naming the function; and a
    line-anchored `^def name\\(` still matched a `def` line inside a triple-quoted string, and ended
    the slice at the next decorator or class while leaving any assignment, import, `if` or `try`
    inside it. `ast` knows where a definition starts and ends and no spelling of prose can fool it.
    """
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            lines = source.splitlines(keepends=True)
            return "".join(lines[node.lineno - 1:node.end_lineno])
    raise AssertionError(f"no top-level definition of {name!r}")


#: Names a module may reference without binding them, because the interpreter supplies them.
#: ``__conditional_annotations__`` is Python 3.14's: with PEP 649 the compiler emits it for a module
#: carrying an annotated assignment, so on 3.14 every such file reads as referencing an unbound
#: global and this control failed on valid code -- the false positive `unresolved_globals` own
#: docstring calls "what gets a control deleted". It was failing on `test_phase3_exit.py`, and it
#: would have failed on every file added to `RESOLVED_FILES` that carries an annotated assignment.
MODULE_PROVIDED = frozenset({"__name__", "__file__", "__doc__", "__package__", "__spec__",
                             "__loader__", "__builtins__", "__debug__", "__annotations__",
                             "__conditional_annotations__", "__dict__", "__class__"})

#: Returned instead of a set when a file's namespace cannot be known from its source. A star import
#: used to make this function return "nothing missing", which reads identically to a clean file --
#: so a file that gained one would have lost its protection in silence. The caller asserts on this.
UNKNOWABLE = "a star import makes this file's namespace unknowable from its source"


def unresolved_globals(source: str) -> set:
    """Names a file REFERENCES as globals while binding none of them: each raises `NameError`.

    Uses `symtable`, which performs Python's own scope resolution, rather than a flat set of every
    name bound anywhere. The flat version was wrong in four ways a review found and reproduced: it
    read only calls whose callee was a bare name -- so `missing.method()` and a bare `@missing`
    decorator escaped; a parameter named `gone` in an unrelated function suppressed a real finding;
    `global gone` and even `del gone` counted as bindings; and `from math import *` then `sqrt()`
    was reported unbound, which is the false positive that gets a control deleted.

    `symtable` answers all four, because it tracks every reference with its scope rather than
    guessing from syntax: an attribute call references its root name, a decorator references its
    name, and a parameter is local to its own function.

    **What it still cannot see, so that nobody reads more into a pass than it proves.** A binding is
    counted syntactically, so a definition inside `if False`, `if TYPE_CHECKING` or
    `try: import x / except ImportError: pass` counts as available, and so does a name called
    earlier in the module than the line that binds it. A reference inside a class body before its
    own definition is scoped to the class and is not examined. Namespaces built at runtime --
    `globals()["f"] = ...` -- cannot be known from source at all. Each of those raises `NameError`
    and this will not say so; none of them appears in the files it checks, which is why the gap is
    recorded here rather than closed with a heuristic that would produce false positives.
    """
    tree = ast.parse(source)
    if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names)
           for n in ast.walk(tree)):
        # Refusing to answer is correct; guessing produces false positives on valid code. But the
        # refusal must be DISTINGUISHABLE from a clean answer, or it is a bypass.
        return UNKNOWABLE
    table = symtable.symtable(source, "<checked>", "exec")
    module_bound = {s.get_name() for s in table.get_symbols()
                    if s.is_assigned() or s.is_imported() or s.is_namespace()}
    # `symtable` counts a syntactic assignment as a binding, so a name deleted at module level still
    # looks available. Removing those is cheap and covers `del helper` followed by `helper()`.
    for node in tree.body:
        if isinstance(node, ast.Delete):
            module_bound -= {tgt.id for tgt in node.targets if isinstance(tgt, ast.Name)}
    available = module_bound | set(dir(builtins)) | MODULE_PROVIDED
    missing = set()

    def visit(scope) -> None:
        for sym in scope.get_symbols():
            if sym.is_referenced() and sym.is_global() and sym.get_name() not in available:
                missing.add(sym.get_name())
        for child in scope.get_children():
            visit(child)

    visit(table)
    return missing


class TheSuiteResolvesItsOwnCalls(unittest.TestCase):
    """Every name these files call is bound somewhere in them (#76).

    **The control for the fault that got through two review rounds and a merge.** Moving the bounds
    helpers into an importable module deleted `still_running` from the exit suite and left its four
    callers. Every unit control passed: they read the suite as text and counted `still_running(`,
    which measures the callers and says nothing about whether the callee exists. The live run
    failed with `NameError: name 'still_running' is not defined`, and because the suite imports
    pytest, no gate on this fleet had executed that line.
    """

    def test_every_global_these_files_reference_resolves(self) -> None:
        for rel in RESOLVED_FILES:
            with self.subTest(rel):
                missing = unresolved_globals((ROOT / rel).read_text())
                self.assertEqual(missing, set(),
                                 f"{rel} references {sorted(missing)} as globals and binds them "
                                 f"nowhere: each raises NameError when reached. A deleted definition "
                                 f"with live callers looks exactly like this, and so does an "
                                 f"exception type used in an `except` clause that was never "
                                 f"imported -- no text search for the call finds either.")

    def test_the_checker_finds_a_deleted_definition(self) -> None:
        # The positive control: the fault as it actually happened, caller kept, definition removed.
        self.assertEqual(unresolved_globals("def kept():\n    return gone(1)\n"), {"gone"})
        self.assertEqual(
            unresolved_globals("def gone(n):\n    return n\n\ndef kept():\n    return gone(1)\n"),
            set())

    def test_it_finds_the_shapes_a_call_only_check_missed(self) -> None:
        # Each of these raises NameError and the first form of this control passed every one.
        self.assertEqual(unresolved_globals("def f():\n    return missing.method()\n"), {"missing"})
        self.assertEqual(unresolved_globals("@missing\ndef f():\n    pass\n"), {"missing"})
        self.assertEqual(unresolved_globals("def f():\n    return missing\n"), {"missing"})
        # A binding in an UNRELATED scope must not suppress it.
        self.assertEqual(
            unresolved_globals("def unrelated(gone):\n    return gone\n\ndef f():\n    return gone()\n"),
            {"gone"})
        # `global` declares and `del` unbinds; neither makes a value available at module level.
        self.assertEqual(unresolved_globals("def f():\n    global gone\n    return gone()\n"), {"gone"})

    def test_the_checker_does_not_flag_valid_code(self) -> None:
        # The negative controls, so a pass means something. Each would be a false positive, and a
        # false positive is what gets a control deleted rather than fixed.
        self.assertEqual(unresolved_globals("import os\nos.getcwd()\n"), set())
        self.assertEqual(unresolved_globals("from math import sqrt\nsqrt(4)\n"), set())
        self.assertEqual(unresolved_globals("from x import y as z\nz()\n"), set())
        self.assertEqual(unresolved_globals("def f(cb):\n    return cb()\n"), set())
        self.assertEqual(unresolved_globals("def f():\n    g = lambda: 1\n    return g()\n"), set())
        self.assertEqual(unresolved_globals("print(__name__)\n"), set())
        self.assertEqual(unresolved_globals("def f():\n    return [g(x) for x in []]\n\ndef g(x):\n    return x\n"), set())
        self.assertEqual(unresolved_globals("import os\ndel os\n"), set())

    def test_a_star_import_refuses_LOUDLY_rather_than_answering_nothing_missing(self) -> None:
        # **The bypass this control had.** Returning `set()` for an unknowable namespace reads
        # exactly like a clean file, so a file that gained a star import would have lost its
        # protection in silence -- the failure mode this whole class of control exists to end.
        self.assertEqual(unresolved_globals("from math import *\nsqrt(4)\n"), UNKNOWABLE)
        self.assertEqual(unresolved_globals("from math import *\ndef f():\n    return gone()\n"),
                         UNKNOWABLE)

    def test_no_checked_file_has_a_star_import(self) -> None:
        # So the refusal above can never apply silently to the files that matter: if one of them
        # gains a star import, this fails rather than quietly covering nothing.
        for rel in RESOLVED_FILES:
            with self.subTest(rel):
                self.assertNotEqual(unresolved_globals((ROOT / rel).read_text()), UNKNOWABLE,
                                    f"{rel} gained a star import, which disables its resolution "
                                    f"check; import the names it needs explicitly")

    def test_a_name_deleted_at_module_level_is_not_treated_as_available(self) -> None:
        # symtable counts a syntactic assignment as a binding, so this used to pass.
        self.assertEqual(unresolved_globals("f = lambda: 1\ndel f\n\ndef g():\n    return f()\n"),
                         {"f"})

    def test_function_body_is_not_fooled_by_a_def_inside_a_docstring(self) -> None:
        # The line-anchored regex matched a `def` line inside a triple-quoted string.
        src = 'DOC = """\ndef target():\n    return 1\n"""\n\ndef target():\n    return 2\n'
        self.assertIn("return 2", function_body(src, "target"))
        self.assertNotIn("return 1", function_body(src, "target"))

    def test_function_body_stops_at_the_next_top_level_statement(self) -> None:
        # Its terminators used to be decorators, defs and classes only, so an assignment or an
        # import after the function stayed inside the slice.
        src = "def target():\n    return 1\n\nAFTER = 2\nimport os\n"
        body = function_body(src, "target")
        self.assertIn("return 1", body)
        self.assertNotIn("AFTER", body)
        self.assertNotIn("import os", body)

    def test_the_import_control_actually_exercises_import_recognition(self) -> None:
        # `json.dumps({})` contributed no checked name to the old control, so it passed with import
        # handling removed. These fail if the root name of an attribute call is not resolved.
        self.assertEqual(unresolved_globals("import os\nos.getcwd()\n"), set())
        self.assertEqual(unresolved_globals("notimported.getcwd()\n"), {"notimported"})

    def test_function_body_addresses_the_first_last_and_only_definition(self) -> None:
        one = "def only():\n    return 1\n"
        self.assertIn("return 1", function_body(one, "only"))
        two = "def first():\n    return 1\n\ndef last():\n    return 2\n"
        self.assertIn("return 1", function_body(two, "first"))
        self.assertNotIn("return 2", function_body(two, "first"))
        self.assertIn("return 2", function_body(two, "last"))

    def test_function_body_is_not_fooled_by_prose_naming_the_function(self) -> None:
        # The fault this file keeps repeating: a comment mentioning the name is not the definition.
        src = "# def target( is described here\ndef target():\n    return 7\n"
        self.assertIn("return 7", function_body(src, "target"))
        src2 = 'DOC = "def target("\ndef target():\n    return 8\n'
        self.assertIn("return 8", function_body(src2, "target"))
        with self.assertRaises(AssertionError):
            function_body("# def absent(\n", "absent")



class WaitUntilHeld(unittest.TestCase):
    """A release before the run's model call is held frees nothing (glue#79).

    Measured on a live phase 3 pass on 24 Nov: the revoked-OAuth check's `POST /stub/release` was
    answered with no chat completion after it, and the next release, three minutes later, freed
    three held calls at once, two of them to boxes that had already hung up.
    """

    def test_it_waits_for_the_count_to_rise_above_the_one_before_the_run(self) -> None:
        reads = iter([1, 1, 1, 2])
        slept: list[float] = []
        got = wait_until_held(lambda: next(reads), before=1, hold=Hold(bound_s=100.0), sleep=slept.append)
        self.assertEqual(got, 2)
        self.assertEqual(len(slept), 3, "it must poll until the count rises, and not after")

    def test_a_step_another_run_left_held_is_not_taken_for_this_one(self) -> None:
        # A count of 1 is not "held" when 1 was already held before this run started.
        hold = Hold(bound_s=HELD_MARGIN_S + Hold.FLOOR_S + 0.3)
        with self.assertRaises(AssertionError) as caught:
            wait_until_held(lambda: 1, before=1, hold=hold, sleep=time.sleep)
        self.assertIn("never held this run's step", str(caught.exception))
        self.assertIn("1 before the run started", str(caught.exception))

    def test_it_is_bounded_by_the_hold_and_says_so(self) -> None:
        hold = Hold(bound_s=HELD_MARGIN_S + Hold.FLOOR_S + 0.3)
        started = time.monotonic()
        with self.assertRaises(AssertionError) as caught:
            wait_until_held(lambda: 0, before=0, hold=hold, sleep=time.sleep)
        self.assertLess(time.monotonic() - started, 5.0, "the wait outlived its hold")
        self.assertNotIsInstance(caught.exception, HoldSpent,
                                 "the failure must name the missing hold, not a spent probe budget")
        self.assertIn("holding 0", str(caught.exception))

    def test_a_count_already_risen_returns_without_sleeping(self) -> None:
        slept: list[float] = []
        self.assertEqual(wait_until_held(lambda: 3, before=2, hold=Hold(), sleep=slept.append), 3)
        self.assertEqual(slept, [])


class CheckReleased(unittest.TestCase):
    def test_a_release_that_freed_a_step_answers_the_count(self) -> None:
        self.assertEqual(check_released({"released": 1}), 1)
        self.assertEqual(check_released({"released": 3}), 3)

    def test_a_release_that_freed_nothing_is_refused(self) -> None:
        for answer in ({"released": 0}, {}, {"released": None}, {"released": True}, {"released": "1"}, [], None):
            with self.subTest(answer=answer), self.assertRaises(AssertionError) as caught:
                check_released(answer)
            self.assertIn("freed no held step", str(caught.exception))


class TheSuiteWaitsForTheHold(unittest.TestCase):
    """Read as source, as `TheSuiteUsesThem` does: the suite imports pytest."""

    def suite(self) -> str:
        return (ROOT / "tests/integration/test_phase3_exit.py").read_text()

    def test_held_run_waits_for_the_stub_to_hold_after_starting_and_before_returning(self) -> None:
        fn = function_body(self.suite(), "held_run")
        before_at = fn.index("before = llm_holding()")
        start_at = fn.index("run_id = start(")
        wait_at = fn.index("wait_until_held(llm_holding, before, hold)")
        return_at = fn.index("return run_id, hold")
        self.assertLess(before_at, start_at, "the baseline must be read before the run can be held")
        self.assertLess(start_at, wait_at)
        self.assertLess(wait_at, return_at, "no probe may run before the call is held")

    def test_the_release_refuses_one_that_freed_nothing(self) -> None:
        fn = function_body(self.suite(), "llm_release")
        self.assertIn("return check_released(json.load(resp))", fn)

    def test_holding_is_read_from_the_stub_counter(self) -> None:
        fn = function_body(self.suite(), "llm_holding")
        self.assertIn('llm("/stub/requests")["holding"]', fn)


if __name__ == "__main__":
    unittest.main()
