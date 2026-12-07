# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The walkthrough name check of `scripts/contracts/check_contracts.py` (P1-43). Run from the root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

`plant_faults.py` already proves the two failures the check exists to find: an operation name no
contract defines, and an arrow that names no operation at all. What it cannot cover is the check
failing *closed* — the walkthrough missing, or so little of it read that nothing could have been
checked — because its plants only ever edit a walkthrough that is there. Those paths are the ones a
broken check would take silently, so they are tested here against the real contracts directory.
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "contracts" / "check_contracts.py"
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
WALKTHROUGH = ROOT / "docs" / "overview" / "README.md"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(CHECK), *args], capture_output=True, text=True, cwd=ROOT
    )


def counts(stdout: str) -> tuple[int, int, int]:
    """(sequence diagrams, arrows, operation names) from the check's own count line."""
    m = re.search(r"walkthrough: (\d+) sequence diagrams, (\d+) arrows, (\d+) operation names", stdout)
    assert m, f"no walkthrough count line in:\n{stdout}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def walkthrough_fails(stdout: str) -> list[str]:
    return [l for l in stdout.splitlines() if l.startswith("FAIL [walkthrough]")]


class WalkthroughCheck(unittest.TestCase):
    def test_passes_on_this_branch_having_actually_read_the_walkthrough(self):
        r = run(str(CONTRACTS))
        diagrams, arrows, names = counts(r.stdout)
        self.assertEqual([], walkthrough_fails(r.stdout))
        self.assertEqual(0, r.returncode, r.stdout)
        # a pass that read nothing would be indistinguishable from a healthy one
        self.assertGreaterEqual(diagrams, 3)
        self.assertGreaterEqual(arrows, 50)
        self.assertGreaterEqual(names, arrows)

    def test_default_path_is_the_walkthrough_beside_the_contracts(self):
        """No second argument must mean the real file, not "nothing to check"."""
        with_arg = counts(run(str(CONTRACTS), str(WALKTHROUGH)).stdout)
        derived = counts(run(str(CONTRACTS)).stdout)
        self.assertEqual(with_arg, derived)

    def test_a_missing_walkthrough_fails_and_is_never_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = run(str(CONTRACTS), str(Path(tmp) / "gone.md"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("no walkthrough at" in l for l in walkthrough_fails(r.stdout)), r.stdout)

    def test_a_truncated_walkthrough_fails_the_floors(self):
        """Half a walkthrough has no broken name in it, and must still fail."""
        head = "\n".join(WALKTHROUGH.read_text().splitlines()[:300])
        with tempfile.TemporaryDirectory() as tmp:
            short = Path(tmp) / "README.md"
            short.write_text(head)
            r = run(str(CONTRACTS), str(short))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("expected at least" in l for l in walkthrough_fails(r.stdout)), r.stdout)

    def test_an_arrow_naming_a_table_instead_of_an_operation_fails(self):
        """`run_events` is a real table and a real word in the contracts; it is not an operation."""
        arrow = "  O->>DB: M09.append_events — the terminal state and its event in one transaction: succeeded"
        original = WALKTHROUGH.read_text()
        self.assertIn(arrow, original, "the arrow this test plants into has moved; update it")
        text = original.replace(arrow, "  O->>DB: write the terminal state into run_events", 1)
        with tempfile.TemporaryDirectory() as tmp:
            edited = Path(tmp) / "README.md"
            edited.write_text(text)
            r = run(str(CONTRACTS), str(edited))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("arrow names no operation" in l for l in walkthrough_fails(r.stdout)), r.stdout
        )


    def test_a_semicolon_in_a_sequence_diagram_fails(self):
        """mermaid reads `;` as the end of the statement, so the diagram stops rendering while
        every operation name in it stays correct. The name check alone passed three such diagrams."""
        arrow = "  O->>RN: M10.stop_box"
        original = WALKTHROUGH.read_text()
        self.assertIn(arrow, original, "the arrow this test plants into has moved; update it")
        with tempfile.TemporaryDirectory() as tmp:
            edited = Path(tmp) / "README.md"
            edited.write_text(original.replace(arrow, arrow + " — drain it; then", 1))
            r = run(str(CONTRACTS), str(edited))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("does not render" in l for l in walkthrough_fails(r.stdout)), r.stdout)

    def test_a_note_line_is_covered_not_only_an_arrow(self):
        """`Note over A,B: one; two` breaks a diagram exactly as a message line does."""
        note = "  Note over B: the access token is kept in memory only, never in storage (ADR 0009)"
        original = WALKTHROUGH.read_text()
        self.assertIn(note, original, "the note this test plants into has moved; update it")
        with tempfile.TemporaryDirectory() as tmp:
            edited = Path(tmp) / "README.md"
            edited.write_text(original.replace(note, note + "; and never logged", 1))
            r = run(str(CONTRACTS), str(edited))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("does not render" in l for l in walkthrough_fails(r.stdout)), r.stdout)

    def test_the_documented_escape_is_accepted(self):
        """The failure names `#59;` as the way to keep a semicolon, so it must not be refused."""
        arrow = "  O->>RN: M10.stop_box"
        original = WALKTHROUGH.read_text()
        with tempfile.TemporaryDirectory() as tmp:
            edited = Path(tmp) / "README.md"
            edited.write_text(original.replace(arrow, arrow + " — drain it#59; then", 1))
            r = run(str(CONTRACTS), str(edited))
        self.assertEqual([], walkthrough_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)

    def test_a_semicolon_outside_a_sequence_diagram_is_left_alone(self):
        """Only sequence diagrams are affected; a flowchart separates statements with `;` legally."""
        original = WALKTHROUGH.read_text()
        extra = "\n```mermaid\nflowchart LR\n  a --> b; b --> c\n```\n"
        with tempfile.TemporaryDirectory() as tmp:
            edited = Path(tmp) / "README.md"
            edited.write_text(original + extra)
            r = run(str(CONTRACTS), str(edited))
        self.assertEqual([], walkthrough_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)


if __name__ == "__main__":
    unittest.main()
