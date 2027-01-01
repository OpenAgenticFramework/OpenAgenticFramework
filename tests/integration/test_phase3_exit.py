# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Phase 3's automated exit run (OpenAgenticFramework#79), with the assistant's own exit test
(OpenAgenticFramework#76) as far as the pinned release allows.

**How it runs.** On the HOST, against one throwaway install that `scripts/first_run.sh`
(`OAF_FIRSTRUN_SUITE=phase3`) brought up from the generated compose.yaml and set up through a real
browser (e2e/phase4/, the phase 4 setup, which for `phase3` also admits the GitHub stub):

    OAF_FIRSTRUN_SUITE=phase3 OAF_FIRSTRUN_PROJECT=oaf-smoke-p3-<you> scripts/first_run.sh

Without that handoff (`uv run pytest tests -q`, CI's unit job) every live test here skips, saying
why. `tests/exit/check_lines.py` turns the junit record into one `EXIT-LINE` per check, and a
skipped check prints `NOT RUN`, which fails the run.

The checks, each a test below, in the order a new workspace meets them:

1. ``test_workspace_is_set_up`` -- the first-run setup reached a workspace with a tested provider
   (the setup's duration, compose up to the handoff, is printed by first_run.sh: E1's scripted half).
2. ``test_connection_secret_never_readable`` -- a `github_token` connection with a planted token is
   created and tested through the broker; no answer about it carries the token.
3. ``test_agent_built_and_run_with_steps`` -- an agent drafted, published and run; its events and
   its step rows (`listRunSteps`).
4. ``test_knowledge_ingested_and_recalled`` -- a typed text source with a marker, ingested by the
   ingestion run into a ready set; the published agent's model request carries the marker.
5. ``test_write_act_tool_waits_for_approval`` -- an agent with the GitHub tools through the
   connection, its write_act tool at the default (approval on): the run waits on a tool approval,
   which the suite approves, and the pull request lands in the stub.
   ``test_tool_through_connection_secret_in_no_log`` -- exit line 3: the same agent with approval
   off for that tool; then the planted token is looked for in the run's events, steps and output,
   the audit list, and the logs of every container this installation owns -- the compose stack's
   services and ``oaf-runner``'s own objects, boxes included (``tests/exit/scan_population.py``) --
   after a negative control. **Not** the box's filesystem, ``/proc`` or tmpfs: reading inside a box
   needs it alive, and nothing keeps one past its run (dotclaude#12, and the follow-up it names).
6. ``test_assistant_explains_a_failed_run`` -- an `explain` conversation about a failed run gets an
   answer from the assistant's run (the model stub is the assistant model, so this proves the wiring,
   not the words).
   ``test_assistant_runs_a_package_tool`` -- OpenAgenticFramework#401 (oaf-orchestrator#6 item 2):
   an assistant run calls ``agents.list``, a tool of the ``oaf/assistant`` package the install
   stored from first_run.sh's per-run platform root, and the call shows as a completed tool call
   in the run's events, and the run has step rows (`listRunSteps`), including the event's
   `step_id` row when the event names one. M09's `Step` carries no tool id (`node_id` is None for
   an engine step), so the tool's name never appears in a row. The run's box runs that tool only
   from its pinned ``/oaf/packages/<64 hex>/`` mount (oaf-box#43), so a completed call is that
   mount in use.
7. ``test_assistant_builds_the_three_sample_agents`` -- #76: tests/exit/assistant/run_assistant_exit.py,
   which needs a tenant test key (OAF_LIVE_KEY) and is NOT RUN without one.
8. ``test_assistant_change_undone`` -- an assistant change is undone (`undoAssistantChange`). It runs
   after check 7 because the changes it undoes are the ones the assistant made there; checks 9 and
   10 follow it and make no assistant change of their own.
9. ``test_revoked_oauth_connection_mid_run_answers_409_marks_connection_and_alerts_once`` --
   oaf-runner#5 (Review Focus 1): a github_oauth connection consented through the tenant's app at
   the GitHub stub; the stub revokes mid-run; the box's next call gets one refresh, then 409
   ``broker.connection_needs_attention``; the connection reads ``needs_attention``; one alert.
10. ``test_echoed_connection_secret_absent_from_events_trace_output_and_logs`` -- oaf-runner#5
   (Review Focus 5): the stub echoes the injected token in a 400; the box, the run's tool result,
   events, steps, output, the audit list and every log hold no copy.
11. ``test_orchestrator_killed_while_run_waits_on_approval_tool_runs_once`` -- the plan's check 8:
   check 5's run, with the orchestrator and its workers SIGKILLed while it waits on its tool
   approval and started again; then the approval, and the write happened exactly once (one
   completed ``git.open_pull_request``, one pull request lookup and one creation at the GitHub stub, one pull
   request from the run's branch, one tool approval, approved and spent, and no other pending
   action). Last, because it kills services every check above uses.

**Secrets.** The API key, the planted provider key and the planted GitHub token go in headers and
request bodies only; no message here quotes a response body that could hold one.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import tempfile
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "tests" / "exit")]

# Helpers only (no test_* names), so pytest collects nothing of the phase 4 suite here.
from check_no_secret import planted_control, scan  # noqa: E402
from scan_population import Gone, container_ids, container_name, populations, read_log  # noqa: E402
from test_phase4_workflows import READY_BOUND_S, TERMINAL, Platform, _explain, _steps, _wait  # noqa: E402
from assistant_undo import NotRun, undo_an_assistant_change  # noqa: E402
from exactly_once import TOOL as TOOL_ONCE  # noqa: E402
from exactly_once import verdict as once_verdict  # noqa: E402

STUB_KEY = os.environ.get("OAF_SLICE_STUB_KEY", "sk-PLANTED-slice")
GITHUB_TOKEN = os.environ.get("OAF_SLICE2_GITHUB_TOKEN", "ghp-PLANTED-slice2")
REPOSITORY = "acme/demo"
STUB_PREFIX = "STUB-ANSWER: "
ENGINE = {"engine_id": "minimal", "version": "0.2.0"}
TOOLS = ("files.list", "files.read", "files.write", "git.open_pull_request")
RUN_BOUND_S = 240
SESSION: dict[str, str] = {}
INGEST_BOUND_S = 300
ASSISTANT_BOUND_S = 240


# --------------------------------------------------------------------------- the platform


def _handoff() -> dict | None:
    path = os.environ.get("OAF_P4_HANDOFF", "").strip()
    if not path:
        return None
    try:
        with open(path) as f:
            return json.load(f)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


@pytest.fixture(scope="module")
def platform() -> Iterator[Platform]:
    data = _handoff()
    if data is None:
        pytest.skip("OAF_P4_HANDOFF is not set: the phase 3 exit run runs only through "
                    "scripts/first_run.sh (OAF_FIRSTRUN_SUITE=phase3)")
    missing = [n for n in ("OAF_P4_API_URL", "OAF_P4_UI_URL", "OAF_P4_PROJECT", "OAF_P4_COMPOSE",
                           "OAF_P4_LLM_URL", "OAF_P3_GITHUB_ADDR", "OAF_P3_GITHUB_CA")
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
        session=data.get("session", ""),
        refresh_token=data.get("refresh_token", ""),
    )
    SESSION["value"] = data.get("session", "")
    SESSION["refresh_token"] = data.get("refresh_token", "")
    p.wait_ready(120)
    started = time.monotonic()
    yield p
    ran_for = time.monotonic() - started
    # **The outcome, not the mechanism.** A count is not assertable -- it would pin the suite to how
    # long it happened to take, which is why #413 made this a print. But the comment that replaced
    # the assertion named a real gap and left nobody watching it: **zero renewals on a run that
    # outlived its access token** means the renewal never fired and something else kept the session
    # alive, so the whole path is dead code and the next slow run fails exactly as before.
    #
    # That is an outcome and it is assertable, because it is conditional on a fact the run itself
    # establishes: an access token lives `access_token_minutes` -- 1 to 15, default 15 (ADR 0009
    # amendment 6) -- so a suite that ran longer than the longest possible lifetime **must** have
    # renewed at least once, whatever its speed. A short run asserts nothing.
    # The verdict below holds only if the session was USED after its token could have expired: a
    # suite whose last session call came early renews nothing and is right not to (check 8, last
    # and long, uses the API key only). One session call here, at the end, is that use -- it renews
    # on a 401 as any call does, so a dead renewal path still reads zero.
    if p.session:
        p.api("GET", "/v1/me", bearer=p.session)
    print(f"phase3: the session was renewed {p.refreshes} time(s) during the run "
          f"({ran_for / 60:.0f} min)", flush=True)
    wrong = renewal_verdict(p.refreshes, ran_for)
    assert wrong is None, wrong


