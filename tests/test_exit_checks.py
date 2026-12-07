# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/exit_checks.py, the forge-side lines of the phase 1 exit run (glue#36).

Each evaluator is fed what the forge would return, with one violation planted per test, so every
check is shown able to fail. Run from the repository root:

    python3 -I -m unittest discover -s tests -v
"""

import importlib.util
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ec = _load("exit_checks")
SHA = "ddf459eef874ff6d1993684a4c803b333e235880"


class Markers(unittest.TestCase):
    def test_every_line_passing_passes(self):
        log = "\n".join(f"EXIT-LINE PASS {n} ok" for n in ec.E2E_LINES)
        self.assertEqual([o for o, _, _ in ec.eval_markers(log)], ["PASS"] * 5)

    def test_a_line_never_printed_is_not_run(self):
        log = "EXIT-LINE PASS 1 ok\nEXIT-LINE PASS 3 ok\nEXIT-LINE PASS 4 ok\n"
        got = {line: o for o, line, _ in ec.eval_markers(log)}
        self.assertEqual(got["2"], "NOT RUN")

    def test_an_empty_log_is_five_not_runs_not_a_pass(self):
        self.assertEqual([o for o, _, _ in ec.eval_markers("")], ["NOT RUN"] * 5)

    def test_line_5_is_an_e2e_line_and_unprinted_is_not_run(self):
        log = "\n".join(f"EXIT-LINE PASS {n} ok" for n in "1234")
        got = {line: o for o, line, _ in ec.eval_markers(log)}
        self.assertEqual(got["5"], "NOT RUN")

    def test_a_line_printed_twice_keeps_the_worse(self):
        log = "EXIT-LINE PASS 2 first\nEXIT-LINE FAIL 2 second\n"
        got = {line: o for o, line, _ in ec.eval_markers(log)}
        self.assertEqual(got["2"], "FAIL")

    def test_a_marker_inside_other_text_does_not_count(self):
        # A log line quoting a marker (a traceback, a redacted dump) is not the test's own line.
        log = "  first-run: saw 'x EXIT-LINE PASS 1 ok'\n"
        self.assertEqual(ec.eval_markers(log)[0][0], "NOT RUN")


class SuiteLog(unittest.TestCase):
    """Review round 1 (5): a green job is not evidence; the named test must report PASSED in it."""

    TEST = "test_buyer_restored_emails_publisher_admins_once"
    OK = [{"name": "db-tests", "status": "completed", "conclusion": "success", "id": 1}]

    def _eval(self, log, runs=None):
        return ec.eval_suite_log(SHA, "db-tests", self.TEST, self.OK if runs is None else runs, log, "an api release")

    def test_named_and_passed_passes(self):
        log = f"2026-11-13T07:01:05Z tests/events/test_worker.py::{self.TEST} PASSED [ 50%]\n"
        self.assertEqual(self._eval(log)[0], "PASS")

    def test_the_rA_summary_form_counts(self):
        log = f"2026-11-13T07:01:05Z PASSED tests/events/test_worker.py::{self.TEST}\n"
        self.assertEqual(self._eval(log)[0], "PASS")

    def test_a_green_job_whose_log_names_no_result_is_not_a_pass(self):
        # The pinned commit's real shape: `pytest -q` prints dots and a count, never a name.
        got = self._eval("2026-11-13T07:01:05Z 158 passed, 1 xfailed in 208.40s\n")
        self.assertEqual(got[0], "NOT RUN")
        self.assertIn("PENDING an api release", got[1])

    def test_a_named_failure_fails_even_in_a_green_job(self):
        log = f"tests/events/test_worker.py::{self.TEST} FAILED\n"
        self.assertEqual(self._eval(log)[0], "FAIL")

    def test_another_test_with_a_longer_name_does_not_count(self):
        log = f"tests/events/test_worker.py::{self.TEST}_twice PASSED\n"
        self.assertEqual(self._eval(log)[0], "NOT RUN")

    def test_a_skip_is_not_a_pass(self):
        log = f"tests/events/test_worker.py::{self.TEST} SKIPPED (no db)\n"
        self.assertEqual(self._eval(log)[0], "FAIL")

    def test_colour_codes_in_the_log_are_read_through(self):
        log = f"tests/events/test_worker.py::{self.TEST} \x1b[32mPASSED\x1b[0m\n"
        self.assertEqual(self._eval(log)[0], "PASS")

    def test_a_red_job_fails(self):
        runs = [{"name": "db-tests", "status": "completed", "conclusion": "failure"}]
        self.assertEqual(self._eval(f"x::{self.TEST} PASSED", runs)[0], "FAIL")

    def test_no_job_is_not_run(self):
        self.assertEqual(self._eval(f"x::{self.TEST} PASSED", [])[0], "NOT RUN")

    def test_an_unreadable_log_is_not_run(self):
        self.assertEqual(self._eval(None)[0], "NOT RUN")

    def test_every_suite_line_names_a_test(self):
        for label, (job, test) in ec.SUITES.items():
            self.assertTrue(job and test.startswith("test_"), label)


class JobLookup(unittest.TestCase):
    """Review round 2 (5): the job log is fetched by the Actions job id from the check run's URL."""

    def test_the_job_id_comes_from_the_details_url(self):
        run = {"id": 999, "details_url": "https://github.com/OpenAgenticFramework/oaf-api/actions/runs/43382069638/job/131741892662"}
        self.assertEqual(ec.actions_job_id(run), "131741892662")

    def test_no_job_in_the_url_is_none_not_the_check_run_id(self):
        self.assertIsNone(ec.actions_job_id({"id": 999, "details_url": "https://example.test/checks/999"}))
        self.assertIsNone(ec.actions_job_id({"id": 999}))

    def test_check_suite_ci_fetches_the_mapped_job(self):
        fetched = []
        runs = {"check_runs": [{"name": "isolation", "id": 1, "status": "completed", "conclusion": "success",
                                "details_url": "https://github.com/o/r/actions/runs/5/job/77"}]}
        saved = ec.gh_json, ec.job_log
        ec.gh_json = lambda *a: runs
        ec.job_log = lambda repo, job_id: fetched.append(job_id) or (
            "tests/isolation/x.py::test_neither_tenant_reads_the_others_rows_or_secrets_through_the_api PASSED")
        try:
            got = ec.check_suite_ci({"pieces": {"api": {"commit": SHA}}}, "line-2-suite", "")
        finally:
            ec.gh_json, ec.job_log = saved
        self.assertEqual(fetched, ["77"])
        self.assertEqual(got[0], "PASS")


