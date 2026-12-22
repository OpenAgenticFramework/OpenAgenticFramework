#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The checks of the phase 1 and phase 2 exit runs (glue#36, glue#74), for tests/exit/phase1.sh and
tests/exit/phase2.sh.

Each subcommand prints exactly one result line and exits 0 only on PASS:

  PASS <line> <what was shown>
  FAIL <line> <why>
  NOT RUN <line> <why>        (could not look; fails the run like FAIL)

"Could not look" is never "nothing wrong": a `gh` call that fails, an empty answer, or a release
that names nothing to check is NOT RUN, not PASS.

Subcommands (run from the repository root; `gh` must be authenticated for the forge ones):

  markers <log>          the e2e lines (1-5) as e2e/exit_phase1/ printed them into <log>
  suite-ci <label> [why] the test a line names reported PASSED, by name, in its CI job's log on the
                         pinned commit of its piece (line-2-suite, line-3-suite, line-5-suite, E3-suite)
  local-plan <label>     what tests/exit/pinned_suite.sh runs for a phase 2 suite line: the repository,
                         the pinned commit, the mode (db or docker) and the test ids, one per line
  local-result <label> <rc> <log>
                         that suite line from pytest's exit status and its -v -rA log
  redact                 stdin to stdout with connection-string credentials and password= values
                         replaced by ***
  smoke-lines <rc> <log> E1-live, E4-webhook and E8-live from the release gate's log (its smoke runs
                         the diagnostic E2E on a fresh install)
  chaos-result <ctl-rc> <ctl-log> <rc> <log> <repeat>
                         E5 from the chaos negative control and chaos_restart_whole_platform_mid_run
  topology-result <rc> <log>
                         E9 and E2-live from tests/topology/run.sh
  guard-result <rc> <log>
                         guard-phase-2 from `python -m oaf_api.db.guard --phase 2`
  project-ok <name>      the stack's compose project is one of the exit run's own names (see PROJECT)
                         and does not exist yet
  gate-result <rc> <log> [label]
                         line 6 (phase 1) or G-release-gate (phase 2) from the release gate's exit
                         status and its restore drill and upgrade lines
  protection             `main` protected with the required checks on every repository with code
  kernel-gate            every kernel version the release pins went through oaf-kernel's tag gate
                         (a missing nightly only on a recorded maintainer decision, see the record)
  owner-actions          the plan's owner-actions table: each issue closed, or dated in the record
  operator-guide         docs/operations/ exists with the pages a first install follows

Standard library only, like every script in this repository. The evaluation of each check is a pure
function of what the forge returned, so tests/test_exit_checks.py can plant every failure.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import LIBRARY_PIECES, kernel_tag, load  # noqa: E402

ORG = "OpenAgenticFramework"
GLUE = ORG
KERNEL_REPO = "oaf-kernel"
RELEASE = "release.yaml"
# The phase exit records are the maintainers' own review of each phase and are not
# published. Point OAF_EXIT_RECORDS at the directory holding them to run the two checks
# that read them. Without it the two behave differently, and the difference is deliberate:
# check_owner_actions reports NOT RUN, a refusal to answer rather than a pass, because it
# has nothing else to go on; check_kernel_gate carries on with no decisions, which can only
# move a dependent from waived into problems, so it FAILS loudly and never passes something
# a record would have had to waive. Neither can pass for want of a record.
# A maintainer decision for a kernel tag counts from whichever record holds it.
_RECORD_DIR = os.environ.get("OAF_EXIT_RECORDS", "")
RECORD = os.path.join(_RECORD_DIR, "phase-1-exit.md") if _RECORD_DIR else ""
RECORDS = tuple(os.path.join(_RECORD_DIR, n)
                for n in ("phase-1-exit.md", "phase-2-exit.md")) if _RECORD_DIR else ()

# The e2e lines and the names e2e/exit_phase1/test_exit_phase1.py prints for them.
E2E_LINES = {
    "1": "clean install reaches Home through setup with no hand edits",
    "2": "two tenants: neither reads the other's rows or secrets through the API",
    "3": "a publisher creates a buyer tenant by API",
    "4": "a provider key is added, tested, and never readable again",
    "5": "the buyer_restored email reaches the publisher's admins",
}
MARKER = re.compile(r"^EXIT-LINE (PASS|FAIL|NOT RUN) ([0-9]+)(?: (.*))?$")

# Plan amendment A6 (1): the checks `main` must require, wherever the repository runs them.
REQUIRED_WHERE_RUN = ("guard", "db-tests", "isolation", "test")
# Release pieces and the repository each is built in, for the checks `main` must require there.
# `runner-check` and `caddy` are public third-party images with no repository of ours. `postgres`
# does have one now (oaf-postgres) and is still absent here deliberately: that repository builds an
# image and runs no suite, so it has none of REQUIRED_WHERE_RUN's checks to require. Adding it needs
# those checks to exist there first (OpenAgenticFramework#197).
PIECE_REPOS = {
    "api": "oaf-api",
    "ui": "oaf-ui",
    "runner": "oaf-runner",
    "engines-minimal": "oaf-engines",
    "orchestrator": "oaf-orchestrator",
    "triggers": "oaf-triggers",
    "box-diagnostic": "oaf-box",
    "box-ingestion": "oaf-engines",
    "box-workflow": "oaf-box",
    **LIBRARY_PIECES,
}
# Repositories with code that are not release pieces: the kernel every piece pins, and this one.
EXTRA_CODE_REPOS = (KERNEL_REPO, GLUE)

# The phase 1 plan's owner-actions table (in the maintainers' private notes, not published).
OWNER_ACTIONS = (39, 41, 42, 43)

# The operator guide pages a first install follows, in reading order (docs/operations/README.md).
GUIDE_PAGES = ("README.md", "install.md", "first-run.md", "provider-key.md")

RUN_URL = re.compile(r"https://github\.com/" + ORG + r"/([A-Za-z0-9_.-]+)/actions/runs/([0-9]+)")


