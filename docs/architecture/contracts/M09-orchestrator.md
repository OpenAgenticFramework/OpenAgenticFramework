# M09 — Orchestrator (contract)

| | |
|---|---|
| Module | M09 Orchestrator |
| Repository | `oaf-orchestrator` (run engine, operation ledger, pending actions, workflow interpreter, diagnostic task); `oaf-box` (the step executor that runs inside a workflow box) (design 8.5) |
| Owning phase | 2 (run engine); 3 (agent runs); 4 (workflow interpreter and step executor) |
| Kind | **Full contract.** The phase 4 sections (*Step work*, section 9) were finished at phase 4 start (2026-11-18, glue#81); each value cites its ruling in [`../rulings.md`](../rulings.md) *Phase 4 start* (`P4S-<n>`) |
| ADRs implemented | 0013 (durable engine), 0015 (event store and SSE), 0014 (dequeue, run credentials, the open bug class), 0020 (internal calls), 0003 (M9 calls the expression library), 0004 (code node: M9 stores and forwards, never runs), 0002 rule 8 (ledger reads `write_act`, idempotency and reconcile from the pinned manifest), 0018 (run-start bundle check), 0006 (sweep-job scheduling and dequeue), 0010 (schema `m09_orchestrator`) |
| Design | 6.6 (child runs, long-lived runs, what engines report), 6.7 (pending actions), 6.8 (who executes a workflow; node semantics; errors; approvals with deadlines), 6.10 (run lifecycle, ledger, events, retention, summary-only runs), 6.9 (per-tenant fairness cap), 8.1 |
| Rulings that bind this module | R1, R3, R6, R7, R9, R10, R11, R12, R13, R14, R16, R17, R20, R22, R25, R26, R31, R33, R38 — the 19 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

## Depends on

Operations this module calls on other modules. `oaf.…` names are definer functions in the `oaf`
schema (M01 section 2), each keyed on its own row (rulings R6, R7). **Every `oaf.…` definer whose
semantic owner is M9** (`claim_run`, `renew_run_lease`, `enqueue_due_waits`, `claim_is_current`,
`claim_expired_runs`, `queue_depth`) reads or writes `m09_orchestrator` rows, so it is **written, tested
and migrated by M9's repository** (`oaf-orchestrator`), after M9's own migrations, by a function owner
whose grants reach only the named `m09_orchestrator` tables; M01's guard pins it by signature and
`test_module_edges` counts it as M9 code, not as an `oaf` → `m09` edge.

| Call | Why |
|---|---|
| `M01.authorize` | every permission check: see, start, cancel, answer (rules 2) |
| `M01.record_run_scope` | before a run is claimable: what its run token will allow, incl. the assistant's on-behalf-of scope (R12), thread and knowledge scopes (R13) and the run's bound **providers** from the version's model and fallback list (`RunScope.providers`, ruling R22) |
| `oaf.enqueue_job()` | make a credentialed start, resume or cancel claimable (ADR 0014) |
| `oaf.claim_run()` | ruling R7: the claim leases the run row (ADR 0013) and mints the run credential through M01's minting contract in the same transaction, **revoking the previous claim's run credential and broker tokens in that transaction** (fix I4); round-robin across tenants within each tenant's cap |
| `oaf.renew_run_lease(uuid, bigint)` | the lease heartbeat by the lease-holding worker: extends the lease and, in the same statement, the expiry of that claim's run credential (*Run credential lifetime* below); refuses a stale fencing |
| `oaf.bound_trigger_target()` (M11's own definer; oaf-kernel#216, oaf-orchestrator#104) | inside `start_triggered_run`, in the start's transaction: the trigger the calling firing credential is bound to, the target its row pins and its `source_node_id`, keyed on that credential's binding alone and holding the trigger row `FOR SHARE` to commit (README A174) |
| `oaf.claim_expired_runs()` | run retention as installation maintenance (ruling R6): claims runs past `retain_until` across tenants, keyed on the run rows; the maintenance worker then deletes their rows and calls `M18.set_owner_expiry` for their files under the claim |
| `oaf.dequeue_job()` | non-run jobs: sweep jobs (ADR 0006 A2), with a `job` credential (ruling R7); never `event` jobs, which the module event worker takes through `oaf.dequeue_event_job(text)` (README A156, amended 2026-11-14) |
| `M01.revoke_run_credential`, `M01.revoke_broker_tokens`, `M03.revoke_minted_for_run` | revoke a run's credentials at run end, **after** `M10.stop_box` has returned (ADR 0014 *Runner*; design 6.10; ruling R1; *Run end* below) |
| `oaf.claim_is_current(uuid, bigint)` | `oaf-runner` asks whether a run's claim (run id, fencing) is still current, keyed on the run row, returning no tenant data (ruling R6; *Depends on* list above; Task 12 names it here) |
| `oaf.queue_depth()` | platform health: queue depth and oldest wait, counts only (aggregate owned by `oaf_fleet`, as `oaf.buyer_health()`; Task 12 names it here) |
| `oaf.enqueue_due_waits()` | timer and deadline wake-ups keyed on the `waits` rows (ruling R6; gate (d) of ADR 0013) |
| `oaf.enqueue_sweep_jobs()` | schedule live-tenant file sweeps (ADR 0006 rule 9, A3) |
| `m09_orchestrator.on_tenant_lifecycle(uuid)` (M9's own definer) | applies `tenancy.tenant.*` events as installation maintenance, keyed on M2's outbox row, whose tenant and type it reads through M2's `m02_tenancy.tenant_lifecycle_event(uuid)` (event-consumer rule; R38; section 4 *Consumed*) |
| M9's own event definers (fix round 2, rulings R33, R38) | `m09_orchestrator.read_outbox(bigint, int)` and `m09_orchestrator.read_run_events(bigint, int)` (owners `m09_orchestrator_outbox_reader` and `m09_orchestrator_run_events_reader`, each `NOLOGIN BYPASSRLS` with `SELECT` on that one table only): ids, types, `run_id` and run kind after a cursor, never a payload; `m09_orchestrator.enqueue_event_job(uuid, text)` (owner `m09_orchestrator_event_jobs`: `SELECT` on `run_events` and `outbox`, `EXECUTE` on `oaf.enqueue_event_job_row`): one `job` per consumer and event, tenant from M9's own row. They replace fix round 1's generic `oaf.read_outbox` / `oaf.enqueue_event_job`, which read M9's tables from `oaf` |
| `m09_orchestrator.run_committed(uuid)` (M9's own definer; fix round 4; minor m4-1) | owner a minimal M9 role with `SELECT` on `runs` only, executable only by the owner of M11's `oaf.firing_outcome`: whether the run with that pre-allocated id exists, a boolean (*Triggered starts*) |
| `M06.approval_view`, `M08.approval_view` | fix round 2, ruling R26: at the creation of an `assistant_change`, the content hash of the draft at the confirmed revision and the platform-rendered diff the approver sees (M08 from phase 4) |
| `M06.get_frozen`, `M06.get_test_snapshot`, `M06.current_published`, `M06.open_thread` | frozen agent definition for an agent run (8.1), or the test snapshot of a test run; a pinned child; the run's memory thread |
| `M06.load_conversation`, `M06.append_turns` | slices 3 and 4 (amended 2026-11-12, S30-2): M9 reads a thread's turns into the run's spec and appends a succeeded run's turns, on the engine's behalf (*Slices 3 and 4 additions*) |
| `M08.get_frozen`, `M08.get_test_snapshot`, `M08.current_published` | frozen graph for a workflow run (8.1), or a test snapshot; quick agents' definitions from the frozen graph — phase 4 |
| `M08.ExpressionLibrary.evaluate`, `.render` — the kernel expression library (an import, not a call) | edge mappings and branch conditions, in the orchestrator process (ADR 0003) — phase 4 |
| `M15.get_assistant_definition` (amended 2026-11-20, glue#377) | the definition of an `assistant` run — prompt, platform-provided tools, memory binding, limits and the provider recorded at run start — read at every claim before `M10.start_box`, where an agent run's claim reads `M06.get_frozen`; with the claim's own run credential. Its `tool_pins` (amended 2026-11-20, oaf-orchestrator#6) become the run's `RunPins.packages` and the box's `BoxSpec.packages` |
| `M07.get_engine` | which events an engine supplies, whether it can resume a session, its box image (6.6) |
| `M05.describe_tool`, `M05.package_mounts`, `M05.route_specs` | `write_act`, idempotency, reconcile and outside-result marking of a pinned tool (ADR 0002 rule 8); a box's packages and connection routes |
| `M05.ApprovalPolicy.approval_required` (kernel function) | the **one** approval gate, in `begin_operation` (6.5) |
| `M04.get_provider_route` | the run's provider routes for `BoxSpec` (ruling R3): route and provider id only — the key is fetched per request by the broker through `M03.credential_for_broker_provider` (ruling R22) |
| `M10.start_box`, `M10.stop_box`, `M10.attach_box`, `M10.get_box` | box lifecycle; `stop_box` is always called with the claim's run credential before that credential is revoked |
| `M10.snapshot_workspace` | pausing a long-lived run: the workspace saved as a file of the run, with the claim's run credential, **before** `stop_box`; resumed with `BoxSpec.workspace_snapshot` (amended 2026-11-18, oaf-kernel#175) |
| `M18.set_owner_expiry`, `M18.delete_owner_files`, `M18.sweep_tenant`, `M18.store_file` | run retention of files, sweep jobs, outputs over 10 MB, workspace snapshots |
| `M14.verify_for_run` | the run-start bundle check (ADR 0018) — phase 5 |
| `M04.get_run_spend` | per-run usage for the run view, and a run tree's total as the sum over the run and its children (amended 2026-11-18, oaf-kernel#173); the broker is the source of record (ADR 0001 rule 7) |
| `M13.record_audit` | audit of every change (rules 3) |
| `M13.raise_alert` | "a workflow fails" alerts (6.13); M13 also consumes `run.run.failed` |
| `M13.notify_pending_action` | a pending action sent to its recipients' channels (6.13) — phase 4 |

## 1. Owns

Schema `m09_orchestrator` (ADR 0010 point 2). Every table carries `tenant_id`, has RLS enabled and
forced with one pinned policy (ADR 0014), and keys are composite `(tenant_id, id)` inside the module.
No foreign key leaves the schema. Tables that hold publisher-managed data carry `installation_id`.

**Tables whose pinned policy admits the `job` credential** (ruling of 2026-10-29, extending ADR 0006
A2; for Task 12): `runs` (a trigger firing's job creates a run and counts the trigger's non-terminal
runs for `max_running`), `run_seq` and `run_events` (that start's `run.run.queued`), `waits` and
`pending_actions` (the deadline job enqueued by `oaf.enqueue_due_waits()` applies a deadline outcome),
`outbox`. An **alert rule's bound job** (glue#372, P4S-40) is admitted on `runs`, `run_seq`,
`run_events` and `run_idempotency` for its one `start_run`, as a firing's is on the first three.
No other M9 table admits `job`; a run's own work uses its `run` credential.

| Table | Holds |
|---|---|
| `runs` | One row per run: id, kind (`agent`, `workflow`, `diagnostic`, `system`), pinned definition reference (kind, id, version), `parent_run_id`, `root_run_id`, `awaited`, trigger reference (kind, id, firing key, and `node_id`, the trigger node the run started at, present only when the trigger names one; oaf-orchestrator#104), starting actor, status, status reason, failing step, limit hit, **program counter** (for a workflow run, a `jsonb` frontier, P4S-16), **attempt, lease owner, lease expiry, fencing generation** (ADR 0013), `test`, `summary_only`, `long_lived`, `untrusted_input_seen`, limits, runner labels, input (null when summary-only), output (null when summary-only), `started_at`, `ended_at`, `retain_until`, `installation_id`. **No event counter here** (ADR 0013 Consequences; ADR 0015 rule 3). Slices 3 and 4 add `thread_id` (nullable), `thread_append_pending` (default false) and `conversation` (the capped turns loaded at start) (amended 2026-11-12, S30-2) |
| `run_seq` | The per-run event counter, one row per run, locked from insert to commit (ADR 0015 rules 3–4) |
| `run_events` | Stored run events: `(tenant_id, run_id, seq)` key, type, time, actor, payload, schema version (ADR 0015) |
| `event_epoch` | One row, one integer: the failover epoch, bumped by the promotion procedure before the new primary accepts writers (ADR 0015 rule 8). Not a tenant table: no `tenant_id`, readable by the application roles, writable only by the promotion procedure |
| `steps` | One row per step execution: run, node id (workflows) or engine step, item index, attempt, status, timing, tokens, retries, error; input and output (null when summary-only) or a file reference. Phase 4 adds `port` (the output port a platform node chose, nullable) and `skip_reason` (nullable; the four reasons of `run.step.skipped`) (P4S-16) |
| `run_inputs` | Long-lived runs' input queue: run, sequence number, payload (null after handling when summary-only), received, handled (6.6) |
| `waits` | What a waiting run waits for: kind (`pending_action`, `timer`, `child`, `event`, `input`, `runner`), wake time, target id, resolved. A `runner` wait (glue#42) has no wake time: it ends when a remote runner takes the job, not at a time anybody can name |
| `operation_ledger` | One row per write/act call: idempotency key (unique per tenant, derived from run, step, item), tool pin `(package, version, tool schema version)`, intent (its `args_digest` included, kept when summary-only; amended 2026-11-18, oaf-kernel#176), state (`intended`, `succeeded`, `failed`, `outcome_unknown`, `reconciled`), result (null when summary-only), **fencing generation of every write** (ADR 0013 condition (c)), times |
| `pending_actions` | id, kind (`tool_approval`, `workflow_approval`, `form`, `assistant_change`, `unknown_outcome`), run and step (nullable for `assistant_change`), **creator** (`created_by_kind`: `run` or `session`/`api_key`/`delegation`; `created_by_subject`: the person or key, null for a run creator; **`created_by_user`**: the person behind a person creator's credential, from M01 A170, null for a run creator and wherever A170 answers null, amended 2026-11-17, oaf-orchestrator#61; `created_by_run`), ledger key (for `tool_approval` and `unknown_outcome`), **`confirms`** (for `assistant_change`: the one call it allows — `operation_id`, target kind and id, **the draft `revision` and its `content_hash`**, ruling R26) and `used_at`, **`change_diff`** (for `assistant_change`: the diff rendered by the target's module at that revision, R26), subject and description, form schema, deadline, deadline outcome (`reject`, `approve`, `fail_run`; **never `approve` for a run-created action**, R25), status (`open`, `approved`, `rejected`, `expired`, `cancelled`), answering actor and its credential kind (`answered_by_kind`: `session`, `api_key`, `delegation`, `approval_link`, `deadline`, or `setting` — an assistant run's `assistant_change` answered by the workspace's *act without asking* setting, actor the admin who turned it on; amended 2026-11-27, OpenAgenticFramework#572; or by a build conversation's waiver, actor the conversation's user; amended 2026-11-27, OpenAgenticFramework#591), comment, form values, answered time |
| `run_settings` | Per tenant: retention days (default 30, 6.10); `item_reference_threshold_mb` (default 10, 1..100, phase 4; P4S-17) |
| `run_threads` | Slices 3 and 4 (amended 2026-11-12, S30-2): `(thread_id primary key, tenant_id)`, one row per M06 thread a run has used; the row M9 locks for every run transition that touches that thread. M9's alone: it holds no thread data |
| `run_idempotency` | Slices 3 and 4 (amended 2026-11-12, S30-3): `(tenant_id, caller, key, body_digest, run_id, created_at)`, unique on `(tenant_id, caller, key)`; `startRun`'s `Idempotency-Key`, kept 24 hours |
| `run_cap_default` | Installation scope, no `tenant_id`: the installation default for the per-tenant cap on runs going at once (6.9) |
| `run_cap_overrides` | Installation scope: per-tenant cap set by the operator (`setWorkspaceRunCap`, allow-listed under ruling R9); read by `oaf.claim_run()` |
| `outbox` | Non-run module events (pending actions with no run; ruling R10). Run events stay in `run_events` |

Runs are made claimable through `oaf.jobs` rows (owned by the `oaf` authority schema, M1), never by a
table of this module that another module writes.

## 2. Internal interface

Python `Protocol`s in `oaf-kernel` (`oaf_kernel.contracts.m09_orchestrator`; the contract's earlier `oaf_kernel.contracts.m09` is corrected, ruled 2026-11-03 (run-ahead), oaf-kernel#20). Every tenant-scoped operation takes
the caller's `TenantContext`; none takes a tenant id (rules 1). Internal HTTP paths are
`/internal/m09/v1/…` (ADR 0020 point 2). "Kinds" lists the credential kinds accepted on whose behalf;
"Callers" lists the service identities allowed.

### Models (summary)

- `DefinitionRef(kind: Literal["agent","workflow","quick_agent","diagnostic","assistant","system"], id: str,
  version: int | None, test_snapshot_id: str | None = None, node_id: str | None = None,
  system_task: Literal["knowledge_ingestion"] | None = None)` — `version` is required for a published run,
  **except for `kind="agent"`, where it may be omitted and means `M06.current_published`, resolved and
  stored on the run at queue time** (amended 2026-11-13, P3S-17, plan Gap 10);
  a test run names an immutable **test snapshot** of a draft instead (`version=None`,
  `test_snapshot_id`, `test=True`; M06/M08 freeze it, M9 fetches it with `get_test_snapshot` at every claim,
  so a resume never runs a later draft). `quick_agent` is a workflow's inline agent: `id` and `version`
  name the workflow version (or `test_snapshot_id` its snapshot) and `node_id` the node. `assistant` is M15's platform-shipped
  definition (started by `oaf-api` for M15 with the user's session, ruling R12); `system` with
  `system_task="knowledge_ingestion"` names an agent draft's ingestion run (ADR 0005 rule 7).
- `StartRunRequest(definition, input: dict, test: bool = False, parent: ParentLink | None,
  thread_key: str | None, conversation_id: str | None, idempotency_key: str,
  untrusted_input: bool = False)` — `conversation_id` (M15's
  conversation) is set only for `assistant` runs and becomes the engine's `assistant_conversation`
  memory binding; `ParentLink(run_id, awaited: bool, node_id: str | None)`. `untrusted_input` is
  additive (amended 2026-11-12, S30-3; *Slices 3 and 4 additions*).
- `Run(id, kind, definition, status, status_reason, failed_step, limit_hit, parent_run_id,
  root_run_id, awaited, trigger, started_by: Actor, test, summary_only, long_lived,
  untrusted_input_seen, input | None, output | None, data_kept: bool, started_at, ended_at,
  thread_id: str | None = None)` — `thread_id` is additive (amended 2026-11-12, S30-2): the M06 thread
  the run continues, or `None`. `Run` has **no usage field** (amended 2026-11-18, oaf-kernel#173): a
  run's usage is M04's, and the total of a run tree is the sum of `M04.get_run_spend` over the run and
  its children, which M9 computes through M04's internal `get_run_spend` declaration.
- `RunSummary(id, kind, definition, status, trigger_id, parent_run_id, test, started_at, ended_at,
  started_by: Actor)`: one `listRuns` row. `started_by` is required and is the same value `getRun`
  returns in `Run.started_by`, with the same visibility (amended 2026-12-17, oaf-kernel#50).
- `RunFilter(agent_id, workflow_id, trigger_id, status, parent_run_id, started_after, started_before,
  definition_kind: Literal["agent","workflow","assistant"] | None = None, started_by: str | None = None)`:
  the `listRuns` query. `definition_kind` and `started_by` are additive and off by default (amended
  2026-12-17, oaf-kernel#50).
- `RunStatus = Literal["queued","starting","running","waiting","succeeded","failed","cancelled","timed_out"]`.
- `StepId = str` — a step row's id.
- `Step(id: StepId, run_id: str, seq: int >= 1, node_id: str | None, parent_step_id: StepId | None,
  item_index: int | None, attempt: int >= 1, status: StepRowStatus, node_finished: bool, port: str | None,
  outputs: dict[str, ItemsSummary | FileRef] | None,
  skip_reason: Literal["no_items","branch_not_taken","upstream_skipped","already_responded"] | None,
  started_at: datetime | None, ended_at: datetime | None)` — one row of `listRunSteps` (`Page[Step]`;
  amended 2026-11-19, glue#356, oaf-kernel#223). `item_index=None` is the **node row** (one per node per
  attempt); an integer is that item's row. `node_id` is `None` for an agent run's engine steps.
  `parent_step_id` is `None` on a node row and, on an item row, the `id` of the node row it belongs to
  (amended 2026-11-19, round 1), so item rows group under their node row even when `node_id` is `None`.
  `seq` is the row's position in the run: a per-run sequence, strictly increasing, assigned once when the
  row is inserted and never changed when its status, outputs or times change (round 1).
  `node_finished` is set on the node row only, and is `True` only once every activation of the node has
  ended; it is always `False` on an item row. `port` is the output port a platform node chose, else
  `None`. `outputs` maps each output port to its items or to a file; it is `None` when the run is
  summary-only, and on a row that has not ended. `skip_reason` is the `run.step.skipped` reason, set only
  when `status="skipped"`. `started_at` is `None` while `queued`; `ended_at` is `None` until the row ends.
- `StepRowStatus = Literal["queued","running","waiting","succeeded","failed","skipped","cancelled"]`.
- `ItemsSummary(count: int >= 0, items: list[Item] | ItemsRef)` — one port's output on a `Step` row:
  how many items, and the items inline or, over the item-reference threshold, by reference (the same
  rule as `StepResult.outputs`; `Item`, `ItemsRef` and `FileRef` are defined in *Step work* below).
- `RunEventIn(type, payload, schema_version=1)`; `RunEvent(id, seq, epoch, run_id, type, time, actor, payload, schema_version)`.
- `EventCursor(epoch: int, seq: int)` — the SSE id `<epoch>.<seq>` (ADR 0015 rule 7).
- `OperationIntent(run_id, step_id, item_index, tool: ToolPin, fencing: int, args_digest: str,
  proposed_call: ProposedCall | None = None)` — `proposed_call` (amended 2026-11-23,
  oaf-orchestrator#135) is the call the engine is asking to make, `ProposedCall(schema_version: int,
  input: dict)`. **The digest alone is not enough to re-issue a call**, which is what made an approval
  unusable: see *An approval carries the call it gates* below. `None` from an engine that has not been
  taught to send it, and from any call for which approval is off;
  `LedgerDecision(key, action: Literal["proceed","return_result","reconcile","await_approval","rejected","refused_stale"], entry, pending_action_id: str | None)`.
- `PendingActionCreate(kind, run_id | None, step_id | None, subject, description, form_schema | None,
  deadline | None, deadline_outcome | None, confirms: ConfirmedCall | None)` — `confirms` is required for
  `assistant_change` (`ConfirmedCall(operation_id, target_kind, target_id, revision)`; M9 adds
  `content_hash` and `change_diff` from the target module's `approval_view`, never from the request, R26);
  a run-created action may name only `reject` or `fail_run` as its deadline outcome, and a run's
  `workflow_approval` takes its outcome from the pinned node — for the diagnostic task, which has no graph, from
  its stored input (P2-G3) — never from the request (R25); `tool_approval` and
  `unknown_outcome` are created only by `begin_operation`, never through this call; `PendingActionAnswer(decision: Literal["approve","reject","submit"], comment | None, form_values | None)`.
- `RunPins(definition, packages: list[PackagePin], image_versions, expression_language_version | None)`.
- **Shared pins (kernel module `oaf_kernel.contracts.m09_orchestrator`)** (ruled 2026-11-03 (run-ahead), oaf-kernel#20):
  `BoxState = Literal["started","exited","lost"]` (a report to M9, not a box status); `PackagePin(package: str,
  version: str, identity_digest: str | None)`; `ToolPin(package: str | None, package_version: str | None,
  tool_id: str, schema_version: int, identity_digest: str | None)` (the phase 3 plan's shape). M10 and phase 3
  import these and never redefine them. `StepAssignment`, `StepResult`, `Item` and their parts are defined in
  *Step work* below (phase 4 start, P4S-18); they replace the `extra="allow"` placeholders of phase 2.
- **Field lists** (ruled 2026-11-03 (run-ahead), oaf-kernel#20): `EventBatch(items: list[RunEvent], reset: bool)`;
  `RunInputAck(seq: int >= 1)`; `RunInput(seq: int, payload: dict)`; `RunSettings(retention_days: int 1..365, item_reference_threshold_mb: int 1..100 = 10)` (the second field
  additive at phase 4, P4S-17; out of range is `request.validation`, never `run_settings.retention_out_of_range`);
  `QueueHealth(depth: int >= 0, oldest_wait_s: float | None)`; `TriggerLimits(max_running: int 1..1000 = 10,
  max_starts_per_minute: int 1..6000 = 60)`; `TriggeredRunRef(run_id: str, created: bool)`;
  `TriggerResponse(status: int, headers: dict[str, str] = {}, body: Any)` — `headers` is additive
  (amended 2026-11-19, glue#362, oaf-kernel#232) and carries the webhook reply's headers, **names
  lower-cased**, from the allow-list `content-type`, `cache-control` and nothing else (the same two the
  respond node's `headers` setting allows, M08 section 2 *catalogue*). An HTTP field name is
  case-insensitive, so the allow-list is compared and stored lower-cased and `Content-Type` from a
  mapping is the same header as `content-type`. Anything outside it is **dropped, never rejected**: the
  mapping is tenant-authored, and failing a run over a header the reply does not need would turn a
  cosmetic mistake into an outage. The **name alone** decides, so a `Set-Cookie` costs the reply nothing
  whatever its value is; a value is read only for an allow-listed name, and then only to drop one that is
  not an HTTP field value (visible ASCII, space and tab), because a value carrying CR or LF would write
  back into the reply the very headers the allow-list exists to drop. A reply that names no header
  carries none, which is the reply this type carried before the field. The filter runs when a
  `TriggerResponse` is **built**, so whoever writes the reply out applies it again at that boundary: a
  `model_copy(update=…)` and a mutation of `headers` in place both bypass validation, and that hop is
  where a header reaches a real response. `LedgerEntry(key, run_id, step_id, item_index, tool: ToolPin,
  state: intended|succeeded|failed|outcome_unknown|reconciled, fencing, result, error, created_at, updated_at,
  args_digest: str | None = None, proposed_call: ProposedCall | None = None,
  change_risk: ChangeRisk | None = None)` — `args_digest`
  (amended 2026-11-18, oaf-kernel#176) is the `OperationIntent.args_digest` the entry was recorded
  for; metadata, not *data*, so kept for a summary-only run; `None` only from an implementation that
  has not stored it yet; `proposed_call` (amended 2026-11-23, oaf-orchestrator#135) is the stored
  call, served **only by `getOperation`**, and only for an entry that is `intended` and still
  **gated** — `gate_action_id` set, that action `approved`, and `used_at` null — so M9 holds an
  approval nobody has spent. `None` everywhere else: from `listRunOperations` always (see below),
  and for a summary-only run, where it is **data** and nulled as the run's input and output are;
  `change_risk` (amended 2026-11-27, OpenAgenticFramework#597) is what the gate stored for an
  assistant run's change of a target that has ever been published, served by `getOperation` (the
  write boundary reads it) and `None` for every other entry:
  `ChangeRisk(revision: int ≥ 1, changes: list[ChangedElement] (at least one), target: str | None = None,
  waived_by: "setting" | None = None, approved_by_kind: AnsweredByKind | None = None)`, with
  `ChangedElement(element, value, risky)` as M06 declares it; `target` (amended 2026-11-28) is the
  `agt_…` / `wf_…` id the call names, and the write refuses an entry without it; `waived_by` and
  `approved_by_kind` are never both set, and `authorises()` is true for a `waived_by: "setting"`
  entry or one approved by `session`, `api_key` or `approval_link`;
  `OperationOutcome(state: succeeded|failed|outcome_unknown|reconciled, result, error)`; `PendingAction` carries
  every section 1 `pending_actions` column under the same names, `tool_id`, and `proposed_call`
  (*Amendments (2026-12-25, OpenAgenticFramework#27)*); filters and summaries use the section 3 query
  parameters. Limits: run cap default 10, installation maximum 1,000; an event payload is at most 65,536 bytes
  of JSON (`run.event_too_large`).

### Runs

```python
class Runs(Protocol):
    async def start_run(self, ctx: TenantContext, req: StartRunRequest) -> Run:
        """Create a run (queued) and make it claimable; the same idempotency key returns the same run."""
        # Kinds: session, api_key, run (pinned children only), run (on-behalf-of: a test run through M06/M08,
        # started for the on-behalf-of user), delegation. Callers: oaf-api (M6, M8, M12, M13, M15).
        # The on-behalf-of test run (amended 2026-11-25, oaf-orchestrator#140) is admitted only through
        # the internal door (OrchestratorInternal.start_run), only from an assistant run started by a
        # user, and only for kind agent, test, a test_snapshot_id and no parent, version, node, system
        # task or thread_key. It is a root run whose started_by is the on-behalf-of user, authorised as
        # agent.test for that user while serving startAgentTestRun. The same request through the public
        # startRun, or from any other run, is a child start and answers run.child_not_pinned.
        # job (amended 2026-11-20, glue#372, P4S-40): only a job bound to an alert rule (M01
        # bound_source_kind = "alert_rule"), for M13's delivery of an alert whose channel is a
        # workflow. The binding admits, never the kind: the request's definition must be kind
        # "workflow", its id the workflow the binding's rule targets (read from the credential's
        # bound_scope, never from the request), and its version the one M08.current_published
        # answers now for that workflow; the run is created in the credential's own tenant. Any
        # other workflow, version or definition kind, a test run, a thread, a parent run, a job
        # bound to anything else and a plain job are auth.forbidden, checked before the definition
        # is looked up, and before the idempotency key is claimed, so a replayed key never returns a
        # run the binding does not allow. M9 asks M01.authorize for workflow.run on that workflow
        # (M08 section 3), reads the frozen version under the same credential (M08 get_frozen), and
        # records the run's scope under it (M01 record_run_scope).
    async def get_run(self, ctx: TenantContext, run_id: str) -> Run:
        """One run, if the caller may see it (6.1 "who sees a run")."""
        # Kinds: session, api_key, run (own, and its own awaited children), run (on-behalf-of), delegation.
        # Callers: oaf-api (M6, M8, M18), oaf-orchestrator.
    async def list_runs(self, ctx: TenantContext, filters: RunFilter, page: PageParams) -> Page[RunSummary]:
        """Runs in the tenant, filterable by agent, workflow, trigger, status, parent, time,
        definition kind and starter."""
    async def cancel_run(self, ctx: TenantContext, run_id: str, reason: str | None) -> Run:
        """Cancel a run and its awaited children; its box is destroyed."""
    async def list_run_steps(self, ctx: TenantContext, run_id: str, page: PageParams) -> Page[Step]:
        """A run's step rows, for the run view (listRunSteps), in seq ascending; the cursor is the last
        returned row's seq, and a page holds the rows with seq greater than it. A row inserted while a
        client is paging gets a higher seq than every row already inserted, so it comes after the cursor
        and none is skipped or listed twice, live run or not. A row's later status change does not move
        it; a client follows run events, or lists again from no cursor, for that. The client groups item
        rows under their node row by parent_step_id. A summary-only run's rows carry outputs=None.
        Amended 2026-11-19, glue#356 (round 1: seq and parent_step_id)."""
        # Kinds: session, api_key, delegation (who may see the run, 6.1). Callers: oaf-api.
    async def send_input(self, ctx: TenantContext, run_id: str, payload: dict, event_key: str | None = None) -> RunInputAck:
        """Queue input for a long-lived run; acknowledged with its sequence number (6.6). Phase 4 (P4S-19):
        with `event_key`, input for a workflow run waiting at a logic.wait node whose resolved event key is
        exactly that key; it resumes the run. A workflow run not waiting on that key answers
        run.not_long_lived, as a run that takes no input does today."""
    async def list_inputs(self, ctx: TenantContext, run_id: str, fencing: int, after_seq: int) -> list[RunInput]:
        """Inputs after a sequence number, for the run's own box at the current claim; a stale fencing is
        refused with run_operation.stale_fencing. Kinds: run (own run only). Callers: oaf-orchestrator."""
    async def cancel_runs_of(self, ctx: TenantContext, kind: Literal["agent","workflow"], id: str) -> int:
        """Cancel every queued, running or waiting run of an agent or workflow (any version); M6/M8 "stop"."""
        # Kinds: session, api_key. Callers: oaf-api (M6, M8).
    async def export_runs_for_tenant(self, ctx: TenantContext) -> AsyncIterator[RunExportRecord]:
        """M02's owner export (6.2): run history; summary-only runs export only their summary."""
        # Kinds: session (owner). Callers: oaf-api (M2).
    async def queue_health(self) -> QueueHealth:
        """Platform health: queue depth and oldest wait, counts only (aggregate oaf.queue_depth())."""
        # Kinds: none (installation scope). Callers: oaf-api (M13).
    async def get_run_pins(self, ctx: TenantContext, run_id: str) -> RunPins:
        """The versions a run is pinned to; used by M10 (box start) and M18 (installation objects)."""
        # Kinds: run (own run), session, api_key. Callers: oaf-runner, oaf-api (M18; M15 for its own run's
        # release_generation, amended 2026-12-09, OpenAgenticFramework#33).
```

### Events

```python
class RunEvents(Protocol):
    async def append_events(self, ctx: TenantContext, run_id: str, fencing: int, events: list[RunEventIn]) -> list[RunEvent]:
        """Store events of the caller's own run in one transaction, then hand pointers to the coalescer;
        refuses a stale fencing (run_operation.stale_fencing), so a box of a superseded claim cannot end the run."""
        # Kinds: run (own run only). Callers: oaf-orchestrator (the box's public call, routed there by M12, R11).
    async def read_events(self, ctx: TenantContext, run_id: str, after: EventCursor | None, limit: int) -> EventBatch:
        """Events after a cursor, epoch read in the same snapshot; `reset=True` on an epoch change."""
```

Inside `oaf-orchestrator`, every state transition writes its events with `insert_event` **in the
state transaction, with no `NOTIFY`**, and hands `run_id:seq` to the per-process coalescer after the
commit (ADR 0015 rules 1–2, 4–5). This is the writer contract every M9 code path follows; it is not a
cross-module call.

### Box reports (called by M10)

```python
class BoxReports(Protocol):
    async def report_box_state(self, ctx: TenantContext, run_id: str, fencing: int, state: BoxState, reason: str | None) -> None:
        """The box started, exited, or was lost (crash, runner offline); a stale fencing is refused."""
        # Kinds: run. Callers: oaf-runner.
    async def claim_is_current(self, run_id: str, fencing: int) -> bool:
        """Whether a run's claim at this fencing generation is still current; for M10's box sweeper."""
        # Kinds: none (no tenant data returned; a definer keyed on the run row). Callers: oaf-runner.
```

### Operation ledger

```python
class OperationLedger(Protocol):
    async def begin_operation(self, ctx: TenantContext, intent: OperationIntent) -> LedgerDecision:
        """Record intent before a write/act call (persist before notify); decide proceed, return, reconcile or wait."""
        # Kinds: run (own run). Callers: oaf-orchestrator (box calls, R11). Refuses a stale fencing (ADR 0013 (c)).
    async def complete_operation(self, ctx: TenantContext, key: str, fencing: int, outcome: OperationOutcome) -> LedgerEntry:
        """Record the result, a failure, `outcome_unknown`, or a reconcile result."""
    async def get_operation(self, ctx: TenantContext, key: str) -> LedgerEntry:
        """One ledger entry of the caller's own run."""
        # Kinds: run (own run). Callers: oaf-orchestrator; oaf-api (M06's and M08's write
        # boundary reads change_risk, amended 2026-11-28, OpenAgenticFramework#597).
```

`begin_operation` rules (design 6.10, 6.5; ADR 0013, ADR 0002 rule 8):
- The key is derived by M9 from `(run, step, item)` and is the same on every retry of that step; the
  box never chooses it. A tool that accepts an idempotency key receives it.
- An `intended` entry left by a crash, timeout or lost box becomes `outcome_unknown`. Before any
  retry: if the pinned tool has a reconcile operation the decision is `reconcile`; if it has none, the
  decision is `await_approval`, an `unknown_outcome` pending action is created and the run waits for a
  person. Never an automatic retry.
- **`outcome_unknown` is one state, however the entry reached it** (amended 2026-11-28,
  OpenAgenticFramework#629): the rule above names an `intended` entry a crash, timeout or lost box left
  behind, and it holds for an entry a box **completed** `outcome_unknown` — `reconcile` when the pinned
  tool has one whose "not found" can be believed, otherwise `await_approval` with an `unknown_outcome`
  pending action, and never `proceed`, until a reconcile reports the effect never happened, or a person
  approves that action, and either puts the entry back to `intended`. "Not found" cannot be believed
  while the claim that made the call is the one asking and the tool takes no idempotency key: the call
  may still be in flight, so a person is asked even though the tool has a reconcile operation. This is a clarification, not a change: it is written down because the engine was the half
  that was wrong (it recorded such a write `failed`, so no entry ever reached this rule), and a rule
  stated only for the sweeper's entries reads as if a box's own were somebody else's problem.
- **What a person's answer to an `unknown_outcome` action does** (plan gap G29; written down with the
  bullet above): this is how an entry whose tool has no reconcile operation is resolved, and it never
  stays blocked once answered. **Approve** means "send it again", once: the answer resumes the run under
  a new claim, that claim's next `begin_operation` for the `(run, step, item)` spends the approval, puts
  the entry back to `intended` under its fencing and answers `proceed`; a later unknown outcome of the
  same entry is a new question with a new action. **Any other answer** (reject, or a deadline that
  rejects) means "do not send it again": every later `begin_operation` for that `(run, step, item)`
  answers `rejected`, the engine or step executor reports it as a tool error, and the entry stays
  `outcome_unknown` — nobody established that the effect did not happen, so M9 does not record it
  `failed`, and no reconcile or `complete_operation` overwrites it. The run itself goes on.
- **A file output is made again, not asked about** (amended 2026-11-28, OpenAgenticFramework#655). `output.write_file` and
  `output.artifact` have no reconcile and need none: their write carries the entry's key to M18 as its
  `write_key`, and M18 stores one file per key. An `outcome_unknown` entry of one of these two pins,
  however it reached that state and whichever claim made the call, goes back to `intended` under the
  current fencing and the decision is `proceed`; no `unknown_outcome` pending action is created. An entry
  that already has one (created before this rule) is still decided by its answer.
- **What a reconcile result does** (amended 2026-11-03, P2-G18): the box reports it with
  `complete_operation`. **Found** → the entry becomes `reconciled` with the result, and the next
  `begin_operation` for that `(run, step, item)` answers `return_result`. **Not found** → the entry goes
  back to `intended` under the current fencing, and the next `begin_operation` answers `proceed`, so the
  call then happens once.
- **A box never makes an effect again after it saw its outcome unknown** (amended 2026-11-18, phase 4
  start; oaf-box#31, P4S-35). Once a box has recorded or been told `outcome_unknown` for a `(run, step,
  item)`, that box does not call the tool for that item again, whatever `begin_operation` answers next:
  a reconcile that finds the effect returns its result; one that finds nothing is reported (the entry goes
  back to `intended`) and the item fails with `step.tool_error` (`details.reason = "not_found_after_unknown"`);
  one that answers unknown fails the item and leaves the entry. The **next attempt** of the step — a retry
  or a re-claim — is what makes the call, once. A timed-out call is recorded `outcome_unknown`.
- `succeeded` returns `return_result` with the stored result; the call is not repeated.
- **The one approval gate** (6.5): for a `write_act` tool, `begin_operation` evaluates
  `M05.ApprovalPolicy.approval_required(tool, use, run.untrusted_input_seen)` with the pinned
  `ToolUseSetting` and answers `await_approval`, **creating the `tool_approval` pending action itself**,
  linked to the ledger key; the run goes `waiting`. When the box calls `begin_operation` again for the
  same `(run, step, item)`, an approved action gives `proceed` and a rejected or expired one gives
  `rejected` (the engine returns it to the agent as a tool error with the code `pending_action.not_approved`; amended 2026-11-18, oaf-kernel#166, M07 rule 4). Engines and the step executor never
  create a `tool_approval` and never evaluate the rule themselves.
- **Untrusted input is M9's own flag.** `untrusted_input_seen` is set by M9 (a) for every triggered start
  (`start_triggered_run`: webhook payloads, polled items and email are outside text, 6.5), (b) on every
  `complete_operation` of a tool whose pinned descriptor has a connection or hosts (its results come
  from outside, M05 `ToolResult.untrusted`), (c) on **every** `run.tool_call.completed` — read tools
  included, which the ledger never sees — whose `tool_id` names a pinned tool with a connection or hosts,
  judged by M9 from the pinned descriptor, never from the box's `untrusted` flag (fix round 2, minor m-6),
  and (d) from the box's `run.input.marked_untrusted`, which every engine **must** report the first time
  it reads outside content — a read tool's result, a knowledge file or a URL (M07 rule 7) — and, in
  slices 3 and 4, (e) from `startRun`'s `untrusted_input` (amended 2026-11-12, S30-3). It never goes back to false and is passed to the engine on every (re)start.
  **In phase 2** (amended 2026-11-03, P2-G31) only (a) is reachable — no tool with a connection or
  hosts and no engine exist yet — so every triggered start sets the flag and the diagnostic
  pseudo-tools obey the approval rule for it; (b)–(d) are built with the tools and engines in phase 3.

### Changing a target that has been published (amended 2026-11-27, OpenAgenticFramework#597)

**Owner decision (the maintainer, 2026-11-27, OpenAgenticFramework#597): risk-based.** When the meta assistant
changes an agent or workflow that **has ever been published** (`first_published_at` set, M06 / M08), a
change asks a person only when it can change **what the target can do or reach**. This module owns the
one classification, `CHANGE_RISK` in `oaf_kernel.contracts.m09_orchestrator`; M06's and M08's
`classify_change` apply it and keep **no copy** (the lesson of oaf-api#623, where two modules' copies of
who may approve drifted).

**`CHANGE_RISK`: no card, an allowlist.** Everything not named here asks, so an element added later
asks until this list names it:

Which calls are classified is **not** the table's row list: every pin of an assistant run whose input
names an `agent_id` or `workflow_id` is classified, except M9's own `CHANGE_RISK_UNCLASSIFIED_TOOLS`
(written out: `agents.get`, `agents.lock`, `agents.request_test_run`, `agents.request_publish`,
`workflows.get`, `workflows.lock`, `workflows.check_expression`, `workflows.request_test_run`,
`workflows.request_publish`, `workflows.request_triggers` (amended 2026-11-28, OpenAgenticFramework#657): reads, the edit lock, and the request tools, whose card is their own). A
tool in neither list (a draft-edit tool added later) has no allowlisted element, so every call of it on
an ever-published target asks until a row is added here. And the write boundary below classifies every
assistant draft write whatever tool made it.

| Tool | Elements that change nothing the target can do or reach (no card) |
|---|---|
| `agents.update_draft` | keys of `changes`: `name`, `specialisation`, `role`, `purpose`, `avatar_file_id`, `prompt`, `background_knowledge`, `guidelines`, `examples`, `output_schema`, `memory` (conversation and notes on or off, notes scope), `reasoning_strategy`, `creativity`, `max_tokens`, `summary_only` (behaviour tuning that widens no reach; owner decision 2026-11-27); and `max_steps`, `max_run_time_s`, `max_spend` when the new value is **not above** the current draft's (lowering or unchanged) |
| `agents.add_tool`, `agents.remove_tool` | none: tools added or removed always ask |
| `workflows.add_node`, `workflows.remove_node`, `workflows.connect_nodes`, `workflows.disconnect`, `workflows.set_mapping` | none: each changes which nodes run, what a node is given, or a node's settings (a `tool.call` node's approval settings and connection among them) |

So, among others, these ask: tools, connections, allowed hosts, child agents (agents used as tools),
the engine's settings (a repository checkout or write access among them), triggers, schedules and
webhooks (trigger nodes), raising a limit, the model, the fallback list or the provider, `long_lived`,
runner labels, knowledge sources (new data in; owner decision 2026-11-27: a card), workflow mappings
(`workflows.set_mapping`, data flow; owner decision 2026-11-27: a card), and any key not in the table.
Test runs of an ever-published target keep their card: they can act outside (owner decision
2026-11-27). A delete has
no assistant tool on such a target (the undo of a create is refused once it has ever been published,
M15 rule 7). Publish and test runs keep their `assistant_change` card (M15).

**The gate.** At `begin_operation` for a run whose own row has `definition_kind = 'assistant'`, a pin
that is classified (every pin whose input names a target, minus `CHANGE_RISK_UNCLASSIFIED_TOOLS`, as said
above: a tool without a row is classified with an empty allowlist and asks), **whether or not** the
workspace setting is on (OpenAgenticFramework#572): with it on **and the call's target in
`act_without_asking.targets`** (the conversation's own targets, as M15 scopes the setting), items 1 to 3
run the same and item 4 records instead of asking; with it on and the target outside those targets, the
call is decided exactly as with the setting off. A change conversation's *Change and publish without
asking* switch (amended 2026-11-28, OpenAgenticFramework#634) is decided the same way for the one target
`change_waiver` names, with its own event attribution (*Amendments (2026-11-28,
OpenAgenticFramework#634)* item 2):

1. The target is read from the call (`proposed_call.input.agent_id` / `.workflow_id`). A call without
   `proposed_call`, or whose target id does not parse as an `agt_…` / `wf_…` matching the tool, is
   **refused** (`platform.unavailable` and `request.validation` respectively, nothing written), for the
   reason item 3 gives for a failed classification.
2. A target in the definition's `build_waiver.unpublished` (OpenAgenticFramework#591) is decided as
   today, with no classification: never published, nothing to protect.
3. Otherwise M9 calls `M06.classify_change` / `M08.classify_change` under the run's own credential with
   the tool's operation and input. A target never published answers `card = false` (decided as today).
   A target ever published answers `card = true` when any changed element is outside `CHANGE_RISK`'s
   allowlist, with the elements named. **Any refusal or failure of that call refuses the operation**
   (`platform.unavailable`, nothing written), rather than raising a card: a card with no recorded
   classification could not authorise the write below, so it would ask a person for nothing. The
   box retries as for any refused begin, and the retry is classified again.
4. `card = true` raises a `tool_approval` for that call, as the gate does for any gated pin (bound to its
   ledger key and `args_digest`, so the approval covers exactly that call), with the changed elements in
   its description, and stores on the ledger entry `change_risk: {revision, changes, target}` (`target`
   amended 2026-11-28: the `agt_…` / `wf_…` id read in item 1): the draft
   revision `classify_change` answered and **every** element the call changes, risky or not, **with the
   value it is changed to**, as the card shows them; the write boundary checks it below. **With the workspace setting on and the target
   in `act_without_asking.targets`** (bound by kind, as M09 *Amendments (2026-11-27,
   OpenAgenticFramework#591)* item 2 binds it), the gate still classifies and stores `change_risk` on the
   entry, marked `waived_by: setting`, and raises no card; for any other target the setting waives nothing
   (so the write boundary has the same record to check);
   the call's `run.operation.*` events carry `approval: "change_risk"` and the
   elements. `card = false` is decided by the pin's settings as today (ungated, OpenAgenticFramework#571).

**The write enforces it; the gate only asks early.** A classification made at `begin_operation` can
go stale before the write: the target may be published meanwhile, or the draft may move (a lowered
limit becomes a raise against a draft somebody lowered further). So the gate's verdict is the moment a
person is **asked**, and the **refusal** is at the write boundary, in the target module's own
transaction:

- the assistant's draft write carries its ledger key (`Idempotency-Key`, the key `begin_operation`
  answered: "a tool that accepts an idempotency key receives it", rules above);
- M06 / M08 classify the write's actual change against the row-locked draft **in the write's
  transaction**, reading `first_published_at` there too;
- when the target has ever been published and any changed element is outside `CHANGE_RISK`'s
  allowlist, the write is admitted only if `get_operation(key)` under the run's own credential is an
  entry of this run whose gate `tool_approval` was **approved by a person** (`answered_by_kind` ∈
  session, api_key, approval_link) or answered by the workspace setting, **and that approval is for
  this write**: the entry is not yet completed (one key, one call); its tool wraps this operation; the
  entry's `change_risk.target` is this target (amended 2026-11-28: `getOperation` stops serving
  `proposed_call` once the box is told to proceed, which is before the write); and the entry's `change_risk` has `revision` equal
  to the write's `If-Match` and `changes` equal to **all** the write's changed elements **with their values**
  (the same elements, each set to the same value: an approval to allow one host does not allow
  another, nor carry a prompt edit the card did not show). **One approval writes at most once**,
  without a separate consume: the write's `If-Match` must equal the classified revision, and a draft's
  revision only ever increases (every write, an undo's included, moves it forward), so of two writes
  carrying the same key only the first matches; the second is `*.stale_draft`. Concurrent writes
  serialise on the draft's row lock, under which `If-Match` and the classification are checked in the
  write's own transaction, so the second sees the first's revision: the row lock is the atomic claim. An entry marked `waived_by: setting` stands for the person's approval:
  like any call the setting already let through, it is not called back if the setting is turned off
  between the begin and the write (OpenAgenticFramework#572: "a tool call already allowed is not called
  back"); the next call is classified again and asks. Otherwise
  `agent.change_needs_approval` / `workflow.change_needs_approval` (409), nothing written. A write
  without the key is refused the same way when risky.

The writes this covers are `updateAgentDraft` and `updateWorkflowDraft` made under the assistant's
`run` credential, the only draft writes an assistant tool makes. **An undo is not one:** its reversing
call is requested by the conversation's user in their own session (`undoAssistantChange`, M15 rule 7),
and that request is the person's approval, so it needs no gate entry (section 3 of M15); `addKnowledgeSource`, `removeKnowledgeSource` and the test writes take no
`If-Match` and admit only `session` and `api_key`, so the assistant cannot make them and a person's own needs no card.

So a stale "no card" can never write a risky change: the worst it does is refuse once, and the retried
call is classified again and asks. A write that is not risky at its own revision needs no key.

**The publish card shows the whole change.** The `change_diff` M06 / M08 render for a publish
`assistant_change` (R26) is the draft against the **last published version** -- the live one, or for a stopped target the version that was live
when it stopped (`last_live_version`, which a stop keeps
and a roll back or publish moves; with roll back it is not always the highest number) -- and against nothing only for a target never
published, so a person republishing a stopped target sees what changed since it last ran (review: a stopped target has no live
version, and a diff against nothing would show its whole definition as new). Every element of it is
shown, the ones outside `CHANGE_RISK`'s allowlist marked.

### Pending actions

```python
class PendingActions(Protocol):
    async def create_pending_action(self, ctx: TenantContext, req: PendingActionCreate) -> PendingAction:
        """Create a pending action; a run-bound one puts its run in `waiting`."""
        # Kinds: session, api_key, run, delegation. Callers: oaf-orchestrator (box calls, R11), oaf-api (M8 forms;
        # M15 via the public API). A run may create only `assistant_change`, `workflow_approval` and `form`
        # actions for itself (engine A's question is a `form`).
    async def get_pending_action(self, ctx: TenantContext, action_id: str) -> PendingAction:
        """One pending action the caller may see; a `tool_approval` with the call it gates."""
        # `proposed_call` only for session, api_key and delegation (amended 2026-12-25).
    async def list_pending_actions(self, ctx: TenantContext, filters: PendingActionFilter, page: PageParams) -> Page[PendingAction]:
        """Pending actions in the tenant, filterable by status, kind and run; never with a call."""
    async def answer_pending_action(self, ctx: TenantContext, action_id: str, answer: PendingActionAnswer) -> PendingAction:
        """Approve, reject or submit once; never by its creator; resumes or fails the waiting run."""
        # Kinds: session, api_key, delegation, approval_link (M13's chat and email links, ruling R16: only
        # its own pending action, only its recipient, and only while it is unanswered: once the action is
        # answered by anyone, every link to it is refused; amended 2026-11-19, oaf-kernel#231). Not run (a run never answers a pending action,
        # so the assistant can never approve its own, ruling R12).
    async def consume_approved_action(self, ctx: TenantContext, action_id: str, call: ConfirmedCall,
                                      content_hash: str) -> None:
        """Use up an approved `assistant_change` once: refuses unless it is approved **by a person or a
        permitted API/MCP caller** (`answered_by_kind` ∈ session, api_key, approval_link — never
        `deadline`, never the creating run; R25) **or by the workspace's act-without-asking setting**
        (`setting`, only ever written on an assistant run's own `assistant_change`; amended 2026-11-27,
        OpenAgenticFramework#572; a build conversation's waiver writes the same kind, amended
        2026-11-27, OpenAgenticFramework#591), was created by the caller's own run, `confirms` exactly
        this call **at this revision**, the target's current `content_hash` (passed by the receiving
        module) equals the approved one, and is unused (pending_action.not_approved,
        pending_action.changed_since_approval, pending_action.already_used; R26)."""
        # Kinds: run (the assistant's own run, forwarded by M06/M08). Callers: oaf-api (M6, M8).
```

**Who may answer (the creator rule).** A pending action created by a **run** (every `tool_approval`,
`unknown_outcome`, `workflow_approval`, `form` and `assistant_change`) has the run as its creator, not a
person: any person permitted to answer it may do so — **including the person who started the run or on
whose behalf the assistant runs**; the run's own credential never can (R12). The self-answer refusal
(`pending_action.self_answer`) applies only to an action created by a `session`, `api_key` or
`delegation` credential. It compares people: when `created_by_user` and the answering credential's person
(M01 A170, read in the answering transaction) are both known and equal, the answer is refused, so a person
who created the action with their API key cannot answer it from their session, nor the other way round.
When either is null (a delegation, a buyer's first key) it compares the answering credential's subject with
`created_by_subject`, as before (amended 2026-11-17, oaf-orchestrator#61).

**A timeout is never a yes** (fix round 2, ruling R25). A pending action created by a run — the
assistant included — can only have the deadline outcome `reject` or `fail_run`; `createPendingAction`
refuses `approve` from a run credential (`pending_action.deadline_outcome_not_allowed`), and a run's
`workflow_approval` takes its outcome from the frozen graph's node (the diagnostic task's from its stored input,
P2-G3). `consume_approved_action` accepts only
an approval answered by a person or permitted API/MCP caller who is not the creator, so an
`assistant_change` can never be approved by letting its deadline pass.

**What the approver sees and what it binds** (fix round 2, ruling R26). At creation of an
`assistant_change`, M9 calls the target module's `approval_view(ctx, target_id, revision)` (M06, M08),
which refuses unless `revision` is the current draft revision and returns the draft's `content_hash` and
a **platform-rendered diff** against the published version; M9 stores both on the action. The approval
screen shows that diff, with the assistant's subject and description beside it, never the assistant's
text alone. The receiving module passes the target's current hash to `consume_approved_action`; a draft
changed after the approval is refused with `pending_action.changed_since_approval` ("changed since
approval"), and a test run freezes its snapshot from the draft whose hash was approved.

**Approved actions (ruling R14).** M9 records the approval and resumes the waiting run, which then
performs the action with its own credential. For an `assistant_change` pending action, M9 signals the
approval to the assistant's run (as its next input, `run.input.received`) and the assistant run performs
the confirmed API call, passing the action's id as `approved_action_id`; the receiving module checks and
uses it up with `consume_approved_action`, so one approval allows exactly one call.

### An approval carries the call it gates (amended 2026-11-23, oaf-orchestrator#135)

**The defect this closes, measured twice.** A run waiting on a `tool_approval` has its box stopped.
The proposed call lived only in that box, and nothing stored it: the marker and the ledger row hold
an `args_digest`, which **identifies** arguments and cannot reproduce them. So the next box replayed
a history whose last tool call had no result, asked the model again, and got a *similar* call in
different words — a new digest, a new `item_index`, a new key, and a new approval. The grant just
given belonged to a key nobody would ask about again.

On glue#76: with `anthropic/claude-sonnet-5.5`, `agents.update_draft` produced **15 rows and 15
distinct digests**; with `anthropic/claude-haiku-5.5`, `agents.request_test_run` produced **18 rows
and 18 distinct digests**, 22 approvals granted and **1** spent. Different models, different tools,
one shape. `agents.lock` is the control: **6 rows, 2 digests, all 6 proceeded** — a tool whose
arguments repeat lands back on its taken key and settles. Only the tools whose arguments a model
rewords strand, and the run then dies of `provider.key_rejected status=400 provider_status=403`
after 253 model calls, so the loop ends the build rather than merely costing money.

**So the call travels and is stored.**

1. The engine sends `OperationIntent.proposed_call` on `beginOperation` — the call it is asking to
   make, not only its digest.
2. M9 stores it with the entry when it creates a `tool_approval`.
3. M9 serves it back as `LedgerEntry.proposed_call` from **`getOperation`**, for an entry that is
   `intended` and still gated with an **approved, unspent** action.
4. The resumed box lists its rows to learn **which** keys to run — the list carries no call — and
   asks `getOperation` for each one it is about to execute.
5. It runs **that** call under **that** entry's key. It asks the model nothing, so no rewording can
   strand the approval.

**The condition is `intended` plus a gated, approved, unspent action — and `intended AND proceeded`
is the wrong one, in the dangerous direction.** An amendment of this file briefly said `proceeded`,
reasoning that approving nulls `gate_action_id` and sets `proceeded` in one statement
(`_BACK_TO_INTENDED`) under `CHECK (NOT (proceeded AND gate_action_id IS NOT NULL))`. That statement
runs **only when a box asks again after the approval**, which is precisely what never happens here:
the box is gone, nobody asks under that key again, and the row sits gated with the approval unspent.

Measured on the rows kept from two live runs, **103 stranded rows**:

```
haiku run    21 `intended` rows   gate_action_id set 21   proceeded true 0
sonnet run   82 `intended` rows   gate_action_id set 82   proceeded true 0
```

So `proceeded` selects **none** of them, and a gated row has `proceeded = false` by construction,
which is why the `CHECK` is no obstacle.

**And `proceeded = true` would be worse than empty.** Such a row is one where a box **was**
authorised and may already have dispatched the effect — a box can die after the tool committed and
before `succeeded` is recorded, and nothing distinguishes that from a call never made. Serving it for
re-execution is the double write this ledger exists to prevent; such a row is M9's to **reconcile**,
never an engine's to repeat. Only a still-gated row is safe, because an unspent approval means no box
was ever told to proceed.

**This path recovers an approved call only.** A call M9 authorised without an approval carries no
stored arguments — `OperationIntent.proposed_call` is `None` when approval is off — so there is
nothing to serve, and an earlier draft of this section wrongly claimed otherwise.

**`getOperation` is a door, not a boundary.** Serving by key adds no access control: the caller is
already the run, authorised as for any other read of its own ledger, and the key is not a secret
between boxes. Two claims of one run can each read it, and the protection against either of them
doubling an effect is the ledger key and the fencing generation, exactly as for any other call — not
this field.

**The call is served by key, never in a list, and the list's validator enforces it.**
`ListRunOperationsResponse` already refuses a page carrying any `result` or `error`, because a ledger
result is tool output and therefore outside content, and *"a list is the wrong place to hand it
back"*. A proposed call is **model-generated text about to be executed**, so it is outside content by
the same definition and more plainly than a result is. The validator is extended to refuse
`proposed_call` in a page as well — otherwise the new field would pass a guard that checks only
`result` and `error` while breaking the principle that guard exists for.

**The engine refuses a mismatch rather than trusting what it is served.** `args_digest` is already on
the entry, so the box hashes the `proposed_call` it received and **declines to execute** if the two
disagree. That makes "the right call was served" the box's own measurement instead of M9's claim, and
it is the one guard that holds if either side is wrong.

**Stored as the run's input and output are, and no more.** Plain storage under the same two
protections: **nulled when the run is `summary_only`**, and deleted with the run at `retain_until`.
It is the same class of tenant content M9 already holds in `runs.input` and `runs.output`, so this
widens how much is kept and not what kind. **It is not encrypted, and this contract does not claim it
is** — M9 encrypts nothing, M3 is where encrypted values live, and an encryption requirement for run
payloads would be its own change there rather than a clause here.

**The limit that follows, stated because somebody will otherwise meet it.** `proposed_call` is
**data**, not metadata, so a **summary-only run does not get it back** — and an approved call on such
a run therefore still strands exactly as before. `args_digest` survives for a summary-only run
precisely because it is metadata; the arguments cannot, without contradicting the distinction that
rule exists to draw.

**Ordering, and it is a rule rather than advice.** M9's models are `extra="forbid"`, so a service on
an older kernel **rejects** a payload carrying a field it does not know — it does not ignore it. Both
directions must therefore be readable before either is emitted:

```
oaf-kernel declares both fields optional
  -> oaf-orchestrator bumps: ACCEPTS an intent carrying the call; emits no new field
  -> oaf-engines bumps:      ACCEPTS an entry carrying the call; emits no new field
  -> only once BOTH accept:  the engine sends it, and M9 stores and serves it
```

**"Serves `None`" is not a safe intermediate step, and saying so was the error worth correcting.**
A field serialised as `"proposed_call": null` is still a field an older reader does not know, and
`extra="forbid"` **rejects** it rather than ignoring it. So the two consumers must both accept before
**either** producer puts the key in a payload at all — omitted entirely, not sent as null.

`idle_pause_s` (oaf-kernel#175) is the precedent for the same shape.


### Triggered starts (called by M11)

```python
class TriggeredRuns(Protocol):
    async def start_triggered_run(self, ctx: TenantContext, trigger_id: str, firing_key: str, input: dict,
                                  limits: TriggerLimits, run_id: str, target: TriggerTarget,
                                  source_node_id: str | None) -> TriggeredRunRef:
        """Start a run for a trigger with the id M11's firing definer pre-allocated; the tenant is the job
        credential's, which M11's definer took from the trigger's own row; same firing key, same run.
        Sets `untrusted_input_seen` (trigger input is outside text, 6.5).

        `target` (oaf-kernel#216) and `source_node_id` (oaf-orchestrator#104) are what the trigger row
        pins: its target and the workflow trigger node it belongs to (`None` for an agent or diagnostic
        target, and for a workflow trigger made by `createTrigger`, which names no node). Both are
        required fields with no default. M9 never takes either on trust: it reads the bound trigger's
        row through `oaf.bound_trigger_target()` in the start's transaction and refuses with
        `auth.forbidden` unless `trigger_id`, `target` and `source_node_id` all equal what that row
        answers (`None` equals only `None`). The run records the **binding's** node id as its trigger
        reference's `node_id`, and a workflow run starts at that node (section 9 *Entry node*)."""
        # Kinds: job (the firing's job, enqueued by M11's definers keyed on the trigger, endpoint, schedule,
        # watcher or address row, ruling R6). Callers: oaf-triggers only.
        # Refuses with `run.trigger_limit_reached` when the trigger's running count is at `limits.max_running`.
    async def get_triggered_run(self, ctx: TenantContext, trigger_id: str, firing_key: str) -> TriggeredRunRef | None:
        """Fix round 3: the run a (trigger, firing key) started, or None if none committed — the webhook
        handler's lookup when its start timed out. `start_triggered_run` re-checks the firing's bound job
        credential (through M1's scope-setting function, which takes the credential row `FOR SHARE`; M9
        never reads `oaf.credentials`, minor m3-3) in the transaction that commits the run, so once M11 has
        revoked that credential a None here is final for it: no start under it can commit afterwards.
        M11 revokes every credential of the firing before it looks, and reopens a firing (a new
        credential) only when it is `abandoned` or its credential is dead, revoking every other
        credential first, so one firing never holds two live credentials (fix round 5). M11's lookup is
        `oaf.firing_outcome`, which calls `m09_orchestrator.run_committed(uuid)` (M9's own definer: whether
        the run with that pre-allocated id exists; returns a boolean, no tenant data; executable only by
        the owner of `oaf.firing_outcome`; fix round 4)."""
        # Kinds: job (the firing's bound job credential, or a fresh one for the same firing). Callers: oaf-triggers only.
    async def await_trigger_response(self, ctx: TenantContext, trigger_id: str, run_id: str, timeout_s: float) -> TriggerResponse | None:
        """Wait for a triggered run's webhook response; None on timeout, and the run carries on."""
        # Kinds: job (the same firing job, which writes the response to M11's firing row for the waiting
        # webhook handler). Callers: oaf-triggers only.
```

The response is: for an agent, the final output; for a workflow, what the first "respond to webhook"
node reached sends, or the last node's output when it has none (6.9). Its `headers` are that respond
node's, filtered to the allow-list of `TriggerResponse` above; an agent's final output and a last-node
answer name no header, so they carry none.

### The diagnostic task (amended 2026-11-03, P2-G3, P2-G32)

A built-in run kind that proves the engine on demand (section 8, phase 2): it emits events, sleeps,
waits for a pending action, makes a ledgered side effect, starts children, saves an artifact, and ends
in any terminal state when asked.

- **Definition:** `DefinitionRef(kind="diagnostic", id="diagnostic", version=1)`, always published; no
  tenant writes or deletes it. Its engine declaration resumes (`can_resume = true`); its box is
  `BoxSpec.kind = "diagnostic"` from the diagnostic image (M10, `oaf-box`).
- **Who starts it**, and the check on each path:
  - `startRun` with that definition under a `session`, `api_key` or `delegation`: needs the action
    `run.start_diagnostic`, minimum role **admin** (`auth.forbidden` otherwise);
  - a trigger whose target kind is `diagnostic` (M11, P2-G2), through `start_triggered_run` under the
    firing's `job` credential: the admin check is M11's, at create, update and enable;
  - a diagnostic run's own `start_child`, through `startRun` under its run credential: admitted only by
    the scope's `child_refs {"diagnostic:1"}`.
- **A triggered diagnostic run never takes its script from the firing.** Outside text (a webhook body, a
  polled item) must not choose actions, so a triggered start runs the fixed script
  `[emit_log, succeed]`; the firing payload is kept as input data under `trigger_payload`, never read
  as actions, and not kept at all when the run is summary-only.
- **Input**, validated at `startRun` (`request.validation` otherwise):
  `{actions: list[DiagnosticAction] (1–50), provider_id?: str, summary_only?: bool,
  limits?: {cpu?, memory_mb?, disk_mb?, run_time_s?} (within the installation maxima below),
  max_attempts?: int (1–3)}`. The action kinds are `emit_log`, `emit_progress`,
  `emit_output`, `sleep` (≤ 300 s, holding the box), `wait_for_approval`, `side_effect` (`tool` one of
  the three pseudo-tools below; optional `then`: `time_out_after_call` | `crash_after_call`),
  `brokered_call`, `llm_call`, `save_artifact`, `start_child` (a diagnostic child, awaited or
  detached, with its own `actions` and `max_attempts`), `probe_isolation`, `crash`, `hang`, `fail` and
  `succeed`. An unknown kind refuses the whole input before any event. `trigger_payload` is set only by
  a triggered start; `startRun` refuses it (`request.validation`).
- **Scope** (M01's `RunScope`): `version_ref = "diagnostic:1"`, `child_refs = {"diagnostic:1"}`,
  `providers` = the provider named by `provider_id` (none when absent), no bound connection.
- **Three built-in pseudo-tools**, declared by M9 (not M5, which does not exist until phase 3), one per
  write/act tool class ADR 0013 gate (g) asks for. Each is `effect = "write_act"`, declared in `oaf-orchestrator`
  and pinned like any tool (`ToolPin`), and its effect is a call through the broker to the diag-sink provider:
  - `diag.effect.keyed` — accepts the ledger's idempotency key; the sink applies a key once;
  - `diag.effect.reconcile` — no key, has a reconcile operation (the sink answers whether the effect
    exists);
  - `diag.effect.plain` — neither, so an unknown outcome waits for a person (`unknown_outcome`).
  Their approval settings are `approval_off = False` and `safe_after_untrusted = False` (run-ahead
  amendment 5), so each call passes the one approval gate.
- **Its approval wait** (`wait_for_approval`) is a `workflow_approval` pending action the run creates
  for itself; the deadline outcome is taken from the run's stored input, never from the request, and is
  `reject` or `fail_run` only (C54).
- **Resume detection** (P2-G32): after each action the box reports `run.progress.reported` with
  `message = "diag:<n>:done"`; on a (re)start it reads its own events (a box may read its own run's
  events) and resumes after the last done action. An action between two reports may repeat once;
  ledgered effects still happen once.
- **Ending:** `succeed` and `fail` end through `run.engine.finished` / `run.engine.failed`; `hang` runs
  until the run-time limit and ends `timed_out`; `crash` exits the box and counts against
  `max_attempts` (`box_lost`).

### Phase 2 values (amended 2026-11-03, P2-G11, P2-G12)

- **Lease** 30 s, renewed every 10 s. A lost box resumes up to `max_attempts` (default **3**, range
  1–3), then the run is `failed` with `box_lost`.
- **Run time** is wall clock from `started_at`, waiting included. Installation defaults and maxima for
  run limits, until phase 3 adds tenant-level defaults: CPU **1** (maximum **4**), memory **1,024 MB**
  (maximum **8,192 MB**), disk **2,048 MB** (maximum **20,480 MB**), run time **3,600 s** (maximum
  **7 days**).
- **Retention** default **30** days, range **1–365** (`run_settings.retention_out_of_range`).
- **Per-tenant cap** on runs going at once: installation default **10**, range **1–1,000**
  (`run_settings.cap_out_of_range`).
- **Event payload** at most **64 KiB** (`run.event_too_large`).

### Agent runs in the slice (amended 2026-11-08, S0-1, S0-2, S0-4, S0-7, S0-8)

The thin slice runs `kind="agent"` runs of published agents before phase 3. Until phase 3 Task 0
replaces it, an agent run follows these rules.

- **Input**, validated at `startRun` (`request.validation` otherwise): `input.message: str` is the
  user turn; every other key is rendered as one JSON block in the same turn, after the message. An
  input with no `message` and no other key, or one whose `message` is not a string, is refused (S0-2).
  **Amended 2026-11-27 (OpenAgenticFramework#593):** the empty-input refusal is replaced by M06
  *Amendments (2026-11-27, OpenAgenticFramework#593)*: an agent with no `input_schema` runs with an
  omitted or empty input, and an agent with one is validated against it at every start.
- **The engine's spec:** M9 builds `EngineRunSpec` from `M06.get_frozen` and the run and sets
  `BoxSpec.engine_spec` to every field except the run token, the broker token and the fencing, so it
  holds no secret; M10 writes it to `/run/oaf/spec.json` (S0-1; M10 *Engine spec delivery*). The memory
  binding is `none`: a slice agent has no memory, tools, knowledge, child agents or fallback (S0-4).
- **Engine descriptors:** `M07.get_engine` reads the release's `engines.json` from the path in
  `OAF_ENGINES_DESCRIPTOR`, set by the compose generator (S0-7).
- **Attempts:** `max_attempts = 1`. A lost box fails the run with `box_lost`; it is not resumed (S0-8).

**Slice 2 additions** (amended 2026-11-11, S10-3, S10-4, S10-5). Slice 2 agents may carry tools and a
`git` engine setting (M06 *Publish in slice 2*). For such a run:

- **Run scope:** `M01.record_run_scope` records the frozen definition's `bound_connection_ids` (the
  `git` setting's connection) beside its providers, so the broker and `M03.credential_for_broker` admit
  that connection and no other.
- **Routes, both sides:** `BoxSpec.routes` gains one `RouteBinding` per route template of that
  connection, `<connection_id>.github_api` and `<connection_id>.github_git` (M10 *Connection route
  names*), and `EngineRunSpec.routes` (so `BoxSpec.engine_spec`) gains the matching box-side
  `BoxRoute` for each: `route` the same `<connection_id>.<template>`, `base_url` the broker's
  `/c/<connection_id>.<template>` URL as the box reaches it, `connection_id` set and `provider_id`
  unset. They carry no secret; the broker token on the spec is the one token for every route. The
  tools find their routes there by template name, and the checkout's `remote` below is built from the
  `github_git` one.
- **Workspace and checkout:** M9 sets `Limits.workspace_mb` (default 512), `EngineRunSpec.workspace_path
  = "/w"`, and `EngineRunSpec.checkout = Checkout(path="/w/repo", remote=<the github_git route's box URL>/<owner>/<name>.git,
  ref=base_ref, branch=run_branch(run_id))` (M07 *The minimal engine in slice 2*). A run whose agent
  has no `git` setting gets none of these: no connection routes, no `workspace_mb`, no
  `workspace_path` and no checkout.
- **Ledger and approval deferred** (S10-5): `max_attempts` stays 1; write/act tool calls do not reach
  `beginOperation`, so no slice 2 run creates a ledger row or a `tool_approval`. M9 still records
  `run.input.marked_untrusted` and sets `untrusted_input_seen` as section 2 *Operation ledger* says;
  nothing reads it at a gate in slice 2. **The publish rule that stood in for the gate is gone**
  (amended 2026-11-20, OpenAgenticFramework#389, ruling P4S-43): M06 publishes a write/act tool with
  approval on, so a frozen agent's `approval_off` and `safe_after_untrusted` are **read by nothing**
  until phase 3 Task 5d has `begin_operation` read them for an agent run. The gate itself is phase
  2's (section 2 *Operation ledger*; the diagnostic pseudo-tools already pass it); what no slice 2 run
  does is call it.
- **Tool events:** `run.tool_call.completed` from the box is stored as any box-reportable event.

**Slices 3 and 4 additions** (amended 2026-11-12, S30-2, S30-3). Slices 3 and 4
(`2026-11-12-slices-3-4.md`) give agent runs a
conversation memory and give `startRun` a replay-safe key. In the slices **M9 reads and writes the
thread on the engine's behalf**; the engine reading it itself stays with P3-5 (oaf-api#50).

- **`thread_key` is honoured** (S30-2) on an agent run. It must match M06's pattern
  (`thread.key_invalid` otherwise), and the frozen agent must have `memory.conversation: true`
  (`agent.memory_off`, 409, otherwise). A run without `thread_key` gets no thread: `thread_id` null,
  `conversation` empty, `memory_binding` none.
- **Opening the thread.** M9 calls `M06.open_thread(ctx, agent_id, thread_key)` with the starter's
  forwarded credential (`session` or `api_key`), so the thread is the starter's own (M06 *Threads in
  slices 3 and 4*), and records the id as `Run.thread_id`. It records the same id as
  `RunScope.thread_id` (ruling R13) and sets `EngineRunSpec.memory_binding = agent_thread(thread_id)`,
  which replaces the `none` binding of the first list for a run with a thread.
- **One run at a time per thread, under an M9-owned lock.** Every transition that touches a thread
  takes `SELECT … FOR UPDATE` on its `run_threads` row, inserting the row first if it is absent. M6
  owns the thread rows and the lock row is M9's alone, so no transaction crosses services, and every M6
  call made under the lock is idempotent.
  - **Start**, in this order, steps 2 to 7 in one transaction:
    1. Validate the request: the input, the `thread_key` pattern and the `Idempotency-Key` format.
       Allocate the new run's id.
    2. **Claim the idempotency key first**, when the header is present: insert the
       `run_idempotency` row `(tenant_id, caller, key, body_digest, run_id)` with the allocated id. A
       concurrent request holding the same key has inserted it in its own open transaction, so this
       insert **waits** on the unique key until that transaction ends. On a conflict with a committed
       row, stop here: the same `body_digest` returns that row's run (a replay, 202), a different one
       is `run.idempotency_conflict`. Nothing below runs, so a replay never meets `thread.busy`.
    3. The memory check on the frozen agent (`agent.memory_off`).
    4. `M06.open_thread` with the starter's credential (idempotent find or create).
    5. **Only then** lock the thread's `run_threads` row, and refuse with `thread.busy` (409) if a run
       with this `thread_id` is in a non-terminal status (`queued`, `starting`, `running` or
       `waiting`).
    6. Flush every pending append of the thread (below); `M06.load_conversation(ctx, thread_id)`; cap
       the turns (M07 *The minimal engine in slices 3 and 4*: the latest 50 and 64 KiB, oldest dropped
       first).
    7. Insert the run with the allocated id, its turns in `runs.conversation`, and its run scope;
       commit.

    Any refusal or failure in steps 3 to 7 (a flush or load error included) answers that error and
    rolls the whole transaction back, the `run_idempotency` row with it: no run is created and the key
    is free, so a request that was waiting on it in step 2 goes on as a first request.
  - **Every terminal transition** of a run with a `thread_id` (success, failure, cancel, time-out,
    whoever applies it) takes the same lock while it writes the terminal state, and on `succeeded` sets
    `thread_append_pending = true` in that same transaction.

  A start therefore sees the thread's previous run either still in flight (busy) or ended with its
  append done or pending (flushed); it never sees a gap. The UI also disables its ask box while a run
  is in flight.
- **The preload.** At the claim, M9 builds `EngineRunSpec.conversation` from `runs.conversation`
  (secret-free, M07), and writes it into `BoxSpec.engine_spec` only when it is not empty.
- **Append after success, recoverably.** After the terminal transaction and `M10.stop_box`, and before
  the run's credentials are revoked (*Run end order* below), the worker calls `M06.append_turns(ctx,
  thread_id, run_id, [user, assistant])` with the run's own credential (M06 says what the two texts
  are), then clears `thread_append_pending`.
  - `append_turns` is idempotent per `run_id` (M06's unique `(thread_id, run_id, role)`), so a call
    repeated after a lost answer adds nothing.
  - If the worker dies, or the call fails, between the terminal state and the clear, the flag stays set.
    **The next start on that thread** first calls `append_turns` for every run of the thread whose flag
    is set, oldest `ended_at` first, with the starter's credential (the thread's creator), and clears
    each flag. So a thread's history holds every succeeded run before the next run starts.
  - A failed, cancelled or timed-out run never sets the flag and never appends.
- **`Idempotency-Key` on `startRun`** (S30-3). The header is optional; when present it is 1 to 200
  characters from `[A-Za-z0-9._:-]` (`request.validation` otherwise).
  - The same key from the same caller (the credential's actor: the user, the API key or the run) in the
    same tenant, within **24 hours** of its first use, returns the run it already created, as a 202 with
    that run's current state. The key is claimed in step 2 of the start order above, **before** the
    memory check and the thread lock, so a replay while that run is in flight gets the run, never
    `thread.busy`. A run without a thread follows the same order without steps 4 to 6.
  - The same key with a different body is `run.idempotency_conflict` (409). The body is compared as the
    SHA-256 of its canonical JSON (keys sorted, no insignificant whitespace), stored as `body_digest`.
  - The `run_idempotency` row is inserted first in the transaction that inserts the run (step 2). Of
    two concurrent requests with one key, the second waits on the unique key and then answers as a
    replay or a conflict, or, if the first rolled back, as a first request, so one key never creates
    two runs. Rows older than 24 hours are swept, after which the key is free again: a caller must not
    replay a key past 24 hours (the factory driver adopts instead, README *The factory driver*).
  - A request without the header is not deduplicated. The internal `StartRunRequest.idempotency_key`
    is the header's value, or one M9 generates.
- **Untrusted input from the starter** (S30-3). `startRun` takes `untrusted_input?: true`: the caller
  says the input holds outside text (the factory driver's issue text). M9 then inserts the run with
  `untrusted_input_seen = true` and writes `run.input.marked_untrusted` with `source` `run_input`. A
  caller can only raise the flag, never lower it, and nothing gates on it in the slices (S10-5).
- **Summary-only agents** never reach a thread: publish refuses `memory.conversation` with
  `summary_only` (M06 *Publish in slices 3 and 4*), so no turn of a summary-only run is stored.

### Settings

```python
class RunSettingsApi(Protocol):
    async def get_run_settings(self, ctx: TenantContext) -> RunSettings:
        """The tenant's retention days and item-reference threshold."""
    async def update_run_settings(self, ctx: TenantContext, settings: RunSettings) -> RunSettings:
        """Change retention; recomputes `retain_until` of ended runs and pushes it to M18."""
    async def set_default_run_cap(self, ctx: TenantContext, cap: int) -> None:
        """Set the installation default per-tenant cap on runs going at once (`setDefaultRunCap`)."""
        # Kinds: session (operator, checked by M01.require_operator); installation scope, audited in the
        # installation stream. Callers: oaf-orchestrator (behind the operator endpoint).
    async def set_tenant_run_cap(self, ctx: TenantContext, workspace_id: str, cap: int | None) -> None:
        """Operator override of one tenant's cap (None = installation default); names the tenant as an
        object, allow-listed (ruling R9)."""
        # Kinds: session (operator, checked by M01.require_operator); installation scope. Callers:
        # oaf-orchestrator (behind `setWorkspaceRunCap`).
```

### Run credentials, claims, waiting and run end (decided; was OQ 6)

- **Lifetime = one claim.** `oaf.claim_run()` mints the run credential with the lease's expiry, and
  revokes in the same transaction any run credential and broker token of the run's previous claim (so a
  zombie box of a superseded claim is refused everywhere, not only at the ledger). The lease-holding
  worker's heartbeat, `oaf.renew_run_lease(run, fencing)`, extends the lease **and** that credential's
  expiry in one statement; a stale fencing renews nothing. A box therefore lives as long as its claim,
  however long the run, and no credential outlives the claim that minted it. A run in `waiting` without a
  box holds no claim and no credential; its resume is a new claim with a new credential.
- **Fencing on every box call.** `appendRunEvents`, `listRunInputs`, the ledger and step work all carry
  the claim's `fencing` and refuse a stale one with `run_operation.stale_fencing`.
- **The model calls a run has used** (amended 2026-11-18, oaf-kernel#179). At every box start for a box
  with an `engine_spec` (a first start, a resume after waiting or a pause, a new attempt after a lost
  box), M9 sets `BoxSpec.model_calls_used` to the number of the run's stored `run.llm_call.started`
  events, every earlier claim and box included (`0` for the first box), read under the claim that starts
  the box. **If M9 cannot count, it does not start the box**: it treats the start as failed, never as a
  count of zero. M10's broker starts the run's step count from that value and refuses model calls past
  `max_steps` (M10 section 3 *Model limits*), so a run that used every step gets none in a new box. A box
  with no `engine_spec` (the diagnostic box) carries no count. **A long-lived run with a current input**
  (amended 2026-11-26, oaf-runner#94; next item) counts per input instead: M9 sets `BoxSpec.input_seq` to
  that input's `seq` and `model_calls_used` to the run's `run.llm_call.started` events stored **after**
  the event that started it, read under the same claim, with the same "cannot count, no box" rule.
- **A long-lived run's current input** (amended 2026-11-26, oaf-runner#94). `max_steps` of a long-lived
  run is per input (design 6.6). An input **starts** when an appended `run.input.accepted` names a
  `seq` of the run's `run_inputs` whose row is not yet marked accepted (the row decides: an earlier
  acceptance of a `seq` that was not yet queued marked nothing and does not count). That event, in its append's transaction, makes the input the run's
  **current input**, provided its `seq` is greater than the current one's; M9 records which event it was.
  Nothing else starts an input: an accepted `seq` the run never received, one already accepted (a resumed
  box retaking the input it is finishing), or a smaller one changes nothing, and is stored as today.
  Inputs reach `run_inputs` only through `send_input` (session, API key or delegation, never a run
  credential) or from M9 itself when an `assistant_change` pending action is approved (section 2
  *Approved actions*), so **a box cannot queue an input for itself**: it gets `max_steps` per input
  queued by someone else, each approved assistant change included, of the calls M9 and the broker see
  (M10 *Amendments (2026-11-26, oaf-runner#94)* item 6 names the unreported-call gap, unchanged).
  **Telling the broker.** When an append names the run's current input in a `run.input.accepted`
  (whether it started the input or repeats it) and M9 has recorded the claim's box, M9 calls
  `M10.begin_input(box_id, fencing, input_seq, model_calls_used)` with the claim's run credential
  **inside the append's transaction, before it answers the append**, bounded (5 s, one retry inside
  the bound), so the engine's next model call is counted against the new input. Inside, because the
  append's transaction is the box call's own (the internal listener and the public route both commit
  it after the handler returns), so only that transaction sees the acceptance. `model_calls_used` is
  the input's `run.llm_call.started` events after its start event, read on that transaction. A
  rollback after the call can only leave the broker on an input whose start M9 did not keep; the
  box's next acceptance of that still-queued row starts it again, and the broker keeps the larger
  count for one input, so no input gets more than `max_steps`. The call is safe to
  repeat by M10's rule (the larger count for one input), so a repeated acceptance can only bring the
  broker in line with M9. **The box M9 has not recorded yet:** a box's appends are accepted from its
  start, while M9 learns its `box_id` only when `start_box` answers. So when M9 records the box as
  running, it compares the run's current input with the `input_seq` the spec carried and, if the input
  moved, makes the same call. Both decisions are made under the run row's lock (the append reads
  `box_id` under it; the record of the box reads the current input after taking it), so one of the two
  always sees the other and the call is never skipped by both. A failed or timed-out call does not fail
  the append (its events are committed): M9 logs it and the broker keeps counting the earlier input.
  **That can end the run early** with `limit_reached(max_steps)` when the earlier input's count runs
  out first; it never gives more steps. A repeated acceptance or a later box start repairs it. A
  one-shot run has no inputs, so it never has a current input.
- **Waiting** (approval, form, timer, child, event, input) holds no box **when the engine can resume**
  (`M07.get_engine(...).can_resume`): the box is stopped and the run resumes in a fresh box. **A run
  whose engine cannot resume keeps its box and its claim while it waits** (as a long-lived run that is
  not paused does), with its run-time limit still counting; the wait ends in the same box.
- **Run end order** (success, failure, cancel, time-out): (1) record the terminal state and its event;
  (2) `M10.stop_box` with the claim's run credential — M10 drains the broker's in-flight calls of the run
  and writes their usage before it returns; (3) `M01.revoke_broker_tokens`, `M03.revoke_minted_for_run`,
  `M01.revoke_run_credential`. In slices 3 and 4 a succeeded run with a thread appends its turns
  between (2) and (3), with its own credential (amended 2026-11-12, S30-2; *Slices 3 and 4
  additions*). A user's cancel of a running run is applied by the lease-holding worker
  in that order. If no worker holds the lease (crash), the run's box is removed by M10's sweeper, which
  needs no run credential (M10 *Box sweeper*), and the expired credential is already dead.
- **What the broker does with a dead hash**: refuses with `broker.run_ended` and drops its cache entry
  (M10); because the credential lives exactly as long as the claim and is revoked after the drain, no
  usage of a finished call is lost.

### Step work — phase 4 (finished at phase 4 start, 2026-11-18)

Box steps only (P4S-15): `tool.call`, the `data.*` kinds (`data.code` included) and the box output kinds.
Platform nodes never reach the box. One step is one activation of one node over its items; a retry is a new
`attempt` of the same `step_id`.

```python
Item = dict[str, Any]                         # one JSON object (6.8)

class FileRef(BaseModel):                     # a file inside an item, P4S-18; serialised with the key "$file"
    file_id: str = Field(alias="$file")       # file_…, an M18 file of the run
    name: str
    content_type: str
    size: int                                 # bytes

class ItemsRef(BaseModel):                    # a list stored as JSON Lines through M18, P4S-18
    file_id: str                              # owner kind `run`
    count: int                                # items in the file
    size_bytes: int

class CodeSource(BaseModel):                  # a data.code node's source, forwarded and never run by M9 (ADR 0004)
    language: Literal["python3.12"] = "python3.12"
    source: str                               # defines `def run(item: dict) -> dict | list[dict] | None` in per_item
                                              # mode, `def run(items: list[dict]) -> list[dict]` in all_items mode

class StepAssignment(BaseModel):
    step_id: str                              # stp_…
    node_id: str
    node_kind: NodeKindRef                    # M08's
    mode: Literal["per_item", "all_items"]
    items: list[Item] | ItemsRef              # by reference when over the threshold
    resolved_settings: list[dict] | dict | ItemsRef
                                              # every expression in the node's settings already evaluated by M9:
                                              # a list aligned with `items` when any setting is a per-item
                                              # expression (per_item mode, and data.sort / data.aggregate keys),
                                              # one dict otherwise; an ItemsRef when `items` is one (P4S-25)
    tool: ToolPin | None                      # tool.call, output.message, output.webhook: the frozen pin
    code: CodeSource | None                   # data.code
    attempt: int                              # 1 for the first, +1 per retry
    timeout_s: int                            # data.code: per invocation (default 30, at most 300, P4S-20);
                                              # otherwise per item (tool call or output), 300
    item_reference_threshold_bytes: int       # the tenant's item_reference_threshold_mb × 1,048,576
    connection_id: str | None                 # the connection the node's own settings name; None: it names none.
                                              # Always present, read from the published node, never from `routes`
    routes: list[StepRoute] = []              # the box routes of `connection_id` and no other: a route of any other
                                              # connection is refused; left off the wire when empty
                                              # (*Amendments (2026-12-26, OpenAgenticFramework#31)*)

class StepRoute(BaseModel):
    route: str                                # <connection_id>.<template>
    base_url: str                             # this installation's broker address of the route
    connection_id: str

class StepError(BaseModel):
    code: Literal["step.timeout", "step.process_limit", "step.code_error", "step.tool_error",
                  "step.output_too_large", "step.file_unreadable"]
    message: str                              # platform text; never data in a summary-only run
    item_index: int | None                    # None for all_items mode
    details: dict[str, Any] = {}              # step.code_error: `exception_type` (*Code error details*)

class StepResult(BaseModel):
    status: Literal["succeeded", "failed", "limit_hit"]
    outputs: dict[str, list[Item] | ItemsRef] # port name -> the items that succeeded, in input order
    error: StepError | None                   # a failure of the whole step; outputs are then empty
    item_errors: list[StepError] = []         # per_item mode: one entry per failed item, with item_index (P4S-25)
    duration_ms: int
    tokens: int | None                        # None: the step called no model

class StepWork(Protocol):
    async def get_step_work(self, ctx: TenantContext, run_id: str, fencing: int, idempotency_key: str) -> StepAssignment | None:
        """Assign the next box step the interpreter decided, or None (204) when none is ready for the box;
        a repeat returns the same assignment (see *Assignment is idempotent*)."""
        # Kinds: run (own run). Callers: oaf-orchestrator (the workflow box's step executor, R11).
    async def report_step_result(self, ctx: TenantContext, run_id: str, step_id: str, fencing: int, result: StepResult) -> None:
        """Record the result and advance the frontier in the same transaction (P4S-16). A second report for a
        step already advanced is run.step_not_found."""
        # Kinds: run (own run). Callers: oaf-orchestrator.
    async def get_step_items(self, ctx: TenantContext, run_id: str, node_id: str, item_index: int | None) -> list[Item]:
        """A node's output items in a past run (all of them, or one), for M08's pinned samples and preview by
        reference; refuses a summary-only run with run.data_not_kept."""
        # Kinds: session, api_key, run (on-behalf-of: only while serving `previewExpression`, and only
        # for a run whose workflow is in the calling run's `run_workflows` binding; glue#367 round 1),
        # delegation, job (glue#507: M08's `run.run.*` consumer grading a node-named workflow test
        # at its run's end. Only a plain job, bound to nothing -- a job bound to an alert rule, a
        # trigger firing (even after its trigger is deleted) or an OAuth flow is auth.forbidden
        # before any run is read, whatever run it names -- and only for an ended (any terminal)
        # workflow test run of a frozen test snapshot in its own tenant; any other run of the
        # tenant is auth.forbidden).
        # Callers: oaf-api (M8), oaf-api's event worker (M8's run-end job, with the job credential).
        # An on-behalf-of run is never admitted for a run merely
        # because its user may see it: outside `previewExpression`, or for a run of an unbound workflow,
        # the call is auth.forbidden. M9 decides the bound half by asking
        # M01.authorize(ctx, "workflow.read", Target(ref=TargetRef(kind="workflow", id=<the run's workflow>)))
        # under the same credential, which applies M15's `run_workflows` row; it keeps no copy of it.
        # The internal request also carries `operation_id: str | None` (additive, oaf-kernel#241): the
        # public operation the caller serves, since `CURRENT_OPERATION` does not cross into
        # oaf-orchestrator. M9 serves the call under it and forwards it to M1 when it re-asks the read.
```

**What a result means** (P4S-25). `succeeded`: no `error` and no `item_errors`; `outputs` hold every
item. `failed`: either `error` is set — the whole step failed (an `all_items` node, a step that could not
start, a code runner that could not be reached) and `outputs` are empty — or `item_errors` is not empty,
in which case `outputs` hold the items that succeeded and each failed item has exactly one entry in
`item_errors`. An item is in exactly one of the two. `limit_hit`: a run limit (time, spend) stopped the
step; outputs and errors are ignored and M9 ends the run `timed_out`. After the last attempt M9 applies
the node's `on_error` to the failed items only: `continue` and `error_edge` keep the successful items on
their ports and add an error item per failed one; `stop` fails the run. A retry is a new attempt of the
whole step; M9 keeps the last attempt's result.

**Assignment is idempotent** (P4S-18). `getStepWork` is a `POST` with an `Idempotency-Key`: it records
the step as assigned to the claim, and a repeat at the same fencing — the same key, or any call before
the assigned step is reported — returns **the same** `StepAssignment`, so an executor that restarts
inside one claim resumes the step instead of losing it. A new claim (a higher fencing) gets the
unreported step again as a new attempt.

**Rules.** `get_step_work` and `report_step_result` refuse a stale `fencing` with
`run_operation.stale_fencing`. `get_step_items` is a read of a past run (a person's, or M08's
test-grading job's, glue#507), takes no fencing, and is never called by the box. Every `write_act` tool call inside a step goes through `begin_operation` with the key M9
derives from `(run, step_id, item_index)`, the same on every attempt, so a retried or re-claimed step is
answered from the ledger. An output port whose items as compact UTF-8 JSON exceed
`item_reference_threshold_bytes` is uploaded by the executor as JSON Lines and reported as `ItemsRef`; a
list over the threshold reported inline is refused (`request.validation`). A `FileRef` is never inlined
content. 
**Step error keys** (`StepError.code`, plus `step.agent_message_missing`, which a platform step raises and the box never reports (amended 2026-11-27, OpenAgenticFramework#534); platform text in the kernel catalogue):

| key | en | es |
|---|---|---|
| `step.timeout` | The step took longer than its time limit. | El paso tardó más que su límite de tiempo. |
| `step.process_limit` | Process limit reached in a code node. | Se alcanzó el límite de procesos en un nodo de código. |
| `step.code_error` | The code in this step raised an error. | El código de este paso produjo un error. |
| `step.tool_error` | The tool returned an error. | La herramienta devolvió un error. |
| `step.output_too_large` | The output is too large; return a file instead. | La salida es demasiado grande; devuelve un archivo en su lugar. |
| `step.file_unreadable` | A file this step needs could not be read. | No se pudo leer un archivo que este paso necesita. |
| `step.agent_message_missing` | The agent step got no message: its incoming connection must map one into `task`. | El paso del agente no recibió ningún mensaje: su conexión de entrada debe asignar uno a `task`. |

**Code error details** (amended 2026-12-17, oaf-kernel#52). On a `step.code_error`, `StepError.details`
may carry `exception_type`: the class name of the exception the code raised (`KeyError`, or dotted like
`json.decoder.JSONDecodeError`), never its message or traceback; at most 128 characters matching
`^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$`. It is omitted otherwise, and for every other code.
It is optional, and reaches `run.step.failed` in its `error`; a reader that finds the key absent or failing
the same check treats it as absent. *Producer rule:* code can define an exception class under any name, a
secret included, so a producer sends the name only for a built-in class (bare) or a class from a short list
of standard-library modules (module-qualified), verified by class identity, never by name. A user-defined or
third-party class is reported by its first verified base (`ParseError(ValueError)` is sent as `ValueError`);
when no base verifies, the key is omitted. Consumers must still validate: the pattern is a shape check and
does not prove the name was verified. The kernel holds the check as `STEP_EXCEPTION_TYPE_PATTERN`,
`STEP_EXCEPTION_TYPE_MAX_LENGTH`, `is_step_exception_type` and `step_exception_type`.

### The internal-operation declaration (`OrchestratorInternalV1`)

The Protocols above are the in-process shape. The internal listener mounts one declaration in
`oaf_kernel.contracts.m09_orchestrator`, written like M10's `RunnerInternalV1` and called by every
other service from the same declaration (ruled 2026-11-03 (run-ahead), oaf-kernel#20; this module name supersedes the
`oaf_kernel.contracts.m09` spelling at the head of this section, and the bare service names below supersede the
`oaf-…` spellings in the Protocol comments, which name the same services):

```python
@contract(module="m09", major=1)               # /internal/m09/v1/<operation>
class OrchestratorInternalV1(Protocol):
    @operation(
        callers=frozenset({"api"}),            # the bare service name (ADR 0020 point 3)
        kinds=frozenset({"session", "api_key", "run", "delegation", "job"}),
        mutating=True,
        errors=("run.definition_not_found", "run.definition_not_published", "run.child_not_pinned",
                "run.bundle_check_failed", "auth.forbidden"),
    )
    async def start_run(self, request: StartRunRequest) -> StartRunResponse: ...

    @operation(callers=frozenset({"runner"}), kinds=None, mutating=False,
               errors=("auth.forbidden",))      # no tenant credential, no tenant data
    async def claim_is_current(self, request: ClaimIsCurrentRequest) -> ClaimCurrent: ...

    @operation(callers=frozenset({"orchestrator"}), kinds=frozenset({"session"}), mutating=True,
               errors=("run_settings.cap_out_of_range", "auth.forbidden"))
    async def set_default_run_cap(self, request: SetDefaultRunCapRequest) -> Done: ...

    @operation(callers=frozenset({"triggers"}), kinds=frozenset({"job"}), mutating=True,
               errors=("run.trigger_limit_reached", "auth.unauthenticated", "auth.forbidden"))
    async def start_triggered_run(self, request: StartTriggeredRunRequest) -> StartTriggeredRunResponse: ...
    # … one method per row of the table below, in the same shape.
```

- **One request model and one response model per operation**, named `<Op>Request` / `<Op>Response` in
  CamelCase of the operation, and **none carries a tenant id** (the tenant is the credential's, rules 1)
  **except `SetTenantRunCapRequest.workspace_id`**, the one R9 exception: an operator names a tenant as the
  object, and the test exempts exactly that field (ruled 2026-11-03 (run-ahead), review round 1).
  A request holds the Protocol's parameters except `ctx`; a response holds the Protocol's return value. A
  returned model's fields are the response's fields, a list is `items`, and the two optional results
  (`get_triggered_run`, `await_trigger_response`) are one optional field, `run` and `response`.
- **Scalars are wrapped**: `RunCommitted(committed: bool)` (the shape of `m09_orchestrator.run_committed`'s
  answer; it is M11's definer-side lookup, not a listener operation), `Cancelled(count: int)`
  (`cancel_runs_of`), `ClaimCurrent(current: bool)` (`claim_is_current`) and `Done()` (every operation that
  returns nothing). `ClaimCurrent` and `Done` **are** the response models of those operations; there is no
  `ClaimIsCurrentResponse` or `SetDefaultRunCapResponse` (ruled 2026-11-03 (run-ahead), review round 1). `export_runs_for_tenant` is a cursor page: `RunExportBatch(records: list[RunExportRecord],
  next_cursor: str | None)`, its request taking the cursor.
- **Callers are bare service names** (`api`, `orchestrator`, `runner`, `triggers`), and **only callers that
  section 2's Protocol comments name** are listed (ruled 2026-11-03 (run-ahead), review round 1): an operation with no comment of its own takes the caller of
  its subsection's named operations (`list_runs`, `cancel_run` and `send_input` take `api` as `get_run` does;
  `read_events` takes `api` as the other event reads do; `complete_operation` takes `orchestrator` as
  `begin_operation` does, and `get_operation` takes `orchestrator` and `api` (amended 2026-11-28,
  OpenAgenticFramework#597: M06's and M08's write boundary reads the entry's `change_risk`); the pending-action reads and `answer_pending_action` take `api`, and
  `create_pending_action` both, as its comment names). No operation lists a caller no such comment supports.
- **Kinds are as section 2 states each operation** (an operation whose Protocol comment names none takes the
  kinds of its section 3 row). `queue_health` and `claim_is_current` take **no tenant credential**
  (`kinds=None`) and answer **no tenant data**. The operator run-settings operations
  (`set_default_run_cap`, `set_tenant_run_cap`) take `kinds={"session"}` and the implementation runs
  `M01.require_operator`; they are **never** `kinds=None`, which would drop the session check.
  `start_triggered_run`, `get_triggered_run` and `await_trigger_response` admit only `job`, from `triggers`.
  `start_run` also admits `job`, from `api` only, and only a `job` bound to an alert rule, for the one
  start that binding allows (amended 2026-11-20, glue#372, P4S-40; section 2 *Runs*).
  `export_runs_for_tenant` is `session (owner)`: `kinds={"session"}` and the implementation authorizes the
  owner role (ruled 2026-11-03 (run-ahead), review round 1).
- **`mutating` is true for every operation except `get_*`, `list_*`, `read_events`, `queue_health`,
  `claim_is_current`, `export_runs_for_tenant` and `await_trigger_response`** (ruled 2026-11-03 (run-ahead), review round 1). The export writes
  nothing (a mutating declaration would copy every exported page into `oaf_internal_idempotency` for 24 hours,
  beyond run retention and the tenant purge), and `await_trigger_response` only waits (M11's job writes the
  firing row), so a replayed `None` would outlive the answer.
- **Idempotency keys** (ADR 0020 amendment 7) are derived from the logical operation; for `begin_operation` the
  key **includes the ledger entry's state version**, so the box's second call for the same `(run, step, item)`
  after an approval is answered from the ledger's current state (`proceed`) and is not a replay of the earlier
  `await_approval` (ruled 2026-11-03 (run-ahead), review round 1).
- **Errors per operation are its section 3 row plus `auth.forbidden`.**

| Operation | Callers | Kinds | Mutating | Errors (besides `auth.forbidden`) |
|---|---|---|---|---|
| `start_run` | `api` | session, api_key, run, delegation; `job` bound to an `alert_rule` only, for its rule's published workflow (glue#372) | yes | `run.definition_not_found`, `run.definition_not_published`, `run.child_not_pinned`, `run.bundle_check_failed`; slices 3 and 4 add `agent.memory_off`, `thread.key_invalid`, `thread.not_found`, `thread.busy`, `run.idempotency_conflict`, `request.validation` (amended 2026-11-12, S30-2, S30-3) |
| `get_run` | `api` | session, api_key, run, delegation | no | `run.not_found` |
| `list_runs` | `api` | session, api_key, run, delegation | no | `request.validation`, `request.bad_cursor` |
| `cancel_run` | `api` | session, api_key, delegation | yes | `run.not_found`, `run.not_cancellable` |
| `send_input` | `api` | session, api_key, delegation | yes | `run.not_found`, `run.not_long_lived`, `run.not_accepting_input` |
| `list_inputs` | `orchestrator` | run | no | `run.not_found`, `run_operation.stale_fencing` |
| `cancel_runs_of` | `api` | session, api_key | yes | none |
| `export_runs_for_tenant` | `api` | session (owner) | no | none |
| `queue_health` | `api` | none | no | none |
| `get_run_pins` | `runner`, `api` | run, session, api_key | no | `run.not_found` |
| `append_events` | `orchestrator` | run | yes | `run.not_found`, `run.event_type_invalid`, `run.event_too_large`, `run.ended`, `run_operation.stale_fencing` |
| `read_events` | `api` | session, api_key, run, delegation | no | `run.not_found`, `run.event_cursor_invalid` |
| `report_box_state` | `runner` | run | yes | `run_operation.stale_fencing` |
| `claim_is_current` | `runner` | none | no | none |
| `begin_operation` | `orchestrator` | run | yes | `run_operation.stale_fencing`, `run_operation.intent_mismatch`, `run.ended` |
| `complete_operation` | `orchestrator` | run | yes | `run_operation.not_found`, `run_operation.stale_fencing`, `run_operation.already_completed` |
| `get_operation` | `orchestrator`, `api` | run | no | `run_operation.not_found` |
| `create_pending_action` | `orchestrator`, `api` | session, api_key, run, delegation | yes | `pending_action.run_not_waitable`, `pending_action.deadline_invalid`, `pending_action.deadline_outcome_not_allowed`, `pending_action.kind_not_allowed`, `pending_action.changed_since_approval` |
| `get_pending_action` | `api` | session, api_key, run, delegation | no | `pending_action.not_found` |
| `list_pending_actions` | `api` | session, api_key, delegation | no | `request.bad_cursor` |
| `answer_pending_action` | `api` | session, api_key, delegation, approval_link | yes | `pending_action.not_found`, `pending_action.already_answered`, `pending_action.self_answer`, `pending_action.expired`, `pending_action.form_invalid` |
| `consume_approved_action` | `api` | run | yes | `pending_action.not_approved`, `pending_action.changed_since_approval`, `pending_action.already_used` |
| `start_triggered_run` | `triggers` | job (bound to a firing; amended 2026-11-17, oaf-api#420) | yes | `run.trigger_limit_reached`, `auth.unauthenticated` (firing credential revoked before commit), `auth.forbidden` (a firing key other than the one the credential's binding names; a `target` or `source_node_id` other than the bound trigger's row pins, oaf-kernel#216, oaf-orchestrator#104) |
| `get_triggered_run` | `triggers` | job | no | none |
| `await_trigger_response` | `triggers` | job | no | none |
| `get_run_settings` | `api` | session, api_key | no | none |
| `update_run_settings` | `api` | session, api_key | yes | `run_settings.retention_out_of_range` |
| `set_default_run_cap` | `orchestrator` | session (operator) | yes | `run_settings.cap_out_of_range` |
| `set_tenant_run_cap` | `orchestrator` | session (operator) | yes | `tenant.not_found`, `run_settings.cap_out_of_range` |
| `get_step_work` | `orchestrator` | run | yes | `run.not_found`, `run_operation.stale_fencing`, `run.ended` |
| `report_step_result` | `orchestrator` | run | yes | `run.step_not_found`, `run_operation.stale_fencing`, `run.ended`, `request.validation` |
| `get_step_items` | `api`, `worker` | session, api_key, run (on-behalf-of: serving `previewExpression`, bound run only; glue#367; the request's `operation_id` names the served operation, oaf-kernel#241), delegation, job (a plain, unbound job; an ended workflow test run of a frozen test snapshot in its own tenant only; glue#507) | no | `run.not_found`, `run.step_not_found`, `run.data_not_kept`, `auth.forbidden` (an on-behalf-of run outside `previewExpression`, or for a run whose workflow is not in its `run_workflows` binding; a bound job, or a job for any run but an ended workflow test run) |
| `list_run_steps` | `api` | session, api_key, delegation | no | `run.not_found` (amended 2026-11-19, glue#356) |

The three step-work rows are phase 4 (P4S-18); `get_step_work` is mutating because it records the step as
assigned to the claim, and its idempotency key is the request's `Idempotency-Key` (ADR 0020 amendment 7).

## 3. Public API

Served by `oaf-orchestrator`, which also serves M9's internal API and the SSE stream; M12's gateway
routes the public `/v1/runs…`, `/v1/pending-actions…`, `/v1/settings/runs` and stream endpoints to it
(ruling R11). All paths are under `/v1`.
Lists are `Page[T]` with `limit` and `cursor` (rules 9). Mutating calls take an `Idempotency-Key`
header. No path or body names a tenant.

| Method | Path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|---|
| POST | `/v1/runs` | `startRun` | `{definition:{kind,id,version?}, input, test?, thread_key?, parent_run_id?, awaited?, untrusted_input?}` (`version` omittable for `kind="agent"`, amended 2026-11-13, P3S-17); header `Idempotency-Key?` (`untrusted_input` and the key's replay rule amended 2026-11-12, S30-3) | 202 `Run` | `run.definition_not_found`, `run.definition_not_published`, `run.child_not_pinned`, `run.bundle_check_failed`, `auth.forbidden`; `agent.memory_off`, `thread.key_invalid`, `thread.not_found`, `thread.busy`, `run.idempotency_conflict` (S30-2, S30-3) | session, api_key, run (pinned children), delegation |
| GET | `/v1/runs` | `listRuns` | query `agent_id`, `workflow_id`, `trigger_id`, `status`, `parent_run_id`, `started_after`, `started_before`, `definition_kind`, `started_by`, `limit`, `cursor` (`definition_kind` and `started_by` amended 2026-12-17, oaf-kernel#50) | `Page[RunSummary]` | `request.validation`, `request.bad_cursor` | session, api_key, delegation, run (on-behalf-of) |
| GET | `/v1/runs/{run_id}` | `getRun` | — | `Run` (with `data_kept`; no usage field: the run view reads usage from `M04.get_run_spend`, amended 2026-11-18, oaf-kernel#173) | `run.not_found` | session, api_key, run (own, and its own awaited children; amended 2026-11-18, oaf-kernel#166), run (on-behalf-of), delegation |
| POST | `/v1/runs/{run_id}/cancel` | `cancelRun` | `{reason?}` | `Run` | `run.not_found`, `run.not_cancellable` | session, api_key, delegation |
| GET | `/v1/runs/{run_id}/steps` | `listRunSteps` | `limit`, `cursor` | `Page[Step]` | `run.not_found` | session, api_key, delegation |
| POST | `/v1/runs/{run_id}/inputs` | `sendRunInput` | `{payload, event_key?}` (`event_key` resumes a workflow run waiting on that key, phase 4, P4S-19) | 202 `{seq}` | `run.not_found`, `run.not_long_lived`, `run.not_accepting_input` | session, api_key, delegation |
| GET | `/v1/runs/{run_id}/inputs` | `listRunInputs` | `fencing`, `after_seq` | `{items:[RunInput]}` | `run.not_found`, `run_operation.stale_fencing` | run (own) |
| GET | `/v1/runs/{run_id}/events` | `listRunEvents` | `after` (`<epoch>.<seq>`), `limit` | `{items:[RunEvent], reset:bool}` | `run.not_found`, `run.event_cursor_invalid` | session, api_key, run (own), run (on-behalf-of), delegation |
| GET | `/v1/runs/{run_id}/events/stream` | `streamRunEvents` | header `Last-Event-ID` or `?after=` | `text/event-stream` | `run.not_found`, `run.event_cursor_invalid` | session, api_key, delegation |
| POST | `/v1/runs/{run_id}/events` | `appendRunEvents` | `{fencing, events:[{type,payload,schema_version?}]}` | `{items:[{id,seq}]}` | `run.not_found`, `run.event_type_invalid`, `run.event_too_large`, `run.ended`, `run_operation.stale_fencing` | run (own) |
| POST | `/v1/runs/{run_id}/operations` | `beginOperation` | `{step_id, item_index, tool:{package,version,schema_version}, fencing, args_digest}` | `LedgerDecision` | `run_operation.stale_fencing`, `run_operation.intent_mismatch`, `run.ended` | run (own) |
| PUT | `/v1/runs/{run_id}/operations/{key}` | `completeOperation` | `{fencing, outcome:{state, result?, error?}}` | `LedgerEntry` | `run_operation.not_found`, `run_operation.stale_fencing`, `run_operation.already_completed` | run (own) |
| GET | `/v1/runs/{run_id}/operations/{key}` | `getOperation` | — | `LedgerEntry` | `run_operation.not_found` | run (own) |
| POST | `/v1/runs/{run_id}/step-work` | `getStepWork` | `{fencing}`; headers `Idempotency-Key` (a repeat returns the same assignment, P4S-18) and `Step-Connection: named` (the box reads `connection_id`; *Amendments (2026-12-26, OpenAgenticFramework#31)*) | `StepAssignment` or 204 | `run.not_found`, `run_operation.stale_fencing`, `run.ended` | run (own) — *phase 4* |
| POST | `/v1/runs/{run_id}/steps/{step_id}/result` | `reportStepResult` | `{fencing, result: StepResult}` | 204 | `run.step_not_found`, `run_operation.stale_fencing`, `run.ended`, `request.validation` | run (own) — *phase 4* |
| POST | `/v1/pending-actions` | `createPendingAction` | `PendingActionCreate` (`confirms` with the draft `revision` required for `assistant_change`) | 201 `PendingAction` (an `assistant_change` carries the platform-rendered `change_diff`) | `pending_action.run_not_waitable`, `pending_action.deadline_invalid`, `pending_action.deadline_outcome_not_allowed`, `pending_action.kind_not_allowed`, `pending_action.changed_since_approval` (revision not current) | session, api_key, run (incl. on-behalf-of), delegation |
| GET | `/v1/pending-actions` | `listPendingActions` | `status`, `kind`, `run_id`, `limit`, `cursor` | `Page[PendingAction]` | `request.bad_cursor` | session, api_key, delegation |
| GET | `/v1/pending-actions/{action_id}` | `getPendingAction` | — | `PendingAction` | `pending_action.not_found` | session, api_key, run (own run's), delegation |
| POST | `/v1/pending-actions/{action_id}/approve` | `approvePendingAction` | `{comment?}` | `PendingAction` | `pending_action.not_found`, `pending_action.already_answered`, `pending_action.self_answer`, `pending_action.expired` | session, api_key, delegation, approval_link (R16) |
| POST | `/v1/pending-actions/{action_id}/reject` | `rejectPendingAction` | `{comment?}` | `PendingAction` | as above | session, api_key, delegation, approval_link (R16) |
| POST | `/v1/pending-actions/{action_id}/submit` | `submitPendingActionForm` | `{values, comment?}` | `PendingAction` | as above, `pending_action.form_invalid` | session, api_key, delegation — *phase 4* |
| GET | `/v1/settings/runs` | `getRunSettings` | — | `{retention_days, item_reference_threshold_mb}` (second field phase 4, P4S-17) | — | session, api_key |
| PUT | `/v1/settings/runs` | `updateRunSettings` | `{retention_days, item_reference_threshold_mb?}` | `{retention_days, item_reference_threshold_mb}` | `run_settings.retention_out_of_range`; `request.validation` (threshold outside 1..100, P4S-17) | session, api_key |
| PUT | `/v1/operator/workspaces/{workspace_id}/run-cap` | `setWorkspaceRunCap` | `{cap \| null}` | `{cap}` | `tenant.not_found`, `run_settings.cap_out_of_range` | session (operator; allow-listed, ruling R9) |
| PUT | `/v1/operator/run-cap` | `setDefaultRunCap` | `{cap}` | `{cap}` | `run_settings.cap_out_of_range` | session (operator) |

**The SSE stream** (ADR 0015 rules 6–8, Consequences): ids are `<epoch>.<seq>`; the server registers for
live events before reading the backlog and drops anything at or below the last seq sent; it sends
`retry: 1000` first, `X-Accel-Buffering: no`, and a comment every 15 s; it allows the UI's configured
origin; a `Last-Event-ID` with another epoch gets `event: reset` instead of a resume; a malformed id is
400 `run.event_cursor_invalid` (never 500); a slow subscriber is dropped to resume from the table
(bounded queue); idle hubs are evicted. Fan-out is keyed by tenant and checked against the
subscriber's credential (ADR 0014, open bug class); the open stream re-checks its credential every 5 s
with `M01.is_credential_live` (ADR 0009 point 6; M12's `StreamGuard` rule, applied where the stream is
served).

**What a run credential may do here** (design 6.1): read and append its own run's events and inputs,
use its own ledger, create pending actions for its own run, start the children its version pins
(`startRun` with `parent_run_id` = itself), and read with `getRun` itself and its own **awaited**
children, whose output is the parent's tool result (amended 2026-11-18, oaf-kernel#166). Any other run,
including a child it started without awaiting, is refused. The meta assistant's run (`run (on-behalf-of)`, R12, R20)
may also read runs and their events the on-behalf-of user may see (`getRun`, `listRuns`,
`listRunEvents`; 6.7 "explain"). Anything else is `auth.forbidden`. The **broker token** is
accepted by none of these endpoints (rules 1, ADR 0019 rule 2).

### Secondary reads for an on-behalf-of run (amended 2026-11-19, glue#357)

Creating an `assistant_change` pending action reads the **draft being confirmed**, which is not this
module's data and not the call's target: M9 calls the target module's `approval_view(ctx, target_id,
revision)` under the caller's own credential (R26), and that read is `workflow.read` or `agent.read`,
both `run_scope = "pinned_child"`. From the assistant's `run (on-behalf-of)` — the only credential an
`assistant_change` is ever created by — it was therefore refused. So the operation names the reads it checks,
and M1 admits exactly those while it is served, with steps 2–4 evaluated for the on-behalf-of user
(M01 *How `authorize` decides* step 1, `OperationReads`). Only a read may be named, nothing else is
widened, and a plain run is unchanged — it creates pending actions for its own run and reads no draft.

| Operation | Secondary reads | Bound to | Read on, and why |
|---|---|---|---|
| `createPendingAction` | `workflow.read`, `agent.read` | `confirmed_target` | for an `assistant_change` only: the draft its `confirms` names, read through `M08.approval_view` or `M06.approval_view` for the content hash and the rendered diff the approver sees (R26). Each is admitted on that one target and no other: a read on another workflow or agent, even one the user can see, is `auth.forbidden`, and a pending action of any other kind admits no read. The kind of the target decides which of the two is checked |

The reads are the **served** operation's, so neither `approval_view` nor the internal
`create_pending_action` carries a row of its own: M1 reads `CURRENT_OPERATION`, and an internal caller
that is not serving `createPendingAction` is decided exactly as before.

## 4. Events

### Emitted

Run events are rows of `run_events`, wrapped in the kernel `Event` envelope (id `evt_…`, tenant,
type, time, actor, payload, `schema_version`), and delivered over SSE and to outbound webhooks (M12).
Every payload carries `run_id`; step events carry `step_id` and, for workflows, `node_id` (ADR 0008
needs the node id; see Open questions). In a summary-only run, payload fields marked *data* are
omitted and errors carry no data (6.10).

| Type | Payload |
|---|---|
| `run.run.queued` | `run_id`, `definition`, `trigger`, `parent_run_id`, `test` |
| `run.run.starting` | `run_id`, `attempt`, `fencing` |
| `run.run.started` | `run_id`, `box_id`, `runner_id?` (the remote runner the box is on; absent for a local box, glue#42) |
| `run.run.generation_assigned` (amended 2026-12-09, OpenAgenticFramework#33 and #34) | `run_id`, `release_generation`, `reason` (`created`, or `first_claim` / `upgrade` for a run from before #34), `source` (`frozen` or `current`) |
| `run.run.waiting` | `run_id`, `wait_kind`, `pending_action_id?`, `wake_at?` |
| `run.run.resumed` | `run_id`, `wait_kind`, `box_id` |
| `run.run.paused` | `run_id`, `snapshot_file_id` (long-lived run, box destroyed, 6.6) |
| `run.run.succeeded` | `run_id`, `output` (*data*) |
| `run.run.failed` | `run_id`, `definition` (kind, id, version), `step_id?`, `reason` |
| `run.run.cancelled` | `run_id`, `by` (actor), `reason?` |
| `run.run.timed_out` | `run_id`, `limit` (`max_run_time`, `max_steps`, `max_spend`, `parent_limit`) |
| `run.step.started` | `run_id`, `step_id`, `node_id?`, `item_index?`, `attempt` |
| `run.step.succeeded` | `run_id`, `step_id`, `output` (*data*), `duration_ms`, `tokens?` |
| `run.step.failed` | `run_id`, `step_id`, `error`, `will_retry` |
| `run.step.skipped` | `run_id`, `step_id`, `node_id`, `reason` (`no_items`, `branch_not_taken`, `upstream_skipped`, `already_responded`; P4S-15, P4S-26) |
| `run.log.appended` | `run_id`, `step_id?`, `line` (*data*) |
| `run.engine.started` | `run_id`, `engine`, `engine_version`, `model` (box-reportable) |
| `run.engine.finished` | `run_id`, `usage` (tokens or `unknown`) (box-reportable; M9 then decides `run.run.succeeded`) |
| `run.engine.failed` | `run_id`, `code`, `message` (box-reportable; M9 then decides `run.run.failed`) |
| `run.limit.reached` | `run_id`, `limit` (`max_steps`, `max_spend`, `max_run_time`) (box-reportable) |
| `run.output.produced` | `run_id`, `step_id?`, `answer?` and `data?` (*data*), `file_ids[]` |
| `run.llm_call.started` | `run_id`, `step_id?`, `provider`, `requested_model`, `fallback_of?`, `step?` (box-reportable, sent before each model call; no *data* field, so kept whole for a summary-only run; amended 2026-11-18, oaf-kernel#176). **A closed schema** (`LlmCallStartedPayload`): no other field; `provider` matches `^[a-z]{2,8}_[A-Za-z0-9_]{1,64}$`, the two model fields `^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$`, `step_id` `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`, `step` an integer `>= 1`. **And only platform-known ids** (oaf-kernel#178 review round 2): `(provider, requested_model)` must be a model the run's frozen definition pins (its model or its fallback list, M06 `pinned_models`) and `fallback_of`, when present, one of those model names; a run that pins no model admits none. `appendRunEvents` refuses anything else with `request.validation`, reporting a count of problems and never a field name or value, so no prompt text or secret can ride on an event every run keeps |
| `run.llm_call.completed` | `run_id`, `step_id?`, `provider`, `requested_model`, `fallback_of?`, `latency_ms`, `usage?` (engine trace; usage of record is the broker's, ADR 0001 rule 7) |
| `run.tool_call.started` / `run.tool_call.completed` | `run_id`, `step_id?`, `tool_id`, `schema_version`, `input`/`output` (*data*), `error?`, `untrusted`, `ledger_key?` |
| `run.progress.reported` | `run_id`, `message`, `percent?` |
| `run.input.received` | `run_id`, `seq` |
| `run.input.accepted` | `run_id`, `seq` (box-reportable: the engine starts work on that input) |
| `run.input.marked_untrusted` | `run_id`, `step_id?`, `source` (`tool_result`, `knowledge_file`, `knowledge_url`, `run_input`), `ref` (reported by M7 engines or the step executor; recorded by M9, 8.1) |
| `run.operation.intended` / `.succeeded` / `.failed` / `.outcome_unknown` / `.reconciled` | `run_id`, `step_id`, `key`, `tool`, `approval?` (`safe_after_untrusted`, `act_without_asking`, `first_build` or `change_risk`), `enabled_by?` (with `act_without_asking` or `first_build`), `elements?` (with `change_risk`; amended 2026-11-27, OpenAgenticFramework#572, #591 and #597) |
| `run.child.started` | `run_id`, `child_run_id`, `awaited` |
| `run.child.resolved` | `run_id`, `child_run_id`, `outcome` |
| `run.child_result.ignored` | `run_id`, `child_run_id` (arrived after the parent moved on, 6.6) |
| `run.pending_action.created` / `run.pending_action.approved` / `run.pending_action.rejected` / `run.pending_action.expired` / `run.pending_action.cancelled` | `pending_action_id`, `kind`, `run_id?`, `by?`, `approval?` and `enabled_by?` (`.approved` by the act-without-asking setting or a build conversation's waiver only: `act_without_asking`, `first_build` or `build_without_asking`; amended 2026-11-27, OpenAgenticFramework#572 and OpenAgenticFramework#591) (a pending action with no run is written to M9's `outbox`, ruling R10) |
| `run.box.lost` | `run_id`, `box_id`, `reason` (`backend_gone`, `lease_expired`, `runner_offline` — the last when a remote runner stopped answering and its leases expired, glue#42) |

**The two readers are not the same reader** (2027-01-01, glue#57). The SSE stream serves a credential
the gateway has already resolved, inside the platform, and passes the payload through. An outbound
webhook leaves the platform for an address a tenant typed, and its consumer loop holds no credential
at all: it reads through `m09_orchestrator.read_run_events(bigint, int)`, which answers event ids,
types and the allowlisted id fields and **never a payload body** (README *Event consumers: which
credential*, step 1). So M12 can say what a delivery's body is without asking anything of this
module: the reader it is allowed to use cannot return a run's output, its log lines or its tool
calls, whether or not the run is summary-only. A subscriber is told which run finished and fetches
the rest with its own credential (M12 section 2b *Outbound webhooks*). Three event types go out this
way — `run.run.succeeded`, `run.run.failed`, `run.pending_action.created` — and adding a fourth is a
change to M12's subscribable set, not to this one.

**Box-reportable types** (accepted on `appendRunEvents` from the run's own credential; anything else is
`run.event_type_invalid`): `run.engine.started`, `run.log.appended`, `run.output.produced`,
`run.engine.finished`, `run.engine.failed`, `run.llm_call.started` (amended 2026-11-18, oaf-kernel#176), `run.llm_call.completed`, `run.tool_call.started`,
`run.tool_call.completed`, `run.progress.reported`, `run.input.marked_untrusted`, `run.limit.reached`,
`run.input.accepted`. M07's contract says which an engine must send.

Engines must report started, log line, output, finished and failed; LLM calls, tool calls and progress
are optional and declared per engine (6.6). An engine's "finished" and "failed" become the
`run.run.succeeded` / `run.run.failed` transitions; M9 decides the transition, not the box.

### Consumed

| Type | From | Effect |
|---|---|---|
| `tenancy.tenant.suspended` | M2 | cancel queued and running runs (their boxes are removed by M10's sweeper); waiting runs stay waiting and cannot resume (6.2) |
| `tenancy.tenant.reactivated` | M2 | waiting runs may resume again |
| `tenancy.tenant.deleted` | M2 | cancel **every** run of the tenant at once, waiting ones included (reason `tenant_deleted`): deletion destroyed the secrets they would resume with (fix round 2, minor m-8); data purged after the grace period by `m09_orchestrator.purge_tenant_rows(uuid)` (6.2; ruling R16) |

`tenancy.tenant.restored` changes nothing in M9 (fix round 2, minor m-8, aligned with M02 and M11):
restore switches no run back on, and there is no held run left to resume.

Module events between modules are read from each emitter's outbox through the ADR 0015 pattern
(coalesced `NOTIFY`, backstop poll, cursor; ruling R10). **Credential (event-consumer rule):** a
suspended or deleted tenant's credentials are refused, so these three are applied as installation
maintenance: M9's consumer loop (no credential; it reads as `oaf_worker` and applies as the login
`oaf_orchestrator_consumers`, amended 2026-11-16, oaf-api#406 and oaf-orchestrator#44) calls
`m09_orchestrator.on_tenant_lifecycle(event_id)`,
an M9 definer keyed on M2's outbox row that takes the tenant id **from that row** and only marks runs
(`cancelled` with reason `tenant_suspended`, or resumable again); the lease-holding workers then see the
change at their next heartbeat and end the runs in the *Run end* order, and boxes without a live
worker go to M10's sweeper.

## 5. Errors

| Code | HTTP | en | es |
|---|---|---|---|
| `run.not_found` | 404 | Run not found. | No se encontró la ejecución. |
| `run.not_cancellable` | 409 | This run has already ended and cannot be cancelled. | Esta ejecución ya terminó y no se puede cancelar. |
| `run.definition_not_found` | 404 | The agent or workflow version to run was not found. | No se encontró la versión del agente o flujo que se quiere ejecutar. |
| `run.definition_not_published` | 409 | Only a published version can be run outside a test. | Solo una versión publicada se puede ejecutar fuera de una prueba. |
| `run.child_not_pinned` | 403 | This run may only start the agents and workflows its version pins. | Esta ejecución solo puede iniciar los agentes y flujos fijados en su versión. |
| `run.git_repository_not_allowed` | 400 | That repository is not one the connection allows, so the run cannot start. | Ese repositorio no es uno que la conexión permita, así que la ejecución no puede empezar. |
| `run.bundle_check_failed` | 409 | The installed template failed its signature check, so it cannot run. | La plantilla instalada no pasó la verificación de firma, así que no se puede ejecutar. |
| `run.trigger_limit_reached` | 429 | This trigger already has as many runs going as it allows. | Este disparador ya tiene tantas ejecuciones en curso como permite. |
| `run.not_long_lived` | 409 | This run does not accept input while it runs. | Esta ejecución no acepta entradas mientras corre. |
| `run.not_accepting_input` | 409 | This run has ended and accepts no more input. | Esta ejecución terminó y no acepta más entradas. |
| `run.ended` | 409 | This run has ended. | Esta ejecución terminó. |
| `run.event_type_invalid` | 400 | The event type is not one a run may report. | El tipo de evento no es uno que una ejecución pueda informar. |
| `run.event_too_large` | 413 | The event is too large; store large data as a file. | El evento es demasiado grande; guarda los datos grandes como archivo. |
| `run.event_cursor_invalid` | 400 | The event position is not valid. | La posición del evento no es válida. |
| `run.step_not_found` | 404 | Step not found. | No se encontró el paso. |
| `run.data_not_kept` | 409 | This run kept only its summary, so its data is not available. | Esta ejecución guardó solo su resumen, así que sus datos no están disponibles. |
| `run.idempotency_conflict` | 409 | This idempotency key was already used for a different run request. | Esta clave de idempotencia ya se usó para otra solicitud de ejecución. |
| `thread.busy` | 409 | This conversation already has a run in progress. Wait for it to finish. | Esta conversación ya tiene una ejecución en curso. Espera a que termine. |
| `run_operation.not_found` | 404 | Operation not found. | No se encontró la operación. |
| `run_operation.stale_fencing` | 409 | This step was taken over by another worker; stop now. | Otro trabajador tomó este paso; detente ahora. |
| `run_operation.intent_mismatch` | 409 | This operation was already recorded with different arguments. | Esta operación ya se registró con otros argumentos. |
| `run_operation.already_completed` | 409 | This operation already has a recorded result. | Esta operación ya tiene un resultado registrado. |
| `pending_action.not_found` | 404 | Pending action not found. | No se encontró la acción pendiente. |
| `pending_action.already_answered` | 409 | This pending action has already been answered. | Esta acción pendiente ya fue respondida. |
| `pending_action.self_answer` | 403 | You cannot answer a pending action you created. | No puedes responder una acción pendiente que creaste. |
| `pending_action.expired` | 409 | This pending action passed its deadline. | Esta acción pendiente venció su plazo. |
| `pending_action.form_invalid` | 422 | The form answer does not match the form. | La respuesta no coincide con el formulario. |
| `pending_action.not_approved` | 403 | This action has not been approved for that change. | Esta acción no fue aprobada para ese cambio. |
| `pending_action.already_used` | 409 | This approval has already been used. | Esta aprobación ya se usó. |
| `pending_action.kind_not_allowed` | 403 | That kind of pending action cannot be created this way. | Ese tipo de acción pendiente no se puede crear así. |
| `pending_action.run_not_waitable` | 409 | That run cannot wait for a person now. | Esa ejecución no puede esperar a una persona ahora. |
| `pending_action.deadline_invalid` | 400 | The deadline must be in the future and within the run's time limit. | El plazo debe ser futuro y estar dentro del límite de tiempo de la ejecución. |
| `pending_action.deadline_outcome_not_allowed` | 403 | An action created by a run cannot be approved by its deadline. | Una acción creada por una ejecución no puede aprobarse al vencer su plazo. |
| `pending_action.changed_since_approval` | 409 | This changed since it was approved. Ask for a new confirmation. | Esto cambió después de aprobarse. Pide una nueva confirmación. |
| `run_settings.retention_out_of_range` | 400 | Retention must be within the range this installation allows. | La retención debe estar dentro del rango que permite esta instalación. |
| `run_settings.cap_out_of_range` | 400 | The run limit must be a positive number within the installation maximum. | El límite de ejecuciones debe ser un número positivo dentro del máximo de la instalación. |

Kernel codes also returned: `auth.unauthenticated`, `auth.forbidden`, `request.validation`,
`request.bad_id`, `request.bad_cursor`.

## 6. The fake

`FakeOrchestrator` in `oaf_kernel.fakes.m09_orchestrator` (the contract's earlier `fakes.m09` is corrected, ruled 2026-11-03 (run-ahead), oaf-kernel#20), in memory, deterministic:

- Runs move only when the test drives them: `fake.advance(run_id, to=status, reason=…)`; no clock
  and no box. `start_run` is idempotent on the idempotency key; `start_triggered_run` on
  `(trigger_id, firing_key)` and counts non-terminal runs per trigger against `max_running`.
- Events get contiguous seqs per run from 1 with epoch 1; `fake.bump_epoch()` makes every later read
  with an older cursor return `reset=True`.
- The ledger implements the decision table above exactly, including stale fencing; `fake.lose_box(run_id)`
  turns `intended` entries into `outcome_unknown`.
- **The fake's one approval gate** (until M05's real `approval_required` exists, oaf-kernel#26): approval
  is required when `effect == "write_act"` and (`not approval_off` or (`untrusted_input_seen` and
  `not safe_after_untrusted`)); the diagnostic pseudo-tools use `approval_off = False` and
  `safe_after_untrusted = False`, so a diagnostic `write_act` always waits (ruled 2026-11-03 (run-ahead), oaf-kernel#20).
- **The triggered-start commit check:** `start_triggered_run` checks the firing job credential's liveness at its
  commit, so a revoked firing credential commits nothing, the call is **refused `auth.unauthenticated` (401)**
  (never a silent success), and `get_triggered_run` stays `None` for that firing under a live credential (under the revoked one it is refused `auth.unauthenticated` too: every operation refuses a dead credential before any lookup, clarified 2026-11-04, oaf-kernel#79); the fake exposes
  `revoke_credential(ctx)` through `FakeIdentity` (ruled 2026-11-03 (run-ahead), oaf-kernel#20; code and hook
  ruled 2026-11-03 (run-ahead), review round 1).
- **The fake's per-tool approval inputs:** `add_tool(descriptor, use: ToolUseSetting)` sets `approval_off` and
  `safe_after_untrusted` for that tool (ruled 2026-11-03 (run-ahead), review round 1).
- Pending actions refuse a second answer and an answer by a person who created the action themselves
  (never for a run-created action); `fake.expire(action_id)` applies the deadline outcome, and refuses an
  `approve` outcome on a run-created action at creation; `consume_approved_action` enforces approved by a
  person or API caller (never `deadline`), same run, same call, same revision and content hash, used once.
- Every box-facing call checks `fencing` against `fake.current_fencing(run_id)`; `fake.reclaim(run_id)`
  bumps it and marks the previous claim's credential revoked.
- `await_trigger_response` returns what `fake.respond(run_id, body)` set, or `None` immediately when
  told `fake.time_out_responses()`.
- **Error injection:** `fake.fail_next(operation_name, code)` raises `ApiError(code)` with the table's
  status on the next call of that operation, for any code in section 5 plus `auth.forbidden`.
- Error codes: `run.event_cursor_invalid` is oaf-kernel#19's; oaf-kernel#20 adds the other 32 section 5 codes (ruled 2026-11-03 (run-ahead), oaf-kernel#20).
- It records every call to `M10`/`M18`/`M13` it would have made, for assertions, and makes none.
- **Phase 4 controls** (oaf-kernel#32): `fake.assign_step(run_id, assignment)` queues a `StepAssignment`
  for `get_step_work`; `fake.step_results(run_id)` returns the reported `StepResult`s in order;
  `fake.pin_step_items(run_id, node_id, items, summary_only=False)` sets what `get_step_items` returns
  (refused `run.data_not_kept` when `summary_only`); `fake.wait_event(run_id, key)` puts a workflow run
  in `waiting` on that event key for `send_input(…, event_key=…)` (P4S-19). Stale fencing is refused on
  `get_step_work` and `report_step_result`, the two operations that take one; `get_step_items` takes none.
- **Step rows** (amended 2026-11-19, glue#356; round 1): `fake.add_step(run_id, step)` inserts a `Step`
  row and assigns its `seq`, one more than the run's highest so far (the `seq` passed in is ignored);
  `fake.update_step(run_id, step_id, **fields)` changes a row's status, outputs or times and never its
  `seq`. An item row's `parent_step_id` must name a node row of the same run (`item_index=None`), else
  `add_step` raises; a node row's is `None`. `list_run_steps` returns rows in `seq` ascending, `limit` per
  page, and the cursor is the last returned row's `seq`: the next page is the rows with a greater `seq`,
  so a row added between two pages comes after the cursor, none is skipped and none is listed twice. It
  returns `outputs=None` on every row of a summary-only run and answers `run.not_found` for a run the
  caller may not see. `node_finished` is what was recorded: the fake does not derive it.

## 7. Contract tests

Run against the fake, the in-process implementation and the HTTP adapter (rules 12; ADR 0020).

- `test_start_run_is_idempotent_on_key`
- `test_start_run_refuses_unpublished_version_outside_test`
- `test_run_token_may_start_only_pinned_children`
- `test_run_states_follow_the_lifecycle_exactly`
- `test_cancel_destroys_box_and_cancels_awaited_children`
- `test_cancel_of_ended_run_is_refused`
- `test_detached_child_survives_parent_cancel`
- `test_failed_lost_or_timed_out_child_resolves_parent_wait`
- `test_parent_never_waits_past_its_time_limit`
- `test_late_child_result_is_recorded_and_ignored`
- `test_limit_hit_ends_run_timed_out_naming_the_limit`
- `test_events_seq_contiguous_and_in_commit_order`
- `test_event_inserted_only_when_state_transaction_commits`
- `test_sse_resume_by_last_event_id_no_gap_no_duplicate`
- `test_sse_epoch_change_sends_reset`
- `test_malformed_last_event_id_is_400`
- `test_event_fanout_never_crosses_tenants`
- `test_run_credential_reads_only_its_own_run`
- `test_broker_token_is_refused_by_every_endpoint`
- `test_ledger_key_stable_across_retries`
- `test_ledger_succeeded_returns_stored_result`
- `test_ledger_unknown_outcome_reconciles_before_retry`
- `test_ledger_unknown_outcome_without_reconcile_waits_for_person` — every pin but the two file outputs (amended 2026-11-28, OpenAgenticFramework#655)
- `test_an_unknown_file_output_proceeds_and_asks_nobody` (amended 2026-11-28, OpenAgenticFramework#655) — both file-output pins, for an entry an earlier claim left and for one this claim's box completed `outcome_unknown`: `proceed`, and no pending action. The control: a pin with neither a reconcile nor this rule still answers `await_approval`.
- `test_a_file_output_retried_after_a_box_exit_stores_exactly_one_file` (amended 2026-11-28, OpenAgenticFramework#655) — the box ends between the reserve and the end of the upload, and again between a stored upload and its `complete_operation`; after the re-claim the step succeeds with one `FileRef` and the run owns one stored file.
- `test_ledger_a_completed_unknown_outcome_proceeds_only_after_a_reconcile_or_an_approval` (amended 2026-11-28, OpenAgenticFramework#629) — for every pin but the two file outputs (OpenAgenticFramework#655, below): an entry the box itself completed `outcome_unknown`, not one the claim sweeper turned from `intended`: the next `begin_operation` for that `(run, step, item)` answers `reconcile` or `await_approval` by the pinned tool, and `proceed` only after a reconcile reported the effect never happened or a person approved the `unknown_outcome` action (once: the approval is spent, and a second unknown outcome asks with a new action); after a reject every ask answers `rejected` and the entry stays `outcome_unknown`; a second ask while the `unknown_outcome` action is open carries that same `pending_action_id`, never a second action.
- `test_ledger_rejects_stale_fencing`
- `test_write_act_after_untrusted_input_needs_approval`
- `test_pending_action_answered_once`
- `test_pending_action_creator_cannot_answer` (a person-created action)
- `test_pending_action_same_person_cannot_answer_across_credentials` (oaf-orchestrator#61) — created with a user's API key and answered from that user's session, and the other way round, both `pending_action.self_answer`; another member's answer is accepted.
- `test_pending_action_creator_person_unknown_falls_back_to_subject` (oaf-orchestrator#61) — an action created by a key A170 answers null for (a buyer's first key) is refused only to that same key.
- `test_starter_may_answer_action_created_by_their_run` (fix I5)
- `test_on_behalf_of_user_may_answer_the_assistants_action`
- `test_one_approval_gate_creates_tool_approval_in_begin_operation` (fix I6)
- `test_tool_approval_shows_its_approver_the_call_it_gates`
- `test_tool_approval_shows_no_call_its_run_does_not_keep`
- `test_rejected_tool_approval_returns_rejected_decision`
- `test_run_cannot_create_tool_approval_or_unknown_outcome_directly`
- `test_consume_approved_action_once_for_its_call_only` (R14)
- `test_assistant_change_cannot_be_approved_by_deadline` (R25, N-C1) — `deadline_outcome: approve` from a run is refused; an expired action is never consumable.
- `test_run_workflow_approval_outcome_comes_from_pinned_node` (R25)
- `test_consume_refused_when_draft_changed_since_approval` (R26) — a draft written after the approval, even at the same operation and target, is refused.
- `test_assistant_change_shows_platform_rendered_diff` (R26)
- `test_read_tool_result_from_outside_sets_untrusted_input_seen` (minor m-6) — from `run.tool_call.completed` and the pinned descriptor, whatever the box's flag says.
- `test_m9_event_readers_have_no_grant_outside_their_table` (R38)
- `test_stale_claim_box_events_and_inputs_refused` (fix I4)
- `test_new_claim_revokes_previous_claims_credential` (fix I4)
- `test_run_credential_expiry_follows_lease_renewal` (fix I3)
- `test_box_stopped_before_credentials_revoked_at_run_end` (fix I9)
- `test_triggered_start_sets_untrusted_input_seen` (fix I8)
- `test_outside_tool_completion_sets_untrusted_input_seen` (fix I8)
- `test_test_run_resumes_on_its_snapshot` (fix I15)
- `test_deleted_tenant_waiting_runs_cancelled_and_restore_resumes_nothing` (fix I20, minor m-8)
- `test_lifecycle_definer_takes_tenant_from_event_row` (event-consumer rule)
- `test_assistant_run_reads_only_runs_its_user_may_see` (R20)
- `test_job_credential_admitted_only_on_listed_tables`
- `test_pending_action_deadline_applies_its_outcome`
- `test_approval_resumes_waiting_run_in_fresh_box`
- `test_waiting_run_holds_no_box` (resumable engine)
- `test_waiting_run_of_non_resumable_engine_keeps_its_box` (fix I7)
- `test_long_lived_input_acknowledged_in_sequence_order`
- `test_input_starts_only_on_first_acceptance_of_a_received_input` (amended 2026-11-26, oaf-runner#94):
  a never-received `seq`, a repeated acceptance and a smaller `seq` each leave the current input as it was
- `test_model_calls_used_counts_from_the_current_input` (amended 2026-11-26, oaf-runner#94): a resume
  mid-input carries that input's count and `input_seq`, not zero and not the run's total
- `test_summary_only_run_stores_no_inputs_outputs_or_item_data`
- `test_summary_only_run_keeps_step_and_write_record_across_a_new_box` (amended 2026-11-18, oaf-kernel#176)
- `test_llm_call_started_refuses_any_field_outside_its_schema` (amended 2026-11-18, oaf-kernel#178 review round 1)
- `test_llm_call_started_refused_for_a_run_that_pins_no_model` (amended 2026-11-18, oaf-kernel#178 review round 2)
- `test_tenant_over_cap_does_not_delay_another_tenant`
- `test_triggered_start_same_firing_key_same_run`
- `test_triggered_start_cannot_commit_after_its_firing_credential_is_revoked` (fix round 3)
- `test_get_triggered_run_returns_committed_run_or_none` (fix round 3)
- `test_run_committed_returns_boolean_only` (fix round 4)
- `test_get_triggered_run_none_after_revocation_stays_none_for_that_credential` (fix round 5) — a start under the revoked credential never commits; only a start under a reopened firing's new credential can.
- `test_triggered_start_refused_at_trigger_running_limit`
- `test_trigger_response_timeout_returns_none_and_run_continues`
- `test_trigger_response_carries_allow_listed_headers_and_drops_the_rest` (amended 2026-11-19, glue#362,
  oaf-kernel#232) — `Content-Type` and `Cache-Control` reach the waiting handler, lower-cased; a
  `Set-Cookie` and an `X-` header do not, by name and not by value; an allow-listed name whose value is
  not an HTTP field value is dropped too; and a reply whose every header was dropped is still an answer,
  never a refusal. A reply that names no header carries none.
- Entry node (amended 2026-11-19, oaf-orchestrator#104): `test_triggered_start_begins_at_the_bound_source_node`
  (a workflow with a schedule trigger node then a webhook trigger node, each on its own branch: a webhook
  firing runs the webhook branch, and the schedule node and its branch run nothing);
  `test_triggered_start_resolves_only_the_other_trigger_nodes_as_not_run`;
  `test_triggered_start_refuses_a_source_node_other_than_the_bound_one` (`auth.forbidden`, nothing
  committed: another node id, a node id where the row names none, and none where the row names one);
  `test_triggered_run_records_the_bound_source_node_in_its_trigger_reference`;
  `test_triggered_start_source_node_missing_from_version_fails_the_run` (`no_entry_trigger`, never the
  first trigger node); `test_triggered_start_without_source_node_starts_at_first_trigger_node`;
  `test_start_run_workflow_begins_at_its_api_trigger_node` (then `trigger.manual`, then the first trigger
  node); `test_child_run_begins_at_its_workflow_trigger_node`.
- `test_suspended_tenant_runs_cancelled_waiting_kept`
- `test_retention_change_pushes_expiry_to_files`
- `test_box_lost_fails_or_resumes_with_reason`
- `test_claim_mints_run_credential_in_same_transaction_as_lease` (R7)
- `test_claim_round_robin_across_tenants_within_cap` (R7)
- `test_approval_link_answers_only_its_pending_action` (R16)
- `test_run_credential_cannot_answer_any_pending_action` (R12)
- `test_approved_assistant_change_is_signalled_to_assistant_run` (R14)
- `test_only_box_reportable_event_types_accepted_from_run_credential`
- `test_cancel_runs_of_cancels_every_running_run_of_definition`
- `test_operator_run_cap_override_applies_to_that_tenant_only` (R9)
- `test_get_step_items_refuses_summary_only_run` (phase 4)
- `test_get_step_items_admits_on_behalf_of_run_only_serving_preview_on_a_bound_run` (glue#367, round 1) — an on-behalf-of run serving `previewExpression` reads the items of a run whose workflow is in its `run_workflows` binding (one it created, or the conversation's `change_workflow` target); a run the user may not see answers `run.not_found` exactly as an unknown one, and a plain `run` credential (no `on_behalf_of_user_id`) is refused.
- `test_get_step_items_admits_job_only_for_a_workflow_test_run` (glue#507) — a plain `job` of the run's tenant reads the items of an ended workflow test run of a frozen test snapshot; `auth.forbidden` for the same run before it ends, a published workflow run (a `test` run of the published version included), a diagnostic run, and a job bound to an alert rule, a trigger firing, an OAuth flow or a webhook firing, whatever run it names; another tenant's test run answers `run.not_found` exactly as an unknown one.
- `test_get_step_items_refuses_on_behalf_of_run_outside_preview_or_on_an_unbound_run` (glue#367, round 1) — the same on-behalf-of run is `auth.forbidden` for a run of another workflow its user can see while serving `previewExpression`, and for its own bound run with no `CURRENT_OPERATION` or while any other operation (`getRun`, `checkExpression`, `getWorkflow`) is served; visibility to the user alone admits nothing.
- Phase 4 additions (P4S-18, P4S-19, P4S-17): `test_step_work_refused_with_stale_fencing` (`get_step_work` and
  `report_step_result`); `test_get_step_work_repeat_returns_same_assignment`;
  `test_partial_item_failure_keeps_successful_items`; `test_report_step_result_advances_once_per_step` (a second report for the same
  `step_id` at the same fencing is `run.step_not_found` after advance); `test_submit_form_validates_against_form_schema`
  (`pending_action.form_invalid`); `test_form_deadline_outcome_never_approve`;
  `test_workflow_approval_outcome_from_pinned_node`; `test_input_accepted_by_workflow_run_waiting_on_event`;
  `test_input_refused_by_workflow_run_not_waiting_on_event` (`run.not_long_lived`);
  `test_item_reference_threshold_capped_at_installation_maximum` (`request.validation`);
  `test_inline_output_over_threshold_refused`; `test_step_errors_have_en_and_es`.
- Step rows (amended 2026-11-19, glue#356; round 1): `test_list_run_steps_ordered_by_seq_assigned_at_insert`
  (an update never changes a row's `seq`); `test_item_rows_name_their_node_row_by_parent_step_id`
  (`None` on node rows; an engine step's item rows, `node_id=None`, still group under their node row);
  `test_add_step_refuses_parent_that_is_not_a_node_row_of_the_run`;
  `test_list_run_steps_pages_by_seq_without_gap_or_duplicate`;
  `test_list_run_steps_row_added_mid_listing_comes_after_the_cursor` (a live run: a row inserted between
  two pages is on a later page, and no row is skipped); `test_list_run_steps_summary_only_run_has_null_outputs`;
  `test_node_finished_true_only_after_every_activation_ends` (and always `False` on an item row);
  `test_list_run_steps_skip_reason_only_on_skipped_rows`.
- `test_queue_health_has_no_tenant_data`
- `test_fake_approval_rule_requires_approval_for_write_act_unless_off_and_not_untrusted_or_safe_after_untrusted` (ruled 2026-11-03 (run-ahead), oaf-kernel#20) — a table over `approval_off`, `untrusted_input_seen` and `safe_after_untrusted`, every row asserted, the diagnostic pseudo-tools included.
- `test_fake_triggered_start_refused_after_firing_credential_revoked` (ruled 2026-11-03 (run-ahead), oaf-kernel#20) — nothing commits, the call answers `auth.unauthenticated`, and `get_triggered_run` stays `None` under a live credential (the revoked one is refused); the credential is revoked with `FakeIdentity.revoke_credential(ctx)` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_internal_declaration_kinds_callers_and_mutating` (ruled 2026-11-03 (run-ahead), oaf-kernel#20) — `queue_health` and `claim_is_current` declare `kinds=None`, the operator run-settings operations declare `{"session"}` and are never `None`, the three triggered operations admit only `job` from `triggers`, and `mutating` is true for every operation except `get_*`, `list_*`, `read_events`, `queue_health`, `claim_is_current`, `export_runs_for_tenant` and `await_trigger_response` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_alert_job_starts_its_rules_published_workflow` (glue#372, P4S-40) — under a `job` bound to an
  alert rule whose channel targets workflow W, `start_run` of W at the version `M08.current_published`
  answers creates one queued run of that version in the credential's tenant (read back with a session
  of that tenant), and the same idempotency key returns the same run.
- `test_alert_job_start_refused_for_another_workflow_version_or_tenant` (glue#372, P4S-40) — under the
  same credential, another workflow, another version of W, an agent, a test run and a thread are each
  `auth.forbidden` with the same body whether or not the target exists; a job bound to a trigger firing,
  a plain `job`, and a `job` of another tenant bound to a rule there that targets a workflow of the same
  id are each refused, and no run is created in any tenant.
- `test_internal_declaration_models_carry_no_tenant_id` (ruled 2026-11-03 (run-ahead), oaf-kernel#20) — exempts exactly `SetTenantRunCapRequest.workspace_id` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_begin_operation_after_approval_is_answered_from_ledger_state_not_replayed` (ruled 2026-11-03 (run-ahead), review round 1).

**Act without asking** (amended 2026-11-27, OpenAgenticFramework#572; the gate and the pending-action
boundaries of that amendment):

- `test_act_without_asking_waives_tool_approval_only_for_an_assistant_runs_section_3_tools` — with the
  setting on, an assistant run's `agents.create` and a draft edit after outside content proceed with no
  `tool_approval` and their `run.operation.*` event carries `approval: "act_without_asking"` and
  `enabled_by`; a pin outside `ACT_WITHOUT_ASKING_TOOLS` is still gated.
- `test_act_without_asking_never_waives_a_non_assistant_runs_approval` — the same setting on, an agent
  run's own write/act tool and a workflow run's `tool.call` still raise their `tool_approval`; the run's
  kind is read from M9's row, so a box or request claiming otherwise changes nothing.
- `test_act_without_asking_answers_the_assistant_change_bound_to_its_revision_and_hash` — the
  setting-answered action is `approved` with `answered_by_kind = 'setting'` and the admin as actor,
  carries the `confirms` revision and `content_hash` of its creation, and is consumed by exactly that
  call from the creating run.
- `test_act_without_asking_does_not_answer_a_publish_of_another_target` — with the setting on, an
  assistant run's publish `assistant_change` for an agent outside `act_without_asking.targets` (one the
  user can publish but the conversation did not create and was not asked to change) is created `open`.
- `test_act_without_asking_answer_is_used_once_and_refused_when_stale` — a second consume is
  `pending_action.already_used`; a draft changed after the answer is
  `pending_action.changed_since_approval`; another run, another operation, target or revision is
  `pending_action.not_approved`.
- `test_act_without_asking_turned_off_mid_run_asks_again` — turned off after a waived call, the same
  run's next gated call raises a `tool_approval` and its next publish `assistant_change` stays `open`
  until a person answers; an action answered before the change stays approved and bound.
- `test_act_without_asking_leaves_connection_setup_and_run_time_approvals_alone` — with the setting on,
  the assistant's `form` for a connection set-up stays `open`; a published workflow's `human.approval`
  node's `workflow_approval` and a published agent's tool approval stay `open`; a `run` credential
  still answers nothing, and no person's answer is ever stored as `setting`.
- `test_setting_answer_kind_only_on_a_run_created_assistant_change` — the schema refuses
  `answered_by_kind = 'setting'` on any other kind or on an action created by a person.

**A first build** (amended 2026-11-27, OpenAgenticFramework#591; the gate and pending-action boundaries
of that amendment):

- `test_first_build_waives_the_create_tools_only_in_a_build_conversation` — with `build_waiver` on the
  definition, an assistant run's `agents.create` and `workflows.create` proceed with no `tool_approval`
  (event `approval: "first_build"`, `enabled_by` the owner); without it (a change conversation) they are
  gated; a pin outside `FIRST_BUILD_TOOLS` is decided as before.
- `test_first_build_answers_the_test_run_of_an_unpublished_target` — the test-run `assistant_change` for
  a target in `unpublished` is stored `approved`, `answered_by_kind = 'setting'`, actor the owner, event
  `approval: "first_build"`, bound to its revision and `content_hash`, consumed once by that call.
- `test_first_build_keeps_exactly_one_card_at_the_first_publish` — with the switch off, the publish
  `assistant_change` of a target in `unpublished` is created `open` and puts the run in `waiting`.
- `test_build_without_asking_answers_publish_and_test_run_of_created_targets` — with
  `without_asking_at` set, the publish and test-run `assistant_change` of any target in `created`,
  published or not, is approved with event `approval: "build_without_asking"`, except a test run of a
  target in `unpublished`, which is still named `first_build` (the first matching rule decides).
- `test_build_waiver_never_answers_another_target` — a target the conversation was handed, a target in
  neither list, and a published target with the switch off are created `open`; a `build_waiver` whose
  `unpublished` is not within `created`, or that does not validate, waives nothing; `publishAgent` or
  `startAgentTestRun` confirming a workflow id in `created` (and the workflow operations confirming an
  agent id) is created `open`, the switch on or off.
- `test_build_waiver_never_reaches_a_non_assistant_run` — an agent run's and a workflow run's own cards
  are raised whatever a definition carries; the run's kind is read from M9's row.

**Changing a target that has been published** (amended 2026-11-27, OpenAgenticFramework#597):

- `test_change_risk_asks_only_for_what_widens_reach` — on an ever-published agent, `agents.update_draft`
  of `prompt` and `guidelines`, and a lowered `max_steps`, raise no `tool_approval`; `allowed_hosts`, a
  raised `max_spend`, `model`, and `agents.add_tool` each raise one naming the elements.
- `test_change_risk_unknown_element_asks` — a `changes` key not in the allowlist asks; `creativity`,
  `max_tokens` and `summary_only` do not; a mapping change asks.
- `test_workspace_setting_waives_change_risk_only_on_its_targets` — with the setting on, a risky edit
  of a target outside `act_without_asking.targets` (or of the wrong kind) asks as with it off.
- `test_change_risk_never_applies_to_a_first_build_target` — a target in `build_waiver.unpublished` is
  not classified.
- `test_change_risk_fails_closed` — no `proposed_call`, a target id of the wrong kind, and a refused
  `classify_change` each refuse the operation with no card and nothing written.
- `test_change_risk_is_one_list` — M06's and M08's `classify_change` answer from
  `CHANGE_RISK` itself: changing the kernel constant changes their answers, and no other module
  defines an allowlist of change elements.
- `test_workspace_setting_waives_change_risk` — with OpenAgenticFramework#572's setting on, nothing
  above asks.
- `test_change_risk_is_enforced_at_the_write` — a call classified `card = false` whose target is
  published, or whose limit becomes a raise, before the write is refused `agent.change_needs_approval`
  with nothing written; the same write carrying the key of a person-approved gate entry is admitted;
  that key on a write to another target, at another revision, with a risky element or a value the
  approval did not show, or after its entry completed, is refused; with the workspace setting on, the
  write is admitted on the `waived_by: setting` record.

**Changing without asking** (amended 2026-11-28, OpenAgenticFramework#634):

- `test_change_waiver_waives_change_risk_only_on_its_target` — with `change_waiver` on the definition,
  a risky draft edit of its target raises no `tool_approval`, stores `change_risk` with
  `waived_by: setting`, and its event carries `waived: "change_without_asking"`; the same edit of
  another agent, or of a workflow with the same id string under an agent tool, raises one.
- `test_change_waiver_answers_test_run_and_publish_of_its_target` — the test-run and publish
  `assistant_change` of the target are stored `approved`, `answered_by_kind = 'setting'`, actor the
  owner, event `approval: "change_without_asking"`, bound to revision and `content_hash`, used once.
- `test_change_waiver_never_answers_another_target_or_an_import` — another target, a kind mismatch, an
  `importApiFromCatalogue` action, and an invalid or doubled waiver (with a `build_waiver`) are created
  `open`.
- `test_change_waiver_leaves_the_failed_test_publish_gate` — with the switch on, a workflow whose latest
  test of its current draft failed is not published: `workflows.request_publish` creates no action
  (M15 *Amendments (2026-11-28, OpenAgenticFramework#628)* point 2), and a `publishWorkflow` under the
  run's credential, with an action the switch answered for an earlier passing draft, is refused
  `workflow.test_not_passed` by M08 step 10b (against the M08 fake). Held in oaf-api, where M08 runs;
  this module's own suite holds only that the switch answers the card.
- `test_change_waiver_turned_off_mid_run_asks_again` — the next risky edit raises a `tool_approval`
  and the next publish stays `open`; an action answered before stays approved.

**The ADR 0013 permanent suite** (real implementation only; it decides whether ADR 0013 stands or the
Temporal fallback is taken at the end of the phase 2 milestone): `test_gate_a_racing_workers`,
`test_gate_b_lease_heartbeat_slow_step_not_rerun`, `test_gate_c_fencing_reaches_box_and_ledger`,
`test_gate_d_timers_wake_once_after_downtime`, `test_gate_e_chaos_every_transition`,
`test_gate_e_postgres_restart_mid_step`, `test_gate_f_mutation_controls_fail_the_suite`,
`test_negative_control_stub_engine_fails`. **The ADR 0015 suite:** `test_gate_1_listener_loss_quiet_host`,
`test_gate_4_few_writers_200_per_second`, `test_gate_3_failover_epoch` (before any install with a
promotable replica).

## 8. Phase

| Phase | Delivers |
|---|---|
| 2 | Fake first. Run lifecycle and states; durable engine with leases, heartbeat and fencing (ADR 0013, gates (a)–(f)); `run_events`, `run_seq`, coalescer, SSE with epoch (ADR 0015); cancel; time limits; child runs (awaited and detached); operation ledger with reconcile and "wait for a person"; pending actions (approve, reject, deadline outcome) with REST and run view; **the diagnostic task** (a built-in run kind that emits events, sleeps, waits for a pending action, makes a ledgered side effect, and fails or succeeds on demand); per-tenant fairness cap; retention; summary-only runs; triggered starts and webhook responses for M11; box reports for M10; sweep-job scheduling for M18; **the runs screen and the run view** (8.1: screens belong to their module), live through SSE, past runs read-only |
| 2 (slice) | Amended 2026-11-08, S0-4: agent runs of published slice agents (no tools, knowledge, memory, child agents or fallback) on the minimal engine, one attempt, under *Agent runs in the slice* |
| 2 (slice 2) | Amended 2026-11-11, S10-3, S10-4, S10-5: agent runs with built-in tools and a `git` binding (run scope with the bound connection, connection route bindings, the workspace and the checkout), one attempt, write/act calls outside the ledger, under *Agent runs in the slice* |
| 2 (slices 3 and 4) | Amended 2026-11-12, S30-2, S30-3: `thread_key` honoured on agent runs with the `run_threads` lock, `thread.busy`, the capped preload, `Run.thread_id` and the append after success with its flush; `Idempotency-Key` on `startRun` with `run.idempotency_conflict`; `untrusted_input` on `startRun`. Child runs stay refused. Everything else stays phase 3 |
| 3 | Agent runs through M6 definitions and M7 engines; test snapshots; long-lived runs (ordered input, pause as a workspace snapshot in M18, resume from snapshot and memory; engines that cannot resume keep their box, also while waiting); untrusted-input marking; tool approvals through the one ledger gate; `consume_approved_action` for the assistant |
| 4 | **Workflow interpreter and step executor** (section 9 below, exact since phase 4 start); *Step work*; form pending actions; waits for a time or an event; error edges and error workflows; outputs over the item-reference threshold by reference; `item_reference_threshold_mb` |
| 5 | Run-start bundle check through M14; delegation credentials on run endpoints |
| 6 | Runs on remote runners (through M10); one trace across machines |

## 9. Workflow interpreter and step executor — phase 4

Design 6.8 rules, made exact at phase 4 start (2026-11-18, glue#81). Each rule cites its ruling in
[`../rulings.md`](../rulings.md) *Phase 4 start*.

- **M9 is the interpreter**, durably, in the platform: next step, routing items between nodes, edge
  mappings, node settings, branches, retries, waiting. Mappings, settings and conditions are evaluated
  with M8's kernel library **in the orchestrator process** with `DEFAULT_BOUNDS`; nothing else evaluates
  expressions (ADR 0003). Expression time is `run.started_at`. Scope: `item`; `items` (all_items nodes
  only, never a by-reference list: `expression.limit_exceeded`, P4S-17); `node.<id>` (that node's output
  items in this run); `run = {id, workflow_version, started_at, trigger}`; `vars` from the frozen graph.
  An expression error is an error **for that item**, handled by the node's `on_error`.
- **State** (P4S-16): `runs.program_counter` holds a JSON frontier — `ready` (node activations with
  their input items or `ItemsRef`), `waiting_merges` (merge node → the input ports that delivered or
  were skipped) and `loop_stack` (loop node, index, total, collected results) — advanced in the
  transaction that records the step's outcome and its events, only by the lease holder (ADR 0013). No
  new table. `steps.port` and `steps.skip_reason` record a platform node's chosen port and a skip.
- **Platform steps and box steps** (P4S-15): `trigger.*`, `agent.*`, `logic.*`, `human.*` and
  `output.respond_webhook` are executed by M9 without a box; `tool.call`, `data.*` and the other
  `output.*` kinds are box steps given to the step executor through *Step work*. The workflow box is
  started at the first box step, kept while box steps are ready or running, and stopped when the run
  waits or ends; a run that only branches and waits never starts one.
- **The step executor** (in `oaf-box`, owned by M9) runs box steps over **resolved settings** only (it
  never evaluates an expression): tool nodes through M5's tool library with every `write_act` through the
  ledger; `data.set` merges, `data.map` replaces, `data.filter` keeps items whose `keep` is true,
  `data.sort` is stable, `data.aggregate` runs once for all items; `output.webhook` is a JSON POST
  to a path under its connection, through its pinned `http.request` and the broker, `output.message` sends through
  the pinned email or Gmail tool (P4S-12), `output.write_file` and `output.artifact` write an M18 run file
  and add its `FileRef` to the item. **Every output node is a ledgered write** (P4S-35):
  `output.webhook` and `output.message` through their tool's pin; `output.write_file` and
  `output.artifact` pinned as the node kind with no package (`ToolPin(package=None, tool_id=<kind slug>,
  schema_version=<kind version>)`, as the diagnostic pseudo-tools are), effect `write_act`, under the one
  approval gate, with `args_digest` over the file's name, type, size and SHA-256 (never its bytes) and no
  reconcile: the executor passes the decision's key as `createFile`'s `write_key`, so an unknown outcome is
  answered `proceed` and the repeat saves the same one file (amended 2026-11-28,
  OpenAgenticFramework#655; it waited for a person, and a workflow run cannot). **Packages and routes** (P4S-35): M10 gives a
  workflow box the extension packages its frozen version's tool pins name and the broker routes of the
  connections those tools bind, as for an agent box; a tool node's `connection_id` is that binding. The executor listens on no port. One workflow box image holds the executor,
  every built-in tool and the code runner.
- **Code nodes** (P4S-20, ADR 0004): M9 stores the source with the frozen version and forwards it in
  `StepAssignment.code`; it never runs it. Python 3.12 in the box's second container, `def run(item)`
  per item (returning a dict, a list of dicts, or None for no output) or `def run(items)` once for all;
  a fresh subprocess per invocation; timeout per invocation default **30 s**, tenant-adjustable, at most
  **300 s**; `RLIMIT_AS` **512 MiB**, `RLIMIT_CPU` the timeout, `RLIMIT_FSIZE` **100 MiB**; container PID
  limit **128**; executor UID **10001**, code runner UID **10002**; packages `python-dateutil`, `PyYAML`,
  `openpyxl`, `pydantic`, fixed by the image version, nothing installed at run time. A process-limit
  failure is `step.process_limit` (*failed: process limit reached in a code node*).
- **Agent nodes** start one awaited child run (`ParentLink(run_id, awaited=True, node_id)`) per item whose
  mapped `task` gives a message, and fail the others `step.agent_message_missing` (amended 2026-11-27,
  OpenAgenticFramework#534),
  with the node's `thread_key` when set (P4S-10); output item exactly `{answer, data, files, run}`, with
  `files` the child's files as `FileRef`s (amended 2026-12-16, OpenAgenticFramework#37), plus `source`
  when the node's `keep_source` is on (amended 2026-12-23, oaf-orchestrator#9). A quick
  agent's runs are `DefinitionRef(kind="quick_agent", id=<workflow>, version=<version>, node_id=<node>)`
  (or the test snapshot's id). A failed child is a failed item for the node's `on_error`.
- **Sub-workflows:** a child run of the pinned version, awaited (output = the child's output items) or
  detached (output = `{run}` at once). The child's entry is its `trigger.workflow` node.
- **Entry node** (amended 2026-11-19, oaf-orchestrator#104). A run starts at exactly one trigger node,
  activated with the run's input items; every other node with no input (the version's other trigger
  nodes) is resolved as not run, so nothing waits on it, and no other node is activated:
  - a **triggered start** begins at the trigger reference's `node_id`, the bound trigger row's
    `source_node_id` (*Triggered starts*), never a node the request or the input names. If the frozen
    version has no trigger node with that id, the run **fails** with `no_entry_trigger`; it never falls
    back to another node. A trigger that names no node (a workflow trigger made by `createTrigger`)
    keeps the version's first trigger node in graph order, as before;
  - a **child or error-workflow run** begins at its `trigger.workflow` node (above);
  - any other **`startRun`** of a workflow, test runs included, begins at the version's first
    `trigger.api` node in graph order, else its first `trigger.manual` node, else its first trigger
    node (M08 catalogue: `trigger.api` is the entry of a run started by `startRun`).
- **Items:** `per_item` nodes run once per item, `all_items` nodes once for all; `logic.if` and
  `logic.switch` send each item out of exactly one port; `logic.merge` waits until every incoming branch
  delivered or was skipped and appends in port order; `logic.loop` runs its body section once per item and
  emits the results in input order on `done`. **Skips** (P4S-15, P4S-26): a node with no input items is
  skipped (`no_items`) unless `always_run`, then it runs with `[]`; a node fed only by an untaken port is
  `branch_not_taken`; a node all of whose inputs were skipped is `upstream_skipped`; each emits
  `run.step.skipped`. A skipped node delivers "skipped" to a merge. Independent ready nodes run in
  parallel.
- **Retries** (P4S-4): per node `RetryPolicy`, default `count=0`, at most 10; each retry is a new
  `attempt` of the same step after `delay_s` (fixed) or `min(delay_s × 2^(attempt−2), max_delay_s)`
  (exponential), waiting as a timer without a box. A retried step re-runs all its items; ledgered
  `write_act` calls answer from the ledger.
- **On-error** after the last attempt: `stop` fails the run naming the step (`run.run.failed` with
  `step_id`); `continue` puts an error item `{error: {code, message, node_id, item_index}}` on the node's
  normal output in place of each failed item; `error_edge` puts it on the `error` port.
- **Error workflows** (P4S-21): when a run fails, the frozen `error_workflow` version is started as a
  **detached** run with input `{failed_run_id, workflow_id, version, node_id, error}`. An error workflow's
  own failure starts no further error workflow; a test run starts none.
- **Waiting** (approval, form, timer, event, retry delay) holds no box; resume is in a fresh claim and,
  if box steps follow, a fresh box (the workflow image can always resume; a non-resumable engine's agent
  node waits in its own box, *Waiting* above). `logic.wait`: `until` or `for_s` is a `timer` wait woken
  once by `oaf.enqueue_due_waits()`, also after downtime; `event_key` is an `event` wait resumed by
  `sendRunInput` with that exact key (P4S-19), whose payload is added to each item as `event`.
- **Approvals and forms** (P4S-5, P4S-11; R25): a `workflow_approval` or `form` pending action, once for
  all items by default or once per item; subject and description rendered from the node; recipients the
  node's user ids, default the run's starter if a person, else the workflow's creator, notified through
  `M13.notify_pending_action`; deadline from `deadline_s` or `deadline`, outcome taken from the pinned
  node and only `reject` or `fail_run`; answered by any permitted person, never by the run. Approval
  output items carry `approval: {decision, comment, by}` on `approved` or `rejected`; a submitted form's
  values become the item on `submitted` (`submitPendingActionForm` validates against the node's
  `form_schema`, `pending_action.form_invalid`); a form deadline with `reject` routes to `rejected`.
- **Outputs over the threshold** (P4S-17, P4S-18): any port list over `item_reference_threshold_mb`
  (tenant setting, default 10, at most 100) is stored as JSON Lines through `M18.store_file` (owner `run`)
  and passed as `ItemsRef`; no run row, step row or event payload holds a list over the threshold.
- **Respond to webhook** (P4S-26): the first `output.respond_webhook` reached writes the response read by
  `await_trigger_response` (status, body, and the node's `headers` through `TriggerResponse`'s allow-list
  — `content-type` and `cache-control`, lower-cased; every other name dropped and the reply still sent,
  amended 2026-11-19, glue#362); a later respond node is skipped with `already_responded`; with none,
  the last node's output answers when
  the run ends; the run continues after responding. A respond-with-result timeout keeps the phase 2 202
  body `{run_id, status_url}`.
- **Versions:** an in-flight run stays on the version it started with.
- **Run limits:** a workflow run's `max_run_time` is the version's `max_run_time_s`, or the installation
  default (P4S-23); a pending action's deadline must fall inside it (`pending_action.deadline_invalid`).
- **Run view** (M9's screen): node states waiting (grey), running (orange, animated), done (green),
  failed (red), skipped (dimmed fill, border at 3:1), waiting for a person (blue), each with an icon and a
  translated label, animation off under `prefers-reduced-motion`; each node opens its input, output, log,
  timing, tokens and retries; a timeline under the canvas; past runs read-only in the same view.

## Handed to

- **Chat-message approvals** (single-use links bound to the recipient): M13 sends them; the link carries
  an `approval_link` credential issued by M01 and the answer reaches M9's `approvePendingAction` /
  `rejectPendingAction` directly (ruling R16).
- **"More than one respond node on the same path is refused at publish"**: M8's publish check.
- **Pinned sample data and tests cannot be taken from summary-only runs**: M8 and M6 refuse; M9
  exposes `data_kept` and `run.data_not_kept`.
- **Refusing "enters the box" connections for remote-runner targets at publish**: M6/M8 (ADR 0017
  point 12); the claim-time check is M10's.
- **Outbound webhook delivery of run events**: M12. **Alert delivery**: M13. **Usage records**: M4
  (written by M10's broker).
- **The run token's scope and minting**: M1 (8.1; ADR 0014). **Undo of assistant changes**: M15.
- **Notifying recipients of a pending action** (email, chat, single-use links): M13 through
  `notify_pending_action`, with `approval_link` credentials from M01 (ruling R16), under the run that
  owns the action only (amended 2026-11-19, oaf-kernel#231). A link dies once its action is answered.

## Open questions

9. ~~**Awaited children's spend against the parent's limit**~~ **Resolved 2026-11-13 (P3S-18, plan
   Gap 18):** at child start M9 caps the child's `max_spend` at the parent's **remaining** spend and its
   time at the parent's **remaining** time, so an awaited child counts against the parent as design 6.6
   says. No new contract field; the broker still enforces spend per run (ADR 0001 rule 7). Concurrent
   children can overshoot the parent's limit by their in-flight calls. (Deferred here from phase 2 by
   P2-G25: runs spend money from phase 3, and phase 2 recorded each run's own usage only.)
10. ~~**Event envelope vs `run_events`**~~ **Resolved 2026-11-03 (P2-G1):** `RunEvent` extends the kernel
    `Event` with `run_id`, `seq` and `epoch`; `node_id` and `step_id` stay in `payload` (section 4).
    Closes rules.md Gap 6.
11. ~~**The `LISTEN` driver**~~ **Resolved 2026-11-03 (P2-G8):** psycopg 3 (`AsyncConnection.notifies()`),
    the driver ADR 0010 already uses; if ADR 0015 gate 1 or 4 fails on the listener, the listener alone
    moves to asyncpg.
12. ~~**Webhook status URL**~~ **Resolved 2026-11-03 (P2-G20):** the 202 body is
    `{run_id, status_url: "/v1/runs/<run_id>"}`; reading it needs a credential of that tenant; there is
    no unauthenticated status (M11 OQ 5).

Owners: 9 resolved at phase 3 start (2026-11-13), ruling P3S-18; 10, 11, 12 resolved at phase 2 start.

**Resolved in the cross-check (2026-10-29):** claim vs dequeue (was OQ 1) and fairness (was OQ 3) —
ruling R7, `oaf.claim_run()`; no-credential paths (was OQ 2) — ruling R6, each keyed on its own row and
named in M01's definer table (`claim_is_current` stays a definer keyed on the run row; run retention is
installation maintenance); per-tenant cap override (was OQ 4) — ruling R9, `setWorkspaceRunCap` on the
allowlist; serving process (was OQ 5) — ruling R11; the approval gate (was OQ 7) — **one gate**,
`begin_operation` (fix round 1 replaced the earlier "engine asks first, M9 enforces again"); pending
actions with no run and the transport of module events (was OQ 8) — ruling R10, M9's `outbox`.

**Resolved in fix round 1 (2026-10-29):** run credential lifetime (was OQ 6) — one credential per
claim, expiry renewed with the lease by `oaf.renew_run_lease`, previous claim's credential revoked by
`oaf.claim_run()` (M01's minting contract now takes the lease expiry, `oaf.mint_run_credential(uuid, timestamptz)`, and the claim revokes the previous claim's credentials);
stale-claim boxes — fencing on every box call; the creator rule for run-created pending actions;
waits of non-resumable engines keep the box; `untrusted_input_seen` set by M9 itself; the run-end
order (stop box, then revoke); `start_triggered_run` takes the firing job's `ctx` and a pre-allocated run
id; test snapshots; quick agents; `tenancy.tenant.restored`; operator run-cap endpoints; box-facing
callers are `oaf-orchestrator` (R11); M9-owned `oaf` definers are migrated by M9's repository.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A101 (`m09_orchestrator.run_committed(uuid)`, fix round 4), A76 and A77 (M9's own `read_outbox`, `read_run_events` and `enqueue_event_job`, R38), A12 (`oaf.claim_run()`), A13 (`oaf.mint_run_credential(uuid, timestamptz)`), A15
  (`oaf.enqueue_due_waits()`), A20 (`oaf.claim_is_current`), A21 (`oaf.claim_expired_runs()`), A30
  (`oaf.queue_depth()`), A74 (`oaf.renew_run_lease(uuid, bigint)`), A85
  (`m09_orchestrator.on_tenant_lifecycle(uuid)`); the migration note on M9-owned `oaf` definers (A).
- **C:** C4 (the run claim), C5 (tables admitting `job`), C10 (`oaf-orchestrator` serves runs, R11), C18
  (approved actions, R14), C21 (`start_run` with `kind="assistant"`), C43 (run credential = one claim),
  C44 (`pending_actions` creator rule and the one approval gate), C45 (`consume_approved_action`), C48
  (the event-consumer rule); fix round 2: C53 (M9's own event definers), C54 (deadline outcomes and the
  approval bound to the revision, R25, R26), C55 (a webhook's 202 follows the queued run, R31), C65
  (untrusted marking from every outside tool call); fix round 3: C70 (the webhook lookup, `get_triggered_run`); fix round 4: C71; phase 3 start: C84
  (`definition.version` omittable for an agent, P3S-17), C86 (the kernel's `DefinitionVersionRef`, which
  `DefinitionRef`'s conversion helpers take, P3S-20); phase 6: C91 (`runs.git_binding`, resolved at start
  and inherited by a child; G4); remote runners: C107 (a run waiting for a runner, with M10); phase 5
  start: C108 (outbound webhooks in full: three of this module's run events are deliverable, read
  through `read_run_events`, ids only). Phase 4 start (glue#81): C94 (the frontier), C95 (the item-reference threshold,
  `FileRef`, `ItemsRef`, `StepAssignment`, `StepResult`), C96 (`sendRunInput` with `event_key`), C97 (code-node
  limits), C98 (approval recipients and grouping).

## Amendments (2026-11-03, run-ahead)

1. Shared pins `BoxState`, `PackagePin` and `ToolPin` are defined in `oaf_kernel.contracts.m09_orchestrator`; M10 and phase 3 import them. `StepAssignment` and `StepResult` are `extra="allow"` placeholders and `Item = dict[str, Any]` until phase 4. Supersedes the module name `oaf_kernel.contracts.m09`; ruled 2026-11-03 (run-ahead), oaf-kernel#20.
2. Model field lists (`EventBatch`, `RunInputAck`, `RunInput`, `RunSettings`, `QueueHealth`, `TriggerLimits`, `TriggeredRunRef`, `TriggerResponse`, `LedgerEntry`, `OperationOutcome`, `PendingAction`) and the limits (run cap default 10, installation maximum 1,000; event payload at most 65,536 bytes) are fixed in section 2; ruled 2026-11-03 (run-ahead), oaf-kernel#20.
3. The fake module is `oaf_kernel.fakes.m09_orchestrator`; `run.event_cursor_invalid` is oaf-kernel#19's and oaf-kernel#20 adds the other 32 codes; ruled 2026-11-03 (run-ahead), oaf-kernel#20.
4. Section 2 gains the internal-operation declaration `OrchestratorInternalV1`: one request and one response
   model per operation, no tenant id in any, scalars wrapped, bare service names as callers, `kinds=None` only for
   `queue_health` and `claim_is_current`, the operator run-settings operations `kinds={"session"}` with
   `M01.require_operator`, `job` from `triggers` only for the triggered operations, `mutating` true but for
   `get_*`, `list_*`, `read_events`, `queue_health`, `claim_is_current`, `export_runs_for_tenant` and `await_trigger_response`. It supersedes the `oaf_kernel.contracts.m09`
   spelling and the `oaf-…` caller spellings in section 2; ruled 2026-11-03 (run-ahead), oaf-kernel#20.
5. Section 6: until M05's real `approval_required` exists (oaf-kernel#26) the fake's single gate is `write_act` and
   (`not approval_off` or (`untrusted_input_seen` and `not safe_after_untrusted`)), with the diagnostic pseudo-tools
   at `approval_off = False`, `safe_after_untrusted = False`; ruled 2026-11-03 (run-ahead), oaf-kernel#20.
6. Section 6: the fake checks a job credential's liveness at `start_triggered_run`'s commit, so a revoked firing
   credential commits nothing and is refused `auth.unauthenticated`; ruled 2026-11-03 (run-ahead), oaf-kernel#20.
7. Review round 1: `export_runs_for_tenant` (`session (owner)`) and `await_trigger_response` are not mutating;
   `SetTenantRunCapRequest.workspace_id` is the one tenant-id exception (R9); `begin_operation`'s idempotency key
   includes the ledger state version; callers are only those section 2 names; `ClaimCurrent` and `Done` are the
   response models; the fake's `add_tool(descriptor, use)` and `FakeIdentity.revoke_credential(ctx)`; ruled
   2026-11-03 (run-ahead), review round 1.

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. Section 2 *The diagnostic task*: input, scope, the three pseudo-tools `diag.effect.keyed`,
   `diag.effect.reconcile` and `diag.effect.plain`, the approval wait and `run.start_diagnostic`
   (P2-G3); resume detection (P2-G32).
2. Section 2 *Operation ledger*: what a reconcile result does (P2-G18); untrusted marking of triggered
   starts in phase 2 (P2-G31).
3. Section 2 *Phase 2 values*: limits and attempts (P2-G11); ranges (P2-G12).
4. Open questions: OQ 9 deferred to phase 3 (P2-G25); OQ 10 (P2-G1), OQ 11 (P2-G8) and OQ 12 (P2-G20)
   resolved.
5. The run view and the Runs screen are M9's alone (section 8); M13 section 8 no longer lists them
   (P2-G26).
6. Audit from `oaf-orchestrator` is written over the internal listener after commit, keyed and retried
   (M13 OQ 1, P2-G10). The run-event retention period is M9's (rules.md *Retention*, P2-AG54).

## Slice amendments (2026-11-08, S0)

Written by OpenAgenticFramework#245 for the thin slice, ahead of phase 3 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Thin slice*.

1. Section 2 *Agent runs in the slice*: the input of an agent run (S0-2); `BoxSpec.engine_spec` built
   from the frozen definition and the run, with no secret (S0-1); the engine descriptors from
   `OAF_ENGINES_DESCRIPTOR` (S0-7); `max_attempts = 1`, a lost box fails with `box_lost` (S0-8).
2. Section 8: the slice subset of agent runs (S0-4).

## Slice 2 amendments (2026-11-11, S10)

Written by OpenAgenticFramework#253 for slice 2, ahead of phase 3 Task 0; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Slice 2*.

1. Section 2 *Agent runs in the slice*, *Slice 2 additions*: the bound connection in the run scope,
   connection route bindings, the workspace and the checkout (S10-3, S10-4); `max_attempts = 1` and
   write/act calls outside the ledger, untrusted marking still recorded (S10-5).
2. Section 8: the slice 2 subset.

## Slices 3 and 4 amendments (2026-11-12, S30)

Written by OpenAgenticFramework#267 for slices 3 and 4, ahead of phase 3 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Slices 3 and 4*.

1. Section 2 *Agent runs in the slice*, *Slices 3 and 4 additions*: `thread_key` honoured, the memory
   check (`agent.memory_off`), `open_thread` with the starter's credential, `Run.thread_id`, the
   `run_threads` lock shared by start and every terminal transition (`thread.busy`), the capped preload,
   and the append after success, idempotent per run, with the flag and the flush at the next start;
   section 1 gains `run_threads` and the three `runs` columns (S30-2).
2. Section 2 *Slices 3 and 4 additions*, section 3: `Idempotency-Key` on `startRun` with
   `run.idempotency_conflict`, and `untrusted_input`; section 1 gains `run_idempotency` (S30-3).
3. Section 5: `run.idempotency_conflict`, `thread.busy` (S30-8).
4. Section 8: the slices 3 and 4 subset.

## Amendments (2026-11-13, phase 3 start)

Written by [glue#75](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/75) from the
phase 3 plan's Gaps section. Rulings P3S-17, P3S-18 and P3S-20 in [`../rulings.md`](../rulings.md)
*Phase 3 start*; README entries C84 and C86. Open question 9 is closed above by P3S-18.

1. **`definition.version` may be omitted for an agent** (sections 2 *Models*, 3; P3S-17, C84). For
   `kind="agent"` only, an absent `version` means `M06.current_published`. It is resolved **at queue
   time** and stored on the run, so the run stays pinned to the version it started on and a republish
   mid-run changes nothing. An app calling an agent by API therefore survives a republish, as a webhook
   retargeted by M11 already does; without this it broke on every republish. The field stays optional, so
   a caller that wants a pin keeps passing one, and the API example omits it. `run.definition_not_published`
   still answers an agent with no published version.
2. **An awaited child spends from its parent** (section 2; P3S-18). At child start M9 caps the child's
   `max_spend` at the parent's remaining spend and its `max_run_time` at the parent's remaining time.
   Design 6.6 says an awaited child's time and spend count against the parent, and the broker enforces
   spend per run, so capping at start is what joins the two without a new field. Several concurrent
   children can still overshoot the parent by their in-flight calls, which is accepted. Closes OQ 9.
3. **The kernel's pinned-reference type** (section 2; P3S-20, C86). `DefinitionRef`'s conversion helpers
   take the kernel's `DefinitionVersionRef` (`to_definition_ref()`), so M06's `AgentVersionRef`, M08's
   later workflow refs and this module all name one type. Recorded here; rules.md Gap 10 closes only when
   P3-0a's kernel release lands.

## Phase 6 amendments (2026-11-13, P6)

Written by [glue#91](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/91) from the
phase 6 plan's Gaps section, for the build-now subset. Ruling G4; README entry C91. The remote-runner
items of that plan — `runner_id?` on `run.run.started`, the `runner_offline` reason on `run.box.lost`
and the `waiting_for_runner` status reason — are **not** here: they belong to the remote-runner
amendments, which moved out of this task and are still owed.

1. **`runs.git_binding`** (sections 1, 2, 5; G4, C91). The `runs` row gains
   **`git_binding`** — `{connection_id, repository, base_ref, branch}` or null.

   It is resolved **at run start**, before the claim, from the definition's `git.repository_from` and
   `git.base_ref_from` expressions evaluated over the run input, and the repository it yields is checked
   against the connection's `repositories` list (M05's `github_app` kind). A repository that is not on
   that list is **`run.git_repository_not_allowed`** (400, section 5), and **the run fails before it is
   ever claimed**, with the reason stated on the row. Failing early is the point: a run that claimed
   first would hold a box and a credential to discover a refusal that was knowable from its input.

   Once resolved it is **stored on the run**, so the binding cannot move under a running run even if the
   connection's list is edited — the same reason the pinned definition reference is stored rather than
   re-read. It is the single source M10's broker scopes its routes by and M3 mints against, so one run
   can only ever touch one repository per connection.

2. **A child inherits its parent's binding** (section 2; G4, C91). A child run takes the parent's
   `git_binding` unchanged when its own definition carries **`git.inherit: true`**; otherwise it
   resolves its own from its own input, and is checked the same way. Inheriting rather than
   re-resolving is what keeps a tree of runs on one repository: a child that re-derived from its own
   input could land on a different one and the tree would quietly span two.

3. **Run kind `system` needs no amendment** (section 1; G28). The phase 6 plan lists it as new. It is
   **already** in the `runs` row's kind list (`agent`, `workflow`, `diagnostic`, `system`) and described
   in section 2, so nothing is added here. The plan's G28 reading — that the kind has to be introduced —
   was written against an earlier state of this contract. What that ruling still owes is the Git
   export's *use* of the kind, and that belongs to M14's amendment, which moved out of this task.

## Amendments (2026-11-16, oaf-api#406)

1. **The lifecycle consumer applies as `oaf_orchestrator_consumers`** (section 1; section 4 *Consumed*;
   README A85). Migration `0003f_consumers_login` (oaf-orchestrator#44) grants it `EXECUTE` on
   `m09_orchestrator.on_tenant_lifecycle(uuid)` and `SELECT, UPDATE` on `lifecycle_cursor`, and the body
   refuses any other `session_user`; the reader stays `oaf_worker`, so A76's grants are unchanged.
   Coordinator ruling on OpenAgenticFramework#71.

## Amendments (2026-11-17, oaf-orchestrator#61)

Ruled on [oaf-orchestrator#61](https://github.com/OpenAgenticFramework/oaf-orchestrator/issues/61). The
creator rule compared credential subjects, and an `api_key`'s subject is the key, so one person could
create a pending action with their key and answer it from their session.

1. **`pending_actions.created_by_user`** (section 1): `uuid`, nullable. When a `session`, `api_key` or
   `delegation` creates an action, M9 calls M01's `oaf.current_credential_person()` (A170) in the creating
   transaction and stores the answer. It is null for a run creator, and wherever A170 answers null: a
   delegation, a buyer's first key and its successors, or a key whose creator has left the tenant. The
   column is M9's own record of the check and is not on the `PendingAction` boundary model. Adding it
   there for oaf-ui#74 is a later additive kernel field.
2. **The creator rule compares people first** (section 2 *Who may answer*). On answer, M9 calls A170 again
   in the answering transaction. Two equal non-null people are `pending_action.self_answer`. When either is
   null, the answering subject is compared with `created_by_subject`, as before. A run-created action is
   unchanged: the person who started the run may still answer it.
3. **No new error code.** The refusal is `pending_action.self_answer` (403). Its English and Spanish
   messages in oaf-kernel ("You cannot answer a pending action you created." / "No puedes responder una
   acción pendiente que creaste.") already describe it.
4. **Migration** `m09_orchestrator/0003k_pending_created_by_user` adds the column; an action created before
   it has no person and keeps the subject compare. oaf-api's guard describes the revision before
   oaf-orchestrator moves its pinned image.

## Amendments (2026-11-18, oaf-kernel#173 and oaf-kernel#166)

1. **No usage field on `Run`** (section 2; oaf-kernel#173). The total of a run tree is the sum of
   `M04.get_run_spend` over the run and its children; M9 reads it through M04's internal `get_run_spend`
   declaration (`ProvidersInternalV1`). `getRun`'s response carries no usage.
2. **A run reads its own awaited children** (section 2 `get_run`; section 3 `getRun` and *What a run
   credential may do here*; oaf-kernel#166). A `run` credential may `getRun` only itself and its own
   awaited children. The child's output is the parent's tool result (M07 *Depends on*: the parent waits
   and reads the child's outcome). A child started without awaiting, and any other run, stay refused.

## Amendments (2026-11-18, oaf-kernel#175 and oaf-kernel#176)

1. **Long-lived agent runs read the frozen definition** (oaf-kernel#175). An agent run is `long_lived`
   exactly when M06's `FrozenAgent.long_lived` is true, and its box gets `BoxSpec.idle_pause_s` from
   `FrozenAgent.limits.idle_pause_s` (600 s unless the agent sets one). A diagnostic run stays long-lived
   from its input. **Pausing** calls `M10.snapshot_workspace` (which quiesces the box before capturing it) with the claim's run credential, records
   `run.run.paused{snapshot_file_id}`, then `stop_box`, then releases the claim; **resuming** starts the
   fresh box with `BoxSpec.workspace_snapshot` set to the recorded `WorkspaceSnapshot` and gives the engine
   `SnapshotRef(snapshot_id=file_id, workspace_digest=digest)`. *Depends on* gains `M10.snapshot_workspace`.
2. **`run.llm_call.started`** (oaf-kernel#176; section 4): box-reportable, sent before each model call. It
   carries no *data* field, so a summary-only run keeps it whole.
3. **`LedgerEntry.args_digest`** (oaf-kernel#176; sections 1 and 2): the recorded intent's digest, kept
   for a summary-only run. With item 2, a box that resumes a summary-only run counts its spent steps and
   recognises its unsettled writes without log lines (M07 section 2). Section 7 gains one name.
4. **`run.llm_call.started` has a closed payload** (oaf-kernel#178 review round 1; section 4). Only the
   listed fields, each pattern-bound; anything else is `request.validation`. Section 7 gains one name.
5. **Only pinned models, and refusals give a count** (oaf-kernel#178 review round 2; section 4). A pattern
   cannot tell a model id from a secret, so `run.llm_call.started` names only a model the run's frozen
   definition pins; the refusal reports how many problems it found, never a field name. A paused run's
   workspace snapshot is a file of the run, so it expires with the run's `retain_until` through the
   existing `set_owner_expiry` push, never on a period of its own. Section 7 gains one name.

## Amendments (2026-11-18, oaf-kernel#179)

1. **`BoxSpec.model_calls_used`** (section 2 *Run credentials, claims, waiting and run end*): M9 fills it
   at every engine box start from its count of the run's `run.llm_call.started` events and does not
   start the box when it cannot count. This is what lets M10's broker enforce `max_steps` per run rather
   than per box (oaf-runner#64). It needs no new M9 operation: M9 already stores and counts the event,
   and it builds the spec. No section 7 name is added here; the M10 broker suite holds the property, and
   oaf-orchestrator proves its half with its own test.

## Amendments (2026-11-19, glue#356, oaf-kernel#223)

1. **`Step`, `StepRowStatus` and `ItemsSummary`** (section 2 *Models*). `listRunSteps` answered
   `Page[Step]` and `Step` was never defined. `Step` has the fields `id`, `run_id`, `node_id`,
   `item_index` (`None` is the node row), `attempt` (at least 1), `status`, `node_finished` (node row only,
   `False` on item rows), `port`, `outputs` (`None` when summary-only), `skip_reason` (the four reasons of
   `run.step.skipped`, or `None`), `started_at` and `ended_at`. `StepRowStatus` is `queued`, `running`,
   `waiting`, `succeeded`, `failed`, `skipped`, `cancelled`. Whether a node has finished is its own field
   rather than a status, because a node can still have open activations while its rows so far have all
   ended. `ItemsSummary(count, items)` is a port's output on a row: a count, and the items inline or by
   `ItemsRef` under the same threshold rule as `StepResult.outputs`.
2. **`list_run_steps`** joins the `Runs` Protocol and the internal declaration as `listRunSteps`'
   internal operation (section 2; caller `api`, not mutating, `run.not_found`).
3. **The fake** (section 6) records rows with `fake.add_step`, which assigns `seq`, and lists them in
   `seq` ascending, paged on `seq`.
4. **Section 7** gains the names for listing order, the node-row link, paging, a row added mid-listing,
   summary-only outputs, `node_finished` and `skip_reason`.
5. **Round 1: `parent_step_id` and `seq`.** An item row names its node row by `parent_step_id` (`None` on
   node rows), so an agent run's engine steps, whose `node_id` is `None`, still group correctly; grouping
   by `node_id` could not tell two engine steps' items apart. Paging is ordered by `seq`, a per-run
   sequence assigned when a row is inserted, with the cursor on `seq`: in a live run new rows always land
   after the cursor, whereas the earlier per-node order would insert a new item row ahead of a cursor
   already past its node and skip it. Rows are returned in `seq` order and the client groups them.

## Amendments (2026-11-19, oaf-kernel#231)

1. **`notify_pending_action` is sent under the run that owns the action** (M13 section 2): the worker
   forwards that run's credential; M13 refuses any other run with `auth.forbidden`.
2. **`oaf.pending_action_binding` answers `run_id`** (oaf-orchestrator#93's binding, which M1's
   `oaf.mint_approval_link` reads): the action's run, or null for an action with no run (an
   `assistant_change` a person created), which no run owns. M1 compares it with the notifying run
   credential (M01 amendment of this date). Added beside the four existing columns; no other caller
   reads it.
3. **A link dies once its action is answered** (section 2 `answer_pending_action`'s kinds; *Handed to*):
   the first answer, through any link or credential, ends every other recipient's link, as oaf-api#495
   built. M9's answer path already refuses a second answer (`pending_action.already_answered`); M1
   refuses the link before M9 is reached.

## Amendments (2026-11-19, glue#362, oaf-kernel#232)

1. **`TriggerResponse.headers`** (section 2 *Field lists*). The respond node has headers to pass to M11's
   webhook handler and the row defined none, which is what held oaf-kernel#232. The field is additive and
   defaults to none, so a reply that names no header is the reply this type has always carried.
2. **The allow-list is `content-type` and `cache-control`, by name, and it drops rather than refuses.**
   Names are compared and stored lower-cased, because an HTTP field name is case-insensitive and the
   node's setting is written in title case. A name outside the list is dropped whatever its value is, so a
   `Set-Cookie` carrying something that is not even a string still costs the reply nothing. A value is
   read only for an allow-listed name, and only to drop one that is not an HTTP field value (visible
   ASCII, space and tab): a value carrying CR or LF would otherwise write back the headers the allow-list
   exists to drop. Dropping never fails the run — the mapping is tenant-authored.
3. **The hop that writes the reply filters again** (section 2; M11 section 2 *Webhook*). Validation is
   what a `TriggerResponse` passes through when it is built, and neither `model_copy(update=…)` nor a
   mutation of `headers` in place goes back through it, so the allow-list also holds where M11 turns the
   answer into a response. This is not belt and braces: it is the only place the header reaches a caller.
4. **Section 7** gains `test_trigger_response_carries_allow_listed_headers_and_drops_the_rest`, the name
   the kernel suite carries in its `EXTRA_TESTS` until this lands. M11 section 7's
   `test_respond_with_result_returns_the_response` now also reads the reply's headers; no existing name
   looked at them, so the handler could have dropped every one and stayed green.

## Amendments (2026-11-19, oaf-orchestrator#104)

1. **A triggered start carries the firing trigger's node** (section 2 *Triggered starts*). M11 keys a
   workflow's triggers by `source_node_id`, but the start carried only the trigger, the firing key and
   the target, so the interpreter fell back to the version's first trigger node: a workflow with a
   schedule node then a webhook node ran the schedule branch on a webhook firing, and a with-result
   webhook never reached its respond node. `start_triggered_run` gains `source_node_id: str | None`,
   required with no default, as `target` is.
2. **The node comes from the binding, never from the caller.** M11's `oaf.bound_trigger_target()`, keyed on
   the calling credential's binding, answers the row's `source_node_id` beside its pin (README A174; M11
   amendment of this date). The request's value must equal it or the start is `auth.forbidden`, as a
   mismatched `target` is; what the run records and starts at is the binding's answer.
3. **The run records it** (section 1 `runs`): the trigger reference gains `node_id`, present only when the
   trigger names a node, so `Run.trigger` and the expression scope's `run.trigger` stay a string map.
4. **The interpreter starts there and nowhere else** (section 9 *Entry node*). Only the other nodes with
   no input are resolved as not run. A node id the frozen version lacks fails the run with
   `no_entry_trigger` rather than starting a different branch; the row's pin is read `FOR SHARE` in the
   start's transaction, so this needs a version written outside M11's publish path.
5. **`startRun` starts at the version's `trigger.api` node** (section 9 *Entry node*), then
   `trigger.manual`, then the first trigger node, so an API start no longer runs whichever trigger node
   happens to come first. Child and error-workflow runs keep their `trigger.workflow` node.
6. **Rulings.** A trigger with no node keeps the first trigger node: such a trigger exists only through
   `createTrigger`, names no branch, and refusing it would stop triggers that work today. The `trigger.api`
   order covers test runs too: a canvas test run that names no entry starts where an API start would.
7. **Section 7** gains the *Entry node* names.

## Amendments (2026-11-19, glue#367)

1. **`get_step_items` takes the assistant's run** (section 2 *Step work* and the internal operations
   table). M8's `previewExpression` by run reads the run's items through this call under the caller's
   credential, and the assistant's tool `workflows.check_expression` serves that operation from a
   `run (on-behalf-of)`, which the kinds did not list. The call now admits that credential **only while
   `previewExpression` is served** (`CURRENT_OPERATION`) **and only for a run whose workflow is in the
   calling run's `run_workflows` binding**; visibility for the on-behalf-of user (6.1 "who sees a run",
   R20) still applies on top. Round 1: the first draft admitted any run the user may see, which let the
   assistant read the items of any visible run through this call regardless of the binding; that is now
   `auth.forbidden`, as is any on-behalf-of call outside `previewExpression`. A plain `run` credential is
   still refused: the box never calls it (section 2 *Rules*).
2. **The binding is checked here as well as in M8** (M01 and M15 *Amendments (2026-11-19, glue#367)*).
   M8 checks `workflow.read` on the run's workflow, bound to `run_workflows`, before it calls this; M9
   does not rely on that and asks `M01.authorize` for `workflow.read` on the run's workflow under the same
   credential, so a caller that skipped M8's check is still refused. M9 holds no copy of the binding.
3. **Section 7** gains `test_get_step_items_admits_on_behalf_of_run_only_serving_preview_on_a_bound_run`
   and `test_get_step_items_refuses_on_behalf_of_run_outside_preview_or_on_an_unbound_run`.
4. **The request carries the served operation** (oaf-kernel#241). `CURRENT_OPERATION` is set in `oaf-api`
   and does not cross into `oaf-orchestrator`, so without it M9 could never see `previewExpression` over
   the listener. `GetStepItemsRequest` gains `operation_id: str | None`, optional and additive (ADR 0021
   point 8), as `AuthorizeRequest.operation_id` and `ApprovalViewRequest.operation_id` carry it. M9 serves
   the call under it and forwards it to M1 with the bound read. It can only narrow: none, or any other
   value, refuses the on-behalf-of run, and a person's session, API key or delegation is decided as
   before. M1 resolves `run_workflows` for the calling run when M9's `authorize` arrives, from M15's
   rows; M9 sends no target set.

## Amendments (2026-11-20, glue#372)

Found on oaf-api#64: an alert whose channel is a workflow could not be delivered. `raise_alert` runs under
the event job's `job` credential (ruling R6), `start_run` admitted no `job`, and no `job_ok` action
covered a start. Ruled by the coordinator on glue#372 (P4S-40), the same shape as `get_frozen`'s firing
job (oaf-kernel#219).

1. **`start_run` admits a `job` bound to an alert rule** (section 2 *Runs*, the internal declaration and
   its operations table). The binding is `bound_source_kind = "alert_rule"`, `bound_scope =
   {alert_rule_id, workflow_id}`, read through `oaf.current_job_binding()` (M01 A162). The start must be a
   published run of exactly that workflow at the version `M08.current_published` answers now, under the
   same credential (which M08 already admits for `job`), in the credential's own tenant. Everything else
   is `auth.forbidden`, decided before the definition is looked up so the refusal says nothing about what
   exists, and before the idempotency key is claimed. M9 then asks `M01.authorize(ctx, "workflow.run",
   workflow)`, M08's new action, reads the frozen version with `M08.get_frozen` and records the scope
   with `M01.record_run_scope` under the same credential (M01 and M08 amendments of this date), and
   writes `runs`, `run_seq`, `run_events` and `run_idempotency` under it (section 1).
2. **Only `api` may call it so.** M13 runs in `oaf-api`; `triggers` and every other service stay outside.
3. **Fails closed until the binding is minted.** How the alert job gets its bound credential (a delivery
   job per matched workflow-channel rule, minted bound by `oaf.dequeue_job()`, as a firing's is in M01
   *Amendments (2026-11-17, oaf-api#420)* item 4) is built in oaf-api with M13's delivery. Until it lands
   no credential carries `alert_rule` and every alert start is refused, as today.
4. **Section 7** gains `test_alert_job_starts_its_rules_published_workflow` and
   `test_alert_job_start_refused_for_another_workflow_version_or_tenant`.

## Amendments (2026-11-20, glue#377)

1. **An assistant run's definition is read from M15** (*Depends on*; M15 section 2 and its
   *Amendments (2026-11-20, glue#377)*). `DefinitionRef(kind="assistant")` named M15's platform-shipped
   definition and no module offered it, so the claim of an assistant run had nothing to build
   `EngineRunSpec` from and started no box (oaf-orchestrator#110). At **every claim** of a run of kind
   `assistant`, and before `M10.start_box`, M9 calls `M15.get_assistant_definition(ctx, run_id)` with
   the claim's own run credential — the same point and the same credential as `M06.get_frozen` and
   `M06.get_test_snapshot` for an agent run, so a resume rebuilds the spec rather than keeping one.
   The prompt, the platform-provided tool list, the memory binding (`assistant_conversation`, bound to
   the conversation's turns, which M9 built from `StartRunRequest.conversation_id` at start) and the
   limits come from it.
2. **M9 does not re-resolve the provider.** `AssistantDefinition.provider_ref` is the
   `RunScope.providers` entry M9 itself recorded at run start (ruling R22); M15 reads no tenant default
   at the claim. So an assistant run keeps the provider it started on for as long as it lives, and a
   tenant that changes its assistant model mid-conversation changes the next run, not this box. M9
   builds `BoxSpec` from it as for an agent run: `M04.get_provider_route` for the route, the key never
   on the spec.
3. **It is an internal call of M9's, not a widening of the assistant's scope.** The operation is on
   `/internal/m15/v1/…`, M9 is its only caller, and it is **not** in the run's `allowed_operations`, so
   ruling R12's `ASSISTANT_ALLOWED_OPERATIONS == ops(ASSISTANT_TOOLS) | {recordAssistantChange,
   appendAssistantTurns, listAssistantTurns}` is unchanged and the assistant's box cannot reach it.
   M15 admits only that run's own credential: another run's and an unknown `run_id` are
   `auth.forbidden`, and a run that is not an assistant run is `assistant.not_assistant_run`.

## Amendments (2026-11-20, oaf-orchestrator#6)

1. **An assistant run's package pins come from its definition** (M15 section 3, *The `oaf/assistant`
   package*). At every claim of a run of kind `assistant`, M9 puts `AssistantDefinition.tool_pins` on the
   engine spec's frozen definition and one `PackagePin` built from them (package `oaf/assistant`, the
   pins' version and identity digest, which M15 fixes per run) on `BoxSpec.packages`, as `package_pins`
   does for an agent's frozen tools.
2. **They are the run's frozen pins.** The same `PackagePin` is recorded as the run's
   `RunPins.packages` before `M10.start_box`, because `M05.package_mounts` admits only packages equal to
   the caller run's own `get_run_pins`, digest included. A later claim of the same run reads the same pins
   (M15 answers them unchanged), so recording them again changes nothing; a claim whose definition named
   other pins than the ones recorded fails with `platform.internal` rather than mounting either.
3. **A definition with no stored package** answers `platform.unavailable`; the claim fails before any
   box, as it did before this amendment.

## Amendments (2026-11-25, oaf-orchestrator#140)

1. **The assistant's approved test run of a draft starts as a root run for its user** (section 2 *Runs*,
   `start_run`). Only through oaf-api's internal door, only from an assistant run started by a user, and
   only for the test-of-a-draft request shape. `started_by` is the on-behalf-of user on the row and the
   recorded scope (no `on_behalf_of_user_id`, no `allowed_operations`), so both the user and the assistant
   can read it; M1 decides `agent.test` for that user. The test run inherits the assistant run's
   `untrusted_input_seen`. Every other run-credential start of a draft stays a child start and is refused
   with `run.child_not_pinned`.

## Amendments (2026-11-26, glue#507)

1. **`get_step_items` takes M08's test-grading job** (section 2 *Step work* and the internal operations
   table). M8's `run.run.*` consumer grades a workflow test that names a node by reading that node's
   items under the event job's credential, through the event worker's service token (M08 *Depends on*).
   The call admitted neither, so every node-named test failed `auth.forbidden` on a run that succeeded.
   It now admits caller `worker` and kind `job`: **only a plain job** (`oaf.current_job_binding()` names
   no source; a job bound to an alert rule, a trigger firing -- even after its trigger is deleted -- or
   an OAuth flow is refused before any run is read, whatever run it names), and **only for an ended workflow test run of a frozen test snapshot**
   (`test` and `test_snapshot_id` set, status terminal) in its own tenant. Any other run of the tenant
   is `auth.forbidden`; another tenant's run answers `run.not_found` exactly as an unknown one.
2. **Why the tenant wall and not the event's run.** M9 cannot verify which run a job's event names without
   a new definer (the job row is M1's, `oaf.jobs`, which the app login does not read), and a job already
   reads any run of its tenant, input and output included, through `get_run` (oaf-kernel#208). A job
   credential is held by platform services, never by a tenant's code (a box holds a run credential); binding
   the job to its event's run is a follow-up that needs M1 to expose the job's event.
3. **Where M9 reads them.** A job reaches `run_events` and not `steps` (section 1). M9 serves the job's
   read from the node's latest `run.step.succeeded` event, the payload the step row is written from; a
   node stored by reference is refused as for any caller. No table policy changes.
4. **Section 7** gains `test_get_step_items_admits_job_only_for_a_workflow_test_run` (123 -> 124 names):
   it reads succeeded, failed, timed-out and cancelled test runs, and refuses queued and running ones,
   a published run (test or not), an agent's test snapshot run, a diagnostic run, bound jobs and a
   file-link credential. The fake's `TriggerBindings` gains `bound_to_a_firing`.

## Amendments (2026-11-26, oaf-api#594)

1. **The same holds for a workflow's draft.** M08's `startWorkflowTestRun`, forwarded for the
   assistant's approved `workflows.request_test_run`, has the test-of-a-draft shape with `kind =
   "workflow"` and is admitted exactly as the 2026-11-25 amendment admits an agent's: a root run with
   `started_by` the on-behalf-of user on the row and the scope, the assistant run's
   `untrusted_input_seen` inherited, and M1 deciding `workflow.edit` on the workflow for that user while
   `startWorkflowTestRun` is served. M1 refusing answers `run.definition_not_found`, the workflow start's
   one answer for "not yours" and "not there". Every other run-credential start of a workflow draft stays
   a child start, refused with `run.child_not_pinned`.

## Amendments (2026-11-26, oaf-runner#94)

1. **A long-lived run counts `max_steps` per input** (section 2 *A long-lived run's current input* and
   *The model calls a run has used*). The broker counted per run from M9's run-wide count, so one
   assistant conversation got 200 model calls across all its messages (OpenAgenticFramework#76) where
   M15 gives it 200 per input. M9 now decides where an input begins, from what it alone holds: the
   inputs queued for the run by others (`run_inputs`) and the acceptance that first marks each row. The box reports;
   M9 validates; the box never decides.
2. **`BoxSpec.input_seq` and the per-input count** (M10 section 2): set by M9 for a run with a current
   input, at every engine box start, under the claim.
3. **`M10.begin_input`**: M9's call, with the claim's run credential and its count for the input, when a
   running box starts its next input: inside the append's transaction, before it is answered, bounded
   with one retry. Not a new M9 operation and no new error: it is a call out from `appendRunEvents`, and its
   failure fails closed (the earlier input's count keeps running, so the run may end early, never late).
   Review round 1 (2026-11-26): the call carries M9's count rather than a bare reset, so a retried or
   late call cannot discard calls already counted for the input; the input start is decided by the
   `run_inputs` row alone; and the bound is stated over the calls M9 and the broker see. Review round 2:
   the box's appends arrive before M9 records its `box_id`, so M9 also makes the call when it records
   the box as running if the input moved past the spec's; a repeated acceptance makes the call too
   (safe by M10's rule); the count is read again for each attempt. Review round 3: both decisions are
   made under the run row's lock, so the call is never skipped by both; the early end on a lost call is
   stated; M07 counts from the same start as M9. The implementation's review: the append's
   transaction is published by both doors and committed after the handler, so the call is made inside
   it, where the acceptance is visible (a call after the handler could not see it).
4. **Resume and re-claim mid-input.** A resumed box re-accepts the input it is finishing; that names an
   input already accepted, so it starts nothing, and the box's spec carries that input's own count. A
   zombie box's append is refused for stale fencing before anything is recorded.
5. **Section 7** gains two names. M9 keeps the event that started the current input as its own record
   (a column, or derived from the stored events, as oaf-orchestrator chooses); no section 1 table is
   named for it.


## Amendments (2026-11-26, oaf-orchestrator#147)

**Why.** A worker drives one claimed run at a time, and a long-lived run keeps its claim until it is
paused. Measured on 2026-11-26 (oaf-orchestrator#147): an install with two workers held both with
idle assistant conversations (the onboarding run, which never ended, and the agent-builder run, idle
since its publish), so the person's first agent run stayed `queued` for minutes with the tenant at 2
of 10.

1. **An idle long-lived run gives its claim up sooner while runs wait for a worker** (section 2
   *Waiting*; the 2026-11-18 amendment's *Pausing*). *Idle* is unchanged: every input finished and
   nothing written to the run's stream for the period. A run is paused after its own `idle_pause_s`,
   as before, **or after the worker's `pressure_idle_s`** (default 10 s, never longer than the run's
   own `idle_pause_s`) **when a run has been `queued` for at least the worker's `pressure_wait_s`**
   (default 3 s). The worker reads the count with `oaf.queue_depth()` (A30: counts only, no tenant,
   no run id), which the run worker's login may now execute, and measures the wait itself, as how long
   it has seen the queue non-empty: `queued_at` is not reset when a paused run is queued again on its
   next message, so A30's `oldest_wait_s` would read a resumed run as long-waiting at once. The idle re-read under the run's row lock
   that decides the pause uses the same period the pause was decided on. **The count includes a run
   held back by its tenant's cap**, so while any tenant has a run waiting at its cap, idle long-lived
   runs install-wide pause after `pressure_idle_s` rather than their own period. That costs a snapshot
   and, on the next message, a fresh box start; it is accepted for now (a paused run also stops
   counting toward its own tenant's cap), and a count of claimable runs only, through a definer of its
   own, is the refinement if it is measured to matter. Only a run whose engine can resume is paused,
   exactly as before; the snapshot, the events (`run.run.waiting{wait_kind: input}`,
   `run.run.paused`), the park and the resume on the next input are the existing ones, so a person's
   next message resumes the run from its snapshot as after any pause. When the workers are held by idle
   long-lived runs whose engines can resume, a queued run is claimed within about
   `pressure_wait_s + pressure_idle_s` plus one pause; a worker held by a busy run, or by a run whose
   engine cannot resume, is not freed by this.
2. **An assistant run whose conversation has ended ends instead of pausing.** When an assistant run is
   idle (either period above), M9 reads `M15.get_assistant_definition` again with the claim's run
   credential before it pauses. `assistant.conversation_closed` (M15 *Amendments (2026-11-26,
   oaf-orchestrator#147)*) ends the run `succeeded` with reason `conversation_closed`, through the run
   end order, re-reading idle under the run's row lock first as the agent-stop rule does (an input
   committed before that lock is delivered and the run carries on). Any other answer, a refusal or an
   unreachable M15, is not an end: the run is paused as before. **Input during the end is refused by
   M9.** In the transaction that re-reads idle under the run's row lock, M9 also marks the still
   running run `status_reason = conversation_closed`; `sendRunInput` refuses input to a run so marked
   with `run.not_accepting_input`, under the same lock, and the terminal write (same reason) follows.
   `cancelRun` on a run so marked leaves the mark and answers the run as it stands, as for one already
   asked to cancel. So, for the end at idle, no input is accepted between the decision and the
   terminal write, whichever door it came by. The same answer at a **claim** of an assistant run ends
   it `succeeded`, `conversation_closed`, with no box, stopping an earlier claim's box as the
   time-limit path does; that end writes no mark. Inputs can then go unanswered, all accepted: one the
   run accepted before its box was lost mid-turn after the profile completed, and any sent through the
   direct door (`sendRunInput`, not M15's `send_message`, which refuses it) after the conversation
   ended and before the claim's terminal write, including one that woke a paused run.
   Accepted, because M15 ends a conversation only on a completed onboarding profile, whose save is
   the wizard's outcome and is already committed.
   **Rollout:** oaf-orchestrator reading this answer deploys with or before the oaf-api that gives
   it; an older M9 fails such a run at a claim with `assistant.conversation_closed` instead of ending
   it. No new event and no new error.
3. **Section 7** gains `test_idle_long_lived_run_pauses_early_while_a_run_waits` and
   `test_assistant_run_of_an_ended_conversation_ends_at_idle`.

## Amendments (2026-11-27, OpenAgenticFramework#534)

A workflow's `agent.published` / `agent.quick` node whose incoming mapping gave no `task` (the mapping
named another field, the edge had no mapping, or `task` rendered to blank text) started its child with
`{"message": ""}`, and the child could only end `engine.gave_up`, with nothing pointing at the mapping.

1. **The interpreter checks each item's message before starting its child.** An item whose mapped
   `task` is absent, null, or a value whose text form is empty after trimming starts no child and is
   a failed item with code `step.agent_message_missing`; its message names the node and says whether
   `task` was absent or empty, and carries no item data (no value and no field name of the item, which
   may itself be data when the edge has no mapping). The node's `on_error` applies as to any failed
   item: under `stop` no child starts for any item and the run fails with the code of its
   lowest-index failed item, as for setting and mapping failures.
2. `step.agent_message_missing` joins the **Step error keys** table (text in the kernel catalogue). It is
   a platform step's key: the box never reports it, and `StepError.code` is unchanged.
3. No section 7 name is added: the interpreter's own tests in oaf-orchestrator hold the property, as
   for the other interpreter rules.

## Amendments (2026-11-27, OpenAgenticFramework#572)

Owner decision (the maintainer, 2026-11-27): the workspace's *act without asking* setting (M15 section 3
*Acting without asking*), admin-only and off by default, lets the meta assistant's own actions go
through without a card. M15 states the setting on `AssistantDefinition.act_without_asking`; **this
module decides what it waives**, and keeps the ceiling in its own code, as for `tool_settings`.

1. **The gate (section 2 *Operation ledger*).** For a run whose **own row** has
   `definition_kind = 'assistant'`, when the definition read for that `begin_operation` carries
   `act_without_asking`, every pin whose tool is in M9's own `ACT_WITHOUT_ASKING_TOOLS` (the section 3
   tools of M15 that write or act: the create, draft, lock, onboarding and request tools; **not**
   `connections.request_setup`) is decided as `approval_off` and `safe_after_untrusted` true, so no
   `tool_approval` is raised for it, outside content or not. A pin outside that list keeps its
   settings. The `run.operation.*` event of a call that would otherwise have been gated carries
   `approval: "act_without_asking"` and `enabled_by`. No other kind of run reads the definition, so an
   agent run, a workflow run, a diagnostic run and every run they start are decided exactly as before.
2. **The setting answers an assistant run's publish and test-run cards (section 2 *Pending actions*).**
   `create_pending_action` from a `run` credential whose run has `definition_kind = 'assistant'`,
   kind `assistant_change`, `confirms.operation_id` ∈ {`publishAgent`, `publishWorkflow`,
   `startAgentTestRun`, `startWorkflowTestRun`}, with `act_without_asking` on the definition read at
   that moment **and `confirms.target_id` in its `targets`** (an agent or workflow this conversation
   created, or the conversation's own target; any other target is created `open` and waits for a
   person as before): the action is bound exactly as before (R26: `approval_view`, revision, `content_hash`,
   diff) and stored in the same transaction as **approved**, `answered_by_kind = 'setting'`,
   `answered_by_actor_kind = 'user'`, `answered_by_actor_id` = `enabled_by`. The run is not put in
   `waiting`; `run.pending_action.created` and `run.pending_action.approved` (with
   `approval: "act_without_asking"` and `enabled_by`) are written, and the approval reaches the run as
   its next input (`run.input.received`), as after a person's answer (R14). The response carries
   `status = 'approved'`, so a box may make the confirmed call at once.
3. **`consume_approved_action` admits `setting`**, and only on an `assistant_change`; every other
   condition (creating run, `confirms` at this revision, current `content_hash`, unused) is unchanged.
   `setting` is never written on any other kind, never by a person's answer, and a `run` credential
   still answers nothing (R12): the setting answers at creation, inside this module, or not at all.
4. **Not waived:** `form` (the connection set-up), `workflow_approval`, `unknown_outcome`, every action
   created by a non-assistant run or by a person, and the deadline rule (R25: the setting is not a
   deadline outcome and never turns one into `approve`).
5. **Read at each decision, never cached past it.** Turned off, the next `begin_operation` gates and
   the next card waits for a person; an action the setting already answered stays approved and bound.
   A definition that cannot be read refuses as it does today (`platform.unavailable`), never treated as
   on.
6. **Schema:** `pending_actions.answered_by_kind`'s check admits `setting`, and a `setting` row must be
   an `assistant_change` created by a run (a check constraint, so no other writer can store one).
7. **Section 7** names the eight boundary tests under *Act without asking*: the waiver only for an
   assistant run's section 3 tools and never for another run's, the setting's answer bound to its
   action, revision and hash and used once, only on the conversation's own targets, turning it off
   mid-run, and connection set-up and run-time approvals left alone. The box treats the queued
   approval signal after an answer it already used as `already_used`, not as an error.

## Amendments (2026-11-27, OpenAgenticFramework#591)

Owner decision A (the maintainer, 2026-11-27): no cards during a first build of a never-published target the
conversation created; one card at the first publish; a per-build *Build and publish without asking*
switch scoped to the conversation (M15 section 3 *A first build, and building without asking*). M15
states the facts on `AssistantDefinition.build_waiver`; **this module decides what they waive**, with its
own lists, by the path of OpenAgenticFramework#572.

1. **The gate.** For a run whose own row has `definition_kind = 'assistant'`, when the definition read
   for that `begin_operation` carries a valid `build_waiver`, every pin whose tool is in M9's own
   `FIRST_BUILD_TOOLS` (`agents.create`, `workflows.create`, written out here) is decided as
   `approval_off` and `safe_after_untrusted` true, outside content or not (owner decision A: a create
   makes only a new draft). Its `run.operation.*` event carries
   `approval: "first_build"` and `enabled_by` = `build_waiver.owner`. Every other pin is decided as
   before (the draft and request tools are already ungated, OpenAgenticFramework#571). The workspace
   setting is read first: when it waives a pin, the event says `act_without_asking`.
2. **The pending actions.** `create_pending_action` from a `run` credential whose run has
   `definition_kind = 'assistant'`, kind `assistant_change`, when the workspace setting does not answer
   it (read first, unchanged), the **first** of these that matches decides, so an action matching both
   is answered once and named once. **The operation binds the target's kind** before either rule is
   read: `publishAgent` and `startAgentTestRun` match only `confirms.target_kind = "agent"` with an
   `agt_…` id, `publishWorkflow` and `startWorkflowTestRun` only `"workflow"` with a `wf_…` id; any other
   pairing waives nothing and is created `open` (a membership test on the id alone would approve an
   agent operation naming a workflow the conversation created). The same binding applies, from this
   amendment, to the workspace setting's `targets` test of OpenAgenticFramework#572 item 2, which had
   the same id-only match:
   * `confirms.operation_id` ∈ {`startAgentTestRun`, `startWorkflowTestRun`} and `confirms.target_id` in
     `build_waiver.unpublished`: answered, `approval: "first_build"`;
   * `confirms.operation_id` ∈ {`publishAgent`, `publishWorkflow`, `startAgentTestRun`,
     `startWorkflowTestRun`}, `confirms.target_id` in `build_waiver.created` and
     `build_waiver.without_asking_at` set: answered, `approval: "build_without_asking"` (so with the
   switch on, a test run of an unpublished target is still named `first_build`: it needs no switch);
     this rule never reads published state: the person who turned the switch on chose to be asked
     about none of the conversation's own creates, published or not, so an unreadable published state
     (which M15 leaves out of `unpublished`) changes nothing here;
   * otherwise created `open` and the run waits, as before. **A first publish with the switch off is
     always this case: the one card.**

   Answered means exactly what amendment OpenAgenticFramework#572 item 2 says, with
   `answered_by_actor_id` = `build_waiver.owner`: bound first (R26), stored `approved` with
   `answered_by_kind = 'setting'` and `answered_by_actor_kind = 'user'` in the same transaction, the run
   not put in `waiting`, `run.pending_action.created` and `.approved` (with `approval` and
   `enabled_by`) written, and the approval queued as the run's next input (R14). The confirmed call
   that follows (the request tool's `.confirmed` step) has no pin of its own, so its
   `run.operation.*` events carry no `approval`: the attribution is on the action's
   `run.pending_action.approved` event, which is why `build_without_asking` appears there and not in
   the operation events.
3. **No new answer kind.** `setting` keeps meaning "answered inside this module at creation, by a rule
   the person or an admin chose", and the event's `approval` names which. So `CONSUMABLE_BY`, the
   schema check (a `setting` row is a run-created `assistant_change`), M06's and M08's own copies of
   who may approve, and the kernel fake's are unchanged by this amendment.
4. **Fails closed.** A `build_waiver` that does not validate against one strict schema (the fields of
   M15's `BuildWaiver`, `owner` a `usr_…`, every target an `agt_…` or `wf_…`, `unpublished` within
   `created`) is treated as absent: every card is raised. A definition that cannot be read refuses as
   today (`platform.unavailable`), never treated as a waiver.
5. **Read at each decision.** As for the workspace setting: the switch turned off, a target published
   meanwhile, or the owner demoted reaches the next decision; an answered action stays approved and
   bound. Not waived, as in OpenAgenticFramework#572 item 4: `form`, `workflow_approval`,
   `unknown_outcome`, any card of a non-assistant run or created by a person, and the deadline rule
   (R25).
6. **Section 7** names the six boundary tests under *A first build*.

## Amendments (2026-11-27, OpenAgenticFramework#593)

1. **An agent run's input follows M06's `input_schema`** (section 2 *Agent runs in the slice*; M06
   *Amendments (2026-11-27, OpenAgenticFramework#593)* points 2 and 3). `startRun` treats an omitted
   `input` as `{}`. For `kind="agent"`, M9 validates the input against the `input_schema` of the
   frozen version or test snapshot it is about to start, at every start, before the run row is
   inserted; a failure is `request.validation` (400) with `{field: "input", errors: [{path, reason}]}`
   (at most 20). With no `input_schema`, an empty input is admitted.
2. **Section 7** gains `test_an_agent_run_is_refused_before_insert_when_its_input_misses_the_schema`
   and `test_an_agent_run_with_no_input_schema_starts_with_no_input`, the first parametrised over
   `startRun`, `start_triggered_run`, a workflow agent node, a child start and a test run.

## Amendments (2026-11-27, OpenAgenticFramework#597)

Owner decision (the maintainer, 2026-11-27): changes the assistant makes to a target that has ever been published
ask only when they widen what it can do or reach.

1. **`CHANGE_RISK`** (section 2 *Changing a target that has been published*): this module's one
   classification, an allowlist of the elements that ask nothing, in the kernel; everything else asks.
   M06's and M08's `classify_change` apply it and keep no copy.
2. **The gate** classifies an assistant run's draft-edit call on an ever-published target through the
   target module and raises a `tool_approval` when any element is outside the allowlist, and **M06 / M08
   enforce it at the write** (review round 1: a verdict at `begin_operation` can go stale), admitting a
   risky write only with the ledger key of a person-approved gate entry; it fails
   closed; it never classifies a first-build target (OpenAgenticFramework#591); the workspace setting
   (OpenAgenticFramework#572) still waives everything. Events carry `approval: "change_risk"` and
   `elements`.
3. **The publish card's diff** is the draft against the last published version (the live one, or a
   stopped target's `last_live_version`; nothing only if never published), risky elements marked.
4. **Section 7**: six names. **Rollout:** `oaf-kernel` (`CHANGE_RISK`, `ChangeClass`, the M06/M08
   protocol method, fakes), then `oaf-box` (the draft-write tools send their ledger key), then
   `oaf-api` (`classify_change`, the write-boundary refusal, the diff, and the draft of a published
   target becoming writable, in one release, so no release admits a risky edit unasked), then
   `oaf-orchestrator` (the gate), then `oaf-ui`. Between `oaf-api` and `oaf-orchestrator` a risky edit of
   an ever-published target is refused `*.change_needs_approval` with no card to answer: safe, and short;
   the gate never ships before `classify_change` exists, so it never fails closed on every call. Review round 2: classification covers every assistant pin naming a target except M9's
   written-out unclassified list, so a new tool asks by default.

## Amendments (2026-11-27, OpenAgenticFramework#598)

M05 *Amendments (2026-11-27, OpenAgenticFramework#598)* lets the meta assistant add a catalogue API as
tools through a new request tool (M15, `apis.request_add`), and makes the web tools' results
untrusted by name. Three points touch this module; each is additive and leaves every existing
decision as it is.

1. **A new `assistant_change` target kind, `api_catalogue_entry`.** For it, `confirms` names
   `operation_id = "importApiFromCatalogue"`, the entry's slug as `target_id` and the workspace's
   catalogue settings revision as `revision`, and M9 calls **`M05.approval_view`** (not M06's or
   M08's) for `content_hash` and `change_diff`, under the creating run's credential as for the other
   two. `consume_approved_action` is unchanged: M05 passes its current hash, so an approval of one set
   of operations cannot import another. A `run` may create this kind of `assistant_change` only for
   that operation; any other operation on that target kind is `pending_action.kind_not_allowed`.
   **The request travels with the action** (oaf-kernel#296): unlike a draft, a catalogue import's
   card and hash depend on the request, not the target. So `PendingActionCreate` carries
   `catalogue_import` (`operations`, `connection_id`, `for_target_id`), required exactly when
   `confirms` names target kind `api_catalogue_entry` (and then only `importApiFromCatalogue`), and
   M9 reads the view through M05's internal operation `catalogue_approval_view` (slug and revision
   from `confirms`, that request, and `operation_id` / `confirmed_target` for M1, both required).
2. **The workspace's *Act without asking* answers it.** Amendment OpenAgenticFramework#572 item 2
   gains `importApiFromCatalogue` beside the publish and test-run operations, with one difference:
   its target is a catalogue entry, not an agent or workflow, so the `targets` condition does not
   apply and the setting answers it whenever it is on. Everything else in that item holds (bound
   first, `answered_by_kind = 'setting'`, `approval: "act_without_asking"`, used once).
   `ACT_WITHOUT_ASKING_TOOLS` gains `apis.request_add`.
3. **A build conversation's waiver answers it only when nothing private or acting is added**
   (coordinator decision on OpenAgenticFramework#602, 2026-11-27). Amendment OpenAgenticFramework#591
   item 2 gains one rule, checked after the workspace setting and before the others: an
   `importApiFromCatalogue` action whose request's `for_target_id` is in the definition's valid
   `build_waiver.unpublished` **and** whose `M05.approval_view` answered `first_build_eligible`
   (enabled entry, no connection, every operation `read` needing no connection) is answered at
   creation as that item says, `approval: "first_build"`, actor `build_waiver.owner`. Any other
   import action (a connection, a write operation, a published target, no `for_target_id`, a change
   conversation) is created `open` and waits for a person.
4. **Untrusted by name.** Rule (c) of *Untrusted input is M9's own flag* also holds for a
   `run.tool_call.completed` whose `tool_id` is in the kernel's `UNTRUSTED_RESULT_TOOLS`, judged by M9
   from that set and never from the box's flag: `web.fetch`, `http.get`, `http.request` and
   `rss.read` reach the agent's allowed hosts, which their descriptors cannot list, so "a pinned tool
   with a connection or hosts" did not cover them.
5. **Catalogue hosts in the engine spec.** M9 writes the engine spec's `allowed_hosts` as the frozen
   version's `allowed_hosts` followed by its `catalogue_hosts` (M06 and M08 amendments of the same
   date), so M10 binds both unchanged, and passes `catalogue_hosts` beside it so the box library
   knows which hosts are for imported tools only.
6. **Section 7** gains `test_engine_spec_allowed_hosts_is_the_union_with_catalogue_hosts`,
   `test_import_assistant_change_is_bound_through_m05_approval_view`,
   `test_act_without_asking_answers_an_import_whatever_the_targets`,
   `test_build_waiver_answers_only_a_first_build_eligible_import_for_an_unpublished_target`,
   `test_build_waiver_keeps_the_card_for_a_connection_backed_or_published_target_import` (negative
   control) and
   `test_web_tool_result_sets_untrusted_input_seen_by_name`.

## Amendments (2026-11-28, OpenAgenticFramework#601)

1. **An agent run's input takes its declared defaults** (amends *Amendments (2026-11-27,
   OpenAgenticFramework#593)* point 1; M06 *Amendments (2026-11-28, OpenAgenticFramework#601)*). At
   every start of a `kind="agent"` run, before validating against the `input_schema`, M9 replaces the
   input with `apply_input_defaults(input_schema, input)` (kernel). The result is validated, inserted
   as the run row's `input`, and handed to the engine. `send_input` is not filled.
2. **Section 7** gains `test_an_agent_run_input_is_filled_with_defaults_before_the_check_and_stored`,
   parametrised over `startRun`, `start_triggered_run`, a workflow agent node, a child start and a
   test run.

## Amendments (2026-11-28, OpenAgenticFramework#614)

A published workflow's "Run now" fires its trigger once through M11's `testTrigger` (M11
*Amendments (2026-11-28, OpenAgenticFramework#612, #614)*). `start_triggered_run` already reads the
bound trigger through `oaf.bound_trigger_target()`; that definer now also answers `requested_by`,
non-null only for a `test_firing` binding (the person who pressed the button). When it is non-null the
run's **`started_by` is `Actor(kind="user", id=requested_by)`** instead of the firing job's actor;
every other triggered start is unchanged. It comes from the binding, never from the request, like
the node id. Section 7 gains `test_test_firing_run_is_started_by_the_person_who_pressed_it` and
`test_real_firing_run_keeps_the_job_as_started_by`.

## Amendments (2026-11-28, OpenAgenticFramework#634)

M15 section 3 *Changing without asking* puts the per-conversation switch in `change_agent` /
`change_workflow` conversations too, as *Change and publish without asking*, and states it on
`AssistantDefinition.change_waiver` (`owner`, `target_kind`, `target_id`, `without_asking_at`), present
only while the switch is on and the owner may still publish the target. **This module decides what it
waives**, by the path of OpenAgenticFramework#572 and #591, for a run whose own row has
`definition_kind = 'assistant'` only, read at each decision.

1. **Fails closed.** A `change_waiver` that does not validate against one strict schema (the fields of
   M15's `ChangeWaiver`, `owner` a `usr_…`, `target_kind` `agent` with an `agt_…` id or `workflow` with
   a `wf_…` id, `without_asking_at` set) is treated as absent. A definition carrying both a valid
   `build_waiver` and a `change_waiver` is a definition M15 never emits: both are treated as absent and
   every card is raised. A definition that cannot be read refuses as today.
2. **The `CHANGE_RISK` gate** (section 2 *Changing a target that has been published*). When the call's
   target (item 1 of the gate) equals `change_waiver.target_id` and its kind matches the tool (an
   `agents.*` tool and `agent`, a `workflows.*` tool and `workflow`), items 1 to 3 run unchanged and
   item 4 records instead of asking, exactly as with the workspace setting on: `change_risk` is stored
   on the ledger entry with every element and value and `waived_by: setting`, no `tool_approval` is
   raised, and the call's `run.operation.*` events carry `approval: "change_risk"`, the elements, and
   `waived: "change_without_asking"` with `enabled_by` = `owner`. Because the record is the one the
   workspace setting writes, M06's and M08's write boundary admits it unchanged, and the
   `ChangeRisk` kernel type is unchanged. Any other target is decided as if there were no waiver.
3. **The pending actions** (section 2 *Pending actions*). `create_pending_action` from such a run, kind
   `assistant_change`, when the workspace setting does not answer it (read first, unchanged):
   `confirms.operation_id` ∈ {`publishAgent`, `startAgentTestRun`} with `confirms.target_kind = "agent"`,
   or ∈ {`publishWorkflow`, `startWorkflowTestRun`} with `"workflow"`, **and** `confirms.target_id` =
   `change_waiver.target_id` with the same kind: answered as amendment OpenAgenticFramework#572 item 2
   says, `answered_by_kind = 'setting'`, `answered_by_actor_id` = `change_waiver.owner`, event
   `approval: "change_without_asking"` and `enabled_by`. `importApiFromCatalogue` and every other
   operation or target are created `open` as before. No new answer kind, so `CONSUMABLE_BY`, the schema
   check and the copies of who may approve in M06, M08 and the fake are unchanged.
4. **M08's publish gate is not this module's to waive.** An answered publish action only lets the
   run make the call; M08 still applies step 10b to it (M08 *Amendments (2026-11-28,
   OpenAgenticFramework#628)* point 3), and `override_failing_tests` from a `run` credential is
   `request.validation` there. This amendment adds no path round either.
5. **Not waived,** as in OpenAgenticFramework#572 item 4: the create tools, `form`,
   `workflow_approval`, `unknown_outcome`, any card of a non-assistant run or created by a person, and
   the deadline rule (R25). Turned off, the next decision asks; an answered action stays approved and
   bound.
6. **Section 7** gains the five names under *Changing without asking*.

## Amendments (2026-11-28, OpenAgenticFramework#645)

An `agent.published` node always started its child with `{message: task, fields?}`. An agent with an
`input_schema` (*Amendments (2026-11-27, OpenAgenticFramework#593)*) refuses that input, so on the
tester's install every workflow step calling such an agent failed `request.validation` ("the child run
could not start"), and nothing a workflow could map would get past it.

1. **A published agent's item may carry structured input.** When an `agent.published` node's mapped
   item has `input` and it is a JSON object, the child's input is that object, exactly as mapped
   (`task` and `fields` are not added, and `task` is not needed). The start fills the pinned
   version's defaults and checks it with `check_agent_input`, unchanged, and the row stores the filled
   input. When the item has no `input`, the child's input is `{message: task, fields?}` as before, and
   *Amendments (2026-11-27, OpenAgenticFramework#534)* applies. When both are mapped, `input` wins.
   The mapping spells it as one field whose expression builds the object, for example
   `input = {"title": item.item.title, "source": "Hacker News"}` (mapping keys stay identifiers).
   `agent.quick` is unchanged: a quick agent has no input schema, and its item's `input` is ignored.
2. **`input` present but not an object** (null included) starts no child and is a failed item with
   code `step.agent_input_invalid`; its message names the node and says to map an object of the
   agent's input fields, and carries no item data. It joins the **Step error keys** table, as a
   platform step's key (text in the kernel catalogue):

   | key | en | es |
   |---|---|---|
   | `step.agent_input_invalid` | The agent step got an input that is not an object: map the agent's input fields into `input`. | El paso del agente recibió una entrada que no es un objeto: asigna los campos de entrada del agente a `input`. |

3. **Structured input to an agent with no input fields** is refused at the start (`request.validation`,
   `{field: "input", errors: [{path: "", reason: "this agent has no input fields"}]}`): such an agent
   acts on its message, and the object carries none. So is any input to it without a non-blank string
   `message`, which only structured input can produce on this path.
4. **A refused agent start names what to fix.** When an agent node's child start is refused
   `request.validation` on `input`, the failed item's message (code unchanged, `request.validation`)
   names the node, the **missing required fields** by path (`title`, `author.name`), and the paths of
   values that do not fit; never the validator's reason text otherwise, which quotes the item's
   values. Any other refusal keeps "the child run could not start: <code>". The frontier's
   `ChildCall` gains `refused_message: str | None` to carry it across passes.
5. No section 7 name is added: the interpreter's and the start path's own tests in oaf-orchestrator
   hold these properties, as for *Amendments (2026-11-27, OpenAgenticFramework#534)*.

## Amendments (2026-11-28, OpenAgenticFramework#629)

Follow-up to OpenAgenticFramework#627. Nothing in M9's behaviour changes; two things are written down,
because the ticket was reported against M9's ledger and the defect was in what reached it.

1. **Section 2, `begin_operation` rules** gain the bullet above: `outcome_unknown` is one state however
   the entry reached it, and an entry a **box completed** `outcome_unknown` is decided exactly as one
   the claim sweeper turned from `intended` — `reconcile`, else `await_approval` with an
   `unknown_outcome` pending action, and never `proceed` until a reconcile says the effect never
   happened or a person approves sending it again. A second bullet writes down what that person's answer
   does (approve: one `proceed` under a new claim; reject: `rejected` from then on, the entry left
   `outcome_unknown`), which the conformance suite and the implementation already held (plan gap G29)
   and this section did not say: without it a tool with no reconcile operation read as blocked for good.
   The rule was stated only for the sweeper's entries, and the engine's half (M07
   *Amendments (2026-11-28, OpenAgenticFramework#629)*) recorded such a write `failed`, so no entry
   ever arrived here to show the gap.
2. **A settled `failed` row is not a wrong row** — it is the right row for a write that is known not to
   have happened, and `proceed` for a fresh item of the same content is the right answer for a write the
   agent means to make twice. Neither rule is weakened here. What was wrong is that an unknown outcome
   was being *reported* as a failure, and no rule M9 holds can see that from the outside: the state it
   stores is the state it was told.
3. **One pending action per entry.** `begin_operation` creates the `unknown_outcome` action for a
   `(run, step, item)`, and while that action is open the same box asking again is answered
   `await_approval` carrying that same `pending_action_id`, never a second action. Nothing above said
   so, because only the sweeper's entries reached the path and they reach it once; a box that completes
   `outcome_unknown` and asks again inside the same turn reaches it directly, and a run that raised a
   fresh card per round would bury the person it is asking.
4. **Section 7** gains
   `test_ledger_a_completed_unknown_outcome_proceeds_only_after_a_reconcile_or_an_approval`.
5. **Repositories** (to the coordinator): no `oaf-orchestrator` change is expected. The work is
   `oaf-box` and `oaf-engines` (M05 and M07 amendments of this date). The conformance suite's new name
   is the test that proves M9's half was never the broken one; if it fails, the fix is here after all.

## Amendments (2026-11-28, OpenAgenticFramework#655)

Beta tester, 2026-11-28 (the investigation of OpenAgenticFramework#651). A workflow's
`output.artifact` step reserved its file and the box exited during the upload. The entry became
`outcome_unknown`; the pin has no reconcile, so `begin_operation` asked for a person, a workflow run
cannot wait for one (`engine.cannot_resume`), and the run failed. The step was safe to make again: the
effect is one file in our own store.

1. **`proceed` for the two file-output pins** (section 2 *`begin_operation` rules*, section 9). The rule
   is the bullet above. It is safe because of the key and not because of a lookup, so nothing is asked of
   M18 here and no answer can go stale: a repeat reserves the same file (M18 *Amendments (2026-11-28,
   OpenAgenticFramework#655)*), and the ledger already refuses a repeat with a different `args_digest`
   (`run_operation.intent_mismatch`), which covers the file's name, type, size and SHA-256. Every attempt
   under one key therefore writes the same bytes.
2. **The executor** passes `LedgerDecision.key` as `write_key` on `createFile`.
   `file.already_uploaded` **from `createFile`** means the key's file is stored: the executor completes
   the operation `succeeded` with the `FileRef` it would have built itself, taking the file id from
   `details.file_id`. The same code **from `uploadFileContent`** is not success: M18 answers it as soon as
   another upload has **claimed** the file, before any byte of it is stored, so it ends the call as any
   refusal does.
3. **The box rule stands** (P4S-35): a box that saw its own call's outcome unknown does not make it again
   in that call. The next attempt does, and it now gets `proceed`.
4. **Nothing else moves.** `output.webhook` and `output.message` reach somebody else's system and keep
   their tool's reconcile, or the wait for a person. An engine's own file write (M07) and the executor's
   `ItemsRef` upload carry no key.
5. **Order of work** (to the coordinator): `oaf-api`, then `oaf-box`, then `oaf-orchestrator`; a pin batch
   that takes the orchestrator's change takes the box's too. The orchestrator is last because `proceed` is
   only safe for a box that sends the key. A box started before that upgrade, whose upload was stored and
   not completed when it stopped, left a file without a key, so its repeat stores a second one: once, at
   the upgrade, with neither file lost.

## Amendments (2026-11-28, OpenAgenticFramework#667)

Beta tester, 2026-11-28: with *Build and publish without asking* on, the assistant asked for approval
to ask for a Gmail connection; the form was then approved with no connection behind it.

1. **A question is not gated by another question.** For a run whose own row has
   `definition_kind = 'assistant'`, a pin whose tool is in M9's own `QUESTION_TOOLS`
   (`connections.request_setup`, and nothing else) is decided as `approval_off` and
   `safe_after_untrusted` true, whatever `tool_settings` says and whether any switch is on. It covers
   both calls of the tool: the request, whose only effect is the `form` a person answers (and the
   waiting and the notice every pending action brings), and the status read. Its event carries no
   `approval` waiver and no `enabled_by`: no setting decided it. A tool M05 cannot describe still asks.
   This extends to nothing that uses, creates, shares or changes a connection, and the person still
   completes the connection (M15 rule 5). It supersedes "**not** `connections.request_setup`" in
   *Amendments (2026-11-27, OpenAgenticFramework#572)* item 1 as far as the call approval goes; item 4
   (the `form` itself is answered by a person only) stands.
2. **A connection form is approved only when the connection exists.** A `form` created by an assistant
   run whose `form_schema` names `x-oaf-connection-kind` is a connection form. `approvePendingAction`
   and `submitPendingActionForm` on one are refused `pending_action.form_invalid` (422, `details`
   `{connection_kind, reason: "not_connected"}`) unless **the conversation's user**, whom the run acts
   for (never the answering person, when they differ), may **use** a connection of that kind (M05
   `connection.use`, that user's permission now) that is set up: status `ok`, or for a kind that is
   not `oauth` `untested` as well (a key is stored at creation, and some kinds have no test). The form
   stays open. An `approval_link` or a `delegation` never approves one. `oaf-api`'s gateway checks this before it
   forwards the answer, because M05 and M15 (the run's user) are in its process and M9 reaches M05's
   connections only for a run's bound ones; a read it cannot make is `platform.unavailable`, never an
   answer let through. Rejecting is unchanged and always possible, and means "not connected".
   The check is of the moment of the answer, not a lock: the approval grants nothing, so a connection
   deleted or unshared just after it (or any time later) is met where a connection is used, at publish
   (`check_usable`) and in the run (`connection.use`), which decide for themselves as before.
3. **One open connection form per run and kind.** `create_pending_action` of a connection form by an
   assistant run that already has one **open** for that kind answers the open one, unchanged: no second
   row and no second event. Looked up and created in one transaction that holds the run's row lock
   (`FOR UPDATE`, taken before the lookup, the lock every answer takes first), so of two calls at the
   same moment the second finds the first's. A conversation has one live run, and a run that ends
   cancels what it left open, so this is one per conversation and kind.
4. **Section 7** gains no name: oaf-orchestrator's and oaf-api's own tests hold these.
5. **Rollout.** Items 1 and 3 (`oaf-orchestrator`) and item 2 (`oaf-api`) are independent. **Item 2
   holds from the `oaf-api` release that carries it, and not before**: until then a form can be
   approved with no connection, as today, and neither item 1 nor item 3 makes that easier. `oaf-ui`
   ships after `oaf-api`: its screen answers the form itself and relies on item 2's refusal. Between
   the two, the old screen's Approve is refused until the account is connected in the connections
   screen, and Reject always works.

## Amendments (2026-11-29, OpenAgenticFramework#664)

1. **A run asked to cancel takes no input.** `sendRunInput` answers `run.not_accepting_input` for a
   claimed run marked `cancel_requested`, under the run's row lock, as it does for one marked
   `conversation_closed` (*Amendments (2026-11-26, oaf-orchestrator#147)* item 2): its lease holder is
   ending it, and an input accepted then would never be answered. No new event and no new error.
2. **Section 7** gains no name: `oaf-orchestrator`'s own tests hold this and the run of a discarded
   assistant conversation (idle, paused, and waiting on an open action).

## Amendments (2026-11-28, OpenAgenticFramework#657)

The assistant starts or stops a published workflow's triggers through `workflows.request_triggers`
(M15), an `assistant_change` confirming `startWorkflowTriggers` or `stopWorkflowTriggers` (M08).

1. **Creation.** For those two operations `create_pending_action` sends `confirms.operation_id` and
   `confirms.request_digest` on `M08.approval_view` (`confirmed_operation_id`, `request_digest`), and
   sends neither for any other card, so an M08 on an earlier kernel still renders every other card.
   M08 answers the trigger card's diff and refuses a digest that is not its live version's
   (`pending_action.changed_since_approval`). `target_kind` must be `workflow`. **The title is M09's
   too:** the stored `subject` is `Start the triggers of published version <n>` or `Stop the triggers of
   published version <n>`, written from `confirms.operation_id` and the view's entry, and the request's
   `subject` is not used, so a request cannot label a stop as a start or name another version. Its
   `description` is kept as the words of whoever asks, shown beside the platform's title and diff, and
   binds nothing.
2. **What answers the card without a person is what waives a change-risk card, and nothing more**
   (the *triggers* row of OpenAgenticFramework#597). The existing rule is followed, not extended:
   1. the workspace setting (amendment OpenAgenticFramework#572 item 2), when `confirms.target_id` is in
      `act_without_asking.targets`: approved, event `approval: "act_without_asking"`;
   2. a change conversation's *Change and publish without asking* (amendment OpenAgenticFramework#634 item 3),
      on its own target and kind only: approved, event `approval: "change_without_asking"`;
   3. **never** a build conversation's switch or a first build (OpenAgenticFramework#591): they waive no
      change-risk card of a target that has been published (section 2 *Changing a target that has been
      published*, gate item 2), and only a published workflow has triggers to start or stop.

   Any other target or kind is created `open`. An answered card is bound and used once exactly as a person's
   approval is, at its published version, and its answering actor is as in those amendments.
3. **The gate.** `workflows.request_triggers` joins `ACT_WITHOUT_ASKING_TOOLS` and, being in M15's
   `ASSISTANT_REQUEST_TOOLS`, is exemptable: its card is the approval, so its two calls carry no
   `tool_approval`. It is in `CHANGE_RISK_UNCLASSIFIED_TOOLS` for the same reason.
4. **Section 7:** `test_workspace_setting_answers_a_triggers_card_only_on_its_targets`,
   `test_change_waiver_answers_a_triggers_card_of_its_target`,
   `test_build_waiver_never_answers_a_triggers_card`, `test_a_triggers_cards_title_is_the_platforms`,
   `test_a_triggers_card_sends_its_binding_to_the_view_and_no_other_card_does`.

## Amendments (2026-11-29, OpenAgenticFramework#671)

1. **A workflow step that names a connection works** (P4S-35, whose box half was never built). Measured
   2026-11-29 on main: the workflow box starts with no route and no package, every
   `StepAssignment.tool` is null, the gate pins only the two file outputs, and `get_run_pins` of a
   workflow run raises. So `tool.call` and `output.message` always fail `no_tool_pinned`. For a workflow
   run M9 now reads the frozen graph (a version, or a test run's snapshot) with the run's own credential:
   - **The box spec** carries the packages of the version's `tool_pins` (`get_run_pins` answers the same
     set, so M5 and M18 admit the mounts) and the route bindings of its `bound_connections`, both by the
     functions an agent box uses. No package and no bound connection makes no M05 call, so a workflow
     without them starts exactly as before.
   - **`StepAssignment`** gains `tool` (the node's own `tool_pins` entry; `output.webhook` was null
     in this slice and has its pin since *Amendments (2026-12-25, oaf-api#17)*) and `routes: list[StepRoute]`, default empty: the box routes of **the node's
     `connection_id`** and no other, names and broker addresses only (the assignment names that connection since
     *Amendments (2026-12-26, OpenAgenticFramework#31)*, and the routes are checked against it). `StepRoute {route, base_url,
     connection_id}` is M9's own model (M07's `BoxRoute` imports M9, so M9 cannot name it). A node with none gets an empty
     list: no credential-free route is given in this slice, so a web tool with no connection fails
     `tool.host_not_allowed` (it fails `no_tool_pinned` today). An imported API's or MCP server's tool
     has no package and fails `tool.not_found`, as a step of one fails today.
   - **The connection must fit the tool, at run time too.** Before a step is handed out, M9 applies M08's
     rule (M08 amendment of this date, item 3) to the pinned descriptor (`M05.describe_tool`) and the
     connection's kind (`M05.get_connection`, the run's credential): a pairing that does not fit, or a
     tool that needs a connection on a node with none, is `step.tool_error` with `details.reason =
     "connection_does_not_fit"`, the node's `on_error` applies, and no route is handed out. This covers a
     version frozen before that rule. A read M05 **refuses** (the
     connection is gone, needs attention, or may not be used) ends the step the same way, with
     `details.tool_code` the refusal; a read that is **unavailable** hands out nothing and is tried again.
   - **The box** prepares the package of a step's own pin on its first use, verified as an engine box
     verifies it (trust root, signature, identity digest), and hands that call **only** the step's
     `routes`. With a connection route, `http.get` and `http.request` take `path`, relative to the
     connection's address; a step that names a connection is given no credential-free route, so a `url`
     in its arguments fails `tool.host_not_allowed` and nothing is sent elsewhere.
   - **The gate** decides a workflow's call by its **node**: the step of the request names the node, the
     call's pin must equal that node's pin, and the node's own `approval_off` and
     `safe_after_untrusted` apply, because two nodes may use one tool with different settings. A step
     that is not this run's live activation, a pin that is another node's, or a node with no pin is
     refused, as an unpinned call is now. The two file outputs are decided as today. `still_allowed`
     reads the node's connection only.
2. **A run's start.** `route_specs` refused with `connection.not_assigned` fails the run with that code
   and its `details`, before a box exists, as a deleted connection does.
3. **During a run**, the broker's refusal (M10 amendment of this date) is a step's `step.tool_error` with
   `details.tool_code = "broker.connection_not_assigned"`, and its `on_error` applies; `StepError.details`
   gains `connection_id`, set by M9 from the node. The call is not retried automatically.
4. A long-lived box is not told of a removal and needs no telling: the next call is refused.
5. **Section 7** gains `test_workflow_step_carries_its_nodes_pin_and_only_its_connections_routes`,
   `test_workflow_box_spec_and_run_pins_name_the_same_packages`,
   `test_a_test_runs_steps_use_the_snapshots_pins_and_connections`,
   `test_a_step_whose_connection_does_not_fit_its_tool_is_given_no_route` (a version frozen before the rule),
   `test_gate_decides_a_workflow_call_by_its_own_node`,
   `test_gate_refuses_a_workflow_call_with_another_nodes_pin`,
   `test_workflow_without_tools_or_connections_starts_as_before` and
   `test_run_of_an_unassigned_target_fails_at_start_naming_the_connection`.
6. **Rollout:** `oaf-kernel` (the field, default empty), `oaf-box` (reads it; an empty list and a null
   tool behave as today), then `oaf-orchestrator`, whose
   release manifest names that box release or newer as the workflow image. `StepAssignment` refuses an unknown key, so
   **`routes` is left off the wire when it is empty**: an older box then still runs every step it can
   run today, and only a step that names a connection, which fails today as well, is one it cannot read.

## Amendments (2026-12-09, OpenAgenticFramework#33)

**Who is affected, and why now.** Every install that is upgraded. A run's box image is resolved from
the descriptor file this process loaded (section 2 *Engine descriptors*, S0-7) and its `oaf` package
digests from M05's store. Those are two sources moved by two steps, and no transaction makes process
state atomic with database state, so a run can record a pair the box refuses with `CodeMismatch`.
M05 and M07 *Amendments (2026-12-09, OpenAgenticFramework#33)* store one release generation naming both
halves. This amendment makes a run read both halves from it and from nothing else. Rulings **U6-7**
and **U6-10**.

1. **`RunPins.image_versions` gets a type** (section 2, `RunPins`). It was declared with none, and M10
   already reads it through `get_run_pins`. It becomes `image_versions: dict[str, str]`: each key is
   the box the run starts (`<engine_id>@<engine version>` for an engine box, the piece name for the
   workflow and diagnostic images), each value that image's digest as `sha256:<64 lower-case hex>`.
   Empty for a run that starts no box. Section 2's `runs` row has **no** `engine_image` column, and
   none is added: `image_versions` is the field that says which image is a run's.
2. **A run records its release generation, and its engine image and the assistant's package come from
   that one read.** `RunPins` gains `release_generation: str | None` (`sha256:<64 lower-case hex>`,
   `None` only until the run's first claim has written it). At the
   start of the run's **first claim**, before it asks M15 for an assistant's definition and before it
   records the run's pins ahead of `M10.start_box` (*Amendments (2026-11-20, oaf-orchestrator#6)* point
   2), M9 reads `M05.current_release_generation` once and writes it on the run. From then on:
   - the run's **engine image** comes from that generation's descriptors through `M07.get_engine_in`;
     no descriptor file is read for a run;
   - an **`oaf` pin with no recorded digest** (the assistant's `tool_pins`, M15 of the same date) gets
     the digest that generation lists for that package and version;
   - an **`oaf` pin a frozen object recorded with its digest**, and every pin of another publisher,
     keeps that digest, as today. A frozen version naming an `oaf` version the generation does not list
     still starts on its recorded digest; freezing it on its own generation is
     OpenAgenticFramework#34.

   The window between the image and the assistant's package closes because there is one read, not
   because a read is wrapped tighter.
   - **Why the first claim and not run creation.** A run queued before an upgrade and first claimed
     after it then takes the new generation, whose image the new release's runner admits. Recording at
     creation would give it the old image, which the runner refuses (`box.image_not_allowed`) until
     M10 admits older generations' images. Moving the read to creation is OpenAgenticFramework#34,
     together with that M10 change.
   - **A first claim that ends early** (its claimant lost after the generation is written and before
     the pins are) is finished by the next claim from the recorded generation, never from a newer
     current one. Between the two writes `get_run_pins` answers the generation with `packages` and
     `image_versions` empty.
   - **A run with no recorded generation is treated as not yet first claimed**, whatever an
     orchestrator from before this amendment did with it. Its next claim writes the current generation
     and resolves its image and its assistant pins from it, replacing pins recorded before this
     amendment. This happens only at the start of a claim, before any step of that claim runs, never
     inside a step. For a run parked across the upgrade into this release that is the one time its pins can
     change, and they change to a matching pair; today that run would start the new image with its old
     package and fail with `CodeMismatch`. New services start only after `migrate-api` has finished, so
     every claim by a new orchestrator finds the current generation recorded.
   - **A run already claimed on a generation** keeps it across an upgrade, a first claim that ended
     early included. If the new release no longer
     admits that generation's image, its next box start fails with `box.image_not_allowed` until #34.
     Today the same run starts the new image with its old package and fails with `CodeMismatch`; the
     difference is that the refusal now names the cause.
3. **Nothing that starts an engine box resolves from the file.** This covers every run that starts an
   engine box, the assistant's included, and any check that starts one to test the install, such as an
   upgrade self-check (M17 *Amendments (2026-12-09, OpenAgenticFramework#33)*). Such a check is a
   run and is resolved like any run, so it tests the image and the package a
   real run would get from the current generation, never a file-derived image beside a
   generation-derived package. The workflow and diagnostic images are not engines and are not in the
   descriptors; they keep today's source, the release's box-image pieces, and are recorded in
   `image_versions` from it. Adding them to the generation is not part of this amendment.
   - **Every assignment is recorded.** When a claim writes a run's generation, M9 emits
     `run.run.generation_assigned` (section 4) with `run_id`, `release_generation` and `reason`
     (`first_claim`, or `upgrade` for a run that had none from before this amendment), in the claim's
     transaction. An operator can list which runs crossed the upgrade and which generation each got.
4. **A claim after the pins are recorded re-resolves nothing.** It reads the recorded generation with `M05.get_release_generation`
   and the recorded pins. `platform.internal` is the answer only when the recorded generation is not
   stored. A newer current generation is **not** a reason to fail a claim: the run keeps its own. A
   generation that names no `oaf/assistant`, or a copy that lacks a tool, is M15's
   `platform.unavailable`, unchanged.
5. **No release metadata answers what a build can do.** A generation is descriptors and digests only,
   and M07's descriptor fields are unchanged (M07, same date, point 5). So a rule that has to know
   whether the engine build that wrote a ledger entry reads `ToolResult.outcome_unknown` (the stored
   `failed` rows written before *Amendments (2026-11-28, OpenAgenticFramework#629)*) cannot read it
   from the release. That rule is not designed here. Whoever designs it defines where the answer comes
   from, and it cannot be the release; a value the build itself reports when it completes the entry is
   the likely source, which would need a box change this amendment does not make.
6. **Section 4 gains** `run.run.generation_assigned`, with `run_id`, `release_generation` and `reason`.
   **Section 7 gains six names**, the last two negative controls:
   - `test_a_run_records_the_current_generation_at_its_first_claim_and_reads_both_halves_from_it`;
   - `test_a_run_starts_the_generations_image_when_the_loaded_descriptors_name_another`: the
     process's loaded descriptors give the engine version a different image than the current
     generation does, and the run starts the generation's;
   - `test_a_claim_whose_recorded_generation_is_not_stored_fails_platform_internal`;
   - `test_a_claim_of_a_run_on_an_older_generation_is_not_refused_platform_internal`, the control that
     stops the guard above being widened over every run claimed before an upgrade. It asserts only that
     the claim is not refused for being older; whether the runner still admits the image is M10's;
   - `test_a_run_without_a_generation_gets_one_at_the_next_claim_boundary_and_the_event_names_it`;
   - `test_a_frozen_pin_of_an_oaf_version_the_generation_does_not_list_still_starts_on_its_digest`, on a
     generation whose image the runner admits; the
     control that stops this amendment from changing a published agent before #34 does.
7. **What must be added.** `oaf-kernel`: the type on `RunPins.image_versions` and
   `RunPins.release_generation` (M10 imports the shared pins and does not redefine them).
   `oaf-orchestrator`: the generation at the first claim, both halves read from it through
   `M07.get_engine_in`, the claim's check, and the section 7 names with 0 skipped. No change in
   `oaf-box`, `oaf-engines`, `oaf-ui` or the broker.

## Amendments (2026-12-09, OpenAgenticFramework#34)

**Who is affected, and why now.** Every customer who upgrades an install with published agents or
queued runs. *Amendments (2026-12-09, OpenAgenticFramework#33)* point 2 records a run's generation at
its first claim, so a run queued before an upgrade and claimed after it takes the new release, and a
run of a published version takes whatever release is current. M06 and M08 now freeze a version on its
generation (their *Amendments (2026-12-09, OpenAgenticFramework#34)*), and M10 of the same date admits
the images of stored older generations, so the read can move to where the run is made. Ruling
**U6-11**.

1. **A run's generation is fixed when the run is created** (section 2 *Runs*, `start_run`). In
   `start_run`'s transaction, M9 writes `RunPins.release_generation`:
   - for a run of a **frozen version or test snapshot** (agent or workflow), the object's own
     `release_generation`, read with `M06.get_frozen` / `get_test_snapshot` or M08's. That is a read
     `start_run` adds; the object is immutable, so reading it before the transaction is as good as
     inside it, and the claim still reads the whole object as before;
   - for a **quick agent's** child run, that of the workflow version or test snapshot it came from;
   - for every **other** run (the assistant, a system task, a diagnostic run), one read of
     `M05.current_release_generation`.

   The idempotency key returns the run with the generation it was created with. From then on every
   claim reads that generation and nothing else, so a run queued before an upgrade and claimed after it
   resolves to the release it was created on. This supersedes the first-claim write of
   *Amendments (2026-12-09, OpenAgenticFramework#33)* point 2 for every run created from this
   amendment on. The rest of that point stands: the engine image from the generation through
   `M07.get_engine_in`, an `oaf` pin with no digest filled from it, the pins recorded at the first claim
   before `M10.start_box`.
2. **The first claim derives the same pins whenever it happens.** Pins are still written at the first
   claim, but every input is fixed: the generation, the frozen object's pins and engine version, and
   M15's assistant pins, which name the version the run's generation lists (M15 *Amendments
   (2026-12-09, OpenAgenticFramework#34)*). Only the workflow and diagnostic images still come from the
   claiming release (*Amendments (2026-12-09, OpenAgenticFramework#33)* point 3; M08 of this date
   point 3).
3. **A frozen `oaf` pin keeps its recorded digest.** Publish still pins tools as it does today, and
   `oaf-release-record` makes the current generation list the digests the release installed, so a
   version published on a release's own packages records pins its generation lists. A pin of a digest
   its generation does not list (a backfilled version, M06 point 2, or a package an operator installed
   by hand) keeps its recorded digest, as *Amendments (2026-12-09, OpenAgenticFramework#33)* point 2
   already says. The generation never overrides a digest a frozen object recorded.
4. **Runs from before this amendment.** A run created without a generation (by an orchestrator from
   before this amendment) gets one at its next claim boundary, exactly as *Amendments (2026-12-09,
   OpenAgenticFramework#33)* points 2 and 3 say, except that a run of a frozen object takes the
   object's generation rather than the current one. A run that already has a generation keeps it.
   These runs are the only ones that do not keep the release they were created on: nothing recorded
   it, so nothing can restore it.
5. **Every assignment is recorded.** `run.run.generation_assigned` (section 4) gains the reason
   `created`, emitted in `start_run`'s transaction; `first_claim` and `upgrade` remain only for point 4.
   It gains `source`: `frozen` when the generation came from a frozen object, a quick agent's parent
   version or snapshot included, `current` when it came from `current_release_generation`. With the event's time, the run history says which generation a
   run resolved, from what and when.
6. **A stored generation named by a run is never not found.** `start_run` answers `platform.internal`
   when the frozen object's generation is not stored (M05 *Amendments (2026-12-09,
   OpenAgenticFramework#33)* point 5). When no generation is current, M05 answers
   `release.no_current_generation` (404) and the run is written with none, resolving from the
   descriptor file as before; any other 404 is an api without the route and is read the same way.
   Any other refusal, `platform.unavailable` included, fails the start (oaf-kernel#31). A
   frozen object whose engine version its own generation does not hold is `engine.not_found` at the
   first claim, as for any engine resolution.
7. **Section 7 gains five names**, the last two negative controls:
   - `test_a_run_of_a_published_version_records_the_versions_generation_not_the_current_one`: publish on
     one generation, record a second as current, then start and claim a run. It records the first and
     starts the first generation's image;
   - `test_a_quick_agents_child_run_records_the_parent_versions_generation`;
   - `test_an_assistant_run_records_the_current_generation_at_creation`;
   - `test_a_run_queued_before_an_upgrade_and_claimed_after_resolves_its_original_generation`: on one
     generation, publish a version and create a run of it and an assistant run, record a second as current, then claim
     both. Each starts the first generation's image, and the assistant's pins name the first
     generation's `oaf/assistant` version. It fails if the generation is read at claim time;
   - `test_a_replayed_start_after_an_upgrade_returns_the_run_on_its_original_generation`: the same
     idempotency key, sent again after a second generation is current, answers the first run, still on
     the first generation, and emits no second `run.run.generation_assigned`.

   `test_a_run_records_the_current_generation_at_its_first_claim_and_reads_both_halves_from_it` (of
   *Amendments (2026-12-09, OpenAgenticFramework#33)*) is renamed
   `test_a_run_records_its_generation_at_creation_and_reads_both_halves_from_it`, and asserts the
   generation is on the run before any claim.
8. **What must be added.** `oaf-orchestrator`: the write in `start_run`, the event's new reason and
   field, and the section 7 names with 0 skipped. `oaf-kernel`: nothing beyond M06 and M08's fields.
   No change in `oaf-box`, `oaf-engines`, `oaf-ui` or the broker.

## Amendments (2026-12-10, OpenAgenticFramework#35)

1. **Which generations live runs still use** (section 2, `OrchestratorInternal`, for M05's
   collection):

   ```python
   async def generations_in_use(self) -> set[str]:
       """Every release_generation recorded on a run that is not succeeded, failed or cancelled."""
   ```

   Caller `oaf-api` (M05), service credential, installation-wide; the answer is generation digests
   only. A run that is queued, running, waiting or paused counts, because its next claim reads its
   generation (*Amendments (2026-12-09, OpenAgenticFramework#34)*). Ruling **U6-12**.
2. **Section 7 gains** `test_generations_in_use_names_a_waiting_runs_generation_and_not_a_finished_runs`.
3. **What must be added.** `oaf-orchestrator`: the operation and the section 7 name with 0 skipped.

## Amendments (2026-12-16, OpenAgenticFramework#37)

An agent node's output item named the child run's files as bare `{file_id}` entries, which are not
`FileRef`s, so a box step after the node could not read a stored answer or an artifact with
`oaf.read_file`.

1. **At a succeeded run's end** M9 looks up each file its output's `file_ids` names, with M18's internal
   `get_file` under the run's own credential, before the heartbeat stops and so while the lease and the
   credential are held. One bound (10 s) covers every file. The output gains `files`, one `FileRef` per
   file that is stored and the run's own, in order. A file M18 refuses or that is not stored is left out
   and logged, the rest keep their references, and nothing here fails the run.
2. **The agent node's item** lists every file of the child's `file_ids`, in order: its `FileRef` when the
   run end recorded one, else `{"$file": <id>}`, which `oaf.read_file` still reads.
3. The parent's box reads those files with its own run token: M18 rule 7 lets a run read the files of a
   child run it awaited (M18 *Amendments (2026-12-16, OpenAgenticFramework#37)*).
4. **A workflow run's own `file_ids`** (section 4: the files the run made) never list an awaited child's
   files, though its final items may carry them.

## Amendments (2026-12-17, oaf-kernel#50)

The runs list could not say who started a run: only `getRun` carried `Run.started_by`, so a client had
to call `getRun` once per listed row. The list also could not be narrowed to runs one actor started, or
to assistant runs, whose run `kind` is `agent`.

1. **`RunSummary` gains `started_by: Actor`** (section 2 *Models*), required: the same value `getRun`
   returns in `Run.started_by` for that run. No new visibility rule: a row is listed only when the caller
   may see the run (6.1 "who sees a run"), so the list shows no starter `getRun` would not.
2. **`RunFilter` gains two optional filters** (section 2 *Models*; section 3 `listRuns` query), both off
   by default:
   - `definition_kind`: `agent`, `workflow` or `assistant`; selects runs whose `definition.kind` is that
     value. It selects on the definition kind, not on the run `kind`, because an assistant run's run
     `kind` is `agent`. Any other value is `request.validation`.
   - `started_by`: an actor id, non-empty; selects runs whose `started_by.id` is that id. An empty value
     is `request.validation`.

   Both are applied in the query, before the page limit and the cursor, so pages stay full and stable.
3. **Additive.** A new response field and two optional query parameters; nothing is removed, renamed or
   tightened, and no error code changes. No definition display name is added: clients resolve names
   through `listAgents` and `listWorkflows`.
4. **Section 7 gains** `test_list_runs_row_started_by_is_get_runs_started_by` (every listed row's
   `started_by` equals `getRun`'s for that run, for runs started by two different actors) and
   `test_list_runs_filters_on_definition_kind_and_started_by` (an assistant run is selected by
   `definition_kind="assistant"` and not by `agent`; `started_by` selects one actor's runs; the two
   filters combine; a filtered page holds `limit` rows and its cursor resumes without gap or duplicate).
5. **What must be added.** `oaf-kernel` (oaf-kernel#51): the fields and the fake's filters.
   `oaf-orchestrator`: `started_by` in `listRuns` rows, both filters in the query, and the two section 7
   names with 0 skipped. `oaf-api`: the two optional query parameters on the forwarded `listRuns` and a
   regenerated OpenAPI document.
## Amendments (2026-12-17, oaf-kernel#52)

A failed code step said only `step.code_error`, so a person could not tell which exception their code
raised without its message or traceback, which must not travel.

1. **`StepError.details.exception_type`** on a `step.code_error`: the exception class name only, at most
   128 characters matching `^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$`, omitted otherwise and for
   every other code (section 2 *Code error details*). A producer sends it only for a built-in or
   verified standard-library class, and reports any other class by its first verified base. Additive and
   optional; no operation, event or error code changes.
2. **What must be added.** `oaf-box`: send it on a code step's failure under that producer rule.
   `oaf-api` and `oaf-ui`: read it from `run.step.failed`'s `error.details` with the same check.

## Amendments (2026-12-19, OpenAgenticFramework#55)

**Who is affected, and why now.** Anyone whose agent opens sites it finds on a page. Today it is refused
with nobody asked, and the run still says `succeeded`. Design: glue#55's web access design (17 Dec).

1. **The workspace's web access mode.** `WebAccessMode = any_public | ask | listed_only | none`, held
   in `WebAccessSettings(mode)`. A workspace with no value reads `listed_only`, today's behaviour; a
   new workspace is created with `ask`. It is its own setting, not a `RunSettings` field, so a client
   that does not know it can never change it. `RunSettingsApi` gains `get_web_access(ctx)` (session
   or API key, like `get_run_settings`) and `update_web_access(ctx, settings)`, which takes a
   `session` only and refuses anyone below admin (`auth.forbidden`): which sites agents may reach is
   decided by a person. A run's mode is read once, at `start_run`, and kept for the run.
   Only agent and workflow runs read it; any other run is `listed_only`.
2. **Pending action kind `host_access`.** Created only by `ask_host` (point 3), never by
   `create_pending_action` (`pending_action.kind_not_allowed`). Its subject names the agent or
   workflow and the host and nothing else: no path, no page text. It says the agent found the site itself.
   `deadline_outcome` is `reject`; the deadline is 10 minutes or the run's remaining time less one
   minute, whichever is sooner, and never before now (`host_access_deadline`).
   A card born at its deadline (a run with under a minute left) is denied at once. An answer to a
   card past its deadline is `pending_action.expired`, and the card resolves as its deadline says.
   The card does not change the run's status: its box stays up and asks again, so the run keeps its
   claim, its credential and its time limit while the card is open.
3. **`BoxReports.ask_host(ctx, run_id, fencing, host) -> AskHostResponse(answer, action_id)`**,
   `answer` one of `pending`, `allowed`, `denied`. Caller `runner`, kind `run`, like
   `report_box_state`. One card per (run, host): asking again returns the same card's state. A host
   the run's mode does not ask about (any mode but `ask`) is `denied` with no card. An
   answered card stays the answer for the rest of the run, so a broker that restarts and asks again is
   answered at once. Never deduplicated: every poll for one host carries the same logical key, and
   a stored `pending` replayed to a later poll would hide the answer. Errors: `run.not_found`, `run.ended`, `run_operation.stale_fencing`,
   `auth.forbidden`.
4. **`BoxReports.report_host_refused(ctx, run_id, fencing, host) -> None`**, same caller, kind and
   errors: the broker refused a `free.<host>` it could not bind.
5. **`Run.refused_hosts` and `Run.denied_hosts`**: the hosts reported refused, and the hosts whose card
   was denied or ran out. Each at most 64 (`MAX_RECORDED_HOSTS`), in the order first seen, each host
   once; later ones are dropped. Both default to empty and are left out of a dump when empty, as `host_scope` is when unset, so a
   reader on an older kernel still reads them. The run's status is not changed by them.
6. **Answering a `host_access` card.** `PendingActionAnswer.host_scope`: `once` or `always`, only when
   approving a `host_access`; approving with none means `once`. Set on any other kind, on a reject, or
   `always` on a card that is not an agent run's, it is `pending_action.host_scope_invalid` (422).
   `always` from anything but a session is `auth.forbidden`, refused before an approval link is
   spent. `always` first adds the grant through M06
   `add_host_grant` with the answering person's session; if M06 refuses, the answer fails and the card
   stays open.
7. **Host values** in these requests follow M06's `allowed_hosts` rule (a plain lowercase DNS name):
   anything else is `request.validation`, and no card is made.
8. **What must be added.** `oaf-kernel`: the models, the operations, the code and the fake.
   `oaf-orchestrator`: the setting, the operations, the card and its deadline. Nothing else in this
   contract changes on this date.
9. **Section 3 rows** for the setting (added 2026-12-19). oaf-api's gateway forwards
   `/v1/settings/web-access` to `oaf-orchestrator` as it does `/v1/settings/runs`. `mode` has no
   default in the request: a client that sends no mode is refused, never moved to one.
   `approvePendingAction`'s body becomes `{comment?, host_scope?}` (point 6); `rejectPendingAction`'s
   stays `{comment?}`.

   | Method | Path | operationId | Request | Response | Errors | Kinds |
   |---|---|---|---|---|---|---|
   | GET | `/v1/settings/web-access` | `getWebAccess` | — | `WebAccessSettings` | — | session, api_key |
   | PUT | `/v1/settings/web-access` | `updateWebAccess` | `WebAccessSettings` | `WebAccessSettings` | `auth.forbidden` (below admin), `request.validation` | session |
10. **A run that gave up after a refused site** (added 2026-12-20, OpenAgenticFramework#180). When a
    run ends `failed` with `engine.gave_up` and a site was refused during it, its `status_reason` and
    its `run.run.failed` reason are `tool.host_not_allowed` in place of `engine.gave_up`. A site was
    refused when a `run.tool_call.completed` of the run carries the error `tool.host_not_allowed`,
    or `refused_hosts` or `denied_hosts` is not empty. Any other end, and any other engine code,
    keeps its own reason. The run's status does not change. `oaf-orchestrator` only.
11. **A missing mode reads `ask`** (added 2026-12-21, OpenAgenticFramework#176). M9 never hears that
    a workspace was created, so it cannot write `ask` at creation as point 1 says. In its place, a
    workspace with no value reads `ask`, and migration `0004g` gave every workspace M9 already knew
    (a row in any of its own tenant tables) an explicit `listed_only`, so none of them changed mode.
    A workspace with no row anywhere in M9 has never run anything and reads `ask` like a new one. A
    run frozen with no mode, from before this point, still means `listed_only`. `oaf-orchestrator`
    only.

## Amendments (2026-12-23, oaf-orchestrator#9)

An agent node whose `keep_source` setting is `true` (M08 *Amendments (2026-12-23,
oaf-orchestrator#9)*) says which item each answer came from.

1. **The output item** is `{answer, data, files, run, source}`. `source` is the item as the incoming
   edge delivered it, **before** that edge's mapping; with no mapping it is the item the node was
   given. With the setting off or absent the item is exactly `{answer, data, files, run}`, as before.
2. **Each answer carries its own item**, by input index: when earlier items failed their mapping, their
   settings or their start, or children ended out of order, and when several edges deliver to the node.
3. **The child never sees it.** The child run's input is the mapped item, unchanged, and the node's
   `run.step.started` input stays the mapped items.
4. **An error item is unchanged**: `{error}` with its `item_index`, and no `source`.
5. **Size.** `source` counts toward the item-reference threshold like the rest of the output, so a node
   that keeps large items can end `step.output_too_large`. That is found once every child has ended, and
   fails the run whatever the node's `on_error` says, as today. Nothing is cut to fit.
6. **The frontier** keeps the delivered items only for an agent node with the setting on. A frontier
   stored by an earlier version has none; such a step completes without `source` rather than failing.
7. **Section 7** (held by oaf-orchestrator's tests):
   `test_agent_item_carries_its_source_when_kept`,
   `test_agent_item_has_no_source_by_default`,
   `test_source_is_the_item_before_the_edge_mapping`,
   `test_source_stays_with_its_answer_when_another_item_failed`,
   `test_source_over_several_edges_is_each_edges_own_item`,
   `test_child_input_never_holds_the_source`, and
   `test_kept_sources_over_the_threshold_fail_output_too_large`.
8. **What must be added** for this part: `oaf-orchestrator` only. M08's amendment lists the rest.

## Amendments (2026-12-25, OpenAgenticFramework#27)

A `tool_approval` shows the person who answers it the exact call it gates.

1. **`PendingAction.proposed_call: ApprovalCall | None`**, with
   `ApprovalCall(tool_id: str, schema_version: int ≥ 1, arguments: str, args_digest: str,
   masked: bool = false)`. Only a `tool_approval` has one. It is left out of the JSON when null, because
   the type forbids unknown fields.
2. **`arguments` is text**: the canonical JSON whose SHA-256 is `args_digest`, the digest the approval is
   bound to. It is not an object, because a client that reads JSON numbers as doubles would show a long
   id with other digits. A stored call that does not hash to the entry's digest, or names another
   schema version than its pin, is not shown.
3. **It is read from the ledger entry** whose `gate_action_id` is this action, while that entry is
   `intended` and the approval is unused. Nothing new is stored. Once the call proceeds, it is gone.
4. **Who is sent it**: a `session`, an `api_key` or a `delegation`, from `getPendingAction` and from the
   answer to an approve or reject. The first two already read the same arguments in the run's events
   under the same tenant wall. **Who is not**: an `approval_link`, which reads no event; a `run`, which
   has `getOperation`; and every row of `listPendingActions`. No `run.*` event, notification, email,
   alert or audit row carries it.
5. **A summary-only run** stores no call, so it shows none. Neither does an engine that sent none.
6. **Masking.** A platform credential (an `oaf` prefix, the tenant, 64 hex digits) in the arguments is
   replaced by `[secret]` and `masked` is true. Nothing else is hidden: the approver reads what will be
   sent. A value with no shape of its own, such as a broker token, cannot be recognised here.
7. **Clients** show `arguments` as plain text, never as Markdown, HTML or a link, and say when a value is
   cut or when no call is shown.
8. **Rollout.** Any order is safe. The services that parse a `PendingAction` read it under a `run` or in
   a list, and neither carries the field.
9. **Section 7** adds the two names listed there beside
   `test_rejected_tool_approval_returns_rejected_decision`.
10. **What must be added**: `oaf-kernel` (the types and the suite), `oaf-orchestrator` (the read),
    `oaf-api` (the pin and the published document) and `oaf-ui` (the cards).

## Amendments (2026-12-25, oaf-api#17)

1. **`output.webhook` has a pin.** `StepAssignment.tool` is the node's own `tool_pins` entry, as for
   `tool.call`, and `routes` are those of its `connection_id` and no other. A version published before
   this date has no pin for it: `tool` stays null and the step fails `no_tool_pinned`.
2. **Approval** reads `approval_off` and `safe_after_untrusted` from the node, as for `tool.call`.
3. M08 *Amendments (2026-12-25, oaf-api#17)* has the settings and what each repository adds.

## Amendments (2026-12-26, OpenAgenticFramework#31)

A step's routes are those of its node's connection and no other. Until now the assignment did not say which
connection that is, so its reader could check only that the routes agreed with each other.

1. **`StepAssignment.connection_id: str | None`** is the connection the node's own settings name, null when
   it names none. It is required: every assignment states it, null included, and one without the key is
   refused. M9 reads it from the node of the published workflow, **never from the routes**, which would then
   always agree with it.
2. **The check is made three times.** The kernel type refuses an assignment with a route of any other
   connection, also when all its routes agree with each other. So M9 cannot hand such a step out, and a box
   cannot read one. The box then compares each route's connection and name with `connection_id` again before
   it uses any, and fails the step `step.tool_error` with `details.tool_code =
   "broker.destination_not_bound"` before anything runs.
3. **A step may name a connection and carry no route**: its node has no pin (a webhook step published
   before *Amendments (2026-12-25, oaf-api#17)*), or the connection has no broker route. It reaches no address.
4. **An upgrade under an open run.** Each side refuses a key it does not know, and a box outlives the
   orchestrator that started it by up to its lease. So the box says what it reads:
   - A box that reads the field sends **`Step-Connection: named`** with `getStepWork`. Without the header M9
     answers the same step without `connection_id`, and logs that it did. That step was still checked when
     M9 built it. The name does not start with `OAF-`, because the relay drops those headers.
   - A box that sent the header and gets a step without `connection_id` is talking to an orchestrator from
     before the field. It does not run the step. It asks again with the same key, as after a lost answer,
     and gives up as it does when M9 cannot be reached.
   - An assignment the run's frontier kept before the upgrade has no `connection_id`. When M9 answers it
     again it reads the connection from the run's own node and checks the kept routes against it.
5. **When it can go.** The answer without the field can be removed once no supported upgrade starts from
   v2026.12.42 or earlier.
6. **Rollout.** `oaf-kernel`, then `oaf-box` and `oaf-orchestrator` in one release, with the workflow image
   from that `oaf-box`. No other service reads a `StepAssignment`.
7. **Section 7**: `test_workflow_step_carries_its_nodes_pin_and_only_its_connections_routes` also asserts
   the `connection_id` of each step.

## Remote-runner amendments (2027-01-01, glue#42)

Written by [glue#42](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/42): the
three remote-runner items *Phase 6 amendments (2026-11-13, P6)* above left owed. README entry C107;
M10 carries the other half (*Remote-runner amendments* there). No definer and no new error code.

1. **`waiting_for_runner`** (sections 1, 2 and 4). A run whose remote job no live runner matches goes
   to `waiting`, with `status_reason` `waiting_for_runner` and a `waits` row of kind **`runner`**. It is
   a wait, not a failure and not a queue fault, and it is the one wait kind with **no wake time**: it
   ends when a runner polls and takes the job, which is not a moment M9 can name in advance. M9 writes
   `run.run.waiting{wait_kind: runner}` as it does for every other kind, and `run.run.resumed` when the
   job is taken.

   **The wait ends when a runner takes the job; the run's own `max_run_time` is the only *limit* on
   how long it may go unanswered.** There is deliberately no separate "no runner" timeout: a default nobody set would cancel the overnight runs a self-hosted
   runner exists to serve, and a run that cannot wait says so with the limit it already has.

   **A waiting run holds no box and no credential**, as every unclaimed run does, so nothing is revoked
   and nothing is swept while it waits. `generations_in_use` counts it, as it counts any run that is
   queued, running, waiting or paused: its next claim will read its pinned generation.

2. **`runner_id?` on `run.run.started`** (section 4). Present when the box is on a remote runner, absent
   for a local one. Events carry the run id already (6.10), so one trace covers several machines; this
   field is what says **which** machine, which is the first question asked of a run that behaved
   differently on one runner than on another.

3. **`runner_offline` on `run.box.lost`** (section 4). The reason M9 records when a remote runner stopped
   answering and its leases expired (ADR 0017 point 8), beside the reasons a local backend gives. The
   run returns to `waiting_for_runner` for the next poll, and whether it is resumed or failed is decided
   by the **run's** attempt count under ADR 0013's lease rules — not the job's. A job that has bounced
   between two offline runners has not spent an attempt the run itself did not spend.