def session(p: "Platform | None" = None) -> str:
    """The admin's session: an agent's edit lock and the assistant admit a person, never an API key
    (M06 locks, M15).

    With a platform, its **current** token, which is the one that matters: ``Platform.api`` renews
    onto ``p.session`` when a call 401s, so the value captured at the handoff goes stale and a caller
    holding the old string would send a dead token (OpenAgenticFramework#413).
    """
    if p is not None and p.session:
        return p.session
    assert SESSION.get("value"), "the setup handed over no session"
    return SESSION["value"]


@pytest.fixture(scope="module")
def shared() -> dict:
    """What one check leaves for a later one (the connection, a failed run)."""
    return {}


def llm(path: str) -> object:
    with urllib.request.urlopen(os.environ["OAF_P4_LLM_URL"].rstrip("/") + path, timeout=10) as resp:
        return json.load(resp)


def gh(what: str) -> dict:
    context = ssl.create_default_context(cafile=os.environ["OAF_P3_GITHUB_CA"])
    with urllib.request.urlopen(f"https://{os.environ['OAF_P3_GITHUB_ADDR']}/stub/{what}", timeout=10,
                                context=context) as resp:
        return json.load(resp)


def chat_texts() -> list[str]:
    got = llm("/stub/chats")
    chats = got.get("chats", []) if isinstance(got, dict) else got
    return [json.dumps(c.get("messages")) for c in chats or []]


def write(p: Platform, method: str, path: str, body: object | None, revision: int,
          expect: tuple[int, ...] = (200,), bearer: str | None = None) -> dict:
    status, out = p.api(method, path, body, headers={"If-Match": f'"{revision}"'}, bearer=bearer)
    assert status in expect, f"{method} {path.split('?')[0]}: {status} {p.code(out)}"
    return out if isinstance(out, dict) else {}


def agent(p: Platform, name: str, model: str, **draft: object) -> tuple[str, int]:
    """A drafted and published agent: `(agent id, version)`."""
    created = p.ok("POST", "/v1/agents", {"name": f"{name} {uuid.uuid4().hex[:6]}"}, expect=(200, 201))
    drafted = write(p, "PATCH", f"/v1/agents/{created['id']}", {
        "prompt": draft.pop("prompt", "You answer in one short sentence."),
        "model": {"provider_id": p.provider_id, "model_name": model},
        "engine": draft.pop("engine", ENGINE), **draft}, created["revision"])
    version = write(p, "POST", f"/v1/agents/{created['id']}/publish", None, drafted["revision"],
                    expect=(200, 201))
    v = version.get("version")
    assert isinstance(v, int) and v >= 1, f"publish answered no version: {sorted(version)}"
    return created["id"], v


def start(p: Platform, agent_id: str, version: int, message: str) -> str:
    status, run = p.api("POST", "/v1/runs", {
        "definition": {"kind": "agent", "id": agent_id, "version": version},
        "input": {"message": message}}, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert status in (200, 201, 202), f"POST /v1/runs: {status} {p.code(run)}"
    return run["id"]


#: Set by check 8 for its own run only: every read of ``events`` and ``run_steps`` then rides out a
#: 503 after the orchestrator restart and records it here, to be printed (``_read``). ``None``
#: everywhere else, so no other check tolerates a 503.
UNAVAILABLE: dict[str, list[str] | None] = {"seen": None}


def _get(p: Platform, path: str) -> dict:
    seen = UNAVAILABLE["seen"]
    return p.ok("GET", path) if seen is None else _read(p, path, seen)


def run_steps(p: Platform, run_id: str) -> list[dict]:
    if UNAVAILABLE["seen"] is None:
        return _steps(p, run_id)
    rows, cursor = [], None
    for _ in range(50):
        page = _get(p, f"/v1/runs/{run_id}/steps?limit=200" + (f"&cursor={cursor}" if cursor else ""))
        rows.extend(page.get("items", []))
        cursor = page.get("next_cursor")
        if not cursor:
            return rows
    raise AssertionError("listRunSteps did not end within 50 pages")


def events(p: Platform, run_id: str) -> list[dict]:
    out, after = [], None
    for _ in range(50):
        page = _get(p, f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else ""))
        items = page.get("items", [])
        if not items:
            return out
        out.extend(items)
        after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
    raise AssertionError(f"run {run_id}: more than 50 pages of events")


def terminal(p: Platform, run_id: str, bound_s: float = RUN_BOUND_S) -> dict:
    return _wait(p, run_id, bound_s, lambda r: r.get("status") in TERMINAL)


# --------------------------------------------------------------------------- the checks


def test_workspace_is_set_up(platform: Platform) -> None:
    p = platform
    tenant = p.ok("GET", "/v1/tenant")
    assert tenant.get("id"), "GET /v1/tenant names no tenant"
    p.ok("GET", f"/v1/providers/{p.provider_id}")
    # The provider answers a live test now, as it did in the setup.
    p.ok("POST", f"/v1/providers/{p.provider_id}/test")
    me = p.ok("GET", "/v1/me", bearer=session(p)) if (p.session or SESSION.get("value")) else {}
    assert not SESSION.get("value") or me.get("user_id") == p.user_id, "the session is not the admin's"
    print(f"phase3: workspace ready: tenant {tenant['id']}, provider tested", flush=True)


def test_connection_secret_never_readable(platform: Platform, shared: dict) -> None:
    p = platform
    conn = p.ok("POST", "/v1/connections", {
        "kind": "github_token", "name": f"demo repo {uuid.uuid4().hex[:6]}",
        "settings": {"repository": REPOSITORY}, "secret": {"token": GITHUB_TOKEN}}, expect=(200, 201))
    shared["conn_id"] = conn["id"]  # the tool check uses it even if its own test fails below
    before = gh("requests")
    status, tested = p.api("POST", f"/v1/connections/{conn['id']}/test", {})
    again = p.ok("GET", f"/v1/connections/{conn['id']}")
    listed = p.ok("GET", "/v1/connections")
    for where, body in (("create", conn), ("test", tested), ("get", again), ("list", listed)):
        assert not scan({where: json.dumps(body)}, [GITHUB_TOKEN]), f"the connection's {where} answer carries the token"
    if status != 200:
        st, audit = p.api("GET", "/v1/audit?limit=100")
        rows = [a for a in (audit or {}).get("items", []) if "connection.test" in json.dumps(a)] if st == 200 else []
        outcome = [r.get("outcome") or r.get("details") for r in rows[:2]]
        raise AssertionError(f"testConnection: {status} {p.code(tested)}; the connection reads "
                             f"{again.get('status')!r}; audit outcome {outcome or st}")
    after = gh("requests")
    reached = sum(after["authorized"].values()) - sum(before["authorized"].values())
    assert reached >= 1, f"the connection's test reached the GitHub stub with the token {reached} time(s)"
    print(f"phase3: connection {conn['id']} tested through the broker ({reached} authorized request(s))", flush=True)


def test_agent_built_and_run_with_steps(platform: Platform) -> None:
    p = platform
    agent_id, version = agent(p, "Phase 3 agent", "stub-1")
    run_id = start(p, agent_id, version, "What is 2+2?")
    run = terminal(p, run_id)
    assert run.get("status") == "succeeded", f"run {run_id}: {run.get('status')} ({run.get('status_reason')}); {_explain(p, run_id)}"
    types = [e["type"] for e in events(p, run_id)]
    assert "run.engine.started" in types and "run.run.succeeded" in types, types
    answer = str((run.get("output") or {}).get("answer", ""))
    assert answer.startswith(STUB_PREFIX), f"the run's answer is not the model's: {answer[:120]!r}"
    rows = _steps(p, run_id)
    assert rows, f"listRunSteps answered no rows for agent run {run_id} (events: {types})"
    print(f"phase3: agent {agent_id} v{version} run {run_id} succeeded; {len(rows)} step row(s)", flush=True)