class ProjectGuard(unittest.TestCase):
    """Review round 1 (1): only a new oaf-smoke-exit1-<pid> project, never a kept stack."""

    def test_the_kept_stack_is_refused(self):
        self.assertFalse(ec.eval_project("oaf-smoke-s20", [])[0])

    def test_a_name_that_is_not_the_pid_pattern_is_refused(self):
        for name in ("oaf-smoke-exit1-a", "oaf-smoke-exit1-", "oaf-smoke-exit1-12 ", "x-oaf-smoke-exit1-12", "oaf-firstrun-1"):
            self.assertFalse(ec.eval_project(name, [])[0], name)

    def test_an_existing_project_is_refused(self):
        self.assertFalse(ec.eval_project("oaf-smoke-exit1-123", ["ps abc"])[0])

    def test_docker_unanswered_is_refused(self):
        self.assertFalse(ec.eval_project("oaf-smoke-exit1-123", None)[0])

    def test_a_new_pid_project_is_allowed(self):
        self.assertTrue(ec.eval_project("oaf-smoke-exit1-123", [])[0])

    def test_the_gate_project_takes_the_same_guard(self):
        # Review round 2 (1).
        self.assertTrue(ec.eval_project("oaf-smoke-exit1gate-123", [])[0])
        self.assertFalse(ec.eval_project("oaf-smoke-exit1gate-123", ["volume v"])[0])
        self.assertFalse(ec.eval_project("oaf-smoke-exit1gate-x", [])[0])
        self.assertFalse(ec.eval_project("oaf-smoke-gate-123", [])[0])

    def test_phase1_guards_the_gate_project_before_the_gate_runs(self):
        text = (ROOT / "tests" / "exit" / "phase1.sh").read_text()
        gate = text.index("scripts/release_gate.sh >")
        guard = text.rindex("exit_checks.py project-ok", 0, gate)
        self.assertIn('"$gate_project"', text[guard:gate])
        self.assertIn('OAF_SMOKE_PROJECT="$gate_project"', text[gate - 80:gate + 30])

    def test_phase1_guards_the_project_before_the_stack_starts(self):
        text = (ROOT / "tests" / "exit" / "phase1.sh").read_text()
        guard = text.index("exit_checks.py project-ok")
        stack = text.index("scripts/first_run.sh 2>&1")
        self.assertLess(guard, stack)
        self.assertIn('exit 1', text[guard:stack])


class Line5(unittest.TestCase):
    """Line 5 is the live check in the e2e, never a reading of the manifest."""

    def test_phase1_has_no_manifest_check_for_line_5(self):
        text = (ROOT / "tests" / "exit" / "phase1.sh").read_text()
        self.assertNotIn("exit_checks.py line5", text)
        self.assertNotIn("PASS line-5", text)
        self.assertFalse(hasattr(ec, "eval_line5"))

    def test_the_e2e_prints_line_5_from_a_mail_at_the_catcher(self):
        text = (ROOT / "e2e" / "exit_phase1" / "test_exit_phase1.py").read_text()
        self.assertIn('self._line(5, "exit_buyer_restored_mails_the_publisher", self._line5)', text)
        self.assertIn("RESTORED_SUBJECT", text)


class GateResult(unittest.TestCase):
    """Review round 1 (7): the release gate's exit status decides with its lines."""

    LOG = "PASS restore drill: ok\nPASS upgrade from the previous release: ok\nrelease gate: PASS\n"

    def test_rc_zero_and_both_lines_pass(self):
        self.assertEqual(ec.eval_gate(0, self.LOG)[0], "PASS")

    def test_a_non_zero_gate_fails_even_with_both_lines_pass(self):
        self.assertEqual(ec.eval_gate(1, self.LOG)[0], "FAIL")

    def test_a_missing_line_fails(self):
        self.assertEqual(ec.eval_gate(0, "PASS restore drill: ok\n")[0], "FAIL")

    def test_a_not_run_line_fails(self):
        log = "PASS restore drill: ok\nNOT RUN upgrade from the previous release (no tag)\n"
        self.assertEqual(ec.eval_gate(0, log)[0], "FAIL")


