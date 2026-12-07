# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The reaper for a closed pull request's unfinished runs (OpenAgenticFramework#390).

`scripts/cancel_closed_pr_runs.sh` runs once per closed pull request and cancels the runs that are
still holding a place in one of the two serialising heavy lanes. On 2026-11-20 seven such runs were
cancelled by hand in two passes while an open pull request waited about three hours for its required
check.

These run the real script against a **stub `gh`** placed first on PATH, which records every call and
answers from a plan in the environment. So the assertions are about what the script asks the forge
and what it then cancels -- which is the whole of its behaviour -- rather than about its text.

What they cannot do: they do not prove GitHub's `--branch` filter means what it is used for here,
and they do not prove a cancelled run leaves its lane. The first is why the script re-checks the
branch of every row it is handed; the second is asserted by the pull request's recorded runs.

The negative controls are the point of the file. A reaper is a thing that cancels other people's
work, so each refusal has a test that it refuses, AND a test that without the planted condition it
would have cancelled -- otherwise "it cancelled nothing" is satisfied by a script that is broken.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_heavy_job_serialisation as serialisation  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "cancel_closed_pr_runs.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "reap-closed-pull-requests.yml"

REPO = "OpenAgenticFramework/OpenAgenticFramework"
# The reaper's own run. It is a `pull_request` run of the branch being cleared, so these two are
# what keep it out of its own kill list.
SELF_RUN_ID = "55500"
SELF_WORKFLOW = "Reap closed pull requests"

# The stub stands in for `gh`. It writes every call to GH_STUB_LOG and answers from GH_STUB_PLAN,
# so a test says what the forge holds and then reads what the script did about it.
GH_STUB = r'''#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
with open(os.environ["GH_STUB_LOG"], "a") as log:
    log.write("\x1f".join(args) + "\n")
plan = json.loads(os.environ["GH_STUB_PLAN"])


def flag(name, default=None):
    return args[args.index(name) + 1] if name in args else default


if args[:2] == ["pr", "list"]:
    if plan.get("pr_list_fails"):
        sys.exit("could not resolve to a Repository with the name 'x'")
    head = flag("--head")
    print(json.dumps([r for r in plan.get("open_prs", []) if r["headRefName"] == head]))
elif args[:2] == ["run", "list"]:
    # The gh on a self-hosted runner refuses `--status pending` (an older gh than the forge), so
    # the script must list a branch's runs once with no status filter and keep the unfinished ones
    # itself. Any `--status` here is refused the way that gh refuses it.
    if "--status" in args or "-s" in args:
        sys.exit('invalid argument "%s" for "-s, --status" flag' % flag("--status", flag("-s")))
    if plan.get("run_list_fails"):
        sys.exit("failed to determine base repo")
    rows = [dict(r, status=r.get("status", st)) for st, rs in plan.get("runs", {}).items() for r in rs]
    asked = flag("--json", "").split(",")
    print(json.dumps([{k: v for k, v in r.items() if k in asked} for r in rows]))
elif args[:2] == ["run", "cancel"]:
    if args[2] in [str(x) for x in plan.get("cancel_fails", [])]:
        sys.exit(plan.get("cancel_error", "Cannot cancel a workflow run that is completed"))
    print("Request to cancel workflow submitted.")
elif args[:2] == ["run", "view"]:
    # Answers `--json status -q .status` with the bare status, as gh does.
    if args[2] in [str(x) for x in plan.get("run_view_fails", [])]:
        sys.exit("HTTP 404: Not Found")
    print(plan.get("run_status", {}).get(args[2], "completed"))
else:
    sys.exit("the stub was asked something unexpected: %r" % (args,))
'''


