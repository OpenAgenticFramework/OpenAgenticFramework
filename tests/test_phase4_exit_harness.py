# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The phase 4 exit harness against the platform it now runs on (OpenAgenticFramework#794, #795).

Two harness defects stopped exit lines 1 and 3 on v2026.12.2 without the product being at fault:

* #794: the live browser gate's ``build`` used the workflow page's steps outline, which oaf-ui#170
  moved behind a "Show steps as a list" button, and its Publish, which since #628 / oaf-ui#158 is
  refused for a draft with no passing test until a person gives a reason ("Why publish without a
  passing test?" then "Publish anyway"), and which since #643 sits with the page's actions rather
  than under the Tests panel.
* #795: the assistant exit test told the assistant not to run a test of its own -- a workaround for
  oaf-api#594, now closed -- while the platform publishes only after a passing test.

The browser half runs ``build`` against a fake page that refuses what oaf-ui at the pinned release
refuses: the outline's region does not exist until the button is pressed, the reason field does not
exist until a publish was refused, and Publish anyway needs a reason. The accessible names are the
UI's own (en.json ``canvas.outline.show_list``, ``workflows.tests.override_reason_gate``,
``workflows.tests.publish_anyway``; ``data-testid="publish-with-tests"`` in TestsPanel.tsx).
Playwright is not imported: the module is loaded with stand-ins for it and for ``totp``.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BROWSER = ROOT / "tests" / "integration" / "live_workflow_browser.py"
WORKFLOW_EXIT = ROOT / "tests" / "exit" / "assistant" / "run_assistant_workflow_exit.py"

SHOW_LIST = "Show steps as a list"
REASON = "Why publish without a passing test?"
PUBLISH_ANYWAY = "Publish anyway"
# The page's own value, written out here on purpose: read from the module under test, it would agree
# with any misspelling of ``PUBLISH_TEST_ID``.
PUBLISH_PANEL = "publish-with-tests"
PUBLISHED_NOTICE = "This workflow is published"


class Refused(AssertionError):
    """What a Playwright timeout means here: the page has no such element right now."""


class FakePage:
    """oaf-ui's workflow page, reduced to the three states the gate's build depends on."""

    def __init__(self, workflow_name: str) -> None:
        self.url = "http://ui.test/workflows/wfl_1"
        self.outline = f"Outline of {workflow_name}"
        self.outline_open = False
        self.refused_once = False
        self.reason = ""
        self.published = False
        self.shows = 0
        self.publishes = 0

    def __getattr__(self, name: str):
        if name.startswith("get_by_") or name == "locator":
            return getattr(Loc(self, ()), name)
        raise AttributeError(name)

    def goto(self, url: str) -> None:
        self.url = url


class Loc:
    def __init__(self, page: FakePage, path: tuple) -> None:
        self.page, self.path = page, path

    def _child(self, *seg) -> "Loc":
        return Loc(self.page, self.path + (seg,))

    def get_by_role(self, role, name=None, **_):
        return self._child("role", role, name)

    def get_by_label(self, label, **_):
        return self._child("label", label)

    def get_by_test_id(self, tid):
        return self._child("testid", tid)

    def get_by_text(self, text, **_):
        return self._child("text", text)

    def locator(self, sel):
        return self._child("css", sel)

    @property
    def first(self):
        return self

    def _has(self, *seg) -> bool:
        return any(s[: len(seg)] == seg for s in self.path)

    def _last(self, *seg) -> bool:
        return bool(self.path) and self.path[-1][: len(seg)] == seg

    def _reachable(self) -> None:
        p = self.page
        if self._has("role", "region", p.outline) and not p.outline_open:
            raise Refused(f"no region {p.outline!r}: the outline is behind {SHOW_LIST!r} (oaf-ui#170)")
        if self._last("role", "button", "Publish") and self._has("testid", "workflow-tests"):
            raise Refused("no Publish in the Tests panel: it sits with the page's actions (#643)")
        publishing = self._last("role", "button", "Publish") or self._last("label", REASON) or self._last(
            "role", "button", PUBLISH_ANYWAY)
        if publishing and not self._has("testid", PUBLISH_PANEL):
            raise Refused(f"no publish control outside data-testid={PUBLISH_PANEL!r} (TestsPanel.tsx)")
        if (self._last("label", REASON) or self._last("role", "button", PUBLISH_ANYWAY)) and not p.refused_once:
            raise Refused(f"no {REASON!r} form: Publish was not refused yet")
        if self._last("text", PUBLISHED_NOTICE) and not p.published:
            raise Refused("the workflow is not published")

    def click(self) -> None:
        self._reachable()
        p = self.page
        if self._last("role", "button", SHOW_LIST):
            p.shows += 1
            p.outline_open = not p.outline_open
        elif self._last("role", "button", "Publish"):
            # A fresh draft has no test of its own, so the API answers workflow.test_not_passed.
            p.publishes += 1
            p.refused_once = True
        elif self._last("role", "button", PUBLISH_ANYWAY):
            if not p.reason.strip():
                raise Refused("Publish anyway without a reason: 'Give a reason to publish anyway.'")
            p.published = True

    def fill(self, value: str) -> None:
        self._reachable()
        if self._last("label", REASON):
            self.page.reason = value

    def select_option(self, **_) -> None:
        self._reachable()

    def wait_for(self, **_) -> None:
        self._reachable()


