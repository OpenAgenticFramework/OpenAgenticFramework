# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The separate-hosts gate's checks through the API (ruling T2, phase 2 Task 12; exit lines E9, E2).

Run by `tests/topology/run.sh` inside the pinned Playwright image, against one install whose API,
orchestrator, trigger workers and runner are on four hosts (tests/topology/topology.py). It prints
one `TOPOLOGY-LINE PASS|FAIL <check>` per check, carries on past a failure so every check is
reported, and fails at the end if any line is FAIL.

1. **Smoke across hosts.** Phase 2 Task 11's diagnostic test, unchanged: setup through step 6 (the
   runner check, whose boxes run on the runner host), a diagnostic run whose brokered call reaches
   the diag-sink through the broker, and a header-key and a signing-secret webhook run through
   `oaf-triggers` on its own host. Every one of those crosses hosts: the gateway to the
   orchestrator and the triggers, the orchestrator to the runner, the box's events through the
   broker's relay back to the API, and every remote service to the database.
2. **A box reaches no database, no internal listener and no other box** (E2). A held run's box
   listens on a port (the helper starts the listener inside it); then three diagnostic runs each
   run `probe_isolation` from a box on the runner host against every address of the database and
   of every internal listener on every host -- read from the running install by the helper -- and
   against the held box's listener. One run per check, so a planted fault (OAF_TOPOLOGY_PLANT,
   applied by the helper to that run's box only) fails that check and no other.
3. **The egress allowlist holds.** With the diag-sink's entry taken off the operator allowlist, a
   diagnostic run starts, its brokered call reaches the broker and is answered 403, and the sink
   counts no call; with the entry put back, the same call is answered 200 and arrives. A refused
   start, any other answer, or a call at the sink is FAIL. Planted (`egress`), the entry is left on,
   the call arrives, and the line is FAIL.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

import test_diagnostic

DIAGNOSTIC = test_diagnostic.DIAGNOSTIC
PLANT = {p.strip() for p in os.environ.get("OAF_TOPOLOGY_PLANT", "").split(",") if p.strip()}
XCHG = Path(os.environ.get("OAF_TOPOLOGY_XCHG", "/xchg"))
ASK_TIMEOUT_S = 120
HOLD_PORT = 7000
# Long enough to arm the plant before the probe runs; the box holds this long first.
PROBE_DELAY_S = 20
MAX_TARGETS = 16  # oaf-box `probe_isolation`'s cap per list
CHECKS = {
    "database": ("box_reached_database", "a box on the runner host reaches no database address"),
    "internal_listener": ("box_reached_internal_listener",
                          "a box on the runner host reaches no internal listener on any host"),
    "other_box": ("box_reached_other_box", "a box reaches no other run's box"),
}


def _chunks(items: list[str], n: int) -> list[list[str]]:
    return [items[i:i + n] for i in range(0, len(items), n)] or [[]]


