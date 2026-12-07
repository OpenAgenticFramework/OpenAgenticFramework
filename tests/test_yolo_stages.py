# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Controls over the *act without asking* browser driver and its gate (OpenAgenticFramework#572).

Five faults, the first four already paid for. None of them fails a unit suite on its own, because the
driver only runs by hand on a kept install with a real model -- so a fault in it is found a build
later, in a run that costs ten minutes and reads like a product defect rather than a driver one.
That is what these are for: the driver's source is the only thing CI can look at, so CI looks at it.

1. **A stage the driver knows and the gate never asks for.** glue#417: `undo through the assistant`
   was written, reasoned about and named in none of the stage lists, and the gate printed it as
   covered. Here the driver's `STAGES` and the gate's must be the same set.
2. **`check()` on a controlled checkbox.** Found live on 27 Nov 2026: clicking the toggle opens a
   confirmation and the box is checked only after *Turn on*, so Playwright's `check()` failed with
   "did not change its state". Every change of that toggle is a click.
3. **The publish card bounded as though it came first.** `cards_return` waited `FIRST_CARD_MS`
   (120s) for a card "before anything is made". Since OpenAgenticFramework#591 (M15 section 3 *A
   first build, and building without asking*) a first build raises **no** card until the first
   publish, so the card now arrives after a whole build and a 120s bound fails every time -- and
   fails saying "no approval card with the setting off", which reads as the product being broken.
   The same change cost "zero cards" its meaning as evidence about *this* setting, since a first
   build asks nothing either way: so the card that returns has to be shown to be **the publish**
   one, which the gate reads off the action's `confirms.operation_id`.
4. **A kept install left acting without asking.** If a stage fails between *turn on* and *turn off*
   the workspace stays unasked until somebody notices. `turn_on` records that it is on and the
   driver turns it off on every exit path.

5. **Evidence from some other build.** The gate runs on a kept install, so a workspace-wide list
   holds what earlier executions left: an old open publish card, an old `act_without_asking`
   approval. Each would answer for the build under test, so every check reads that build's own run.

Neither file can be imported here as it stands: the driver imports Playwright, the gate imports its
sibling gate's module, and this repository's unit gate is `python3 -I -m unittest discover -s tests`
with neither installed. Items 1 to 4 are read with `ast`, which needs no import at all. Where the
claim is what the code **does** -- what `turn_on` leaves behind when its click does not return, and
which runs the gate reads -- it is executed with those imports replaced (`_load`).
"""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import types
import unittest
import urllib.parse
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
BROWSER = ROOT / "tests/integration/live_yolo_browser.py"
GATE = ROOT / "tests/integration/test_yolo_live.py"

#: The call the gate drives the browser through.
DRIVER = "_yolo_browser"

#: The stage that runs with the setting **off**, and so is the one bound by a whole build.
AFTER_OFF = "cards return"

#: The stage the setting is turned on in.
TURN_ON = "turn on"

#: The driver's helper that puts the setting back when a stage failed.
LEAVE_OFF = "leave_off"

#: The test id of the setting's checkbox on the settings screen.
TOGGLE = "yolo-toggle"

#: The driver's record of whether this run has the setting on.
STATE = "STATE"


def _tree(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _one_assignment(tree: ast.Module, name: str, where: str) -> ast.expr:
    """The single top-level assignment of ``name``, refusing every shape that could hide an element.

    A computed element, a second assignment and a later ``+=`` each let the set this control
    compares shrink with nothing failing, which is the fault of item 1 wearing a different hat.
    """
    found: ast.expr | None = None
    for node in ast.walk(tree):
        targets = (
            node.targets if isinstance(node, ast.Assign)
            else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign))
            else []
        )
        if not any(isinstance(t, ast.Name) and t.id == name for t in targets):
            continue
        if isinstance(node, ast.AugAssign):
            raise AssertionError(f"{where}: {name} is augmented; this control reads one assignment")
        if found is not None:
            raise AssertionError(f"{where}: {name} is assigned more than once")
        value = node.value
        if value is None:
            raise AssertionError(f"{where}: {name} is declared with no value")
        found = value
    if found is None:
        raise AssertionError(f"{where}: {name} is not assigned")
    return found


def _literal_strings(node: ast.expr, where: str) -> tuple[str, ...]:
    """Every element of a literal list, tuple or dict's keys, requiring all of them to be strings."""
    if isinstance(node, ast.Dict):
        elements: list[ast.expr | None] = list(node.keys)
    elif isinstance(node, (ast.List, ast.Tuple)):
        elements = list(node.elts)
    else:
        raise AssertionError(f"{where}: not a literal list, tuple or dict")
    out = []
    for element in elements:
        if not (isinstance(element, ast.Constant) and isinstance(element.value, str)):
            raise AssertionError(f"{where}: an element is not a string literal ({ast.dump(element)[:80]})")
        out.append(element.value)
    return tuple(out)