def test_knowledge_ingested_and_recalled(platform: Platform) -> None:
    p = platform
    marker = f"KNOWLEDGE-MARKER-{uuid.uuid4().hex[:10]}"
    sess = session(p)
    created = p.ok("POST", "/v1/agents", {"name": f"Phase 3 knowledge {uuid.uuid4().hex[:6]}"},
                   expect=(200, 201), bearer=sess)
    aid = created["id"]
    status, lock = p.api("POST", f"/v1/agents/{aid}/lock", None, bearer=sess)
    # Creating a draft may already have given its creator the lock.
    assert status in (200, 201, 409), f"acquireAgentLock: {status} {p.code(lock)}"
    p.ok("POST", f"/v1/agents/{aid}/knowledge/sources", bearer=sess, body={
        "name": "Opening hours", "language": "english",
        "text": f"The shop opens at nine. The support code is {marker}."}, expect=(200, 201))
    deadline, know = time.monotonic() + INGEST_BOUND_S, {}
    while time.monotonic() < deadline:
        know = p.ok("GET", f"/v1/agents/{aid}/knowledge", bearer=sess)
        if know.get("status") in ("ready", "failed"):
            break
        time.sleep(2)
    kset = know.get("knowledge_set") or {}
    assert know.get("status") == "ready", (
        f"the knowledge set is {know.get('status')!r} after {INGEST_BOUND_S} s "
        f"(reason {kset.get('reason_code')!r}, run {kset.get('run_id')!r})"
        + (f"; {_explain(p, kset['run_id'])}" if kset.get("run_id") else ""))
    current = p.ok("GET", f"/v1/agents/{aid}", bearer=sess)
    drafted = write(p, "PATCH", f"/v1/agents/{aid}", {
        "prompt": "Answer from your knowledge.",
        "model": {"provider_id": p.provider_id, "model_name": "stub-1"}, "engine": ENGINE}, current["revision"],
        bearer=sess)
    version = write(p, "POST", f"/v1/agents/{aid}/publish", None, drafted["revision"], expect=(200, 201),
                    bearer=sess)
    p.api("DELETE", f"/v1/agents/{aid}/lock", bearer=sess)
    run_id = start(p, aid, version["version"], "What is the support code?")
    run = terminal(p, run_id)
    assert run.get("status") == "succeeded", f"run {run_id}: {run.get('status')} ({run.get('status_reason')}); {_explain(p, run_id)}"
    assert any(marker in t for t in chat_texts()), (
        f"no model request carried the knowledge marker (set mode {know.get('mode')!r})")
    print(f"phase3: knowledge set {kset.get('id')} ready ({know.get('mode')}); run {run_id} recalled it", flush=True)


def test_write_act_tool_waits_for_approval(platform: Platform, shared: dict) -> None:
    """The approval line: a write_act tool left at its default (approval on) makes the run wait on
    a tool approval (M9 begin_operation); the suite approves it and the run finishes."""
    _tool_run(platform, shared, approval_off=False)


def test_tool_through_connection_secret_in_no_log(platform: Platform, shared: dict) -> None:
    """Exit line 3, on its own: the same agent with approval turned off for its write_act tool, so
    the line does not depend on the approval check above."""
    _tool_run(platform, shared, approval_off=True)


# Approval off for the write tool, as a builder turns it off. ``safe_after_untrusted`` too: the agent
# reads the repository first (``files.read``, outside content, rule 7), and after untrusted input a
# write_act tool needs a person even with approval off unless its use is marked safe after
# untrusted input (M05 ``ApprovalPolicy``, design 6.5). Without it this line asks a person, which
# is the gate working, not a gap.
OFF = {"approval_off": True, "safe_after_untrusted": True}


def _tool_run(platform: Platform, shared: dict, *, approval_off: bool,
              while_waiting: Callable[[Platform, str, dict], None] | None = None) -> tuple[str, dict | None]:
    """One run of the GitHub tools agent; ``(run id, the approval it waited on or None)``.

    ``while_waiting`` runs with the run ``waiting`` on its open tool approval, before the suite
    approves it (check 11 kills the orchestrator there). Approval on only."""
    assert while_waiting is None or not approval_off, "while_waiting needs a run that waits"
    p = platform
    conn_id = shared.get("conn_id")
    assert conn_id, "no tested connection (test_connection_secret_never_readable failed)"
    # The scanner bites: the planted token in a log line and a header is reported.
    control = planted_control(GITHUB_TOKEN)
    assert set(control) == {"planted log", "planted header"}, f"the negative control found {sorted(control)}"

    agent_id, version = agent(
        p, "Phase 3 tools", "stub-tools",
        prompt="Add a file HELLO.md that says hello, then open a pull request.",
        engine_settings={"git": {"connection_id": conn_id, "base_ref": "main"}},
        tools=[{"tool_id": t, **(OFF if approval_off and t == "git.open_pull_request" else {})}
               for t in TOOLS])
    run_id = start(p, agent_id, version, "Do the task.")
    action = None
    deadline = time.monotonic() + RUN_BOUND_S
    while not approval_off and time.monotonic() < deadline and action is None:
        page = p.ok("GET", f"/v1/pending-actions?run_id={run_id}&kind=tool_approval&status=open")
        found = [a for a in page.get("items", []) if a.get("kind") == "tool_approval" and a.get("answered_at") is None]
        action = found[0] if found else None
        status, run = p.api("GET", f"/v1/runs/{run_id}")
        if action is None and isinstance(run, dict) and run.get("status") in TERMINAL:
            raise AssertionError(f"run {run_id} ended {run.get('status')} ({run.get('status_reason')}) "
                                 f"without asking for a tool approval; {_explain(p, run_id)}")
        time.sleep(1)
    if not approval_off:
        assert action, f"run {run_id} asked for no tool approval within {RUN_BOUND_S} s; {_explain(p, run_id)}"
        run = p.ok("GET", f"/v1/runs/{run_id}")
        assert run.get("status") == "waiting", f"run {run_id} is {run.get('status')!r} while its approval is open"
        if while_waiting is not None:
            while_waiting(p, run_id, action)
        p.ok("POST", f"/v1/pending-actions/{action['id']}/approve", {"comment": "phase 3 exit run"})
    run = terminal(p, run_id)
    assert run.get("status") == "succeeded", f"run {run_id}: {run.get('status')} ({run.get('status_reason')}); {_explain(p, run_id)}"
    evs = events(p, run_id)
    done = [e["payload"].get("tool_id") for e in evs if e["type"] == "run.tool_call.completed"]
    if approval_off:
        assert done == list(TOOLS), done
    else:
        # The run waited without its box, so the claim after the approval starts the engine again:
        # the read tools run again from the start (M9 *Waiting*). The write runs once, through the
        # approval it waited on (its ledger key is the same call's).
        assert done[-1] == "git.open_pull_request" and done.count("git.open_pull_request") == 1, done
        assert set(done) == set(TOOLS), done
    branch = "oaf/run-" + run_id.split("_", 1)[1]  # oaf-kernel run_branch
    pulls = [x for x in gh("state")["pulls"] if x["head"]["ref"] == branch]
    assert len(pulls) == 1, f"{len(pulls)} pull request(s) from run {run_id}'s branch"

    # Exit line 3: the planted token in no log, event, output or trace the platform keeps.
    # `container_ids` is the population, not a bare compose-project `ps`: a box carries no compose
    # label, so enumerating the project alone never read the one container a secret reaches
    # (dotclaude#12). What this still does not read is the inside of a live box.
    texts = {"run events": json.dumps(evs), "run": json.dumps(run), "run steps": json.dumps(run_steps(p, run_id))}
    stack, owned = populations(p.docker, p.project)
    ids = list(dict.fromkeys([*stack, *owned]))
    unread: list[str] = []
    for cid in ids:
        try:
            name = container_name(p.docker, cid)
            if "github-stub" in name:
                continue  # the forge itself holds the token: it is the upstream
            texts[f"logs {name}"] = read_log(p.docker, cid)
        except Gone:
            unread.append(cid)          # never a clean empty text: see scan_population.read_log
    assert not unread, (f"{len(unread)} container(s) were listed and then removed before the scan "
                        f"read them, so this run cannot say the token is absent from them: {unread}")
    status, audit = p.api("GET", "/v1/audit?limit=200")
    if status == 200:
        texts["audit"] = json.dumps(audit)
    hits = scan(texts, [GITHUB_TOKEN])
    assert hits == {}, f"the planted token was found: {hits}"
    print(f"phase3: run {run_id} ({'approval off' if approval_off else 'approved ' + action['id']}) opened its pull request; "
          f"token in none of {len(texts)} texts ({len(ids)} containers, {len(owned)} of them the runner's). "
          f"A box swept before this ran is in neither count and is not scanned: #250", flush=True)
    return run_id, action