class Reaper(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="oaf-reap-"))
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.dir)], check=False))
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(GH_STUB, encoding="utf-8")
        (bin_dir / "gh").chmod(0o755)
        self.bin = bin_dir
        self.log = self.dir / "calls.log"

    def run_script(self, plan=None, **env):
        full = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "GH_STUB_LOG": str(self.log),
            "GH_STUB_PLAN": json.dumps(plan or {}),
            "GH_REPO": REPO,
            "OAF_CLOSED_PR": "474",
            "OAF_CLOSED_HEAD_REF": "fix/issue-390",
            "OAF_CLOSED_HEAD_REPO": REPO,
            "OAF_SELF_RUN_ID": SELF_RUN_ID,
            "OAF_SELF_WORKFLOW": SELF_WORKFLOW,
        }
        full.update({k: v for k, v in env.items() if v is not None})
        for k, v in env.items():
            if v is None:
                full.pop(k, None)
        return subprocess.run(["bash", str(SCRIPT)], env=full, cwd=str(self.dir),
                              capture_output=True, text=True)

    def calls(self):
        if not self.log.exists():
            return []
        return [line.split("\x1f") for line in self.log.read_text().splitlines()]

    def cancelled(self):
        return [c[2] for c in self.calls() if c[:2] == ["run", "cancel"]]

    @staticmethod
    def queued(*ids, branch="fix/issue-390", workflow="Repository Checks"):
        return {"runs": {"queued": [{"databaseId": i, "headBranch": branch,
                                     "workflowName": workflow} for i in ids]}}

    # -------------------------------------------------------------- it does the job

    def test_it_cancels_the_closed_requests_queued_runs(self):
        got = self.run_script(self.queued(101, 102))
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(sorted(self.cancelled()), ["101", "102"])
        self.assertIn("PASS cancelled 2 of 2", got.stdout)

    def test_it_cancels_a_run_that_has_already_started(self):
        """A stale run that is RUNNING holds the host, not only a place in the lane."""
        plan = {"runs": {"in_progress": [{"databaseId": 7, "headBranch": "fix/issue-390",
                                          "workflowName": "Repository Checks"}]}}
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), ["7"])

    def test_it_lists_once_with_no_status_filter_and_passes_the_repository(self):
        """`gh` from a directory that is not a checkout cannot find the repository and prints
        nothing to stdout, which is the shape that wedged a session for twelve hours. Every call
        carries `--repo`. And the list carries no `--status`: an older gh refuses `pending`."""
        got = self.run_script(self.queued(1))
        self.assertEqual(got.returncode, 0, got.stderr)
        lists = [c for c in self.calls() if c[:2] == ["run", "list"]]
        self.assertEqual(len(lists), 1, lists)
        self.assertNotIn("--status", lists[0])
        for call in self.calls():
            self.assertIn("--repo", call, call)
            self.assertEqual(call[call.index("--repo") + 1], REPO)

    def test_every_unfinished_status_is_cancelled_and_finished_runs_are_not(self):
        """`pending` is a run waiting in a concurrency lane -- the run this reaper exists for."""
        row = lambda i: {"databaseId": i, "headBranch": "fix/issue-390", "workflowName": "Repository Checks"}
        plan = {"runs": {"queued": [row(1)], "pending": [row(2)], "waiting": [row(3)],
                         "requested": [row(4)], "in_progress": [row(5)],
                         "completed": [row(6)], "success": [row(7)]}}
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(sorted(self.cancelled()), ["1", "2", "3", "4", "5"])

    def test_a_run_with_no_status_fails_rather_than_being_skipped(self):
        plan = {"runs": {"": [{"databaseId": 9, "headBranch": "fix/issue-390", "workflowName": "Repository Checks"}]}}
        got = self.run_script(plan)
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("has no status", got.stderr)
        self.assertEqual(self.cancelled(), [])

    def test_a_full_page_of_runs_fails_rather_than_missing_older_ones(self):
        rows = [{"databaseId": i, "headBranch": "fix/issue-390", "workflowName": "Repository Checks"} for i in range(1, 4)]
        got = self.run_script({"runs": {"completed": rows}}, OAF_RUN_LIMIT="3")
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("may be truncated", got.stderr)
        self.assertEqual(self.cancelled(), [])
        got = self.run_script({"runs": {"completed": rows}}, OAF_RUN_LIMIT="4")   # the control
        self.assertEqual(got.returncode, 0, got.stderr)

    def test_the_same_run_in_two_statuses_is_cancelled_once(self):
        row = {"databaseId": 5, "headBranch": "fix/issue-390", "workflowName": "Repository Checks"}
        plan = {"runs": {"queued": [row], "pending": [row]}}
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), ["5"])

    def test_nothing_queued_is_a_pass_and_not_a_cancel(self):
        got = self.run_script({})
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), [])
        self.assertIn("PASS no unfinished run", got.stdout)

    def test_a_run_that_finished_between_the_list_and_the_cancel_is_not_a_failure(self):
        """The forge answers 409 for a completed run. That is a race this script loses harmlessly,
        and failing the job on it would make the reaper red on an ordinary day."""
        plan = self.queued(101, 102)
        plan["cancel_fails"] = [102]
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertIn("PASS cancelled 1 of 2", got.stdout)
        self.assertIn("WARN run 102", got.stderr)
        self.assertIn(["run", "view", "102"], [c[:3] for c in self.calls()])

    def test_a_refused_cancel_on_a_run_still_going_fails_the_job(self):
        """A token that may not cancel (a read-only Dependabot token answers 403) refuses every
        cancel. Reading that as "already finished" would pass having cancelled nothing, and the
        stale runs would keep their place in the lane."""
        plan = self.queued(101, 102)
        plan["cancel_fails"] = [101, 102]
        plan["cancel_error"] = "HTTP 403: Resource not accessible by integration"
        plan["run_status"] = {"101": "queued", "102": "in_progress"}
        got = self.run_script(plan)
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("could not cancel unfinished run(s) 101 102", got.stderr)
        self.assertIn("HTTP 403", got.stderr)
        self.assertNotIn("PASS", got.stdout)

    def test_a_refused_cancel_whose_run_cannot_be_looked_up_fails_the_job(self):
        """Could not look is not the same as finished."""
        plan = self.queued(101)
        plan["cancel_fails"] = [101]
        plan["run_view_fails"] = [101]
        got = self.run_script(plan)
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("unknown state", got.stderr)

    def test_one_refusal_does_not_stop_the_other_cancels(self):
        plan = self.queued(101, 102, 103)
        plan["cancel_fails"] = [102]
        plan["run_status"] = {"102": "in_progress"}
        got = self.run_script(plan)
        self.assertNotEqual(got.returncode, 0)
        self.assertEqual(sorted(self.cancelled()), ["101", "102", "103"])
        self.assertIn("cancelled 2 of 3", got.stderr)

    def test_it_does_not_cancel_its_own_run(self):
        """The defect a review round found. This script runs in a `pull_request` run whose
        `head_branch` IS the branch it is clearing, so its own run is in the `in_progress` list and
        it cancelled itself -- most likely before cancelling anything else, which is the quiet
        version of doing nothing at all.
        """
        plan = {"runs": {
            "in_progress": [{"databaseId": int(SELF_RUN_ID), "headBranch": "fix/issue-390",
                             "workflowName": SELF_WORKFLOW}],
            "queued": [{"databaseId": 101, "headBranch": "fix/issue-390",
                        "workflowName": "Repository Checks"}]}}
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), ["101"])     # the stale run, and only it

    def test_the_run_id_guard_holds_when_the_workflow_name_does_not_match(self):
        """The two exclusions are not one guard written twice, and a sweep showed it: removing the
        run-id check alone changed nothing, because the test above also matched on the name.

        The case the run-id check is for is a RENAME. A run carries the workflow name it started
        with, so after this file's `name:` changes, an in-flight run of the old name does not equal
        `github.workflow` -- and the only thing that still identifies this run as this run is its
        id.
        """
        plan = {"runs": {"in_progress": [{"databaseId": int(SELF_RUN_ID),
                                          "headBranch": "fix/issue-390",
                                          "workflowName": "Reap stale runs (the old name)"}]}}
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), [])

    def test_it_does_not_cancel_another_run_of_itself(self):
        """A pull request that was closed, reopened and closed again has two reaper runs, and the
        first must not cancel the second: the second is the one that will clear the branch."""
        plan = self.queued(101, workflow=SELF_WORKFLOW)
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), [])
        self.assertIn("PASS no unfinished run", got.stdout)

    def test_the_self_exclusion_is_by_identity_and_not_by_luck(self):
        """The control for the two tests above: the same row, with a workflow name and an id that
        are not this run's, IS cancelled. Without this, "it cancelled nothing" would be satisfied by
        a script that cancels nothing."""
        plan = {"runs": {"in_progress": [{"databaseId": 99999, "headBranch": "fix/issue-390",
                                          "workflowName": "Chaos"}]}}
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), ["99999"])

    def test_it_refuses_to_run_without_knowing_which_run_it_is(self):
        """Fail closed rather than reap: not knowing its own identity means not knowing that the
        first id in the list is not itself."""
        for key in ("OAF_SELF_RUN_ID", "OAF_SELF_WORKFLOW"):
            with self.subTest(missing=key):
                self.setUp()
                got = self.run_script(self.queued(101), **{key: ""})
                self.assertNotEqual(got.returncode, 0, got.stdout)
                self.assertEqual(self.cancelled(), [])

    # -------------------------------------------------------------- the refusals, each with a control

    def test_it_refuses_a_fork_and_would_otherwise_have_cancelled(self):
        got = self.run_script(self.queued(101), OAF_CLOSED_HEAD_REPO="someone/their-fork")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), [])
        self.assertIn("SKIP", got.stdout)
        self.assertIn("not this repository", got.stdout)
        self.setUp()
        self.assertEqual(self.run_script(self.queued(101)).returncode, 0)
        self.assertEqual(self.cancelled(), ["101"])      # the control: only the fork stopped it

    def test_it_refuses_a_head_branch_that_is_the_default_branch(self):
        """A fork's `main` can be the head of a pull request here, and `--branch main` would then
        cancel main's own runs -- the record of what was merged, which ci.yml keeps on purpose."""
        got = self.run_script(self.queued(101, branch="main"), OAF_CLOSED_HEAD_REF="main")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), [])
        self.assertIn("SKIP", got.stdout)
        self.setUp()
        got = self.run_script(self.queued(101, branch="trunk"),
                              OAF_CLOSED_HEAD_REF="trunk")       # the control: a branch named else
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), ["101"])

    def test_it_refuses_while_another_pull_request_is_open_on_the_branch(self):
        plan = self.queued(101)
        plan["open_prs"] = [{"number": 999, "headRefName": "fix/issue-390"}]
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), [])
        self.assertIn("SKIP", got.stdout)
        self.assertIn("999", got.stdout)

    def test_the_closed_request_itself_still_appearing_open_does_not_stop_it(self):
        """The forge can still list the pull request as open when the event arrives. Its own number
        is not another pull request, and reading it as one would make the reaper never fire."""
        plan = self.queued(101)
        plan["open_prs"] = [{"number": 474, "headRefName": "fix/issue-390"}]
        got = self.run_script(plan)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(self.cancelled(), ["101"])

    def test_it_never_cancels_a_run_the_forge_reports_on_another_branch(self):
        """`--branch` is a server-side filter and this script does not take it on trust: the one
        thing worse than a slow lane is a reaper that cancels an open pull request's checks."""
        got = self.run_script(self.queued(101, branch="refs/heads/main"))
        self.assertNotEqual(got.returncode, 0)
        self.assertEqual(self.cancelled(), [])
        self.assertIn("answered about branch", got.stderr)

    # -------------------------------------------------------------- "I could not look" is not "nothing"

    def test_a_failed_run_list_fails_the_job(self):
        plan = self.queued(101)
        plan["run_list_fails"] = ["waiting"]
        got = self.run_script(plan)
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("could not list", got.stderr)

    def test_a_failed_pull_request_list_fails_the_job_and_cancels_nothing(self):
        """If it cannot tell whether another pull request is live on the branch, it must not guess."""
        plan = self.queued(101)
        plan["pr_list_fails"] = True
        got = self.run_script(plan)
        self.assertNotEqual(got.returncode, 0)
        self.assertEqual(self.cancelled(), [])
        self.assertIn("could not ask the forge", got.stderr)

    def test_a_missing_input_fails_rather_than_asking_about_every_run(self):
        for key in ("GH_REPO", "OAF_CLOSED_PR", "OAF_CLOSED_HEAD_REF"):
            with self.subTest(missing=key):
                self.setUp()
                got = self.run_script(self.queued(101), **{key: ""})
                self.assertNotEqual(got.returncode, 0, got.stdout)
                self.assertEqual(self.cancelled(), [])

    def test_a_pull_request_number_that_is_not_a_number_is_refused(self):
        got = self.run_script(self.queued(101), OAF_CLOSED_PR="474; rm -rf /")
        self.assertNotEqual(got.returncode, 0)
        self.assertEqual(self.cancelled(), [])