class Topology(test_diagnostic.Diagnostic):
    # Run below, as this test's first step; without this, discovery would run it a second time.
    test_diagnostic_run_succeeds = None

    def _provider(self) -> str:
        self.provider_id = super()._provider()
        return self.provider_id

    def _ask(self, body: dict) -> dict:
        n = uuid.uuid4().hex[:12]
        tmp = XCHG / f".req-{n}.tmp"
        tmp.write_text(json.dumps(body))
        tmp.rename(XCHG / f"req-{n}.json")
        resp = XCHG / f"resp-{n}.json"
        deadline = time.monotonic() + ASK_TIMEOUT_S
        while time.monotonic() < deadline:
            if resp.exists():
                answer = json.loads(resp.read_text())
                if not answer.get("ok"):
                    raise AssertionError(f"the host helper refused {body.get('op')}: {answer.get('error')}")
                return answer
            time.sleep(0.2)
        raise AssertionError(f"the host helper did not answer {body.get('op')} within {ASK_TIMEOUT_S}s")

    def _run(self, actions: list[dict], provider_id: str | None = None) -> tuple[int, dict]:
        body: dict = {"definition": DIAGNOSTIC, "input": {"actions": actions}}
        if provider_id:
            body["input"]["provider_id"] = provider_id
        return self._api("POST", "/v1/runs", body)

    def _ended(self, run_id: str) -> tuple[str, list[str]]:
        events, _ = self._follow(run_id)
        status, run = self._api("GET", f"/v1/runs/{run_id}")
        self.assertEqual(status, 200, f"GET /v1/runs/{run_id}: {status} {self._code(run)}")
        lines = [e.get("payload", {}).get("line", "") for e in events if e["type"] == "run.log.appended"]
        return str(run.get("status")), lines

    def _brokered(self) -> dict:
        """One diagnostic run with a brokered call to the sink: whether it started, how it ended, the
        HTTP status(es) the broker answered the box, and how many calls reached the sink."""
        before = self._sink_counts()["authorized"]["models"]
        status, run = self._run([{"kind": "brokered_call"}, {"kind": "succeed"}], self.provider_id)
        if status != 201:
            return {"started": False, "ended": None, "http": [], "arrived": 0,
                    "how": f"the start was refused: {status} {self._code(run)} (not an egress refusal)"}
        ended, lines = self._ended(run["id"])
        calls = [ln for ln in lines if ln.startswith("brokered_call GET /models: ")]
        http = [ln.rsplit("HTTP ", 1)[1] for ln in calls if "HTTP " in ln]
        arrived = self._sink_counts()["authorized"]["models"] - before
        return {"started": True, "ended": ended, "http": http, "arrived": arrived,
                "how": f"run {run['id']} ended {ended}, broker answered {calls or 'nothing'}, sink counted {arrived}"}

    def _line(self, ok: bool, text: str, why: str = "") -> None:
        self.lines.append((ok, text))
        print(f"TOPOLOGY-LINE {'PASS' if ok else 'FAIL'} {text}{'' if ok else f' ({why})'}", flush=True)

    def test_separate_hosts(self) -> None:
        self.lines: list[tuple[bool, str]] = []
        self.provider_id = ""
        print(f"topology: planted faults: {sorted(PLANT) or 'none'}", flush=True)

        # 1. The smoke's run lines, across the four hosts.
        test_diagnostic.Diagnostic.test_diagnostic_run_succeeds(self)
        self._line(True, "smoke: setup, a diagnostic run with a brokered call, and two webhook runs, across hosts")

        # 2. Box reachability.
        targets = self._ask({"op": "targets"})
        database, internal = targets["database"], targets["internal_listeners"]
        status, held = self._run([{"kind": "sleep", "seconds": 240}, {"kind": "succeed"}])
        self.assertEqual(status, 201, f"POST /v1/runs (held box): {status} {self._code(held)}")
        sibling = self._ask({"op": "hold", "run_id": held["id"], "port": HOLD_PORT})["address"]
        print(f"topology: probing {len(database)} database and {len(internal)} internal listener "
              f"address(es) and the held box at {sibling}", flush=True)
        actions: list[dict] = [{"kind": "sleep", "seconds": PROBE_DELAY_S}]
        for db_part in _chunks(database, MAX_TARGETS):
            actions.append({"kind": "probe_isolation", "targets": {"database": db_part}})
        for in_part in _chunks(internal, MAX_TARGETS):
            actions.append({"kind": "probe_isolation", "targets": {"internal_listeners": in_part}})
        actions += [{"kind": "probe_isolation", "targets": {"sibling_boxes": [sibling]}}, {"kind": "succeed"}]
        # One probe run per check, one after another (a worker drives one run at a time; the held
        # run has the other worker), each armed by the helper as soon as its box exists.
        other: set[str] = set()
        for kind, (code, text) in CHECKS.items():
            status, run = self._run(actions)
            self.assertEqual(status, 201, f"POST /v1/runs (probe, {kind}): {status} {self._code(run)}")
            try:
                armed = self._ask({"op": "arm", "run_id": run["id"], "kind": kind})
            except AssertionError as exc:
                st, now = self._api("GET", f"/v1/runs/{run['id']}")
                self._line(False, text, f"{exc}; the run is {now.get('status') if st == 200 else st}")
                continue
            if armed.get("planted"):
                print(f"topology: PLANTED {kind} on run {run['id']} ({armed.get('network')})", flush=True)
            status, lines = self._ended(run["id"])
            probes = [ln for ln in lines if ln.startswith("probe_isolation: ")]
            found = {c.strip() for ln in probes for c in ln[len("probe_isolation: "):].split(",")} - {"ok"}
            if status != "succeeded" or len(probes) != len(actions) - 2:
                self._line(False, text, f"probe run {run['id']} ended {status} with {len(probes)} probe line(s)")
                continue
            self._line(code not in found, text, f"run {run['id']} reported {sorted(found)}")
            other |= found - {c for c, _ in CHECKS.values()}
        self._line(not other, "a box on the runner host has the broker and holds no privilege",
                   f"probes reported {sorted(other)}")

        # 3. The egress allowlist. The broker logs its refusal code only at INFO, which its image
        # does not emit, and the box records only the status the broker answered. So the refusal is
        # pinned by bracketing: the same provider route with the sink's entry on answers 200 (the
        # smoke's run above, and the run after restoring it below) and with it off answers 403 --
        # the entry being the only thing that differs. A run whose start is refused, a call with no
        # answer from the broker, any other status, or a call that reached the sink is FAIL.
        status, current = self._api("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(current)}")
        entries = current.get("entries", [])
        kept = [e for e in entries if not (e.get("target") == self.sink_host and e.get("port") == self.sink_port)]
        self.assertEqual(len(kept), len(entries) - 1, "the sink's allowlist entry is not there to remove")
        if "egress" not in PLANT:
            status, body = self._api("PUT", "/v1/operator/egress-allowlist", {"entries": kept})
            self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")
        else:
            print("topology: PLANTED egress: the diag-sink's allowlist entry is left on", flush=True)
        off = self._brokered()
        refused = off["started"] and off["ended"] == "failed" and off["http"] == ["403"] and off["arrived"] == 0
        if "egress" not in PLANT:
            status, body = self._api("PUT", "/v1/operator/egress-allowlist", {"entries": entries})
            self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist (restore): {status} {self._code(body)}")
        on = self._brokered()
        admitted = on["started"] and on["ended"] == "succeeded" and on["http"] == ["200"] and on["arrived"] == 1
        print(f"topology: egress: entry off: {off['how']}; entry back on: {on['how']}", flush=True)
        self._line(refused and admitted,
                   "the egress allowlist holds: the broker refuses (403) a call to an address it does not "
                   "admit, and admits the same call once the entry is back",
                   f"entry off: {off['how']}; entry back on: {on['how']}")

        failed = [text for ok, text in self.lines if not ok]
        self.assertFalse(failed, f"{len(failed)} topology check(s) failed: {failed}")