def test_assistant_explains_a_failed_run(platform: Platform) -> None:
    p = platform
    agent_id, version = agent(p, "Phase 3 failing", "stub-error")
    failed = start(p, agent_id, version, "This run fails.")
    run = terminal(p, failed)
    assert run.get("status") == "failed", f"the stub-error run ended {run.get('status')!r}"
    # The model stub is the assistant's model: what is under test is the wiring, not the words.
    status, body = p.api("PUT", "/v1/model-defaults",
                         {"assistant_model": {"provider_id": p.provider_id, "model_name": "stub-1"},
                          "fallback_order": []})
    assert status == 200, f"PUT /v1/model-defaults: {status} {p.code(body)}"
    sess = session(p)
    status, st = p.api("GET", "/v1/assistant/status", bearer=sess)
    assert status == 200, f"GET /v1/assistant/status: {status} {p.code(st)}"
    conv = p.ok("POST", "/v1/assistant/conversations", {"mode": "explain", "target_id": failed},
                expect=(200, 201), bearer=sess)
    status, body = p.api("POST", f"/v1/assistant/conversations/{conv['id']}/messages",
                         {"text": "Why did this run fail?"}, bearer=sess)
    assert status in (200, 202), f"sendAssistantMessage: {status} {p.code(body)}"
    deadline, answer = time.monotonic() + ASSISTANT_BOUND_S, None
    while time.monotonic() < deadline and answer is None:
        page = p.ok("GET", f"/v1/assistant/conversations/{conv['id']}/turns?limit=200", bearer=sess)
        for turn in page.get("items", []):
            msg = turn.get("message") or {}
            if msg.get("role") == "assistant":
                text = " ".join(x.get("text", "") for x in msg.get("parts", []) if x.get("type") == "text")
                if text:
                    answer = text
        if answer is None:
            st, arun = p.api("GET", f"/v1/runs/{conv.get('run_id')}")
            if isinstance(arun, dict) and arun.get("status") in TERMINAL:
                raise AssertionError(f"the assistant's run {conv.get('run_id')} ended {arun.get('status')} "
                                     f"({arun.get('status_reason')}) without answering; {_explain(p, conv['run_id'])}")
            time.sleep(2)
    assert answer, (f"the explain conversation got no assistant answer within {ASSISTANT_BOUND_S} s; "
                    f"{_explain(p, conv['run_id']) if conv.get('run_id') else 'no assistant run'}")
    print(f"phase3: explain conversation {conv['id']} answered (assistant run {conv.get('run_id')})", flush=True)
    # The assistant run stays up for the next message, and the person's next conversation (the
    # assistant exit test's) would queue behind it: end it now that it has answered.
    if conv.get("run_id"):
        status, body = p.api("POST", f"/v1/runs/{conv['run_id']}/cancel", {})
        assert status in (200, 202, 409), f"cancelRun (the explain run): {status} {p.code(body)}"


def test_assistant_runs_a_package_tool(platform: Platform) -> None:
    p = platform
    # The stub's assistant script: one `agents_list` call (refused 400 unless the run offers it),
    # then an answer that reads the result back (tests/fixtures/llm-stub/stub.py).
    status, body = p.api("PUT", "/v1/model-defaults",
                         {"assistant_model": {"provider_id": p.provider_id, "model_name": "stub-assistant-tool"},
                          "fallback_order": []})
    assert status == 200, f"PUT /v1/model-defaults: {status} {p.code(body)}"
    sess = session(p)
    conv = p.ok("POST", "/v1/assistant/conversations", {"mode": "build_agent"},
                expect=(200, 201), bearer=sess)
    status, body = p.api("POST", f"/v1/assistant/conversations/{conv['id']}/messages",
                         {"text": "Which agents do I have?"}, bearer=sess)
    assert status in (200, 202), f"sendAssistantMessage: {status} {p.code(body)}"
    run_id = conv.get("run_id") or (body.get("run_id") if isinstance(body, dict) else None)
    deadline, done, answer = time.monotonic() + ASSISTANT_BOUND_S, [], None
    while time.monotonic() < deadline and not (done and answer):
        if not run_id:
            got = p.ok("GET", f"/v1/assistant/conversations/{conv['id']}", bearer=sess)
            run_id = got.get("run_id")
        if run_id:
            evs = events(p, run_id)
            done = [e for e in evs if e["type"] == "run.tool_call.completed"
                    and e["payload"].get("tool_id") == "agents.list"]
            st, arun = p.api("GET", f"/v1/runs/{run_id}")
            if not done and isinstance(arun, dict) and arun.get("status") in TERMINAL:
                raise AssertionError(f"the assistant's run {run_id} ended {arun.get('status')} "
                                     f"({arun.get('status_reason')}) with no agents.list call; {_explain(p, run_id)}")
        page = p.ok("GET", f"/v1/assistant/conversations/{conv['id']}/turns?limit=200", bearer=sess)
        for turn in page.get("items", []):
            msg = turn.get("message") or {}
            if msg.get("role") == "assistant":
                text = " ".join(x.get("text", "") for x in msg.get("parts", []) if x.get("type") == "text")
                answer = text or answer
        if not (done and answer):
            time.sleep(2)
    assert run_id, f"conversation {conv['id']} started no assistant run within {ASSISTANT_BOUND_S} s"
    assert done, (f"the assistant's run {run_id} completed no agents.list call within {ASSISTANT_BOUND_S} s; "
                  f"{_explain(p, run_id)}")
    assert answer and answer.startswith("ASSISTANT-TOOL-RAN: "), (
        f"the assistant's answer does not read the tool's result back: {str(answer)[:160]!r}")
    rows = _steps(p, run_id)
    assert rows, f"listRunSteps answered no rows for the assistant's run {run_id}"
    # M09's Step has no tool id, so the call is tied to a row by the event's own step_id when the
    # event carries one (M09 section 4: `step_id?`), never by searching a row for the tool's name.
    step_ids = {e["payload"].get("step_id") for e in done} - {None}
    tool_rows = [r for r in rows if r.get("id") in step_ids] if step_ids else rows
    assert tool_rows, (f"listRunSteps for the assistant's run {run_id} has no row for the agents.list "
                       f"call's step {sorted(step_ids)} ({len(rows)} rows)")
    print(f"phase3: assistant run {run_id} ran oaf/assistant's agents.list ({len(done)} completed call(s), "
          f"{len(tool_rows)} step row(s)); answer {answer!r}", flush=True)
    # This check passes the moment it has its call and its answer, which left the run non-terminal
    # and the next check queued behind it -- every earlier check drives its run terminal and this
    # one did not. `run_assistant_exit.py` already cancels a conversation's run before moving on;
    # the discipline existed three lines from where it was missing.
    print(f"phase3: run {run_id} settled as {settle(platform, run_id)!r}", flush=True)


def boxes_of(run_id: str) -> list[tuple[str, str]]:
    """``(name, status)`` of every container labelled with ``run_id``, exited ones included.

    `docker ps` alone shows only the living, and the interesting case is a box that has **gone**
    while its run is still not terminal.
    """
    try:
        out = docker("ps", "-a", "--filter", f"label={RUN_LABEL}={run_id}",
                     "--format", "{{.Names}}\t{{.Status}}")
    except Exception:  # noqa: BLE001 - an observation that cannot be made is not a failure here
        return []
    return [tuple(line.split("\t", 1)) for line in out.splitlines() if "\t" in line]  # type: ignore[misc]


def settle(p: Platform, run_id: str, bound_s: float = 60.0) -> str:
    """Leave no run occupying the driver, and do not let the tidying hide a platform fault.

    A run left non-terminal starves everything queued behind it -- which is how a later check comes
    to sit at `queued -> input.received -> (nothing)` forever (OpenAgenticFramework#420). Cancelling
    is the hygiene. **But oaf-engines#35 is a box that exits 70 on `run.inputs_not_read` and may
    leave its run non-terminal**, and a cancel would make this suite green while that fault stayed.
    So the order is: wait briefly, then look at the boxes, and only then cancel.

    A dead box under a non-terminal run is the whole chain in one observation, so it is raised, not
    printed.
    """
    deadline = time.monotonic() + bound_s
    state = ""
    while time.monotonic() < deadline:
        got = p.ok("GET", f"/v1/runs/{run_id}")
        state = str(got.get("status") or "")
        if state in TERMINAL:
            return state
        time.sleep(2)
    boxes = boxes_of(run_id)
    dead = [(n, s) for n, s in boxes if not s.startswith("Up")]
    assert not dead, (
        f"run {run_id} is {state!r} after {bound_s:.0f}s and its box has already exited: {dead}. "
        f"That is oaf-engines#35's chain in one observation -- a box that could not report "
        f"(`run.inputs_not_read`, exit 70) leaving its run non-terminal, which then starves every "
        f"run queued behind it. Cancelling here would turn this suite green and leave that standing. "
        f"All boxes of the run: {boxes}; {_explain(p, run_id)}")
    print(f"phase3: run {run_id} is still {state!r}; boxes {boxes or 'none'} -- cancelling so the "
          f"next check is not queued behind it", flush=True)
    p.api("POST", f"/v1/runs/{run_id}/cancel", {})
    return state


