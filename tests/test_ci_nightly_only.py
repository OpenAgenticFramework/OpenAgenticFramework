# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The long heavy jobs run nightly and on dispatch only; smoke and the light jobs still run per pull
request. A nightly failure is reported. See NIGHTLY_ONLY in .github/workflows/ci.yml."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_heavy_job_serialisation import WORKFLOW, job_blocks  # noqa: E402

NIGHTLY = "(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')"
NIGHTLY_ONLY = {"first-run", "repo-slice", "factory"}
CHAOS = WORKFLOW.parent / "chaos.yml"


def _if(block):
    for line in block:
        if line.startswith("    if:"):
            return line.split(":", 1)[1].strip()
    return ""


def problems(text: str) -> list[str]:
    out = []
    blocks = job_blocks(text)
    if "schedule:" not in text.split("\njobs:", 1)[0]:
        out.append("ci.yml has no schedule trigger, so the nightly-only jobs never run by themselves")
    for name in sorted(NIGHTLY_ONLY):
        if name not in blocks:
            out.append(f"no `{name}` job")
        elif NIGHTLY not in _if(blocks[name]):
            out.append(f"{name} runs on pull requests or pushes")
    for name in ("smoke", "validate"):
        if name in blocks and NIGHTLY in _if(blocks[name]):
            out.append(f"{name} is nightly-only; it is a required check and must run per pull request")
    report = blocks.get("report-nightly")
    if report is None:
        out.append("no `report-nightly` job")
    else:
        body = "\n".join(report)
        if "failure() && github.event_name == 'schedule'" not in _if(report):
            out.append("report-nightly does not run on a nightly failure only")
        missing = sorted(n for n in NIGHTLY_ONLY | {"smoke"} if n not in body.split("needs:", 1)[1].split("\n", 1)[0])
        if missing:
            out.append(f"report-nightly does not need {missing}")
    return out


class NightlyOnly(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()

    def plant(self, old, new):
        planted = self.text.replace(old, new, 1)
        self.assertNotEqual(planted, self.text, f"could not plant: {old!r} not found")
        return problems(planted)

    def test_the_workflow_has_no_problem(self):
        self.assertEqual(problems(self.text), [])

    def test_a_heavy_job_back_on_pull_requests_is_caught(self):
        got = self.plant(" && " + NIGHTLY, "")
        self.assertEqual(got, ["first-run runs on pull requests or pushes"])

    def test_a_missing_schedule_is_caught(self):
        got = self.plant('  schedule:\n    - cron: "53 10 * * *"\n', "")
        self.assertEqual(got, ["ci.yml has no schedule trigger, so the nightly-only jobs never run by themselves"])

    def test_smoke_made_nightly_only_is_caught(self):
        smoke_if = _if(job_blocks(self.text)["smoke"])
        got = self.plant(smoke_if, smoke_if[:-2] + "&& " + NIGHTLY + " }}")
        self.assertEqual(got, ["smoke is nightly-only; it is a required check and must run per pull request"])

    def test_a_report_that_skips_a_heavy_job_is_caught(self):
        got = self.plant("smoke, first-run, repo-slice, factory]", "smoke, first-run, repo-slice]")
        self.assertEqual(got, ["report-nightly does not need ['factory']"])

    def test_chaos_reports_its_nightly_failure(self):
        blocks = job_blocks(CHAOS.read_text())
        self.assertIn("report-nightly", blocks)
        self.assertIn("failure() && github.event_name == 'schedule'", _if(blocks["report-nightly"]))
        self.assertIn("needs: [chaos, workflow-chaos]", "\n".join(blocks["report-nightly"]))


if __name__ == "__main__":
    unittest.main()
