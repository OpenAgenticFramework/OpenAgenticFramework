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

  * a bare `()` is shorthand for the function, not a claim that it takes no arguments, and
  * two forms of one name that each have their own numbered entry in list A are a PostgreSQL
    overload the corpus declared on purpose, not a disagreement.

Both were wrong before this change and were carried as named exceptions instead. An exception list
excuses whatever is put on it, so the cost of getting these two readings wrong is paid in
suppression: the rule stops reporting the name at all, and a later real disagreement on it goes
unseen. That is what these tests guard, and it is why a quiet run is asserted here with the count
line rather than with an exit code alone, which a rule that compared nothing would also produce.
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
    """(A definers checked, declared overloads) from the check's own count line."""
    m = re.search(r"owner's contract: (\d+); declared overloads: (\d+)", stdout)
    assert m, f"no owner_def count line in:\n{stdout}"
    return int(m.group(1)), int(m.group(2))


class SignatureRule(unittest.TestCase):
    """Each test edits a throwaway copy of the contracts and reads what the check says about it."""

    def check_with(self, *edits: tuple[str, str], file: str = M18,
                   every: bool = False) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "contracts"
            shutil.copytree(CONTRACTS, copy)
            target = copy / file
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
        checked, overloads = counts(r.stdout)
        self.assertEqual([], owner_def_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)
        # a pass that compared nothing would look exactly like a healthy one
        self.assertGreaterEqual(checked, 180)
        # and the overload reading must be exercised by the corpus, not merely available
        self.assertGreaterEqual(overloads, 1)

    def test_a_bare_parenthesis_pair_is_not_a_claim_of_no_arguments(self):
        """`create_file_key_for_link()` is shorthand for the function M03 declares with three
        arguments. Read as a claim it contradicts that declaration, which is the false positive
        this name was carried as an exception for."""
        r = self.check_with((LINK_KEY_3, LINK_KEY_0), every=True)
        self.assertEqual([], signature_fails(r.stdout), r.stdout)

    def test_a_bare_pair_does_not_hide_a_real_disagreement_on_the_same_name(self):
        """Ignoring `()` must not be ignoring the name: a genuinely wrong spelling still fails."""
        r = self.check_with((LINK_KEY_3, "`m03_vault.create_file_key_for_link(uuid)`"))
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("create_file_key_for_link" in l for l in signature_fails(r.stdout)),
                        r.stdout)

    def test_an_overload_with_a_row_for_each_form_is_not_a_disagreement(self):
        """`oaf.check_setup_token(text)` and `(text, text)` are rows 33 and A135, and the corpus
        calls the second one the overload in four places. They are declared lines apart, so the
        per-line reading cannot see the overload and the rule needs the rows to tell it."""
        r = run(CONTRACTS)
        self.assertEqual([], signature_fails(r.stdout), r.stdout)
        self.assertIn(SETUP_ROW_33, (CONTRACTS / README).read_text(),
                      "row 33 has moved: this test no longer demonstrates the overload reading")

    def test_two_forms_with_one_row_between_them_still_fail(self):
        """The discriminator, the other way round. Without this the overload reading would excuse
        every repeated name and the rule would report nothing. `plant_faults.py` plants this too;
        it is asserted here so the reading and its limit are read together."""
        r = self.check_with((SETUP_ROW_33, "| 33 | `oaf.check_setup_token(text, text)` | M17 | M17 2c |"),
                            file=README)
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("check_setup_token" in l for l in signature_fails(r.stdout)), r.stdout)


if __name__ == "__main__":
    unittest.main()
