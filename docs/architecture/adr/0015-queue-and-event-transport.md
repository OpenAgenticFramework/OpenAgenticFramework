# ADR 0015: Queue and event transport

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the outbox pattern also carries non-run module events — each module writes its own `outbox` in the
> transaction of the change, read through coalesced `NOTIFY`, backstop poll and cursor, through that
> module's own reader definers (contracts C9, C48, C53; rulings R10, R38); `oaf-orchestrator` serves M9's
> internal API, the public `/v1/runs…` and pending-action operations and the SSE stream, routed by
> M12's gateway (C10; ruling R11).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31), conditional on the gates below** (phase 0 spike, 2026-10-29; revised in fix round 1 the
same day). Evidence: the `event-transport` spike and its `results/`, in the maintainers' private notes, not published.

Scope: the **event** transport (run events to the UI, stored with the run). Work queues and worker
wake-ups belong to ADR 0013; the one place they meet — the cost of `NOTIFY` — is stated here.

### Gates

1. **Listener loss re-measured on a quiet host in Phase 2** (scenario R2, with the
   `deliveries over 1 s` line and the listener's deaf time), as part of the event module's suite, with
   the coalescer at the decided **`synchronous_commit=off`** (run 4's R2 used `on`).
2. **ADR 0013 adopts the writer contract** in "Decision" below (events inserted in the state
   transaction, no `NOTIFY` there, wake-ups through the coalescer, the counter not on `runs`).
3. **Failover handling** (Decision, rule 8) is implemented and tested before any install runs Postgres
   with a promotable replica.
4. **Few writers on few runs at 200/s.** The event module's suite measures 200/s with 2–4 writer
   processes on 1–2 runs, with the coalescer at `off` and transitions batched per rule 4, on the
   target disk. On a loaded host this case held only 100–163/s (`results/smoke-fix1.txt`); it must hold
   ≥ 190/s or rule 4's batching must be shown to bring it there.
5. **Kubernetes** (added 2026-10-29 by the architecture document). The clause "works on one machine and
   on Kubernetes" is measured on the first cluster (phase 6, ADR 0012): the listener connected directly to
   the primary, SSE through the ingress with its buffering and idle timeouts, many API pods.

**Fallback** (added 2026-10-29, Ruling (2026-10-29) T6 in [`../rulings.md`](../rulings.md)): if gates
1–4 are not met in phase 2, measure **Redis Streams**, then **NATS JetStream** (options 2 and 3 above)
against the same clauses, and replace this ADR with the first that passes.

## Question

How do run events (step started, LLM call, tool call, output, error, waiting, resumed; section 6.10)
reach the UI live and get stored with the run, given that the UI is a static build on a different
origin that reconnects (section 6, "Decided: the UI and the backend are deployed separately"), that
the platform already runs Postgres, and that `docker compose up` must stay simple for non-experts?

## Must satisfy (verbatim)

Design section 12: "Live updates to the UI within about a second; events stored with the run; works on
one machine and on Kubernetes."

Task brief: "p95 latency from event written to event received in a browser over SSE/WebSocket ≤ 1 s at
200 events/s; events survive a transport restart because they are stored with the run; runs the same on
one machine and in Kubernetes".

## Options considered

1. **Postgres: a stored `run_events` table + `LISTEN/NOTIFY`**, NOTIFY carrying a pointer, SSE to the UI.
2. **Redis Streams** (stream per run, `XREAD` with a last id), SSE to the UI.
3. **NATS JetStream** (subject per run, durable consumers), SSE or WebSocket to the UI.

Measured in the brief's order, stopping at the first that passes every clause. Option 1 passed, so
options 2 and 3 were **not measured**. Both are an extra service for every install, and neither removes
the Postgres table: "stored with the run" means the events live with the run's other rows (retention,
export, tenant deletion, audit), so a broker would be a second write path in front of the same table,
with a dual-write ordering problem, to buy throughput the measurements show is not needed at the target.

## Measurements

**Host:** a 16-CPU shared dev host, consumer NVMe, Docker 29, `postgres:16-alpine` (PostgreSQL
16.15), `python:3.12-slim` with asyncpg 0.30.0 and aiohttp 3.10.10, everything on one internal Docker
network. Other workloads share the host. `fdatasync` measured 3.7 ms (run 4) and 4.5 ms (run 3). Run 4,
the fix-round run quoted below, started at load average 4.1 and ended at 2.3.

**Instrument:** writer processes at a fixed total rate; 50 SSE clients in 5 processes that parse the
stream like a browser and resume with `Last-Event-ID`; 2 API processes (stand-ins for 2 pods), each with
its own `LISTEN` connection. Latency = client receive time − writer time taken **before** the state
transaction starts. Each scenario prints one `PASS`/`FAIL` per clause:

- `latency`: p95 ≤ 1 s **and** the writers held ≥ 95 % of the target rate;
- `complete`: every client received every id stored for its run, exactly once, ascending;
- `payload`: 20 kB and 1 MB events intact by SHA-256;
- `stored`: every acknowledged event is in the table (and, per-run counter, `seq` is contiguous).

Latency after an API or Postgres restart is printed but **not judged**: it is set mostly by the
client's reconnect delay (0.3 s in the test client; about 3 s in a browser without `retry:`).

### The design measured in fix round 1 (`results/run4.txt`)

Each event is inserted by `insert_event()` **inside the writer's own state transaction** (which also
updates a `writer_state` row standing in for ADR 0013's run state) with **no `NOTIFY`**; the writer
waits for that commit. The per-run counter is in its own `run_seq` table. A **coalescer** in each writer
process then sends at most one `NOTIFY`-bearing commit per 20 ms, on its own connection, carrying every
`run_id:seq` pointer committed since its last one (chunked under 8000 bytes).

| scenario | rate held | p50 | p95 | worst client p95 | max | notifying commits | verdict |
|---|---|---|---|---|---|---|---|
| T1. 2 writer processes, 50 clients on one run | 200/s | 14.6 ms | 28.5 ms | 29.1 ms | 88 ms | 96/s | PASS |
| T2. **16** writer processes, 10 runs | 200/s | 7.1 ms | 11.9 ms | 12.1 ms | 84 ms | 200/s | PASS |
| T3. **32** writer processes, 10 runs | 200/s | 5.5 ms | 15.0 ms | 15.6 ms | 66 ms | 200/s | PASS |
| T4. 16 writer processes, 50 clients on one run | 200/s | 7.8 ms | 19.8 ms | 20.2 ms | 221 ms | 200/s | PASS |
| T5. 16 writer processes, 1000/s, 10 runs | 999/s | 17.6 ms | 31.2 ms | 33.6 ms | 204 ms | 743/s | PASS |
| T6. 32 writer processes, 1000/s, 10 runs | **821/s** | 24.7 ms | 128.4 ms | 236.7 ms | 1241 ms | 718/s | **FAIL (rate)** |
| T7. as T6, coalescer commit `synchronous_commit=off` | 957/s | 27.2 ms | 96.6 ms | 163.1 ms | 1430 ms | 865/s | PASS |

All seven: 50/50 clients complete and in order, payloads intact, every acknowledged event stored with
`seq` contiguous. T1–T6 ran the coalescer with `synchronous_commit=on`; the setting this ADR decides
(`off`, rule 2) was measured in T7 only, and in the shorter smoke runs (`results/smoke-fix1.txt`).

```
=== T3. 200 ev/s, 32 writer processes, 10 runs
  coalescers: 6000 notifying commits for 6000 events (200/s across 32 process(es), notify commit=sync); last notify 0 ms after last write
  published 6000/6000 events in 30.0s (200/s achieved), publisher retries 0; stored rows 6010
  latency write->client: p50 5.5 ms  p95 15.0 ms  p99 18.7 ms  max 65.5 ms  (n=30050)
  per-client p95: best 14.3 ms  worst 15.6 ms
CLAUSE latency          PASS  p95 15.0 ms (<= 1000) with 200/s achieved (>= 190), 50 clients
CLAUSE complete         PASS  50/50 clients got every stored id once, in order
CLAUSE payload          PASS  120 events of 20 kB (+1 of 1 MB) each to 50 clients, 0 corrupted
CLAUSE stored           PASS  6000 acknowledged, all present, seqs contiguous
OVERALL PASS
```

At 200/s spread over 16 or 32 processes each process writes 6–12 events/s, fewer than its 50 windows/s,
so the coalescer sends about one notifying commit per event; it starts merging only when a process
writes faster than one event per window (T1: 96 notifying commits/s for 200 events/s).

**Robustness, same design, 16 writer processes, 10 runs** (`results/run4.txt`):

| scenario | p95 | max | complete | stored | verdict |
|---|---|---|---|---|---|
| R1. every client drops every 3–8 s, resumes by `Last-Event-ID` (188 reconnects) | not judged | | 50/50 | 6000/6000 | PASS |
| R2.1–3. both API processes' `LISTEN` connections killed at t+10 s (load 1.8–2.9) | 17.3 / 12.7 / 12.4 ms | 411 / 59 / 80 ms | 50/50 | all | PASS ×3 |
| R3. API process restarted (50 reconnects) | not judged (16.4 ms) | 725 ms | 50/50 | 6000/6000 | PASS |
| R4. **Postgres restarted** (103 writer retries; listeners deaf 1426–1429 ms) | not judged (19.5 ms) | 1347 ms | 50/50 | 6000/6000 | PASS |

Listener reconnect, from the API logs: `listener connected (#2); deaf for 19–21 ms` in all six kills.

### Negative controls — the instrument can fail (`results/run4.txt`)

```
SELFTEST PASS   (rejects: missing one, missing tail, duplicate, out of order, empty, sparse id skipped)
NC1 publisher NOTIFYs 1.5 s after commit:
CLAUSE latency          FAIL  p95 1438.6 ms (<= 1000) with 44/s achieved (>= 48), 50 clients
NC2 server ignores Last-Event-ID, clients churn:
CLAUSE complete         FAIL  36/50 finished; problems {7: ['563 missing (first [1383, 1384, 1385])'], ...}
NC3 client resumes one event too early:
CLAUSE complete         FAIL  50/50 finished; problems {29: ['2 duplicate(s)', 'out of order'], ...}
NC4 global id allocated at insert time, 16 writers on one run, 0-5 ms of work before commit:
CLAUSE complete         FAIL  50/50 finished; problems {44: ['1 missing (first [102])'], ...} (50 client(s) affected)
CLAUSE stored           PASS  2000 acknowledged, all present
NC4-design, the same load with the per-run counter:
CLAUSE complete         PASS  50/50 clients got every stored id once, in order
NC5 coalescer disabled, backstop poll only:
CLAUSE latency          FAIL  p95 1947.5 ms (<= 1000) with 200/s achieved (>= 190), 50 clients
```

NC4 is the ordering control: id 102 was allocated before id 103 but committed after it, every reader
had already moved its cursor past 102, and the event is stored but never delivered. **Seq order must be
commit order, not creation order**; the per-run counter row, locked from the insert to the commit, makes
it so. NC5 shows the latency comes from `NOTIFY`, not from the 2 s backstop poll.

### NOTIFY payload limit

```
  NOTIFY payload 7999 bytes: accepted
  NOTIFY payload 8000 bytes: REJECTED (InvalidParameterValueError: payload string too long)
  pointer payload used by the design: 46 bytes
```

### Cost of NOTIFY (`results/run3.txt`, `results/run4.txt`)

`append_event` as fast as possible, one event per transaction, writers on separate runs:

```
run 4 (fdatasync 3.7 ms):
  writers= 1: notify    280/s   no-notify    211/s   notify-async   7671/s   batch10   1864/s
  writers= 8: notify    257/s   no-notify   1044/s   notify-async  31309/s   batch10   2486/s
  writers=32: notify    263/s   no-notify   3984/s   notify-async  29942/s   batch10   2764/s
run 3 (fdatasync 4.5 ms, host loaded):
  writers=32: notify    195/s   no-notify   2413/s   notify-async  17430/s   batch10   1712/s
```

Commits that carry data and a `NOTIFY` stay near one per WAL flush **whatever the writer count**
(257–280/s at 3.7 ms in run 4; 122–207/s in runs 1–3, where `fdatasync` was measured once, at
4.5 ms in run 3), while commits without `NOTIFY` share
flushes and scale (3984/s with 32 writers). That shape matches Postgres holding a database-wide lock
across the commit of every notifying transaction (read from its documentation and source; the lock
itself was not observed). The first design — one notifying transaction per event — therefore holds
200/s only when the disk allows: it failed on rate in runs 2 and 3 (116/s, 185/s) and passed in run 4
(p95 16.9 ms) on the faster flush.

Coalescer commits carry only `NOTIFY`. With `synchronous_commit=on` they reached 718–743/s (T5, T6),
above one per flush, but at 32 processes and 1000/s they slowed the writers' own commits to 821/s
(T6). With `synchronous_commit=off` on the coalescer's connection the writers held 957/s (T7).

### First design (superseded), for the record

Runs 1–3 (`results/run1.txt`–`run3.txt`) measured the first design: `append_event` bumping
`runs.last_seq` with `NOTIFY` inside, one event per transaction or 20 ms in-memory batches. Batching
passed every clause in run 3 (200/s p95 301 ms on a loaded host; 1000/s p95 58 ms; 3000/s p95 549 ms)
but conflicts with ADR 0013, see Decision. The real-browser check was made on that server
(`results/browser.txt`): a Chromium `EventSource` on another origin, API restarted, no CORS error,
resumed by `Last-Event-ID`, `1..491` with 0 gaps, 0 duplicates, 0 out of order.

## Decision

**Postgres is the event transport and the event store: a `run_events` table, a coalesced `NOTIFY`
carrying pointers, delivered to the UI over SSE.** No extra service.

### The writer contract (what ADR 0013 must adopt)

1. **An event is inserted in the same transaction as the state change it describes** (`insert_event`),
   and that transaction contains **no `NOTIFY`**. The caller waits for its own commit: **the event is
   durable exactly when the state transaction commits**, and is lost exactly when it rolls back.
2. **After the commit**, the caller hands `run_id:seq` to its process's **coalescer**, which sends at
   most one `NOTIFY`-bearing commit per ~20 ms (it waits out the rest of the window after its previous
   one), carrying every pointer since then, on its own connection with **`synchronous_commit=off`**.
   A `NOTIFY` lost to a crash is covered by the backstop poll (rule 6). Any other consumer of the
   coalescer's notifications needs its own backstop poll for the same reason.
3. **The per-run counter lives in `run_seq`, not on `runs`.** ADR 0013's `runs` row (lease, status,
   counter) is untouched by the event path.