def test_assistant_builds_the_three_sample_agents(platform: Platform) -> None:
    if not os.environ.get("OAF_LIVE_KEY"):
        pytest.skip("NOT RUN: OAF_LIVE_KEY is not set (the assistant exit test needs a tenant test key, "
                    "on demand only, OpenAgenticFramework#76)")
    p = platform
    # Every box on the host, before this check starts. A box still up from an earlier check is the
    # signature of a starved queue, and the whole reason OpenAgenticFramework#420 could not be told
    # apart from a platform fault after the fact. Printed, not asserted: another lane's box may
    # legitimately be here, and this is for reading a failure, not for gating one.
    try:
        standing = docker("ps", "--filter", f"label={RUN_LABEL}", "--format", "{{.Names}}\t{{.Status}}")
        print(f"phase3: boxes up before the three-agent check:\n{standing or '  none'}", flush=True)
    except Exception as exc:  # noqa: BLE001 - an observation, never a gate
        print(f"phase3: could not list boxes ({type(exc).__name__}); a starved queue will not be "
              f"visible in this run's output", flush=True)
    env = {**os.environ, "OAF_API_URL": p.api_url, "OAF_UI_URL": p.ui_url}
    # The suite's API key goes to the child in its environment, never on its command line.
    env["OAF_API_KEY"] = p.api_key
    # The assistant admits a person's session only (R12), so the child gets the setup's too --
    # the CURRENT one, which may already have been renewed by an earlier check.
    env["OAF_SESSION"] = session(p)
    # And the refresh token with it (OpenAgenticFramework#413). This child is the longest step of
    # the run, so its session expires mid-flight unless it can renew; without this it failed all
    # three agents on their first call with `401 auth.unauthenticated`. In the environment, never
    # on the command line, like the API key above.
    #
    # And the child hands back whatever it ends up holding. The refresh cookie rotates on every use,
    # and a spent one used after its successor **revokes the whole family** (ADR 0009 point 2), so
    # without this the checks after this one would renew with a dead token, kill the session
    # outright, and fail worse than the 401 this mechanism exists to prevent. One chain, one holder.
    handback = ""
    if p.refresh_token:
        env["OAF_SESSION_REFRESH"] = p.refresh_token
        out_dir = tempfile.mkdtemp(prefix="oaf-p3-refresh-")
        os.chmod(out_dir, 0o700)
        handback = os.path.join(out_dir, "refresh")
        env["OAF_SESSION_REFRESH_OUT"] = handback
    # The child's bound must sit INSIDE the suite's own, or it can never report. first_run.sh runs
    # this whole file under `timeout $OAF_P3_TIMEOUT_S` (default 2400), and the child was bounded at
    # 3600 -- longer than the thing containing it. So a slow child was killed with the suite around
    # it, its captured stdout went with it, and `check_lines.py` found no junit record and called
    # every line NOT RUN. The run said nothing about what was slow, which is the whole diagnostic.
    #
    # Measured: a run whose three-agent build was still going at 30 minutes died this way.
    budget = int(os.environ.get("OAF_P3_TIMEOUT_S", "2400") or 2400)
    child_timeout = max(600, budget - 300)  # 5 minutes for the suite to report what the child said
    # And the child is TOLD its bound, so it splits it over the agents it builds and each one ends
    # with its own verdict before this kill, rather than all three dying with it (#76).
    env["OAF_ASSISTANT_BUDGET_S"] = str(child_timeout)
    try:
        # **Refuse to launch a copy that predates the abort-on-failed-run fix.**
        #
        # The child is launched by path, so a tree older than `6fbf058` runs the old behaviour while
        # every log line looks ordinary -- and the only symptom is the wait: three agents each spent
        # their full 1200 s bound on runs the platform had already failed (#76 Item 1). The marker
        # is in the abort branch itself, so this cannot pass while the behaviour is absent.
        script = ROOT / "tests/exit/assistant/run_assistant_exit.py"
        source = script.read_text()
        # **Require the behaviour, not a marker in a comment.** The first form of this grepped for
        # `ABORTED_ON_FAILED_RUN`, which lives in a comment -- so inverting the condition or
        # deleting the `raise` left the guard passing while the behaviour was gone. This asserts the
        # terminal-state tuple and a `raise` that follows it closely, the same shape
        # `test_the_terminal_check_actually_raises` uses on the same file.
        # The positive form specifically: `if state not in (...)` with a nearby raise would satisfy
        # a search for the tuple alone while aborting on every healthy run instead.
        tuple_at = source.find('if state in ("failed", "cancelled", "timed_out"):')
        assert tuple_at != -1, (
            f"{script} predates the abort-on-failed-run fix (#76 Item 1): it does not test for a "
            f"terminal run at all, so a child launched from it waits out its full build bound on a "
            f"run that has already failed, and the wait is the only symptom. Update the tree.")
        assert "raise RuntimeError" in source[tuple_at:tuple_at + 700], (
            f"{script} tests for a terminal run and does nothing about it: the check does not lead "
            f"to a raise within 700 characters, so the wait is not actually abandoned.")
        import hashlib
        print(f"phase3: launching {script.name} "
              f"sha={hashlib.sha256(source.encode()).hexdigest()[:12]}", flush=True)
        done = subprocess.run([sys.executable, "-I", str(script)],
                              env=env, capture_output=True, text=True, timeout=child_timeout)
    except subprocess.TimeoutExpired as expired:
        # Say so HERE, where the suite can still print it, rather than being killed alongside it.
        partial = (expired.stdout or b"").decode(errors="replace") if isinstance(expired.stdout, bytes) \
            else (expired.stdout or "")
        print(partial, flush=True)
        p.refreshes += child_renewals(partial)
        # Explain every run the child named before it hung. `_explain` walks `child_run_id` two
        # levels deep and prints types, node ids and reasons only -- and the presence or absence of
        # `run.child.started` is the whole question: no child means the parent is waiting for input
        # that nothing will send, a child that never resolved is a different problem. Reading this
        # here costs one API call per run; reading it from container logs after a teardown costs the
        # evidence, which is what happened the first time.
        named = []
        for rid in re.findall(r"run_[0-9a-z]{20,}", partial):
            if rid not in named:
                named.append(rid)
        for rid in named[:4]:
            print(f"phase3: {_explain(p, rid)}", flush=True)
        raise AssertionError(
            f"run_assistant_exit.py did not finish within {child_timeout}s "
            f"(the suite's own bound is {budget}s; raise OAF_P3_TIMEOUT_S). "
            f"Runs it named: {named or 'none'}. "
            f"Its output so far: {partial.strip()[-600:]!r}") from None
    finally:
        if handback:
            try:
                with open(handback) as f:
                    handed = f.read().strip()
                if handed:
                    p.refresh_token = handed
            except OSError:
                pass  # the child renewed nothing, or could not write; the held token is still current
            finally:
                for path in (handback, os.path.dirname(handback)):
                    try:
                        os.remove(path) if path == handback else os.rmdir(path)
                    except OSError:
                        pass
    print(done.stdout, flush=True)
    # The child renewed the same session in its own process; count those too (#76).
    p.refreshes += child_renewals(done.stdout)
    assert done.returncode == 0, f"run_assistant_exit.py exited {done.returncode}: {done.stdout.strip()[-600:]}"


def test_assistant_change_undone(platform: Platform) -> None:
    """The undo line makes its own change (``assistant_undo``): every agent the assistant exit test
    builds is published, which supersedes each of its changes under M15 rule 7, so the log it left
    never held an undoable one and this line was NOT RUN on every exit run."""
    p = platform
    if not os.environ.get("OAF_LIVE_KEY"):
        pytest.skip("NOT RUN: OAF_LIVE_KEY is not set (the undo needs a real assistant model to "
                    "edit a draft; the stub's scripts make no draft edit)")
    try:
        done = undo_an_assistant_change(p, session(p), stub_provider_id=p.provider_id)
    except NotRun as why:
        pytest.skip(str(why))
    change = done["change"]
    print(f"phase3: assistant change {change['id']} ({change.get('operation_id')}) on agent "
          f"{done['agent_id']} undone; {done['marker']} gone (conversation {done['conversation_id']})",
          flush=True)
    if done.get("run_id"):
        print(f"phase3: run {done['run_id']} settled as {settle(p, done['run_id'])!r}", flush=True)


# --------------------------------------------------------------------------- connections (oaf-runner#5)
#
# Two checks oaf-runner#5 left to the compose stack (glue #373; phase 3 plan, Review Focus 1 and 5):
# an OAuth connection revoked mid-run, and a connection secret an upstream echoes back. Both reach
# the broker from inside a held run's box, as a box tool does: the box's own broker token on the
# box's own route, so the broker's rules are the ones under test, not a shortcut. No
# registered tool of the pinned minimal engine calls an OAuth route (its GitHub tools are bound to
# the checkout's github_token connection, and package tools need the platform root nobody holds
# yet, release.yaml), so the revoked check makes the box's call itself. The echo check also lets
# the run's own git.open_pull_request meet the echo, so a tool result carries what the box saw.