class FirstRunSecrets(unittest.TestCase):
    """Review round 1 (2): no key or token on docker's command line."""

    TEXT = (ROOT / "scripts" / "first_run.sh").read_text()

    def test_no_secret_is_given_as_a_docker_env_argument(self):
        for name in ("OAF_SLICE_STUB_KEY", "OAF_SLICE2_GITHUB_TOKEN", "OAF_FACTORY_DRIVER_TOKEN"):
            self.assertNotRegex(self.TEXT, rf"-e {name}=", name)

    def test_the_env_file_is_created_under_the_private_umask(self):
        # Measured on the runner host: a redirection outside the umask subshell made the file 0644.
        import os
        import subprocess
        import tempfile
        start = self.TEXT.index("( umask 077")
        block = self.TEXT[start:self.TEXT.index("|| fail \"writing the browser's env file\"", start)]
        d = tempfile.mkdtemp()
        env = {**os.environ, "SECRETS_ENV": f"{d}/b.env", "GITHUB_STUB": "", "SUITE": "first_run",
               "OAF_FACTORY_DRIVER_TOKEN": "x"}
        subprocess.run(["bash", "-c", "umask 022; " + block], env=env, check=True)
        self.assertEqual(oct(os.stat(f"{d}/b.env").st_mode & 0o777), "0o600")

    def test_the_browser_reads_them_from_a_private_env_file(self):
        self.assertIn('--env-file "$SECRETS_ENV"', self.TEXT)
        self.assertIn("umask 077", self.TEXT)
        self.assertIn('rm -rf "$SECRETS_DIR"', self.TEXT[self.TEXT.index("cleanup() {"):])


class Protection(unittest.TestCase):
    def test_required_where_run_passes(self):
        got = ec.eval_protection({
            "oaf-api": (["guard", "db-tests", "isolation", "test", "image"], ["guard", "db-tests", "isolation", "test", "image"]),
            "OpenAgenticFramework": (["Smoke (docker compose)"], ["Smoke (docker compose)", "Compose drift"]),
        })
        self.assertEqual(got[0], "PASS")

    def test_a_run_but_unrequired_check_fails(self):
        got = ec.eval_protection({"oaf-runner": (["Validate Repository Files"], ["db-tests", "test"])})
        self.assertEqual(got[0], "FAIL")
        self.assertIn("oaf-runner", got[1])
        self.assertIn("db-tests, test", got[1])

    def test_an_unprotected_main_fails(self):
        got = ec.eval_protection({"oaf-box": (None, ["test"])})
        self.assertEqual(got[0], "FAIL")
        self.assertIn("not protected", got[1])

    def test_nothing_to_check_is_not_run(self):
        self.assertEqual(ec.eval_protection({})[0], "NOT RUN")

    def test_every_code_piece_of_the_release_is_checked(self):
        manifest = ec.load(str(ROOT / "release.yaml"))
        repos = ec.code_repos(manifest)
        for repo in ("oaf-api", "oaf-ui", "oaf-runner", "oaf-engines", "oaf-orchestrator", "oaf-box",
                     "oaf-kernel", "OpenAgenticFramework"):
            self.assertIn(repo, repos)


class KernelGate(unittest.TestCase):
    DEPS = ["oaf-api", "oaf-runner"]

    def _issue(self, state="CLOSED", text=None):
        if text is None:
            text = (f"commit {SHA}\n"
                    "- oaf-api https://github.com/OpenAgenticFramework/oaf-api/actions/runs/11\n"
                    "- oaf-runner https://github.com/OpenAgenticFramework/oaf-runner/actions/runs/22\n")
        return {"number": 133, "state": state, "text": text}

    def _runs(self, **over):
        good = {"event": "schedule", "conclusion": "success", "path": ".github/workflows/kernel-contract.yml",
                "kernel_shas": [SHA]}
        runs = {"11": dict(good), "22": dict(good)}
        for run_id, fields in over.items():
            runs[run_id.lstrip("r")].update(fields)
        return runs

    def test_a_completed_gate_passes(self):
        self.assertEqual(ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, self._runs())[0], "PASS")

    def test_no_release_issue_fails(self):
        self.assertEqual(ec.eval_kernel_gate("0.7.0", None, SHA, self.DEPS, {})[0], "FAIL")

    def test_an_open_release_issue_fails(self):
        got = ec.eval_kernel_gate("0.7.0", self._issue(state="OPEN"), SHA, self.DEPS, self._runs())
        self.assertEqual(got[0], "FAIL")
        self.assertIn("still open", got[1])

    def test_an_issue_naming_another_commit_fails(self):
        issue = self._issue(text=self._issue()["text"].replace(SHA, "0" * 40))
        self.assertEqual(ec.eval_kernel_gate("0.7.0", issue, SHA, self.DEPS, self._runs())[0], "FAIL")

    def test_a_dependent_with_no_run_linked_fails(self):
        got = ec.eval_kernel_gate("0.7.0", self._issue(), SHA, [*self.DEPS, "oaf-box"], self._runs())
        self.assertEqual(got[0], "FAIL")
        self.assertIn("oaf-box: no run linked", got[1])

    def test_a_run_started_by_hand_does_not_count(self):
        got = ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, self._runs(r11={"event": "workflow_dispatch"}))
        self.assertEqual(got[0], "FAIL")

    def test_a_failed_run_does_not_count(self):
        got = ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, self._runs(r22={"conclusion": "failure"}))
        self.assertEqual(got[0], "FAIL")

    def test_another_workflow_does_not_count(self):
        got = ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, self._runs(r11={"path": ".github/workflows/ci.yml"}))
        self.assertEqual(got[0], "FAIL")

    def test_an_unreadable_run_does_not_count(self):
        runs = self._runs()
        del runs["22"]
        self.assertEqual(ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, runs)[0], "FAIL")

    def test_a_run_that_installed_another_kernel_does_not_count(self):
        # Review round 1 (6). Not head_sha, which is the dependent's own commit: the run's log.
        got = ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, self._runs(r22={"kernel_shas": ["1" * 40]}))
        self.assertEqual(got[0], "FAIL")
        self.assertIn("oaf-runner: no linked run installed kernel", got[1])

    def test_a_run_whose_log_names_no_kernel_does_not_count(self):
        got = ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, self._runs(r11={"kernel_shas": []}))
        self.assertEqual(got[0], "FAIL")

    def test_the_kernel_sha_is_read_from_output_not_the_echoed_command(self):
        log = ("2026-11-13T09:50:12.9256827Z \x1b[36;1mecho \"kernel commit: $sha\"\x1b[0m\n"
               f"2026-11-13T09:50:14.3711100Z kernel commit: {SHA}\n")
        self.assertEqual(ec.kernel_shas_in_log(log), [SHA])
        self.assertEqual(ec.kernel_shas_in_log("2026-11-13T09:50:12Z echo kernel commit: " + SHA + "\n"), [])

    def test_no_dependents_is_not_run(self):
        self.assertEqual(ec.eval_kernel_gate("0.7.0", self._issue(), SHA, [], self._runs())[0], "NOT RUN")