4. **Seq order is commit order within a run.** The `run_seq` row is locked from the insert to the
   commit, so a second writer on the same run waits. Emit events late in the transaction to keep that
   hold short; put several events of one transition in one transaction.
5. **ADR 0013's worker wake-ups go through the same coalescer**, not in the state transaction, because
   they share the same cluster-wide `NOTIFY` budget (Consequences). Since a coalesced wake-up can be
   lost (rule 2), ADR 0013's workers keep **their own backstop poll** for claimable runs.

### The reader side

6. **Each API process holds one `LISTEN` connection** and a per-run hub that reads `seq > cursor` once
   and fans out in memory. While the listener is down, hubs with subscribers poll every 0.25 s; a
   backstop poll runs every 2 s always; after any reconnect (listener or pool) every hub **checks the
   epoch, then catches up or resets** (rule 8).
7. **SSE ids are `<epoch>.<seq>`**, where `seq` is the per-run counter and `epoch` the failover epoch
   (rule 8). The server parses `Last-Event-ID` (and `?after=`) in that form; it resumes after `seq`
   only when the epoch matches the current one, and otherwise sends `event: reset` (rule 8). It
   registers for live events before reading the backlog, drops anything at or below the last `seq` sent,
   sends **`retry: 1000`** at the start of every stream, and allows the UI's configured origin. (The
   spike used the bare `seq` as the id; the epoch prefix is part of gate 3.)
