# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""#262: this repository runs `docker compose up --wait`, and the control for it is wired in.

`up -d` returns 0 once the containers are created, so for as long as every call site here used it,
nothing in this repository could see a one-shot that no service waits for -- the shape of #259,
which this repository shipped and which another repository's install tests found. The measurement
now lives on the second `up` of `scripts/smoke.sh`, and the control that the flag can still fail
lives in `scripts/check_up_wait.sh`, run by the same job just before it.

These assertions are here, in the unit suite that the `Compose drift` job runs, and deliberately
not in either of those files. A guard that lives inside its subject is removed by the same edit
that removes the subject: `check_up_wait.sh` cannot notice that the workflow stopped calling it,
and `smoke.sh` cannot notice that its own `--wait` was tidied back to `-d`. Two jobs, so one edit
cannot take both -- `Smoke (docker compose)` takes the measurement, `Compose drift` says the
measurement is still being taken.

What these do NOT cover, so that a reader does not over-credit them:

- They never run Compose. They say nothing about whether `up --wait` still fails on a dangling
  one-shot on any particular host; that is `scripts/check_up_wait.sh`, in the other job.
- They say nothing about whether the generated `compose.yaml` is free of such a one-shot. That is
  `OneShotsAreWaitedFor` in `test_release_manifest.py`, which asserts it over the emitted text.
- They are text properties of three files. A call site moved into a helper script they do not read
  would pass them while changing what runs.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SMOKE = ROOT / "scripts" / "smoke.sh"
FIRST_RUN = ROOT / "scripts" / "first_run.sh"
CONTROL = ROOT / "scripts" / "check_up_wait.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"

CONTROL_PATH = "scripts/check_up_wait.sh"

# `docker compose <option> ... up <flags>` on one line.
#
# An option is required before `up`, and that is what separates an invocation from a sentence about
# one: both scripts fail with messages reading `fail "docker compose up (attempt $attempt)"` and
# `fail "second docker compose up"`, which an unanchored pattern counts as call sites -- it did,
# and that is what this line is for. Every real invocation in these scripts names its project with
# `-p`. The cost of the anchor, stated rather than discovered later: a bare `docker compose up`
# with no options at all would not be seen by any function here.
#
# `up` must itself be followed by a flag. Both scripts carry lines whose real invocation is `down`
# and whose failure message ends `"stopping for the second up"`, where an `up` matched as a bare
# word is the one in the message. `up` is lower case here, so `$UP_TIMEOUT_S` is not a match.
#
# The limit this leaves, written down rather than found later: an invocation with no flag at all --
# `docker compose -p x up` -- is matched by nothing here. That form attaches to the containers and
# never returns, so it would hang the job rather than weaken it, and this file does not claim to
# catch it.
_UP = re.compile(r"docker compose\s+-\S*.*?\bup\s+(?P<flags>-\S*.*)$")


def _code_lines(text: str) -> list[str]:
    """Every line that is not wholly a comment.

    Comments are dropped because this file's own subject is discussed in prose in all three
    scripts: the sentence explaining why a call site keeps `-d` contains the string `up --wait`,
    and a check that counted it would read the explanation as the thing explained.
    """
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


def compose_up_flags(text: str) -> list[str]:
    """The flag text of every `docker compose ... up` invocation, comments excluded."""
    out = []
    for line in _code_lines(text):
        found = _UP.search(line)
        if found:
            out.append(found.group("flags"))
    return out


def up_invocations_that_wait(text: str) -> list[str]:
    return [f for f in compose_up_flags(text) if "--wait" in f.split()]


def up_invocations_with_d(text: str) -> list[str]:
    """Every `up -d` invocation.

    Counted, because asking only whether a `--wait` survives somewhere is an existential claim and
    a round showed what it costs: `smoke.sh` has two `--wait` call sites, so reverting the
    load-bearing one on its own left the other matching and the assertion green. The number of
    deliberate `-d` sites is a fact about the file that a revert moves in the opposite direction.
    """
    return [f for f in compose_up_flags(text) if "-d" in f.split()]