class KernelGateDecision(unittest.TestCase):
    """A6-3: a missing nightly passes only on a recorded maintainer decision for that version and
    that dependent, linking a comment on the same release issue."""

    DEPS = ["oaf-api", "oaf-orchestrator"]
    LINK = "https://github.com/OpenAgenticFramework/oaf-kernel/issues/133#issuecomment-6891379226"

    def _issue(self, comments=None):
        text = (f"commit {SHA}\n"
                "- oaf-api https://github.com/OpenAgenticFramework/oaf-api/actions/runs/11\n"
                "- oaf-orchestrator: none\n")
        if comments is None:
            comments = {self.LINK: "Maintainer decision: stands in place of oaf-orchestrator's nightly link."}
        return {"number": 133, "state": "CLOSED", "text": text, "comments": comments}

    def _runs(self):
        return {"11": {"event": "schedule", "conclusion": "success",
                       "path": ".github/workflows/kernel-contract.yml", "kernel_shas": [SHA]}}

    def _decision(self, **over):
        d = {"version": "0.7.0", "dependent": "oaf-orchestrator", "link": self.LINK, "date": "2026-11-14"}
        d.update(over)
        return [d]

    def _eval(self, decisions, issue=None, version="0.7.0"):
        return ec.eval_kernel_gate(version, issue or self._issue(), SHA, self.DEPS, self._runs(), decisions)

    def test_without_a_decision_the_missing_nightly_fails(self):
        got = self._eval([])
        self.assertEqual(got[0], "FAIL")
        self.assertIn("oaf-orchestrator: no run linked", got[1])

    def test_a_decision_for_the_named_version_and_dependent_with_a_link_passes(self):
        got = self._eval(self._decision())
        self.assertEqual(got[0], "PASS", got[1])
        self.assertIn("nightly linked for 1 dependents", got[1])
        self.assertIn("oaf-orchestrator by maintainer decision of 2026-11-14", got[1])
        self.assertIn(self.LINK, got[1])

    def test_a_decision_for_another_dependent_fails(self):
        self.assertEqual(self._eval(self._decision(dependent="oaf-runner"))[0], "FAIL")

    def test_a_decision_naming_a_longer_or_shorter_dependent_fails(self):
        self.assertEqual(self._eval(self._decision(dependent="oaf-orchestrator-x"))[0], "FAIL")
        self.assertEqual(self._eval(self._decision(dependent="oaf-orch"))[0], "FAIL")

    def test_a_decision_for_another_version_fails(self):
        self.assertEqual(self._eval(self._decision(version="0.6.0"))[0], "FAIL")

    def test_a_decision_without_a_link_fails(self):
        for link in ("", "-", "none", "oaf-kernel#133"):
            self.assertEqual(self._eval(self._decision(link=link))[0], "FAIL", link)

    def test_a_link_to_another_issue_fails(self):
        other = self.LINK.replace("/issues/133#", "/issues/90#")
        issue = self._issue(comments={other: "oaf-orchestrator"})
        self.assertEqual(self._eval(self._decision(link=other), issue)[0], "FAIL")

    def test_a_link_to_the_issue_itself_not_a_comment_fails(self):
        bare = self.LINK.split("#")[0]
        self.assertEqual(self._eval(self._decision(link=bare))[0], "FAIL")

    def test_a_link_to_a_comment_not_on_the_issue_fails(self):
        self.assertEqual(self._eval(self._decision(), self._issue(comments={}))[0], "FAIL")

    def test_a_linked_comment_that_does_not_name_the_dependent_fails(self):
        issue = self._issue(comments={self.LINK: "accepted for oaf-runner"})
        self.assertEqual(self._eval(self._decision(), issue)[0], "FAIL")

    def test_a_decision_does_not_excuse_an_open_issue_or_another_commit(self):
        issue = self._issue()
        issue["state"] = "OPEN"
        self.assertEqual(self._eval(self._decision(), issue)[0], "FAIL")
        issue = self._issue()
        issue["text"] = issue["text"].replace(SHA, "0" * 40)
        self.assertEqual(self._eval(self._decision(), issue)[0], "FAIL")

    def test_a_decision_covers_only_its_dependent(self):
        # oaf-api's nightly breaks too: the decision for oaf-orchestrator does not cover it.
        runs = self._runs()
        runs["11"]["conclusion"] = "failure"
        got = ec.eval_kernel_gate("0.7.0", self._issue(), SHA, self.DEPS, runs, self._decision())
        self.assertEqual(got[0], "FAIL")
        self.assertIn("oaf-api", got[1])
        self.assertNotIn("oaf-orchestrator", got[1])

    def test_the_record_table_is_read_strictly(self):
        text = ("## Owner actions\n\n"
                f"| v0.7.0 | oaf-runner | {self.LINK} | 2026-11-14 |\n\n"
                "## Maintainer decisions\n\n"
                "| Kernel version | Dependent | Decision | Date |\n|---|---|---|---|\n"
                f"| v0.7.0 | oaf-orchestrator | {self.LINK} | 2026-11-14 |\n"
                f"| v0.7.0 | oaf-box | {self.LINK} | |\n"
                "| v0.7.0 | oaf-engines | | 2026-11-14 |\n"
                f"| v0.7.0 | oaf-api, oaf-ui | {self.LINK} | 2026-11-14 |\n"
                f"| v0.7.0 | oaf-ui | {self.LINK} | soon |\n\n"
                "## Human reviews\n\n"
                f"| v0.7.0 | oaf-api | {self.LINK} | 2026-11-14 |\n")
        self.assertEqual(ec.decisions_in_record(text), self._decision())

    # REMOVED: test_the_committed_record_carries_the_v070_and_v080_decisions.
    # It read docs/reviews/phase-1-exit.md and asserted which decisions that record
    # holds. The phase exit records are the maintainers' own review and are not
    # published, so the assertion travels with the record rather than living here.
    # The parser itself is covered by the synthetic-fixture test above, which is the
    # part this repository can actually check.