class CouldNotLook(Exception):
    """A forge read failed or answered nothing. Reported as NOT RUN, never as a pass."""


def gh_json(*args: str) -> object:
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CouldNotLook(f"gh {' '.join(args[:2])}: {exc}") from None
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        raise CouldNotLook(f"gh {' '.join(args[:2])}: {msg[-1] if msg else 'exit ' + str(proc.returncode)}")
    try:
        return json.loads(proc.stdout)
    except ValueError:
        raise CouldNotLook(f"gh {' '.join(args[:2])}: not JSON") from None


# ------------------------------------------------------------------------------------- markers


def eval_markers(text: str) -> list[tuple[str, str, str]]:
    """One (outcome, line, detail) per e2e line, in order. A line printed twice keeps the worst; a
    line never printed is NOT RUN (the e2e stopped before it, or never started)."""
    seen: dict[str, tuple[str, str]] = {}
    rank = {"PASS": 0, "NOT RUN": 1, "FAIL": 2}
    for raw in text.splitlines():
        m = MARKER.match(raw.strip())
        if not m:
            continue
        outcome, line, detail = m.group(1), m.group(2), m.group(3) or ""
        if line not in E2E_LINES:
            continue
        if line not in seen or rank[outcome] > rank[seen[line][0]]:
            seen[line] = (outcome, detail)
    out = []
    for line in E2E_LINES:
        if line in seen:
            out.append((seen[line][0], line, seen[line][1]))
        else:
            out.append(("NOT RUN", line, "the e2e printed no result for this line"))
    return out


# ------------------------------------------------------------------------------------ suite-ci

# The oaf-api test each line names as "shown by" (the plan's exit table) and the CI job that runs
# it. The evidence is that test, by name, reported PASSED in that job's log on the pinned commit. A
# green job alone is not: it says nothing about whether the named test ran, and a job that runs
# `pytest -q` names no passing test, so its log cannot show it.
SUITES = {
    "line-2-suite": ("isolation", "test_neither_tenant_reads_the_others_rows_or_secrets_through_the_api"),
    "line-3-suite": ("db-tests", "test_create_buyer_sits_under_its_publisher"),
    "line-5-suite": ("db-tests", "test_buyer_restored_emails_publisher_admins_once"),
    # Phase 2, E3 (Task 13, oaf-api#38): oaf-api's `isolation` job runs `pytest -q -rA`, so its log
    # names each passing test.
    "E3-suite": ("isolation", "test_neither_tenant_reads_the_others_files_through_the_api_or_a_signed_link"),
}
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def test_results(log_text: str, test: str) -> set[str]:
    """The outcomes pytest printed for `test` (any parametrisation), from -v or -rA lines."""
    name = re.escape(test)
    found = set()
    for raw in log_text.splitlines():
        line = ANSI.sub("", raw)
        if not re.search(rf"::{name}(\[[^\]]*\])?(\s|$)", line):
            continue
        m = re.search(r"\b(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b", line)
        if m:
            found.add(m.group(1))
    return found


def eval_suite_log(commit: str, job: str, test: str, check_runs: list[dict], log_text: str | None,
                   pending: str = "", repo: str = "oaf-api") -> tuple[str, str]:
    where = f"{repo} {commit[:7]}"
    tail = f": PENDING {pending}" if pending else ""
    runs = [r for r in check_runs if r.get("name") == job]
    if not runs:
        return "NOT RUN", f"no `{job}` job on {where}{tail}"
    bad = [r for r in runs if r.get("status") != "completed" or r.get("conclusion") != "success"]
    if bad:
        return "FAIL", f"`{job}` on {where} is {bad[0].get('status')}/{bad[0].get('conclusion')}"
    if log_text is None:
        return "NOT RUN", f"could not read `{job}`'s log on {where}"
    got = test_results(log_text, test)
    if got & {"FAILED", "ERROR", "XPASS"}:
        return "FAIL", f"{test} reported {sorted(got)} in `{job}` on {where}"
    if got == {"PASSED"}:
        return "PASS", f"{test} PASSED in `{job}` on the pinned {where}"
    if got:
        return "FAIL", f"{test} reported {sorted(got)}, not PASSED, in `{job}` on {where}"
    return "NOT RUN", (f"`{job}`'s log on {where} names no result for {test} (a `pytest -q` log names no "
                       f"passing test; the job needs -rA or a junit report to show it){tail}")


def gh_text(*args: str) -> str:
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CouldNotLook(f"gh {' '.join(args[:2])}: {exc}") from None
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        raise CouldNotLook(f"gh {' '.join(args[:2])}: {msg[-1] if msg else 'exit ' + str(proc.returncode)}")
    return proc.stdout


JOB_URL = re.compile(r"/actions/runs/[0-9]+/job/([0-9]+)")


def actions_job_id(check_run: dict) -> str | None:
    """The Actions job behind a check run, from its details_url (`.../actions/runs/<run>/job/<job>`).
    None when it names no job: the log is then unread, never fetched by a guessed id."""
    m = JOB_URL.search(str(check_run.get("details_url") or check_run.get("html_url") or ""))
    return m.group(1) if m else None


def job_log(repo: str, job_id: object) -> str | None:
    """A job's log, or None. Newer gh refuses output with terminal escapes unless told to allow
    them; older gh has no such flag and prints them as they are."""
    if job_id is None:
        return None
    path = f"repos/{ORG}/{repo}/actions/jobs/{job_id}/logs"
    try:
        return gh_text("api", "--allow-escape-sequences", path)
    except CouldNotLook:
        pass  # older gh: no such flag (its error's last line is the usage text, so not matched on)
    try:
        return gh_text("api", path)
    except CouldNotLook:
        return None