8. **Failover (decided, not implemented or measured; gate 3).** Reads and the listener go to the
   **primary**. An asynchronous replica promoted without the tail can re-issue seqs a client has
   already received. Comparing `max(seq)` with the hub's cursor is **not enough**: writers on the new
   primary may have re-issued seqs up to and past the old cursor before the listener reconnects, and
   the hub would then skip them silently. So the check is on a **failover epoch**, not on seq values:
   - **Epoch source:** an **epoch row bumped by the promotion procedure** (one row, one integer, written
     on the new primary before it accepts writers). `pg_control_checkpoint().timeline_id` is not the
     primary signal: it reports the timeline of the last checkpoint and may lag the actual timeline
     right after a promotion (unverified; not tested). It may serve as a cross-check.
   - **Every hub read checks the epoch** — the live fetch after a `NOTIFY`, the 0.25 s down-poll, the
     2 s backstop poll and the stream backfill — by reading the epoch row **in the same snapshot** as
     the events (a join, or two statements in one `REPEATABLE READ` transaction). The read pool can
     reach a promoted primary before the listener reconnects, so checking only on listener reconnect
     would let a poll stream re-issued seqs under the old epoch or skip those at or below the cursor.
   - **Order:** after any reconnect, of the listener or of a pool connection, the epoch is read
     **before** any catch-up read.
   - **On an epoch change:** the hub discards the rows read, resets its cursor from the table, and ends
     its streams with an `event: reset`; the UI reloads the run from the REST API and resubscribes.
   - **Resuming clients:** a `Last-Event-ID` whose epoch differs from the current one gets the same
     `event: reset` instead of a resume (rule 7).

