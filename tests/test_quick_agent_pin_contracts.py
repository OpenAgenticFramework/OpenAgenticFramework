# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The quick-agent engine pin and parent-version read (glue#360, ruling P4S-39). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and amendment lists; it does not notice a model
field a ruling promised and no contract declares, a publish step that still validates against an
unpinned engine, or a run scope widened in one contract and not in the other. oaf-kernel#230 builds
the `FrozenWorkflow` model and the quick-agent run's scope from these two contracts, so each value is
asserted here against the real contracts directory, with a floor on how much text was read so an
unparsed section fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
RULINGS = ROOT / "docs" / "architecture" / "rulings.md"

RULING = "P4S-39"
PIN_FIELD = "quick_agent_engines"
SECTION_7_NAMES = (
    "test_quick_agent_run_reads_its_own_version_and_pinned_engine",
    "test_quick_agent_run_refused_other_versions",
    "test_publish_reuses_the_tested_quick_agent_engine",
)
MIN_SECTION_CHARS = 2000  # a section this short was not parsed; M08's shortest here is section 7


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def section(text: str, number: int) -> str:
    """The text of `## <number>. …`, up to the next `## ` heading."""
    m = re.search(rf"^## {number}\. ", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^## ", rest, re.M)
    return rest[: end.start()] if end else rest


def class_body(text: str, name: str) -> str:
    """One pydantic model's lines inside a fenced block: `class <name>(...)` to the next class or fence."""
    m = re.search(rf"^class {name}\(", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^(class |```)", rest, re.M)
    return rest[: end.start()] if end else rest


class QuickAgentEnginePin(unittest.TestCase):
    """M08 section 2: the pin is a field of the frozen version, and a plain string per node."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m08 = contract("M08")
        cls.m08_s2 = section(cls.m08, 2)
        cls.m08_s3 = section(cls.m08, 3)
        cls.m08_s7 = section(cls.m08, 7)
        cls.m01 = contract("M01")
        cls.rulings = RULINGS.read_text()

    def test_sections_were_read(self) -> None:
        for name, text in (("M08 2", self.m08_s2), ("M08 3", self.m08_s3), ("M08 7", self.m08_s7)):
            self.assertGreater(len(text), MIN_SECTION_CHARS, f"{name} not parsed")

    def test_frozen_workflow_pins_each_quick_agents_engine_version(self) -> None:
        body = class_body(self.m08_s2, "FrozenWorkflow")
        self.assertGreater(len(body), 400, "FrozenWorkflow not parsed")
        (line,) = [ln for ln in body.splitlines() if ln.strip().startswith(f"{PIN_FIELD}:")]
        self.assertIn("dict[str, str]", line, "the pin is a node id to a plain version string")
        self.assertIn(RULING, line)

    def test_the_pin_is_not_a_second_shape_elsewhere(self) -> None:
        """One shape only: no other contract declares the field with a different type."""
        for f in sorted(CONTRACTS.glob("M[0-9][0-9]-*.md")):
            for line in f.read_text().splitlines():
                if line.strip().startswith(f"{PIN_FIELD}:"):
                    self.assertIn("dict[str, str]", line, f"{f.name}: {line.strip()}")

    def test_publish_validates_settings_against_the_pinned_engine_version(self) -> None:
        (step,) = [
            ln
            for ln in self.m08_s3.splitlines()
            if ln.startswith("6. ") and "validate_settings" in ln
        ]
        self.assertIn(PIN_FIELD, step, "publish step 6 does not fill the pin")
        self.assertIn(RULING, step)
        # The pin has to govern the check, not merely be written beside it: what follows
        # `validate_settings` is where the step says which descriptor it ran against.
        after = step.split("validate_settings", 1)[1].split(" — ")[0]
        self.assertRegex(
            after,
            r"that pinned|that version|the pinned version",
            "validate_settings is still checked against an unpinned engine",
        )

    def test_a_test_snapshot_pins_the_engine_too(self) -> None:
        """Prose, not the model's comment: the snapshot must be said to fill the pin as publish does."""
        prose = [
            para
            for para in self.m08_s2.split("\n\n")
            if PIN_FIELD in para and not para.lstrip().startswith(("class ", "#", "```"))
        ]
        self.assertTrue(prose, "no prose paragraph mentions the pin")
        self.assertTrue(
            any(re.search(r"test snapshot[^.]{0,60}\b(?:fills|pins)\b", para) for para in prose),
            "section 2 does not say a test snapshot fills the pin too",
        )

    def test_publish_reuses_the_tested_snapshots_engine(self) -> None:
        """Publish of the same draft revision copies the latest test snapshot's pin, not a fresh newest."""
        (step,) = [
            ln
            for ln in self.m08_s3.splitlines()
            if ln.startswith("6. ") and "validate_settings" in ln
        ]
        self.assertRegex(step, r"test snapshot of the same draft revision", "publish step 6 ignores the tested pin")
        prose = " ".join(p for p in self.m08_s2.split("\n\n") if PIN_FIELD in p).replace("\n", " ")
        self.assertRegex(prose, r"publish \*\*reuses\*\* it", "section 2 does not say publish reuses the tested pin")

    def test_section_7_names_both_quick_agent_tests(self) -> None:
        for name in SECTION_7_NAMES:
            self.assertIn(name, self.m08_s7, f"M08 section 7 does not name {name}")


class QuickAgentParentVersionRead(unittest.TestCase):
    """M08 and M01: the run reads its own parent version through `pinned_child`, and nothing else."""

    @classmethod
    def setUpClass(cls) -> None:
        # The run-credential rule sits beside M08's callers table, in section 2.
        cls.m08_s2 = section(contract("M08"), 2)
        cls.m01 = contract("M01")

    def quick_agent_scope_paragraphs(self, text: str) -> list[str]:
        return [
            para
            for para in text.split("\n\n")
            if "quick_agent" in para and "pinned_child" in para
        ]

    def test_m08_names_the_parent_version_as_the_runs_version_ref(self) -> None:
        paras = self.quick_agent_scope_paragraphs(self.m08_s2)
        self.assertTrue(paras, "M08 section 2 does not place the quick-agent run in pinned_child")
        self.assertTrue(
            any("version_ref" in p and "get_frozen" in p for p in paras),
            "M08 does not say the run's version_ref is its parent workflow version",
        )

    def test_m08_refuses_any_other_version_without_leaking_existence(self) -> None:
        (para,) = [p for p in self.quick_agent_scope_paragraphs(self.m08_s2) if "version_ref" in p]
        self.assertIn("workflow.version_not_found", para)
        self.assertRegex(
            para,
            r"unknown|does not (?:exist|say)|leak",
            "a refused other version must answer as an unknown one does",
        )

    def test_quick_agent_run_does_not_inherit_parent_child_refs(self) -> None:
        """The run's scope is its parent version only: the parent's sub-workflow pins stay refused."""
        for name, text in (("M08", self.m08_s2), ("M01", self.m01)):
            (para,) = [p for p in self.quick_agent_scope_paragraphs(text) if "get_frozen" in p and "exactly that version" in p]
            flat = para.replace("\n", " ")
            self.assertRegex(flat, r"does \**not\** inherit|does not inherit", f"{name}: child_refs inheritance not ruled out")
            self.assertNotIn("beside the `child_refs`", flat, f"{name}: still admits the parent's child_refs")
            self.assertNotIn("as well as the `child_refs`", flat, f"{name}: still admits the parent's child_refs")
            self.assertIn("get_test_snapshot", flat, f"{name}: a test run's quick-agent child has no read path")

    def test_m01_admits_exactly_that_version_for_a_quick_agent_run(self) -> None:
        paras = self.quick_agent_scope_paragraphs(self.m01)
        self.assertTrue(paras, "M01 does not mention the quick-agent run under pinned_child")
        (para,) = [p for p in paras if "get_frozen" in p]
        self.assertIn("version_ref", para)
        self.assertIn(RULING, para)
        # One sentence has to carry the whole rule: which scope admits which call, on which version.
        sentences = re.split(r"(?<=[.;])\s", para.replace("\n", " "))
        admitting = [
            s
            for s in sentences
            if "pinned_child" in s and "get_frozen" in s and "exactly that version" in s
        ]
        self.assertTrue(
            admitting,
            "M01 does not say pinned_child admits get_frozen of exactly that version",
        )


class QuickAgentRulingWritten(unittest.TestCase):
    """The ruling exists, names where it is written, and both contracts cite it."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.rulings = RULINGS.read_text()

    def test_ruling_row_exists_and_names_both_contracts(self) -> None:
        (row,) = [ln for ln in self.rulings.splitlines() if ln.startswith(f"| {RULING} |")]
        cells = [c.strip() for c in row.strip("|").split(" | ")]
        self.assertEqual(len(cells), 4, f"the row needs ID, where, ruling, cost: {row}")
        where, ruling, cost = cells[1], cells[2], cells[3]
        self.assertIn("M08", where)
        self.assertIn("M01", where)
        self.assertIn(PIN_FIELD, ruling)
        self.assertIn("version_ref", ruling)
        self.assertTrue(cost, "the cost-if-wrong cell is empty")

    def test_both_contracts_cite_the_ruling(self) -> None:
        for prefix in ("M08", "M01"):
            self.assertIn(RULING, contract(prefix), f"{prefix} does not cite {RULING}")


if __name__ == "__main__":
    unittest.main()