class FakeExpect:
    def __init__(self, loc) -> None:
        self.loc = loc

    def __getattr__(self, name: str):
        def check(*_a, **_k) -> None:
            if isinstance(self.loc, Loc):
                self.loc._reachable()
        return check


def load_browser():
    fake_expect = lambda loc: FakeExpect(loc)  # noqa: E731
    fake_expect.set_options = lambda **_: None
    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.Page, sync_api.expect, sync_api.sync_playwright = object, fake_expect, None
    totp = types.ModuleType("totp")
    totp.from_uri = None
    stand_ins = {"playwright": types.ModuleType("playwright"), "playwright.sync_api": sync_api, "totp": totp}
    with mock.patch.dict(sys.modules, stand_ins), mock.patch.object(sys, "path", list(sys.path)):
        spec = importlib.util.spec_from_file_location("live_workflow_browser_for_test", BROWSER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


CFG = {"ui": "http://ui.test", "workflow_name": "Gate workflow abc123", "agent_id": "agt_1",
       "approval_subject": "Approve?", "task": "Say the marker"}


class BrowserBuildTest(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load_browser()
        self.page = FakePage(CFG["workflow_name"])

    def test_build_opens_the_outline_and_publishes_through_the_test_gate(self) -> None:
        shown = self.mod.build(self.page, CFG)
        self.assertEqual(self.page.shows, 1, "the outline is opened once, before its connect forms")
        self.assertTrue(self.page.outline_open)
        self.assertEqual(self.page.publishes, 1)
        self.assertTrue(self.page.published, "build returned without publishing")
        self.assertTrue(self.page.reason.strip(), "Publish anyway was pressed with no reason")
        self.assertEqual(shown["nodes"], ["webhook", "published", "approval", "respond_webhook"])

    def test_the_fake_refuses_the_old_build(self) -> None:
        """Negative control: the fake is strict enough to have failed the build of v2026.12.2.

        That build pressed nothing before the outline; with the outline already open the fake
        lets it reach the publish, where it must still be refused."""
        page = FakePage(CFG["workflow_name"])
        with self.assertRaises(Refused):
            Loc(page, (("role", "region", page.outline),)).get_by_label("To input").select_option()
        page.outline_open = True
        with self.assertRaises(Refused):
            Loc(page, (("testid", "workflow-tests"),)).get_by_role("button", name="Publish").click()
        with self.assertRaises(Refused):
            FakeExpect(page.get_by_text(PUBLISHED_NOTICE)).to_be_visible()

    def test_a_misspelled_publish_test_id_fails(self) -> None:
        misspelled = mock.patch.object(self.mod, "PUBLISH_TEST_ID", "publish-with-test")
        with misspelled, self.assertRaises(Refused):
            self.mod.build(self.page, CFG)


# What the assistant may be told about testing and publishing, clause by clause. Anything else that
# mentions either is refused, however it is worded, so a new sentence is read by a person and added
# here. A list of forbidden words cannot do that: it misses the next rewording.
TEST_THEN_PUBLISH = frozenset({
    "build it, check every expression, test it, and publish it once its test passes",
    "Check every expression, then build it, test it and publish it",
})
REVIEWED = TEST_THEN_PUBLISH | {
    "Details, so the tests can find the steps",
    "A test's input is that same body",
    "Yes, go ahead",
    "Yes, the publish is approved",
    "publish it now, using the approval I gave",
}
ABOUT_A_TEST = re.compile(r"test|trial|dry.?run|publish", re.I)


def clauses(text: str) -> list[str]:
    parts = re.split(r"[.;:!?](?=\s|$)", " ".join(text.split()))
    return [p.strip() for p in parts if p.strip()]


def unreviewed(text: str) -> list[str]:
    """The clauses about testing or publishing that nobody has reviewed."""
    return [c for c in clauses(text) if ABOUT_A_TEST.search(c) and c not in REVIEWED]


def asks_to_test_then_publish(text: str) -> bool:
    return any(c in TEST_THEN_PUBLISH for c in clauses(text))


def load_workflow_exit():
    spec = importlib.util.spec_from_file_location("assistant_workflow_exit_for_harness", WORKFLOW_EXIT)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", list(sys.path)):
        spec.loader.exec_module(module)
    return module


class AssistantMayTestTest(unittest.TestCase):
    """#795: publishing needs a passing test, so nothing the assistant is told may forbid one."""

    def setUp(self) -> None:
        self.mod = load_workflow_exit()
        self.descriptions = sorted(self.mod.DESCRIPTIONS.glob("*.md"))

    def test_the_three_descriptions_are_read(self) -> None:
        self.assertEqual(len(self.descriptions), 3, self.descriptions)

    def test_the_go_ahead_asks_for_a_test_before_the_publish(self) -> None:
        # These two are short enough to review whole, whatever each clause is about.
        for text in (self.mod.GO_AHEAD, self.mod.GO_AHEAD_PUBLISH):
            self.assertEqual([c for c in clauses(text) if c not in REVIEWED], [])
        self.assertTrue(asks_to_test_then_publish(self.mod.GO_AHEAD), self.mod.GO_AHEAD)

    def test_every_way_of_forbidding_a_test_is_refused(self) -> None:
        for said in ("No test run of your own.",
                     "Skip the test run.",
                     "Do not run a test of your own; publish it when its expressions check.",
                     "Don't test it, just publish it.",
                     "Never test it.",
                     "Publish it without a test.",
                     "Leave the testing to us.",
                     "Testing is not needed: publish it straight away.",
                     "A trial run is unnecessary.",
                     "Build it, check every expression, and publish it."):
            with self.subTest(said=said):
                self.assertTrue(unreviewed(f"{self.mod.GO_AHEAD} {said}"))
                self.assertFalse(asks_to_test_then_publish(said))

    def test_no_description_forbids_a_test_run(self) -> None:
        for path in self.descriptions:
            spec, body = self.mod.load(path)
            texts = [body, *(a["text"] for a in spec.get("answers", []))]
            for text in texts:
                with self.subTest(path=path.name):
                    self.assertEqual(unreviewed(text), [])
            with self.subTest(path=path.name):
                self.assertTrue(asks_to_test_then_publish(body), body)


#: oaf-orchestrator ``interpreter/store.py`` ``ITEM_LIST_ENTRIES`` (OpenAgenticFramework#768): only a
#: run entering at one of these splits an input ``{"items": [...]}`` into several items. Any other
#: entry -- a webhook, a schedule, a watcher, an email -- takes the input as ONE item, so a wrapped
#: input there is one item whose only field is ``items``.
ITEM_LIST_ENTRIES = {"api", "manual", "workflow"}


def entry_items(run_input: dict, entry: str) -> list[dict]:
    """The items the entry node hands on, by the rule of oaf-orchestrator ``input_items``."""
    items = run_input.get("items")
    if entry in ITEM_LIST_ENTRIES and isinstance(items, list) and all(isinstance(i, dict) for i in items):
        return [dict(i) for i in items]
    return [dict(run_input)]


class InputsMatchTheEntryTest(unittest.TestCase):
    """#801: since #768 the sample tests fed ``{"items": [...]}`` to webhook and schedule entries,
    which take it as one item, and Daily digest's answer said a schedule trigger hands in the
    articles, which a schedule (its item is ``{"slot"}``) has never done."""

    def setUp(self) -> None:
        self.mod = load_workflow_exit()
        self.specs = {p.name: self.mod.load(p)[0] for p in sorted(self.mod.DESCRIPTIONS.glob("*.md"))}

    def test_no_test_hands_its_entry_a_wrapper_as_the_item(self) -> None:
        # What the entry node actually emits, per item: a wrapper that did not split shows up as an
        # item whose only field is ``items``.
        for name, spec in self.specs.items():
            for t in spec["tests"]:
                with self.subTest(description=name, test=t["name"]):
                    got = entry_items(t["input"], spec["trigger"])
                    self.assertTrue(got)
                    for item in got:
                        self.assertNotEqual(set(item), {"items"}, (spec["trigger"], t["input"]))

    def test_a_test_of_several_items_enters_where_items_split(self) -> None:
        batches = 0
        for name, spec in self.specs.items():
            for t in spec["tests"]:
                if len((t["input"].get("items") or [])) > 1:
                    batches += 1
                    with self.subTest(description=name, test=t["name"]):
                        self.assertIn(spec["trigger"], ITEM_LIST_ENTRIES)
                        self.assertGreater(len(entry_items(t["input"], spec["trigger"])), 1)
        self.assertGreater(batches, 0, "Daily digest's ranking needs a batch of articles")

    def test_no_answer_says_a_schedule_or_webhook_hands_in_several_items(self) -> None:
        # The answer that misled the 4 Dec run, whole: a schedule run carries one item, its slot.
        said = re.compile(r"\b(?:schedule|webhook)\b[^.]*\bhands?\b[^.]*\bas items\b", re.I)
        for name, spec in self.specs.items():
            for a in spec["answers"]:
                with self.subTest(description=name, answer=a["text"][:40]):
                    self.assertIsNone(said.search(a["text"]), a["text"])


class FakeTriggerApi:
    """The calls ``fire_triggers`` makes, answered for one published version with the given trigger
    nodes and their M11 triggers; every run it starts succeeds. Records the manual start's body."""

    def __init__(self, nodes: list[dict], triggers: list[dict]) -> None:
        self.nodes, self.triggers = nodes, triggers
        self.started: list[object] = []
        self.url = "http://api.test"

    def ok(self, method, path, body=None, expect=(200,), headers=None):
        path = path.split("?")[0]
        if method == "GET" and path == "/v1/workflows/w1":
            return {"published_version": 1}
        if method == "GET" and path == "/v1/workflows/w1/versions/1":
            return {"frozen": {"nodes": self.nodes}}
        if method == "GET" and path == "/v1/triggers":
            return {"items": self.triggers}
        if method == "POST" and path == "/v1/runs":
            self.started.append(body["input"])
            return {"id": "run-manual"}
        if method == "POST" and path.endswith("/test"):
            return {"run_id": "run-test"}
        raise AssertionError(f"unexpected {method} {path}")

    def call(self, method, path, body=None, headers=None):
        return 200, {"status": "succeeded"}


class FireTriggersInputTest(unittest.TestCase):
    """#801: the webhook gets the test's input as its body, unchanged, and the manual start gets the
    same input; an API entry needs no M11 trigger of its own."""

    def setUp(self) -> None:
        self.mod = load_workflow_exit()

    def test_the_webhook_body_and_the_manual_start_are_the_test_input(self) -> None:
        body = {"name": "  Ana ", "email": " Ana@Example.COM ", "message": "Hi"}
        spec = {"name": "Form intake", "trigger": "webhook", "tests": [{"name": "t", "input": body}]}
        api = FakeTriggerApi([{"id": "start", "kind": "trigger.webhook"}],
                             [{"id": "tr1", "kind": "webhook", "enabled": True,
                               "target": {"kind": "workflow", "id": "w1", "version": 1}}])
        sent = []
        with mock.patch.object(self.mod, "_fire_webhook",
                               side_effect=lambda _api, _t, item: sent.append(item) or (202, "run-hook")):
            self.mod.fire_triggers(api, "w1", spec, 5)
        self.assertEqual(sent, [body])
        self.assertEqual(api.started, [body])

    def test_an_api_entry_starts_with_the_batch_and_needs_no_m11_trigger(self) -> None:
        batch = {"items": [{"title": "A", "score": 3}, {"title": "B", "score": 9}]}
        spec = {"name": "Daily digest", "trigger": "api", "tests": [{"name": "t", "input": batch}]}
        api = FakeTriggerApi([{"id": "start", "kind": "trigger.api"}], [])
        self.mod.fire_triggers(api, "w1", spec, 5)
        self.assertEqual(api.started, [batch])

    def test_an_api_entry_built_as_a_schedule_fails(self) -> None:
        spec = {"name": "Daily digest", "trigger": "api",
                "tests": [{"name": "t", "input": {"items": [{"title": "A", "score": 3}]}}]}
        api = FakeTriggerApi([{"id": "start", "kind": "trigger.schedule"}],
                             [{"id": "tr1", "kind": "schedule", "enabled": True,
                               "target": {"kind": "workflow", "id": "w1", "version": 1}}])
        with self.assertRaises(self.mod.Fail):
            self.mod.fire_triggers(api, "w1", spec, 5)
        self.assertEqual(api.started, [])


class EachDescriptionAsksForAnExpressionTest(unittest.TestCase):
    """#801: the line fails a graph with no expression at all ("every expression checks" would prove
    nothing), and a graph of code steps is a valid build the platform publishes. On the 4 Dec re-run
    Daily digest was built as trigger.api plus two data.code steps and failed only on that. So each
    description asks, by kind, for at least one step whose settings hold an expression."""

    def test_each_description_names_an_expression_kind(self) -> None:
        mod = load_workflow_exit()
        kinds = sorted(k for k, slots in mod.SLOTS.items() if slots)
        for path in sorted(mod.DESCRIPTIONS.glob("*.md")):
            _, body = mod.load(path)
            named = [k for k in kinds if re.search(rf"`{re.escape(k)}`", body)]
            with self.subTest(description=path.name):
                self.assertTrue(named, f"{path.name} names none of {kinds}")


if __name__ == "__main__":
    unittest.main()
