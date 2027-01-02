# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The corpus-wide signature rule in check 7 of `scripts/contracts/check_contracts.py`
(OpenAgenticFramework#57 follow-up). Run from the root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

A definer has one signature, and a name the contracts spell more than one way fails unless a human
has authorised the exact set in README's "Declared definer signature sets". The checker reads that
list as data and never reads prose to decide it.

Three earlier readings each inferred the exemption from how the corpus happened to be written --
overloads grouped on one line, two numbered list A entries both existing, an "overload of `X`"
clause -- and each was defeated by a different way of writing English, the last by a row saying
"no longer an overload of `X`". Those cases are kept here as regression tests, because the rule
they defeated is the rule a future change is most likely to drift back towards.

`plant_faults.py` proves the failing side: an unauthorised second signature, prose claiming and
denying an overload, a third form outside the authorised set, the declaration deleted, a
declaration authorising something written nowhere, and arity corrupted in both directions. What it
cannot prove is the side that has to stay QUIET, because every fault it plants has to be caught.
Those are here, each with the failure that bounds it, asserted against a zero exit and the check's
own counts rather than against the absence of a diagnostic, which a crash would also produce.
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
README = "README.md"
M01, M02, M09, M17, M18 = ("M01-identity.md", "M02-tenancy.md", "M09-orchestrator.md",
                           "M17-install-setup.md", "M18-files.md")
DECL_SETUP = "- `oaf.check_setup_token(text)` + `oaf.check_setup_token(text, text)`"
LINK_KEY_3 = "`m03_vault.create_file_key_for_link(integer, bytea, bytea)`"
LINK_KEY_0 = "`m03_vault.create_file_key_for_link()`"
RESTORE_4 = "`oaf.mint_restore_session(uuid, text, uuid, uuid)`"
RESTORE_3 = "`oaf.mint_restore_session(uuid, text, uuid)`"
# M09's `| Call | Why |` table records definers the module calls; it declares none of them.
M09_CALL_ROW = "| `oaf.enqueue_job()` |"


def run(contracts: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(CHECK), str(contracts), str(WALKTHROUGH)],
        capture_output=True, text=True, cwd=ROOT,
    )


def owner_def_fails(stdout: str) -> list[str]:
    return [l for l in stdout.splitlines() if l.startswith("FAIL [owner_def]")]


def counts(stdout: str) -> tuple[int, int, int]:
    """(signatures read, names spelt more than one way, declared sets) from the count line.

    The count of A definers checked against their owner's contract is deliberately not used as
    evidence that signatures were compared: it comes from a different loop over a different
    population, so it would stay healthy while the comparison did nothing. Nor is the number of
    names, which counts names spelt once and so has nothing to compare against."""
    m = re.search(r"definer signatures read: (\d+) at \d+ names, of which (\d+) spelt more than "
                  r"one way against (\d+) declared sets", stdout)
    assert m, f"no signature count line in:\n{stdout}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