class OwnerActions(unittest.TestCase):
    def test_all_closed_passes(self):
        self.assertEqual(ec.eval_owner_actions({41: "CLOSED", 43: "CLOSED"}, {})[0], "PASS")

    def test_open_and_dated_passes(self):
        self.assertEqual(ec.eval_owner_actions({41: "CLOSED", 43: "OPEN"}, {43: "2026-12-01"})[0], "PASS")

    def test_open_and_undated_fails(self):
        got = ec.eval_owner_actions({41: "CLOSED", 43: "OPEN"}, {})
        self.assertEqual(got[0], "FAIL")
        self.assertIn("glue#43", got[1])

    def test_the_record_row_needs_a_date_cell(self):
        text = ("| Issue | What | Owner date |\n|---|---|---|\n"
                "| glue#43 | the two Apps | 2026-12-01 |\n"
                "| glue#42 | scheduled jobs login | |\n"
                "| glue#39 | pin actions | soon |\n")
        self.assertEqual(ec.dated_in_record(text), {43: "2026-12-01"})

    def test_nothing_to_check_is_not_run(self):
        self.assertEqual(ec.eval_owner_actions({}, {})[0], "NOT RUN")


class OperatorGuide(unittest.TestCase):
    def _tree(self, pages: dict[str, str]) -> Path:
        tmp = Path(tempfile.mkdtemp())
        ops = tmp / "docs" / "operations"
        ops.mkdir(parents=True)
        for name, text in pages.items():
            (ops / name).write_text(text)
        return tmp

    def _good(self) -> dict[str, str]:
        pages = {p: f"# {p}\n" for p in ec.GUIDE_PAGES}
        pages["install.md"] += "Run `docker compose up`.\n"
        return pages

    def test_this_repository_passes(self):
        self.assertEqual(ec.eval_operator_guide(ROOT)[0], "PASS")

    def test_a_missing_page_fails(self):
        pages = self._good()
        del pages["first-run.md"]
        self.assertEqual(ec.eval_operator_guide(self._tree(pages))[0], "FAIL")

    def test_a_stub_page_fails(self):
        pages = self._good()
        pages["provider-key.md"] = "# Provider key\n\n**Not written yet.** Later.\n"
        self.assertEqual(ec.eval_operator_guide(self._tree(pages))[0], "FAIL")

    def test_no_operations_directory_fails(self):
        self.assertEqual(ec.eval_operator_guide(Path(tempfile.mkdtemp()))[0], "FAIL")

    def test_an_install_page_without_compose_up_fails(self):
        pages = self._good()
        pages["install.md"] = "# Install\n"
        self.assertEqual(ec.eval_operator_guide(self._tree(pages))[0], "FAIL")


class Main(unittest.TestCase):
    def test_a_forge_read_that_fails_is_not_run(self):
        def boom(*_a):
            raise ec.CouldNotLook("gh api: HTTP 502")
        saved = ec.gh_json
        ec.gh_json = boom
        try:
            import contextlib
            import io
            import os
            buf = io.StringIO()
            cwd = os.getcwd()
            os.chdir(ROOT)
            try:
                with contextlib.redirect_stdout(buf):
                    rc = ec.main(["suite-ci", "line-2-suite"])
            finally:
                os.chdir(cwd)
        finally:
            ec.gh_json = saved
        self.assertEqual(rc, 1)
        self.assertTrue(buf.getvalue().startswith("NOT RUN line-2-suite"), buf.getvalue())



