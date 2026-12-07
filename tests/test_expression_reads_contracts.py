# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The assistant's expression reads (OpenAgenticFramework#367). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` check 10 reads every Secondary reads row for its shape: a read, bound, admitted
on-behalf-of. It does not notice that a row the assistant needs is missing, that a binding's
definition does not cover the form of the read the operation actually makes, or that the internal
call the operation reaches still refuses the credential. Each of those is what kept
`workflows.check_expression` refused for the assistant's run (oaf-api#525), so each is asserted here
against the real contracts directory, with a floor on how much text was read so an unparsed section
fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"

ISSUE = "glue#367"
EXPRESSION_OPS = ("previewExpression", "checkExpression")
M01_SECTION_7_NAMES = (
    "test_assistant_expression_reads_admitted_only_on_a_run_workflow_source",
    "test_assistant_check_expression_against_a_supplied_shape_reads_no_row",
    "test_assistant_run_workflows_read_with_missing_target_refused",
    "test_assistant_expression_read_with_unresolved_source_refused",
)
M09_SECTION_7_NAMES = (
    "test_get_step_items_admits_on_behalf_of_run_only_serving_preview_on_a_bound_run",
    "test_get_step_items_refuses_on_behalf_of_run_outside_preview_or_on_an_unbound_run",
)
MIN_SECTION_CHARS = 1500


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


def secondary_rows(text: str) -> dict[str, list[str]]:
    """Operation -> cells of the one table under `### Secondary reads`."""
    m = re.search(r"(?ms)^### Secondary reads\b.*?(?=^## |^### |\Z)", text)
    rows = {}
    for line in (m.group(0) if m else "").splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        for op in re.findall(r"`(\w+)`", cells[0]):
            rows[op] = cells
    return rows


def bound_to_comment(m01: str, binding: str) -> str:
    """The comment lines under `bound_to` that define one binding, up to the next binding."""
    m = re.search(r"^class OperationReads\(.*?^class ", m01, re.M | re.S)
    body = m.group(0) if m else ""
    m = re.search(rf"^    # {binding}\b.*?(?=^    # [a-z_]+  |^\S|\Z)", body, re.M | re.S)
    return m.group(0) if m else ""