def check_suite_ci(manifest: dict, label: str, pending: str) -> tuple[str, str]:
    job, test = SUITES[label]
    commit = manifest["pieces"]["api"].get("commit", "")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        return "NOT RUN", "release.yaml's api piece carries no commit to look up"
    runs = gh_json("api", f"repos/{ORG}/oaf-api/commits/{commit}/check-runs?per_page=100").get("check_runs", [])
    log_text = None
    mine = [r for r in runs if r.get("name") == job]
    if mine:
        logs = [job_log("oaf-api", actions_job_id(r)) for r in mine]
        log_text = None if any(t is None for t in logs) else "\n".join(logs)
    return eval_suite_log(commit, job, test, runs, log_text, pending)


# ----------------------------------------------------------------------------------- protection


def code_repos(manifest: dict) -> list[str]:
    repos = [PIECE_REPOS[p] for p in manifest["pieces"] if p in PIECE_REPOS]
    return sorted(set(repos) | set(EXTRA_CODE_REPOS))


def eval_protection(per_repo: dict[str, tuple[list[str] | None, list[str]]]) -> tuple[str, str]:
    """per_repo: repo -> (required contexts, or None when main is not protected; check names that ran
    on main). Each of REQUIRED_WHERE_RUN that a repository runs must be required there."""
    if not per_repo:
        return "NOT RUN", "no repository to check"
    problems = []
    for repo, (required, ran) in sorted(per_repo.items()):
        if required is None:
            problems.append(f"{repo}: main is not protected")
            continue
        missing = [c for c in REQUIRED_WHERE_RUN if c in ran and c not in required]
        if missing:
            problems.append(f"{repo}: runs but does not require {', '.join(missing)}")
    if problems:
        return "FAIL", "; ".join(problems)
    return "PASS", f"main protected with its required checks on {len(per_repo)} repositories"


def check_protection(manifest: dict) -> tuple[str, str]:
    per_repo: dict[str, tuple[list[str] | None, list[str]]] = {}
    for repo in code_repos(manifest):
        try:
            prot = gh_json("api", f"repos/{ORG}/{repo}/branches/main/protection/required_status_checks")
            required: list[str] | None = list(prot.get("contexts") or [])
        except CouldNotLook as exc:
            if "Not Found" in str(exc) or "not protected" in str(exc).lower():
                required = None
            else:
                raise
        runs = gh_json("api", f"repos/{ORG}/{repo}/commits/main/check-runs?per_page=100")
        ran = sorted({r.get("name", "") for r in runs.get("check_runs", [])})
        if not ran:
            raise CouldNotLook(f"{repo}: no check runs on main to compare with")
        per_repo[repo] = (required, ran)
    return eval_protection(per_repo)


# ---------------------------------------------------------------------------------- kernel-gate


def kernel_versions(manifest: dict) -> list[str]:
    """The kernel tags the release is built on: the tag part of each `kernel:` value, so a
    rev-pinned piece (`0.8.0+<commit>`) is gated on the release record of v0.8.0."""
    return sorted({kernel_tag(f["kernel"]) for f in manifest["pieces"].values()
                   if f.get("kernel", "none") != "none"})


def eval_kernel_gate(
    version: str,
    issue: dict | None,
    tag_sha: str,
    dependents: list[str],
    runs: dict[str, dict],
    decisions: list[dict] | None = None,
) -> tuple[str, str]:
    """The tag gate of oaf-kernel docs/RELEASING.md, as far as the forge can show it: a closed
    release issue for the tag, naming the tagged commit, linking for every dependent a scheduled
    `kernel-contract.yml` run that succeeded and whose log records installing the tagged kernel
    commit (`kernel commit: <sha>`, the same value its job summary's `kernel sha:` line carries;
    the summary itself is not readable through the API).

    A dependent with no such run passes only on a recorded maintainer decision (`decisions`, from
    the record's *Maintainer decisions* table): a dated row naming this version and exactly this
    dependent, linking a comment that is on this same release issue and names the dependent. It
    stands in for that one dependent's run and nothing else; the closed issue and the tagged
    commit are still required."""
    name = f"Kernel release v{version}"
    if issue is None:
        return "FAIL", f"no oaf-kernel issue titled '{name}': the tag skipped the gate"
    ref = f"oaf-kernel#{issue['number']}"
    if issue.get("state") != "CLOSED":
        return "FAIL", f"{ref} ('{name}') is still open: the gate was not completed"
    text = issue.get("text", "")
    if tag_sha not in text:
        return "FAIL", f"{ref} does not name the tagged commit {tag_sha}"
    if not dependents:
        return "NOT RUN", f"dependents.yaml at v{version} lists no repository"
    linked = {}
    for repo, run_id in RUN_URL.findall(text):
        linked.setdefault(repo, []).append(run_id)
    problems = []
    waived = []
    for dep in dependents:
        problem = _dependent_problem(dep, linked.get(dep, []), tag_sha, runs)
        if problem is None:
            continue
        decision = _decision_for(version, dep, issue, decisions or [])
        if decision is None:
            problems.append(problem)
        else:
            waived.append(f"{dep} by maintainer decision of {decision['date']} ({decision['link']})")
    if problems:
        return "FAIL", f"{ref}: " + "; ".join(problems)
    nightly = len(dependents) - len(waived)
    detail = f"v{version}: {ref} closed, names {tag_sha[:7]}, a green nightly linked for {nightly} dependents"
    if waived:
        detail += "; " + "; ".join(waived)
    return "PASS", detail


def _dependent_problem(dep: str, ids: list[str], tag_sha: str, runs: dict[str, dict]) -> str | None:
    """Why `dep` has no qualifying nightly among the runs the release issue links, or None."""
    if not ids:
        return f"{dep}: no run linked"
    good = [
        i for i in ids
        if (r := runs.get(i)) and r.get("event") == "schedule" and r.get("conclusion") == "success"
        and str(r.get("path", "")).endswith("kernel-contract.yml")
    ]
    if not good:
        return f"{dep}: no linked run is a successful scheduled kernel-contract.yml"
    # The run's own record of the kernel commit it installed. Not the run's head_sha: that is
    # the dependent's commit, never the kernel's.
    tested = [i for i in good if tag_sha in runs[i].get("kernel_shas", [])]
    if not tested:
        seen = sorted({k[:7] for i in good for k in runs[i].get("kernel_shas", [])}) or ["none read"]
        return f"{dep}: no linked run installed kernel {tag_sha[:7]} (its logs name {', '.join(seen)})"
    return None


