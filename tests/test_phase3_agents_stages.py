# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Every stage the live agents browser knows is actually driven by the gate (glue#417).

**The fault this exists for.** `undo through the assistant` was written in
``tests/integration/live_agent_browser.py``, given its own config key, reasoned about in two
route-dependent assertions -- and named in **none** of the five stage lists the gate passes to the
browser. The gate printed ``undo through the assistant: covered`` whenever the build route was
`assistant`, for a stage that never ran.

**And the first version of this control had the same weakness as the fault.** It counted a stage as
driven if its name appeared *anywhere* in the gate -- so keeping the coverage `print` while dropping
the stage from its list would have satisfied it. A review round named that, and four more of the same
shape: an exemption with no reason, a stage list that silently ignored a computed element or a later
``STAGES += (...)``, and a condition check satisfied by an ``if covers_undo: pass`` beside an
``if False:`` call. Each is closed below, because a control that can be satisfied by the thing it
forbids is worse than none.

Neither file can be imported here -- ``live_agent_browser`` needs Playwright and the gate imports
pytest, and this repository's unit gate is ``unittest discover`` -- so both are parsed with ``ast``.
"""

import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BROWSER = ROOT / "tests/integration/live_agent_browser.py"
GATE = ROOT / "tests/integration/test_phase3_agents_live.py"

#: Stages the gate deliberately does not drive, each mapped to the reason it cannot. **Empty is the
#: goal.** An entry must carry a real reason AND the gate must print ``NOT RUN`` naming that stage,
#: so an exemption cannot coexist with a coverage claim.
NOT_DRIVEN: dict[str, str] = {}

#: The call the gate drives stages through.
DRIVER = "_browser"


def stages_of(source: str) -> tuple[str, ...]:
    """The browser's own ``STAGES``, requiring every element to be a literal.

    A computed element used to be dropped silently, and a later ``STAGES += (...)`` ignored
    entirely, so the set this control checks could shrink without anything failing.
    """
    tree = ast.parse(source)
    found: tuple[str, ...] | None = None
    for node in ast.walk(tree):
        targets = (
            node.targets if isinstance(node, ast.Assign)
            else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign))
            else []
        )
        if not any(isinstance(t, ast.Name) and t.id == "STAGES" for t in targets):
            continue
        if not isinstance(node, ast.Assign):
            raise AssertionError(
                "STAGES is augmented or annotated elsewhere; this control reads one assignment "
                "and would miss the rest"
            )
        if found is not None:
            raise AssertionError("STAGES is assigned more than once")
        elements = getattr(node.value, "elts", None)
        if elements is None:
            raise AssertionError("STAGES is not a literal tuple or list")
        computed = [e for e in elements if not (isinstance(e, ast.Constant) and isinstance(e.value, str))]
        if computed:
            raise AssertionError(f"{len(computed)} STAGES element(s) are not string literals")
        found = tuple(e.value for e in elements)  # type: ignore[attr-defined]
    if found is None:
        raise AssertionError("STAGES is not assigned in the browser script")
    return found


def _string_values(node: ast.AST) -> set[str]:
    """Every string a simple expression can be: a literal, or both arms of a ternary.

    The gate picks its build stage with ``build_stage = "a" if route == "assistant" else "b"``, so a
    resolver that reads only literals reports both of those stages as undriven. Reading both arms is
    accurate; exempting them would have been lenient about the exact case this control is for.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _string_values(node.body) | _string_values(node.orelse)
    return set()


def _list_literals(node: ast.AST, names: dict[str, set[str]] | None = None) -> set[str]:
    """The stage names a list or tuple contributes, resolving simple name elements."""
    names = names or {}
    found: set[str] = set()
    for element in getattr(node, "elts", []):
        found |= _string_values(element)
        if isinstance(element, ast.Name):
            found |= names.get(element.id, set())
    return found


def _string_bindings(tree: ast.AST) -> dict[str, set[str]]:
    """Names bound to a string or a ternary of strings, which a stage list may reference."""
    bound: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                values = _string_values(node.value)
                if values:
                    bound.setdefault(target.id, set()).update(values)
    return bound


