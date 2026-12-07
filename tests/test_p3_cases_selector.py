# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""`OAF_P3_CASES` runs named phase 3 checks instead of all twelve, for reproducing one failure
against a kept stack without a seventy-minute pass.

**A selection is not the exit gate**, and the only defences that survive a reader who is not looking
are the ones a machine cannot miss. The first version of this had banners on stdout and nothing else:
pytest still printed `PASSED`, the junit was still an ordinary green suite at the gate's own path,
and an exit-code check still saw `0`. So a partial run now writes `junit-partial.xml` and exits `75`
whatever pytest said.

The parsing half is **executed**, not described: the `case` guard and the `grep` are lifted out of
`scripts/first_run.sh` by text and run under `bash` for each input, so these assertions fail if the
real validation changes shape. What they do NOT cover: they never run `first_run.sh` itself, so they
say nothing about whether the surrounding script still reaches this block, and nothing about pytest's
own `-k` behaviour once a name is accepted.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "first_run.sh"
SUITE = "tests/integration/test_phase3_exit.py"


class TheSelectorRefusesWhatIsNotACheckName(unittest.TestCase):
    """The `case` guard and the anchored `grep`, lifted from the script and run for real."""

    @classmethod
    def setUpClass(cls) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        guard = re.search(r"      case \"\$c\" in\n(?:.*\n)*?      esac\n", text)
        assert guard, "the OAF_P3_CASES case guard is no longer in scripts/first_run.sh"
        cls.guard = guard.group(0)
        needle = 'grep -qE "^def test_${c}\\(" ' + SUITE
        assert needle in text, (
            "the anchored grep for a case name is no longer in scripts/first_run.sh; "
            "it must stay anchored and keep the opening parenthesis"
        )
        cls.grep = needle

    def run_guard(self, value: str) -> subprocess.CompletedProcess[str]:
        """The real guard, for one case value. `fail` is stubbed to exit 9."""
        script = (
            "set -u\n"
            'fail() { echo "FAIL: $*" >&2; exit 9; }\n'
            f'c={value!r}\n'.replace("'", '"', 2) + self.guard + "echo ACCEPTED\n"
        )
        return subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True, cwd=ROOT, timeout=30
        )

    def test_a_plain_check_name_is_accepted(self) -> None:
        self.assertIn("ACCEPTED", self.run_guard("assistant_runs_a_package_tool").stdout)

    def test_a_regex_metacharacter_is_refused_as_a_name_not_reported_as_unknown(self) -> None:
        """`.` and `.*` would otherwise reach grep and match a different check's name."""
        for bad in ("assistant_.*", "assistant_runs_a_package_too.", "^assistant", "a[b]c"):
            got = self.run_guard(bad)
            self.assertEqual(got.returncode, 9, f"{bad!r} was not refused: {got.stdout}")
            self.assertIn("is not a check name", got.stderr, bad)

    def test_whitespace_and_dashes_and_globs_are_refused(self) -> None:
        for bad in ("foo bar", "foo\tbar", "-k", "*", "foo/bar", "foo;rm", "1abc", ""):
            got = self.run_guard(bad)
            self.assertEqual(got.returncode, 9, f"{bad!r} was not refused: {got.stdout}")

    def test_the_grep_is_anchored_and_requires_the_parenthesis(self) -> None:
        """A name mentioned only in a comment or a string must not validate.

        setUpClass asserts the exact text is present, so reaching here is the assertion; this
        records what it is for.
        """
        self.assertIn("^def test_", self.grep)
        self.assertTrue(self.grep.endswith(SUITE), self.grep)


class APartialRunCannotLookLikeTheGate(unittest.TestCase):
    """Two of the three defences are machine-visible; the banners are the third, not the first."""

    def source(self) -> str:
        return SCRIPT.read_text(encoding="utf-8")

    def test_a_partial_run_exits_seventy_five(self) -> None:
        text = self.source()
        at = text.index('if [ "$P3_PARTIAL" = 1 ]; then')
        self.assertIn("exit 75", text[at : at + 1200], "a partial run can still exit 0")

    def test_a_partial_run_writes_a_different_junit(self) -> None:
        text = self.source()
        self.assertIn('P3_JUNIT="$P4_DIR/junit-partial.xml"', text)
        # Scoped to the phase 3 invocation: other suites in this script write $P4_DIR/junit.xml
        # legitimately, and asserting over the whole file reported their line as this one's fault.
        # Anchored on the phase 3 suite invocation itself. Slicing from the first
        # `if [ "$SUITE" = phase3 ]` caught an earlier, unrelated phase 3 block.
        at = text.index('P3_LOG="${OAF_P3_LOG:')
        # Anchored on the CALL, not the bare filename: a comment above this block mentions
        # check_lines.py, and slicing on that truncated the block before the code under test --
        # which is the "slicing source on a literal" trap, caused by my own prose.
        block = text[at : text.index("python3 -I tests/exit/check_lines.py", at)]
        self.assertIn('--junitxml="$P3_JUNIT"', block)
        self.assertNotIn('--junitxml="$P4_DIR/junit.xml"', block,
                         "phase 3's junit path is hard-coded, so a partial run overwrites the gate's")

    def test_a_value_naming_no_check_is_refused(self) -> None:
        """`-k ""` would run everything and label the result partial, the worst of both."""
        self.assertIn("is set but names no check", self.source())

    def test_the_exit_line_check_still_runs_for_a_full_run(self) -> None:
        text = self.source()
        self.assertIn('python3 -I tests/exit/check_lines.py "$P3_JUNIT"', text)

    def test_the_comment_no_longer_promises_a_line_per_check_beside_a_skip(self) -> None:
        """The promise sits beside the call that keeps it, not beside the branch that skips it."""
        text = self.source()
        promise = text.index("One line per exit check, PASS, FAIL or NOT RUN")
        partial = text.index('if [ "$P3_PARTIAL" = 1 ]; then')
        self.assertGreater(promise, partial,
                           "the promise is above the partial branch, which does not keep it")