sys.path.insert(0, str(ROOT / "e2e" / "repo_slice"))
from box_probe import BOOT, RUN_LABEL, ProbeError, docker, running_box  # noqa: E402
from held_bounds import (  # noqa: E402
    DEAD, HELD_CALL_BOUND_S, HELD_MARGIN_S, Hold, check_released, child_renewals, dead_run_message,
    renewal_verdict, wait_until_held)

OAUTH_CLIENT_ID = os.environ.get("OAF_P3_OAUTH_CLIENT_ID", "oaf-e2e-oauth-client")
OAUTH_CLIENT_SECRET = os.environ.get("OAF_P3_OAUTH_CLIENT_SECRET", "oauth-PLANTED-client-secret")
# Every token the stub issues starts with one of these (tests/fixtures/github-stub/stub.py).
OAUTH_TOKEN_PREFIXES = ("gho-PLANTED-oauth-", "ghr-PLANTED-oauth-")
HOLD_MODEL = "stub-tools-hold-first"
ATTENTION_BOUND_S = 60

# Run inside the box as its user: `calls` requests on the github_api route of one connection, with
# the box's broker token. Answers each status, the broker codes in the body, and the body itself
# (the echo check scans it; nothing here prints it).
#
# The route is not read from `/run/oaf/spec.json`: the engine harness removes it once read
# (oaf-engines#134). It is the box's broker (`OAF_BROKER_URL`, the address M9 builds every box
# route on) plus `/c/<connection>.github_api`, M10's route name for a connection's API route. That
# the route is bound to this run is now the broker's answer, not the spec's: an unbound route is
# refused, and every caller asserts the status of its first call.
BOX_CALLS = r'''
import json, os, re, urllib.error, urllib.request
api = os.environ["OAF_BROKER_URL"].rstrip("/") + "/c/" + DATA["connection_id"] + ".github_api"
token = os.environ["OAF_BROKER_TOKEN"]
calls = []
for _ in range(DATA["calls"]):
    req = urllib.request.Request(api + DATA["path"], headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            status, body = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    except OSError as exc:
        status, body = None, type(exc).__name__.encode()
    text = body.decode("utf-8", "replace")[:8000]
    calls.append({"status": status, "codes": sorted(set(re.findall(r"broker\.[a-z_]+", text))), "body": text})
RESULT = {"calls": calls}
'''


def still_running(p: Platform, run_id: str, before_what: str) -> dict:
    """Refuse to measure anything downstream of a run that has already died.

    `echoed == 1` blamed the echo when the truth was a run that never reached its pull-request tool,
    four layers down. A check whose subject has died must name the death, not the count -- so this
    is called before each assertion about what a run produced, and its message is the run's state.

    **This function was deleted and its four callers were not.** The change that moved the bounds
    helpers into `e2e/repo_slice/held_bounds.py` -- so the unit gate could import them without
    pytest -- took this with them and added it nowhere, because it cannot move: it needs the
    suite's `Platform` and `_explain`. Every call then raised `NameError` at runtime, and nothing
    caught it: the unit controls read this file as TEXT and counted the calls, which is a statement
    about the callers and never about whether the callee exists. `TheSuiteResolvesItsOwnCalls` is
    the control that would have, and it runs in the unit gate.
    """
    run = p.ok("GET", f"/v1/runs/{run_id}")
    status = run.get("status")
    if status in DEAD:
        raise AssertionError(dead_run_message(run_id, status, before_what, _explain(p, run_id)))
    return run


def box_calls(run_id: str, connection_id: str, path: str, calls: int, hold: Hold) -> list[dict]:
    """In-box calls on a connection's route, **always** bounded by the hold they run inside.

    `hold` is required and has no default. An optional one meant a branch on whether it was given,
    and a control reading the call sites could not tell a passed hold from an ignored one --
    inverting that branch restored the old generous bounds while every caller still passed a hold.
    """
    container, user = running_box(run_id, wait_s=hold.left())
    done = subprocess.run(["docker", "exec", "-i", "-u", user, container, "python", "-I", "-c", BOOT],
                          input=json.dumps({"code": BOX_CALLS, "data": {
                              "connection_id": connection_id, "path": path, "calls": calls}}),
                          capture_output=True, text=True, timeout=hold.left())
    assert done.returncode == 0, f"the in-box call failed: {done.stderr.strip()[-300:]}"
    out = json.loads(done.stdout)
    assert len(out["calls"]) == calls, f"the in-box script made {len(out['calls'])} of {calls} calls"
    return out["calls"]


def gh_post(what: str, body: dict) -> dict:
    context = ssl.create_default_context(cafile=os.environ["OAF_P3_GITHUB_CA"])
    req = urllib.request.Request(f"https://{os.environ['OAF_P3_GITHUB_ADDR']}/stub/{what}", method="POST",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10, context=context) as resp:
        return json.load(resp)


def llm_release() -> int:
    """Release the held step, and refuse a release that freed nothing (`check_released`)."""
    req = urllib.request.Request(os.environ["OAF_P4_LLM_URL"].rstrip("/") + "/stub/release", method="POST", data=b"")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return check_released(json.load(resp))


def llm_holding() -> int:
    return int(llm("/stub/requests")["holding"])


def github_token_connection(p: Platform) -> str:
    return p.ok("POST", "/v1/connections", {
        "kind": "github_token", "name": f"repo {uuid.uuid4().hex[:6]}",
        "settings": {"repository": REPOSITORY}, "secret": {"token": GITHUB_TOKEN}}, expect=(200, 201))["id"]


def held_run(p: Platform, git_conn: str, name: str, connections: list[str]) -> tuple[str, Hold]:
    """A run held at its first model step (the box is up, nothing changed), with the slice's tools,
    the write tool's approval off as in exit line 3, and ``connections`` bound beside the checkout's."""
    agent_id, version = agent(
        p, name, HOLD_MODEL, prompt="Add a file HELLO.md that says hello, then open a pull request.",
        engine_settings={"git": {"connection_id": git_conn, "base_ref": "main"}},
        connections=sorted({git_conn, *connections}),
        tools=[{"tool_id": t, **(OFF if t == "git.open_pull_request" else {})} for t in TOOLS])
    # **The clock starts before the run does.** `return start(...), Hold()` evaluates `start()`
    # first, so the time that call itself takes was excluded -- the same late-start fault one step
    # smaller. Counting more elapsed time than the box has is the safe direction to be wrong in.
    hold = Hold()
    before = llm_holding()
    run_id = start(p, agent_id, version, "Do the task.")
    # **Held means the stub holds the call, not that the box is up.** Every probe and the release
    # wait for this; a release before the call arrives frees nothing and the box abandons the call.
    wait_until_held(llm_holding, before, hold)
    return run_id, hold


def platform_texts(p: Platform, run_id: str, run: dict, evs: list[dict]) -> dict[str, str]:
    """What the platform keeps of a run, and the log of every container this installation owns but
    the forge's own -- the stack's services and the runner's boxes alike. Not what is inside a box:
    see ``tests/exit/scan_population.py``."""
    texts = {"run events": json.dumps(evs), "run": json.dumps(run), "run steps": json.dumps(_steps(p, run_id))}
    unread: list[str] = []
    for cid in container_ids(p.docker, p.project):
        try:
            name = container_name(p.docker, cid)
            if "github-stub" in name:
                continue  # the upstream holds the secret by design
            texts[f"logs {name}"] = read_log(p.docker, cid)
        except Gone:
            unread.append(cid)          # never a clean empty text: see scan_population.read_log
    assert not unread, (f"{len(unread)} container(s) were listed and then removed before the scan "
                        f"read them, so this run cannot say the token is absent from them: {unread}")
    status, audit = p.api("GET", "/v1/audit?limit=200")
    assert status == 200, f"GET /v1/audit: {status} {p.code(audit)}"
    texts["audit"] = json.dumps(audit)
    return texts


def oauth_connection(p: Platform) -> str:
    """A github_oauth connection through the tenant's own app and a completed consent: the code is
    exchanged by oaf-api through the runner's egress (mode oauth_exchange) at the GitHub stub."""
    p.ok("POST", "/v1/oauth-apps", {"provider": "github", "client_id": OAUTH_CLIENT_ID,
                                    "client_secret": OAUTH_CLIENT_SECRET}, expect=(200, 201))
    conn = p.ok("POST", "/v1/connections", {"kind": "github_oauth", "name": f"oauth {uuid.uuid4().hex[:6]}"},
                expect=(200, 201))
    started = p.ok("POST", f"/v1/connections/{conn['id']}/oauth/start",
                   {"oauth_app": "tenant", "redirect_after": p.ui_url + "/connections"})
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(started["authorize_url"]).query)
    assert query.get("client_id") == [OAUTH_CLIENT_ID], "the authorize URL names another client"
    before = gh("oauth")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # the 302 is the answer under test
            return None

    url = (f"{p.api_url}/v1/connections/oauth/callback?"
           + urllib.parse.urlencode({"state": query["state"][0], "code": f"e2e-{uuid.uuid4().hex}"}))
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=60) as resp:
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    assert status == 302, f"completeConnectionOAuth answered {status}"
    assert gh("oauth")["exchanged"] == before["exchanged"] + 1, "the code was not exchanged at the stub"
    got = p.ok("GET", f"/v1/connections/{conn['id']}")
    assert got.get("status") == "ok", f"the consented connection reads {got.get('status')!r}"
    return conn["id"]


