# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the phase 3 exit run's two helpers (glue#79): tests/exit/check_no_secret.py,
which exit line 3 rests on, and tests/exit/check_lines.py, which turns the suite's junit record
into exit lines. No stack. Run from the repository root:

    python3 -I -m unittest discover -s tests -v
"""

import base64
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tests" / "exit" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


secret_scan = _load("check_no_secret")
lines = _load("check_lines")
once = _load("exactly_once")
TOKEN = "ghp-PLANTED-unit"


class CheckNoSecret(unittest.TestCase):
    def test_each_form_is_found(self) -> None:
        for name, form in secret_scan.forms(TOKEN).items():
            self.assertIn(name, secret_scan.scan({"log": f"x {form} y"}, [TOKEN])["log"])

    def test_basic_header_form(self) -> None:
        header = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        self.assertIn("basic:x-access-token", secret_scan.scan({"h": header}, [TOKEN])["h"])

    def test_clean_text_has_no_hit(self) -> None:
        self.assertEqual(secret_scan.scan({"log": "nothing secret here"}, [TOKEN]), {})

    def test_negative_control_reports_both_plants(self) -> None:
        self.assertEqual(set(secret_scan.planted_control(TOKEN)), {"planted log", "planted header"})

    def test_short_secret_refused(self) -> None:
        with self.assertRaises(ValueError):
            secret_scan.scan({"t": "abc"}, ["abc"])


class CheckLines(unittest.TestCase):
    def _run(self, cases: str) -> tuple[int, str]:
        import contextlib
        import io
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False) as f:
            f.write(f'<testsuites><testsuite>{cases}</testsuite></testsuites>')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lines.main(["check_lines.py", f.name])
        Path(f.name).unlink()
        return rc, out.getvalue()

    def test_all_passed_is_zero(self) -> None:
        cases = "".join(f'<testcase name="{t}"/>' for t in lines.LINES.values())
        rc, out = self._run(cases)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count(": PASS"), len(lines.LINES))

    def test_skipped_is_not_run_and_fails(self) -> None:
        tests = list(lines.LINES.values())
        cases = "".join(f'<testcase name="{t}"/>' for t in tests[1:])
        cases += f'<testcase name="{tests[0]}"><skipped message="NOT RUN: no key"/></testcase>'
        rc, out = self._run(cases)
        self.assertEqual(rc, 1)
        self.assertIn("NOT RUN -- NOT RUN: no key", out)

    def test_missing_test_is_not_run(self) -> None:
        rc, out = self._run("")
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("NOT RUN"), len(lines.LINES))

    def test_failure_fails(self) -> None:
        tests = list(lines.LINES.values())
        cases = "".join(f'<testcase name="{t}"/>' for t in tests[1:])
        cases += f'<testcase name="{tests[0]}"><failure message="boom"/></testcase>'
        rc, out = self._run(cases)
        self.assertEqual(rc, 1)
        self.assertIn("FAIL -- boom", out)

    def test_every_line_names_a_test_in_the_suite(self) -> None:
        # A line whose test was renamed or never written is NOT RUN on every pass: it fails the
        # run, but only after a full install. Caught here, with no stack.
        suite = (ROOT / "tests" / "integration" / "test_phase3_exit.py").read_text()
        missing = [t for t in lines.LINES.values() if f"\ndef {t}(" not in suite]
        self.assertEqual(missing, [])
        self.assertIn("orchestrator_killed_while_waiting_tool_runs_once", lines.LINES)


class ExactlyOnce(unittest.TestCase):
    """Check 8's verdict, including the shape a duplicated write really has at the forge."""

    ONE = {"completed calls": 1, "forge lookups": 1, "forge creations": 1, "pull requests": 1}
    SPENT = [("pact_1", "tool_approval", "approved", "git.open_pull_request", True)]

    def test_exactly_once_passes(self) -> None:
        self.assertIsNone(once.verdict(self.ONE, self.SPENT, "pact_1"))

    def test_asking_for_twice_fails_on_a_single_write(self) -> None:
        # The negative control: the same counts against WRITES = 2.
        self.assertIn("exactly 2 time(s)", once.verdict(self.ONE, self.SPENT, "pact_1", writes=2))

    def test_a_repeated_tool_fails_though_the_forge_holds_one_pull_request(self) -> None:
        # The tool returns the existing pull request on its second run: one creation, one pull
        # request, and two lookups. Counting only creations would pass this.
        twice = {**self.ONE, "forge lookups": 2, "completed calls": 2}
        self.assertIn("forge lookups", once.verdict(twice, self.SPENT, "pact_1"))
        self.assertIn("forge lookups", once.verdict({**self.ONE, "forge lookups": 2}, self.SPENT, "pact_1"))

    def test_a_write_that_never_ran_fails(self) -> None:
        never = dict.fromkeys(self.ONE, 0)
        self.assertIsNotNone(once.verdict(never, self.SPENT, "pact_1"))

    def test_an_unspent_or_extra_approval_fails(self) -> None:
        unspent = [self.SPENT[0][:4] + (False,)]
        self.assertIsNotNone(once.verdict(self.ONE, unspent, "pact_1"))
        extra = self.SPENT + [("pact_2", "unknown_outcome", "open", "git.open_pull_request", False)]
        self.assertIsNotNone(once.verdict(self.ONE, extra, "pact_1"))

    def test_a_missing_count_fails(self) -> None:
        partial = {k: v for k, v in self.ONE.items() if k != "forge lookups"}
        self.assertIn("not counted", once.verdict(partial, self.SPENT, "pact_1"))


if __name__ == "__main__":
    unittest.main()
