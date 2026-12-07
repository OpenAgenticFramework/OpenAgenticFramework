# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""tests/exit/phase4_lines.py: one exit line's verdict from a junit record (OpenAgenticFramework#85).

A line is PASS only when every one of its tests ran and passed; a skip or a missing test is NOT RUN,
and a failure anywhere wins.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tests" / "exit" / "phase4_lines.py"

RECORD = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="t" name="test_ok_a"/>
  <testcase classname="t" name="test_ok_b"/>
  <testcase classname="t" name="test_failed"><failure message="AssertionError: oaf-api#534: not served&#10;more">x</failure></testcase>
  <testcase classname="t" name="test_errored"><error message="fixture broke">x</error></testcase>
  <testcase classname="t" name="test_skipped"><skipped message="exit run only"/></testcase>
</testsuite></testsuites>
"""


class Phase4LinesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.junit = Path(self.dir.name) / "junit.xml"
        self.junit.write_text(RECORD)

    def tearDown(self) -> None:
        self.dir.cleanup()

    def line(self, *tests: str, junit: Path | None = None) -> tuple[int, str]:
        done = subprocess.run([sys.executable, "-I", str(SCRIPT), str(junit or self.junit), *tests],
                              capture_output=True, text=True, timeout=30)
        return done.returncode, done.stdout.strip()

    def test_every_test_passed_is_pass(self) -> None:
        self.assertEqual(self.line("test_ok_a", "test_ok_b"), (0, "PASS"))

    def test_a_failure_is_fail_with_its_first_line(self) -> None:
        rc, out = self.line("test_ok_a", "test_failed")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "FAIL -- test_failed: AssertionError: oaf-api#534: not served")

    def test_an_error_is_fail(self) -> None:
        rc, out = self.line("test_errored")
        self.assertEqual((rc, out), (1, "FAIL -- test_errored: fixture broke"))

    def test_a_skip_is_not_run_and_fails(self) -> None:
        self.assertEqual(self.line("test_ok_a", "test_skipped"), (1, "NOT RUN -- test_skipped: exit run only"))

    def test_a_missing_test_is_not_run_and_fails(self) -> None:
        self.assertEqual(self.line("test_ok_a", "test_absent"),
                         (1, "NOT RUN -- test_absent: the test is not in the record"))

    def test_a_failure_wins_over_an_earlier_not_run(self) -> None:
        rc, out = self.line("test_skipped", "test_failed")
        self.assertEqual(rc, 1)
        self.assertTrue(out.startswith("FAIL -- test_failed"), out)

    def test_no_record_is_not_run(self) -> None:
        rc, out = self.line("test_ok_a", junit=Path(self.dir.name) / "absent.xml")
        self.assertEqual((rc, out), (1, "NOT RUN -- no readable junit record (FileNotFoundError)"))

    def test_the_exit_run_names_tests_that_exist(self) -> None:
        """Every test phase4.sh reads from the record is defined in the suite: a renamed test would
        otherwise turn its line into a NOT RUN nobody can explain."""
        script = (ROOT / "tests" / "exit" / "phase4.sh").read_text()
        suite = (ROOT / "tests" / "integration" / "test_phase4_workflows.py").read_text()
        import re
        named = set(re.findall(r"\b(test_[a-z0-9_]+)\b", script))
        named -= {"test_phase4_workflows", "test_phase4_workflows_live"}
        self.assertGreaterEqual(len(named), 6, named)
        for test in sorted(named):
            self.assertIn(f"def {test}(", suite, test)

    def test_line_two_is_mattermost_only_and_telegram_is_never_a_pass(self) -> None:
        """Scope decision on glue#85 (2026-11-26): line 2 reads the Mattermost test alone, and the
        Telegram case (oaf-api#534) is printed as its own NOT IN SCOPE line, after the four lines
        and outside the loop that decides the exit status, with no way to print PASS."""
        import re
        script = (ROOT / "tests" / "exit" / "phase4.sh").read_text()
        [line2] = re.findall(r"line2=\$\(junit_line ([^)]*)\)", script)
        self.assertEqual(line2.split(), ["test_restart_during_approval_answered_from_mattermost"])
        loop_end = script.index('[ "${!v}" = PASS ] || bad=1\ndone\n')
        [telegram] = [ln for ln in script.splitlines() if ln.startswith("echo \"EXIT-LINE telegram-approval")]
        self.assertGreater(script.index(telegram), loop_end, "printed inside the deciding loop")
        self.assertIn("EXIT-LINE telegram-approval: NOT IN SCOPE -- oaf-api#534", telegram)
        self.assertNotIn("PASS", telegram)
        self.assertNotIn("bad=", telegram)
        # And what it prints, with the Telegram test passing, PASS-shaped or not: the telegram
        # block of the script run under bash with junit_line stubbed.
        start = script.index('telegram_seen="the install did not reach the suite"')
        block = script[start:script.index("\nfi\n", start) + 4]
        for stub in ("PASS", "FAIL -- test_x: PASS expected"):
            out = subprocess.run(
                ["bash", "-c", f"junit_line() {{ echo '{stub}'; }}; INSTALLED=1\n{block}\n{telegram}"],
                capture_output=True, text=True, check=True).stdout
            self.assertTrue(out.startswith("EXIT-LINE telegram-approval: NOT IN SCOPE"), out)
            self.assertNotIn("PASS", out, out)
        # What its test did is read for information only, and only into telegram_seen.
        uses = [ln.strip() for ln in script.splitlines()
                if "test_restart_during_approval_answered_from_telegram" in ln and "#" not in ln[:3]]
        self.assertTrue(uses and all(u.startswith("telegram_seen=") for u in uses), uses)


if __name__ == "__main__":
    unittest.main()