def _decision_for(version: str, dep: str, issue: dict, decisions: list[dict]) -> dict | None:
    """The recorded maintainer decision that stands in for `dep`'s nightly at `version`, or None.
    Strict: the row names this version and exactly this dependent, and its link is a comment on
    this same release issue (read from the forge) whose text names the dependent."""
    comments = issue.get("comments", {})
    for d in decisions:
        if d["version"] != version or d["dependent"] != dep:
            continue
        m = DECISION_LINK.fullmatch(d["link"])
        if not m or int(m.group(1)) != issue["number"]:
            continue
        body = comments.get(d["link"])
        if body is None or dep not in body:
            continue
        return d
    return None


KERNEL_SHA_LINE = re.compile(r"^\S*Z kernel commit: ([0-9a-f]{40})\s*$")


def kernel_shas_in_log(log_text: str) -> list[str]:
    """The kernel commits a kernel-contract job printed it resolved (`kernel commit: <sha>` as
    output, after the runner's timestamp; the echoed command line is not a match)."""
    out = []
    for raw in log_text.splitlines():
        m = KERNEL_SHA_LINE.match(ANSI.sub("", raw).strip())
        if m:
            out.append(m.group(1))
    return out


# The record's *Maintainer decisions* table: | kernel version | dependent | decision link | date |
DECISIONS_HEADING = re.compile(r"^##\s+Maintainer decisions\s*$")
DECISION_ROW = re.compile(
    r"^\|\s*v?(\d+\.\d+\.\d+)\s*\|\s*([A-Za-z0-9_.-]+)\s*\|\s*(\S+)\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|$")
DECISION_LINK = re.compile(r"https://github\.com/" + ORG + r"/" + KERNEL_REPO + r"/issues/(\d+)#issuecomment-\d+")


def decisions_in_record(record_text: str) -> list[dict]:
    """The rows of the record's *Maintainer decisions* table (that section only). A row counts only
    with all four cells: a kernel version, one dependent, a link and a YYYY-MM-DD date."""
    out = []
    inside = False
    for raw in record_text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            inside = bool(DECISIONS_HEADING.match(line))
            continue
        if not inside:
            continue
        m = DECISION_ROW.match(line)
        if m:
            out.append({"version": m.group(1), "dependent": m.group(2), "link": m.group(3), "date": m.group(4)})
    return out