def test_revoked_oauth_connection_mid_run_answers_409_marks_connection_and_alerts_once(platform: Platform) -> None:
    """Review Focus 1 (the plan's ``test_revoked_oauth_connection_mid_run_returns_tool_error_marks_
    connection_and_alerts_once``; M10 section 3 as amended by glue #373): mid-run the user removes
    the app's access. The box's next call on the OAuth route gets one refresh (M05
    ``request_token_refresh``), one retry, then the connection is marked revoked and the call
    answers 409 ``broker.connection_needs_attention``; later calls are refused before the upstream;
    the connection reads ``needs_attention``; exactly one alert; the run still ends."""
    p = platform
    oauth_conn = oauth_connection(p)
    git_conn = github_token_connection(p)
    run_id, hold = held_run(p, git_conn, "Phase 3 revoked", [oauth_conn])

    # **Three probes and a revoke, all inside one hold.** Each takes what the hold has left, so the
    # third cannot be handed a budget the box will not wait for; and the run is checked alive
    # between them AND after the last one, because a dead run turns every count below into a
    # statement about nothing -- and the third probe can itself spend what was left.
    first = box_calls(run_id, oauth_conn, "/user", 1, hold=hold)
    assert first[0]["status"] == 200, f"the OAuth route before the revoke: {first[0]['status']} {first[0]['codes']}"
    gh_post("oauth/revoke", {})
    before = gh("oauth")
    still_running(p, run_id, "the call after the revoke")
    second = box_calls(run_id, oauth_conn, "/user", 1, hold=hold)
    middle = gh("oauth")
    still_running(p, run_id, "the call after that")
    third = box_calls(run_id, oauth_conn, "/user", 1, hold=hold)
    still_running(p, run_id, "the revoke counts are compared")
    after = gh("oauth")
    print(f"phase3: the revoked-OAuth probes used {hold.spent():.0f} s of a "
          f"{HELD_CALL_BOUND_S:.0f} s hold", flush=True)
    for which, got in (("the call after the revoke", second[0]), ("the next call", third[0])):
        assert got["status"] == 409 and got["codes"] == ["broker.connection_needs_attention"], \
            f"{which}: {got['status']} {got['codes']}"
    # **At most one `request_token_refresh` REQUEST per connection per run is the contract; one
    # call at the token endpoint is not, and is not even implied by it.**
    # oaf-runner#89: the broker spends its `M05.request_token_refresh` budget once per connection per
    # run, "before the await, whatever the answer", and oaf-api makes "at most one provider call per
    # connection per run". What reaches the stub therefore depends on M05's outcome: `refreshed`
    # retries once (one provider call, two upstream 401s), while `failed` and `already_asked` answer
    # 409 with **no provider call at all**. All three are correct.
    #
    # This asserted `== 1` and failed on a run where everything the contract requires held: the 200
    # before the revoke, the 409 `broker.connection_needs_attention` on the call after it and on the
    # one after that. It was measuring the mechanism of one branch and could not tell "the broker
    # never asked" (a defect) from "M05 answered without a provider call" (correct) — so it would
    # have passed or failed for reasons it cannot name.
    refreshes = middle["refreshed"] - before["refreshed"]
    upstream = middle["api_refused"] - before["api_refused"]
    assert refreshes <= 1, f"more than one refresh for one connection in one run: {refreshes}"
    assert upstream >= 1, f"the revoked call did not reach the upstream at all: {upstream}"
    assert upstream <= 2, f"more upstream calls than the call and its one retry: {upstream}"
    # **What this pair cannot tell you, stated so nobody reads more into it than it proves.**
    # `refreshed` counts calls at the PROVIDER's token endpoint, and M05 reaches the provider only
    # when the connection is not already marked: "a connection already ``needs_attention`` answers
    # ``failed`` (``needs_attention``) with no provider call and no second mark". This check marks
    # it with the box call above, so **zero is the expected reading here** -- and zero is also what
    # a broker that never asked at all would produce. The bound therefore cannot separate those two,
    # and no test can from this side: `request_token_refresh`'s outcome is a return value over the
    # listener, and only the `refresh_failed` branch emits an event. Filed as the observability gap
    # it is; what proves the broker actually acted is below, and it is the mark and the single
    # alert, not this count.
    # The invariant that is the point of the mark, and the one that was always worth asserting: once
    # marked, a later call is refused before the token endpoint and before the upstream.
    assert (after["refreshed"], after["api_refused"]) == (middle["refreshed"], middle["api_refused"]), \
        "the call after the mark reached the token endpoint or the upstream"
    print(f"phase3: the revoked call spent {refreshes} refresh(es) and {upstream} upstream call(s) "
          f"before the 409; the next call reached neither", flush=True)

    llm_release()
    run = terminal(p, run_id)
    assert run.get("status") in ("succeeded", "failed"), f"run {run_id} ended {run.get('status')!r}"

    deadline, conn = time.monotonic() + ATTENTION_BOUND_S, {}
    while time.monotonic() < deadline:
        conn = p.ok("GET", f"/v1/connections/{oauth_conn}")
        if conn.get("status") == "needs_attention":
            break
        time.sleep(1)
    assert conn.get("status") == "needs_attention", f"the revoked connection reads {conn.get('status')!r}"

    def alerts() -> list[dict]:
        page = p.ok("GET", "/v1/alerts?condition=connection_needs_attention&limit=100")
        return [a for a in page.get("items", []) if a.get("subject_id") == oauth_conn]

    deadline, mine = time.monotonic() + ATTENTION_BOUND_S, []
    while time.monotonic() < deadline and not mine:
        mine = alerts()
        time.sleep(1)
    time.sleep(5)  # a second raise would land by now: the mark and the report are one request
    mine = alerts()
    assert len(mine) == 1 and mine[0].get("times_raised") == 1, \
        f"alerts for the connection: {[(a.get('id'), a.get('times_raised')) for a in mine]}"

    evs = events(p, run_id)
    hits = scan(platform_texts(p, run_id, run, evs), [OAUTH_CLIENT_SECRET, *OAUTH_TOKEN_PREFIXES])
    assert hits == {}, f"an OAuth secret was found: {hits}"
    print(f"phase3: run {run_id} ({run['status']}): OAuth connection {oauth_conn} revoked mid-run -> one refresh, "
          f"409, marked needs_attention, one alert {mine[0]['id']}", flush=True)