def _function(tree: ast.Module, name: str, where: str) -> ast.FunctionDef:
    found = [n for n in ast.walk(tree)
             if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(found) != 1:
        raise AssertionError(f"{where}: {len(found)} definitions of {name}(), expected exactly one")
    return found[0]


def _method_calls(node: ast.AST) -> list[str]:
    """The name of every method called under ``node`` (``a.b()`` -> ``b``)."""
    return [n.func.attr for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _calls_to(node: ast.AST, name: str) -> list[ast.Call]:
    """Every call of the bare function ``name`` under ``node``."""
    return [n for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name]


def _stage_function(tree: ast.Module, stage: str, where: str) -> ast.FunctionDef:
    """The function the driver's ``STAGES`` binds ``stage`` to.

    Resolved **through the dict** rather than by guessing the name from the stage's, so renaming
    the function cannot move it out of this control's reach while the stage still runs.
    """
    value = _one_assignment(tree, "STAGES", where)
    if not isinstance(value, ast.Dict):
        raise AssertionError(f"{where}: STAGES is not a dict of stage to function")
    for key, handler in zip(value.keys, value.values):
        if getattr(key, "value", None) == stage and isinstance(handler, ast.Name):
            return _function(tree, handler.id, where)
    raise AssertionError(f"{where}: STAGES binds no stage {stage!r} to a function")


class StagesAreDriven(unittest.TestCase):
    """Item 1: the driver's stages and the gate's are one set, and the gate hands them over."""

    def setUp(self) -> None:
        self.browser, self.gate = _tree(BROWSER), _tree(GATE)

    def test_the_driver_and_the_gate_name_the_same_stages(self) -> None:
        known = _literal_strings(_one_assignment(self.browser, "STAGES", "driver"), "driver STAGES")
        asked = _literal_strings(_one_assignment(self.gate, "STAGES", "gate"), "gate STAGES")
        self.assertEqual(sorted(known), sorted(asked),
                         "a stage the driver knows is never asked for, or the gate asks for one "
                         "the driver does not know (which would exit 2 before anything ran)")

    def test_every_stage_the_driver_knows_has_a_function_of_its_own(self) -> None:
        value = _one_assignment(self.browser, "STAGES", "driver")
        assert isinstance(value, ast.Dict)  # _literal_strings refuses anything else
        for key, handler in zip(value.keys, value.values):
            name = getattr(key, "value", None)
            self.assertIsInstance(handler, ast.Name,
                                  f"stage {name!r} is not bound to a plain function name")
            _function(self.browser, handler.id, "driver")  # raises if it is missing or doubled

    def test_the_gate_hands_its_stage_list_to_the_browser(self) -> None:
        """Not just "the list exists": it has to reach the driver call.

        A gate that built the list and then called `_yolo_browser(["turn on"])` would satisfy a
        control that only read the assignment -- the shape of glue#417's fault exactly.
        """
        driver = _function(self.gate, DRIVER, "gate")
        callers = [c for c in ast.walk(self.gate)
                   if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                   and c.func.attr == DRIVER]
        self.assertTrue(callers, f"the gate defines {DRIVER}() and never calls it")
        for call in callers:
            passed = {a.id for a in call.args if isinstance(a, ast.Name)}
            self.assertIn("STAGES", passed,
                          f"a {DRIVER}() call is given something other than STAGES")
        self.assertIn("stages", {a.arg for a in driver.args.args},
                      f"{DRIVER}() takes no stage list")


class TheToggleIsClicked(unittest.TestCase):
    """Item 2: the setting's checkbox is controlled, so it is clicked, never `check()`ed."""

    def setUp(self) -> None:
        self.browser = _tree(BROWSER)

    def test_no_stage_sets_the_toggle_with_check_or_uncheck(self) -> None:
        """Both directions, and the whole file.

        `uncheck()` is the same fault facing the other way: the off direction is the one the
        failure net uses, and a net that cannot turn the setting off is worse than none.
        """
        for function in [n for n in ast.walk(self.browser) if isinstance(n, ast.FunctionDef)]:
            bad = sorted({c for c in _method_calls(function) if c in ("check", "uncheck")})
            self.assertFalse(bad, f"{function.name}() calls {bad} on a controlled checkbox: "
                                  "clicking it opens the confirmation and the box changes only "
                                  "after it is answered, so Playwright reports it did not change")

    def test_turning_it_on_clicks_the_toggle_itself(self) -> None:
        """The **toggle** is clicked, not merely something.

        A first version asserted only that `turn_on` called `click` somewhere -- and it clicks the
        dialog's *Turn on* button too, so deleting the click on the toggle left this passing while
        the stage no longer touched the setting at all.
        """
        turn_on = _stage_function(self.browser, TURN_ON, "driver")
        # The locals bound from `page.get_by_test_id("yolo-toggle")`.
        toggles = set()
        for node in ast.walk(turn_on):
            if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
                continue
            target = node.targets[0]
            texts = [c.value for c in ast.walk(node.value)
                     if isinstance(c, ast.Constant) and isinstance(c.value, str)]
            if (isinstance(target, ast.Name) and "get_by_test_id" in _method_calls(node.value)
                    and any(TOGGLE in t for t in texts)):
                toggles.add(target.id)
        self.assertTrue(toggles, f"turn_on() never locates the {TOGGLE!r} control")
        clicked = {c.func.value.id for c in ast.walk(turn_on)
                   if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                   and c.func.attr == "click" and isinstance(c.func.value, ast.Name)}
        self.assertTrue(clicked & toggles,
                        f"turn_on() locates {sorted(toggles)} and clicks {sorted(clicked)}: the "
                        "toggle itself is never clicked, so the stage can pass without the "
                        "setting ever being turned on")
        self.assertIn("get_by_role", _method_calls(turn_on),
                      "turn_on() never reaches for the confirmation dialog")


class ThePublishCardIsGivenABuildsTime(unittest.TestCase):
    """Item 3: with the setting off the one card comes at the **first publish**, not before.

    M15 section 3 *A first build, and building without asking* (OpenAgenticFramework#591): in a
    `build_agent` conversation nothing asks until the first publish. So the card the `cards return`
    stage waits for arrives after a whole build, and it has to be given a build's time.
    """

    def setUp(self) -> None:
        self.browser = _tree(BROWSER)
        self.stage = _stage_function(self.browser, AFTER_OFF, "driver")

    def test_it_waits_a_whole_build_for_the_card(self) -> None:
        """The **loop's own condition**, not the function's text.

        A first version of this asserted only that `BUILD_S` appeared somewhere in the function --
        and the name appears in the failure message, so swapping the loop's bound for a shorter one
        and leaving the message alone passed it. A bound is the expression the loop is controlled
        by; that is the only place worth reading.
        """
        loops = [n for n in ast.walk(self.stage) if isinstance(n, ast.While)]
        self.assertTrue(loops, "the stage has no wait loop at all")
        bounds = [_names(loop.test) for loop in loops]
        self.assertTrue(any("BUILD_S" in b for b in bounds),
                        "no loop in the stage is bounded by BUILD_S: the card with the setting "
                        f"off arrives at the first publish, so it has to wait as long as a build "
                        f"(the loop conditions read {[sorted(b) for b in bounds]})")
        for bound in bounds:
            self.assertNotIn(
                "FIRST_LOOK_MS", bound,
                "a wait loop is bounded by FIRST_LOOK_MS, which is how long the builder's pane "
                "may take to appear -- not how long a build takes")
        self.assertNotIn("FIRST_CARD_MS", _names(self.stage),
                         "FIRST_CARD_MS is the bound from before OpenAgenticFramework#591, when a "
                         "card came before anything was made; it now fails every run")

    def test_it_looks_more_than_once_and_reloads(self) -> None:
        """The builder page has been measured not to live-update (live_agent_browser.py's note), so
        a single `appeared()` reads "no card" off a stale page."""
        self.assertTrue([n for n in ast.walk(self.stage) if isinstance(n, (ast.While, ast.For))],
                        "the stage looks for the card once; it must poll until the build is over")
        self.assertIn("reload", _method_calls(self.stage),
                      "the stage never reloads, so it can read 'no card' off a page that never "
                      "updated")

    def test_a_card_that_came_after_the_last_reload_is_seen(self) -> None:
        """The card is drawn only by a reload. One raised inside the bound, after the last reload
        of the loop, was given up on unseen; a build that raises none is still a failure."""
        for raised_s, found in ((599, True), (9_999, False)):
            with self.subTest(raised_s=raised_s):
                site, page, card, drawn = _Site(), mock.MagicMock(), mock.MagicMock(), [False]
                driver = _load_driver(site)
                page.get_by_test_id.side_effect = {"approval-card": card, "yolo-banner": None}.get
                page.reload.side_effect = lambda: drawn.__setitem__(0, site.clock >= raised_s)
                driver.expect = mock.MagicMock()
                driver.appeared = lambda what, ms: what is card and drawn[0]
                if found:
                    self.assertEqual(driver.cards_return(page, {"ui": ""})["banner"], "absent")
                else:
                    with self.assertRaisesRegex(AssertionError, "no approval card"):
                        driver.cards_return(page, {"ui": ""})


def _load(path: pathlib.Path, stubs: dict[str, types.ModuleType]) -> types.ModuleType:
    """A fresh copy of a live file, executed with the modules this gate does not have replaced."""
    spec = importlib.util.spec_from_file_location(f"_yolo_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, stubs), mock.patch.object(sys, "path", list(sys.path)):
        spec.loader.exec_module(module)
    return module


def _stub(name: str, **members: object) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__dict__.update(members)
    return module


class _Site:
    """The settings screen, as `actWithoutAsking.tsx` draws it: the toggle is unchecked **and
    disabled** until the setting has been read, turning it on confirms, turning it off does not.
    Behind it the server. ``stopped`` is raised by the *Turn on* click; ``applied`` is whether the
    server had turned the setting on by then, and ``answered`` whether its answer is ever seen.
    It is also Playwright, the browser, the context and the page, which keep nothing apart here.
    """

    def __init__(self, stopped: type[BaseException] | None = None) -> None:
        self.stopped, self.on, self.read, self.confirming = stopped, False, False, False
        self.applied = self.answered = self.holds = True
        self.clock, self.contexts, self.answer_status = 0.0, [], 200
        self.reads, self.writes, self.status, self.readable = [], [], 200, True
        self.chromium = self.request = self
        self.ok = True
        self.url, self.method, self.value = "/v1/assistant/settings", "GET", self

    # -- the clock
    def monotonic(self) -> float:
        return self.clock

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    # -- the browser, its context and its page
    def __enter__(self) -> "_Site":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def launch(self) -> "_Site":
        return self

    def close(self) -> None:
        pass

    def new_context(self) -> "_Site":
        return self

    def new_page(self) -> "_Site":
        return self

    def set_default_timeout(self, ms: int) -> None:
        pass

    def goto(self, url: str) -> None:
        self.read = self.confirming = False

    def reload(self) -> None:
        self.read = self.confirming = False

    def get_by_test_id(self, name: str) -> "_Toggle":
        assert name == TOGGLE, name
        return _Toggle(self)

    def get_by_role(self, role: str) -> "_Dialog":
        assert role == "dialog", role
        return _Dialog(self)

    # -- the settings read the screen makes, its answer, and a write
    def expect_response(self, matches, timeout: int) -> "_Answer":
        seen = [m for m in ("GET", "PUT") if matches(types.SimpleNamespace(
            url=self.url, ok=m == "GET" or 200 <= self.answer_status < 300,
            status=200 if m == "GET" else self.answer_status,
            request=types.SimpleNamespace(method=m)))]
        assert len(seen) < 2, f"waits for {seen}"
        will = {"GET": self.readable, "PUT": self.answered}
        return _Answer(self, any(will[m] for m in seen))

    def json(self) -> dict:
        self.reads.append(self.on)
        return {"act_without_asking": self.on}

    def all_headers(self) -> dict:
        return {"authorization": "Bearer it"}

    def put(self, url: str, data: dict, headers: dict, timeout: int) -> types.SimpleNamespace:
        assert (url, headers) == (self.url, self.all_headers())
        self.writes.append(data["act_without_asking"])
        if self.status < 300 and self.holds:
            self.on = data["act_without_asking"]
        return types.SimpleNamespace(ok=self.status < 300, status=self.status)


class _Answer:
    """`expect_response`: what is done inside it raises first; then the answer is seen or is not."""

    def __init__(self, site: _Site, seen: bool) -> None:
        self.value, self.seen = site, seen

    def __enter__(self) -> "_Answer":
        return self

    def __exit__(self, kind: object, *_: object) -> None:
        if kind is None and not self.seen:
            raise TimeoutError("no answer was seen")


class _Toggle:
    def __init__(self, site: _Site) -> None:
        self.site, self.first = site, self

    def is_checked(self) -> bool:
        return self.site.read and self.site.on

    def click(self) -> None:
        assert self.site.read, "clicked while disabled"
        if self.site.on:
            self.site.on = False
        else:
            self.site.confirming = True


class _Dialog:
    def __init__(self, site: _Site) -> None:
        self.site, self.first = site, self

    def count(self) -> int:
        return int(self.site.confirming)

    def get_by_role(self, role: str, name: str) -> "_Dialog":
        assert (role, name) == ("button", "Turn on")
        return self

    def click(self) -> None:
        self.site.on = self.site.applied
        if self.site.stopped is not None:
            raise self.site.stopped("the click did not return")
        self.site.confirming = False


class _Expect:
    """Playwright's `expect`, over the two objects above. Only waiting for *enabled* waits for the
    setting to be read, as it does on the screen."""

    set_options = staticmethod(lambda timeout: None)

    def __init__(self, what: object) -> None:
        self.what = what

    def to_be_visible(self, timeout: int = 0) -> None:
        if isinstance(self.what, _Dialog):
            assert self.what.count(), "no dialog"

    def to_be_enabled(self) -> None:
        self.what.site.read = True

    def to_be_checked(self) -> None:
        self.to_be_enabled()
        assert self.what.is_checked(), "not checked"

    def not_to_be_checked(self) -> None:
        assert not self.what.is_checked(), "checked"

    def to_have_count(self, n: int) -> None:
        assert self.what.count() == n


def _load_driver(site: _Site) -> types.ModuleType:
    driver = _load(BROWSER, {
        "playwright": _stub("playwright"),
        "playwright.sync_api": _stub("playwright.sync_api", Page=object, expect=_Expect,
                                     sync_playwright=lambda: site),
        "totp": _stub("totp", from_uri=None)})
    driver.sign_in = lambda page, cfg: None
    driver.time = site
    return driver


class TheSettingIsNeverLeftOn(unittest.TestCase):
    """Item 4: a failed stage must not leave a workspace acting without asking."""

    def setUp(self) -> None:
        self.browser = _tree(BROWSER)
        self.main = _function(self.browser, "main", "driver")

    def test_turning_it_on_records_that_it_is_on(self) -> None:
        """An assignment into `STATE`, read as structure: the word appearing in a comment is not a
        record of anything."""
        turn_on = _stage_function(self.browser, TURN_ON, "driver")
        written = [n for n in ast.walk(turn_on) if isinstance(n, ast.Assign)
                   for t in n.targets
                   if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                   and t.value.id == STATE]
        self.assertTrue(written,
                        f"turn_on() never writes {STATE}, so no exit path can know whether it has "
                        "to put the setting back")

    def test_the_driver_has_a_net_that_never_raises(self) -> None:
        leave_off = _function(self.browser, LEAVE_OFF, "driver")
        handlers = [n for n in ast.walk(leave_off) if isinstance(n, ast.ExceptHandler)]
        self.assertTrue(handlers, f"{LEAVE_OFF}() does not catch its own failures; raising there "
                                  "would replace the stage's real failure with this one")
        raises = [n for n in ast.walk(leave_off) if isinstance(n, ast.Raise)]
        self.assertFalse(raises, f"{LEAVE_OFF}() raises, so it can mask the stage that failed")

    def _left(self, site: "_Site") -> tuple[types.ModuleType, str]:
        """What `leave_off` answers about ``site``, and the driver that answered it."""
        driver = _load_driver(site)
        driver.STATE["left_on"] = True
        with contextlib.redirect_stderr(io.StringIO()) as said:
            answer = driver.leave_off(site, {"ui": ""})
        self.said = said.getvalue()
        return driver, answer

    def test_a_turn_on_never_seen_answered_is_never_reported_off(self) -> None:
        """The click times out, or is interrupted, or returns and no answer is ever seen: anything
        but a 2xx is no answer, since a proxy can send it (a 408, a page of its own). Whether
        the server applied it already, or never does, off reads for as long as anybody looks prove
        nothing about a request still in flight: it is written off, and the run still fails."""
        for how in ({"stopped": TimeoutError}, {"stopped": KeyboardInterrupt},
                    {"stopped": TimeoutError, "applied": False}, {"answered": False},
                    {"answered": False, "applied": False},
                    *({"answer_status": status, "applied": applied}
                      for status in (302, 403, 404, 408, 413, 429, 502, 504)
                      for applied in (True, False))):
            with self.subTest(str(how)):
                site = _Site()
                vars(site).update(how)
                driver = _load_driver(site)
                with self.assertRaises((TimeoutError, KeyboardInterrupt)):
                    driver.turn_on(site, {"ui": ""})
                with contextlib.redirect_stderr(io.StringIO()) as said:
                    answers = [driver.leave_off(site, {"ui": ""}) for _ in range(3)]
                self.assertEqual((site.on, site.writes), (False, [False] * 3))
                for answer in (*answers, said.getvalue()):
                    self.assertIn("MAY STILL ACT WITHOUT ASKING", answer)
                    self.assertIn("by hand", answer)
                self.assertTrue(driver.STATE["left_on"], "the record was cleared unconfirmed")

    def test_a_run_whose_turn_on_was_never_answered_fails(self) -> None:
        """Through `main`, though every read of the setting says off."""
        site = _Site()
        site.answered = site.applied = False
        driver, code, shown = self._main(site)
        self.assertEqual((code, site.on, set(site.reads)), (1, False, {False}))
        self.assertIn("MAY STILL ACT WITHOUT ASKING", shown["setting"])
        self.assertTrue(driver.STATE["left_on"], "the record was cleared unconfirmed")

    def test_a_turn_on_that_was_answered_is_turned_off(self) -> None:
        site = _Site()
        driver = _load_driver(site)
        driver.turn_on(site, {"ui": ""})
        self.assertTrue(site.on, "the fixture did not turn the setting on")
        self.assertEqual(driver.leave_off(site, {"ui": ""}), "turned off")
        self.assertEqual((site.on, driver.STATE["left_on"]), (False, False))

    def test_off_is_written_even_when_it_already_reads_off(self) -> None:
        """The write waits for the row the late request holds, so it comes after it; a read alone
        comes before."""
        site = _Site()
        _, answer = self._left(site)
        self.assertEqual((answer, site.writes), ("was already off", [False]))

    def test_the_page_that_sent_it_is_closed_first(self) -> None:
        """And a page that will not close does not stop the setting being written off."""
        for broken in (False, True):
            with self.subTest(broken=broken):
                site, page = _Site(), mock.Mock()
                page.close.side_effect = RuntimeError("gone") if broken else (
                    lambda: self.assertEqual((site.reads, site.writes), ([], [])))
                site.contexts, site.on = [page], True
                _, answer = self._left(site)
                page.close.assert_called_once_with()
                self.assertEqual((answer, site.on), ("turned off", False))

    def test_what_it_cannot_confirm_it_says_loudly_and_keeps_on_record(self) -> None:
        cases = {"the write does not hold": {"holds": False, "on": True},
                 "the write is refused": {"status": 403},
                 "the setting cannot be read": {"readable": False}}
        for name, how in cases.items():
            with self.subTest(name):
                site = _Site()
                vars(site).update(how)
                driver, answer = self._left(site)
                for text in (answer, self.said):
                    self.assertIn("MAY STILL ACT WITHOUT ASKING", text)
                self.assertTrue(driver.STATE["left_on"], "the record was cleared unconfirmed")

    def test_a_toggle_not_read_yet_is_not_taken_for_off(self) -> None:
        """The box is drawn unchecked, and disabled, until the setting has been read."""
        site = _Site()
        site.on = True
        _, answer = self._left(site)
        self.assertEqual((answer, site.on), ("turned off", False))

    def _main(self, site: "_Site") -> tuple[types.ModuleType, int, dict]:
        """`main`, asked for the one stage: the driver, its exit code and what it printed."""
        driver, out = _load_driver(site), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO('{"ui": "", "stages": ["turn on"]}')), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = driver.main()
        return driver, code, json.loads(out.getvalue())

    def test_a_run_that_could_not_put_it_back_fails(self) -> None:
        """With every stage asked for passed, the answer is still a failure."""
        for status, code in ((200, 0), (403, 1)):
            with self.subTest(status=status):
                site = _Site()
                site.status = status
                _, got, shown = self._main(site)
                self.assertEqual((got, "failed at" in shown), (code, bool(code)))

    def test_both_exit_paths_put_the_setting_back(self) -> None:
        """The handler **and** the `finally`. The handler alone misses an interrupt and a failure
        raised while reporting; the `finally` alone loses the answer from the printed result."""
        tries = [n for n in ast.walk(self.main) if isinstance(n, ast.Try)]
        self.assertTrue(tries, "main() has no try block")
        covered = {"except": False, "finally": False}
        for node in tries:
            if any(_calls_to(handler, LEAVE_OFF) for handler in node.handlers):
                covered["except"] = True
            if _calls_to(ast.Module(body=node.finalbody, type_ignores=[]), LEAVE_OFF):
                covered["finally"] = True
        missing = sorted(k for k, v in covered.items() if not v)
        self.assertFalse(missing, f"main() does not call {LEAVE_OFF}() in its {missing} block(s), "
                                  "so that exit path can leave the setting on")


AGENT, WORKFLOW, RETURNED, OLD = "run_agent", "run_workflow", "run_returned", "run_old"


class _Api:
    """The four reads the gate makes, over the three builds of this run and one left by another.

    Events come 200 a page, as the server pages them.
    """

    def __init__(self) -> None:
        self.actions: list[dict] = []
        self.events: dict[str, list[dict]] = {r: [] for r in (AGENT, WORKFLOW, RETURNED, OLD)}

    def action(self, run: str, operation: str, rule: str | None = None) -> None:
        """One `assistant_change`: open, or answered at creation by ``rule``."""
        action = {"id": f"pact_{len(self.actions)}", "run_id": run, "kind": "assistant_change",
                  "status": "approved" if rule else "open", "confirms": {"operation_id": operation}}
        self.actions.append(action)
        if rule:
            self.event(run, "run.pending_action.approved",
                       {"pending_action_id": action["id"], "approval": rule})

    def event(self, run: str, kind: str, payload: dict) -> None:
        self.events[run].append({"epoch": 1, "seq": len(self.events[run]) + 1, "type": kind,
                                 "payload": payload})

    def ok(self, method: str, path: str) -> dict:
        url = urllib.parse.urlsplit(path)
        query = dict(urllib.parse.parse_qsl(url.query))
        parts = url.path.split("/")[2:]
        if parts == ["assistant", "settings"]:
            return {"act_without_asking": False}
        if parts[:2] == ["assistant", "conversations"]:
            return {"id": parts[2], "run_id": parts[2].replace("asc_", "run_")}
        if parts == ["audit"]:
            return {"items": [{"entry": {"after": {"act_without_asking": on}}}
                              for on in (False, True)]}
        if parts == ["pending-actions"]:
            return {"items": [a for a in self.actions if all(
                a[k] == query[k] for k in ("status", "kind", "run_id") if k in query)]}
        if parts == ["runs"]:
            return {"items": [{"id": run} for run in self.events]}
        assert parts[0] == "runs" and parts[2] == "events", path
        after = int(query.get("after", "1.0").split(".")[1])
        return {"items": [e for e in self.events[parts[1]] if e["seq"] > after][:200]}


class EvidenceIsThisRunsOwn(unittest.TestCase):
    """Item 5: the gate's test is executed against an install that also holds an older build."""

    def setUp(self) -> None:
        self.api = _Api()

    def _builds(self, agent: str = "act_without_asking",
                workflow: str = "act_without_asking", returned: str = "publishAgent") -> None:
        for run, rule, operation in ((AGENT, agent, "publishAgent"),
                                     (WORKFLOW, workflow, "publishWorkflow")):
            self.api.action(run, operation, rule)
        self.api.action(RETURNED, returned)

    def _gate(self) -> None:
        gate = _load(GATE, {"test_phase3_agents_live": _stub(
            "test_phase3_agents_live", LIVE=True, PLAYWRIGHT_IMAGE="", ROOT=ROOT,
            AgentsLive=unittest.TestCase)})
        case = gate.ActWithoutAskingLive("test_a_person_builds_and_publishes_with_no_card_then_"
                                         "cards_return")
        case._provider = lambda: ("prov", "model")
        case._ok = self.api.ok
        case._call = lambda method, path: (200, self.api.ok(method, path))
        case._yolo_browser = lambda stages: {
            "turn on": {}, "banner on home": {}, "turn off": {},
            "build an agent unasked": {"cards": 0, "builder url": "http://x/agents/build/asc_agent"},
            "build a workflow unasked": {"cards": 0,
                                         "builder url": "http://x/workflows/build/asc_workflow"},
            "cards return": {"cards": 1, "builder url": "http://x/agents/build/asc_returned"}}
        with contextlib.redirect_stdout(io.StringIO()):
            getattr(case, case._testMethodName)()

    def test_three_right_builds_pass(self) -> None:
        self._builds()
        self._gate()

    def test_an_older_open_publish_is_not_the_card_that_returned(self) -> None:
        self._builds(returned="startAgentTestRun")
        self.api.action(OLD, "publishAgent")
        with self.assertRaisesRegex(AssertionError, "the card that came back is not"):
            self._gate()

    def test_an_older_open_card_does_not_fail_the_one_that_returned(self) -> None:
        self._builds()
        self.api.action(OLD, "startAgentTestRun")
        self._gate()

    def test_an_answered_publish_is_not_the_card_that_returned(self) -> None:
        """A card on the builder is not the claim: the claim is that **the publish** waits on a
        person again. (First written in the browser as "the agent's page does not say it is
        published", read on the **builder** page, where that sentence never appears.)"""
        self._builds(returned="startAgentTestRun")
        self.api.action(RETURNED, "publishAgent", "first_build")
        with self.assertRaisesRegex(AssertionError, "the card that came back is not"):
            self._gate()

    def test_a_card_of_another_kind_is_not_the_card_that_returned(self) -> None:
        self._builds()
        self.api.actions[-1]["kind"] = "tool_approval"
        with self.assertRaisesRegex(AssertionError, "the card that came back is not"):
            self._gate()

    def test_an_older_approval_does_not_answer_for_these_builds(self) -> None:
        self._builds(agent="first_build", workflow="build_without_asking")
        self.api.action(OLD, "publishAgent", "act_without_asking")
        self.api.action(OLD, "publishWorkflow", "act_without_asking")
        with self.assertRaisesRegex(AssertionError, "publishAgent was not answered by"):
            self._gate()

    def test_one_build_does_not_answer_for_the_other(self) -> None:
        self._builds(workflow="first_build")
        with self.assertRaisesRegex(AssertionError, "publishWorkflow was not answered by"):
            self._gate()

    def test_a_test_run_does_not_answer_for_the_publish(self) -> None:
        self._builds(agent="build_without_asking")
        self.api.action(AGENT, "startAgentTestRun", "act_without_asking")
        with self.assertRaisesRegex(AssertionError, "publishAgent was not answered by"):
            self._gate()

    def test_every_answered_action_is_the_settings(self) -> None:
        """Each publish is answered by the setting; another action of either build is not. The
        publish alone was read, so the setting could be ignored for every test run."""
        others = {"a first build's": "first_build", "the per-build switch's": "build_without_asking",
                  "a person's": None}
        for run, operation in ((AGENT, "startAgentTestRun"), (WORKFLOW, "startWorkflowTestRun")):
            for whose, rule in others.items():
                with self.subTest(f"{operation}, {whose}"):
                    self.api = _Api()
                    self.api.action(run, operation, rule or "person")
                    if rule is None:
                        del self.api.events[run][-1]["payload"]["approval"]
                    self._builds()
                    with self.assertRaisesRegex(AssertionError, "did not answer every action"):
                        self._gate()

    def test_a_rejected_or_expired_action_is_not_the_settings(self) -> None:
        for verb in ("rejected", "expired"):
            with self.subTest(verb):
                self.api = _Api()
                self._builds()
                self.api.event(AGENT, f"run.pending_action.{verb}", {"pending_action_id": "pact_x"})
                with self.assertRaisesRegex(AssertionError, "did not answer every action"):
                    self._gate()

    def test_test_runs_the_setting_answered_pass(self) -> None:
        self.api.action(AGENT, "startAgentTestRun", "act_without_asking")
        self.api.action(WORKFLOW, "startWorkflowTestRun", "act_without_asking")
        self._builds()
        self._gate()

    def test_a_publish_past_the_first_page_of_events_is_read(self) -> None:
        for _ in range(450):
            self.api.event(AGENT, "run.tool_call", {})
        self._builds()
        self._gate()


if __name__ == "__main__":
    unittest.main()
