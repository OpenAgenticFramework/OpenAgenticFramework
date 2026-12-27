# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The workflow chaos suite's verdicts, as pure functions of what it read (OpenAgenticFramework#83).

Standard library only and nothing live, so tests/test_workflow_chaos_checks.py can feed each one a
planted violation and see it reported: a check whose failure mode is silence would pass every
repetition. tests/chaos/test_workflow_chaos.py reads the platform and hands the readings here.

Every finding is a line `CHAOS VIOLATION <kind>: <detail>`, the phase 2 suite's shape.
"""

from __future__ import annotations

from collections.abc import Callable

TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out"})
LIVE_BOX = frozenset({"creating", "running"})


def violation(kind: str, detail: str) -> str:
    return f"CHAOS VIOLATION {kind}: {detail}"


def end_violations(run_id: str, run: dict | None, bound_s: float) -> list[str]:
    """A defined end: `succeeded`, or `failed` with a reason. Still `running` (or any state that is
    not terminal) after the bound is a stuck run; `cancelled`/`timed_out` nobody asked for is not a
    defined end of a fault either."""
    if run is None:
        return [violation("not_ended", f"run {run_id} was unreadable {bound_s:g} s after the fault")]
    status = run.get("status")
    if status not in TERMINAL:
        return [violation("not_ended", f"run {run_id} is {status} {bound_s:g} s after the fault")]
    if status == "failed" and not run.get("status_reason"):
        return [violation("no_reason", f"run {run_id} failed with no status_reason")]
    if status not in ("succeeded", "failed"):
        return [violation("undefined_end", f"run {run_id} ended {status} (reason {run.get('status_reason')!r})")]
    return []


def effect_violations(what: str, run_id: str, count: int, succeeded: bool) -> list[str]:
    """The side-effect counter: never above one, and exactly one when the run succeeded."""
    if count > 1:
        return [violation("duplicate_effect", f"{what} of run {run_id} happened {count} times")]
    if succeeded and count != 1:
        return [violation("missing_effect", f"run {run_id} succeeded but {what} happened {count} times")]
    return []


def children_violations(run_id: str, children: list[dict]) -> list[str]:
    """Every child run ended, and a child that failed says why, as its parent must: a child left
    `running` under an ended parent is a stuck run too."""
    out = []
    for c in children:
        if c.get("status") not in TERMINAL:
            out.append(violation("child_not_ended", f"child {c.get('id')} of run {run_id} is {c.get('status')}"))
        elif c.get("status") == "failed" and not c.get("status_reason"):
            out.append(violation("child_no_reason", f"child {c.get('id')} of run {run_id} failed with no "
                                                    "status_reason"))
    return out


ENDED_STEP = frozenset({"succeeded", "failed"})
ENDED_EVENTS = frozenset({"run.step.succeeded", "run.step.failed"})


def step_violations(run_id: str, rows: list[dict], events: list[dict]) -> list[str]:
    """Each step ran at most once: for every node, no `(node, item, attempt)` ended more than once.

    Read two ways, on any end of the run (failed runs too). `rows` is `listRunSteps`: more than one
    ended row (`succeeded`/`failed`) for one `(node_id, item_index, attempt)` is that step run
    twice. `events` is the run's event stream: `run.step.started` names a step id's node, item and
    attempt (so do the rows); more than one completion event (`run.step.succeeded`/`failed`) for one
    step id, or for one `(node, item, attempt)` across step ids, is the same."""
    out = []
    keys: dict[str, tuple] = {}
    ended_rows: dict[tuple, int] = {}
    for r in rows:
        key = (r.get("node_id"), r.get("item_index"), r.get("attempt", 1))
        if r.get("id"):
            keys[r["id"]] = key
        if r.get("status") in ENDED_STEP:
            ended_rows[key] = ended_rows.get(key, 0) + 1
    for e in events:
        pl = e.get("payload") or {}
        if e.get("type") == "run.step.started" and pl.get("step_id"):
            keys.setdefault(pl["step_id"], (pl.get("node_id"), pl.get("item_index"), pl.get("attempt", 1)))
    for key, n in sorted(ended_rows.items(), key=str):
        if n > 1:
            out.append(violation("duplicate_step", f"step {_name(key)} of run {run_id} has {n} ended rows"))
    by_step: dict[str, int] = {}
    by_key: dict[tuple, int] = {}
    for e in events:
        pl = e.get("payload") or {}
        if e.get("type") in ENDED_EVENTS and pl.get("step_id"):
            by_step[pl["step_id"]] = by_step.get(pl["step_id"], 0) + 1
            key = keys.get(pl["step_id"])
            if key is not None:
                by_key[key] = by_key.get(key, 0) + 1
    for step, n in sorted(by_step.items()):
        if n > 1:
            out.append(violation("duplicate_step", f"step {step} of run {run_id} has {n} completion events"))
    for key, n in sorted(by_key.items(), key=str):
        if n > 1 and not any(by_step[s] > 1 for s, k in keys.items() if k == key and s in by_step):
            out.append(violation("duplicate_step", f"step {_name(key)} of run {run_id} completed {n} "
                                                   "times across step ids"))
    return out


def _name(key: tuple) -> str:
    node, item, attempt = key
    return f"{node}[item {item}, attempt {attempt}]"


def orphan_violations(run_ids: dict[str, str], boxes: list[dict], rows: list[dict]) -> list[str]:
    """No box left behind by the run or its children.

    `run_ids` maps each run's 32-hex form to its public id; `boxes` is the daemon's list of this
    install's runner-labelled containers (`{id, name, run, state}`, `run` in hex); `rows` is
    `m10_runner.boxes` (`{run, status, ref}`). A container of one of these runs still on the
    daemon, or a row of one of them not `gone`, is an orphan; so is any box of the install with no
    live row, whoever's it is."""
    out = []
    live_refs = {r["ref"] for r in rows if r.get("status") in LIVE_BOX and r.get("ref")}
    for box in boxes:
        if box["run"] in run_ids:
            out.append(violation("orphan_box", f"box {box['name']} ({box['state']}) of ended run "
                                               f"{run_ids[box['run']]} is still on the daemon"))
        elif not any(box["id"].startswith(ref) or ref.startswith(box["id"][:12]) or ref == box["name"]
                     for ref in live_refs):
            out.append(violation("orphan_box", f"box {box['name']} ({box['state']}) has no live boxes row"))
    for row in rows:
        if row["run"] in run_ids and row.get("status") != "gone":
            out.append(violation("box_row_not_gone", f"a boxes row of ended run {run_ids[row['run']]} "
                                                     f"is {row.get('status')}"))
    return out