def test_echoed_connection_secret_absent_from_events_trace_output_and_logs(platform: Platform) -> None:
    """Review Focus 5 end to end (Task 15 check 3's echo half; the broker half is oaf-runner#89):
    the upstream answers 400 with the injected token in its error message. The box receives that
    answer with no copy, and so do the run's tool result, events, steps and output, the audit list
    and every service's log. The negative control proves the scan finds the token where it is."""
    p = platform
    control = planted_control(GITHUB_TOKEN)
    assert set(control) == {"planted log", "planted header"}, f"the negative control found {sorted(control)}"
    git_conn = github_token_connection(p)
    run_id, hold = held_run(p, git_conn, "Phase 3 echo", [])
    before = gh("requests")["echoed"]
    gh_post("echo", {"on": True})
    try:
        # **Before the first probe, and again if the probe cannot find a box.** This run's box never
        # appeared once and the failure read `no running box for the run` -- a statement about the
        # probe, not about the run. The check before it catches a run that has already died; the
        # one in the handler below answers the other half, because a run that is merely QUEUED is
        # not dead and the probe's own message cannot tell a starved queue from a defect here.
        still_running(p, run_id, "the first probe inside the hold")
        # The probe is bounded by what the hold has left, not by a figure of its own: 540 s of
        # possible work inside a 180 s hold is what killed these runs at 181 s.
        try:
            seen = box_calls(run_id, git_conn, "/user", 1, hold=hold)[0]
        except ProbeError as exc:
            state = p.ok("GET", f"/v1/runs/{run_id}")
            # **The status, and no story about it.** An earlier form of this message asserted that a
            # non-terminal status meant the run never got a box and the cause was capacity. Neither
            # follows: a box can start and exit inside the hold, leaving the same status and no
            # container. The facts distinguish those; the guess only looks like they do.
            raise AssertionError(
                f"{exc} -- run {run_id} is {state.get('status')!r} "
                f"({state.get('status_reason')}) {hold.spent():.0f} s into a "
                f"{hold.bound_s:.0f} s hold, so no box was running while the run was in that state. "
                f"A run still waiting for capacity and a box that started and exited both look like "
                f"this from here; the events say which. {_explain(p, run_id)}") from exc
        assert seen["status"] == 400, f"the echoing upstream's answer reached the box as {seen['status']} {seen['codes']}"
        # **Alive before released, and released before measured.** If the hold has already outlived
        # the run, say so here -- the release and everything after it would otherwise be measured
        # against a corpse.
        still_running(p, run_id, f"the hold is released ({hold.spent():.0f} s into a "
                                 f"{HELD_CALL_BOUND_S:.0f} s bound)")
        llm_release()
        run = terminal(p, run_id)
    finally:
        gh_post("echo", {"on": False})
    echoed = gh("requests")["echoed"] - before
    # **The tool's own event decides what the count can mean, and it is asserted FIRST.**
    # `status in ("succeeded", "failed")` let the motivating failure straight through: a run can
    # fail before its pull-request tool executes, satisfy that, and then fail on `echoed >= 2` --
    # blaming the echo for a run that died. So the question "did the tool run at all" comes before
    # any count that depends on it, and its message names the run's end.
    evs = events(p, run_id)
    tool = [e for e in evs if e["type"] == "run.tool_call.completed"
            and e["payload"].get("tool_id") == "git.open_pull_request"]
    assert tool, (
        f"run {run_id} ended {run.get('status')!r} ({run.get('status_reason')}) and made no "
        f"git.open_pull_request call, so the echo count {echoed} says nothing about whether its "
        f"tool met the echo; {_explain(p, run_id)}")
    # The box's own call, and the run's git.open_pull_request (its pull request lookup).
    assert echoed >= 2, f"the stub echoed the token {echoed} time(s); the run's tool never met the echo"
    texts = platform_texts(p, run_id, run, evs)
    texts["the box's answer"] = seen["body"]
    hits = scan(texts, [GITHUB_TOKEN])
    assert hits == {}, f"the echoed token was found: {hits}"
    print(f"phase3: run {run_id} ({run['status']}): token echoed {echoed} time(s), in none of {len(texts)} texts",
          flush=True)


# --------------------------------------------------------------------------- check 8 (chaos)
#
# Phase 3 plan, Task 15 check 8: kill the orchestrator while an agent run waits on a tool approval,
# restart it, approve, and the tool runs **exactly once**. Last in the module because it kills two
# services the checks above use.

#: The services killed while the run waits: the orchestrator and its workers (``replicas: 2``).
KILLED = ("orchestrator", "orchestrator-worker")
#: How many times the approved write may reach the forge. A constant so the negative control in
#: the pull request (2 here) is one edit, and so "at least once" cannot creep back in.
WRITES = 1


def _run_actions(p: Platform, run_id: str) -> list[dict]:
    """Every pending action of the run, of any kind and status: an ``unknown_outcome`` the kill
    left behind counts against the line as much as a second approval."""
    page = _get(p, f"/v1/pending-actions?run_id={run_id}&limit=50")
    assert not page.get("next_cursor"), f"run {run_id} has more than 50 pending actions"
    return page.get("items", [])


def _kill_and_start(p: Platform, run_id: str, action: dict) -> None:
    """SIGKILL every orchestrator container with the run waiting, start them again, and require the
    run to come back ``waiting`` on the same, still open, approval."""
    before = {s: p.started_at(s) for s in KILLED}
    p.dc("kill", *KILLED, timeout=120)  # compose's default signal is SIGKILL: no graceful stop
    states = {cid: p.docker("inspect", "--format", "{{.State.Status}} {{.State.ExitCode}} {{.State.StartedAt}}",
                            cid).split() for s in KILLED for cid in before[s]}
    # Each container is down (exit 137), or came back by itself with a new start time. Anything
    # else is a container the kill did not reach.
    unkilled = {cid[:12]: st for cid, st in states.items()
                if st[0] == "running" and st[2] in {v for s in KILLED for v in before[s].values()}}
    assert not unkilled, f"the kill left these orchestrator containers running untouched: {unkilled}"
    p.dc("start", *KILLED, timeout=300)
    after = {s: p.started_at(s) for s in KILLED}
    stale = p.restarted_every_container(before, after)
    assert not stale, f"these services kept a container through the kill: {stale}; {before} -> {after}"
    # `started_at` lists running containers only, so a replica that died on start would drop out
    # of `after` and still read as restarted.
    short = {s: (len(before[s]), len(after[s])) for s in KILLED if len(after[s]) != len(before[s])}
    assert not short, f"fewer containers running after the kill than before (before, after): {short}"
    p.wait_ready(READY_BOUND_S)
    # The first read after the restart may meet an orchestrator still starting: `_wait` retries
    # anything but a 200 until its bound.
    run = _wait(p, run_id, READY_BOUND_S, lambda r: True)
    assert run.get("status") == "waiting", f"after the kill the run is {run.get('status')!r}, not waiting"
    still = [(a["id"], a.get("kind"), a.get("status"), a.get("used_at")) for a in _run_actions(p, run_id)]
    assert still == [(action["id"], "tool_approval", "open", None)], (
        f"the kill changed the run's pending actions: {still}")
    print(f"phase3: killed {', '.join(KILLED)} ({len(states)} containers: "
          f"{sorted({' '.join(st[:2]) for st in states.values()})}) with run {run_id} waiting on "
          f"{action['id']}; restarted, still waiting", flush=True)


def _read(p: Platform, path: str, unavailable: list[str]) -> dict:
    """A GET that rides out the orchestrator coming back: a 503 or no answer is retried for
    ``READY_BOUND_S`` and **counted** in ``unavailable``, so it is printed, never hidden. Any other
    status fails at once."""
    deadline = time.monotonic() + READY_BOUND_S
    while True:
        status, out = p.api("GET", path)
        if status == 200 and isinstance(out, dict):
            return out
        assert status in (0, 503), f"GET {path.split('?')[0]}: {status} {p.code(out)}"
        unavailable.append(f"{status} {p.code(out)}")
        assert time.monotonic() < deadline, f"GET {path.split('?')[0]}: {status} for {READY_BOUND_S} s"
        time.sleep(2)


def test_orchestrator_killed_while_run_waits_on_approval_tool_runs_once(platform: Platform, shared: dict) -> None:
    """Check 8: the write_act run of check 5, with the orchestrator and its workers killed while it
    waits on its tool approval and started again before the approval. Through the API and the
    GitHub stub, the approved write happened exactly once (tests/exit/exactly_once.py): one
    ``git.open_pull_request`` completed call, one pull request lookup and one creation at the forge,
    one pull request from the run's branch, and one tool approval for the run, approved and spent."""
    p = platform
    forge_before = gh("requests")["authorized"]
    unavailable: list[str] = []
    UNAVAILABLE["seen"] = unavailable
    try:
        run_id, action = _tool_run(p, shared, approval_off=False, while_waiting=_kill_and_start)
        assert action is not None
        forge_after = gh("requests")["authorized"]
        evs = events(p, run_id)
        actions = [(a["id"], a.get("kind"), a.get("status"), a.get("tool_id"), a.get("used_at") is not None)
                   for a in _run_actions(p, run_id)]
    finally:
        UNAVAILABLE["seen"] = None
    completed = [e for e in evs if e["type"] == "run.tool_call.completed"
                 and e["payload"].get("tool_id") == TOOL_ONCE]
    branch = "oaf/run-" + run_id.split("_", 1)[1]
    pulls = [x["number"] for x in gh("state")["pulls"] if x["head"]["ref"] == branch]
    counts = {"completed calls": len(completed),
              "forge lookups": forge_after["api_pulls_list"] - forge_before["api_pulls_list"],
              "forge creations": forge_after["api_pulls_create"] - forge_before["api_pulls_create"],
              "pull requests": len(pulls)}
    if unavailable:
        print(f"phase3: check 8: {len(unavailable)} read(s) of the run answered {sorted(set(unavailable))} "
              f"before a 200", flush=True)
    wrong = once_verdict(counts, actions, action["id"], WRITES)
    assert wrong is None, f"run {run_id}: {wrong}; {_explain(p, run_id)}"
    print(f"phase3: check 8: run {run_id} survived the orchestrator kill; {TOOL_ONCE} ran once {counts} "
          f"(pull request #{pulls[0]}, approval {action['id']} spent)", flush=True)
