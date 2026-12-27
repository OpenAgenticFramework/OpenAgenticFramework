# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The workflow chaos suite (phase 4 Task 11, OpenAgenticFramework#83; exit check E2).

    A run waits for an approval across a platform restart and resumes, after being approved from a
    chat message -- and the same kind of fault lands on a workflow's other platform steps.

**How it runs.** On the HOST, against one throwaway install that `scripts/first_run.sh`
(`OAF_FIRSTRUN_SUITE=workflow_chaos`) brought up and set up exactly as for the phase 4 exit E2E
(tests/integration/test_phase4_workflows.py): the same compose set (the model stub and the
Mattermost stub under profile `e2e`), the same browser setup (e2e/phase4/) and the same handoff, so
this file builds on that suite's fixtures rather than beside them. The one difference is the model
stub's hold, 12 s (`OAF_SLICE_STUB_HOLD_S`), so an agent node's model call is measurably in flight
when a fault lands. Never point it at a stack you care about: it kills that stack's containers.

    OAF_FIRSTRUN_SUITE=workflow_chaos OAF_FIRSTRUN_PROJECT=oaf-smoke-wfc-<you> scripts/first_run.sh

`OAF_WF_CHAOS_REPEAT` (1-50, default 20, the issue's) repeats each case; `OAF_WF_CHAOS_CASES`
(comma list of the case names below) chooses which run.

**The cases.** Each repetition fires a published workflow through its webhook (header key,
answered at once) and strikes at the moment its case names:

* `wf_kill_orchestrator_mid_agent_step` -- `hook -> ask (agent.published)`; `docker kill` the
  orchestrator's two processes while the agent's model call is held at the stub, then start them.
* `wf_drop_database_connection_30s_mid_agent_step` -- the same workflow; the orchestrator's two
  processes cut off from Postgres's network for 30 s while the model call is held.
* `wf_restart_platform_while_waiting_for_approval` -- `hook -> approve (human.approval) -> ask`;
  every platform service killed and brought back up while the run waits for its approval, then
  approved from the `approval_link` in the Mattermost message the recipient was sent (exit line 2,
  through the phase 4 suite's own `answer_approval`).
* `wf_restart_platform_while_timer_due` -- `hook -> wait (logic.wait, for_s 30) -> ask`; every
  platform service killed while the timer waits and kept down past its due time, then brought up.
* `wf_kill_workflow_box_mid_artifact_reserve` and `wf_kill_workflow_box_mid_artifact_upload`
  (OpenAgenticFramework#655) -- `hook -> art (output.artifact) -> approve (human.approval)`; the
  workflow box killed while its file write is sent and held at the database (its reserve, or the
  completion of its upload), then the run must make the write again under the same write key, keep
  one file, wait on its approval and finish once approved from the chat link. They need the workflow
  box image first_run.sh builds for the per-run root (`OAF_FIRSTRUN_WORKFLOW_BOX=build`), and skip
  without it unless named in `OAF_WF_CHAOS_CASES`, where first_run.sh refuses to start. See the
  section above `_artifact_case` for the moments and the negative control.

The issue's other box cases -- the orchestrator killed mid-step of a **tool node** with a side effect, the
**workflow box** killed mid-step, the database dropped mid tool step, and the lost-box "create
issue" retry (review focus case 3) -- need a node that runs in the workflow box, and no workflow
box image is published yet (oaf-box#35). They are here as skips naming it, so they cannot be
forgotten: the agent node stands in for the tool node in the first and third, as the one platform
step with an effect outside the run (its child run).

**Every case asserts** (tests/chaos/workflow_checks.py; each broken one reported at once as
`CHAOS VIOLATION <kind>`):

1. **a defined end** within 300 s of the fault: `succeeded`, or `failed` with a reason; never still
   `running`; every child run ended too, and a failed child names its reason;
2. **no step ran twice**: from `listRunSteps` and the run's events, no `(node, item, attempt)` has
   more than one ended row or completion event -- on failed runs too; and **the side-effect counter is 1**: the run's agent child runs (`listRuns parent_run_id`), at most
   one and exactly one when the run succeeded -- the ledger key `(run, step, item)` is unchanged by
   a resume, so a second child is the step run twice; for the approval case also its pending
   actions and the Mattermost messages carrying a link to it;
3. **no orphan box**: within 60 s of the run's `ended_at`, no container of the run or its children
   on the daemon (`docker ps` with the run label), every `m10_runner.boxes` row of them `gone`, and
   no box of the install without a live row;
4. **the fault landed when the case says**: before the model's hold ended, or before the timer was
   due; one that landed late never passes. The timer case reads its due time from the timer's own
   row and makes a late repetition again, three times at most, then fails.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import secrets
import hashlib
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from conftest import Platform as ChaosPlatform  # noqa: E402  (the phase 2 harness's docker reads)
from conftest import run_hex  # noqa: E402
from workflow_checks import (  # noqa: E402
    TERMINAL,
    children_violations,
    effect_violations,
    end_violations,
    file_violations,
    produced_file_ids,
    landed_violations,
    orphan_violations,
    retry_violations,
    step_violations,
    until_exercised,
)

# The phase 4 exit E2E's harness, loaded by path: its Platform, its workflow helpers and its
# approval-from-chat answer are what this suite builds on.
_spec = importlib.util.spec_from_file_location(
    "phase4_e2e", HERE.parent / "integration" / "test_phase4_workflows.py")
p4 = importlib.util.module_from_spec(_spec)
sys.modules["phase4_e2e"] = p4  # its dataclass looks its module up by name
_spec.loader.exec_module(p4)

CASES = (
    "wf_kill_orchestrator_mid_agent_step",
    "wf_drop_database_connection_30s_mid_agent_step",
    "wf_restart_platform_while_waiting_for_approval",
    "wf_restart_platform_while_timer_due",
    "wf_kill_workflow_box_mid_artifact_reserve",
    "wf_kill_workflow_box_mid_artifact_upload",
)
# The cases whose step runs in the workflow box: they need the image first_run.sh builds for the
# per-run root (OAF_FIRSTRUN_WORKFLOW_BOX=build), handed over as OAF_P4_WORKFLOW_IMAGE.
BOX_CASES = frozenset({"wf_kill_workflow_box_mid_artifact_reserve", "wf_kill_workflow_box_mid_artifact_upload"})
# Publish needs a completed passing test of the draft (M08 step 10b, OpenAgenticFramework#628), and
# this suite tests what happens to a published workflow, not the gate (its graphs have no output step).
# So this publish says so and overrides, which M08 allows a caller under its own credential.
UNTESTED = {"override_failing_tests": {"reason": "chaos suite: the graph is the fixture"}}
BOX_SKIP = ("oaf-box#35: no workflow box image is published, so no node that runs in the workflow "
            "box (tool, data, code) can run yet")

# The test's own services, which a platform restart must not kill: the outside world.
TEST_SERVICES = frozenset({"llm-stub", "mattermost-stub", "provider-stub", "mail-catcher", "diag-sink"})

HOLD_S = 12               # the model stub's hold under this suite (first_run.sh sets it)
FOR_S = 30                # the timer case's wait
STRIKE_BOUND_S = 240      # from the firing to the moment of the strike
END_BOUND_S = 300         # from the fault (or the approval) to a defined end
ORPHAN_BOUND_S = 60       # from the run's ended_at to no orphan (the issue's)
READY_BOUND_S = 300       # the platform answering again after a fault
PARTITION_S = 30
POLL_S = 0.5
TIMER_TRIES = 3           # attempts at one timer repetition whose fault lands late


def pytest_generate_tests(metafunc):
    if "wrep" in metafunc.fixturenames:
        repeat = int(os.environ.get("OAF_WF_CHAOS_REPEAT", "20"))
        if not 1 <= repeat <= 50:
            raise pytest.UsageError("OAF_WF_CHAOS_REPEAT is 1-50")
        metafunc.parametrize("wrep", range(1, repeat + 1), ids=lambda r: f"rep{r:02d}")


# --------------------------------------------------------------------------- the platform


class Platform(p4.Platform):
    """The phase 4 suite's platform, with the phase 2 harness's reads of the daemon and the
    runner's table (borrowed, not copied: both read only `docker` and `project`)."""

    llm_url: str = ""
    workflow_image: str = ""
    boxes_on_daemon = ChaosPlatform.boxes_on_daemon
    box_rows = ChaosPlatform.box_rows

    def service_containers(self, *services: str) -> list[str]:
        return [cid for s in services for cid in self.containers(s)]

    def service_container_map(self, *services: str) -> dict[str, list[str]]:
        return {s: self.containers(s) for s in services}

    def platform_services(self) -> list[str]:
        out = self.docker("ps", "--filter", f"label=com.docker.compose.project={self.project}",
                          "--format", '{{.Label "com.docker.compose.service"}}')
        return sorted({s for s in out.split() if s and s not in TEST_SERVICES})

    def model_answering(self) -> int:
        """How many plain model answers the stub is holding right now (`/stub/requests`)."""
        try:
            with urllib.request.urlopen(self.llm_url + "/stub/requests", timeout=5) as resp:
                return int(json.loads(resp.read()).get("answering", 0))
        except (OSError, ValueError) as exc:
            raise AssertionError(f"could not read the model stub's counter: {type(exc).__name__}") from None

    def run(self, run_id: str) -> dict | None:
        status, run = self.api("GET", f"/v1/runs/{run_id}", timeout=10)
        return run if status == 200 and isinstance(run, dict) else None

    def sql(self, query: str) -> list[list[str]]:
        """One query as the superuser on the install's own database container, as `box_rows` reads
        `m10_runner.boxes`: tab-separated rows. Only literals this file built go into `query`."""
        pg = self.service_containers("postgres")[0]
        out = self.docker("exec", "-i", pg, "psql", "-U", "postgres", "-d", "oaf", "-X", "-q", "-A", "-t",
                          "-F", "\t", "-v", "ON_ERROR_STOP=1", "-c", query, timeout=30)
        return [line.split("\t") for line in out.splitlines() if line.strip()]

    def page_all(self, path: str) -> list[dict]:
        sep = "&" if "?" in path else "?"
        rows, cursor = [], None
        for _ in range(50):
            page = self.ok("GET", path + (f"{sep}cursor={cursor}" if cursor else ""))
            rows.extend(page.get("items", []))
            cursor = page.get("next_cursor")
            if not cursor:
                return rows
        raise AssertionError(f"GET {path.split('?')[0]} did not end within 50 pages")


@pytest.fixture(scope="module")
def platform() -> Platform:
    data = p4._handoff_or_skip()
    if data is None:
        pytest.skip("OAF_P4_HANDOFF is not set: the workflow chaos suite runs only through "
                    "scripts/first_run.sh (OAF_FIRSTRUN_SUITE=workflow_chaos)")
    missing = [n for n in ("OAF_P4_API_URL", "OAF_P4_UI_URL", "OAF_P4_PROJECT", "OAF_P4_COMPOSE", "OAF_P4_LLM_URL",
                           "OAF_P4_MM_URL", "OAF_P4_MM_CA", "OAF_P4_MM_TOKEN")
               if not os.environ.get(n, "").strip()]
    assert not missing, f"first_run.sh handed over no {missing}"
    p = Platform(
        api_url=os.environ["OAF_P4_API_URL"].rstrip("/"),
        ui_url=os.environ["OAF_P4_UI_URL"].rstrip("/"),
        project=os.environ["OAF_P4_PROJECT"],
        compose=[a for a in os.environ["OAF_P4_COMPOSE"].splitlines() if a],
        api_key=data["api_key"],
        provider_id=data["provider_id"],
        user_id=data["user_id"],
        mm_username=data["mm_username"],
        mm_url=os.environ["OAF_P4_MM_URL"].rstrip("/"),
        mm_ca=os.environ["OAF_P4_MM_CA"],
        mm_token=os.environ["OAF_P4_MM_TOKEN"],
    )
    p.llm_url = os.environ["OAF_P4_LLM_URL"].rstrip("/")
    p.workflow_image = os.environ.get("OAF_P4_WORKFLOW_IMAGE", "").strip()
    p.wait_ready(120)
    return p


# --------------------------------------------------------------------------- the workflows


def _node(nid: str, slug: str, settings: dict, mode: str, x: int) -> dict:
    return {"id": nid, "kind": {"slug": slug, "version": 1}, "settings": settings, "mode": mode,
            "position": {"x": x, "y": 0}}


def _edge(a: str, b: str, mapping: dict | None = None, port: str = "main") -> dict:
    e = {"from_node": a, "from_port": port, "to_node": b, "to_port": "main"}
    if mapping:
        e["mapping"] = {"fields": mapping}
    return e


def _hook() -> dict:
    return _node("hook", "trigger.webhook", {"auth_mode": "header_key", "response_mode": "at_once"},
                 "all_items", 0)


def _ask(agent_id: str, x: int) -> dict:
    return _node("ask", "agent.published", {"agent_id": agent_id}, "per_item", x)


TASK = {"task": json.dumps(p4.PROMPT)}


def _graph(shape: str, agent_id: str, recipient: str) -> dict:
    if shape == "agent":
        return {"nodes": [_hook(), _ask(agent_id, 200)], "edges": [_edge("hook", "ask", TASK)]}
    if shape == "approval":
        approve = _node("approve", "human.approval",
                        {"subject": "Workflow chaos: let the agent answer?",
                         "description": "A chaos repetition waits here across a platform restart.",
                         "recipients": [recipient]}, "all_items", 200)
        return {"nodes": [_hook(), approve, _ask(agent_id, 400)],
                "edges": [_edge("hook", "approve"), _edge("approve", "ask", TASK, port="approved")]}
    if shape == "timer":
        wait = _node("wait", "logic.wait", {"for_s": FOR_S}, "all_items", 200)
        return {"nodes": [_hook(), wait, _ask(agent_id, 400)],
                "edges": [_edge("hook", "wait"), _edge("wait", "ask", TASK)]}
    if shape == "artifact":
        # The file output (#655), then a person: the run must be able to wait after its write was
        # made again. The approval is the last node; its `approved` port leads nowhere.
        art = _node("art", "output.artifact", {"name": ARTIFACT_NAME, "content_type": "text/plain",
                                               "content": ARTIFACT_CEL}, "per_item", 200)
        approve = _node("approve", "human.approval",
                        {"subject": "Workflow chaos: the artifact is saved, finish?",
                         "description": "A chaos repetition waits here after its artifact write was made again.",
                         "recipients": [recipient]}, "all_items", 400)
        return {"nodes": [_hook(), art, approve], "edges": [_edge("hook", "art"), _edge("art", "approve")]}
    raise ValueError(shape)


# The artifact's bytes: a CEL string literal, so the expected digest is known here.
ARTIFACT_TEXT = "Workflow chaos, OpenAgenticFramework#655: one write key, one file."
ARTIFACT_CEL = "'" + ARTIFACT_TEXT + "'"
ARTIFACT_NAME = "chaos-655.txt"
ARTIFACT_DIGEST = hashlib.sha256(ARTIFACT_TEXT.encode()).hexdigest()


class Workflow:
    """One published workflow of a shape and its webhook, made once per case."""

    def __init__(self, p: Platform, shape: str) -> None:
        agent_id = p4._agent(p)
        created = p.ok("POST", "/v1/workflows", {
            "name": f"Workflow chaos {shape} {secrets.token_hex(3)}",
            "graph": _graph(shape, agent_id, p.user_id),
        }, expect=(201,))
        wf = created.get("workflow", created)
        problems = created.get("problems") or wf.get("problems") or []
        assert not problems, f"the {shape} draft has graph problems: {problems}"
        status, published = p.api("POST", f"/v1/workflows/{wf['id']}/publish", UNTESTED,
                                  headers={"If-Match": f'"{wf["revision"]}"'})
        assert status == 201, f"POST /v1/workflows/<id>/publish: {status} {p.code(published)}"
        version = (published or {}).get("version")
        version = version.get("version") if isinstance(version, dict) else version
        self.id, self.version, self.agent_id = wf["id"], version, agent_id
        self.path, self.key, self.trigger_id = p4._webhook(p, {"id": wf["id"], "version": version})

    def fire(self, p: Platform, tag: str) -> str:
        status, body = p.hook(self.path, self.key, {"chaos": tag})
        run_id = body.get("run_id") if isinstance(body, dict) else None
        assert status == 202 and isinstance(run_id, str) and run_id, (
            f"POST /v1/hooks/<token>: {status} {p.code(body)}, not 202 with a run id")
        return run_id


_workflows: dict[str, Workflow] = {}


def workflow(p: Platform, shape: str) -> Workflow:
    if shape not in _workflows:
        _workflows[shape] = Workflow(p, shape)
    return _workflows[shape]


# --------------------------------------------------------------------------- one repetition


class Rep:
    def __init__(self, p: Platform, case: str, rep: int) -> None:
        self.p = p
        self.case = case
        self.label = f"{case}-rep{rep:02d}-{secrets.token_hex(3)}"
        self.run_id = ""
        self.landed_at: float | None = None
        self.violations: list[str] = []
        self.notes: list[str] = []

    def landed(self) -> None:
        if self.landed_at is None:
            self.landed_at = time.monotonic()

    def start(self, wf: Workflow) -> None:
        self.p.wait_ready(READY_BOUND_S)
        self.run_id = wf.fire(self.p, self.label)

    def wait_for(self, what: str, until, bound_s: float = STRIKE_BOUND_S) -> float:
        """Poll until `until(run)`; the monotonic instant it first held. A run that ends first, or a
        bound that passes, is a setup failure of this repetition, not a verdict."""
        deadline = time.monotonic() + bound_s
        while time.monotonic() < deadline:
            run = self.p.run(self.run_id)
            if run is not None:
                if until(run):
                    return time.monotonic()
                if run.get("status") in TERMINAL:
                    raise AssertionError(f"run {self.run_id} ended {run.get('status')} before {what} "
                                         f"(reason {run.get('status_reason')!r}); {p4._explain(self.p, self.run_id)}")
            time.sleep(POLL_S)
        raise AssertionError(f"run {self.run_id}: not {what} within {bound_s:g} s; {p4._explain(self.p, self.run_id)}")

    def wait_end(self, since: float) -> dict | None:
        deadline, last = since + END_BOUND_S, None
        while time.monotonic() < deadline:
            run = self.p.run(self.run_id)
            if run is not None:
                last = run
                if run.get("status") in TERMINAL:
                    return run
            time.sleep(1)
        return last

    def children(self) -> list[dict]:
        """The run's child runs, each read in full: a `listRuns` row (RunSummary) carries no
        `status_reason`, and a failed child must name one."""
        rows = self.p.page_all(f"/v1/runs?parent_run_id={self.run_id}&limit=200")
        out = []
        for r in rows:
            if r.get("parent_run_id") not in (None, self.run_id):
                continue
            full = self.p.run(r["id"]) if r.get("id") else None
            out.append(full if full is not None else r)
        return out

    def events(self) -> list[dict]:
        out, after = [], None
        for _ in range(100):
            page = self.p.ok("GET", f"/v1/runs/{self.run_id}/events" + (f"?after={after}" if after else ""))
            items = page.get("items", [])
            if not items:
                return out
            out.extend(items)
            after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
        raise AssertionError(f"the events of run {self.run_id} did not end within 100 pages")

    def judge(self, run: dict | None, *, extra_effects: tuple[tuple[str, int], ...] = (),
              agent_node: bool = True) -> None:
        self.violations += end_violations(self.run_id, run, END_BOUND_S)
        succeeded = bool(run) and run.get("status") == "succeeded"
        kids = self.children()
        agents = [c for c in kids if (c.get("definition") or {}).get("kind") == "agent"]
        if agent_node:
            self.violations += effect_violations("the agent node's child run", self.run_id, len(agents), succeeded)
        elif agents:
            self.violations.append(f"CHAOS VIOLATION unexpected_child: run {self.run_id} has no agent node "
                                   f"and started {len(agents)} agent run(s)")
        for what, n in extra_effects:
            self.violations += effect_violations(what, self.run_id, n, succeeded)
        if run and run.get("status") in TERMINAL:
            # Each step at most once, from the step rows and the event stream, whatever the end.
            self.violations += step_violations(self.run_id, p4._steps(self.p, self.run_id), self.events())
        if run and run.get("status") in TERMINAL:
            # Children end after their parent's step saw them end; give them the orphan bound.
            deadline = time.monotonic() + ORPHAN_BOUND_S
            while children_violations(self.run_id, kids) and time.monotonic() < deadline:
                time.sleep(2)
                kids = self.children()
            self.violations += children_violations(self.run_id, kids)
            self.check_orphans(run, kids)
        if run:
            self.notes.append(f"{run.get('status')}"
                              f"{'' if run.get('status') == 'succeeded' else ' ' + str(run.get('status_reason'))}")
        self.notes.append(f"{len(agents)} agent child(ren)")

    def check_orphans(self, run: dict, kids: list[dict]) -> None:
        ids = {run_hex(self.run_id): self.run_id, **{run_hex(c["id"]): c["id"] for c in kids if c.get("id")}}
        try:
            ended = datetime.fromisoformat(str(run.get("ended_at")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            self.violations.append(f"CHAOS VIOLATION no_end_time: run {self.run_id} has no ended_at")
            ended = time.time()
        while True:
            problems = orphan_violations(ids, self.p.boxes_on_daemon(), self.p.box_rows())
            if not problems or time.time() >= ended + ORPHAN_BOUND_S:
                break
            time.sleep(2)
        self.violations += problems

    def verdict(self) -> None:
        print(f"wf-chaos: {self.label} run {self.run_id}: {'; '.join(self.notes)}"
              f"{' -- ' + str(len(self.violations)) + ' violation(s)' if self.violations else ' -- ok'}",
              flush=True)
        assert not self.violations, "\n".join(self.violations)


# --------------------------------------------------------------------------- the faults


def _kill_orchestrator(rep: Rep) -> None:
    p = rep.p
    ids = p.service_containers("orchestrator-worker", "orchestrator")
    p.docker("kill", *ids)
    rep.landed()
    time.sleep(2)
    p.docker("start", *ids)


def _drop_database_link(rep: Rep) -> None:
    p = rep.p
    network = f"{p.project}_internal"
    pairs = []
    # Every container of each, because a partition that leaves one worker connected is not one.
    for service, cids in p.service_container_map("orchestrator", "orchestrator-worker").items():
        for cid in cids:
            ip = p.docker("inspect", "-f", "{{(index .NetworkSettings.Networks \"" + network + "\").IPAddress}}",
                          cid).strip()
            assert ip, f"{service} container {cid[:12]} has no address on {network}"
            pairs.append((service, cid, ip))
    for _, cid, _ in pairs:
        p.docker("network", "disconnect", network, cid)
    rep.landed()
    try:
        time.sleep(PARTITION_S)
    finally:
        for service, cid, ip in pairs:
            p.docker("network", "connect", "--ip", ip, "--alias", service, network, cid)


def _kill_platform(rep: Rep) -> None:
    services = rep.p.platform_services()
    assert services, "no platform service is running"
    rep.p.dc("kill", *services, timeout=180)
    rep.landed()


def _up_platform(rep: Rep) -> None:
    try:
        rep.p.dc("up", "-d", timeout=600)
    except AssertionError as exc:
        # `up` may report a one-shot's exit; what matters is that the platform answers again.
        rep.notes.append(f"up: {str(exc)[-120:]}")
    rep.p.wait_ready(READY_BOUND_S)


# --------------------------------------------------------------------------- the cases


def _agent_case(p: Platform, case: str, wrep: int, strike) -> None:
    rep = Rep(p, case, wrep)
    rep.start(workflow(p, "agent"))
    seen = rep.wait_for("the agent's model call in flight", lambda r: p.model_answering() >= 1)
    struck = time.monotonic()
    strike(rep)
    # The hold began before it was seen, so it ends by seen + HOLD_S at the latest.
    rep.violations += landed_violations("the model's hold ended", rep.landed_at, seen + HOLD_S - POLL_S)
    p.wait_ready(READY_BOUND_S)
    rep.judge(rep.wait_end(struck))
    rep.verdict()


def test_wf_kill_orchestrator_mid_agent_step(platform: Platform, wrep: int) -> None:
    _agent_case(platform, "wf_kill_orchestrator_mid_agent_step", wrep, _kill_orchestrator)


def test_wf_drop_database_connection_30s_mid_agent_step(platform: Platform, wrep: int) -> None:
    _agent_case(platform, "wf_drop_database_connection_30s_mid_agent_step", wrep, _drop_database_link)


def _posts_linking(p: Platform, action_id: str) -> int:
    """How many Mattermost messages to the recipient carry an approval link for this action."""
    link = re.compile(r"https?://\S+/approve/" + re.escape(action_id) + r"#")
    req = urllib.request.Request(p.mm_url + "/stub/posts")
    req.add_header("Authorization", f"Bearer {p.mm_token}")
    with urllib.request.urlopen(req, timeout=10, context=ssl.create_default_context(cafile=p.mm_ca)) as resp:
        posts = json.load(resp).get("posts") or []
    return sum(1 for x in posts if x.get("username") == p.mm_username and link.search(x.get("message", "")))


def test_wf_restart_platform_while_waiting_for_approval(platform: Platform, wrep: int) -> None:
    p = platform
    rep = Rep(p, "wf_restart_platform_while_waiting_for_approval", wrep)
    rep.start(workflow(p, "approval"))
    rep.wait_for("waiting on its approval", lambda r: r.get("status") == "waiting" and p4._pending(p, rep.run_id))
    [action] = p4._pending(p, rep.run_id)
    _kill_platform(rep)
    rep.violations += landed_violations("the approval", rep.landed_at, None)
    _up_platform(rep)
    run = p.run(rep.run_id) or {}
    if run.get("status") != "waiting":
        rep.violations.append(f"CHAOS VIOLATION not_waiting: after the restart run {rep.run_id} is "
                              f"{run.get('status')!r} (reason {run.get('status_reason')!r}), not waiting")
    still = [a["id"] for a in p4._pending(p, rep.run_id)]
    if still != [action["id"]]:
        rep.violations.append(f"CHAOS VIOLATION pending_changed: the restart left {len(still)} open "
                              f"approval(s) for run {rep.run_id}, not its one")
    answered_at = time.monotonic()
    if not rep.violations:
        # Exit line 2: approved from the link in the chat message, as the recipient would.
        p4.answer_approval(p, action)
    run = rep.wait_end(answered_at)
    actions = [a for a in p.page_all(f"/v1/pending-actions?run_id={rep.run_id}&kind=workflow_approval&limit=200")
               if a.get("run_id") in (None, rep.run_id) and a.get("kind") == "workflow_approval"]
    rep.judge(run, extra_effects=(("its approval request", len(actions)),
                                  ("its approval message", _posts_linking(p, action["id"]))))
    if run and run.get("status") == "succeeded":
        answered = p.ok("GET", f"/v1/pending-actions/{action['id']}")
        if (answered.get("status"), answered.get("answered_by_kind")) != ("approved", "approval_link"):
            rep.violations.append(f"CHAOS VIOLATION wrong_answer: the approval is {answered.get('status')!r} "
                                  f"by {answered.get('answered_by_kind')!r}, not approved by its link")
    rep.verdict()


def test_wf_restart_platform_while_timer_due(platform: Platform, wrep: int) -> None:
    until_exercised(lambda _: _timer_attempt(platform, wrep), TIMER_TRIES)


def _timer_due(p: Platform, run_id: str) -> float:
    """When the run's timer is due, as a monotonic instant: the wake time its `logic.wait` stored,
    against the database's own clock. Never later than the truth, since the clock is read first."""
    now = time.monotonic()
    rows = p.sql("SELECT extract(epoch FROM min(wake_at) - clock_timestamp()) FROM m09_orchestrator.waits "
                 f"WHERE kind = 'timer' AND replace(run_id::text, '-', '') = '{_run_where(run_id)}'")
    assert rows and rows[0][0], f"run {run_id} is waiting and has no timer"
    return now + float(rows[0][0])


def _timer_attempt(p: Platform, wrep: int) -> list[str]:
    """One attempt; what it returns says the fault landed late, so the case was not exercised."""
    rep = Rep(p, "wf_restart_platform_while_timer_due", wrep)
    rep.start(workflow(p, "timer"))
    # A run seen only once it had succeeded waited too: its timer is long due, so it counts as late.
    rep.wait_for("waiting on its timer", lambda r: r.get("status") in ("waiting", "succeeded"))
    due = _timer_due(p, rep.run_id)
    _kill_platform(rep)
    late = landed_violations("the timer was due", rep.landed_at, due)
    # Down past the due time, then back.
    time.sleep(max(0.0, due + 10 - time.monotonic()))
    up_at = time.monotonic()
    _up_platform(rep)
    # A late fault is still a fault: whatever it broke fails the repetition.
    rep.judge(rep.wait_end(up_at))
    if late:
        rep.notes.append("not exercised, the fault landed late")
    rep.verdict()
    return late


# --------------------------------------------------------------------------- the artifact write (#655)
#
# The two moments a lost box can leave a file output in, held still by a lock on the table the next
# statement of that moment writes, so the kill lands there every time rather than when a poll happens
# to see it:
#
# * `reserve` -- `m18_files.files` locked: the box's `createFile` has reached the API and waits on
#   its INSERT. The write is sent and its outcome unknown; once the lock goes the dead box's reserve
#   lands as a pending row nobody uploads to, and the retry must take that row, not add a second.
# * `upload` -- `m18_files.outbox` locked: `createFile` has answered and the upload's completion
#   (`oaf.complete_link_upload`, whose `file.file.stored` row goes to the outbox) waits. The bytes are
#   in; once the lock goes the file is stored and the ledger was never told, and the retry must be
#   answered that one file (`file.already_uploaded` with its id), not store a second.
#
# Either way the ledger entry is `intended` when the box dies (checked at the kill), so the next claim
# finds it `outcome_unknown`, and M9 answers `proceed` for a file output without asking anybody.
#
# The orchestrator's workers are paused from just before the kill until the dead write's transaction
# has ended and its row has been read, so no retry can race it: the file the run keeps must be that
# row (`file_replaced`), and a dead write that left no row fails the repetition (`no_dead_row`).
#
# The negative control (`OAF_WF_CHAOS_PLANT=forget_write_key`) clears the reserved row's `write_key`
# after the kill, as a box that never sent one would have left it: the retry then reserves a second
# file, and every repetition must fail with `CHAOS VIOLATION duplicate_effect`.

# Per case: the table locked, and the statement of the box's write that must be the one waiting on
# it (any other writer the lock happens to stop is not the moment the case names).
ARTIFACT_LOCKS = {
    "wf_kill_workflow_box_mid_artifact_reserve": ("m18_files.files", "INSERT INTO m18_files.files"),
    "wf_kill_workflow_box_mid_artifact_upload": ("m18_files.outbox", "oaf.complete_link_upload"),
}
PLANT = os.environ.get("OAF_WF_CHAOS_PLANT", "").strip()
if PLANT not in ("", "forget_write_key"):
    raise pytest.UsageError("OAF_WF_CHAOS_PLANT is unset or forget_write_key")
_HEX32 = re.compile(r"[0-9a-f]{32}")


class TableLock:
    """`LOCK TABLE <table> IN EXCLUSIVE MODE` held by one psql session on the install's database
    until `release()`: reads go on, every write to the table waits. The session names itself by
    `application_name`, so what it blocks is read from `pg_stat_activity` (`pg_blocking_pids`), never
    guessed from timing."""

    def __init__(self, p: Platform, table: str, label: str) -> None:
        assert re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", table), table
        self.p, self.table = p, table
        self.app = "oaf-wfc-" + re.sub(r"[^a-z0-9-]", "", label.lower())[-40:]
        pg = p.service_containers("postgres")[0]
        self.proc = subprocess.Popen(
            ["docker", "exec", "-i", pg, "psql", "-U", "postgres", "-d", "oaf", "-X", "-q",
             "-v", "ON_ERROR_STOP=1"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.proc.stdin.write(f"SET application_name = '{self.app}';\nBEGIN;\n"
                              f"LOCK TABLE {table} IN EXCLUSIVE MODE;\n")
        self.proc.stdin.flush()
        deadline = time.monotonic() + 30
        while not self.held():
            if self.proc.poll() is not None or time.monotonic() > deadline:
                self.release()
                raise AssertionError(f"could not lock {table}: {(self.proc.stderr.read() or '')[-200:]}")
            time.sleep(0.2)

    def held(self) -> bool:
        schema, name = self.table.split(".")
        rows = self.p.sql(
            "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
            f"JOIN pg_class c ON c.oid = l.relation JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE a.application_name = '{self.app}' AND l.granted AND l.mode = 'ExclusiveLock' "
            f"AND n.nspname = '{schema}' AND c.relname = '{name}'")
        return rows == [["1"]]

    def blocked(self) -> list[tuple[int, str]]:
        """The backends waiting on this lock right now: pid, and the statement cut to 80 characters."""
        rows = self.p.sql(
            "SELECT w.pid, left(regexp_replace(w.query, '\\s+', ' ', 'g'), 80) FROM pg_stat_activity w, "
            f"pg_stat_activity l WHERE l.application_name = '{self.app}' "
            "AND l.pid = ANY(pg_blocking_pids(w.pid))")
        return [(int(r[0]), r[1]) for r in rows]

    def release(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.stdin.write("COMMIT;\n")
                self.proc.stdin.close()
                self.proc.wait(timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait(timeout=10)


def _run_where(run_id: str) -> str:
    hexid = run_hex(run_id)
    assert _HEX32.fullmatch(hexid), run_id
    return hexid


def _artifact_entries(p: Platform, run_id: str) -> list[str]:
    """The states of the run's ledger entries for its artifact write."""
    rows = p.sql("SELECT state FROM m09_orchestrator.operation_ledger "
                 f"WHERE replace(run_id::text, '-', '') = '{_run_where(run_id)}' "
                 "AND tool->>'tool_id' = 'output.artifact'")
    return [r[0] for r in rows]


def _run_files(p: Platform, run_id: str) -> list[dict]:
    """Every `m18_files.files` row the run owns that is not tombstoned, pending ones included."""
    rows = p.sql("SELECT id::text, state, coalesce(write_key, ''), coalesce(digest, ''), coalesce(size::text, '') "
                 "FROM m18_files.files WHERE owner_kind = 'run' AND state <> 'tombstoned' "
                 f"AND replace(replace(owner_id, 'run_', ''), '-', '') = '{_run_where(run_id)}' ORDER BY created_at")
    return [{"id": i, "state": st, "write_key": k or None, "digest": d or None, "size": int(z) if z else None}
            for i, st, k, d, z in rows]


def _download(p: Platform, file_id: str) -> bytes | None:
    """The file's bytes through its download link, as a person would fetch it; None if refused."""
    status, link = p.api("POST", f"/v1/files/{file_id}/download-link")
    if status != 200 or not isinstance(link, dict) or not isinstance(link.get("url"), str):
        return None
    parts = urllib.parse.urlsplit(link["url"])
    target = p.api_url + parts.path + (f"?{parts.query}" if parts.query else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(target, headers={"Origin": p.ui_url}),
                                    timeout=30) as resp:
            return resp.read()
    except OSError:
        return None


def _kill_run_boxes(rep: Rep) -> int:
    mine = run_hex(rep.run_id)
    live = [b["id"] for b in rep.p.boxes_on_daemon() if b["run"] == mine and b["state"] == "running"]
    assert live, f"run {rep.run_id} has no running box to kill"
    rep.p.docker("kill", *live)
    rep.landed()
    return len(live)


def _artifact_case(p: Platform, case: str, wrep: int) -> None:
    if not p.workflow_image:
        pytest.skip("no workflow box image on this install (OAF_FIRSTRUN_WORKFLOW_BOX=build builds one): "
                    "output.artifact runs in the workflow box")
    rep = Rep(p, case, wrep)
    wf = workflow(p, "artifact")
    p.wait_ready(READY_BOUND_S)
    table, statement = ARTIFACT_LOCKS[case]
    paused, workers, dead = False, [], []
    try:
        lock = TableLock(p, table, rep.label)
        try:
            rep.run_id = wf.fire(p, rep.label)
            deadline = time.monotonic() + STRIKE_BOUND_S
            waiting: list[tuple[int, str]] = []
            while time.monotonic() < deadline:
                waiting = [(pid, q) for pid, q in lock.blocked() if statement in q]
                if waiting:
                    break
                run = p.run(rep.run_id) or {}
                if run.get("status") in TERMINAL:
                    raise AssertionError(f"run {rep.run_id} ended {run.get('status')} before its artifact write "
                                         f"reached {lock.table} (reason {run.get('status_reason')!r}); "
                                         f"{p4._explain(p, rep.run_id)}")
                time.sleep(POLL_S)
            assert waiting, (f"run {rep.run_id}: its {statement!r} never waited on {table} within {STRIKE_BOUND_S} s; "
                             f"{p4._explain(p, rep.run_id)}")
            entries = _artifact_entries(p, rep.run_id)
            # No retry may start until the dead write has landed and been read: the orchestrator's
            # workers, which claim the run again and start its next box, are frozen from before the kill
            # until then. Otherwise the retry's write could commit first, and a dead write that left
            # nothing would be indistinguishable from one whose row the retry took.
            workers = p.service_containers("orchestrator-worker")
            p.docker("pause", *workers)
            paused = True
            killed = _kill_run_boxes(rep)
            dead = sorted(pid for pid, _ in waiting)
            rep.notes.append(f"killed {killed} box container(s) while {waiting[0][1][:50]!r} waited; ledger {entries}")
            if entries != ["intended"]:
                rep.violations.append(f"CHAOS VIOLATION not_in_flight: the box of run {rep.run_id} was killed with "
                                      f"its artifact's ledger entries {entries}, not one intended")
        finally:
            lock.release()
        struck = time.monotonic()
        # The dead box's write lands once the lock is gone: wait for its transaction to end, then
        # read the row it left -- the row the retry must keep.
        pids = ",".join(str(pid) for pid in dead)
        deadline = time.monotonic() + 30
        while p.sql(f"SELECT count(*) FROM pg_stat_activity WHERE pid IN ({pids}) "
                    "AND xact_start IS NOT NULL") != [["0"]]:
            assert time.monotonic() < deadline, f"the killed box's write (backend {pids}) did not end within 30 s"
            time.sleep(0.2)
        first = _run_files(p, rep.run_id)
        if not first:
            rep.violations.append(f"CHAOS VIOLATION no_dead_row: the killed box's write for run {rep.run_id} left "
                                  "no file row, so the retry had nothing to take over")
        if PLANT == "forget_write_key":
            # ... and its key is forgotten, as a box that sent none would have left it.
            p.sql("UPDATE m18_files.files SET write_key = NULL WHERE owner_kind = 'run' "
                  f"AND replace(replace(owner_id, 'run_', ''), '-', '') = '{_run_where(rep.run_id)}'")
            rep.notes.append("PLANTED forget_write_key")
    finally:
        if paused:
            p.docker("unpause", *workers)
    # The step made again, then the person: the run waits on its approval.
    run: dict | None = None
    actions: list[dict] = []
    deadline = struck + END_BOUND_S
    while time.monotonic() < deadline:
        run = p.run(rep.run_id) or {}
        if run.get("status") in TERMINAL:
            break
        actions = p4._pending(p, rep.run_id) if run.get("status") == "waiting" else []
        if actions:
            break
        time.sleep(1)
    files = _run_files(p, rep.run_id)
    unknown = [a for a in p.page_all(f"/v1/pending-actions?run_id={rep.run_id}&limit=200")
               if a.get("kind") == "unknown_outcome" and a.get("run_id") in (None, rep.run_id)]
    rep.violations += retry_violations(rep.run_id, rep.events(), len(unknown))
    if not actions:
        rep.violations.append(f"CHAOS VIOLATION not_waiting: run {rep.run_id} is {(run or {}).get('status')!r} "
                              f"(reason {(run or {}).get('status_reason')!r}) {END_BOUND_S} s after the kill, "
                              f"not waiting on its approval; {p4._explain(p, rep.run_id)}")
    answered_at = time.monotonic()
    answered = bool(actions) and not rep.violations
    if answered:
        p4.answer_approval(p, actions[0])
    run = rep.wait_end(answered_at) if answered else run
    produced = produced_file_ids(rep.events())
    rep.violations += file_violations(rep.run_id, files, ARTIFACT_DIGEST, len(ARTIFACT_TEXT.encode()), produced,
                                      first[0] if len(first) == 1 else None)
    if len(files) == 1 and files[0]["state"] == "stored" and produced:
        got = _download(p, str(produced[0]))
        if got != ARTIFACT_TEXT.encode():
            rep.violations.append(f"CHAOS VIOLATION file_corrupt: the file of run {rep.run_id} did not download "
                                  f"whole ({'refused' if got is None else f'{len(got)} bytes'})")
    approvals = [a for a in p.page_all(f"/v1/pending-actions?run_id={rep.run_id}&kind=workflow_approval&limit=200")
                 if a.get("kind") == "workflow_approval"]
    rep.judge(run, extra_effects=(("its approval request", len(approvals)),), agent_node=False)
    rep.notes.append(f"{len(files)} file(s) {[f['state'] for f in files]}")
    rep.verdict()


def test_wf_kill_workflow_box_mid_artifact_reserve(platform: Platform, wrep: int) -> None:
    _artifact_case(platform, "wf_kill_workflow_box_mid_artifact_reserve", wrep)


def test_wf_kill_workflow_box_mid_artifact_upload(platform: Platform, wrep: int) -> None:
    _artifact_case(platform, "wf_kill_workflow_box_mid_artifact_upload", wrep)


# --------------------------------------------------------------------------- not yet runnable


@pytest.mark.skip(reason=BOX_SKIP)
def test_wf_kill_orchestrator_mid_tool_step() -> None:
    """TODO(oaf-box#35): the orchestrator killed mid-step of a tool node with a side effect; the
    tool's effect counted once at the diag-sink."""


@pytest.mark.skip(reason=BOX_SKIP)
def test_wf_kill_workflow_box_mid_step() -> None:
    """TODO(oaf-box#35): the workflow box killed mid-step."""


@pytest.mark.skip(reason=BOX_SKIP)
def test_wf_drop_database_connection_30s_mid_tool_step() -> None:
    """TODO(oaf-box#35): the database link dropped for 30 s mid tool step."""


@pytest.mark.skip(reason=BOX_SKIP)
def test_tool_node_retry_after_lost_box_does_not_repeat_effect() -> None:
    """TODO(oaf-box#35): review focus case 3 end to end -- a box lost after a "create issue" tool
    node made its call but before it reported; the retry creates no second issue (ledger key
    unchanged, entry `outcome_unknown`, reconcile or a person)."""