# --------------------------------------------------------------------------- phase 2 (glue#74)


class LocalSuite(unittest.TestCase):
    """A pinned suite line passes only when every named test, each parametrisation, reported PASSED."""

    LABEL = "E7-suite"
    NAME = "test_failed_lost_or_timed_out_child_resolves_parent_wait"

    def _log(self, outcomes):
        return "".join(f"tests/db/test_children.py::{self.NAME}[{p}] {o} [ 25%]\n"
                       for p, o in zip(("lost", "failed", "cancelled", "timed_out"), outcomes))

    def test_every_parametrisation_passed_passes(self):
        got = ec.eval_local(self.LABEL, SHA, 0, self._log(["PASSED"] * 4))
        self.assertEqual(got[0], "PASS", got)
        self.assertIn("4 passed / 0 skipped", got[1])

    def test_one_failed_parametrisation_fails(self):
        self.assertEqual(ec.eval_local(self.LABEL, SHA, 1, self._log(["PASSED", "FAILED", "PASSED", "PASSED"]))[0], "FAIL")

    def test_a_skip_fails(self):
        self.assertEqual(ec.eval_local(self.LABEL, SHA, 0, self._log(["PASSED", "SKIPPED", "PASSED", "PASSED"]))[0], "FAIL")

    def test_fewer_than_expected_fails(self):
        self.assertEqual(ec.eval_local(self.LABEL, SHA, 0, self._log(["PASSED"] * 3))[0], "FAIL")

    def test_the_rA_summary_does_not_double_the_count(self):
        log = self._log(["PASSED"] * 2) + "".join(f"PASSED tests/db/test_children.py::{self.NAME}[x{i}]\n" for i in range(2))
        self.assertEqual(ec.eval_local(self.LABEL, SHA, 0, log)[0], "FAIL")

    def test_a_test_never_named_is_not_run(self):
        self.assertEqual(ec.eval_local(self.LABEL, SHA, 4, "ERROR: not found: tests/db/test_children.py\n")[0], "NOT RUN")

    def test_a_non_zero_exit_with_every_name_passed_fails(self):
        self.assertEqual(ec.eval_local(self.LABEL, SHA, 1, self._log(["PASSED"] * 4))[0], "FAIL")

    def test_every_line_names_a_piece_of_the_release_and_a_test_id(self):
        manifest = ec.load(str(ROOT / "release.yaml"))
        for label, spec in ec.LOCAL_SUITES.items():
            self.assertIn(spec["mode"], ("db", "docker"), label)
            self.assertIn(spec["piece"], manifest["pieces"], label)
            self.assertTrue(all("::test_" in t for t in spec["tests"]), label)
            self.assertGreaterEqual(spec["count"], len(spec["tests"]), label)
            plan = ec.local_plan(manifest, label)
            self.assertEqual(plan[0], ec.PIECE_REPOS[spec["piece"]])

    def test_the_plans_named_tests_are_the_ones_run(self):
        # The plan names these exactly (Task 14 checks 6 and 7, and E5's scenario).
        self.assertIn("tests/db/test_ledger.py::test_succeeded_then_timed_out_side_effect_not_repeated",
                      ec.LOCAL_SUITES["E6-suite"]["tests"])
        self.assertEqual(ec.CHAOS_SCENARIO, "test_chaos_restart_whole_platform_mid_run")


class SmokeLines(unittest.TestCase):
    RUN = "diagnostic: run run_0123abcd succeeded with 9 event(s); event latency p95 0.180 s (max 0.2 s, polled every 0.1 s)"
    HOOKS = ("diagnostic: header-key webhook trigger trg_1 started run run_aa, which succeeded\n"
             "diagnostic: signing-secret webhook trigger trg_2 started run run_bb, which succeeded\n")

    def _got(self, log, rc=0):
        return {label: o for o, label, _ in ec.eval_smoke_lines(rc, log)}

    def test_all_three_pass_on_the_whole_diagnostic(self):
        log = f"{self.RUN}\n{self.HOOKS}{ec.SMOKE_DIAG_OK}\n"
        self.assertEqual(self._got(log), {"E1-live": "PASS", "E4-webhook": "PASS", "E8-live": "PASS"})

    def test_no_smoke_line_is_never_a_pass(self):
        got = self._got(f"{self.RUN}\n{self.HOOKS}smoke: FAIL the diagnostic run E2E\n", rc=1)
        self.assertNotIn("PASS", got.values())

    def test_an_empty_gate_log_is_not_run(self):
        self.assertEqual(set(self._got("", rc=99).values()), {"NOT RUN"})

    def test_the_run_line_after_unittests_test_name_is_read(self):
        # The real log: unittest prints the test's name and " ... " before the test's first line.
        log = (f"test_diagnostic_run_succeeds (test_diagnostic.Diagnostic.test_diagnostic_run_succeeds) ... {self.RUN}\n"
               f"{self.HOOKS}{ec.SMOKE_DIAG_OK}\n")
        self.assertEqual(self._got(log)["E1-live"], "PASS")

    def test_one_webhook_kind_missing_fails_e4(self):
        log = f"{self.RUN}\n{self.HOOKS.splitlines()[0]}\n{ec.SMOKE_DIAG_OK}\n"
        self.assertEqual(self._got(log)["E4-webhook"], "FAIL")