class SignatureRule(unittest.TestCase):
    """Each test edits a throwaway copy of the contracts and reads what the check says about it."""

    def check_files(self, per_file: dict[str, list[tuple[str, str]]],
                    every: bool = False) -> subprocess.CompletedProcess:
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

    def named(self, r: subprocess.CompletedProcess, fn: str) -> None:
        """Failed, and the diagnostic names the function that was mutated."""
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any(fn in l for l in owner_def_fails(r.stdout)),
                        f"nothing reported for {fn}:\n{r.stdout}")

    # ---- the corpus as it stands

    def test_passes_with_every_multi_signature_name_authorised(self):
        """Case 1. Every name spelt more than one way has a declared set, and the counts say the
        comparison actually happened rather than finding nothing to do."""
        r = run(CONTRACTS)
        read, multi, sets = counts(r.stdout)
        self.assertEqual([], owner_def_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertGreaterEqual(read, 900)
        self.assertEqual(3, multi, "the population this rule compares has changed")
        self.assertEqual(multi, sets, "a name spelt more than one way with no declared set")

    # ---- what must stay quiet

    def test_a_bare_pair_in_prose_is_not_a_claim_of_no_arguments(self):
        """`create_file_key_for_link()` abbreviates the function M03 declares with three arguments.
        Read as a claim of no arguments it contradicts that declaration."""
        r = self.check_files({M18: [(LINK_KEY_3, LINK_KEY_0)]}, every=True)
        self.assertEqual([], owner_def_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)

    def test_a_bare_pair_in_a_usage_table_is_not_a_declaration(self):
        """Which table a row belongs to is what says whether it declares; its position in the row
        does not. M09's `| Call | Why |` table records definers the module calls, so a bare `()`
        in its first cell says nothing about arity. Reading the first cell of every table as
        authoritative would make this contradict M01's declaration.

        Constructed, not found: measured over the corpus, none of the 13 functions written `()` in
        a usage table has a typed declaration elsewhere, so narrowing to declaring tables fixes no
        disagreement that exists today. It is a latent hazard, and this is the control for it."""
        r = self.check_files({M09: [(M09_CALL_ROW, "| `oaf.mint_restore_session()` |")]})
        self.assertEqual([], owner_def_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)

    # ---- the three readings that were defeated, kept as regression tests

    def test_prose_asserting_an_overload_does_not_authorise_one(self):
        """The "overload of `X`" reading, which a sentence could satisfy."""
        r = self.check_files({M02: [(RESTORE_4, RESTORE_3 + " (the overload of " + RESTORE_4 + ")")]})
        self.named(r, "oaf.mint_restore_session")

    def test_prose_negating_an_overload_does_not_authorise_one(self):
        """And the case that defeated it: a row asserting the negative was read as asserting it,
        because a substring cannot see the negation in front of it."""
        r = self.check_files({M02: [(RESTORE_4, RESTORE_3 + " (no longer an overload of "
                                    + RESTORE_4 + ")")]})
        self.named(r, "oaf.mint_restore_session")

    def test_a_stale_list_a_row_does_not_authorise_one(self):
        """The "two numbered entries means an overload" reading. A forgotten row carrying a
        superseded spelling, beside the current one, is the ordinary shape of an un-propagated
        amendment, and that reading turned it into an exemption."""
        stale = ("| 33 | `oaf.mint_restore_session(uuid, text, uuid)` (owned by M1's auth role) "
                 "| M01 / M02 | a row nobody updated |")
        row33 = "| 33 | `oaf.check_setup_token(text)` | M17 | M17 2c |"
        r = self.check_files({README: [(row33, row33 + "\n" + stale)]})
        self.named(r, "oaf.mint_restore_session")

    def test_two_conflicting_signatures_on_one_line_still_conflict(self):
        """The per-line reading. Grouping by line made a disagreement written on one line
        invisible; the comparison is per signature now, so it is not."""
        r = self.check_files({M02: [(RESTORE_4, RESTORE_4 + " and " + RESTORE_3)]})
        self.named(r, "oaf.mint_restore_session")

    # ---- the declaration itself

    def test_a_declaration_the_corpus_has_outgrown_fails(self):
        """Case 6. The two-argument form removed everywhere but the declaration. This is the
        staleness property the old exception table had, and it is why the set is exact: a
        declaration left behind would sit there authorising the next misspelling."""
        drop = [("oaf.check_setup_token(token_hash text, purpose text)",
                 "oaf.check_setup_token(token_hash text)"),
                ("oaf.check_setup_token(text, text)", "oaf.check_setup_token(text)")]
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "contracts"
            shutil.copytree(CONTRACTS, copy)
            for name in (M01, M17):
                t = (copy / name).read_text()
                for old, new in drop:
                    t = t.replace(old, new)
                (copy / name).write_text(t)
            t = (copy / README).read_text()                 # keep the declaration line intact
            head, _, tail = t.partition(DECL_SETUP)
            repl = lambda x: x.replace("oaf.check_setup_token(text, text)",
                                       "oaf.check_setup_token(text)")
            (copy / README).write_text(repl(head) + DECL_SETUP + repl(tail))
            r = run(copy)
        self.named(r, "oaf.check_setup_token")
        self.assertTrue(any("now spells it 1 way" in l for l in owner_def_fails(r.stdout)), r.stdout)

    def test_a_malformed_declaration_fails_rather_than_being_skipped(self):
        """A line the grammar does not accept must fail, not be passed over as decoration: being
        skipped would silently withdraw the authorisation it was written to give, and the name
        would then fail for an unrelated-looking reason."""
        for bad in ("- `oaf.check_setup_token(text)` and `oaf.check_setup_token(text, text)`",
                    "- `oaf.check_setup_token(text)` + `oaf.check_setup_token(text, text)` (maybe)",
                    "- `oaf.check_setup_token(text)` + `oaf.mint_api_key(text)`"):
            with self.subTest(bad=bad):
                r = self.check_files({README: [(DECL_SETUP, bad)]})
                self.assertNotEqual(0, r.returncode, r.stdout)
                self.assertTrue(any("malformed" in l for l in owner_def_fails(r.stdout)), r.stdout)

    def test_a_declaration_repeated_fails(self):
        r = self.check_files({README: [(DECL_SETUP, DECL_SETUP + "\n" + DECL_SETUP)]})
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("more than once" in l for l in owner_def_fails(r.stdout)), r.stdout)

    def test_a_live_signature_needs_its_own_list_a_entry(self):
        """Where list A carries the name, an authorised live form must be a numbered entry of its
        own, so a set cannot authorise a spelling that is not on the definer allowlist."""
        r = self.check_files({README: [("| 33 | `oaf.check_setup_token(text)` | M17 | M17 2c |",
                                        "| 33 | `oaf.check_setup_token(text)` (superseded) | M17 | M17 2c |"),
                                       (DECL_SETUP, "- `oaf.check_setup_token(text)` (superseded) "
                                        "+ `oaf.check_setup_token(text, text)`")]})
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any("declared superseded and still has its own list A entry" in l
                            for l in owner_def_fails(r.stdout)), r.stdout)

    def test_a_superseded_marker_is_checked_without_a_list_a_entry(self):
        """A form marked superseded is claimed to be gone, so no contract may still declare it.
        `oaf.mint_session` has no list A row at all, so the coherence rules above skip it; before
        this, flipping its markers -- the dead three-argument form called live and the live
        six-argument one superseded -- passed in silence, which made the marker decoration on
        exactly the name that had nothing else checking it."""
        live = "`oaf.mint_session(uuid, text, uuid, uuid, timestamptz, text)`"
        dead = "`oaf.mint_session(uuid, text, uuid)`"
        r = self.check_files({README: [(f"- {dead} (superseded) + {live}",
                                        f"- {dead} + {live} (superseded)")]})
        self.named(r, "oaf.mint_session")
        # Bound to the signature, not only to the wording: two unrelated failures could otherwise
        # satisfy a message assertion and a name assertion separately and leave this green.
        bare = live.strip("`")          # the diagnostic prints the signature, not the markup
        self.assertTrue(any(f"{bare} is declared superseded, but a contract still declares it" in l
                            for l in owner_def_fails(r.stdout)),
                        f"no failure naming {bare} as wrongly marked superseded:\n{r.stdout}")


if __name__ == "__main__":
    unittest.main()
