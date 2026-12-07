# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Which runner a job asks for follows from what the job does, not from who edited it last.

The rule, from the owner on 2026-11-30: a job that drives a browser, or that is long, runs on
the runner host (`[self-hosted, heavy]`). Everything small and simple runs on a GitHub-hosted runner,
where it gets its own virtual machine and waits for nobody.

Both halves are asserted, because each fails in its own direction:

- a browser or long job on a hosted runner is a job sized for a Ryzen 7 with 31 GB, moved onto four
  shared vCPUs with about 14 GB of disk, in the one case nobody validated -- every such job here is
  `schedule`/`workflow_dispatch` only, so the first anyone would learn of it is a nightly;
- a small job on the runner host queues behind up to five and a half hours of chaos for no reason, which
  is the waiting the move to hosted runners exists to remove.

This lives in its own file rather than inside `test_heavy_job_serialisation.py`, which asserts the
lane shape: a guard colocated with its subject is removed by the same edit.

A job with no `timeout-minutes` is GitHub's default of 360, not zero. The rule reads the DECLARED
timeout, which is the author's statement of how long the job is meant to take -- and every job
classified heavy here declares one. A small job that silently grows past the threshold without its
timeout being raised is not something this file can see; its own timeout is what would catch it.
"""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_heavy_job_serialisation import (  # noqa: E402
    HEAVY_LABEL, job_blocks, runs_on_labels, workflow_files,
)

#: At or above this many declared minutes a job is long, and belongs on the runner host.
LONG_MINUTES = 30
#: The compose projects name their browser container `<project>-browser`; a job that removes or
#: starts one drives a browser. Checked against the engines' own names too -- see the control.
_BROWSER = re.compile(r"-browser\b|playwright|chromium|webdriver", re.IGNORECASE)
_TIMEOUT = re.compile(r"^    timeout-minutes: *(\d+)", re.MULTILINE)
_RUNS_ON = re.compile(r"^    runs-on: *(.+)$", re.MULTILINE)

#: The classification as it stands, named as a CONTROL on the readers and not as the rule. A parser
#: that has stopped seeing `runs-on` would otherwise report nothing misplaced and pass everything.
HEAVY_JOBS = {
    "chaos.yml:chaos", "chaos.yml:workflow-chaos",
    "ci.yml:first-run", "ci.yml:repo-slice", "ci.yml:factory",
    "release-gate.yml:gate", "release-gate.yml:topology",
    "propose-release.yml:propose", "upgrade.yml:upgrade",
    # A whole install and a live model, and the provider key lives on the heavy host only.
    "assistant-bench.yml:bench",
}


def _code(block: list[str]) -> str:
    """The job's lines without comments, so a comment naming a browser does not classify a job.

    `smoke` was misread as a browser job exactly once this way: the comment introducing `first-run`
    sits immediately above it and says "a real browser driving the setup".
    """
    trimmed = list(block)
    while trimmed and (trimmed[-1].strip().startswith("#") or not trimmed[-1].strip()):
        trimmed.pop()
    return "\n".join(line for line in trimmed if not line.strip().startswith("#"))


def classify(text: str, prefix: str) -> dict[str, dict[str, object]]:
    """Every job with a `runs-on`, with what it does and where it asks to run."""
    out: dict[str, dict[str, object]] = {}
    for name, block in job_blocks(text).items():
        code = _code(block)
        ro = _RUNS_ON.search(code)
        if not ro:
            continue
        to = _TIMEOUT.search(code)
        minutes = int(to.group(1)) if to else 0
        out[f"{prefix}:{name}"] = {
            "browser": bool(_BROWSER.search(code)),
            "minutes": minutes,
            "heavy": HEAVY_LABEL in runs_on_labels(ro.group(1)),
        }
    return out


def every_job() -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for path in workflow_files():
        out.update(classify(path.read_text(encoding="utf-8"), path.name))
    return out


def misplaced(jobs: dict[str, dict[str, object]]) -> list[str]:
    """Each job whose runner contradicts what it does, and which way round."""
    out = []
    for ref, j in sorted(jobs.items()):
        wants_the_runner_host = bool(j["browser"]) or int(j["minutes"]) >= LONG_MINUTES
        if wants_the_runner_host and not j["heavy"]:
            why = "drives a browser" if j["browser"] else f"is {j['minutes']} minutes"
            out.append(f"{ref}: {why}, so it needs the runner host, but asks for a hosted runner")
        if not wants_the_runner_host and j["heavy"]:
            out.append(f"{ref}: is small and simple ({j['minutes']} min, no browser), "
                       "so it should not queue on the runner host")
    return out


class EveryJobRunsWhereItsWorkBelongs(unittest.TestCase):
    def test_nothing_is_misplaced(self):
        self.assertEqual(misplaced(every_job()), [])

    def test_the_readers_see_something(self):
        """An empty reading would make the test above pass on nothing."""
        jobs = every_job()
        self.assertGreaterEqual(len(jobs), 20)
        self.assertGreaterEqual(sum(1 for j in jobs.values() if j["heavy"]), 8)
        self.assertGreaterEqual(sum(1 for j in jobs.values() if j["browser"]), 5)

    def test_the_classification_as_it_stands(self):
        """Named as a control on the readers, not as the rule."""
        self.assertEqual({ref for ref, j in every_job().items() if j["heavy"]}, HEAVY_JOBS)

    def test_the_required_check_is_small_and_simple(self):
        """`smoke` is the one heavy-ish job a pull request still starts, and the reason this whole
        move is worth anything: it drives no browser and took 3m04s on a hosted runner."""
        smoke = every_job()["ci.yml:smoke"]
        self.assertFalse(smoke["browser"])
        self.assertLess(int(smoke["minutes"]), LONG_MINUTES)
        self.assertFalse(smoke["heavy"])

    # ------------------------------------------------------------------ the controls

    def test_it_reports_a_browser_job_moved_to_a_hosted_runner(self):
        jobs = every_job()
        jobs["ci.yml:first-run"] = dict(jobs["ci.yml:first-run"], heavy=False)
        self.assertEqual(
            misplaced(jobs),
            ["ci.yml:first-run: drives a browser, so it needs the runner host, "
             "but asks for a hosted runner"])

    def test_it_reports_a_long_job_moved_to_a_hosted_runner(self):
        jobs = every_job()
        jobs["release-gate.yml:gate"] = dict(jobs["release-gate.yml:gate"], heavy=False)
        self.assertEqual(
            misplaced(jobs),
            [f"release-gate.yml:gate: is 120 minutes, so it needs the runner host, "
             "but asks for a hosted runner"])

    def test_it_reports_a_small_job_left_on_the_runner_host(self):
        jobs = every_job()
        jobs["ci.yml:validate"] = dict(jobs["ci.yml:validate"], heavy=True)
        self.assertEqual(len(misplaced(jobs)), 1)
        self.assertIn("should not queue on the runner host", misplaced(jobs)[0])

    def test_the_threshold_is_the_boundary_it_claims(self):
        """29 minutes is small, 30 is long. An off-by-one here silently reclassifies a job."""
        for minutes, heavy, want in ((29, False, 0), (30, False, 1), (30, True, 0), (29, True, 1)):
            jobs = {"x.yml:j": {"browser": False, "minutes": minutes, "heavy": heavy}}
            self.assertEqual(len(misplaced(jobs)), want, f"{minutes} min, heavy={heavy}")

    def test_a_comment_naming_a_browser_does_not_classify_a_job(self):
        """The misreading that happened: `first-run`'s comment sits above `smoke`."""
        planted = classify(
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n"
            "    # a real browser drives this, allegedly\n"
            "    steps:\n    - run: echo hi\n", "x.yml")
        self.assertFalse(planted["x.yml:j"]["browser"])
        real = classify(
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n"
            "    steps:\n    - run: docker rm -f x-browser\n", "x.yml")
        self.assertTrue(real["x.yml:j"]["browser"])


if __name__ == "__main__":
    unittest.main()