def driven_calls(source: str) -> list[tuple[set[str], ast.Call]]:
    """Each ``_browser`` call with the stage names it is given.

    **Only stages passed to the driver count**, which is the whole point: a name in a comment, a
    print or an unused variable is not a stage being run, and the defect this control exists for was
    exactly a coverage print standing in for a call. A list bound to a variable is resolved one
    level, since the gate assembles ``rest_stages`` that way.
    """
    tree = ast.parse(source)
    strings = _string_bindings(tree)
    lists: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and isinstance(node.value, (ast.List, ast.Tuple)):
                lists[target.id] = _list_literals(node.value, strings)
    calls: list[tuple[set[str], ast.Call]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != DRIVER or not node.args:
            continue
        first = node.args[0]
        if isinstance(first, (ast.List, ast.Tuple)):
            calls.append((_list_literals(first, strings), node))
        elif isinstance(first, ast.Name):
            calls.append((set(lists.get(first.id, set())), node))
        else:
            calls.append((set(), node))
    return calls


def driven_stages(source: str) -> set[str]:
    return set().union(*(names for names, _ in driven_calls(source))) if driven_calls(source) else set()


def enclosing_tests(source: str, needle: str) -> list[str]:
    """The ``if`` conditions, outermost first, around the driver call naming ``needle``."""
    tree = ast.parse(source)
    found: list[str] = []

    def walk(node: ast.AST, conditions: list[str]) -> None:
        if isinstance(node, ast.If):
            label = ast.unparse(node.test)
            for child in node.body:
                walk(child, conditions + [label])
            for child in node.orelse:
                walk(child, conditions + [f"not ({label})"])
            return
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == DRIVER and node.args:
                if needle in _list_literals(node.args[0], _string_bindings(tree)):
                    found.extend(conditions)
        for child in ast.iter_child_nodes(node):
            walk(child, conditions)

    walk(tree, [])
    return found


class TheGateDrivesEveryStage(unittest.TestCase):
    def test_every_stage_is_driven_or_recorded_as_not_driven(self) -> None:
        stages = stages_of(BROWSER.read_text())
        self.assertGreater(len(stages), 5, stages)
        driven = driven_stages(GATE.read_text())
        missing = [s for s in stages if s not in driven and s not in NOT_DRIVEN]
        self.assertEqual(
            missing, [], f"the browser knows {missing} and no _browser call is given them. "
            "Either drive the stage or record it in NOT_DRIVEN with its reason; a name in a "
            "comment or a coverage print does not count, which is the defect this catches."
        )

    def test_an_exemption_carries_a_reason_and_forces_the_gate_to_say_so(self) -> None:
        """An exemption may not coexist with a coverage claim."""
        stages = set(stages_of(BROWSER.read_text()))
        self.assertEqual(set(NOT_DRIVEN) - stages, set(), sorted(set(NOT_DRIVEN) - stages))
        gate = GATE.read_text()
        for stage, reason in NOT_DRIVEN.items():
            self.assertGreaterEqual(len(reason.strip()), 20, f"{stage}: the reason is too thin")
            self.assertRegex(
                gate, rf"NOT RUN[^\n]*{stage}|{stage}[^\n]*NOT RUN",
                f"{stage} is exempted but the gate does not print NOT RUN for it",
            )

    def test_the_undo_stage_is_given_to_a_driver_call(self) -> None:
        self.assertIn("undo through the assistant", driven_stages(GATE.read_text()))

    def test_the_undo_call_is_reachable_and_gated_on_the_same_flag_as_its_claim(self) -> None:
        """Structurally, not by searching backwards through text.

        The earlier form read 900 characters before the call for the literal ``if covers_undo:``,
        which an ``if covers_undo: pass`` beside an ``if False:`` call would have satisfied.
        """
        conditions = enclosing_tests(GATE.read_text(), "undo through the assistant")
        self.assertTrue(conditions, "the undo call is not inside any condition")
        self.assertIn("covers_undo", conditions,
                      f"the undo call is gated on {conditions}, not on covers_undo")
        for condition in conditions:
            self.assertNotIn("False", condition, f"the undo call sits under {condition!r}")

    def test_the_undo_names_its_change_and_asks_for_one_first(self) -> None:
        """The undo is addressed to one change by id, made for it in the same gate.

        Measured on b4abd81: the stage undid the newest log entry, which by then was a build change
        superseded by the person's own edits (M15 rule 7, "Changed since -- can't undo"), and named
        as the undone text a tool the person had added. Neither could ever pass. So the undo call
        must carry ``change_id`` and no ``undone_text``, and the ask must be driven under the same
        flag before it.
        """
        calls = [call for names, call in driven_calls(GATE.read_text())
                 if "undo through the assistant" in names]
        self.assertEqual(len(calls), 1, "expected exactly one driver call for the undo")
        keywords = {kw.arg for kw in calls[0].keywords}
        self.assertIn("change_id", keywords, "the undo call does not name the change it undoes")
        self.assertNotIn("undone_text", keywords,
                         "the undo call still names page text instead of a change")
        conditions = enclosing_tests(GATE.read_text(), "ask the assistant for a change")
        self.assertIn("covers_undo", conditions,
                      f"the ask is gated on {conditions}, not on covers_undo")
        asks = [call for names, call in driven_calls(GATE.read_text())
                if "ask the assistant for a change" in names]
        self.assertEqual(len(asks), 1, "expected exactly one driver call for the ask")
        self.assertLess(asks[0].lineno, calls[0].lineno, "the undo is driven before the ask")


if __name__ == "__main__":
    unittest.main()