## How it meets each clause

- **"Live updates to the UI within about a second" / p95 ≤ 1 s at 200 events/s — met under these
  conditions:**
  - **Measured:** with 16 and 32 writer processes over 10 runs, p95 11.9 ms and 15.0 ms (worst client
    12.1 and 15.6 ms); with 50 clients on one run, p95 19.8–28.5 ms (2 and 16 processes, host load 2–4).
  - **Condition — per-run cap:** the `run_seq` lock spans the commit, so **one run is capped at about
    one state transaction per WAL flush** (~267/s at this disk's 3.7 ms, less on a slower or busier
    disk). A run that must emit more events than that per second must batch them per rule 4 (several
    events of one transition in one transaction).
  - **Condition — few writers, few runs:** on a loaded host, 4 writer processes on 2 runs held only
    121–163/s with the coalescer at `on` and 100/s at the decided `off` (`results/smoke-fix1.txt`). The
    clause is therefore **not shown** for that case; it is gate 4.
  - **Staleness after listener loss:** on a clean loss the listener was deaf 19–21 ms and the worst
    delivery delay was 411 ms. For a silent loss the bound is the 0.5 s probe plus its 1 s timeout,
    then 0.25 s polling — **≤ 2 s, derived, not measured**. The derivation assumes the read pool's
    connections are healthy (a failure that takes them down too falls back to client reconnects), and
    the 0.25 s down-poll path itself was **not exercised**: R2's deaf window (19–21 ms) was shorter than
    one poll interval, so catch-up on reconnect delivered the gap.
  - **Lost `NOTIFY`:** bounded by the backstop; NC5 measured a 2.11 s maximum with no `NOTIFY` at all.
