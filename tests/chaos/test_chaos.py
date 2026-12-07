# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The chaos suite: kill the orchestrator, a box, the database link, the platform -- mid-run.

Phase 2 Task 3c (OpenAgenticFramework#72), exit check E5: killing the platform mid-run leaves no
orphan box after restart. Four scenarios, each repeated `OAF_CHAOS_REPEAT` times (10 by default,
so 40 repetitions), each on its own diagnostic run that has a **ledgered side effect in flight**
when the fault lands:

    emit_log
    side_effect diag.effect.reconcile  args {tag: <rep>:a, hold_s: 12}  <- the fault lands here
    sleep 3
    side_effect diag.effect.keyed      args {tag: <rep>:b}
    succeed

A diagnostic pseudo-tool has no M05 settings that turn its approval off, so each ledgered call
first waits on a `tool_approval` pending action. The suite answers it as a person would, with its
admin API key (`approvePendingAction`; a run credential could not), whenever one of the run's is
open -- before the fault and after it, since a resumed step may ask again.

The diag-sink applies effect `a` and then holds its answer 12 s, so "in flight" is measured, not
guessed: the suite waits until the sink reports that call's answer **held right now**, then
strikes, and afterwards requires the moment the fault landed (when its first destructive command
returned) to fall inside one of the sink's recorded holds for `<rep>:a`. A fault that landed after
the hold ended fails the repetition (`CHAOS VIOLATION not_in_flight`); it never passes. The
reconcile tool is the one where the ledger matters most: its calls are never deduplicated by the
outside world, so if anything makes the call twice, the sink counts two effects.

The faults (all on the install's own containers, by compose project and service label):

* `chaos_kill_orchestrator_mid_step` -- `docker kill` the orchestrator's run worker
  (`orchestrator-worker`) and its API process (`orchestrator`), then start both again.
* `chaos_kill_box_mid_step` -- `docker kill` the run's box container.
* `chaos_drop_database_connection_30s` -- the orchestrator's two processes disconnected from the
  install's `internal` network (the only one they are on, and Postgres's) for 30 s, then
  reconnected on the same addresses under their service names: a partition of Postgres from the
  orchestrator, with every connection that was open across it left to recover or fail on its own.
* `chaos_restart_whole_platform_mid_run` -- `docker compose kill` of every platform service
  (the test's sink, provider stub and mail catcher excepted), then `docker compose up -d`.
  Boxes are not compose services: they survive the kill, as they would a host's platform crash.

Each repetition asserts, and reports every broken one at once as `CHAOS VIOLATION <kind>`:

1. **a defined end** -- the run is `succeeded`, or `failed` with a non-empty `status_reason`, within
   300 s of the fault; never still `running` (or any other state) after that;
2. **no step twice** -- the sink's effect count is <= 1 for this run's two tags and for every
   ledger key it has seen; and a `succeeded` run made each effect exactly once;
3. **no orphan** -- within 90 s of the run's `ended_at`: no container or per-run network of the run left on the
   daemon; every `m10_runner.boxes` row of the run `gone`; and across the install, no box container
   on the daemon without a live (`creating`/`running`) `boxes` row.

The negative control (`OAF_CHAOS_PLANT=skip_ledger`, tests/chaos/plant/) must fail
`chaos_kill_box_mid_step` with `CHAOS VIOLATION duplicate_effect`.
"""

from __future__ import annotations

import os
import secrets
import time
from datetime import datetime

import pytest
from conftest import TERMINAL, Platform, run_hex

HOLD_S = 12
SLEEP_S = 3
STRIKE_BOUND_S = 180      # from the start to effect `a` in flight
END_BOUND_S = 300         # from the fault to a defined end (the ticket's 5 minutes)
ORPHAN_BOUND_S = 90       # from the end to no orphan (the sweeper runs every 10 s)
READY_BOUND_S = 240       # the platform answering again after a fault
PARTITION_S = 30
POLL_S = 0.25


class Rep:
    """One repetition: its run, its tags, and what went wrong."""

    def __init__(self, platform: Platform, scenario: str, rep: int) -> None:
        self.p = platform
        self.scenario = scenario
        self.label = f"{scenario}-rep{rep:02d}-{secrets.token_hex(3)}"
        self.tag_a = f"{self.label}:a"
        self.tag_b = f"{self.label}:b"
        self.run_id = ""
        self.violations: list[str] = []
        self.notes: list[str] = []
        self.approvals = 0
        self.landed_at: float | None = None

    def landed(self) -> None:
        """Called by a fault as soon as its first destructive command has returned."""
        if self.landed_at is None:
            self.landed_at = time.time()

    def violate(self, kind: str, detail: str) -> None:
        self.violations.append(f"CHAOS VIOLATION {kind}: {detail}")

    # ------------------------------------------------------------------ the run

    def approve_open(self) -> None:
        """Approve every open `tool_approval` of this run. Quietly does nothing while the API is
        down (a fault is in progress); the next poll tries again."""
        status, page = self.p.api("GET", f"/v1/pending-actions?status=open&kind=tool_approval&run_id={self.run_id}",
                                  timeout=5)
        if status != 200 or not isinstance(page, dict):
            return
        for action in page.get("items", []):
            if action.get("run_id") == self.run_id and action.get("status") == "open":
                done, body = self.p.api("POST", f"/v1/pending-actions/{action['id']}/approve", {}, timeout=5)
                if done == 200:
                    self.approvals += 1
                elif done not in (0, 409):
                    self.notes.append(f"approve {done} {self.p.code(body)}")

    def start(self) -> None:
        self.p.wait_ready(READY_BOUND_S)
        status, run = self.p.api("POST", "/v1/runs", {
            "definition": {"kind": "diagnostic", "id": "diagnostic", "version": 1},
            "input": {
                "actions": [
                    {"kind": "emit_log", "line": f"chaos {self.label}"},
                    {"kind": "side_effect", "tool": "diag.effect.reconcile",
                     "args": {"tag": self.tag_a, "hold_s": HOLD_S}},
                    {"kind": "sleep", "seconds": SLEEP_S},
                    {"kind": "side_effect", "tool": "diag.effect.keyed", "args": {"tag": self.tag_b}},
                    {"kind": "succeed"},
                ],
                "provider_id": self.p.provider_id,
            },
        })
        assert status == 201 and isinstance(run, dict), f"POST /v1/runs: {status} {self.p.code(run)}"
        self.run_id = run["id"]

    def wait_in_flight(self) -> None:
        """Until the sink reports effect `a`'s answer held right now."""
        deadline = time.monotonic() + STRIKE_BOUND_S
        while time.monotonic() < deadline:
            if self.p.sink_effects()["holding"].get(self.tag_a, 0) >= 1:
                return
            self.approve_open()
            run = self.p.run_status(self.run_id)
            if run and run.get("status") in TERMINAL:
                raise AssertionError(f"run {self.run_id} ended {run.get('status')} before its effect was "
                                     f"in flight (reason {run.get('status_reason')!r})")
            time.sleep(POLL_S)
        raise AssertionError(f"effect a of run {self.run_id} was not in flight within {STRIKE_BOUND_S} s")

    def wait_end(self, since: float) -> dict | None:
        deadline = since + END_BOUND_S
        last = None
        while time.monotonic() < deadline:
            run = self.p.run_status(self.run_id)
            if run is not None:
                last = run
                if run.get("status") in TERMINAL:
                    return run
            self.approve_open()
            time.sleep(1)
        state = last.get("status") if last else "unreadable"
        self.violate("not_ended", f"run {self.run_id} is {state} {END_BOUND_S} s after the fault")
        return last

    # ------------------------------------------------------------------ checks

    def check_end(self, run: dict | None) -> str | None:
        if run is None:
            return None
        status = run.get("status")
        if status not in TERMINAL:
            return status
        reason = run.get("status_reason")
        if status == "failed" and not reason:
            self.violate("no_reason", f"run {self.run_id} failed with no status_reason")
        elif status not in ("succeeded", "failed"):
            self.violate("undefined_end", f"run {self.run_id} ended {status} (reason {reason!r})")
        self.notes.append(f"{status}{'' if status == 'succeeded' else ' ' + str(reason)}"
                          f" after {self.attempts()} attempt(s)")
        return status

    def attempts(self) -> str:
        """How many claims started the run: its `run.run.starting` events (informational)."""
        n, after = 0, None
        for _ in range(50):
            path = f"/v1/runs/{self.run_id}/events" + (f"?after={after}" if after else "")
            status, page = self.p.api("GET", path, timeout=10)
            if status != 200 or not isinstance(page, dict):
                return "?"
            items = page.get("items", [])
            n += sum(1 for e in items if e.get("type") == "run.run.starting")
            if not items:
                return str(n)
            after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
        return f"{n}+"

    def check_in_flight(self) -> None:
        """The fault landed while effect `a`'s answer was held: inside a recorded hold window. The
        sink and this host share a clock (the sink is a container on this host)."""
        if self.landed_at is None:
            self.violate("not_in_flight", f"the fault on run {self.run_id} never reported landing")
            return
        windows = self.p.sink_effects()["holds"].get(self.tag_a, [])
        inside = any(start <= self.landed_at and (end is None or end >= self.landed_at)
                     for start, end in windows)
        if not inside:
            self.violate("not_in_flight", f"the fault on run {self.run_id} landed outside every hold of "
                                          f"effect a ({len(windows)} hold(s) recorded)")

    def check_effects(self, status: str | None) -> None:
        effects = self.p.sink_effects()
        for tag in (self.tag_a, self.tag_b):
            n = effects["by_tag"].get(tag, 0)
            if n > 1:
                self.violate("duplicate_effect", f"effect {tag.rsplit(':', 1)[1]} of run {self.run_id} "
                                                 f"was made {n} times")
            elif status == "succeeded" and n != 1:
                self.violate("missing_effect", f"run {self.run_id} succeeded but effect "
                                               f"{tag.rsplit(':', 1)[1]} was made {n} times")
        doubled = {k: n for k, n in effects["by_key"].items() if n > 1}
        if doubled:
            self.violate("duplicate_effect", f"{len(doubled)} ledger key(s) applied more than once at the sink")

    def check_orphans(self, run: dict) -> None:
        """No orphan within ORPHAN_BOUND_S of the run's own `ended_at`, not of this call."""
        mine = run_hex(self.run_id)
        try:
            ended = datetime.fromisoformat(str(run.get("ended_at"))).timestamp()
        except ValueError:
            self.violate("no_end_time", f"run {self.run_id} ended {run.get('status')} with no ended_at")
            ended = time.time()
        deadline = ended + ORPHAN_BOUND_S
        while True:
            problems = self._orphans(mine)
            if not problems or time.time() >= deadline:
                break
            time.sleep(2)
        for kind, detail in problems:
            self.violate(kind, detail)

    def _orphans(self, mine: str) -> list[tuple[str, str]]:
        problems = []
        boxes = self.p.boxes_on_daemon()
        rows = self.p.box_rows()
        live_refs = {r["ref"] for r in rows if r["status"] in ("creating", "running")}
        for box in boxes:
            if box["run"] == mine:
                problems.append(("orphan_box", f"box {box['name']} ({box['state']}) of ended run "
                                               f"{self.run_id} is still on the daemon"))
            elif not any(ref and (box["id"].startswith(ref) or ref.startswith(box["id"][:12])
                                  or ref == box["name"]) for ref in live_refs):
                problems.append(("orphan_box", f"box {box['name']} ({box['state']}) has no live boxes row"))
        for net in self.p.networks_on_daemon():
            if net["run"] == mine:
                problems.append(("orphan_network", f"network {net['name']} of ended run {self.run_id} "
                                                   "is still on the daemon"))
        for row in rows:
            if row["run"] == mine and row["status"] != "gone":
                problems.append(("box_row_not_gone", f"a boxes row of ended run {self.run_id} is "
                                                     f"{row['status']}"))
        return problems

    def verdict(self) -> None:
        print(f"chaos: {self.label} run {self.run_id}: {'; '.join(self.notes) or 'no end'}; "
              f"{self.approvals} approval(s)"
              f"{' -- ' + str(len(self.violations)) + ' violation(s)' if self.violations else ' -- ok'}",
              flush=True)
        assert not self.violations, "\n".join(self.violations)

    def run(self, strike) -> None:
        self.start()
        self.wait_in_flight()
        struck = time.monotonic()
        strike(self)
        self.check_in_flight()
        run = self.wait_end(struck)
        status = self.check_end(run)
        self.check_effects(status)
        if run is not None and run.get("status") in TERMINAL:
            self.check_orphans(run)
        self.verdict()


# --------------------------------------------------------------------------- the faults


def _kill_orchestrator(rep: Rep) -> None:
    p = rep.p
    ids = p.service_containers("orchestrator-worker", "orchestrator")
    p.docker("kill", *ids)
    rep.landed()
    time.sleep(2)
    p.docker("start", *ids)


def _kill_box(rep: Rep) -> None:
    p = rep.p
    mine = run_hex(rep.run_id)
    live = [b for b in p.boxes_on_daemon() if b["run"] == mine and b["state"] == "running"]
    assert len(live) == 1, f"expected one running box for run {rep.run_id}, found {len(live)}"
    p.docker("kill", live[0]["id"])
    rep.landed()


def _drop_database_link(rep: Rep) -> None:
    p = rep.p
    network = f"{p.project}_internal"
    pairs = []
    # Keyed rather than zipped. The correction is worth keeping: `service_containers` appends
    # service by service, so the old `zip` labelled both of its pairs CORRECTLY and simply ran out
    # of names -- it dropped the second worker silently, rather than mislabelling anything. (It
    # would not have got that far while the helper demanded exactly one container, but the pairing
    # was waiting to be wrong the moment the helper stopped.) Dropping it is enough on its own: a
    # partition that leaves one worker connected to the database is not a partition, and the test
    # would have reported a fault it never injected.
    for service, cids in p.service_container_map("orchestrator", "orchestrator-worker").items():
        for cid in cids:
            # Its address on that network, so it comes back on the same one: a partition, not a
            # move. Established connections then resume or fail as after a real one.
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


def _restart_platform(rep: Rep) -> None:
    p = rep.p
    services = p.platform_services()
    assert services, "no platform service is running"
    p.dc("kill", *services, timeout=120)
    rep.landed()
    out = p.dc("up", "-d", timeout=600, check=False)
    if p.platform_services() == []:
        raise AssertionError(f"docker compose up after the kill started nothing: {out[-300:]}")


# --------------------------------------------------------------------------- the scenarios


def test_chaos_kill_orchestrator_mid_step(platform: Platform, rep: int) -> None:
    Rep(platform, "chaos_kill_orchestrator_mid_step", rep).run(_kill_orchestrator)


def test_chaos_kill_box_mid_step(platform: Platform, rep: int) -> None:
    Rep(platform, "chaos_kill_box_mid_step", rep).run(_kill_box)


def test_chaos_drop_database_connection_30s(platform: Platform, rep: int) -> None:
    Rep(platform, "chaos_drop_database_connection_30s", rep).run(_drop_database_link)


def test_chaos_restart_whole_platform_mid_run(platform: Platform, rep: int) -> None:
    Rep(platform, "chaos_restart_whole_platform_mid_run", rep).run(_restart_platform)


@pytest.fixture(autouse=True, scope="session")
def _plant_banner():
    plant = os.environ.get("OAF_CHAOS_PLANT")
    if plant:
        print(f"chaos: NEGATIVE CONTROL -- planted {plant}; this run must fail", flush=True)
    yield