class Chaos(unittest.TestCase):
    CTL = "first-run: PASS chaos negative control (skip_ledger caught as a duplicated effect)\n"

    def _log(self, n, verdict="ok", summary=None):
        # The real shape under `pytest -v -s`: the test id, the test's own line, then PASSED alone.
        lines = "".join(
            f"tests/chaos/test_chaos.py::{ec.CHAOS_SCENARIO}[rep{i:02d}] chaos: chaos_restart_whole_platform_mid_run-"
            f"rep{i:02d}-a1b2c3 run run_0{i}: succeeded after 4 attempt(s); 2 approval(s) -- {verdict}\nPASSED\n"
            for i in range(1, n + 1))
        summary = summary or f"======= {n} passed, 30 deselected in 495.43s (0:08:15) ======="
        return lines + summary + "\nfirst-run: PASS chaos suite\n"

    def test_control_caught_and_every_repetition_ok_passes(self):
        got = ec.eval_chaos(0, self.CTL, 0, self._log(10), 10)
        self.assertEqual(got[0], "PASS", got)

    def test_a_control_not_caught_fails_before_any_clean_run_is_believed(self):
        self.assertEqual(ec.eval_chaos(1, "first-run: FAIL negative control", 0, self._log(10), 10)[0], "FAIL")

    def test_a_repetition_with_a_violation_fails(self):
        log = self._log(9) + ("chaos: chaos_restart_whole_platform_mid_run-rep10-ffffff run run_x: succeeded; "
                              "2 approval(s) -- 1 violation(s)\n")
        self.assertEqual(ec.eval_chaos(0, self.CTL, 1, log, 10)[0], "FAIL")

    def test_a_failed_summary_fails(self):
        log = self._log(10, summary="==== 9 passed, 1 failed in 400s ====")
        self.assertEqual(ec.eval_chaos(0, self.CTL, 1, log, 10)[0], "FAIL")

    def test_fewer_repetitions_than_asked_fails(self):
        self.assertEqual(ec.eval_chaos(0, self.CTL, 0, self._log(3), 10)[0], "FAIL")

    def test_a_passed_count_that_disagrees_with_the_verdicts_fails(self):
        log = self._log(10, summary="======= 11 passed, 30 deselected in 495.43s (0:08:15) =======")
        self.assertEqual(ec.eval_chaos(0, self.CTL, 0, log, 10)[0], "FAIL")

    def test_another_scenarios_verdicts_do_not_count(self):
        log = self._log(10).replace("restart_whole_platform_mid_run-rep", "kill_box_mid_step-rep")
        self.assertEqual(ec.eval_chaos(0, self.CTL, 0, log, 10)[0], "NOT RUN")

    def test_no_result_is_not_run(self):
        self.assertEqual(ec.eval_chaos(0, self.CTL, 1, "first-run: FAIL compose up\n", 10)[0], "NOT RUN")


class Topology(unittest.TestCase):
    BOX = ["PASS a box on the runner host reaches no database address (12 targets)",
           "PASS a box on the runner host reaches no internal listener on any host (30 targets)",
           "PASS a box reaches no other run's box"]
    REST = ["PASS separate hosts: no network or volume shared", "PASS encryption: every packet between hosts was WireGuard"]

    def _got(self, lines, rc=0, verdict="topology gate: PASS"):
        return {label: o for o, label, _ in ec.eval_topology(rc, "\n".join(lines + [verdict]))}

    def test_every_line_passing_passes_both(self):
        self.assertEqual(self._got(self.REST + self.BOX), {"E9": "PASS", "E2-live": "PASS"})

    def test_a_failed_box_line_fails_both(self):
        lines = self.REST + self.BOX[:2] + ["FAIL a box reaches no other run's box: reached 172.30.0.5:8080"]
        self.assertEqual(self._got(lines, 1, "topology gate: FAIL"), {"E9": "FAIL", "E2-live": "FAIL"})

    def test_a_missing_box_line_fails_e2_live(self):
        self.assertEqual(self._got(self.REST + self.BOX[:2])["E2-live"], "FAIL")

    def test_no_verdict_line_fails_e9(self):
        self.assertEqual(self._got(self.REST + self.BOX, 0, "")["E9"], "FAIL")

    def test_nothing_printed_is_not_run(self):
        self.assertEqual(set(self._got([], 1, "").values()), {"NOT RUN"})


class Guard(unittest.TestCase):
    def test_clean_passes(self):
        self.assertEqual(ec.eval_guard(0, "guard at phase 2: clean\n")[0], "PASS")

    def test_findings_fail(self):
        log = "guard at phase 2: 1 finding(s):\n  m11_triggers: pin 0007 missing\n"
        self.assertEqual(ec.eval_guard(1, log)[0], "FAIL")

    def test_a_guard_that_could_not_run_is_not_run(self):
        self.assertEqual(ec.eval_guard(2, "guard: could not run (OperationalError)\n")[0], "NOT RUN")

    def test_clean_at_another_phase_is_not_a_pass(self):
        self.assertNotEqual(ec.eval_guard(0, "guard at phase 1: clean\n")[0], "PASS")