- **"Events stored with the run" / survive a transport restart:** the transport is the store. Postgres
  restarted mid-stream: 6000/6000 acknowledged events stored, `seq` contiguous, every client complete
  and in order (R4). API restarts and listener loss lose nothing (R2, R3).
- **Reconnecting client gets missed events in order, no duplicates:** R1, 188 reconnects, 50/50
  complete; the real-browser check across origins. NC2 and NC3 show the check catches a lost and an
  off-by-one cursor; NC4 that it catches an ordering gap.
- **"Works on one machine and on Kubernetes":** one machine needs nothing beyond the platform's
  Postgres. Two API processes stood in for two pods. Kubernetes is not measured; see below.

## Not measured

- **Kubernetes.** No cluster. What differs and how the design copes:
  - **PgBouncer in transaction mode does not carry `LISTEN`.** The listener connects **directly to the
    primary** (or through a session-mode pool); the coalescer's `NOTIFY` may go through either.
  - **Notifications are not replicated** to standbys; the listener must be on the primary.
  - **Ingress buffering and idle timeouts** can stall or cut SSE; the server sends
    `X-Accel-Buffering: no` and a comment every 15 s.
  - **Many pods:** each pod reads each notified run once, so read load grows with pods × active runs.
- **Failover** (rule 8): not implemented, not measured.
- **`retry: 1000`** is sent by the server now; the browser's reconnect delay with it was not re-measured.
- **A silently dead listener** (no TCP reset). Kills here were clean terminations; the ≤ 2 s bound for
  a silent loss is derived.
