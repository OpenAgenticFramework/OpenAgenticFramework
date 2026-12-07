# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Draft pull requests run the light checks only; the heavy compose jobs run once a pull request is ready.

Read from ci.yml as text, the way test_heavy_job_serialisation.py reads it. Three claims:

- every heavy job (derived from its `runs-on`, never listed here) except the required Smoke CANNOT
  START on a draft, so a heavy job added later cannot quietly run on every push of unfinished work.
  Two mechanisms satisfy that and the test accepts either, because the invariant is what matters and
  not the means: a draft gate in the job's `if:`, or a `schedule`/`workflow_dispatch`-only condition,
  which is strictly stronger -- such a job never runs on a pull request at all. `first-run`,
  `repo-slice` and `factory` are dispatch-only on main today, which is why they need no draft gate.
  A step-level condition counts as neither: the job would still start;
- Smoke is a required check and a skipped job counts as passing, so Smoke is NOT skipped on a draft.
  Its first step fails on a draft, before any work, so a draft can never read green. Smoke is also
  no longer a heavy job -- it runs on a GitHub-hosted runner -- so it is exempt from the job-level
  gate by design and asserted separately here;
- `pull_request` lists `ready_for_review`. Without it, marking a draft ready starts no run and the
  draft's result stands for that head.
"""

import re
import unittest

from test_heavy_job_serialisation import REQUIRED_JOB, WORKFLOW, heavy_jobs, job_blocks  # noqa: E402

DRAFT_GATE = "(github.event_name != 'pull_request' || !github.event.pull_request.draft)"
#: Strictly stronger than the draft gate: such a job never starts on a pull request at all.
DISPATCH_ONLY = "(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')"
DRAFT_FAIL_IF = "if: ${{ github.event_name == 'pull_request' && github.event.pull_request.draft }}"
# `converted_to_draft`: ready -> draft -> ready on one head must not keep the earlier green Smoke.
NEEDED_TYPES = {"opened", "synchronize", "reopened", "ready_for_review", "converted_to_draft"}


def job_if(block: list[str]) -> str:
    """The job's own condition: an `if:` at job indentation, never a step's."""
    return " ".join(line.strip() for line in block if line.startswith("    if:"))


def cannot_start_on_a_draft(block: list[str]) -> bool:
    """Either protection will do. A dispatch-only job cannot be reached by a pull request event."""
    cond = job_if(block)
    return DRAFT_GATE in cond or DISPATCH_ONLY in cond


def ungated_heavy_jobs(text: str) -> list[str]:
    return sorted(name for name, block in heavy_jobs(text).items()
                  if name != REQUIRED_JOB and not cannot_start_on_a_draft(block))


def first_step(block: list[str]) -> list[str]:
    """The lines of the job's first step, from its `- name:` to the next one."""
    start = next(i for i, line in enumerate(block) if line.startswith("    steps:"))
    out: list[str] = []
    for line in block[start + 1:]:
        if line.strip().startswith("#"):
            continue  # a comment above the first step is not a step
        if line.startswith("    - ") and out:
            break
        out.append(line)
    return out


def smoke_fails_first_on_a_draft(text: str) -> bool:
    block = job_blocks(text)[REQUIRED_JOB]
    step = [line.strip() for line in first_step(block)]
    return (DRAFT_GATE not in job_if(block)
            and DRAFT_FAIL_IF in step and "exit 1" in step)


def pull_request_types(text: str) -> set[str]:
    m = re.search(r"^  pull_request:\n(?:    .*\n|\s*#.*\n)*?    types: \[([^\]]*)\]", text, re.M)
    if not m:
        return set()
    return {t.strip() for t in m.group(1).split(",") if t.strip()}


class DraftGate(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()

    def test_there_are_heavy_jobs_to_gate(self):
        """An empty set would make the next test pass on nothing.

        `smoke` is NOT among the heavy jobs: since the runner classification it is GitHub-hosted,
        so `heavy_jobs()` does not contain it. It is still the one heavy-ish job a pull request
        starts, and its draft behaviour is asserted on its own below -- by the step that fails,
        not by the job gate, because a skipped required check counts as passing.
        """
        self.assertGreaterEqual(len(heavy_jobs(self.text)), 3)
        self.assertNotIn(REQUIRED_JOB, heavy_jobs(self.text))
        self.assertIn(REQUIRED_JOB, job_blocks(self.text),
                      "the required check must still exist to be gated at all")

    def test_every_other_heavy_job_skips_on_a_draft(self):
        self.assertEqual(ungated_heavy_jobs(self.text), [])

    def test_smoke_fails_on_a_draft_rather_than_skipping(self):
        self.assertTrue(smoke_fails_first_on_a_draft(self.text))

    def test_marking_ready_starts_a_run(self):
        self.assertEqual(NEEDED_TYPES - pull_request_types(self.text), set())

    def test_the_checks_can_fail(self):
        # Negative controls: each reader reports the fault it exists for.
        # Removing EITHER protection from one job must surface that job, or the test is asserting
        # a disjunction it cannot see the halves of.
        self.assertEqual(len(ungated_heavy_jobs(self.text.replace(" && " + DISPATCH_ONLY, "", 1))), 1)
        gated = self.text.replace(" && " + DISPATCH_ONLY, " && " + DRAFT_GATE, 1)
        self.assertEqual(ungated_heavy_jobs(gated), [],
                         "a draft gate alone must still satisfy the invariant")
        self.assertEqual(len(ungated_heavy_jobs(self.text.replace(" && " + DISPATCH_ONLY, "", 3))), 3)
        # A gate written on a step is not a job gate: the job would still start on a draft.
        self.assertEqual(job_if(["    steps:", "    - name: x", "      if: ${{ " + DRAFT_GATE + " }}"]), "")
        self.assertFalse(smoke_fails_first_on_a_draft(self.text.replace(DRAFT_FAIL_IF, "if: ${{ false }}", 1)))
        no_ready = self.text.replace(", ready_for_review", "", 1)
        self.assertIn("ready_for_review", NEEDED_TYPES - pull_request_types(no_ready))
        no_back = self.text.replace(", converted_to_draft", "", 1)
        self.assertIn("converted_to_draft", NEEDED_TYPES - pull_request_types(no_back))


if __name__ == "__main__":
    unittest.main()
