#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The assistant benchmark: realistic build requests, run end to end on a fresh install with a real
model, each scored by a check that reads the API -- never the assistant's own words.

    OAF_BENCH_KEY_FILE=~/.oaf-live-key python3 -I scripts/assistant_bench/run.py

Heavy (a whole install): the runner host, the build host or the self-hosted runner; never the coordinator host.

1. **A fresh install**, unless ``OAF_BENCH_KEEP_DIR`` names an existing kept one: this checkout's
   ``scripts/first_run.sh`` with ``OAF_FIRSTRUN_KEEP=1`` under the project ``OAF_BENCH_PROJECT``
   (default ``oaf-smoke-bench-<pid>``; refused unless it is ``oaf-smoke-bench-*`` and new), the
   workflow box built for its root (``data.*`` and code steps need it). ``CI`` is dropped from the
   install's environment, as scripts/upgrade_e2e.py does, because the stack must outlive the setup.
2. **The live model**: a provider on the key, the model defaults set to it with no fallback.
3. **Each task** (scripts/assistant_bench/tasks.py): its hosts admitted, its setup, a builder
   conversation driven to a published agent or workflow (every card approved as the person), then
   its check, which exercises what was published. Per task: passed, assistant turns, messages sent,
   the workflow's test runs (for an agent, the runs of it the assistant made), approvals, wall time,
   tokens and dollars (both the install's own ``getUsage`` over the task's window: the bench is its
   install's only user, so no other user of the key is in them; the key's own delta is kept in the
   row's evidence, labelled as including other users).
4. **The report**: ``bench.json`` and ``bench.md`` in ``OAF_BENCH_OUT`` (default ``bench-out``),
   with one conversation transcript per task under ``conversations/`` and, for a task that did
   not pass, every event of the runs its build made under ``events/`` (the install, and with it
   the broker's log, is gone after the teardown).
5. **Teardown** of everything it installed, volumes and the workflow box image included, on every
   exit path (SIGTERM and SIGINT too); anything left turns the run into a failure.

Settings, from the environment:
  OAF_BENCH_KEY_FILE   the provider key's file on this host (required; read, never printed)
  OAF_BENCH_PROVIDER   provider kind, default ``openrouter``
  OAF_BENCH_MODEL      model in the provider's spelling, default ``anthropic/claude-sonnet-5.5``
  OAF_BENCH_TASKS      comma list of task ids (default all)
  OAF_BENCH_TASK_CAP_S a build's bound, default 900; OAF_BENCH_STALL_S, default 300
  OAF_BENCH_MIN_SCORE  fail the run below this many passes (default 0: the score is data)
  OAF_BENCH_TASK_BUDGET_USD  a build stops once the install has spent this much on it, by its own
                             accounting (getUsage), which no other user of the key moves (default 3; 0 or
                             less turns the cap off)
  OAF_BENCH_RESERVE_USD      no task starts while the key has less than this left (default 5): the
                             key is shared with other installs, so a run must never empty it.
                             Both guards fail CLOSED: a key whose spend or remaining credit cannot
                             be read (no answer, no limit, a provider with no such endpoint) runs
                             nothing unless the guard is set to 0
  OAF_BENCH_KEEP_DIR   bench an existing kept install instead (never the maintainer's tester); not torn down

Exit 0 when every task was judged and the teardown left nothing; 1 otherwise; 2 on missing settings.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts"))

import bench_api as bench  # noqa: E402
import bench_report as report  # noqa: E402
import bench_tasks as task_list  # noqa: E402
from bench_api import Fail  # noqa: E402

PROJECT = re.compile(r"oaf-smoke-bench-[0-9]+(-[0-9]+)?")
#: the maintainer's tester, and every other kept stack a person uses: never benched, never torn down.
REFUSED_KEEP = re.compile(r"oaf-smoke-tester")
DEFAULT_MODEL = "anthropic/claude-sonnet-5.5"
FIRST_RUN_TIMEOUT_S = 2700
SETTLE_S = 45
USAGE_SETTLE_S = 20


class Interrupted(BaseException):
    """SIGTERM or SIGINT. A BaseException, so the bench's broad ``except Exception`` guards (the
    events it keeps, the triggers it turns off) cannot swallow it: on 4 Dec a SIGTERM landed while
    a failed task's events were being saved, was recorded as "could not save", and the run went on
    spending until a second signal."""


def _interrupt(signum, _frame):
    raise Interrupted(signal.Signals(signum).name)


def number(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def read_kv(text: str, pattern: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        m = re.match(pattern, line)
        if m:
            out[m.group(1)] = m.group(2).strip("'\"")
    return out


def check_project(name: str, existing: list[str] | None) -> None:
    if not PROJECT.fullmatch(name):
        raise Fail(f"project {name!r} is not oaf-smoke-bench-<id>: refused, since it is torn down")
    if existing is None:
        raise Fail(f"could not ask docker whether project {name!r} exists")
    if existing:
        raise Fail(f"project {name!r} already has {len(existing)} object(s): refused")


def project_objects(project: str) -> list[str] | None:
    """Containers, networks and volumes labelled with the project, or None when docker could not say."""
    found = []
    for kind in (["ps", "-aq"], ["network", "ls", "-q"], ["volume", "ls", "-q"]):
        try:
            done = subprocess.run(["docker", *kind, "--filter", f"label=com.docker.compose.project={project}"],
                                  capture_output=True, text=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0:
            return None
        found += done.stdout.split()
    return found


class Install:
    """A fresh install of this checkout under the bench's own project, and its removal."""

    def __init__(self, project: str) -> None:
        self.project = project
        self.keep = Path.home() / ".oaf-firstrun" / project
        self.priv = Path(os.environ.get("OAF_BENCH_TMP") or tempfile.gettempdir()) / f"oaf-bench-{project}"
        self.owned = False

    def up(self, secrets: list[str]) -> None:
        check_project(self.project, project_objects(self.project))
        if self.keep.exists() or self.priv.exists():
            raise Fail(f"{self.keep} or {self.priv} already exists: refused")
        created = os.environ.get("OAF_BENCH_CREATED", "")
        if created:  # the workflow's backstop removes only a project recorded here
            with open(created, "a", encoding="utf-8") as f:
                f.write(self.project + "\n")
        self.owned = True
        self.priv.mkdir(mode=0o700)
        env = {k: v for k, v in os.environ.items() if k != "CI" and k not in ("OAF_BENCH_KEY_FILE",)}
        env.update(OAF_FIRSTRUN_KEEP="1", OAF_FIRSTRUN_PROJECT=self.project, TMPDIR=str(self.priv))
        env.setdefault("OAF_FIRSTRUN_WORKFLOW_BOX", "build")
        print(f"bench: installing {self.project} (first_run.sh, minutes)", flush=True)
        # Its own process group: an interrupt then stops the whole install (its image build and its
        # compose up), not only the shell, so nothing comes up after the teardown has run.
        proc = subprocess.Popen(["bash", "scripts/first_run.sh"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                start_new_session=True)
        try:
            stdout, _ = proc.communicate(timeout=FIRST_RUN_TIMEOUT_S)
        except (subprocess.TimeoutExpired, Interrupted) as exc:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=60)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            if isinstance(exc, Interrupted):
                raise
            raise Fail(f"setup: first_run.sh ran past {FIRST_RUN_TIMEOUT_S} s") from None
        done = subprocess.CompletedProcess(proc.args, proc.returncode, stdout or "", "")
        (self.priv / "first-run.log").write_text(report.redact(done.stdout + done.stderr, secrets))
        if done.returncode != 0 or "first-run: PASS" not in done.stdout:
            tail = report.redact((done.stdout + done.stderr).strip(), secrets).splitlines()[-6:]
            raise Fail(f"setup: first_run.sh exited {done.returncode}: {' | '.join(tail)[:600]}")

    def docker(self, args: list[str], timeout: float = 120) -> tuple[int, list[str]]:
        """One docker command: its exit status and the words it printed (ids). A test replaces
        this to see what the teardown asks of docker."""
        try:
            done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return -1, [type(exc).__name__]
        return done.returncode, done.stdout.split()

    def labels(self) -> list[tuple[str, list[str], list[str]]]:
        """``(filter, list command, remove command)`` for everything of the install, in the order
        it is removed: the runner's boxes and run networks first (a box attached to a compose
        network keeps it alive), then compose's containers, networks and volumes, then the workflow
        box image built for this install's root."""
        inst = f"label=org.openagenticframework.install={self.project}"
        comp = f"label=com.docker.compose.project={self.project}"
        img = f"label=org.openagenticframework.firstrun-project={self.project}"
        return [(inst, ["ps", "-aq"], ["rm", "-fv"]), (inst, ["network", "ls", "-q"], ["network", "rm"]),
                (comp, ["ps", "-aq"], ["rm", "-fv"]), (comp, ["network", "ls", "-q"], ["network", "rm"]),
                (comp, ["volume", "ls", "-q"], ["volume", "rm"]), (img, ["image", "ls", "-q"], ["image", "rm", "-f"])]

    def sweep(self, left: list[str]) -> None:
        for flt, ls, rm in self.labels():
            rc, ids = self.docker([*ls, "--filter", flt], 60)
            if rc != 0:
                left.append(f"docker {' '.join(ls)} {flt}: could not list")
            elif ids:
                self.docker([*rm, *sorted(set(ids))], 300)

    def down(self) -> list[str]:
        """Everything of the project removed -- containers, networks, volumes, the runner's boxes
        and the workflow box image -- and what is left, said. ``teardown.sh`` when the install got
        far enough to write it; the label sweep always, so an install that died before it (or a
        teardown that missed something) is still removed by the project's own labels. The private
        directory goes last whatever happened before it."""
        left: list[str] = []
        try:
            if not self.owned:
                return left
            self.sweep(left)
            teardown = self.keep / "teardown.sh"
            if teardown.is_file():
                try:
                    done = subprocess.run(["bash", str(teardown), "--volumes"], capture_output=True, text=True,
                                          timeout=600, check=False)
                    if done.returncode != 0:
                        left.append(f"teardown.sh: {(done.stdout + done.stderr).strip()[-300:]}")
                except subprocess.TimeoutExpired:
                    left.append("teardown.sh ran past 600 s")
            self.sweep(left)
            for flt, ls, _ in self.labels():
                rc, ids = self.docker([*ls, "--filter", flt], 60)
                if rc != 0:
                    left.append(f"could not read back docker {' '.join(ls)} {flt}")
                elif ids:
                    left.append(f"{len(set(ids))} object(s) left: docker {' '.join(ls)} {flt}")
            shutil.rmtree(self.keep, ignore_errors=True)
        finally:
            shutil.rmtree(self.priv, ignore_errors=True)
            if self.priv.exists():
                left.append(f"{self.priv} left")
        return left


def glue_sha() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=10, check=False).stdout.strip() or "?"
    except OSError:
        return "?"


def cost_row(row: report.Row, usage: dict, key_before: float | None, key_after: float | None) -> None:
    """The row's tokens and cost from the install's own accounting over the task's window: the
    bench is its install's only user, so that is the task's spend alone. The key's delta goes in
    the evidence beside it, labelled, since every other user of the same key moves it too. A
    window's unpriced calls are charged high (``bench_api.priced_spend``) and the row says so."""
    if usage.get("calls"):
        row.input_tokens, row.output_tokens = usage["input_tokens"], usage["output_tokens"]
        row.cost_usd = round(bench.priced_spend(usage), 4)
        if usage.get("unknown_usage_calls"):
            row.evidence["unpriced_calls"] = (f"{usage['unknown_usage_calls']} call(s) with no usage, charged "
                                              f"${bench.unpriced_charge(usage):.4f} each in the cost")
    elif usage:
        row.cost_usd = 0.0
    if key_before is not None and key_after is not None:
        row.evidence["key_delta_usd_includes_other_users"] = round(key_after - key_before, 4)


def save_events(api: bench.Api, conv, path: Path, secrets: list[str]) -> int:
    """For a task that did not pass, every event of the runs its build made -- the assistant's run,
    every run of each agent and workflow it made, and their children -- written to ``path`` as
    JSON lines, redacted. The install is torn down at the end of the run, and with it the only
    other record of why a step failed (a tool's 502: upstream, or the broker?)."""
    runs: list[str] = [conv.run_id] if conv.run_id else []
    for made, field in (("agent", "agent_id"), ("workflow", "workflow_id")):
        for t in conv.targets(made):
            runs += [str(r["id"]) for r in api.pages(f"/v1/runs?{field}={t}", limit=100, max_pages=3) if r.get("id")]
    runs += sorted(bench.descendants(api, set(runs), unfinished_only=False))
    seen, n = set(), 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for rid in runs:
            if rid in seen:
                continue
            seen.add(rid)
            for e in bench.run_events(api, rid):
                f.write(report.redact(json.dumps({"run_id": rid, **e}, default=str), secrets) + "\n")
                n += 1
    return n


def stop_triggers(api: bench.Api, conv, row: report.Row) -> None:
    """Every workflow the conversation made has its triggers confirmed off. Anything short of that
    is written into the row as ``triggers_left_on``, and main() then stops the whole run."""
    if conv is None:
        return
    try:
        made = conv.targets("workflow")
    except Exception as exc:  # noqa: BLE001 -- not knowing what was made is not knowing what is on
        row.evidence["triggers_left_on"] = f"the conversation's workflows could not be listed: {exc}"[:400]
        return
    stopped, left = 0, []
    for wf in made:
        try:
            stopped += bench.disable_triggers(api, wf)
        except (bench.TriggersLeftOn, Fail) as exc:
            left.append(str(exc))
    if stopped:
        row.evidence["triggers_disabled"] = stopped
    if left:
        row.evidence["triggers_left_on"] = "; ".join(left)[:600]


def run_task(ctx: task_list.Ctx, task: task_list.Task, kind: str, key: str, out: Path, secrets: list[str],
             cap_s: float, stall_s: float, budget_usd: float) -> report.Row:
    row = report.Row(id=task.id, kind=task.kind, title=task.title)
    began = time.monotonic()
    since = bench.utc_now()
    spent_before = bench.provider_usage_usd(kind, key)
    conv = None
    try:
        if task.hosts:
            bench.admit_hosts(ctx.api, ctx.tenant, task.hosts, bench.TASK_ROUTE_KINDS,
                              f"Assistant benchmark: {task.id}")
        if task.setup:
            task.setup(ctx)
        conv = bench.Conversation(ctx.api, task.mode, task.id)
        target, version = bench.build(ctx.api, task, conv, cap_s, stall_s, SETTLE_S,
                                      spent=lambda: bench.install_spend(ctx.api, since), budget_usd=budget_usd)
        row.build_s = round(time.monotonic() - began, 1)
        row.target_id = target
        row.test_runs = (bench.workflow_test_runs(ctx.api, target) if task.kind == "workflow"
                         else bench.agent_runs(ctx.api, target))
        ok, why = task.verify(ctx, target, version)
        row.finish(ok, f"check: {why}" if not ok else "")
        row.evidence["check"] = why
    except Fail as exc:
        row.finish(False, str(exc))
        if not row.build_s:
            row.build_s = round(time.monotonic() - began, 1)
    except Interrupted:
        raise
    except Exception as exc:  # noqa: BLE001 -- one task's surprise must not cost the others their rows
        row.finish(False, f"bench error: {type(exc).__name__}: {str(exc)[:300]}")
    finally:
        # Whatever happened -- a check, a failed or timed-out build, an interrupt -- every workflow
        # this conversation made has its triggers turned off: a published schedule or watcher
        # would keep running, and calling the model on the shared key, for the rest of the run.
        stop_triggers(ctx.api, conv, row)
    row.wall_s = round(time.monotonic() - began, 1)
    if conv is not None:
        row.conversation_id = conv.id
        row.messages_sent, row.approvals = conv.messages_sent, conv.approvals
        if getattr(conv, "stopped_after_publish", None):
            row.evidence["stopped_after_publish"] = conv.stopped_after_publish
        if conv.human_answers:
            row.evidence["forms_and_approvals_answered_in_test_runs"] = conv.human_answers
        row.model_calls, row.tool_calls = conv.model_calls, conv.tool_calls
        try:
            row.assistant_turns = conv.assistant_turns()
        except Fail:
            pass
        if not row.passed:
            try:
                row.evidence["events_saved"] = save_events(ctx.api, conv, out / "events" / f"{task.id}.jsonl", secrets)
            except Exception as exc:  # noqa: BLE001 -- evidence is best effort, never the task's outcome
                row.evidence["events_saved"] = f"could not: {type(exc).__name__}"
        (out / "conversations").mkdir(parents=True, exist_ok=True)
        (out / "conversations" / f"{task.id}.txt").write_text(report.redact("\n".join(conv.log), secrets) + "\n")
    time.sleep(USAGE_SETTLE_S)  # the provider's account of the key lags its answers by seconds
    cost_row(row, bench.platform_usage(ctx.api, since, bench.utc_now()), spent_before,
             bench.provider_usage_usd(kind, key))
    print(f"bench: {row.result} {task.id} in {row.wall_s:.0f} s"
          + (f": {report.redact(row.reason, secrets)}" if row.reason else ""), flush=True)
    return row


def main() -> int:
    signal.signal(signal.SIGTERM, _interrupt)
    signal.signal(signal.SIGINT, _interrupt)
    key_file = os.environ.get("OAF_BENCH_KEY_FILE", "").strip()
    out = Path(os.environ.get("OAF_BENCH_OUT") or "bench-out").expanduser()
    kind = os.environ.get("OAF_BENCH_PROVIDER") or "openrouter"
    model = os.environ.get("OAF_BENCH_MODEL") or DEFAULT_MODEL
    keep_raw = os.environ.get("OAF_BENCH_KEEP_DIR", "").strip()
    try:
        chosen = task_list.select(os.environ.get("OAF_BENCH_TASKS", ""))
    except ValueError as exc:
        print(f"RESULT: NOT RUN -- {exc}")
        return 2
    if not key_file or not Path(key_file).expanduser().is_file():
        print("RESULT: NOT RUN -- OAF_BENCH_KEY_FILE names no file on this host")
        return 2
    key = Path(key_file).expanduser().read_text().strip()
    if not key:
        print("RESULT: NOT RUN -- the key file is empty")
        return 2
    if keep_raw and (REFUSED_KEEP.search(keep_raw) or REFUSED_KEEP.search(str(Path(keep_raw).expanduser().resolve()))):
        print("RESULT: NOT RUN -- OAF_BENCH_KEEP_DIR names the tester, which is never benched")
        return 2
    secrets = [key]
    bench.SECRETS[:] = secrets
    out.mkdir(parents=True, exist_ok=True)
    project = os.environ.get("OAF_BENCH_PROJECT") or f"oaf-smoke-bench-{os.getpid()}"
    install = None if keep_raw else Install(project)
    rows: list[report.Row] = []
    left: list[str] = []
    notes = ["Cost and tokens are the install's own accounting (getUsage) over each task's window; the bench is "
             "its install's only user. The per-build cap reads the same number. The key's delta over the window "
             "is in each task's evidence and includes every other user of the key; the key's account is used "
             "only for the reserve.",
             "Each task's hosts were admitted on the egress allowlist before its request, as an operator would."]
    meta = {"model": model, "provider": kind, "glue_sha": glue_sha(), "project": project if install else keep_raw,
            "started": bench.utc_now(), "tasks": [t.id for t in chosen], "notes": notes}
    status = 1
    try:
        if install:
            install.up(secrets)
            keep = install.keep
        else:
            keep = Path(keep_raw).expanduser()
        env = read_kv((keep / "stack.env").read_text(), r"(?:export )?(\w+)=(.*)$")
        admin_text = (keep / "admin.txt").read_text()
        admin = read_kv(admin_text, r"(email|password|otpauth): (.*)$")
        secrets += [admin.get("password", ""), admin.get("otpauth", "")]
        secrets += re.findall(r"two-factor secret[^:]*: *(\S+)", admin_text)
        secrets += re.findall(r"[?&]secret=([A-Za-z0-9]+)", admin.get("otpauth", ""))
        bench.SECRETS[:] = secrets
        api = bench.Api(env["OAF_API_PORT"], env.get("OAF_UI_PORT", ""), admin)
        api.wait_ready(180)
        api.sign_in()
        tenant = api.ok("GET", "/v1/tenant")["id"]
        ref = bench.live_provider(api, tenant, key, kind, model)
        print(f"bench: model {ref['model_name']} on {kind}; {len(chosen)} task(s)", flush=True)
        ctx = task_list.Ctx(api=api, tenant=tenant, model=ref)
        cap_s, stall_s = number("OAF_BENCH_TASK_CAP_S", 900), number("OAF_BENCH_STALL_S", 300)
        budget, reserve = number("OAF_BENCH_TASK_BUDGET_USD", 3), number("OAF_BENCH_RESERVE_USD", 5)
        meta["task_budget_usd"], meta["reserve_usd"] = budget, reserve
        for task in chosen:
            refused = bench.reserve_refusal(bench.provider_key(kind, key), reserve)
            if refused:
                rows.append(report.Row(id=task.id, kind=task.kind, title=task.title, reason=f"not run: {refused}"))
                print(f"bench: NOT RUN {task.id}: {refused}", flush=True)
                continue
            rows.append(run_task(ctx, task, kind, key, out, secrets, cap_s, stall_s, budget))
            if rows[-1].evidence.get("triggers_left_on"):
                # Money: a trigger that may still be on keeps spending the key. Stop the run, name it.
                why = rows[-1].evidence["triggers_left_on"]
                meta["triggers_left_on"] = why
                print(f"bench: STOPPED -- {why}", flush=True)
                done_ids = {r.id for r in rows}
                rows += [report.Row(id=t.id, kind=t.kind, title=t.title,
                                    reason=f"not run: the bench stopped because a trigger may still be on ({why[:200]})")
                         for t in chosen if t.id not in done_ids]
                break
        status = 1 if meta.get("triggers_left_on") else 0
    except (Fail, KeyError, OSError) as exc:
        reason = report.redact(f"{type(exc).__name__}: {exc}" if not isinstance(exc, Fail) else str(exc), secrets)
        print(f"bench: setup failed: {reason}", flush=True)
        meta["setup_failure"] = reason
        done = {r.id for r in rows}
        rows += [report.Row(id=t.id, kind=t.kind, title=t.title, reason=f"not run: {reason}")
                 for t in chosen if t.id not in done]
    except Interrupted as exc:
        meta["interrupted"] = str(exc)
        done = {r.id for r in rows}
        rows += [report.Row(id=t.id, kind=t.kind, title=t.title, reason=f"not run: interrupted ({exc})")
                 for t in chosen if t.id not in done]
    finally:
        # A cancelled job sends SIGINT and then SIGTERM seconds later; the teardown takes minutes
        # and the report must still be written, so neither may interrupt this block.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        if install:
            left = install.down()
            for why in left:
                print(f"bench: TEARDOWN LEFT {why}", flush=True)
        meta["finished"] = bench.utc_now()
        meta["teardown_left"] = left
        (out / "bench.json").write_text(report.redact(report.to_json(rows, meta), secrets))
        md = report.redact(report.to_markdown(rows, meta), secrets)
        (out / "bench.md").write_text(md)
        print(md, flush=True)
    s = report.summary(rows)
    if left or s["not_run"] or status:
        print(f"RESULT: FAIL -- score {s['score']}; " + ("teardown left objects; " if left else "")
              + (f"{s['not_run']} task(s) not run" if s["not_run"] else ""))
        return 1
    if s["passed"] < number("OAF_BENCH_MIN_SCORE", 0):
        print(f"RESULT: FAIL -- score {s['score']} is below OAF_BENCH_MIN_SCORE")
        return 1
    print(f"RESULT: DONE -- score {s['score']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