def d_sites_without_their_reason(text: str, window: int = 12) -> list[str]:
    """`up -d` invocations with no `#262` among the comment lines just above them.

    #262 asks that a call site kept on `-d` say which question it answers and which it does not.
    An earlier version of this file asked only whether `#262` appeared anywhere in the file, which
    a round pointed out is satisfied by the marker sitting against something else entirely. Tying
    it to the call site is the part that means anything.

    A window rather than the contiguous block directly above, because in both scripts the comment
    heads a retry loop and the invocation is three lines into it.

    The limit, so this is not over-credited: ANY `#262` in the window satisfies it, including one
    written about a different invocation that happens to sit within twelve lines. The reachable
    instance of that is a `--wait` site reverted next to its own explanation, and the count
    assertion above is what catches that one, not this.
    """
    lines = text.splitlines()
    out = []
    for i, line in enumerate(lines):
        if line.lstrip().startswith("#"):
            continue
        found = _UP.search(line)
        if not found or "-d" not in found.group("flags").split():
            continue
        above = "\n".join(
            above_line for above_line in lines[max(0, i - window):i]
            if above_line.lstrip().startswith("#"))
        if "#262" not in above:
            out.append(found.group("flags"))
    return out


def steps_running(workflow_text: str, script_path: str) -> list[str]:
    """The `run:` lines of the workflow that invoke `script_path`, comments excluded.

    The `run:` is required, not just the pathname: a round found that a line mentioning the script
    anywhere -- a `name:`, an `env:` value, a `with:` argument -- satisfied the earlier version,
    which would have reported a step that runs nothing as a step that runs the control.

    The limit this leaves: a block form (`run: |` with the command on a later line) is not
    recognised, and would read here as the control being unwired. That direction is safe -- it
    fails rather than passing -- and the step this guards is a one-liner.
    """
    wanted = ("run:", "- run:")
    return [line.strip() for line in _code_lines(workflow_text)
            if script_path in line and line.strip().startswith(wanted)]


def control_fixtures(control_text: str) -> set[str]:
    """The fixtures the control actually brings up, read from its calls and not from its prose."""
    return set(re.findall(r"^\s*up_wait\s+(\w+)\b", control_text, re.MULTILINE))


def control_fixture_bodies(control_text: str) -> dict[str, str]:
    """Each fixture's compose document, read out of the heredoc that writes it."""
    pattern = re.compile(
        r'cat > "\$WORK/(?P<name>\w+)\.yaml" <<EOF\n(?P<body>.*?)\nEOF\n', re.DOTALL)
    return {m.group("name"): m.group("body") for m in pattern.finditer(control_text)}


class TheSmokeRunsUpWait(unittest.TestCase):
    """The measurement exists."""

    def setUp(self):
        self.smoke = SMOKE.read_text(encoding="utf-8")

    def test_the_smoke_has_an_up_that_waits(self):
        self.assertTrue(
            up_invocations_that_wait(self.smoke),
            "scripts/smoke.sh runs no `docker compose up --wait`, so nothing in this repository "
            "fails on the shape of #259: `up -d` returns 0 once the containers are created.",
        )

    def test_the_smoke_keeps_exactly_one_deliberate_minus_d(self):
        """The count, which an existential check cannot give.

        There is one `-d` call site in this file on purpose -- the first up. A second one means a
        `--wait` was reverted, and that is true even while another `--wait` survives elsewhere in
        the file and keeps the assertion above green.
        """
        self.assertEqual(len(up_invocations_with_d(self.smoke)), 1)

    def test_it_reports_one_of_two_wait_sites_reverted(self):
        """The negative control for the count, and the hole it closes.

        Reverting only the first of the two `--wait` invocations leaves the other matching, so the
        existential assertion stays green. The count does not.
        """
        one_reverted = self.smoke.replace("up --wait 2>&1", "up -d 2>&1", 1)
        self.assertTrue(up_invocations_that_wait(one_reverted))          # still green
        self.assertEqual(len(up_invocations_with_d(one_reverted)), 2)    # caught here

    def test_every_minus_d_site_here_says_why(self):
        self.assertEqual(d_sites_without_their_reason(self.smoke), [])

    def test_it_reports_a_smoke_whose_wait_was_tidied_away(self):
        """The negative control: the regression this exists for, put back by hand."""
        tidied = self.smoke.replace("up --wait", "up -d")
        self.assertEqual(up_invocations_that_wait(tidied), [])

    def test_the_pattern_sees_a_real_invocation_and_not_a_message_about_one(self):
        """The positive control for the reader above, which is the part that was wrong first.

        Without this, narrowing the pattern until the failure messages stopped matching would also
        have been a way to make every assertion in this file vacuous, and all of them would have
        gone green on the way.
        """
        seen = compose_up_flags(
            'x=$("$TO" "$T" docker compose -p "$P" "${files[@]}" up --wait 2>&1)\n'
            '  fail "docker compose up (attempt $attempt)"\n'
            '  fail "second docker compose up"\n'
        )
        self.assertEqual(seen, ['--wait 2>&1)'])

    def test_a_wait_written_only_in_a_comment_does_not_count(self):
        """The case a laxer check passes, and it is reachable: the comments here say `up --wait`.

        A check that searched the whole file would be satisfied by the sentence explaining why a
        call site keeps `-d` -- it would read the explanation as the thing explained, and would go
        on passing after every real invocation had been changed back.
        """
        commented = self.smoke.replace("up --wait", "up -d")
        commented += "\n# a later reader explains that `docker compose up --wait` is the strong one\n"
        self.assertEqual(up_invocations_that_wait(commented), [])