def _tag_commit(version: str) -> str:
    ref = gh_json("api", f"repos/{ORG}/{KERNEL_REPO}/git/ref/tags/v{version}")
    obj = ref.get("object", {})
    if obj.get("type") == "tag":  # annotated: the tag object points at the commit
        obj = gh_json("api", f"repos/{ORG}/{KERNEL_REPO}/git/tags/{obj.get('sha')}").get("object", {})
    sha = obj.get("sha", "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise CouldNotLook(f"oaf-kernel tag v{version}: no commit")
    return sha


def _dependents(version: str) -> list[str]:
    import base64

    blob = gh_json("api", f"repos/{ORG}/{KERNEL_REPO}/contents/dependents.yaml?ref=v{version}")
    text = base64.b64decode(blob.get("content", "")).decode()
    return re.findall(r"^\s*-\s*repo:\s*([A-Za-z0-9_.-]+)\s*$", text, flags=re.M)


def check_kernel_gate(manifest: dict) -> tuple[str, str]:
    versions = kernel_versions(manifest)
    if not versions:
        return "NOT RUN", "release.yaml pins no kernel version"
    decisions = []
    for name in RECORDS:
        if Path(name).exists():
            decisions += decisions_in_record(Path(name).read_text())
    results = []
    for version in versions:
        found = gh_json("issue", "list", "-R", f"{ORG}/{KERNEL_REPO}", "--state", "all", "--search",
                        f'"Kernel release v{version}" in:title', "--json", "number,title,state", "--limit", "20")
        exact = [i for i in found if i.get("title", "").strip() == f"Kernel release v{version}"]
        issue = None
        if exact:
            num = exact[0]["number"]
            full = gh_json("issue", "view", str(num), "-R", f"{ORG}/{KERNEL_REPO}", "--json", "number,state,body,comments")
            text = (full.get("body") or "") + "\n" + "\n".join(c.get("body", "") for c in full.get("comments", []))
            comments = {c.get("url", ""): c.get("body", "") for c in full.get("comments", []) if c.get("url")}
            issue = {"number": num, "state": full.get("state"), "text": text, "comments": comments}
        tag_sha = _tag_commit(version)
        deps = _dependents(version)
        runs: dict[str, dict] = {}
        if issue is not None:
            for repo, run_id in RUN_URL.findall(issue["text"]):
                try:
                    run = gh_json("api", f"repos/{ORG}/{repo}/actions/runs/{run_id}")
                    jobs = gh_json("api", f"repos/{ORG}/{repo}/actions/runs/{run_id}/jobs").get("jobs", [])
                except CouldNotLook:
                    continue  # an unreadable run is a run that does not count
                shas: list[str] = []
                for j in jobs:
                    shas += kernel_shas_in_log(job_log(repo, j.get("id")) or "")
                run["kernel_shas"] = shas
                runs[run_id] = run
        results.append(eval_kernel_gate(version, issue, tag_sha, deps, runs, decisions))
    worst = next((r for r in results if r[0] != "PASS"), None)
    if worst:
        return worst
    return "PASS", "; ".join(r[1] for r in results)


# -------------------------------------------------------------------------------- owner-actions

DATED_ROW = re.compile(r"^\|\s*glue#(\d+)\s*\|.*\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*$")


def dated_in_record(record_text: str) -> dict[int, str]:
    """glue#N -> date, from the record's owner-actions table (rows ending in a YYYY-MM-DD cell)."""
    out = {}
    for raw in record_text.splitlines():
        m = DATED_ROW.match(raw.strip())
        if m:
            out[int(m.group(1))] = m.group(2)
    return out


def eval_owner_actions(states: dict[int, str], dated: dict[int, str]) -> tuple[str, str]:
    if not states:
        return "NOT RUN", "no owner action to check"
    open_undated = [n for n, s in sorted(states.items()) if s != "CLOSED" and n not in dated]
    if open_undated:
        return "FAIL", "open with no owner date in " + RECORD + ": " + ", ".join(f"glue#{n}" for n in open_undated)
    closed = sum(1 for s in states.values() if s == "CLOSED")
    return "PASS", f"{closed} closed, {len(states) - closed} open and dated"


def check_owner_actions() -> tuple[str, str]:
    states = {}
    for n in OWNER_ACTIONS:
        states[n] = gh_json("issue", "view", str(n), "-R", f"{ORG}/{GLUE}", "--json", "state").get("state", "")
    if not RECORD:
        return "NOT RUN", "no exit record to read (set OAF_EXIT_RECORDS)"
    record = Path(RECORD)
    if not record.exists():
        return "NOT RUN", f"no exit record at {RECORD}"
    return eval_owner_actions(states, dated_in_record(record.read_text()))


# ------------------------------------------------------------------------------- operator-guide


def eval_operator_guide(root: Path) -> tuple[str, str]:
    ops = root / "docs" / "operations"
    if not ops.is_dir():
        return "FAIL", "docs/operations/ does not exist"
    missing = [p for p in GUIDE_PAGES if not (ops / p).is_file()]
    if missing:
        return "FAIL", "docs/operations/ lacks " + ", ".join(missing)
    stubs = [p for p in GUIDE_PAGES if "**Not written yet.**" in (ops / p).read_text()]
    if stubs:
        return "FAIL", "docs/operations/ pages still marked not written: " + ", ".join(stubs)
    if "docker compose up" not in (ops / "install.md").read_text():
        return "FAIL", "docs/operations/install.md does not give `docker compose up`, which the first run follows"
    return "PASS", f"docs/operations/ has {', '.join(GUIDE_PAGES)}; the first run follows install.md (line 1 is the run)"


# ------------------------------------------------------------------------------ project guard

# The only compose project the exit run may bring up and tear down: its own, named for its pid, and
# new. A kept stack (oaf-smoke-s20 and the like) can never match, and a name that already has
# anything under it is refused, so the run's teardown can only remove what the run made.
PROJECT = re.compile(r"oaf-smoke-(exit1(gate)?|exit2(gate|guard|pg|ctl|chaos)|topo-exit2)-[0-9]+")


def eval_project(name: str, existing: list[str] | None) -> tuple[bool, str]:
    if not PROJECT.fullmatch(name):
        return False, (f"project '{name}' is not one of the exit runs' own names (oaf-smoke-exit1-<pid>, "
                       "oaf-smoke-exit2gate-<pid> and the like): the exit run brings up and tears down only its own")
    if existing is None:
        return False, f"could not ask docker whether project '{name}' exists"
    if existing:
        return False, f"project '{name}' already has {len(existing)} object(s) ({', '.join(sorted(existing)[:3])}): refused"
    return True, f"project '{name}' is new"


def check_project(name: str) -> tuple[bool, str]:
    label = f"label=com.docker.compose.project={name}"
    found: list[str] = []
    for what in (["ps", "-a"], ["volume", "ls"], ["network", "ls"]):
        try:
            proc = subprocess.run(["docker", *what, "-q", "--filter", label], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return eval_project(name, None)
        if proc.returncode != 0:
            return eval_project(name, None)
        found += [f"{what[0]} {x}" for x in proc.stdout.split()]
    return eval_project(name, found)


# ---------------------------------------------------------------------------------- gate result


def eval_gate(rc: int, log_text: str) -> tuple[str, str]:
    """Line 6 from scripts/release_gate.sh: its exit status and its two lines, all three."""
    drill = [line for line in log_text.splitlines() if re.match(r"^(PASS|FAIL|NOT RUN).*restore drill", line)]
    upgrade = [line for line in log_text.splitlines() if re.match(r"^(PASS|FAIL|NOT RUN).*upgrade", line)]
    d, u = (drill[-1] if drill else ""), (upgrade[-1] if upgrade else "")
    if rc != 0:
        return "FAIL", f"release gate exited {rc} ('{d or 'no restore drill line'}', '{u or 'no upgrade line'}'; glue#146)"
    if not d.startswith("PASS") or not u.startswith("PASS"):
        return "FAIL", f"release gate: '{d or 'no restore drill line'}', '{u or 'no upgrade line'}' (glue#146)"
    return "PASS", f"release gate exited 0 on the pinned api: {d}; {u}"


# ------------------------------------------------------------------------------------- redact

# A connection string's credentials (`postgres://user:pass@`, `postgresql+psycopg://...@`) and a
# `password=` / `PGPASSWORD=` value, wherever a log line carries them. Used on every log line the
# exit harness prints (tests/exit/pinned_suite.sh).
_DSN = re.compile(r"\b((?:postgres(?:ql)?)(?:\+[a-z0-9]+)?://)[^@\s/]+@", re.I)
_KV = re.compile(r"\b(PGPASSWORD|password)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s&;,]+)", re.I)


def redact(line: str) -> str:
    line = _DSN.sub(r"\1***@", line)
    return _KV.sub(lambda m: f"{m.group(1)}{m.group(2)}***", line)


# ------------------------------------------------------------------------- phase 2: pinned suites

# The phase 2 exit lines shown by a test in another repository whose CI runs `pytest -q`, which
# names no passing test (oaf-orchestrator, oaf-runner, oaf-triggers): tests/exit/pinned_suite.sh
# runs these tests itself, at the commit release.yaml pins for the piece, the way that repository's
# job does (`db`: a throwaway Postgres 16 prepared by the repository's scripts/db_setup.sh with the
# oaf-api image its ci/oaf-api-image names; `docker`: `-m docker` against this host's engine), with
# `-v -rA` so every result is named. Each test must report PASSED, every parametrisation of it, and
# at least `count` PASSED lines in all: a test that was renamed away or collected nothing is NOT
# RUN, never a pass.
LOCAL_SUITES: dict[str, dict] = {
    # E1: Task 5's diagnostic task ends in each of the four terminal states on demand, read live
    # through the run's stream (four parametrisations).
    "E1-suite": {"piece": "orchestrator", "mode": "db", "count": 4, "tests": [
        "tests/db/test_diagnostic.py::test_trivial_run_ends_in_each_terminal_state_on_demand",
    ]},
    # E2: Task 2's isolation probes from a real box on this host's engine, with the negative
    # control (a box on a shared network does reach its sibling) that shows the probe can see.
    "E2-suite": {"piece": "runner", "mode": "docker", "count": 3, "tests": [
        "tests/contract/test_m10_real.py::test_negative_control_box_on_shared_network_reaches_sibling",
        "tests/contract/test_m10_real.py::test_box_cannot_reach_platform_database",
        "tests/contract/test_m10_real.py::test_box_cannot_reach_another_tenants_box",
    ]},
    # E4: one webhook, one schedule and one watcher each start a run (Tasks 6, 6b, 7).
    "E4-suite": {"piece": "triggers", "mode": "db", "count": 3, "tests": [
        "tests/db/test_webhooks.py::test_a_keyed_call_starts_the_run_under_the_firings_own_credential",
        "tests/db/test_schedule_loop.py::test_a_schedule_firing_starts_its_run_under_the_slots_bound_credential",
        "tests/db/test_watchers.py::test_watcher_three_new_items_start_three_runs",
    ]},
    # E6: the plan names this test exactly.
    "E6-suite": {"piece": "orchestrator", "mode": "db", "count": 1, "tests": [
        "tests/db/test_ledger.py::test_succeeded_then_timed_out_side_effect_not_repeated",
    ]},
    # E7: the plan's `test_lost_child_resolves_parent_as_failed` and "a failed child" were written
    # as one parametrised test (Task 3b): lost, failed, cancelled and timed out.
    "E7-suite": {"piece": "orchestrator", "mode": "db", "count": 4, "tests": [
        "tests/db/test_children.py::test_failed_lost_or_timed_out_child_resolves_parent_wait",
    ]},
    # E8: the brokered call from a real box, with the box's processes and filesystem scanned for
    # the secret (oaf-runner#4).
    "E8-suite": {"piece": "runner", "mode": "docker", "count": 1, "tests": [
        "tests/contract/test_git_box_real.py::test_brokered_provider_call_reaches_service_with_secret_absent_from_box",
    ]},
}


def local_plan(manifest: dict, label: str) -> list[str]:
    spec = LOCAL_SUITES[label]
    piece = manifest["pieces"].get(spec["piece"]) or {}
    commit = piece.get("commit", "")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise CouldNotLook(f"release.yaml's {spec['piece']} piece carries no commit to run")
    return [PIECE_REPOS[spec["piece"]], commit, spec["mode"], *spec["tests"]]


def eval_local(label: str, commit: str, rc: int, log_text: str) -> tuple[str, str]:
    spec = LOCAL_SUITES[label]
    repo = PIECE_REPOS[spec["piece"]]
    where = f"{repo} {commit[:7]}"
    names = [t.split("::", 1)[1] for t in spec["tests"]]
    got = {n: test_results(log_text, n) for n in names}
    bad = {n: sorted(o) for n, o in got.items() if o - {"PASSED"}}
    if bad:
        return "FAIL", f"on the pinned {where}: " + "; ".join(f"{n} reported {o}" for n, o in bad.items())
    missing = [n for n, o in got.items() if not o]
    if missing:
        return "NOT RUN", f"pytest named no result for {', '.join(missing)} on {where} (exit {rc})"
    if rc != 0:
        return "FAIL", f"pytest exited {rc} on {where} although every named test reported PASSED"
    # The -rA summary repeats each PASSED line, so count the progress lines only (`::name PASSED`).
    n = sum(1 for raw in log_text.splitlines()
            if re.search(r"::(" + "|".join(map(re.escape, names)) + r")(\[[^\]]*\])?\s+PASSED\b", ANSI.sub("", raw)))
    if n < spec["count"]:
        return "FAIL", f"{n} PASSED, expected at least {spec['count']}, on {where}"
    return "PASS", f"{n} passed / 0 skipped on the pinned {where} ({', '.join(names)})"


# ---------------------------------------------------------------------- phase 2: the live lines

# The release gate's smoke runs the diagnostic E2E (e2e/diagnostic/) on a fresh install of its own
# and prints this line only when the run, its brokered call and both webhook runs succeeded.
SMOKE_DIAG_OK = "smoke: diagnostic run succeeded; header-key webhook run succeeded"
DIAG_RUN = re.compile(r"(?:^|\s)diagnostic: run (run_[0-9a-f]+) succeeded with ([0-9]+) event\(s\); event latency p95 ([0-9.]+) s")
DIAG_HOOK = re.compile(r"(?:^|\s)diagnostic: ([a-z-]+) webhook trigger (\S+) started run (run_[0-9a-f]+)")


def eval_smoke_lines(rc: int, log_text: str) -> list[tuple[str, str, str]]:
    lines = [ANSI.sub("", raw).strip() for raw in log_text.splitlines()]
    ok = SMOKE_DIAG_OK in lines
    run = next((m for m in map(DIAG_RUN.search, lines) if m), None)
    hooks = [m for m in map(DIAG_HOOK.search, lines) if m]
    out = []
    if not ok or run is None:
        why = ("the release gate's smoke printed no diagnostic line" if not ok else
               "the diagnostic E2E printed no run line") + f" (gate exit {rc})"
        return [("NOT RUN" if not any("diagnostic" in l for l in lines) else "FAIL", label, why)
                for label in ("E1-live", "E4-webhook", "E8-live")]
    out.append(("PASS", "E1-live",
                f"diagnostic run {run.group(1)} started in a box and succeeded, {run.group(2)} event(s) read "
                f"while live, event latency p95 {run.group(3)} s (bound 1 s)"))
    kinds = sorted({m.group(1) for m in hooks})
    if {"header-key", "signing-secret"} <= set(kinds):
        out.append(("PASS", "E4-webhook", "; ".join(
            f"{m.group(1)} webhook {m.group(2)} started {m.group(3)}, which succeeded" for m in hooks)))
    else:
        out.append(("FAIL", "E4-webhook", f"webhook runs seen: {kinds or 'none'}; both header-key and signing-secret are required"))
    out.append(("PASS", "E8-live",
                f"run {run.group(1)}'s brokered call answered 200 and reached the diag-sink with the key, "
                "which only the broker holds"))
    return out


CHAOS_SCENARIO = "test_chaos_restart_whole_platform_mid_run"


def eval_chaos(ctl_rc: int, ctl_log: str, rc: int, log_text: str, repeat: int) -> tuple[str, str]:
    """E5. The suite runs `pytest -v -s`, so each repetition's own verdict line
    (`chaos: <scenario>-repNN-<hex> run <id>: ... -- ok` or `-- N violation(s)`) sits between the test
    id and pytest's PASSED, which then starts a line of its own: the repetitions are counted from the
    verdict lines, and pytest's closing summary must agree."""
    if "first-run: PASS chaos negative control" not in ctl_log:
        return ("FAIL" if ctl_log.strip() else "NOT RUN",
                f"the negative control (skip_ledger, chaos_kill_box_mid_step) was not caught (exit {ctl_rc}): "
                "no clean run is believed without it")
    scenario = CHAOS_SCENARIO.removeprefix("test_")
    reps: dict[str, str] = {}
    for raw in log_text.splitlines():
        m = re.search(rf"chaos: {scenario}-rep([0-9]+)-[0-9a-f]+ run (\S+): .* -- (ok|[0-9]+ violation\(s\))", ANSI.sub("", raw))
        if m:
            reps[m.group(1)] = m.group(3)
    bad = sorted(r for r, v in reps.items() if v != "ok")
    summary = [ANSI.sub("", l) for l in log_text.splitlines() if re.search(r"^=+ .*\b(passed|failed|error)", ANSI.sub("", l))]
    last = summary[-1] if summary else ""
    passed = int(m.group(1)) if (m := re.search(r"\b([0-9]+) passed", last)) else 0
    if bad:
        return "FAIL", f"repetition(s) {', '.join(bad)} reported violations ({len(reps)} verdict lines; exit {rc})"
    if not reps:
        return "NOT RUN", f"the chaos run printed no verdict line for {CHAOS_SCENARIO} (exit {rc})"
    if rc != 0 or "first-run: PASS chaos suite" not in log_text or re.search(r"\b(failed|error)", last):
        return "FAIL", f"the chaos run exited {rc} ('{last.strip('= ')}')"
    if len(reps) != repeat or passed != repeat:
        return "FAIL", f"{len(reps)} verdict line(s), pytest '{last.strip('= ')}', for {repeat} repetitions"
    return "PASS", (f"negative control caught; {CHAOS_SCENARIO} {len(reps)} of {repeat} repetitions ok, pytest "
                    f"'{last.strip('= ')}': each run reached a defined end with no step run twice and no orphan box "
                    "or run network after the restart")


TOPO_BOX = ("a box on the runner host reaches no database address", "reaches no internal listener on any host",
            "a box reaches no other run's box")


def eval_topology(rc: int, log_text: str) -> list[tuple[str, str, str]]:
    lines = [ANSI.sub("", raw).strip() for raw in log_text.splitlines()]
    results = [l for l in lines if re.match(r"^(PASS|FAIL) ", l)]
    verdict = "topology gate: PASS" in lines and rc == 0
    if not results:
        e9 = ("NOT RUN", "E9", f"the topology gate printed no line (exit {rc})")
    elif verdict and all(l.startswith("PASS") for l in results):
        e9 = ("PASS", "E9", f"API, orchestrator, trigger workers and runner on four hosts: {len(results)} "
                            "lines PASS (smoke, the diagnostic and webhook runs, isolation, egress, encryption)")
    else:
        failed = [l for l in results if not l.startswith("PASS")]
        e9 = ("FAIL", "E9", (failed[0] if failed else f"gate exit {rc} with no FAIL line")[:300])
    box = []
    for want in TOPO_BOX:
        hit = [l for l in results if want in l]
        if not hit:
            box.append(f"no line for '{want}'")
        elif not hit[-1].startswith("PASS"):
            box.append(hit[-1][:200])
    if not results:
        e2 = ("NOT RUN", "E2-live", f"the topology gate printed no line (exit {rc})")
    elif box:
        e2 = ("FAIL", "E2-live", "; ".join(box))
    else:
        e2 = ("PASS", "E2-live", "from a box on the runner host: no database address, no internal listener on "
                                 "any host and no other run's box reached (topology gate)")
    return [e9, e2]


def eval_guard(rc: int, log_text: str) -> tuple[str, str]:
    if "guard at phase 2: clean" in log_text and rc == 0:
        return "PASS", "python -m oaf_api.db.guard --phase 2: clean, on a database every module's chain migrated"
    findings = [l.strip() for l in log_text.splitlines() if "finding" in l or l.startswith("  ")]
    if rc == 1 and findings:
        return "FAIL", " ".join(findings)[:500]
    return "NOT RUN", f"the guard did not answer (exit {rc}): " + " ".join(log_text.strip().splitlines()[-2:])[:300]


# ------------------------------------------------------------------------------------------ main


def emit(outcome: str, line: str, detail: str) -> int:
    print(f"{outcome} {line} {detail}".rstrip())
    return 0 if outcome == "PASS" else 1


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = argv[0]
    if cmd == "redact":
        for line in sys.stdin:
            sys.stdout.write(redact(line))
        return 0
    if cmd == "markers":
        if len(argv) != 2:
            return 2
        try:
            text = Path(argv[1]).read_text(errors="replace")
        except OSError as exc:
            text = ""
            print(f"exit_checks: could not read {argv[1]}: {exc}", file=sys.stderr)
        rc = 0
        for outcome, line, detail in eval_markers(text):
            rc |= emit(outcome, f"line-{line}", f"({E2E_LINES[line]}) {detail}".rstrip())
        return rc
    if cmd == "project-ok":
        if len(argv) != 2:
            return 2
        ok, why = check_project(argv[1])
        print(("ok " if ok else "refused ") + why)
        return 0 if ok else 1
    if cmd == "gate-result":
        # gate-result <rc> <log> [label]: line-6 in phase 1, G-release-gate in phase 2.
        if len(argv) not in (3, 4):
            return 2
        try:
            rc, text = int(argv[1]), Path(argv[2]).read_text(errors="replace")
            outcome, detail = eval_gate(rc, text)
        except (ValueError, OSError) as exc:
            outcome, detail = "NOT RUN", f"could not read the release gate's result: {exc}"
        return emit(outcome, argv[3] if len(argv) == 4 else "line-6", detail)
    if cmd == "local-plan":
        if len(argv) != 2 or argv[1] not in LOCAL_SUITES:
            print(f"exit_checks: local-plan takes one of {sorted(LOCAL_SUITES)}", file=sys.stderr)
            return 2
        try:
            print("\n".join(local_plan(load(RELEASE), argv[1])))
        except CouldNotLook as exc:
            print(f"exit_checks: {exc}", file=sys.stderr)
            return 1
        return 0
    if cmd == "local-result":
        if len(argv) != 4 or argv[1] not in LOCAL_SUITES:
            return 2
        label = argv[1]
        try:
            commit = local_plan(load(RELEASE), label)[1]
            outcome, detail = eval_local(label, commit, int(argv[2]), Path(argv[3]).read_text(errors="replace"))
        except (CouldNotLook, ValueError, OSError) as exc:
            outcome, detail = "NOT RUN", f"could not read the suite's result: {exc}"
        return emit(outcome, label, detail)
    if cmd in ("smoke-lines", "topology-result"):
        if len(argv) != 3:
            return 2
        try:
            rc, text = int(argv[1]), Path(argv[2]).read_text(errors="replace")
            lines = eval_smoke_lines(rc, text) if cmd == "smoke-lines" else eval_topology(rc, text)
        except (ValueError, OSError) as exc:
            labels = ("E1-live", "E4-webhook", "E8-live") if cmd == "smoke-lines" else ("E9", "E2-live")
            lines = [("NOT RUN", label, f"could not read the log: {exc}") for label in labels]
        out = 0
        for outcome, label, detail in lines:
            out |= emit(outcome, label, detail)
        return out
    if cmd == "chaos-result":
        if len(argv) != 6:
            return 2
        try:
            ctl = Path(argv[2]).read_text(errors="replace") if Path(argv[2]).exists() else ""
            outcome, detail = eval_chaos(int(argv[1]), ctl, int(argv[3]),
                                         Path(argv[4]).read_text(errors="replace"), int(argv[5]))
        except (ValueError, OSError) as exc:
            outcome, detail = "NOT RUN", f"could not read the chaos result: {exc}"
        return emit(outcome, "E5", detail)
    if cmd == "guard-result":
        if len(argv) != 3:
            return 2
        try:
            outcome, detail = eval_guard(int(argv[1]), Path(argv[2]).read_text(errors="replace"))
        except (ValueError, OSError) as exc:
            outcome, detail = "NOT RUN", f"could not read the guard's result: {exc}"
        return emit(outcome, "guard-phase-2", detail)
    if cmd == "suite-ci":
        # suite-ci <label> [pending text]
        if len(argv) not in (2, 3) or argv[1] not in SUITES:
            print(f"exit_checks: suite-ci takes one of {sorted(SUITES)}", file=sys.stderr)
            return 2
        label, pending = argv[1], argv[2] if len(argv) == 3 else ""
        try:
            outcome, detail = check_suite_ci(load(RELEASE), label, pending)
        except CouldNotLook as exc:
            outcome, detail = "NOT RUN", str(exc)
        except Exception as exc:
            outcome, detail = "NOT RUN", f"{type(exc).__name__}: {exc}"
        return emit(outcome, label, detail)
    named = {
        "protection": ("A6-1-protection", lambda m: check_protection(m)),
        "kernel-gate": ("A6-3-kernel-tag-gate", lambda m: check_kernel_gate(m)),
        "owner-actions": ("A6-2-owner-actions", lambda m: check_owner_actions()),
        "operator-guide": ("A6-4-operator-guide", lambda m: eval_operator_guide(Path("."))),
    }
    if cmd not in named:
        print(f"exit_checks: unknown subcommand {cmd!r}", file=sys.stderr)
        return 2
    label, fn = named[cmd]
    if len(argv) == 2 and re.fullmatch(r"[A-Za-z0-9-]+", argv[1]):
        label = argv[1]  # phase 2 names these G-protection and G-kernel-gate
    try:
        manifest = load(RELEASE)
        outcome, detail = fn(manifest)
    except CouldNotLook as exc:
        outcome, detail = "NOT RUN", str(exc)
    except Exception as exc:  # a crash in a check is a check that did not run, and says why
        outcome, detail = "NOT RUN", f"{type(exc).__name__}: {exc}"
    return emit(outcome, label, detail)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