- **Redis Streams, NATS JetStream, WebSocket**, browser-side latency (different clocks), the HTTP/1.1
  per-origin connection limit, retention at scale, tenant isolation on `run_events` (ADR 0014), and
  the `NOTIFY` queue filling if a listener stalls while connected.
- **The 0.25 s down-poll path** (see the clause section): R2's deaf window was shorter than one
  interval.

## Consequences

- No extra service in `docker compose up`.
- **Capacity limit:** notifying commits are serialised **cluster-wide**, and every component that
  notifies — this event path and ADR 0013's worker wake-ups — shares the same budget.
  - **Data-bearing notifying commits** (a `NOTIFY` in a transaction that also writes) are bounded by
    about **one per fsync of the primary**: 257–280/s at 3.7 ms (run 4), 122–207/s in runs 1–3. This is
    why nothing in ADR 0013 may put `NOTIFY` in a state transaction.
  - **Coalescer commits** carry only `NOTIFY`, at most 50/s per process, so their total is
    min(event rate, 50 × processes). With `synchronous_commit=on` they reached 743/s at 16 processes
    with the writers holding 1000/s (T5) and 718/s at 32 processes with the writers held to 821/s (T6).
    With the decided **`off`** they reached 865/s at 32 processes with the writers at 957/s (T7); no
    ceiling was found for `off` and it is one run.
- Each API pod holds one direct (non-pooled) Postgres connection for `LISTEN`.
- Events for one run are strictly ordered by commit; there is no global order across runs.
- A single hot run is limited to about one state transaction per WAL flush (~267/s on the measured
  disk); a transition that emits many events must insert them in one transaction (rule 4).
- Spike shortcuts that product code must not copy: a non-numeric `Last-Event-ID` raises (HTTP 500)
  instead of returning 400; subscriber queues are unbounded (a slow client grows memory instead of
  being dropped to resume from the table); hubs are never evicted.
- If event volume outgrows one primary, the coalescer is the seam where a broker could be added; the
  table stays the store.
