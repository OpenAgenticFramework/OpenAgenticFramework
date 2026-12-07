# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The secondary-reads check (check 10) of `scripts/contracts/check_contracts.py`
(OpenAgenticFramework#357, ruling R12 option A). Run from the root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

`plant_faults.py` already proves the failures the check exists to find: a write in the reads column,
an operation the contract declares nowhere else, a renamed heading, the rule leaving M01's step 1,
and a row whose operation no table admits to a `run (on-behalf-of)`. What its plants cannot cover is
the check passing *because it checked nothing* — a table that is read but empty, a row with no read
or no reason in it, and the self-evidence trap where the table's own first column is the only place
an operation name appears. Those are the paths a broken check takes without a sound, so they are
asserted here against the real contracts directory.

What is being guarded is a widening of the assistant's permissions: an on-behalf-of run is admitted
the reads its operation names, for its user, outside `allowed_operations`. A check that silently
stops reading these tables leaves that widening unreviewed.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "contracts" / "check_contracts.py"
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
WALKTHROUGH = ROOT / "docs" / "overview" / "README.md"
M08 = "M08-workflows.md"
HEADER = "| Operation | Secondary reads | Bound to | Read on, and why |\n|---|---|---|---|\n"
PUBLISH_ROW = "| `publishWorkflow` | `workflow.read`, `agent.read` |"
BOUND_PUBLISH_ROW = PUBLISH_ROW + " `target_pins` |"
M15 = "M15-meta-assistant.md"
GET_ROW = "| `getWorkflow` | `workflow.read` | `run_workflows` |"


def run(contracts: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(CHECK), str(contracts), str(WALKTHROUGH)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def counts(stdout: str) -> tuple[int, int, int]:
    """(tables, rows, named reads) from the check's own count line."""
    m = re.search(r"secondary reads: (\d+) tables, (\d+) rows, (\d+) named reads", stdout)
    assert m, f"no secondary-reads count line in:\n{stdout}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def secondary_fails(stdout: str) -> list[str]:
    return [l for l in stdout.splitlines() if l.startswith("FAIL [secondary]")]


class SecondaryReadsCheck(unittest.TestCase):
    """Each test edits a throwaway copy of the contracts and reads what the check says about it."""

    def check_with(self, *edits: tuple[str, str], file: str = M08) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "contracts"
            shutil.copytree(CONTRACTS, copy)
            target = copy / file
            text = target.read_text()
            for old, new in edits:
                self.assertIn(old, text, f"the text this test edits has moved: {old[:70]}")
                self.assertEqual(1, text.count(old), f"not unique: {old[:70]}")
                text = text.replace(old, new, 1)
            target.write_text(text)
            return run(copy)

    def test_passes_on_this_branch_having_actually_read_the_tables(self):
        r = run(CONTRACTS)
        tables, rows, reads = counts(r.stdout)
        self.assertEqual([], secondary_fails(r.stdout))
        self.assertEqual(0, r.returncode, r.stdout)
        # a pass that read no table would be indistinguishable from a healthy one
        self.assertGreaterEqual(tables, 4)
        self.assertGreaterEqual(rows, 9)
        self.assertGreaterEqual(reads, 12)
        # every row names at least one read, or the floors are satisfied by rows that widen nothing
        self.assertGreaterEqual(reads, rows)

    def test_a_deleted_row_fails_the_floors(self):
        """A row removed is a read the kernel still needs and no contract still promises."""
        row = "| `startWorkflowTestRun` | `workflow.read`, `agent.read` | `target_pins` | the same pins, resolved by `freeze_draft_for_test` into the test snapshot the run executes |\n"
        r = self.check_with((row, ""))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("expected at least" in l for l in secondary_fails(r.stdout)), r.stdout)

    def test_an_empty_table_is_not_a_clean_pass(self):
        """A subsection that is there with no rows under it reads 1 table and must still fail."""
        r = self.check_with((HEADER + PUBLISH_ROW, HEADER + "\n" + PUBLISH_ROW))
        self.assertNotEqual(0, r.returncode)
        tables, rows, _ = counts(r.stdout)
        # 8: the M15 table gained listRecipes (OpenAgenticFramework#743).
        self.assertEqual((4, 8), (tables, rows), f"the M08 table must be read and empty:\n{r.stdout}")
        self.assertTrue(any("expected at least" in l for l in secondary_fails(r.stdout)), r.stdout)

    def test_a_row_that_names_no_read_fails(self):
        """A row with an empty reads cell widens nothing and would pass every per-read assertion."""
        r = self.check_with((BOUND_PUBLISH_ROW, "| `publishWorkflow` | — | `target_pins` |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("names no read" in l for l in secondary_fails(r.stdout)), r.stdout)

    def test_a_row_with_no_reason_fails(self):
        """What it reads them on is what makes the widening reviewable; a blank cell is not a reason."""
        row = [l for l in (CONTRACTS / M08).read_text().splitlines() if l.startswith(BOUND_PUBLISH_ROW)]
        self.assertEqual(1, len(row), "the publishWorkflow row has moved")
        r = self.check_with((row[0], BOUND_PUBLISH_ROW + " — |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("gives no reason" in l for l in secondary_fails(r.stdout)), r.stdout)

    def test_the_tables_own_first_column_is_not_evidence_of_its_own_operation(self):
        """Check 2 harvests operation names from the first column of every table, this one included.
        Read that way, any name typed here would resolve to itself and the existence check would be
        vacuously true for exactly the rows it is there to catch."""
        r = self.check_with((PUBLISH_ROW, "| `publishWorkflowDraft` | `workflow.read`, `agent.read` |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("declares nowhere else" in l for l in secondary_fails(r.stdout)), r.stdout
        )

    def test_a_second_table_under_the_same_header_is_refused(self):
        """Rows added out of sight. Reading only the first table is the cheapest way to add a read
        this check never sees, so a second one under the same header is itself the failure."""
        r = self.check_with((
            "\n## 4. Events",
            "\n" + HEADER + "| `publishWorkflow` | `agent.read` | `target_pins` | out of sight |\n\n## 4. Events",
        ))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("tables under the Secondary reads header" in l for l in secondary_fails(r.stdout)),
            r.stdout,
        )
        # 11: nine rows before plus listRecipes (OpenAgenticFramework#743), and the one out of sight.
        self.assertEqual(11, counts(r.stdout)[1], f"both tables' rows must be read:\n{r.stdout}")

    def test_m01_must_define_the_model_the_modules_fill_in(self):
        """A rule in prose with no declared shape is nothing the kernel can carry. The name alone is
        not enough: every longer name contains it, so the class definition is what is read."""
        r = self.check_with(
            ("class OperationReads(BaseModel):", "class OperationReadsSpec(BaseModel):"),
            file="M01-identity.md",
        )
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("class OperationReads(" in l for l in secondary_fails(r.stdout)), r.stdout
        )

    # ---- target binding (round 1): a named read is bound to the served operation's target

    def test_a_row_bound_to_nothing_fails(self):
        """An empty binding is a read on any target the user can see, which is the widening refused."""
        r = self.check_with((BOUND_PUBLISH_ROW, PUBLISH_ROW + " — |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("is bound to" in l for l in secondary_fails(r.stdout)), r.stdout)

    def test_a_binding_m01_does_not_define_fails(self):
        """The values are read from M01's class, so a binding typed only in a table does not resolve."""
        r = self.check_with((BOUND_PUBLISH_ROW, PUBLISH_ROW + " `any_visible_target` |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("is bound to" in l for l in secondary_fails(r.stdout)), r.stdout)

    def test_a_binding_removed_from_m01_stops_resolving(self):
        """Dropping `catalogue` from the Literal leaves M15's listNodeKinds row bound to nothing M01 has."""
        r = self.check_with(
            ('"run_workflows", "catalogue"]', '"run_workflows"]'), file="M01-identity.md"
        )
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("listNodeKinds" in l and "is bound to" in l for l in secondary_fails(r.stdout)), r.stdout
        )

    def test_m15_names_only_operations_its_tools_call(self):
        """`listWorkflows` is declared in M08 and is in M15's prose, but no tool calls it: not widened."""
        r = self.check_with((GET_ROW, "| `listWorkflows` | `workflow.read` | `run_workflows` |"), file=M15)
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("tool-to-operation table" in l for l in secondary_fails(r.stdout)), r.stdout
        )

    def test_m15_row_needs_the_owners_on_behalf_of_admission(self):
        """M15 owns no workflow operation; the run (on-behalf-of) kind is read from M08's own row."""
        old = "| `listNodeKinds` | `group?`, page | `Page[NodeKind]` (the installed catalogue, every version) | — | session, api_key, run (on-behalf-of) |"
        new = "| `listNodeKinds` | `group?`, page | `Page[NodeKind]` (the installed catalogue, every version) | — | session, api_key |"
        r = self.check_with((old, new))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("M15: listNodeKinds" in l and "on-behalf-of" in l for l in secondary_fails(r.stdout)),
            r.stdout,
        )


if __name__ == "__main__":
    unittest.main()
