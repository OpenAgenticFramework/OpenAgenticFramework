# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""An alert job may start its rule's published workflow (glue#372, ruling P4S-40). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and amendment lists; it does not notice a credential
kind one contract admits and the declaration beside it does not, an action row a ruling promised and no
table declares, or a binding widened in one contract and not in the other. oaf-kernel builds M09's
`start_run` declaration, M08's `workflow.run` action and the fakes from these contracts, so each value is
asserted here against the real contracts directory, with a floor on how much text was read so an
unparsed section fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
RULINGS = ROOT / "docs" / "architecture" / "rulings.md"

RULING = "P4S-40"
BINDING = "alert_rule"
M09_SECTION_7_NAMES = (
    "test_alert_job_starts_its_rules_published_workflow",
    "test_alert_job_start_refused_for_another_workflow_version_or_tenant",
)
M13_SECTION_7_NAMES = ("test_alert_delivered_on_workflow_channel",)
MIN_SECTION_CHARS = 2000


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


def table_row(text: str, first_cell: str) -> list[str]:
    """The cells of the one markdown table row whose first cell is exactly `first_cell`."""
    rows = [
        line for line in text.splitlines()
        if line.startswith("|") and line.split("|")[1].strip() == first_cell
    ]
    if len(rows) != 1:
        return []
    return [c.strip() for c in rows[0].strip().strip("|").split("|")]


class M09StartRunAdmitsTheBoundAlertJob(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m09 = contract("M09")
        cls.s2 = section(cls.m09, 2)
        cls.s7 = section(cls.m09, 7)

    def test_sections_were_read(self) -> None:
        self.assertGreater(len(self.s2), MIN_SECTION_CHARS)
        self.assertGreater(len(self.s7), MIN_SECTION_CHARS)

    def test_internal_declaration_admits_job_on_start_run(self) -> None:
        m = re.search(
            r"kinds=frozenset\(\{([^}]*)\}\),\s*mutating=True,[^@]*?async def start_run\(", self.s2, re.S
        )
        self.assertIsNotNone(m, "start_run's @operation declaration was not found")
        kinds = {k.strip().strip('"') for k in m.group(1).split(",")}
        self.assertEqual(kinds, {"session", "api_key", "run", "delegation", "job"})

    def test_operations_table_row_admits_job_bound_to_an_alert_rule(self) -> None:
        row = table_row(self.s2, "`start_run`")
        self.assertTrue(row, "start_run's row in the internal operations table was not found")
        self.assertEqual(row[1], "`api`")
        self.assertIn("job", row[2])
        self.assertIn(BINDING, row[2])

    def test_protocol_comment_names_the_binding_rule(self) -> None:
        m = re.search(r"async def start_run\(self, ctx.*?(?=\n    async def )", self.s2, re.S)
        self.assertIsNotNone(m)
        body = m.group(0)
        self.assertIn(BINDING, body)
        self.assertIn("current_published", body)
        self.assertIn("auth.forbidden", body)

    def test_section_7_names(self) -> None:
        for name in M09_SECTION_7_NAMES:
            self.assertIn(f"`{name}`", self.s7)

    def test_dated_amendment_cites_the_ruling(self) -> None:
        m = re.search(r"^## Amendments \(2026-11-20, glue#372\)\n(.*?)(?=^## |\Z)", self.m09, re.M | re.S)
        self.assertIsNotNone(m)
        self.assertIn(RULING, m.group(1))


class TheStartCanComplete(unittest.TestCase):
    """Round 1: admitting the kind on start_run alone is not enough. The start also reads the frozen
    version, records the run's scope and writes four M9 tables under the same credential, and each of
    those refused the alert job until it was named there."""

    def test_m09_tables_admit_the_alert_job(self) -> None:
        s1 = section(contract("M09"), 1)
        self.assertGreater(len(s1), MIN_SECTION_CHARS)
        m = re.search(r"An \*\*alert rule's bound job\*\*.*?admitted on (.*?) for its one `start_run`", s1, re.S)
        self.assertIsNotNone(m)
        for table in ("runs", "run_seq", "run_events", "run_idempotency"):
            self.assertIn(f"`{table}`", m.group(1))

    def test_record_run_scope_admits_the_alert_job(self) -> None:
        row = table_row(contract("M01"), "`record_run_scope`")
        self.assertTrue(row)
        self.assertIn(f"`{BINDING}`", row[2])
        self.assertIn("version_ref", row[4])

    def test_m08_get_frozen_admits_the_alert_job(self) -> None:
        row = table_row(section(contract("M08"), 2), "`get_frozen`")
        self.assertTrue(row)
        self.assertIn(f"`{BINDING}`", row[2])
        self.assertIn("current_published", row[2])

    def test_binding_is_checked_before_the_idempotency_key(self) -> None:
        m = re.search(r"async def start_run\(self, ctx.*?(?=\n    async def )", section(contract("M09"), 2), re.S)
        self.assertIsNotNone(m)
        self.assertIn("before the idempotency key is claimed", m.group(0))

    def test_m01_amendment(self) -> None:
        self.assertRegex(contract("M01"), r"(?m)^## Amendments \(2026-11-20, glue#372\)$")


class M08DeclaresWorkflowRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m08 = contract("M08")
        cls.s3 = section(cls.m08, 3)

    def test_section_was_read(self) -> None:
        self.assertGreater(len(self.s3), MIN_SECTION_CHARS)

    def test_workflow_run_row(self) -> None:
        row = table_row(self.s3, "`workflow.run`")
        self.assertEqual(len(row), 7, "the workflow.run action row was not found")
        name, ops, min_role, reads_only, shareable, run_scope, job_ok = row
        self.assertIn("M09.start_run", ops)
        self.assertIn(BINDING, ops)
        self.assertEqual(min_role, "`admin`")
        self.assertEqual(reads_only, "false")
        self.assertEqual(shareable, "false")
        self.assertEqual(run_scope, "`none`")
        self.assertEqual(job_ok, "true")

    def test_dated_amendment(self) -> None:
        self.assertRegex(self.m08, r"(?m)^## Amendments \(2026-11-20, glue#372\)$")


class M01ReachOfTheBoundAlertJob(unittest.TestCase):
    def test_step_1_names_the_alert_rule_reach(self) -> None:
        m01 = contract("M01")
        m = re.search(r"### How `authorize` decides\n(.*?)(?=\n2\. \*\*Role)", m01, re.S)
        self.assertIsNotNone(m)
        step1 = m.group(1)
        self.assertGreater(len(step1), MIN_SECTION_CHARS)
        self.assertRegex(step1, rf"for `{BINDING}`,[^.]*`workflow\.run`")


class M13DeliversOnTheWorkflowChannel(unittest.TestCase):
    def test_dependency_and_section_7(self) -> None:
        m13 = contract("M13")
        line = next((l for l in m13.splitlines() if l.startswith("- `M09.start_run`")), "")
        self.assertIn(BINDING, line)
        s7 = section(m13, 7)
        self.assertGreater(len(s7), MIN_SECTION_CHARS)
        for name in M13_SECTION_7_NAMES:
            self.assertIn(f"`{name}`", s7)


class Ruling(unittest.TestCase):
    def test_ruling_row(self) -> None:
        row = table_row(RULINGS.read_text(), RULING)
        self.assertTrue(row, f"{RULING} is not in rulings.md")
        self.assertIn("glue#372", row[2])
        self.assertIn("`workflow.run`", row[2])


if __name__ == "__main__":
    unittest.main()