class M15NamesTheExpressionReads(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m15 = contract("M15")
        cls.rows = secondary_rows(cls.m15)

    def test_the_table_was_read(self) -> None:
        self.assertIn("getWorkflow", self.rows, "M15's Secondary reads table not parsed")

    def test_each_expression_operation_has_a_row_bound_to_run_workflows(self) -> None:
        for op in EXPRESSION_OPS:
            with self.subTest(op=op):
                self.assertIn(op, self.rows, f"M15 names no secondary read for {op}")
                cells = self.rows[op]
                self.assertEqual(re.findall(r"`([\w.]+)`", cells[1]), ["workflow.read"])
                self.assertEqual(re.findall(r"`(\w+)`", cells[2]), ["run_workflows"],
                                 "bound like getWorkflow: the workflow the run built or was asked to change")

    def test_the_check_row_says_a_supplied_shape_reaches_no_row(self) -> None:
        reason = self.rows.get("checkExpression", ["", "", "", ""])[3]
        self.assertIn("scope_shape", reason)
        self.assertIn("no tenant row", reason)

    def test_the_preview_row_says_who_admits_the_run_read(self) -> None:
        reason = self.rows.get("previewExpression", ["", "", "", ""])[3]
        self.assertIn("get_step_items", reason, "the run-item half's M9 read is named, and who admits it")

    def test_the_section_cites_the_issue(self) -> None:
        m = re.search(r"(?m)^### Secondary reads\b.*$", self.m15)
        self.assertIsNotNone(m)
        self.assertIn(ISSUE, m.group(0))


class M01BindingCoversATargetlessCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m01 = contract("M01")
        cls.run_workflows = bound_to_comment(cls.m01, "run_workflows")
        cls.s7 = section(cls.m01, 7)

    def test_run_workflows_binding_was_read(self) -> None:
        self.assertIn("createWorkflow", self.run_workflows, "run_workflows comment not parsed")

    def test_run_workflows_reaches_a_sources_workflow_and_a_targetless_check(self) -> None:
        for want in ("pinned sample", "no target", "no tenant row"):
            with self.subTest(want=want):
                self.assertIn(want, self.run_workflows)

    def test_targetless_exception_is_only_a_source_free_check(self) -> None:
        """Round 1: a targetless read under run_workflows was admitted for every operation."""
        text = " ".join(self.run_workflows.replace("#", " ").split())
        self.assertIn("source-free `checkExpression`", text)
        for op in ("`getWorkflow`", "`previewExpression`"):
            with self.subTest(op=op):
                self.assertIn(op, text, "the refused operations are named, not implied")
        self.assertRegex(text, r"missing target.*refused \(`auth\.forbidden`\), never\s+admitted")
        self.assertNotIn("every other binding resolves a target set", text)

    def test_section_7_names_the_tests(self) -> None:
        self.assertGreater(len(self.s7), MIN_SECTION_CHARS, "M01 section 7 not parsed")
        for name in M01_SECTION_7_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", self.s7)

    def test_an_amendment_records_it(self) -> None:
        self.assertRegex(self.m01, rf"(?m)^## Amendments \(2026-11-19, {re.escape(ISSUE)}\)")


class M09AdmitsTheRunItemRead(unittest.TestCase):
    """Preview by run reaches `get_step_items` under the caller's credential; it must take the
    assistant's run, or the M15 row admits a read the internal call refuses anyway."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m09 = contract("M09")
        cls.s2 = section(cls.m09, 2)
        cls.s7 = section(cls.m09, 7)

    def test_sections_were_read(self) -> None:
        for name, text in (("M09 2", self.s2), ("M09 7", self.s7)):
            self.assertGreater(len(text), MIN_SECTION_CHARS, f"{name} not parsed")

    def test_protocol_comment_admits_the_on_behalf_of_run(self) -> None:
        m = re.search(r"async def get_step_items\(.*?\n((?:\s+(?:\"\"\"|#|[A-Za-z]).*\n)+)", self.s2)
        self.assertIsNotNone(m, "get_step_items not found in section 2")
        kinds = [ln for ln in m.group(1).splitlines() if "# Kinds:" in ln]
        self.assertEqual(len(kinds), 1)
        self.assertIn("run (on-behalf-of", kinds[0])
        self.assertNotRegex(kinds[0], r"run \(own|run \(pinned", "only the on-behalf-of run, not every run")

    def test_on_behalf_of_admission_is_bound_not_visibility(self) -> None:
        """Round 1: admitting any run the user may see let the assistant read every visible run."""
        m = re.search(r"async def get_step_items\(.*?\n((?:\s+(?:\"\"\"|#|[A-Za-z]).*\n)+)", self.s2)
        self.assertIsNotNone(m)
        comment = " ".join(m.group(1).replace("#", " ").split())
        for want in ("only while serving `previewExpression`", "`run_workflows` binding", "auth.forbidden"):
            with self.subTest(want=want):
                self.assertIn(want, comment)
        self.assertNotIn("a run its user may see, R20", comment)

    def test_internal_table_row_refuses_outside_the_binding(self) -> None:
        (row,) = [ln for ln in self.s2.splitlines() if ln.startswith("| `get_step_items` |")]
        cells = [c.strip() for c in row.strip("|").split("|")]
        self.assertIn("previewExpression", cells[2])
        self.assertIn("`auth.forbidden`", cells[4])

    def test_internal_table_row_admits_the_run(self) -> None:
        (row,) = [ln for ln in self.s2.splitlines() if ln.startswith("| `get_step_items` |")]
        kinds = [c.strip() for c in row.strip("|").split("|")][2]
        self.assertIn("run (on-behalf-of", kinds)

    def test_section_7_names_the_test(self) -> None:
        for name in M09_SECTION_7_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", self.s7)

    def test_an_amendment_records_it(self) -> None:
        self.assertRegex(self.m09, rf"(?m)^## Amendments \(2026-11-19, {re.escape(ISSUE)}\)")


if __name__ == "__main__":
    unittest.main()