class TheWorkflowRunsIt(unittest.TestCase):
    """The script is only reached through this workflow, so its wiring is part of the fix."""

    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_it_fires_when_a_pull_request_closes(self):
        self.assertIn("pull_request:", self.text)
        self.assertIn("types: [closed]", self.text)

    def test_it_runs_the_script(self):
        self.assertIn("scripts/cancel_closed_pr_runs.sh", self.text)

    def test_it_asks_for_the_permission_it_needs_and_not_more(self):
        """`actions: write` is what cancelling a run takes. `contents: write` is not, and a job
        that reaps on every closed pull request is not a job to hand a push token."""
        self.assertIn("actions: write", self.text)
        self.assertNotIn("contents: write", self.text)

    def test_it_does_not_run_on_a_pull_request_from_a_fork(self):
        """A fork's runs are not this repository's to cancel, and its token could not cancel them.
        The script repeats the check; this is the first layer."""
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository",
                      self.text)

    def test_it_checks_out_the_base_branch_and_not_the_pull_requests_tree(self):
        """Two reasons, and the first is why the job would not run at all without this. A merged or
        closed pull request's `refs/pull/<n>/merge` is not guaranteed to still resolve, which is the
        default ref for a `pull_request` event -- so the checkout could fail on exactly the event
        this job exists for. The second is that the script which cancels other people's runs should
        be the reviewed copy on the base branch.
        """
        self.assertIn("ref: ${{ github.event.pull_request.base.ref }}", self.text)

    def test_it_does_not_run_on_the_heavy_host(self):
        """It is a token's worth of API calls. Putting it on the heavy label would make the thing
        that clears the lanes wait in one of them.

        Asserted through the serialisation suite's own reader rather than by searching the file for
        the word: the comment at the top of this workflow says `heavy` five times, and the first
        version of this test failed on its own prose.
        """
        self.assertEqual(serialisation.heavy_jobs(self.text), {})
        self.assertEqual(
            {name: serialisation.runs_on_lines(block)
             for name, block in serialisation.job_blocks(self.text).items()},
            {"reap": ["    runs-on: ubuntu-latest"]})

    def test_the_script_is_not_handed_a_persisted_credential(self):
        self.assertIn("persist-credentials: false", self.text)

    def test_it_is_bounded(self):
        self.assertIn("timeout-minutes:", self.text)

    def test_it_tells_the_script_which_run_it_is(self):
        """Without both of these the script refuses to run, because its own run is otherwise in the
        list of runs it is about to cancel."""
        self.assertIn("OAF_SELF_RUN_ID: ${{ github.run_id }}", self.text)
        self.assertIn("OAF_SELF_WORKFLOW: ${{ github.workflow }}", self.text)


if __name__ == "__main__":
    unittest.main()