def landed_violations(what: str, landed_at: float | None, before: float | None) -> list[str]:
    """The fault landed at the moment the case names: before `before` (a monotonic instant, e.g.
    the timer's due time or the end of the model's hold). A fault that landed too late tested
    nothing and is never a pass: it fails the repetition, or `until_exercised` runs it again."""
    if landed_at is None:
        return [violation("not_in_flight", f"the fault never reported landing ({what})")]
    if before is not None and landed_at > before:
        return [violation("not_in_flight", f"the fault landed {landed_at - before:.1f} s after {what}")]
    return []


def until_exercised(attempt: Callable[[int], list[str]], tries: int) -> None:
    """One repetition whose fault can land too late on a busy host, run until it lands in time.

    `attempt(n)` runs it once, raises on any violation of the platform's, and returns
    `landed_violations`: empty when the scenario was exercised. A late one proved nothing, so it is
    neither a pass nor a failure and is made again, `tries` times at most. When none landed in time
    the repetition fails, because the scenario was never tested."""
    late: list[str] = []
    for n in range(1, tries + 1):
        late = attempt(n)
        if not late:
            return
        print(f"wf-chaos: attempt {n} of {tries} proved nothing: {'; '.join(late)}", flush=True)
    raise AssertionError("\n".join([*late, f"never exercised: the fault landed late in all {tries} attempts"]))


