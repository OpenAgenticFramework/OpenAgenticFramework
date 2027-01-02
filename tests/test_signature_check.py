# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The corpus-wide signature rule in check 7 of `scripts/contracts/check_contracts.py`
(OpenAgenticFramework#57 follow-up). Run from the root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

A definer has one signature, and every place that spells it out must spell out the same one.
`plant_faults.py` proves the failures: a signature changed in one contract, one changed only in the
dependency index, and an overload stripped of one form's numbered entry in list A. What it cannot
prove is the two readings the rule must NOT make, because every planted fault there has to be
caught and these have to stay quiet:

  * a bare `()` written in PROSE is shorthand for the function, not a claim that it takes no
    arguments (in a declaring cell it is that claim, and tests here pin both halves), and
  * two forms of one name are a PostgreSQL overload when the declaring list A row says so and
    names the other form, not merely when two rows happen to exist.

Both were wrong before and were carried as named exceptions instead. An exception list excuses
whatever is put on it, so the cost of a wrong reading is paid in suppression: the rule stops
reporting the name, and a later real disagreement on it goes unseen. That is why a quiet run is
asserted here against the count of names actually compared and a zero exit, never against the
absence of a diagnostic alone, which a rule that crashed or compared nothing would also produce.

Two of these tests exist because an earlier reading of the overload rule was unsound in exactly the
way the bug it replaced was: it asked only whether each form had its own numbered entry in list A,
and a stale row left behind by an un-propagated amendment is indistinguishable from a deliberate
second overload. `test_a_stale_list_a_row_is_not_an_overload` is that case, kept so the reading
cannot drift back to it.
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
M18 = "M18-files.md"
README = "README.md"
# The three-argument form is M03's real declaration (README list A, 2026-11-16, oaf-api#382).
LINK_KEY_3 = "`m03_vault.create_file_key_for_link(integer, bytea, bytea)`"
LINK_KEY_0 = "`m03_vault.create_file_key_for_link()`"
SETUP_ROW_33 = "| 33 | `oaf.check_setup_token(text)` | M17 | M17 2c |"
OVERLOAD_CLAUSE = "the purpose-taking overload of `oaf.check_setup_token(text)`"
RESTORE_4 = "`oaf.mint_restore_session(uuid, text, uuid, uuid)`"
RESTORE_3 = "`oaf.mint_restore_session(uuid, text, uuid)`"


def run(contracts: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(CHECK), str(contracts), str(WALKTHROUGH)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def owner_def_fails(stdout: str) -> list[str]:
    return [l for l in stdout.splitlines() if l.startswith("FAIL [owner_def]")]


def signature_fails(stdout: str) -> list[str]:
    return [l for l in owner_def_fails(stdout) if "more than one signature" in l]


def counts(stdout: str) -> tuple[int, int]:
    """(definer names compared, declared overloads) from the check's own count line.

    The count of A definers checked against their owner's contract is deliberately NOT used as
    evidence that signatures were compared: it comes from a different loop over a different
    population, so it would stay healthy while the comparison did nothing."""
    m = re.search(r"signatures were compared: (\d+); declared overloads: (\d+)", stdout)
    assert m, f"no signature count line in:\n{stdout}"
    return int(m.group(1)), int(m.group(2))


class SignatureRule(unittest.TestCase):
    """Each test edits a throwaway copy of the contracts and reads what the check says about it."""

    def check_with(self, *edits: tuple[str, str], file: str = M18,
                   every: bool = False) -> subprocess.CompletedProcess:
        return self.check_files({file: list(edits)}, every=every)

    def check_files(self, per_file: dict[str, list[tuple[str, str]]],
                    every: bool = False) -> subprocess.CompletedProcess:
        """Several files at once, for a fault that only opens when more than one of them moves."""
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "contracts"
            shutil.copytree(CONTRACTS, copy)
            for name, edits in per_file.items():
                target = copy / name
                text = target.read_text()
                for old, new in edits:
                    self.assertIn(old, text, f"the text this test edits has moved: {old[:70]}")
                    if not every:
                        self.assertEqual(1, text.count(old), f"not unique: {old[:70]}")
                    text = text.replace(old, new) if every else text.replace(old, new, 1)
                target.write_text(text)
            return run(copy)

    def test_passes_on_this_branch_having_actually_compared_signatures(self):
        r = run(CONTRACTS)
        compared, overloads = counts(r.stdout)
        self.assertEqual([], owner_def_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)
        # a pass that compared nothing would look exactly like a healthy one
        self.assertGreaterEqual(compared, 200)
        # and the overload reading must be exercised by the corpus, not merely available
        self.assertEqual(1, overloads)

    def test_a_bare_parenthesis_pair_is_not_a_claim_of_no_arguments(self):
        """`create_file_key_for_link()` is shorthand for the function M03 declares with three
        arguments. Read as a claim it contradicts that declaration, which is the false positive
        this name was carried as an exception for."""
        r = self.check_with((LINK_KEY_3, LINK_KEY_0), every=True)
        self.assertEqual([], signature_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)   # not merely the absence of a diagnostic

    def test_a_bare_pair_does_not_hide_a_real_disagreement_on_the_same_name(self):
        """Ignoring `()` must not be ignoring the name: a genuinely wrong spelling still fails."""
        r = self.check_with((LINK_KEY_3, "`m03_vault.create_file_key_for_link(uuid)`"))
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("create_file_key_for_link" in l for l in signature_fails(r.stdout)),
                        r.stdout)

    def test_a_declared_overload_is_not_a_disagreement(self):
        """`oaf.check_setup_token(text)` and `(text, text)` are rows 33 and A135, declared four
        places apart, and row 135 says it is the overload and names the other form. The per-line
        reading cannot see an overload spread over several lines, so the declaration is what tells
        it."""
        r = run(CONTRACTS)
        self.assertEqual([], signature_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)
        readme = (CONTRACTS / README).read_text()
        self.assertIn(SETUP_ROW_33, readme, "row 33 has moved: this test proves nothing now")
        self.assertIn(OVERLOAD_CLAUSE, readme, "row 135 no longer declares the overload")

    def test_an_overload_without_its_declaration_fails(self):
        """The declaration is load-bearing, not decorative. `plant_faults.py` plants this too; it
        is asserted here so the reading and its limit are read together."""
        r = self.check_with((OVERLOAD_CLAUSE, "the purpose-taking form"), file=README)
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("check_setup_token" in l for l in signature_fails(r.stdout)), r.stdout)

    def test_a_stale_list_a_row_is_not_an_overload(self):
        """The case that sank the first version of this rule, kept as a regression test.

        A forgotten list A row carrying a superseded spelling, beside the current row, is the
        ordinary shape of an un-propagated amendment. Reading "each form has its own row" as an
        overload turned that defect into an exemption and reported `declared overloads: 2;
        problems: 0` with the disagreement invisible. An omission cannot write a sentence, so the
        rule asks the declaring row to say it is an overload and name the other form."""
        stale = ("| 33 | `oaf.mint_restore_session(uuid, text, uuid)` (owned by M1's auth role) "
                 "| M01 / M02 | a row nobody updated |")
        r = self.check_files({README: [(SETUP_ROW_33, SETUP_ROW_33 + "\n" + stale)],
                              "M01-identity.md": [(RESTORE_4, RESTORE_3)]}, every=True)
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("mint_restore_session" in l for l in signature_fails(r.stdout)),
                        f"the stale row was read as an overload:\n{r.stdout}")

    def test_a_bare_pair_in_a_declaring_cell_is_a_claim_of_no_arguments(self):
        """The other half of the `()` rule. `oaf.dequeue_delivery_job()` (A190) genuinely takes
        none, and M01's definer table and list A row 190 are where that is declared. Ignoring `()`
        everywhere left its arity unguarded, in both directions: a declaration corrupted to take an
        argument, and an authoritative signature degraded to a bare `()`."""
        r = self.check_files({README: [("| 190 | `oaf.dequeue_delivery_job()`",
                                        "| 190 | `oaf.dequeue_delivery_job(uuid)`")]})
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("dequeue_delivery_job" in l for l in signature_fails(r.stdout)), r.stdout)
        r = self.check_files({README: [("| 24 | " + RESTORE_4, "| 24 | `oaf.mint_restore_session()`")]})
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("mint_restore_session" in l for l in signature_fails(r.stdout)), r.stdout)


if __name__ == "__main__":
    unittest.main()