class TheFirstRunIsDeliberate(unittest.TestCase):
    """The call sites that keep `-d` are a decision, and #262 asks for each to say so."""

    def test_first_run_says_which_question_its_up_answers(self):
        """The marker must be AT the call site, not merely somewhere in the file."""
        self.assertEqual(
            d_sites_without_their_reason(FIRST_RUN.read_text(encoding="utf-8")), [],
            "scripts/first_run.sh keeps `up -d`; #262 asks that the reason be written at the call "
            "site, the way scripts/smoke.sh:197 does for `up -d` and a restart-looping listener.")

    def test_it_reports_a_reason_that_moved_away_from_its_call_site(self):
        """The negative control: the marker kept, the explanation no longer above the call."""
        text = FIRST_RUN.read_text(encoding="utf-8")
        stripped = "\n".join(
            line for line in text.splitlines()
            if not (line.lstrip().startswith("#") and "#262" in line))
        stripped += "\n# a note about #262 filed at the bottom of the file\n"
        self.assertEqual(len(d_sites_without_their_reason(stripped)), 1)


class TheControlIsWiredIn(unittest.TestCase):
    """The measurement is worth something only while the control still runs beside it."""

    def setUp(self):
        self.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_the_workflow_runs_the_control(self):
        self.assertTrue(
            steps_running(self.workflow, CONTROL_PATH),
            f"no job runs {CONTROL_PATH}, so nothing proves `up --wait` can still fail. A check "
            "that has only ever been green is the fault #262 was filed about.",
        )

    def test_it_reports_a_control_that_was_unwired(self):
        """The negative control. This is the edit the gate itself could never see."""
        unwired = "\n".join(
            line for line in self.workflow.splitlines() if CONTROL_PATH not in line)
        self.assertEqual(steps_running(unwired, CONTROL_PATH), [])

    def test_a_control_named_only_in_a_comment_does_not_count(self):
        commented = "\n".join(
            line for line in self.workflow.splitlines() if CONTROL_PATH not in line)
        commented += f"\n    # the control is {CONTROL_PATH}, run before the smoke\n"
        self.assertEqual(steps_running(commented, CONTROL_PATH), [])


class TheControlAsksBothDirections(unittest.TestCase):
    """A control that only asserts the failing half cannot tell a broken Compose from a working one."""

    def setUp(self):
        self.control = CONTROL.read_text(encoding="utf-8")

    def test_both_fixtures_are_brought_up(self):
        self.assertEqual(control_fixtures(self.control), {"dangling", "waited"})

    def test_the_two_fixtures_differ_only_in_the_dependency(self):
        """The property the control rests on, asserted over the documents it writes.

        If the two fixtures stopped differing in the completion dependency, the control would
        either fail permanently or pass vacuously, and its output would read the same either way.
        """
        bodies = control_fixture_bodies(self.control)
        self.assertEqual(set(bodies), {"dangling", "waited"})
        self.assertNotIn("service_completed_successfully", bodies["dangling"])
        self.assertIn("service_completed_successfully", bodies["waited"])
        # Same documents but for the dependency: strip it from the waited one and they must meet.
        stripped = bodies["waited"].replace(
            "\n    depends_on:\n      oneshot:\n        condition: service_completed_successfully", "")
        self.assertEqual(stripped, bodies["dangling"])

    def test_it_reports_a_control_reduced_to_its_failing_half(self):
        """The negative control: drop the half that proves a working install still passes."""
        halved = re.sub(r"^\s*up_wait\s+waited\b.*$", "", self.control, flags=re.MULTILINE)
        self.assertEqual(control_fixtures(halved), {"dangling"})


if __name__ == "__main__":
    unittest.main()