def _hex(ident: object) -> str:
    """A file or run id in any of its forms (`fil_<hex>`, a dashed uuid) as lower-case hex."""
    return str(ident).rsplit("_", 1)[-1].replace("-", "").lower()


def produced_file_ids(events: list[dict]) -> list[str]:
    """The files the run reported producing: every `file_ids` of its `run.output.produced` events,
    in order. A workflow run's `output` holds only its items, so these events are the report; an
    artifact reported twice shows up here twice."""
    out: list[str] = []
    for e in events:
        if e.get("type") == "run.output.produced":
            out.extend(str(f) for f in (e.get("payload") or {}).get("file_ids") or [])
    return out


def file_violations(run_id: str, rows: list[dict], digest: str, size: int, produced: list[str],
                    dead: dict | None) -> list[str]:
    """One write key, one file (OpenAgenticFramework#655): the artifact step made again after a lost
    box leaves exactly the one file it was asked for.

    `rows` is every `m18_files.files` row the run owns that is not tombstoned (`{id, state,
    write_key, digest, size}`), pending ones included: a retry that reserved a second row instead of
    the key's leaves the first one pending, and that is the defect as much as a second stored file.
    `digest` and `size` are the bytes the step was given; `produced` is `produced_file_ids`
    of the run's events. `dead` is the row the killed box's write left, read before any retry could
    run (None when it left none, which the case reports itself): the file kept must be that row
    (`file_replaced`) under that row's write key (`file_rekeyed`), or the retry did not take over
    the dead write's reservation."""
    out = effect_violations("the artifact's file", run_id, len(rows), True)
    if len(rows) != 1:
        return out
    [row] = rows
    if row.get("state") != "stored":
        out.append(violation("file_not_stored", f"the file of run {run_id} is {row.get('state')}"))
    elif (row.get("digest"), row.get("size")) != (digest, size):
        out.append(violation("file_corrupt", f"the file of run {run_id} holds {row.get('size')} bytes "
                                             f"of another digest, not the {size} it was given"))
    if not row.get("write_key"):
        out.append(violation("file_unkeyed", f"the file of run {run_id} was saved with no write_key"))
    if dead is not None:
        if row.get("id") != dead.get("id"):
            out.append(violation("file_replaced", f"the file of run {run_id} is not the row its killed box's "
                                                  "write left"))
        elif row.get("write_key") != dead.get("write_key"):
            out.append(violation("file_rekeyed", f"the file of run {run_id} carries another write_key than "
                                                 "its killed box's write reserved it under"))
    if [_hex(f) for f in produced] != [_hex(row.get("id"))]:
        out.append(violation("produced_mismatch", f"run {run_id} reports {len(produced)} produced file(s), "
                                                  "not exactly its one stored file"))
    return out


def retry_violations(run_id: str, events: list[dict], unknown_actions: int) -> list[str]:
    """The artifact's write was retried as #655 says: its ledger entry went `outcome_unknown` (the
    box died before the ledger was told; otherwise the retry was a replay and the kill tested
    nothing), and nobody was asked about it (`unknown_outcome` pending actions: none)."""
    out = []
    if not any(e.get("type") == "run.operation.outcome_unknown"
               and ((e.get("payload") or {}).get("tool") or {}).get("tool_id") == "output.artifact"
               for e in events):
        out.append(violation("not_in_flight", f"run {run_id} has no outcome_unknown for its artifact write: "
                                              "the ledger was told before the box died"))
    if unknown_actions:
        out.append(violation("asked_a_person", f"run {run_id} asked a person {unknown_actions} time(s) "
                                               "about its artifact's unknown outcome"))
    return out
