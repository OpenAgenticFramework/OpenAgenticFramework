# ADR 0013 — Durable execution for the orchestrator (M9)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the run claim leases the run row and mints the run credential in one transaction
> (`oaf.claim_run()`, round-robin across tenants within each tenant's cap), and the run credential lives
> exactly one claim: minted with the lease's expiry, extended by `oaf.renew_run_lease`, revoked with
> the previous claim's broker tokens by the next claim (contracts C4, C43; ruling R7). Box calls carry
> the claim's fencing. `oaf.dequeue_job()` is for non-run jobs only.

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31), conditional on the gates in §"Conditions for
this decision to hold"** ((a)–(g); (g), the operation ledger, added 2026-10-29), decided at the end of the phase 2 run-engine milestone (fallback: Temporal) —
phase 0 spike,
2026-10-28; revised 2026-10-29 (fix round 1). Evidence: the `durable-execution` spike, in the maintainers' private notes, not published.

**Go/no-go at the end of the phase 2 run-engine milestone, 2026-11-18: go (keep the own engine; the
Temporal fallback is not taken).** No double execution was found by the gate suite, the whole-install
chaos suite (40 of 40, negative control caught) or the phase 2 exit's E5, E6 and E7 on the final pins.
**Gates (a)–(g) closed 2026-11-18:** the gate harness fix [oaf-orchestrator#77](https://github.com/OpenAgenticFramework/oaf-orchestrator/issues/77) merged
as [oaf-orchestrator#78](https://github.com/OpenAgenticFramework/oaf-orchestrator/pull/78) (7cf5de9); the gate workflow on oaf-orchestrator `main` at
7cf5de9 is green ([run 44342397494](https://github.com/OpenAgenticFramework/oaf-orchestrator/actions/runs/44342397494), `12 passed, 1 skipped in 524.61s`),
and with the reaper switched off it fails as it must
([run 44342406084](https://github.com/OpenAgenticFramework/oaf-orchestrator/actions/runs/44342406084), `6 failed, 4 passed, 1 skipped, 2 deselected`). `git diff 2cea42e
7cf5de9 -- src` is empty, so the result holds for the pinned orchestrator 2cea42e. See [Architecture, section 8](../README.md#8-open-items-and-gates) for gate status.

## Question

Which mechanism makes the orchestrator's decisions durable: Temporal, DBOS (a Postgres-backed
library), or a small engine of our own on Postgres?

Context from the design: M9 is an **interpreter** — it decides the next node of a published workflow
graph, routes items, applies mappings, handles retries and waiting (6.8). Steps execute inside the
run's box; a waiting run holds no box and resumes later in a fresh one (6.8). Every write/act call
goes through an operation ledger with an idempotency key per (run, step, item) and an "outcome
unknown" state (6.10).

## Must satisfy

From design section 12, verbatim:

> Runs survive a platform restart; waiting runs hold no box; retries and resumption are exact (no step runs twice by accident)

Measured as (task 9 brief): a 3-step run killed between steps 2 and 3 resumes after restart and step 2
does not run twice (side effects counted); a run waiting on an event holds no container; a retry of a
failed step runs it exactly once more.

Also weighed: licence (the platform is Apache-2.0 and self-hosted with `docker compose up` by
non-experts), operational weight on one machine and on Kubernetes, fit with Python/FastAPI/Postgres.

### What "exact" can mean, and what this ADR claims

No candidate, and no engine, executes a step body exactly once across crashes. Every engine measured
here gives **at-least-once execution of step bodies** (I1 below: killed after the side effect and before
the engine recorded the step, every engine ran the body twice). "No step runs twice *by accident*"
therefore rests on two layers, and this ADR claims only the first was measured:

1. **The engine** never re-runs a step it has durably recorded as done, and retries a failed step
   exactly the configured number of times (C1, C3).
2. **The operation ledger** (6.10) makes the *effect* of a write/act call happen once **only when** the
   call is ledgered and the target honours its idempotency key. Otherwise, before any retry of an
   "outcome unknown" operation, the tool's **reconcile** check runs; and a tool with **no reconcile
   check is never retried automatically** — the run waits for a person, with a pending action that
   says so. When the engine reclaims a step after a crash, it consults the ledger before re-dispatching
   it.

Work that is not ledgered — reads, LLM calls, data and code nodes — **does repeat** after a crash in
the window I1 measured, at real cost (tokens, time, rate limits). That is accepted, not hidden.

## Options considered

1. **Temporal** — server `temporalio/auto-setup:1.28.1` on Postgres 16, Python SDK `temporalio` 1.35.0
   (MIT). One generic workflow interprets the plan; each step is an activity; waiting is a signal.
2. **DBOS Transact** — Python library `dbos` 3.4.0 (MIT), state in a `dbos` schema in our Postgres, no
   extra service. One generic workflow interprets the plan; each step is a DBOS step; waiting is
   `DBOS.recv`. Runs were started through a DBOS queue by a separate client process. Measured twice:
   sync workflows, and the same interpreter as async workflows.
3. **Own engine on Postgres** — `cand_pgengine.py` (137 lines as measured). A run is a row (plan,
   program counter, status, attempt, lease). Workers claim rows with `FOR UPDATE SKIP LOCKED` and a
   per-claim fencing token, run exactly one node, and advance the counter only if they still hold the
   lease and the counter is unchanged. A waiting run is a row with status `waiting` and no lease.

**Why all three were measured although Temporal passed first.** The brief says stop at the first
candidate that passes every clause unless a later one is worth measuring. Temporal passed every clause.
The other two were measured because the decision turns on cost, not only on the clauses: Temporal adds
a heavy service to every self-hosted install, and whether that cost buys anything could only be judged
against numbers from the options that do not add it.

## Measurements

Run on a 16-CPU Docker host (Docker 29.1.3, 31 GB) on 2026-10-28 with `measure.py`. Every step runs in a
fresh container that writes two counters itself: `executions` (one row each time a step body starts,
never deduplicated) and `effects` (the side effect, keyed `run:step:item`, `ON CONFLICT DO NOTHING`).
"Platform restart" = SIGKILL the worker process group, **the measurement script** removes the run's
orphaned box, `docker restart` Postgres (and the Temporal server for Temporal), start a new worker.

### What the spike's measurement can and cannot catch

- **One kill point, once.** C1 and I1 each killed at one fixed instant, once per candidate (C1: once
  step 3's box had started; I1: once step 2's effect was written). That catches an engine which stores
  no progress — the negative control — and little else. It does not catch a race at a different
  instant, nor a fault that shows only some of the time. The permanent suite must sweep kill points:
  before the box starts, while it runs, after the effect, after the box exits but before the commit,
  and after the commit — each repeated (see Conditions).
- **Orphan boxes were removed by the script, not by the engine.** C1 and I1 passed with the run's
  orphaned box removed by `measure.py` after the kill. No candidate killed a box on its own. Had the
  orphan been left running, it could have written its effect after the step had been reclaimed.
- **Fencing protects only the counter.** The own engine's fencing token guards the `pc` advance; it
  does not reach the box or the effects table, so a stale box can still write. Two workers racing were
  never run.
- **Box release on wait is a property of the box executor, not of the engine.** In every candidate a
  box exists only for the duration of one step (`docker run --rm` per step), so C2's zero boxes while
  waiting shows that each engine *can* wait without running a step; it does not show that any engine
  forces box release. That duty sits with M9's step executor and runner.
- **C2 checks tightened after the runs, not rerun.** `measure.py` now also requires the engine to report
  `WAITING` before and after the restart and step 2's first execution to start after the signal. The
  recorded outputs show `"status_while_waiting": ["WAITING", "WAITING"]` and a positive event-to-effect
  time for every passing candidate, so the verdicts are not expected to change (inferred, not rerun).

### Results

The spike measured three candidates -- a Temporal workflow, DBOS workflows in both sync and
async form, and the platform's own Postgres-backed engine -- against the clauses above, on one
host under Docker.

**The measurements themselves are not published.** They are per-run resource figures and
timings for third-party projects taken on one machine, on one day, at one version each, and a
number like that is read as a general claim about the project however it is captioned. The
decision below states what the spike established; the figures behind it, the full per-candidate
output and the summary table are held with the maintainers' own records.

What the figures supported, without quoting them:

* every candidate satisfied the correctness clauses -- one kill point, replayed once;
* the two third-party engines each require an additional service or hold a worker thread per
  waiting run, where the platform's own engine does neither;
* one third-party engine's thread growth was observed but **its cause was not established**,
  and the spike did not trace that dispatch path;
* the duplicate-side-effect case behaved the same way in all four columns, so it separates none
  of them;
* all three third-party options are permissively licensed, so licence was not what decided it.


## Decision

**Build M9's durable execution as a small engine of our own on Postgres — conditionally.** The decision
holds only while the gates in the next section are met; if they are not, the fallback below applies.

Shape, from `cand_pgengine.py`: a run is a row with a program counter over the published graph; workers
claim with `FOR UPDATE SKIP LOCKED` and a per-claim fencing token; the counter advances only for the
lease holder; a waiting run is a row and nothing else. In product code the node's ledger record and the
counter advance belong in one transaction (the spike advances after the box returns).

Reasons, in order:

1. **All three met the clauses at the one kill point measured**, so the clauses did not separate them;
   cost did. The own engine's correctness beyond that point is unproven, which is why the decision is
   conditional.
2. **No extra service.** Temporal adds a server process with its own image, its own resident
   memory at idle, two more databases and a schema it migrates on its own release cycle to every `docker compose up` install —
   for non-experts, one more thing that can be down, out of date or mis-migrated. Both other options use
   the Postgres the platform already runs.
3. **A waiting run costs nothing.** The design expects runs to wait a week for an approval. In the own
   engine two hundred waiting runs left the worker's threads and memory unchanged from idle. With DBOS the
   worker held about one OS thread per waiting run, in both its sync and its async form.
   This was **observed with runs started through a DBOS queue; the cause was not established** — the
   spike did not trace DBOS's dispatch path, nor measure workflows started with `start_workflow_async`
   on the worker's own event loop, which might behave differently. It holds no *box*, so DBOS passes the
   clause; the concern is that the orchestrator's cost may grow with the number of runs merely waiting.
4. **M9 is an interpreter of data, not code-as-workflow.** What Temporal and DBOS add over a table —
   deterministic replay of workflow *code* — is a feature M9 does not use: its state is already data
   (graph version, node, items), which a row holds directly. On replay engines, recovering a run means
   re-executing the interpreter loop from the start against recorded results; the own engine resumes
   at the stored counter.
5. **The operation ledger shares a transaction with the run's state.** "Persist before notify" (6.10)
   is one Postgres transaction when run state and ledger live in the same database, owned by one module.
   Run events follow ADR 0015's writer contract (rule 1): the event row is inserted in that same state
   transaction **with no `NOTIFY`**, so it is durable exactly when the state change commits and lost
   exactly when it rolls back; "persist before notify" holds because the event row commits with the
   state change, and any notification is sent only after that commit (next section of this ADR, and
   "Polling load" under Not measured).
6. **Licence and fit.** No dependency to track; plain Python and Postgres. (Temporal and DBOS are both
   MIT, so licence did not rule either out.)

## Conditions for this decision to hold

M9's real engine meets the must-satisfy clause **only when all of these pass against it** (not against
the spike), in M9's permanent suite:

- **(a) Racing workers.** At least 2 worker processes claim from the same set of runs, repeated N times
  (N set by the suite, at least 100 runs per repetition); every step body's `executions` count matches
  what the kill/retry schedule allows, never more.
- **(b) Lease heartbeat.** A live worker renews its lease while a step runs; a test where a live but
  slow step outlasts the lease length shows its body **does not run twice**.
- **(c) Fencing reaches the box and the ledger.** The per-claim fencing token is passed to the box and
  recorded with every ledger write; the ledger **rejects writes carrying a stale token**, tested by
  replaying a write from a superseded claim.
- **(d) Timers.** Wait-until-a-time and approval deadlines wake runs on time, including when the
  wake-up time passed while the platform was down (the run wakes once, after restart).
- **(e) Chaos suite.** Kill the worker at every transition — before the box starts, while it runs, after
  the effect, after the box exits but before the commit, after the commit — each repeated; and restart
  Postgres **mid-step** (not only while the worker is down). Orphaned boxes must be removed by the
  engine (lease-keyed sweeper), not by the test.
- **(f) Mutation controls.** The suite must **fail** against each of these deliberate bugs, or it is not
  measuring: advancing the counter before the box runs; dropping the fenced `pc=` check from the
  advance; `MAX_ATTEMPTS` one higher than configured. Plus the spike's negative control.

- **(g) The operation ledger** (added 2026-10-29 by the architecture document, Ruling (2026-10-29)
  T4 in [`../rulings.md`](../rulings.md)). Not built or exercised in any candidate (*Not measured*), so it
  is a gate of its own: phase 2's suite has an **outcome-unknown test per write/act tool class** (the
  effect happened and the answer was lost; the effect did not happen) and exercises the
  **reconcile-or-wait-for-a-person** path for a tool with no reconcile check. **Fallback for (g):** a tool
  whose class lacks idempotency-key or reconcile support is **disabled for automatic retry** — an unknown
  outcome always waits for a person (M09's "never an automatic retry" rule, contract tests in M09).

**Fallback trigger (measurable).** Switch to the fallback if **(a)–(e) are not all green by the end of
the Phase 2 run-engine milestone**, or if **any of them finds a double execution that cannot be fixed
inside the engine** (i.e. the fix would need a guarantee Postgres row locks and leases cannot give).

**The fallback is Temporal, not DBOS**, because:
- Temporal passed every clause here and its recovery path is the most widely exercised of the three;
  falling back is a move to the most proven option, which is the point of a fallback.
- Its worker held no thread per waiting run, where DBOS's grew with them; DBOS's thread per
  waiting run (cause not established) is the very cost the own engine was chosen to avoid.
- Temporal's own cost — an extra service — is known and measured; it is acceptable as the price of
  a fallback that is only taken when the cheaper option has failed its gates.
- Keeping M9's step interface narrow (claim, run one node, record) keeps the switch possible: an
  activity per node in one generic interpreter workflow, as the spike's `cand_temporal.py` shows.

## How the decision meets each must-satisfy clause

Conditional on the gates above; what was measured is stated against each.

- **Runs survive a platform restart.** Measured once: C1 and C2 — the worker was SIGKILLed and Postgres
  restarted while the worker was down; the runs completed from the stored counter. State lives only in
  Postgres rows. Postgres restarting mid-step: gate (e).
- **Waiting runs hold no box.** Measured: C2, 0 boxes in all 16 samples before and after the restart;
  step 2 ran in a new box. This is the box executor's property (one box per step) as much as the
  engine's; M9's step executor must keep it. I2: 200 waiting runs left the worker at 17 threads /
  39.8 MB, as at idle — no box, no thread, no memory per waiting run.
- **Retries and resumption are exact (no step runs twice by accident).** Measured once: C3, step 2 ran
  exactly twice (one failure, one retry); C1, after a crash between steps 2 and 3, step 2 ran once.
  Step bodies are **at-least-once** (I1). Effects are once only through the ledger, as set out in
  "What exact can mean" above; the re-run in I1's window is governed by the ledger, reconcile and
  "wait for a person", not accidental. Racing workers, slow steps and stale writers: gates (a)–(c).

## Not measured

- **Multiple workers or replicas at once**, lease expiry under a live but slow worker, and the fencing
  token's protection against a stale worker — gates (a)–(c).
- **More than one kill point per clause**, and repetition — gate (e).
- **The operation ledger, "outcome unknown" and reconcile** — not built or exercised in any candidate;
  the effects table only imitates a target that honours idempotency keys.
- **Engine-side orphan-box removal** — the measurement script swept orphaned boxes.
- **Steps longer than the lease.** No lease heartbeat in the spike engine; Temporal ran without
  activity heartbeats.
- **Throughput and scale beyond 200 waiting runs.** No load test; DBOS thread growth beyond 200 is
  extrapolated; its cause was not established.
- **Polling load.** The spike engine polls: 16 threads × 5 claims/s ≈ 80 claim queries/s per idle
  worker. Product code should wake workers with Postgres `LISTEN/NOTIFY` and poll only as a backstop;
  neither cost was measured. Under ADR 0015 (writer contract, rule 5) the wake-up is **not** sent in the
  state transaction: workers and UI hubs are woken through ADR 0015's per-process coalescer after the
  commit (at most one `NOTIFY`-bearing commit per ~20 ms, on its own connection with
  `synchronous_commit=off`). A `NOTIFY` can be lost (a crash between commit and send), so each worker
  keeps **its own backstop poll** for claimable runs; correctness never depends on the wake-up arriving.
- **Timers** (wait until a time, approval deadlines), **cancellation**, **parallel branches**, **merge**,
  **child runs**, **loops over items** and **versioning of in-flight runs** — none built in any candidate.
- **Kubernetes.** Everything ran with Docker on one host. Operational weight on Kubernetes (Temporal's
  Helm chart; DBOS's recovery of a dead replica's workflows — it recovers by executor ID, and how that
  works without its hosted management service was not checked) is judged from the design, not measured.
- **Temporal production setup.** `auto-setup` is a development image; a production install uses the
  server image plus a separate schema tool. Its weight was not measured.
- **Postgres failure during a step**, network partitions, clock skew between workers.
- **The real box and step executor.** The box here is `postgres:16-alpine` running `psql`; the real
  workflow box, its API token and the M5 tool library were not involved.
- **The tightened C2 checks** (WAITING reported; step 2 started after the signal) were added after the
  runs and have not been rerun.

## Consequences

- M9 owns the `runs` table (program counter, status, attempt, lease) plus the operation ledger, in
  the platform's Postgres, and writes run events as ADR 0015 specifies (`run_events`, with the per-run
  sequence counter in `run_seq`). **The sequence counter is not on the `runs` row**: that row carries the
  lease and status and is updated by claims, heartbeats and advances, and putting the counter there
  would make event writes and lease updates contend for the same row lock (ADR 0015, rule 3). No
  workflow service is added to the compose file or the Helm chart — unless the fallback trigger fires.
- **Cross-reference with ADR 0015 (queue and event transport).** This ADR adopts its writer contract
  (rules 1–3 and 5; gate 2 of that ADR): events inserted in the state transaction with no `NOTIFY`;
  wake-ups through the coalescer after the commit; the counter in `run_seq`; workers keep their own
  backstop poll. The `NOTIFY` budget is **shared cluster-wide** with event delivery (ADR 0015,
  Consequences, "Capacity limit"): notifying commits are serialised, so no state transaction of this
  engine may carry a `NOTIFY`, and worker wake-ups count against the same budget as UI events.
- **The engine must kill the box on lease loss or worker death**: a lease-keyed sweeper removes any box
  whose claim is no longer current, and a worker that loses its lease stops its box. The spike relied on
  the measurement script for this.
- **The fencing token goes to the ledger**: every ledger write carries the claim's token and a stale
  token is rejected; the counter-only fencing of the spike is not enough.
- Before re-dispatching a reclaimed step, the engine consults the ledger: completed operations are not
  repeated, "outcome unknown" ones go through reconcile, and tools with no reconcile check put the run
  in "waiting for a person".
- Non-ledgered work (reads, LLM calls) repeats after a crash in the I1 window; that cost is accepted and
  should show in run usage, not be hidden.
- The spike engine's shortcuts are not to be copied: its worker threads die silently on any error other
  than a lost connection, and consumed events are never deleted (a second wait on the same topic would
  be satisfied by the old event). Product code supervises worker threads and consumes events in the same
  transaction that advances the run.
- The gates (a)–(f) and the spike's negative control become **M9's permanent suite**, and their status at
  the end of the Phase 2 run-engine milestone decides whether this ADR stands or the Temporal fallback is
  taken.
