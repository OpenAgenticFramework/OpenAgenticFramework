# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The teardown a kept stack writes must be runnable (glue#432).

It used to be `docker compose -p <project> <every -f> down -v --remove-orphans` sourcing
`stack.env`, and it could not run. Compose interpolates every `${VAR}` in every file it is handed;
`stack.env` carries a hand-maintained list and the phase 3 overlays reference far more. It died on
the first missing one and left every container up.

**Textual order is not execution order.** The placement tests below read the script's text, so a
call inside a branch that never runs would satisfy them. What they catch is the regression that
actually happened -- the generator drifting back to the end of a successful install -- and the proof
that the early call executes is a recorded run of the script's own prefix with `OAF_FIRSTRUN_KEEP=1`
against a throwaway `HOME`, which writes a parseable `teardown.sh` naming the project. That run is
in the pull request; it is not something a unit test here can do without a daemon.

**What these tests can and cannot do.** They read the generator's text and reconstruct the script it
writes, which catches a quoting slip, a missing guard and the old command coming back. They cannot
catch Docker's label semantics, an external volume, a race, or the real exit status -- that needs a
daemon, and the PR records a run against a real labelled stack plus a planted fault.
"""

import re
import shlex
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "first_run.sh"


def _generator_block(text: str) -> str:
    i = text.index('> "$KEEP_DIR/teardown.sh"')
    return text[text.rindex("{\n", 0, i) : i]


def _generated(block: str) -> str:
    """The teardown as written, from the generator's own printf lines.

    It renders each ``printf`` the way the shell would: the FORMAT with the argument substituted,
    not the argument alone. Two bugs in this helper have already hidden a malformed line, which is
    why it is spelled out here rather than kept terse.

    * It first kept only group 1 of a two-group regex, dropping every double-quoted line -- exactly
      the set that expands at generation time, and so the set most likely to be malformed.
    * It then took the bare argument and discarded the format, so ``printf 'p=%q\\n' "$PROJECT"``
      came out as ``oaf-td2`` instead of ``p=oaf-td2``. Running the result is what found that: the
      probe failed with "command not found" on a line the real generator writes correctly.
    """
    out = []
    for m in re.finditer(r"printf '(?P<fmt>[^']*)' (?P<arg>.+)", block):
        fmt, arg = m.group("fmt"), m.group("arg").strip()
        try:
            value = shlex.split(arg)[0]
        except ValueError:  # pragma: no cover - a quoting slip is what we are looking for
            value = arg
        if "%q" in fmt:
            value = "PLANTED_PROJECT"  # the generator quotes it; the probe needs a literal
        out.append(fmt.replace("\\n", "").replace("%s", value).replace("%q", value))
    return "\n".join(out) + "\n"


def _calls_writer(line: str) -> bool:
    """A call to the writer, however it is spelled -- bare, with arguments, any indentation.

    The first version of this compared the stripped line to the exact string, so
    `write_teardown "$PROJECT"` would have been invisible to it and the ordering assertions would
    have passed over a call they could not see.
    """
    stripped = line.strip()
    if stripped.startswith("#"):
        return False
    return bool(re.match(r"write_teardown(\s|$)", stripped)) and "()" not in stripped


class TeardownGenerator(unittest.TestCase):
    def setUp(self) -> None:
        self.text = SCRIPT.read_text()
        self.block = _generator_block(self.text)
        self.body = _generated(self.block)

    def test_the_teardown_does_not_run_docker_compose(self) -> None:
        """The whole defect: compose had to interpolate variables the kept settings do not carry."""
        self.assertNotIn("docker compose", self.body)

    def test_the_teardown_does_not_depend_on_the_kept_settings(self) -> None:
        """Nothing it does needs a value, so it must not require one to be present."""
        self.assertNotIn("stack.env", self.body)

    def test_containers_and_networks_are_removed_under_the_project_filter(self) -> None:
        """Each removal must run under the filter, not merely mention it somewhere."""
        self.assertIn('f="label=com.docker.compose.project=$p"', self.body)
        for listing in ("ps -aq --filter \"$f\"", "network ls -q --filter \"$f\""):
            self.assertIn(listing, self.body, f"nothing lists {listing}")
        self.assertIn("docker rm -fv", self.body)
        self.assertIn("docker network rm", self.body)

    def test_containers_are_stopped_before_they_are_removed(self) -> None:
        """``compose down`` stops a container before removing it; a force-remove does not."""
        self.assertIn("docker stop", self.body)
        self.assertLess(
            self.body.index("docker stop"), self.body.index("docker rm -fv"), "removed before stop"
        )

    def test_volumes_are_left_unless_asked_for(self) -> None:
        """**The data-loss guard.** A label sweep cannot tell a project volume from one a config
        declares external -- ``compose down -v`` can, and leaves it. So the default lists them."""
        self.assertIn("want_volumes", self.body)
        self.assertIn("--volumes", self.body)
        remove = self.body.index("docker volume rm")
        guard = self.body.index('if [ "$want_volumes" = 1 ]')
        self.assertLess(guard, remove, "volumes are removed outside the opt-in")

    def test_a_query_that_could_not_run_is_not_an_empty_answer(self) -> None:
        """The failure this guard exists for: three failed queries read as "nothing is left"."""
        self.assertIn("UNREADABLE", self.body)
        self.assertIn("so this proves nothing", self.body)

    def test_the_read_back_fails_on_anything_remaining(self) -> None:
        """``docker rm -f`` exits 0 for a container already gone (rc=0, "No such container" on
        stderr), so its status says nothing about whether the stack is."""
        self.assertIn('!= "0000"', self.body)
        self.assertIn("teardown did not finish", self.body)

    def test_the_workflow_box_image_is_removed_and_read_back(self) -> None:
        """A test install's locally built workflow box image (glue#506) goes with the stack, found
        by its project label, and a query that could not run stops the teardown."""
        self.assertIn('label=org.openagenticframework.firstrun-project=$p', self.body)
        self.assertIn('could not list images of $p', self.body)
        self.assertIn('imgsleft=$(count image ls -q --filter "$fi_")', self.body)
        self.assertIn('"$imgsleft"; do', self.body)

    def test_the_project_name_is_emitted_quoted(self) -> None:
        """It is the one value baked in at generation time, so it is the one that could inject."""
        self.assertRegex(self.block, r"printf 'p=%q\\n'")

    def test_the_generated_teardown_is_valid_shell(self) -> None:
        """A quoting slip in a printf generator is invisible until somebody runs it."""
        self.assertIn("docker stop", self.body, "the body did not come out of the printf lines")
        done = subprocess.run(["bash", "-n", "-"], input=self.body, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_writer_is_defined_before_it_is_called(self) -> None:
        """A function called before its definition is a runtime failure `bash -n` cannot see.

        This is not hypothetical: the first version of the early write put the call at line 291 and
        the definition at 294, which parses cleanly and dies with `write_teardown: command not
        found`. A syntax check is the wrong instrument for an ordering fault, so the ordering gets
        its own assertion.
        """
        lines = SCRIPT.read_text().splitlines()
        defined = [i for i, l in enumerate(lines, 1) if re.match(r"write_teardown\(\)\s*\{", l)]
        called = [i for i, l in enumerate(lines, 1) if _calls_writer(l)]
        self.assertEqual(len(defined), 1, "exactly one definition")
        self.assertTrue(called, "the writer is called somewhere")
        self.assertLess(defined[0], min(called), "defined before it is called")

    def test_the_teardown_is_written_before_the_stack_is_brought_up(self) -> None:
        """The failure path is the path that needs the teardown, so it cannot be written last.

        It used to be written at the end of a successful install. A phase 3 install whose own suite
        failed therefore left a kept stack of 31 containers, a keep directory holding `stack.env`
        and no way to remove any of it; they were cleaned by hand (22 Nov 2026). Nothing required
        the late placement -- the only value baked in is the project name, and the body finds
        everything by the labels compose sets, which answer for a partial stack as well as a whole
        one.
        """
        lines = SCRIPT.read_text().splitlines()
        called = min(i for i, l in enumerate(lines, 1) if _calls_writer(l))
        ups = [i for i, l in enumerate(lines, 1)
               if re.search(r"\bup\s+-d\b", l) and not l.lstrip().startswith("#")]
        self.assertTrue(ups, "the script brings a stack up somewhere")
        self.assertLess(called, min(ups),
                        "the teardown is written before anything is brought up")

    def test_the_teardown_is_generated_in_exactly_one_place(self) -> None:
        """Two writers would drift, and the second would silently win."""
        text = SCRIPT.read_text()
        # Any redirect spelling, not one: `>"${KEEP_DIR}/teardown.sh"` is the same writer.
        writes = re.findall(r">\s*\"?\$\{?KEEP_DIR\}?/teardown\.sh\"?", text)
        self.assertEqual(len(writes), 1, f"one generation site, found {len(writes)}")
        self.assertEqual(len(re.findall(r"chmod \+x\s+\"?\$\{?KEEP_DIR\}?/teardown\.sh", text)), 1)

    def test_the_kept_settings_say_what_they_are_not_enough_for(self) -> None:
        """So the next person does not rediscover this by running a command that cannot work."""
        i = self.text.index("Settings of the kept stack")
        self.assertIn("NOT sufficient", self.text[i : i + 600])


if __name__ == "__main__":
    unittest.main()