class Phase2Projects(unittest.TestCase):
    def test_the_phase2_projects_are_allowed_and_the_kept_stack_is_not(self):
        for name in ("oaf-smoke-exit2gate-1", "oaf-smoke-exit2guard-1", "oaf-smoke-exit2pg-1",
                     "oaf-smoke-exit2ctl-1", "oaf-smoke-exit2chaos-1", "oaf-smoke-topo-exit2-1"):
            self.assertTrue(ec.eval_project(name, [])[0], name)
        ga = _load("gate_admin")
        self.assertTrue(ga.PROJECT.fullmatch("oaf-smoke-exit2gate-123-drill"))
        self.assertTrue(ga.PROJECT.fullmatch("oaf-smoke-exit2gate-123-upgrade"))
        self.assertFalse(ga.PROJECT.fullmatch("oaf-smoke-exit2-123-drill"))
        for name in ("oaf-smoke-s20", "oaf-smoke-exit2-1", "oaf-smoke-topo-1", "oaf-smoke-exit2gate-s20"):
            self.assertFalse(ec.eval_project(name, [])[0], name)

    def test_phase2_guards_every_project_before_its_stack(self):
        text = (ROOT / "tests" / "exit" / "phase2.sh").read_text()
        for start, proj in (('"$TO" "$b" scripts/release_gate.sh', "$gate_project"), ("up -d migrate-triggers", "$gp"),
                            ("OAF_CHAOS_PLANT=skip_ledger \\", "$ctl"), ('"$TO" "$b" tests/topology/run.sh', "$tp")):
            at = text.index(start)
            self.assertIn(f'project_ok "{proj}"', text[:at], start)

    def test_the_triggers_and_diagnostic_box_repositories_are_checked(self):
        self.assertEqual(ec.PIECE_REPOS["triggers"], "oaf-triggers")
        self.assertEqual(ec.PIECE_REPOS["box-diagnostic"], "oaf-box")



class Redact(unittest.TestCase):
    """Review round 1 (P1): no log line the harness prints carries a connection string's password."""

    def test_a_planted_dsn_and_password_values_are_redacted(self):
        line = ("db_setup: could not connect to postgresql://oaf_owner:PLANTED-pw-1@127.0.0.1:5432/oaf; "
                "url postgres://postgres:PLANTED-pw-2@db/x postgresql+psycopg://u:PLANTED-pw-3@h/oaf "
                "PGPASSWORD=PLANTED-pw-4 password='PLANTED pw 5' password: PLANTED-pw-6")
        got = ec.redact(line)
        self.assertNotIn("PLANTED", got)
        self.assertIn("postgresql://***@127.0.0.1:5432/oaf", got)

    def test_a_line_with_no_secret_is_unchanged(self):
        line = "tests/db/test_ledger.py::test_succeeded_then_timed_out_side_effect_not_repeated PASSED [100%]"
        self.assertEqual(ec.redact(line), line)

    def test_every_printed_log_line_in_pinned_suite_goes_through_the_redactor(self):
        text = (ROOT / "tests" / "exit" / "pinned_suite.sh").read_text()
        readers = [l.strip() for l in text.splitlines()
                   if not l.strip().startswith("#") and re.search(r"\b(tail|grep|cat)\b", l)
                   and ('"$log"' in l or "setup.log" in l)]
        self.assertGreaterEqual(len(readers), 3, readers)
        for line in readers:
            self.assertIn("| redact", line)

    def test_the_redact_subcommand_filters_stdin(self):
        import subprocess
        out = subprocess.run([sys.executable, "-I", str(SCRIPTS / "exit_checks.py"), "redact"],
                             input="x postgresql://a:PLANTED@h/db\n", capture_output=True, text=True).stdout
        self.assertEqual(out, "x postgresql://***@h/db\n")


class Deadline(unittest.TestCase):
    """Review round 1 (P1): a whole-run deadline; once spent, every check left prints NOT RUN."""

    def test_a_spent_deadline_runs_nothing_and_fails_every_check(self):
        import os
        import subprocess
        env = dict(os.environ, OAF_EXIT_DEADLINE="0", OAF_EXIT_ONLY="suites guard")
        proc = subprocess.run(["bash", str(ROOT / "tests" / "exit" / "phase2.sh")], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        lines = [l for l in proc.stdout.splitlines() if l.startswith("NOT RUN ") and "deadline" in l]
        named = {l.split()[2] for l in lines}
        self.assertEqual(named, {"E1-suite", "E2-suite", "E4-suite", "E6-suite", "E7-suite", "E8-suite",
                                 "guard-phase-2"}, proc.stdout)
        self.assertNotIn("pinned_suite[", proc.stdout)

    def test_a_deadline_that_is_not_a_number_is_refused(self):
        import os
        import subprocess
        env = dict(os.environ, OAF_EXIT_DEADLINE="2h", OAF_EXIT_ONLY="suites")
        proc = subprocess.run(["bash", str(ROOT / "tests" / "exit" / "phase2.sh")], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("OAF_EXIT_DEADLINE", proc.stdout)

    def test_every_heavy_step_takes_its_timeout_from_the_budget(self):
        text = (ROOT / "tests" / "exit" / "phase2.sh").read_text()
        import re as _re
        fixed = [l for l in text.splitlines() if _re.search(r'"\$TO" [0-9]+ ', l) and "down -v" not in l]
        self.assertEqual(fixed, [])


if __name__ == "__main__":
    unittest.main()
