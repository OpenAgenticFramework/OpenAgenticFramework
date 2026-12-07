# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A file output is retry-safe (OpenAgenticFramework#655). Run from the root:

    python3 -I -m unittest discover -s tests -v

M09 answers `proceed` for a file output whose outcome is unknown, and only M18's one file per
`write_key` makes that safe. Each half without the other is a defect (a person is asked, or a second
file is written), so both are held here, with the rules that keep the repeat on the same bytes.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
TICKET = "OpenAgenticFramework#655"
HEADING = f"## Amendments (2026-11-28, {TICKET})"


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def amendment(text: str) -> str:
    parts = re.split(rf"^{re.escape(HEADING)}$", text, flags=re.M)
    return "" if len(parts) != 2 else flat(parts[1].split("\n## ", 1)[0])


def bullet(text: str, label: str) -> str:
    """One `- **label**` bullet, to the next bullet."""
    parts = text.split(f"\n- **{label}**")
    return "" if len(parts) != 2 else flat(re.split(r"\n- |\n\n", parts[1], maxsplit=1)[0])


def row(text: str, needle: str) -> str:
    rows = [r for r in text.splitlines() if r.startswith("|") and needle in r]
    return rows[0] if len(rows) == 1 else ""


class Case(unittest.TestCase):
    def holds(self, block: str, *phrases: str) -> None:
        self.assertGreater(len(block), 60, "the block was not found, or is there twice")
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, block)


class TheLedgerProceeds(Case):
    def test_the_rule_stands_with_the_other_begin_operation_rules(self) -> None:
        rules = contract("M09").partition("`begin_operation` rules")[2].partition("\n### ")[0]
        self.holds(bullet(rules, "A file output is made again, not asked about"),
                   "`output.write_file`", "`output.artifact`", "`write_key`", "`proceed`",
                   "no `unknown_outcome` pending action is created", TICKET)

    def test_section_9_no_longer_sends_it_to_a_person(self) -> None:
        text = flat(contract("M09"))
        self.assertNotIn("reconcile, so an unknown outcome waits for a person", text)
        self.assertIn("the executor passes the decision's key as `createFile`'s `write_key`", text)

    def test_only_create_files_already_uploaded_is_success(self) -> None:
        # `uploadFileContent` answers the same code for a file another upload merely claimed.
        self.holds(amendment(contract("M09")), "**from `createFile`** means the key's file is stored",
                   "**from `uploadFileContent`** is not success", "`run_operation.intent_mismatch`")

    def test_the_box_sends_the_key_before_the_ledger_relies_on_it(self) -> None:
        self.holds(amendment(contract("M09")), "`oaf-api`, then `oaf-box`, then `oaf-orchestrator`")


class OneKeyIsOneFile(Case):
    def test_the_four_cases(self) -> None:
        self.holds(amendment(contract("M18")), "Metadata is never replaced",
                   "**the fresh link supersedes every earlier one**", "the write salt is cleared",
                   "`file.already_uploaded` (409) with `details.file_id`, and no link",
                   "from a `run` credential only")

    def test_the_field_is_on_the_table_the_protocol_and_the_route(self) -> None:
        text = contract("M18")
        self.holds(row(text, "`files` (tenant)"), "`write_key`", "unique per", "not tombstoned")
        self.holds(row(text, "`createFile`"), "write_key?", "`file.already_uploaded`")
        signature = text.partition("async def create_file(")[2].partition(") ->")[0]
        self.assertIn("write_key: str | None = None", signature)


class TheTestsAndTheRecordsNameIt(Case):
    def test_section_7_names(self) -> None:
        for prefix, name in (("M09", "test_an_unknown_file_output_proceeds_and_asks_nobody"),
                             ("M09", "test_a_file_output_retried_after_a_box_exit_stores_exactly_one_file"),
                             ("M18", "test_a_repeated_reserve_supersedes_the_earlier_link"),
                             ("M18", "test_a_stored_write_key_is_already_uploaded_with_its_file_id")):
            with self.subTest(name=name):
                self.assertIn(f"\n- `{name}`", contract(prefix))

    def test_the_ruling_is_marked_in_place(self) -> None:
        rulings = (ROOT / "docs" / "architecture" / "rulings.md").read_text()
        self.holds(row(rulings, "| P4S-35 |"), f"amended 2026-11-28, {TICKET}",
                   "Once a box has seen an entry `outcome_unknown` it never makes that effect again")

    def test_both_builder_docs(self) -> None:
        for name, phrase in (("node-kinds.md", "one file"), ("es/node-kinds.md", "un solo archivo")):
            with self.subTest(name=name):
                self.assertIn(phrase, flat((ROOT / "docs" / "builders" / name).read_text()))


if __name__ == "__main__":
    unittest.main()
