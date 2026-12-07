# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Slice 4's glue check (S39; plan 2026-11-12-slices-3-4.md, section 1, the slice 4 demo): a
maintainer labels an issue, the factory driver starts an implementer that opens a pull request and
then a reviewer that reviews it, and no secret is in either box or in the driver's logs.

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=factory`, inside the pinned Playwright image,
against a fresh `docker compose up` of the generated compose.yaml plus the test overlays of the repo
slice: the first-run provider stub, the model stub (here its implementer and reviewer scripts) and
the GitHub stub holding `acme/demo`, which now also serves the issue surface the driver uses. Setup
is driven through the screens once, as in the repo slice (`Factory` IS a `RepoSlice`, so its
allowlist, provider and connection preparation and its API and probe helpers are reused, and its
own three tests are switched off here). Then, every step through the API, the stubs' controls and
the driver:

  1. two agents, both `minimal@0.3.0` with the `git` setting on the `github_token` connection: the
     implementer with `files.*` and `git.open_pull_request`, the reviewer with `files.list`,
     `files.read`, `github.get_pull_request_files` and `github.post_pull_request_review` (each
     write/act tool with `approval_off`), on the stub's two scripts, each holding its final answer;
  2. an API key for the driver (`admin`: below admin, `agent.read` and `agent.run` on the two
     agents need a share to the key, and the slice adds no sharing route), and the driver's 0600
     settings file;
  3. an issue on `acme/demo`, labelled `oaf:build` by `oaf-maintainer`, a collaborator with write;
  4. the driver (`factory/driver`, started here as the operator would start it, outside the stack,
     with its own GitHub token) polls, claims and starts the implementer; while the implementer's
     final answer is held -- its pull request open -- the host-side probe scans its box; then the
     same for the reviewer, with its review posted;
  5. once the issue carries `oaf:reviewed`, the driver is stopped and the outcome is read back:
     the pull request from the run's own branch, one `COMMENT` review carrying the reviewer run's
     marker, the final label and the driver's summary comment, both runs marked untrusted, and the
     driver's whole log scanned for every form of all four secrets (with a planted control).
"""

from __future__ import annotations

import datetime
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import box_probe
import test_repo_slice
from test_first_run import _env
from test_repo_slice import GITHUB_TOKEN, REPOSITORY, STUB_KEY, run_branch

DRIVER_TOKEN = os.environ.get("OAF_FACTORY_DRIVER_TOKEN", "ghp-PLANTED-driver")
# The GitHub stub's logins (tests/fixtures/github-stub/): the driver's token acts as DRIVER_LOGIN,
# the connection's token as the kernel fake's default user, who opens and reviews the pull request.
DRIVER_LOGIN = "oaf-factory-driver"
BOX_LOGIN = "oaf-fake-bot"
MAINTAINER = "oaf-maintainer"
ENGINE = {"engine_id": "minimal", "version": "0.3.0"}
IMPLEMENTER_TOOLS = ("files.list", "files.read", "files.write", "git.open_pull_request")
REVIEWER_TOOLS = ("files.list", "files.read", "github.get_pull_request_files", "github.post_pull_request_review")
WRITE_ACT = {"git.open_pull_request", "github.post_pull_request_review"}
ISSUE_TITLE = "Add HELLO.md"
ISSUE_BODY = "Please add a file HELLO.md that says hello."
DRIVER_ROOT = Path(os.environ.get("OAF_FACTORY_DRIVER_ROOT", "/driver-root"))
# Each stage: queued to its held final answer, then the probe's scan, then the rest of the run.
STAGE_TIMEOUT_S = 180
LOOP_TIMEOUT_S = 600


def secret_hits(text: str, named: dict[str, str]) -> list[str]:
    """The labels of every form in ``named`` found in ``text``."""
    return sorted({label for label, form in named.items() if form in text})


class Factory(test_repo_slice.RepoSlice):
    # The repo slice's own tests are not this suite's (see the agent slice's test for why a test
    # bound by import would run here too).
    test_agent_edits_repository_and_opens_pr = None
    test_wrong_token_fails_checkout = None
    test_forbidden_writes_from_inside_box_refused = None
    _shared: dict = {}

    def _own_setup(self) -> None:
        super()._own_setup()
        self._secrets.append(DRIVER_TOKEN)
        self.work = Path(tempfile.mkdtemp(prefix="factory-", dir="/tmp"))

    # ---------------------------------------------------------------- helpers

    def _gh_send(self, method: str, path: str, body: dict) -> tuple[int, dict]:
        """A GitHub stub control route that writes (POST), over TLS with the test CA."""
        context = ssl.create_default_context(cafile=_env("OAF_SLICE2_CA_FILE"))
        req = urllib.request.Request(f"https://{self.gh_addr}{path}", data=json.dumps(body).encode(),
                                     method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10, context=context) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def _agent(self, name: str, model: str, tools: tuple[str, ...]) -> str:
        status, agent = self._call("POST", "/v1/agents", {"name": f"{name} {uuid.uuid4().hex[:6]}"})
        self.assertIn(status, (200, 201), f"POST /v1/agents: {status} {self._code(agent)}")
        status, drafted = self._call("PATCH", f"/v1/agents/{agent['id']}", {
            "prompt": f"You are the factory's {name.lower()}.",
            "model": {"provider_id": self.provider_id, "model_name": model},
            "engine": ENGINE,
            "engine_settings": {"git": {"connection_id": self.conn_id, "base_ref": "main"}},
            "tools": [{"tool_id": t, "approval_off": t in WRITE_ACT, "safe_after_untrusted": t in WRITE_ACT}
                      for t in tools],
        }, {"If-Match": f'"{agent["revision"]}"'})
        self.assertEqual(status, 200, f"PATCH /v1/agents/<id>: {status} {self._code(drafted)}")
        status, version = self._call("POST", f"/v1/agents/{agent['id']}/publish", None,
                                     {"If-Match": f'"{drafted["revision"]}"'})
        self.assertIn(status, (200, 201), f"POST publish: {status} {self._code(version)}")
        return agent["id"]

    def _api_key(self) -> str:
        expires = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).isoformat()
        status, created = self._call("POST", "/v1/api-keys", {
            "name": "factory driver E2E", "role": "admin", "expires_at": expires})
        self.assertEqual(status, 201, f"POST /v1/api-keys: {status} {self._code(created)}")
        value = created["value"]
        self._secrets.append(value)
        return value

    def _settings(self, api_key: str, implementer: str, reviewer: str) -> Path:
        path = self.work / "settings.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({
                "oaf_url": self.api, "ui_url": self.ui, "api_key": api_key,
                "implementer_agent_id": implementer, "reviewer_agent_id": reviewer,
                "repository": REPOSITORY, "github_token": DRIVER_TOKEN,
                # The stub, by the address its certificate names; the CA comes from SSL_CERT_FILE.
                "github_api_url": f"https://{self.gh_addr}",
                "poll_interval_s": 1, "http_timeout_s": 30,
                "lock_dir": str(self.work / "locks"),
            }, fh)
        return path

    def _start_driver(self, settings: Path) -> tuple[subprocess.Popen, Path]:
        """``python3 -m factory.driver --settings <file>`` from the repository root, as the docs
        say, under ``-I`` with the root put on the path explicitly."""
        log = self.work / "driver.log"
        code = ("import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
                "runpy.run_module('factory.driver',run_name='__main__',alter_sys=True)")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.work), "LC_ALL": "C.UTF-8",
               "SSL_CERT_FILE": _env("OAF_SLICE2_CA_FILE")}
        with open(log, "wb") as out:
            child = subprocess.Popen([sys.executable, "-I", "-c", code, str(DRIVER_ROOT), "--settings", str(settings)],
                                     cwd=str(self.work), env=env, stdout=out, stderr=subprocess.STDOUT)
        return child, log

    def _stop_driver(self, child: subprocess.Popen) -> None:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(5)

    def _issue(self, number: int) -> dict:
        return self._gh(f"issues/{number}")

    def _only_run(self, agent_id: str, timeout_s: float = STAGE_TIMEOUT_S) -> str:
        """The one run of ``agent_id``, waiting for it to exist."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            status, page = self._call("GET", f"/v1/runs?agent_id={agent_id}&limit=100")
            self.assertEqual(status, 200, f"GET /v1/runs: {status} {self._code(page)}")
            ids = [r["id"] for r in page.get("items", [])]
            if len(ids) > 1:
                self.fail(f"agent {agent_id} has {len(ids)} runs; the driver must start one: {ids}")
            if ids:
                return ids[0]
            time.sleep(1)
        self.fail(f"no run of agent {agent_id} within {timeout_s}s")

    def _scan_held(self, child: subprocess.Popen, agent_id: str, api_key: str, stage: str) -> str:
        """Wait for the stage's run to hold its final answer, scan its box, release it."""
        run_id = self._only_run(agent_id)
        deadline = time.monotonic() + STAGE_TIMEOUT_S
        while self._llm().get("holding") != 1:
            self.assertIsNone(child.poll(), f"the driver exited during the {stage} stage")
            if time.monotonic() > deadline:
                self.fail(f"the {stage} run never held its final answer: {self._llm()}")
            time.sleep(1)
        try:
            with self.subTest(f"no secret in any form in the {stage} box"):
                scan = self._probe("scan", run_id=run_id, extra_secrets={"driver api key": api_key})
                self.assertEqual(scan["hits"], {}, f"secret forms found in the {stage} box")
                for label in ("github token", "model key", "driver token", "driver api key"):
                    self.assertIn(label, scan["looked_for"], scan["looked_for"])
                self.assertTrue(scan["complete"], "the box's export ended without its report")
                self.assertEqual(scan["unexplained"], [], scan["unreadable"])
                self.assertGreater(scan["counts"]["files"], 100, scan["counts"])
        finally:
            self._release()
        return run_id

    def _completed(self, run_id: str, tool_id: str) -> list[dict]:
        return [e["payload"] for e in self._events(run_id)
                if e["type"] == "run.tool_call.completed" and e["payload"].get("tool_id") == tool_id]

    # ---------------------------------------------------------------- the demo

    def test_labelled_issue_gets_a_pull_request_and_a_review(self) -> None:
        self._probe("ping")
        with self.subTest("the box scan bites: the planted control is reported"):
            control = self._probe("control")
            self.assertIn("/dev/shm/planted", control["hits"].get("github token", []), control["hits"])

        implementer = self._agent("Implementer", "stub-implementer-hold-last", IMPLEMENTER_TOOLS)
        reviewer = self._agent("Reviewer", "stub-reviewer-hold-last", REVIEWER_TOOLS)
        api_key = self._api_key()
        settings = self._settings(api_key, implementer, reviewer)

        status, made = self._gh_send("POST", "/stub/issues", {"title": ISSUE_TITLE, "body": ISSUE_BODY,
                                                               "author": "oaf-reader"})
        self.assertEqual(status, 201, made)
        number = made["number"]
        main_before = self._gh("state")["branches"]["main"]
        gh_before = self._gh("requests")
        status, _ = self._gh_send("POST", f"/stub/issues/{number}/labels", {"label": "oaf:build", "actor": MAINTAINER})
        self.assertEqual(status, 200)

        child, log = self._start_driver(settings)
        try:
            self._loop(child, log, number, implementer, reviewer, api_key)
        except BaseException:
            # The driver's log, redacted, so a failure says what the driver saw.
            self._stop_driver(child)
            text = log.read_text(errors="replace")
            for secret in self._secrets:
                text = text.replace(secret, "[redacted]")
            sys.stderr.write("--- factory driver log (redacted, last 60 lines)\n"
                             + "\n".join(text.splitlines()[-60:]) + "\n")
            raise
        self._read_outcome(child, log, number, implementer, reviewer, api_key, main_before, gh_before)

    def _loop(self, child, log, number, implementer, reviewer, api_key) -> None:
        try:
            self.implement_run = self._scan_held(child, implementer, api_key, "implementer")
            self.review_run = self._scan_held(child, reviewer, api_key, "reviewer")
            deadline = time.monotonic() + LOOP_TIMEOUT_S
            while "oaf:reviewed" not in self._issue(number)["labels"]:
                self.assertIsNone(child.poll(), "the driver exited before the issue was reviewed")
                if "oaf:failed" in self._issue(number)["labels"] or time.monotonic() > deadline:
                    self.fail(f"the loop did not end reviewed: {self._issue(number)['labels']}")
                time.sleep(1)
            # Two more passes, so a pass that would act again on the finished issue gets the chance.
            time.sleep(3)
            self.assertIsNone(child.poll(), "the driver exited on its own")
        finally:
            self._stop_driver(child)

    def _read_outcome(self, child, log, number, implementer, reviewer, api_key, main_before, gh_before) -> None:
        implement_run, review_run = self.implement_run, self.review_run
        driver_log = log.read_text(errors="replace")

        view = self._issue(number)
        with self.subTest("the issue ends reviewed, with the driver's own label swaps"):
            self.assertEqual(view["labels"], ["oaf:reviewed"])
            events = [(e["event"], e["label"]["name"], e["actor"]["login"]) for e in view["events"]]
            self.assertEqual(events[0], ("labeled", "oaf:build", MAINTAINER))
            for wanted in (("labeled", "oaf:building", DRIVER_LOGIN), ("unlabeled", "oaf:build", DRIVER_LOGIN),
                           ("labeled", "oaf:reviewed", DRIVER_LOGIN), ("unlabeled", "oaf:building", DRIVER_LOGIN)):
                self.assertIn(wanted, events)
            self.assertTrue(all(actor == DRIVER_LOGIN for _, _, actor in events[1:]), events)

        with self.subTest("each agent ran once, from the claim, marked untrusted"):
            claims = set()
            for agent_id, run_id, stage in ((implementer, implement_run, "implement"), (reviewer, review_run, "review")):
                self.assertEqual(self._only_run(agent_id, 1), run_id)
                run = self._wait_terminal(run_id, 60)
                self.assertEqual(run["status"], "succeeded", run.get("status_reason"))
                self.assertIs(run.get("untrusted_input_seen"), True, run)
                factory = run["input"]["factory"]
                self.assertEqual((factory["repository"], factory["issue"], factory["stage"]), (REPOSITORY, number, stage))
                self.assertEqual(run["input"]["issue"]["title"], ISSUE_TITLE)
                claims.add(factory["claim_id"])
            self.assertEqual(len(claims), 1, claims)

        state = self._gh("state")
        (opened,) = [p["output"] for p in self._completed(implement_run, "git.open_pull_request")]
        pr_number = opened["number"]
        with self.subTest("one pull request, from the implementer run's own branch"):
            mine = [p for p in state["pulls"] if p["head"]["ref"] == run_branch(implement_run)]
            self.assertEqual(len(mine), 1, state["pulls"])
            self.assertEqual(len(state["pulls"]), 1, state["pulls"])
            self.assertEqual((mine[0]["number"], mine[0]["state"], mine[0]["base"]["ref"]), (pr_number, "open", "main"))
            self.assertEqual(mine[0]["files"], [["A", "HELLO.md"]])
            self.assertEqual(state["branches"]["main"], main_before, "main moved")

        with self.subTest("one COMMENT review carrying the reviewer run's marker"):
            reviews = self._gh(f"pulls/{pr_number}/reviews")
            self.assertEqual(len(reviews), 1, reviews)
            review = reviews[0]
            self.assertEqual((review["state"], review["user"]["login"]), ("COMMENTED", BOX_LOGIN))
            self.assertTrue(review["body"].startswith("Verdict: comment\n\n"), review["body"][:80])
            self.assertIn(f"<!-- oaf-run:{review_run} -->", review["body"])
            (posted,) = self._completed(review_run, "github.post_pull_request_review")
            self.assertIsNone(posted.get("error"), posted)
            self.assertEqual((posted["output"]["review_id"], posted["output"]["verdict"]), (review["id"], "comment"))
            self.assertEqual(posted["input"]["number"], pr_number)
            (files,) = self._completed(review_run, "github.get_pull_request_files")
            self.assertEqual([f["filename"] for f in files["output"]["files"]], ["HELLO.md"])
            for payload in (posted, files):
                self.assertIs(payload["untrusted"], True, payload["tool_id"])

        with self.subTest("the driver's summary names both runs, the pull request and the verdict"):
            mine = [c for c in view["comments"] if c["user"]["login"] == DRIVER_LOGIN]
            self.assertEqual(len(mine), len(view["comments"]), "a comment by someone other than the driver")
            summaries = [c["body"] for c in mine if "finished:" in c["body"]]
            self.assertEqual(len(summaries), 1, [c["body"][:80] for c in mine])
            summary = summaries[0]
            self.assertIn("finished: **reviewed**", summary)
            self.assertIn(f"{self.ui}/runs/{implement_run}", summary)
            self.assertIn(f"{self.ui}/runs/{review_run}", summary)
            self.assertIn(f"- Pull request: #{pr_number}", summary)
            self.assertIn("- Verdict: `comment`", summary)
            self.assertIn(review["html_url"], summary)

        with self.subTest("the forge: the box's token only through the broker, the driver's only directly"):
            gh_after = self._gh("requests")
            delta = {side: {r: gh_after[side][r] - gh_before[side][r] for r in gh_after[side]}
                     for side in ("authorized", "driver", "refused")}
            self.assertEqual(sum(delta["refused"].values()), 0, delta["refused"])
            self.assertEqual(delta["authorized"]["api_reviews_create"], 1)
            self.assertGreaterEqual(delta["authorized"]["api_pull_files"], 1)
            self.assertGreaterEqual(delta["authorized"]["api_user"], 1)
            self.assertEqual(delta["authorized"]["api_pulls_create"], 1)
            # The box never touched the issue surface; the driver never touched git or a review.
            for route in ("api_issues", "api_collaborators"):
                self.assertEqual(delta["authorized"][route], 0, route)
            for route in ("git_info_refs", "git_upload_pack", "git_receive_pack", "api_reviews_create",
                          "api_pulls_create"):
                self.assertEqual(delta["driver"][route], 0, route)
            self.assertGreaterEqual(delta["driver"]["api_issues"], 5)
            self.assertGreaterEqual(delta["driver"]["api_collaborators"], 1)

        with self.subTest("no secret in any form in the driver's logs"):
            named = box_probe.forms(GITHUB_TOKEN, STUB_KEY)
            for what, value in (("driver token", DRIVER_TOKEN), ("driver api key", api_key)):
                for i, form in enumerate(box_probe.encoded_forms(value)):
                    named.setdefault(f"{what}, form {i}", form)
            # The scan bites: each secret planted in a copy of the log is reported.
            for planted in (GITHUB_TOKEN, DRIVER_TOKEN, api_key, STUB_KEY):
                self.assertTrue(secret_hits(driver_log + planted, named), "the log scan missed a planted secret")
            # And the log is the driver's real log: it records the claim and both runs.
            self.assertRegex(driver_log, rf"#{number}: claimed, attempt 1, authorized by {MAINTAINER}")
            self.assertIn(f"implement run {implement_run}", driver_log)
            self.assertIn(f"review run {review_run}", driver_log)
            self.assertIn(f"#{number}: attempt 1 reviewed", driver_log)
            self.assertEqual(secret_hits(driver_log, named), [], "secret forms in the driver's log")

        with self.subTest("nothing labelled with either run remains"):
            self._no_leftovers(implement_run)
            self._no_leftovers(review_run)


if __name__ == "__main__":
    unittest.main()
