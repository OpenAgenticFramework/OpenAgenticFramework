# M06 — Agents (full contract)

| | |
|---|---|
| Module | M06 Agents (`area:agents`) |
| Repositories (design 8.5) | `oaf-kernel` (this contract, the frozen-definition schema, the shared test format and the shared edit-lock rule, the fake); `oaf-api` (drafts, versions, knowledge, memory, tests); `oaf-ui` (the agent profile screens, on M16) |
| Owning phase | 3 |
| Design | 6.6; 6.14 (edit lock); 6.8 (tests, shared with M08); 6.10 (runner labels, allowed hosts, summary-only runs: stored here) |
| ADRs implemented | 0005 (knowledge sets, chunks, search, small/large at publish), 0001 rule 2 (memory stored in the neutral message format), 0008 point 3 (edit-lock viewer polls with a conditional GET), 0017 point 12 (publish refuses an "enters the box" connection on remote-runner labels), 0002 rule 7 (tool pins) |
| Rulings that bind this module | R6, R10, R12, R13, R14, R17, R18, R19, R20, R22, R25, R26, R32, R33, R38 — the 15 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

| Operation | Why |
|---|---|
| `M01.authorize` | every permission check; team sharing; thread visibility |
| `M01.register_resource`, `M01.forget_resource` | agents are shareable things (creator, team shares) |
| `M13.record_audit` | every change, including approval-off, "safe after untrusted input" and test overrides |
| `M04.get_model` | capabilities and context window of the pinned and fallback models (6.4; ADR 0005 rule 1) |
| `M04.get_defaults` | default model for new agents; the tenant fallback order; the tenant's embedding model (ADR 0005 rule 4) |
| `M05.find_tools`, `M05.describe_tool`, `M05.pin_tools`, `M05.newer_versions` | the agent's tools, pinned at publish |
| `M05.check_usable`, `M05.check_bindable_on_runner` | publishing binds connections (6.1); ADR 0017 point 12 |
| `M07.list_engines`, `M07.validate_settings` | which settings the chosen engine supports (6.6) |
| `M09.start_run` | test runs and test-suite runs of a frozen **test snapshot** (`DefinitionRef(kind="agent", test_snapshot_id=…)`), knowledge ingestion as a system run (`DefinitionRef(kind="system", system_task="knowledge_ingestion")`, ADR 0005 rule 7) |
| `M09.consume_approved_action` | a `run (on-behalf-of)` credential (the meta assistant) may publish or start a test run only with an approved `assistant_change` pending action for exactly that call, at the draft revision and content hash the person approved (6.7; rulings R12, R14, R20, R26) |
| `m09_orchestrator.read_run_events(bigint, int)`, `m09_orchestrator.enqueue_event_job(uuid, text)` (M9's own definers) | the consumer of `run.run.*` events reads ids through M9's reader and enqueues one tenant job per event through M9's definer, keyed on M9's `run_events` row (event-consumer rule, rulings R33, R38, `contracts/README.md`) |
| `M09.get_run` | test outcomes; pinned-run checks for "test from run" |
| `M09.cancel_runs_of` | "stop" with cancel of running runs (6.6) |
| `M11.set_triggers_enabled_for` | publish turns the agent's triggers on, stop turns them off (M11 owns the call) |
| `M18.get_file` / `M18.open_file` / `M18.delete_owner_files` | knowledge files, avatar (owner kind `agent`) |

Called by others (owner side written here): M07 (memory, notes, knowledge search), M08 (pins, frozen definitions, references), M09 (frozen definitions and test snapshots, thread resolution, ingestion results), M11 (is this agent published), M14 (import, export, template-owned digests), M15 (through the public API only, with its `run (on-behalf-of)` credential, ruling R20).

---

## 1. Owns

Schema `m06_agents`. All tables are tenant tables under ADR 0014's RLS; tables whose rows can be template-owned carry a nullable `installation_id` (ADR 0014, installation-scoped delegation).

**Tables whose pinned policy admits the `job` credential** (ruling of 2026-10-29, extending ADR 0006 A2; listed for Task 12): `agents` and `agent_versions` (read only: `current_published` under a trigger firing's job), `agent_test_results` and `knowledge_sets` (written by the `run.run.*` event job: test outcomes, an ingestion run that ended without completing its set), `outbox` (that job's events). No other M06 table admits `job`.

| Table | Holds |
|---|---|
| `agents` (+`installation_id`) | the draft: configuration (name, specialisation, role, purpose, avatar file id, prompt, background knowledge, guidelines, input/output examples); AI & Tools (model, reasoning strategy, creativity, max tokens, fallback list or `use_tenant`, engine and engine settings, tools with per-tool configuration, `approval_off` and `safe_after_untrusted` per tool, agents used as tools); limits (max steps, max run time, max spend); memory settings (conversation on/off, notes on/off, notes scope `agent`/`thread`); input schema (amended 2026-11-27, OpenAgenticFramework#593); output schema; runner labels; allowed hosts; `summary_only`; state (`draft`, `published`); current version (the live one, null when draft or stopped); `last_live_version` (the version live before a stop, kept by the stop, moved by every publish and roll back; backfilled with the agent's highest-numbered version, which is exact for every row from before this amendment because no roll back existed then; amended 2026-11-27, OpenAgenticFramework#597); `first_published_at` (set by the first publish, never cleared, so a stopped agent keeps it; amended 2026-11-27, OpenAgenticFramework#597); draft revision (the ETag); creator, team; template-owned digest |
| `agent_versions` (+`installation_id`) | immutable frozen definitions (section 2, `FrozenAgent`); never edited; deleted only when nothing that can run references them; each with the `content_hash` of the draft it was frozen from (amended 2026-11-27, OpenAgenticFramework#597) |
| `agent_test_snapshots` | immutable `FrozenAgent`s of a **draft** taken at test start (draft revision, pins resolved once); what a test run executes and resumes on, so a durable resume never sees a later draft. Kept while a test run that names it is retained (see Open questions) |
| `version_references` | who references which agent version: `(referrer_kind, referrer_id, referrer_version) → agent_version_id` — the deletion-blocking row lives in the module whose row must not disappear (rules.md 13) |
| `edit_locks` | one row per locked draft: holder user, acquired at, last renewed (kernel lock rule) |
| `knowledge_sources` | the draft's sources: typed text, M18 file id, URL; per-source token count and status |
| `knowledge_sets` | immutable sets (ADR 0005 rule 2): mode (`prompt`/`indexed`), token count, embedding model and dimension or none, status (`building`, `ready`, `failed`) |
| `knowledge_chunks` | ADR 0005 rule 2: `knowledge_set_id`, `source_id`, `chunk_no`, `text`, `tsv`, `embedding` (`halfvec`), `embedding_model` |
| `threads` | agent + thread key; kind (`ui`, `api`); owner user or creating API key. In slices 3 and 4, the columns in *Threads in slices 3 and 4* (section 2; amended 2026-11-12, S30-1) |
| `thread_messages` | conversation memory in the ADR 0001 neutral format, **including tool calls and their results** and opaque provider parts with their provider/model tag (6.6). In slices 3 and 4, user and assistant text only (section 2; amended 2026-11-12, S30-1) |
| `notes` | agent id, thread id or none, text, the run that saved it |
| `agent_tests` | saved input plus assertions (kernel shared test format) |
| `outbox` | this module's events, written in the transaction of the change (ruling R10) |
| `agent_test_results` | per test run: test id, agent draft revision or version, run id, pass/fail, assertion details |

**Ids at the boundary** (rules.md 7): `agt_…` (agent), `kset_…` (knowledge set), `ksrc_…` (knowledge source), `thr_…` (thread), `msg_…` (message), `note_…` (note), `atst_…` (agent test), `atr_…` (agent test result). Versions are integers under an agent (`AgentVersionRef`).

## 2. Internal interface

```python
AgentVersionRef = TypedDict  # {"agent_id": str, "version": int}

class AgentDefinitions(Protocol):
    async def get_frozen(self, ctx: TenantContext, ref: AgentVersionRef) -> FrozenAgent:
        """The frozen definition of agent X version N: everything a run needs, all references pinned."""
    async def approval_view(self, ctx: TenantContext, agent_id: str, revision: str) -> ApprovalView:
        """Fix round 2, ruling R26: for M09 at the creation of an assistant_change. Refuses
        (agent.stale_draft) unless `revision` is the current draft revision; returns the draft's
        `content_hash` (over the whole draft, so any later write changes it) and a diff against the
        current published version rendered by this module, never by the caller."""
    async def freeze_draft_for_test(self, ctx: TenantContext, agent_id: str) -> str:
        """Freeze the current draft into an immutable test snapshot (pins resolved now); returns its id.
        Called by this module before it starts a test run through M09.start_run (6.6)."""
    async def get_test_snapshot(self, ctx: TenantContext, snapshot_id: str) -> FrozenAgent:
        """The frozen draft a test run executes; the same on every claim and resume of that run."""
    async def current_published(self, ctx: TenantContext, agent_id: str) -> AgentVersionRef:
        """The live version for entry points; raises agent.not_published when draft or stopped."""
    async def add_references(self, ctx: TenantContext, referrer: Referrer, refs: list[AgentVersionRef]) -> None:
        """Record that a published workflow/agent/template version pins these agent versions."""
    async def release_references(self, ctx: TenantContext, referrer: Referrer) -> None:
        """Drop a referrer's pins once it can no longer run (its own version deleted)."""
    async def classify_change(self, ctx: TenantContext, agent_id: str, operation_id: str, body: dict) -> ChangeClass:
        """Amended 2026-11-27, OpenAgenticFramework#597: which elements a proposed draft write would change
        against the current draft, each classified by M09's `CHANGE_RISK`, and whether the agent has
        ever been published. Writes nothing."""
    async def newer_versions(self, ctx: TenantContext, refs: list[AgentVersionRef]) -> list[NewerAgent]:
        """'A newer version of agent X exists' for each pinned ref (6.6)."""
    async def count_versions_using_provider(self, ctx: TenantContext, provider_id: str) -> int:
        """M04's `provider.in_use`: published versions whose model or fallback list names this provider."""
    async def export_for_tenant(self, ctx: TenantContext) -> AsyncIterator[AgentDefinitionDoc]:
        """M02's owner export (6.2): every agent and its versions as secret-free definition documents."""
    async def check_upgrade_compatibility(self, target: PlatformRelease) -> list[CompatibilityProblem]:
        """M17's pre-upgrade check (6.15): every published version against the new release's tools,
        engines and node kinds; installation maintenance, no tenant credential (ruling R6)."""

class AgentTemplates(Protocol):  # for M14; draft until phase 5
    async def import_definition(self, ctx: TenantContext, doc: AgentDefinitionDoc, installation_id: str) -> str:
        """Create a template-owned agent in an installation; returns agent id."""
    async def replace_template_owned(self, ctx: TenantContext, agent_id: str, doc: AgentDefinitionDoc, expected_digest: str) -> None:
        """Replace a template-owned agent; raises agent.template_conflict if a buyer edited it."""
    async def template_owned_digest(self, ctx: TenantContext, agent_id: str) -> str | None:
        """Digest of the agent's template-owned parts, or None if a buyer edit made it the tenant's own (ADR 0018)."""
    async def export_definition(self, ctx: TenantContext, ref: AgentVersionRef) -> AgentDefinitionDoc:
        """A secret-free definition document for a bundle or a Git export (6.12)."""

class Memory(Protocol):
    async def open_thread(self, ctx: TenantContext, agent_id: str, thread_key: str | None) -> str | None:
        """Thread for a run: the caller-named key (API/MCP) or the UI thread; None when memory is off (6.6)."""
    async def load_conversation(self, ctx: TenantContext, thread_id: str) -> list[Message]:
        """History in the neutral format, tool calls and results included."""
    async def append_messages(self, ctx: TenantContext, thread_id: str, run_id: str, messages: list[Message]) -> None:
        """Append a run's turns, tool work included (6.6)."""
    async def list_notes(self, ctx: TenantContext, agent_id: str, thread_id: str | None) -> list[Note]:
        """Agent-wide notes, or per-thread when the agent says so."""
    async def save_note(self, ctx: TenantContext, agent_id: str, thread_id: str | None, text: str) -> Note:
        """A fact the agent chose to save."""

class Knowledge(Protocol):
    async def search(self, ctx: TenantContext, knowledge_set_id: str, query: str,
                     query_vector: list[float] | None, top_k: int, token_budget: int) -> SearchResult:
        """ADR 0005 rules 3-6: full text always, vector when the set has embeddings, fused by RRF;
        SearchResult.text_only is true when vectors were not used, with the reason."""
    async def write_chunks(self, ctx: TenantContext, knowledge_set_id: str, chunks: list[ChunkIn]) -> None:
        """Ingestion (a system run) writes chunks; refused once the set is ready (immutable)."""
    async def complete_set(self, ctx: TenantContext, knowledge_set_id: str, outcome: IngestionOutcome) -> None:
        """Ingestion reports token counts, embedding model and dimension, or failure."""
```

`ApprovalView` (R26): `content_hash` and a rendered `diff` (field-level before and after against the
published version, platform text only). `FrozenAgent` holds: the configuration and examples; model, reasoning strategy, creativity, max tokens and the resolved fallback list, and the provider ids they name (M09 records them as `RunScope.providers`, ruling R22)

**Run limits on the agent** (amended 2026-11-13, P3S-10, plan Gaps 4 and 29). The profile carries
`max_steps` (default **50**), `max_run_time` (default **15 min** for a one-shot agent and **24 h** for a
long-lived one), `max_spend` (**no default**, so a tenant that never set a budget is never refused for
spend) and `idle_pause_s` (default **10 min**, M10's). They are frozen with the rest of the definition.
**In the frozen definition** (amended 2026-11-18, oaf-kernel#175): `AgentLimits.idle_pause_s: int >= 1`
always has a value, 600 when the agent sets none (a pause is a period, not a cap, so "none of the agent's
own" means the default) and also for a version frozen before the field existed; and `FrozenAgent.long_lived:
bool` (default false) is design 6.6's per-agent one-shot or long-lived choice. **Both are written only
when they differ from the default** (oaf-kernel#178 review round 2), so a dependent pinned to a kernel
from before them, whose models forbid extra fields, still reads every one-shot definition with the
default pause. M9 reads both at `startRun`:
a long-lived agent's run is a `long_lived` run, and `idle_pause_s` becomes `BoxSpec.idle_pause_s`. The
kernel's `default_limits(long_lived=)` gives the defaults above for a new agent: 50 steps, 15 minutes or
24 hours, no spend limit, 600 s.
These are per-agent values **under** the installation's run-time default (3,600 s) and maximum (7 days)
from phase 2: both levels stand, and the agent's value wins for an agent. A runaway loop is stopped by
steps and by time.; engine id, engine version and settings; pinned tools (`M05` `PinnedTool`s) with per-tool `approval_off` and `safe_after_untrusted`; pinned child agents (`AgentVersionRef`s); knowledge set id and mode; memory settings; input schema (amended 2026-11-27, OpenAgenticFramework#593); output schema; limits; runner labels; allowed hosts; bound connection ids; `summary_only`; `long_lived` (amended 2026-11-18, oaf-kernel#175); the version's `installation_id` if template-owned.

**The input of an agent run** (amended 2026-11-08, S0-2): `input.message: str` is the user turn; every
other key of the input is rendered as one JSON block in the same turn, after the message. M9 refuses at
`startRun`, with `request.validation`, an input with no `message` and no other key, or one whose
`message` is not a string (M09 *Agent runs in the slice*). **Amended 2026-11-27
(OpenAgenticFramework#593):** an agent may declare its input with an `input_schema`, and an agent with
none may be run with no input at all; *Amendments (2026-11-27, OpenAgenticFramework#593)* below
replaces the empty-input refusal for agent runs.

| Operation | Callers | Credential kinds |
|---|---|---|
| `get_frozen` | `oaf-orchestrator` (M09), `oaf-api` (M08, M14) | run, session, api_key, delegation |
| `freeze_draft_for_test` | `oaf-api` (this module, behind `startAgentTestRun` and `runAgentTests`) | session, api_key, run (on-behalf-of) |
| `approval_view` | `oaf-orchestrator` (M09, inside `createPendingAction`; R26) | run (on-behalf-of), session, api_key |
| `get_test_snapshot` | `oaf-orchestrator` (M09, at every claim of a test run) | run (its own test run's snapshot only), run (on-behalf-of: the assistant's run credential may read its own test snapshot, of an agent its user may test, to start that test run; amended 2026-11-25, oaf-api#582), session, api_key (only with read access to the agent; amended 2026-11-18, oaf-kernel#169) |
| `current_published` | `oaf-triggers` (M11), `oaf-orchestrator`, `oaf-api` (M08) | run, session, api_key, delegation, job (a trigger firing is a job, ruling R6) |
| the `run.run.*` event job (section 4) | M06's event-job worker in `oaf-api` | job (one per event, `m09_orchestrator.enqueue_event_job`) |
| `count_versions_using_provider` | `oaf-api` (M04) | session, api_key |
| `export_for_tenant` | `oaf-api` (M02) | session (owner) |
| `check_upgrade_compatibility` | M17's `upgrade-check` command | none (maintenance role in the dry-run database, ruling R6) |
| `add_references`, `release_references` | `oaf-api` (M08, M14; this module for agent → agent) | session, api_key, delegation |
| `newer_versions` | `oaf-api` (M08) | session, api_key, delegation |
| `classify_change` (amended 2026-11-27, OpenAgenticFramework#597) | `oaf-orchestrator` (M9's gate) | run (the assistant's own run, for an agent its on-behalf-of user can read; `agent.not_found` otherwise) |
| `AgentTemplates.*` | `oaf-api` (M14) | session, api_key, delegation |
| `open_thread` | `oaf-orchestrator` (M09, at run start) | run |
| `open_thread`, `load_conversation`, `append_turns` in slices 3 and 4 (*Threads in slices 3 and 4*; amended 2026-11-12, S30-1) | `oaf-orchestrator` (M09) only | session, api_key (the run's starter, forwarded at `startRun`); `append_turns` also run (its own thread and run only) |
| `Memory.*` other, `Knowledge.*` | `oaf-api` (behind the public endpoints below, called from boxes) | run — its own thread and its own agent's knowledge set (ruling R13) — and session for search from the profile's test panel |

**The internal declaration of `get_test_snapshot`** (ADR 0020 point 2; amended 2026-11-18,
oaf-kernel#173). `AgentsInternalV1.get_test_snapshot` in `oaf_kernel.contracts.m06_agents`:
`GetTestSnapshotRequest(snapshot_id)` → `GetTestSnapshotResponse(frozen: FrozenAgent)`. Callers
`oaf-orchestrator` (M09 at every claim of a test run, which reads it with the claim's own run
credential, or with the assistant's run credential when M9 starts the assistant's test run of a draft,
amended 2026-11-25, oaf-api#582); kinds `run`, `session`, `api_key`; not mutating; no secret; error
`agent.version_not_found`, for an unknown snapshot or one the caller may not read (the code M06 uses for a
frozen definition that is not there; `agent_test.not_found` names a test case, not a snapshot).

### Threads in slices 3 and 4 (amended 2026-11-12, S30-1)

Slices 3 and 4 (`2026-11-12-slices-3-4.md`) build
this subset of the memory design ahead of phase 3 Task 0, which keeps everything else. **M9 reads and
writes a thread on the engine's behalf** (M09 *Slices 3 and 4 additions*); the engine never calls
M06 for memory in the slices, and nothing here is reachable from a box.

```python
Thread(id: str, agent_id: str, thread_key: str, creator_user_id: str, created_at: datetime)
ThreadMessage(seq: int, role: Literal["user", "assistant"], text: str, run_id: str, created_at: datetime)
ConversationTurn(role: Literal["user", "assistant"], text: str)   # also EngineRunSpec.conversation (M07)

class ThreadsInternal(Protocol):  # slices 3 and 4: the slice's shapes of the Memory operations; caller M9 only
    async def open_thread(self, ctx: TenantContext, agent_id: str, thread_key: str) -> str:
        """The caller's own thread of this agent with this key, created if it does not exist; its id.
        Raises thread.key_invalid for a key outside the pattern. Never finds another user's thread."""
    async def load_conversation(self, ctx: TenantContext, thread_id: str) -> list[ConversationTurn]:
        """The latest 50 turns of the caller's own thread, oldest first. Raises thread.not_found for a
        thread that is not the caller's, an admin's call included."""
    async def append_turns(self, ctx: TenantContext, thread_id: str, run_id: str, turns: list[ConversationTurn]) -> None:
        """Append one succeeded run's turns, idempotent per run_id: a second call for the same run adds
        nothing. Raises thread.not_found as load_conversation does."""
```

They are the slice's shapes of `Memory.open_thread` and `Memory.load_conversation`, and `append_turns`
stands in for `Memory.append_messages`; P3-5 (oaf-api#50) restores the full `Memory` protocol.

- **Tables.** Both carry `tenant_id` under the same row-level security as the agent tables (ADR 0014).
  - `threads(tenant_id, id, agent_id, creator_user_id, thread_key, created_at)`, unique on
    `(tenant_id, agent_id, creator_user_id, thread_key)`: **a thread belongs to its creator**, so two
    users who send the same key get two threads.
  - `thread_messages(tenant_id, id, thread_id, seq, run_id, role, text, created_at)`, `role` `user` or
    `assistant`, unique on `(thread_id, run_id, role)`, which is what makes `append_turns` idempotent
    per run, and on `(thread_id, seq)`. **`seq`** is a per-thread number, strictly increasing, assigned
    at append: one `append_turns` takes the next two, the user turn then the assistant turn, so a turn
    pair is always contiguous. **History is ordered by `seq`, never by `created_at`**
    (`load_conversation`, `listThreadMessages` and the preload alike). Slice threads hold text only: no tool calls, tool results or provider parts.
- **`thread_key`** is a client string of 1 to 120 characters from `[A-Za-z0-9._:-]`; anything else is
  `thread.key_invalid`. The UI uses a fresh UUID for each new chat.
- **Ownership through the caller's context.** `ctx` is the forwarded credential of the caller M9 acts
  for (ADR 0020), never an argument:
  - for `session`, the user; for `api_key`, the user who created the key (`api_keys.created_by`). That
    user is the thread's `creator_user_id` on `open_thread`, and must be it on the other two;
  - for `run`, admitted on `append_turns` only: the thread in the run's own scope (`RunScope.thread_id`,
    ruling R13), and `run_id` must be the credential's own run.

  Anything else is `thread.not_found`. That holds for tenant admins too: an admin may **read** another
  user's thread through `listThreadMessages` (section 3), but no call writes a turn into a thread that
  is not the caller's own.
- **The turns of a run** are `[user, assistant]`: the user turn's text is what the engine rendered as
  the user turn (`input.message`, then the JSON block of any other input key, section 2 above), and the
  assistant turn's text is `output.answer` when it is a string, otherwise the output as compact JSON.
- **Deferred to P3-5:** `createThread` and `appendThreadMessages` (a thread is created only through
  `startRun`), `kind`, notes and per-thread scopes, the neutral-format history with tool work, and a
  `run` credential reading its own thread from a box.

## 3. Public API

Every write is audited; source is recorded by the audit entry (`ui`, `api_key`, `mcp`, `assistant`, `publisher`). Draft writes need the caller to hold the edit lock and send `If-Match: <draft revision>`; the exceptions
are the assistant's confirmed `publishAgent` (amended 2026-11-25, oaf-api#582) and its `updateAgentDraft`
(amended 2026-11-26, oaf-api#602), which take the lock themselves (below).

**`run (on-behalf-of)`** is the meta assistant's run credential (rulings R12, R20): admitted only for the
operations in its `allowed_operations`, evaluated for the on-behalf-of user, whose permissions are the
ceiling (M01 `authorize` step 1). **Its lock holder is the on-behalf-of user**: the assistant and that
same user editing by hand in the split view are one lock holder, and their writes are serialised by
`If-Match` (each assistant turn re-reads the draft first, M15). Another user still gets `agent.locked`.
`publishAgent` and `startAgentTestRun` from this credential also need `approved_action_id`: M06 calls
`M09.consume_approved_action`, passing the draft's current content hash, to check that it is an
`assistant_change` pending action created by this run for exactly this operation and agent, approved by a
person or API caller (never by its deadline, R25), at the revision and content hash that person saw (R26),
and uses it up (one use); otherwise `agent.confirmation_required`, or `pending_action.changed_since_approval`
when the draft moved after the approval. A person's own credential never needs it.

Amended 2026-11-25 (oaf-api#582, OpenAgenticFramework#76):
- **The assistant's confirmed publish takes the user's lock when no other user holds it.** From
  `run (on-behalf-of)` (always approval-gated), `publishAgent` refuses only another user's live lock
  (`agent.locked`). In the publish's own transaction it takes the lock for the on-behalf-of user, as
  `acquireAgentLock` would (`decide_acquire`): a free, lapsed or own lock is taken, audited as
  `agents.lock.acquired`, and rolls back with the publish if the publish is refused. So it never answers
  `agent.lock_not_held`. A person's publish still needs a live lock.
- **The test-run approval is used only after the start.** For `startAgentTestRun`, M06 first **checks**
  the approval inside the snapshot's transaction (refused exactly as above, freezing nothing), and uses it
  up only after M9 has started the run. A refused start leaves the approval usable for a retry. M9's
  idempotency key for that start is `agent-test-run:<approved_action_id>`, so one approval starts at most
  one run; a person's own test run keeps `agent-test-run:<snapshot_id>`.

### Agents and versions

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/agent-specialisations` | `listAgentSpecialisations` | page | `Page[Specialisation]` (tooling, reasoning, conversational, data extractor, coding; 6.6) | — | session, api_key |
| GET `/v1/agents` | `listAgents` | `state`, `q`, `created_by?` (`me` or an actor id; amended 2026-12-30, oaf-api#128), page | `Page[AgentSummary]`, each row carrying `created_by` and `unpublished_changes` (amended 2026-12-30, oaf-api#128), paged over the agents the caller may read, so the cursor says nothing about the others (amended 2026-12-26, oaf-api#131) | `request.bad_id` (a malformed `created_by`; amended 2026-12-30, oaf-api#128) | session, api_key, delegation, run (on-behalf-of) |
| POST `/v1/agents` | `createAgent` | `name`, `specialisation?` (seeds prompt, guidelines, examples) | `Agent` (draft; caller holds the lock; model M4's `new_agent_model`, else its `assistant_model`; amended 2026-11-27, OpenAgenticFramework#573) | `agent.specialisation_not_found` | session, api_key, run (on-behalf-of) |
| GET `/v1/agents/{agent_id}` | `getAgent` | `If-None-Match?` | `Agent` (draft or published, lock holder, ETag) or 304 | `agent.not_found` | session, api_key, delegation, run (on-behalf-of) |
| PATCH `/v1/agents/{agent_id}` | `updateAgentDraft` | `If-Match`; any draft fields | `Agent` | `request.validation` (a `model` M4 does not know, details naming the providers; amended 2026-11-27, OpenAgenticFramework#573), `agent.not_found`, `agent.locked`, `agent.lock_not_held` (never from `run (on-behalf-of)`, which takes the lock, section 3; amended 2026-11-26, oaf-api#602), `agent.stale_draft`, `agent.setting_unsupported`, `agent.model_lacks_capability`, `agent.allowed_host_invalid`, `tool.version_not_found`, `agent.tool_approval_not_a_runs_to_set` | session, api_key, run (on-behalf-of) |
| DELETE `/v1/agents/{agent_id}` | `deleteAgent` | — | 204 | `agent.not_found`, `agent.referenced` (details: referrers) | session, api_key; and M15's undo context (`M01.on_behalf_of_undo_context`, rulings R19, R32): the reversing call of an assistant `createAgent`, evaluated as the assistant's on-behalf-of scope narrowed to this one call on this one agent |
| POST `/v1/agents/{agent_id}/copy` | `copyAgent` | `name?` | `Agent` (new draft; the original is untouched) | `agent.not_found` | session, api_key |
| POST `/v1/agents/{agent_id}/publish` | `publishAgent` | `If-Match`; `override_failing_tests?: {reason}`; `approved_action_id?` (required from `run (on-behalf-of)`) | `AgentVersion` (the next version; amended 2026-11-27, OpenAgenticFramework#597) | `agent.not_found`, `agent.lock_not_held` (never from `run (on-behalf-of)`, which takes the lock, section 3; amended 2026-11-25, oaf-api#582), `agent.stale_draft`, `agent.tests_failed`, `connection.use_forbidden`, `connection.enters_box_on_remote_runner`, `agent.model_lacks_capability`, `agent.setting_unsupported`, `agent.child_not_published`, `agent.knowledge_not_ready`, `agent.allowed_host_invalid`, `agent.confirmation_required`, `engine.provider_unsupported` (M7's `validate_settings`; added 2026-11-08, S0-3); `pending_action.changed_since_approval` (the draft moved after approval or while publishing, R26) and `agent.locked` (the lock was lost while publishing) (amended 2026-11-18, oaf-kernel#169) | session, api_key, run (on-behalf-of, after a confirmation) |
| POST `/v1/agents/{agent_id}/stop` | `stopAgent` | `cancel_running: bool` | `Agent` (draft again) | `agent.not_found`, `agent.not_published` | session, api_key |
| POST `/v1/agents/{agent_id}/rollback` (amended 2026-11-27, OpenAgenticFramework#597) | `rollbackAgent` | `version` | `Agent` (that version live) | `agent.not_found`, `agent.not_published`, `agent.version_not_found`, `connection.use_forbidden`, `connection.enters_box_on_remote_runner` | session, api_key |
| GET `/v1/agents/{agent_id}/versions` | `listAgentVersions` | page | `Page[AgentVersionSummary]`, each row carrying `release_generation` and `migration_candidate` (a `MigrationCandidate`), both nullable and both read-only (amended 2026-12-30, oaf-api#129) | `agent.not_found` | session, api_key, delegation |
| GET `/v1/agents/{agent_id}/versions/{version}` | `getAgentVersion` | — | `AgentVersion` (frozen, read-only) | `agent.version_not_found` | session, api_key, delegation, run (on-behalf-of) |
| GET `/v1/agents/{agent_id}/newer-versions` | `getAgentNewerVersions` | — | tools and child agents with newer versions than the draft's pins | `agent.not_found` | session, api_key |

**A run may add a tool and may never grant an unattended one** (amended 2026-11-24,
OpenAgenticFramework#135). A `run (on-behalf-of)` credential whose source is the assistant may write
`tools` on a **draft**, and every entry it writes must carry `approval_off` and
`safe_after_untrusted` at their safe defaults, both false. Setting either true is
`agent.tool_approval_not_a_runs_to_set` (403), audited as `agents.tool.approval_change_refused`
naming the tools; a `tools` write from any other run stays `auth.forbidden`, audited as
`agents.tool.change_refused`. Checked on **every** entry of the list, duplicates included, because a
list whose second copy of a tool carries the flag is the same grant as one whose first does.

The reason the earlier blanket refusal (oaf-api#488) changed: *what it protected is only the two
flags.* Choosing which tool a draft asks for is not the escalation it named — with both flags false
every write/act call still opens a `tool_approval` for a person at run time (M09 `beginOperation`),
and publish is approved and shows the list, so a person sees the tools twice before any of them can
act. Refusing the whole field blocked `agents.add_tool` outright, and an agent with no tool does
nothing: measured on a live assistant build as 39 × `PATCH /v1/agents/{agent_id}` 403, audited
`agents.tool.change_refused` 39 times, the assistant retrying until the provider rejected the key, so
the run ended `engine.llm_error` three layers from its cause.

**The implementation is narrower than this rule, deliberately.** The rule is *never its own agent*,
and on this path there is no agent identity to compare against: the actor is the **person** the
assistant acts for (`actor_kind=user`, `source=assistant`), so the person's own ceiling already
applies, and M6 cannot resolve a run to its agent without a call into M9 that does not exist.
Permitting only an assistant-sourced run closes the same hole; the positive check belongs with the
meta assistant (oaf-api#52).

**Publish** (6.6, 6.1, 6.8 tests): runs the agent's tests unless overridden (the override and its reason are audited); checks the publisher may use every referenced connection (`M05.check_usable`) and, if runner labels are set, that none "enters the box" (`M05.check_bindable_on_runner`); pins tools (`M05.pin_tools`), child agents (their current published versions) and the knowledge set; freezes each pinned tool's `approval_off` and `safe_after_untrusted` as the draft gives them and refuses neither value, because the approval decision is M09's one gate at run time (`beginOperation`) and never a publish refusal (amended 2026-11-20, OpenAgenticFramework#389, P4S-43); decides `prompt` vs `indexed` against the smallest context window of the pinned and fallback models (ADR 0005 rule 1); records the bound connections; checks every **allowed host** (6.10) is a host name or address that is not private, loopback, link-local, cloud-metadata or platform-internal and is not on a platform-reserved name (`agent.allowed_host_invalid`) — a first filter only: the broker checks the resolved address on every connection (M10, ruling R18); checks every model that may answer (pinned and fallback) has tool calling when the agent has tools and, when it has an output schema, native structured output **or** tool calling (`agent.model_lacks_capability`; amended 2026-11-25, oaf-api#587); creates the immutable version; turns entry points on (on an agent already published, moves them to the new version: section *Changing a published agent*). **Stop**: entry points go off, the agent is a draft again, running runs finish unless `cancel_running` (6.6); versions that published workflows pin keep working for them.

**Publish in slice 2** (amended 2026-11-11, S10-5, S10-6). Slice 2 agents may have tools and one
connection; the thin slice's refusals (S0-4) otherwise stand.

- **Tools** come only from the built-in catalogue (M05 *Slice 2 subset*), pinned with `M05.pin_tools`
  (`package=None`); no other tool exists in slice 2, so `updateAgentDraft` refuses any other with
  `tool.version_not_found`, as it already does for an unknown version.
- **Per-tool approval settings are not a publish refusal** (amended 2026-11-20,
  OpenAgenticFramework#389, oaf-api#548; ruling P4S-43, which supersedes S10-5's publish rule).
  Publish freezes `approval_off` and `safe_after_untrusted` as the draft gives them — both default
  false, so approval is on by default (design 6.5) — and refuses neither value, so a write/act tool
  publishes with approval **on**. The slice 2 rule that admitted one only when its use declared
  unattended action is withdrawn. `agent.setting_unsupported` keeps every other setting it refuses:
  the bound-connection and `git`-setting rules in the two bullets below, *Still refused*, and
  `memory.conversation` on an engine without it (*Publish in slices 3 and 4*). **The approval decision
  is made at run time, at one gate:** `M09.beginOperation` evaluates
  `M05.ApprovalPolicy.approval_required(tool, use, run.untrusted_input_seen)` over the frozen settings
  and, **when it answers that approval is required**, answers `await_approval` and creates the
  `tool_approval` pending action itself (M07 rule 4; M09 section 2 *Operation ledger*). **In slice 2
  that gate is not reached** — the rest of S10-5 stands, so no slice 2 run calls `beginOperation` and
  a write/act call is made whatever either setting says. The withdrawn refusal was one of the three
  bounds S10-5 set around the missing gate; the other two (`max_attempts = 1` and the inline
  reconcile) stand, so dropping it ahead of phase 3 Task 5d **widens that ruling's accepted risk**,
  and P4S-43's cost column records how. Until Task 5d has the gate read a frozen agent's per-tool
  settings, an agent cannot be held back by its own definition; what it publishes with is frozen, and
  the gate reads it then.
- **Bound connections** are exactly the `git` engine setting's connection (M07 *The minimal engine in
  slice 2*), or none when `git` is unset; publish checks it with `M05.check_usable`
  (`connection.use_forbidden`) and records it as `bound_connection_ids`. A tool whose `connection_kind`
  is `github_token` without a bound connection of that kind, or any other bound connection, is
  `agent.setting_unsupported`.
- **Tools need the `git` setting:** any `files.*` or `git.*` tool on an agent whose engine settings
  have no `git` is refused with the existing `agent.setting_unsupported` (setting `tools[n]`); those
  tools work only on a checkout.
- **Still refused** with `agent.setting_unsupported`: child agents, knowledge, memory and a fallback
  list (conversation memory is admitted from slices 3 and 4, below).

**Publish in slices 3 and 4** (amended 2026-11-12, S30-1). `memory.conversation: true` is admitted when
the agent's engine descriptor lists `memory.conversation` in `supported_settings` (`minimal@0.3.0`,
M07); on any other engine version `validate_settings` refuses it (`agent.setting_unsupported`, setting
`memory.conversation`), and so it does on an agent with `summary_only` set, whose turns would
otherwise be stored. Notes, their scope, child agents, knowledge and a fallback list stay refused.
The built-in catalogue holds six tools (M05 *Slices 3 and 4 additions*), under the same rules as
above.

### Changing a published agent (amended 2026-11-27, OpenAgenticFramework#597)

**Owner decision (the maintainer, 2026-11-27, OpenAgenticFramework#597):** a published agent can be changed
without taking it offline. The live version keeps serving; changes go to the draft, which is the next
version; publishing makes it live; an earlier version can be made live again.

1. **The draft is always writable.** `updateAgentDraft`, `acquireAgentLock`, the knowledge-source writes
   and the test writes are admitted whatever the state, under the same lock and `If-Match` rules as on a
   draft. On a published agent they change the draft only: no version, no entry point, no trigger and no
   running run sees them. `agent.published_read_only` is answered by no operation.
2. **Nothing that serves the live agent reads the draft.** Every path that runs or answers for the live
   agent reads a frozen version through `get_frozen`, never the draft: a trigger firing starts the
   version its M11 trigger pins (moved only by `set_triggers_enabled_for`, so the firing's
   configuration and the version it runs are one version), a thread or API start the version
   `current_published` names at that moment, and a published workflow's
   node or a parent agent's child keeps the version **its own** frozen definition pinned, as today, so a
   new version of this agent reaches it only when that parent is published again. Knowledge is the set
   the version pins. This was true by accident while a published agent's draft
   could not move; it is now a rule, and `test_draft_write_while_published_leaves_the_live_version_serving`
   holds it: after a draft write, a run started from an entry point uses version N's frozen definition,
   `getAgentVersion` of N is unchanged, and the agent's triggers still pin N; and after a knowledge
   source is removed from the draft, a run of N still retrieves from N's pinned knowledge set.
3. **Publishing a published agent makes the next version.** `publishAgent` runs every check of
   *Publish* on the draft and creates version `max + 1` (never a reused number). In its transaction it
   makes that version current; after the commit it calls `M11.set_triggers_enabled_for`, which moves
   the agent's entry points, as republishing after a stop does today. **The version it sends is the one
   current at the moment of the call, re-read under the agent's row lock, not the one this call
   committed** (and `False` if the agent was stopped meanwhile), the lock held until M11 answers. So
   publishes, roll backs and stops that overlap each end by sending the newest state, and a delayed
   call can never move the entry points back to an older version. **What this does not close, stated:**
   the version switch and the entry-point move are two writes in two services, as every publish is
   today (M08 *Publish* step 12). Between the commit and M11's answer a trigger firing may still start
   the previous version; and if the process dies after the commit and before M11 answers, the agent
   reports the new version live while its triggers still start the old one, with no error to anyone.
   A roll back to the current version (item 4) or another publish repairs it, and since *Amendments
   (2026-12-25, oaf-api#16)* the platform repairs it by itself. A run
   already started keeps the version it started on (runs pin a version at start). If M11 refuses, the
   response carries that error with `details.version` (the committed version) and
   `triggers_moved: false`; the entry points still start the previous version until a publish or a
   roll back succeeds. `agents.version.published` as today. The approval rules (M15, M09) are
   unchanged: a person's publish needs no card, the assistant's needs its `assistant_change`.
4. **Roll back.** `rollbackAgent(version)` makes **any other** retained version (earlier or later) of a **published** agent live
   (`agent.not_published` on a draft or stopped agent: publish it instead; `agent.version_not_found` for
   a version that does not exist or was deleted). A roll back to the current version changes nothing
   and records nothing, **but still sends the entry-point move** (under the rule of item 3), so it is
   the repair after a `triggers_moved: false`; it runs the same connection checks first, so only a
   caller who could roll back to that version can repair it. Action `agent.publish`, Kinds session and api_key: not a `run` credential, so the assistant
   cannot roll back. It re-checks that the caller may use every connection the version binds
   (`M05.check_usable`, and `M05.check_bindable_on_runner` with runner labels), since the caller now
   makes it live; it does not re-run tests (that version passed, or was overridden, when it was
   published). It makes the version current, sends the entry-point move under the rule of item 3 (refused as
   in item 3, `triggers_moved: false`), audits `agents.agent.rolled_back` (`before` / `after` the
   current version) and emits `agents.version.rolled_back`. **The draft is not touched**: work in
   progress on the next version survives a roll back.
5. **What the agent says about itself.** `Agent` gains `first_published_at` (null: never published; a
   stopped agent keeps it) and `unpublished_changes` (true while the draft's `content_hash` differs from
   the live version's; false on a draft or stopped agent, which have no live version), which
   `AgentSummary` carries row by row under the same rule (amended 2026-12-30, oaf-api#128). A version
   published before its `content_hash` was recorded compares as different, so the screen may say
   "unpublished changes" once too often, never once too few. `first_published_at` is backfilled from
   the agent's oldest version. That is complete history: on every release to date a version is deleted
   only with its tenant (measured: the only deletes of `agent_versions` and `workflow_versions` are the
   tenant purge definers), and never while its agent exists. A later release that deletes single
   versions must leave `first_published_at` alone, which is why it is a column and not derived.
6. **Screens.** The agent page offers **Change with the assistant** in every state (M15), and on a
   published agent **Edit** becomes **Edit next version**: no prompt to stop or copy. The Versions tab
   marks the live version and offers **Make this version live** (`rollbackAgent`) to a builder or higher
   on every other version, and **Reconnect entry points** (`rollbackAgent` of the live version, the
   repair of item 4) on the live one. A published agent with `unpublished_changes` shows "Published, with
   unpublished changes".

### Edit lock (kernel lock rule; 6.14; ADR 0008 point 3)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/agents/{agent_id}/lock` | `acquireAgentLock` | — | `Lock` | `agent.locked` (details: holder) | session, run (on-behalf-of; holder is the on-behalf-of user) |
| PUT `/v1/agents/{agent_id}/lock` | `renewAgentLock` | — | `Lock` | `agent.lock_not_held` | session, run (on-behalf-of) |
| DELETE `/v1/agents/{agent_id}/lock` | `releaseAgentLock` | — | 204 | `agent.lock_not_held` | session, run (on-behalf-of) |
| POST `/v1/agents/{agent_id}/lock/takeover` | `takeOverAgentLock` | — | `Lock` | `auth.forbidden` (admin only) | session |

Viewers poll `getAgent` with `If-None-Match` every 2–3 s; no event is emitted for draft saves (ADR 0008).

**Until P3-0a's kernel lock rule exists** (amended 2026-11-08, S0-5): `createAgent`'s caller holds the
agent's edit lock with no expiry, and any other user's draft write (`updateAgentDraft`, `publishAgent`)
gets `agent.locked`. Renewal, expiry, release and takeover (the four operations above) are deferred to
P3-0a.

**The lock rule P3-0a builds** (amended 2026-11-13, P3S-9, plan Gap 1): the lease is **120 s** and the
holder renews every **30 s**; a lock whose lease has run out may be acquired by anyone; a tenant admin
may take over at any time through `takeOverAgentLock`. The decisions are
`oaf_kernel.editlock` (`decide_acquire`, `decide_renew`, `decide_takeover`, `is_expired`,
`LockState(holder_user_id, acquired_at, renewed_at)`), shared with M08 in phase 4 so the two never
diverge; this contract holds no second copy of the rule. Two minutes is short enough that a closed tab
frees the draft and long enough to survive a brief network drop.

### Knowledge (ADR 0005)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/agents/{agent_id}/knowledge` | `getAgentKnowledge` | — | sources, current set, mode, token count, embedding model, status | `agent.not_found` | session, api_key |
| POST `/v1/agents/{agent_id}/knowledge/sources` | `addKnowledgeSource` | `text` \| `file_id` \| `url` | `KnowledgeSource`; starts an ingestion system run that builds a new set | `agent.lock_not_held` | session, api_key |
| DELETE `/v1/agents/{agent_id}/knowledge/sources/{source_id}` | `removeKnowledgeSource` | — | 204; a new set is built | `knowledge.source_not_found`, `agent.lock_not_held` | session, api_key |
| POST `/v1/knowledge-sets/{knowledge_set_id}/search` | `searchKnowledge` | `query`, `query_vector?`, `top_k`, `token_budget` | `SearchResult` (chunks with source names, `text_only` + reason) | `knowledge.set_not_found`, `knowledge.vector_model_mismatch` | run, session |
| POST `/v1/knowledge-sets/{knowledge_set_id}/chunks` | `writeKnowledgeChunks` | `chunks[]` | 204 | `knowledge.set_not_found`, `knowledge.set_immutable` | run |
| POST `/v1/knowledge-sets/{knowledge_set_id}/complete` | `completeKnowledgeSet` | outcome | `KnowledgeSet` | `knowledge.set_not_found`, `knowledge.set_immutable` | run |

A `run` credential is accepted on `searchKnowledge` only for the set its frozen agent pins, and on the chunk endpoints only for the set its ingestion run was started for.

**URL sources** are fetched by the ingestion system run inside its box, through a broker `credential_free` route for that URL's host, which applies M10's address check on the resolved address and every redirect (ruling R18); neither `oaf-api` nor M06 fetches a source URL itself.

### Memory (6.6)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/agents/{agent_id}/threads` | `createThread` | — (UI chat) | `Thread` | `agent.not_found`, `agent.memory_off` | session |
| GET `/v1/agents/{agent_id}/threads` | `listThreads` | page | `Page[Thread]` (own UI threads, threads the key created; all for admins) | — | session, api_key |
| GET `/v1/threads/{thread_id}/messages` | `listThreadMessages` | page | `Page[Message]` | `thread.not_found` | session, api_key, run |
| POST `/v1/threads/{thread_id}/messages` | `appendThreadMessages` | `messages[]` | 204 | `thread.not_found` | run |
| GET `/v1/agents/{agent_id}/notes` | `listAgentNotes` | `thread_id?`, page | `Page[Note]` | — | session, api_key, run |
| POST `/v1/agents/{agent_id}/notes` | `saveAgentNote` | `text`, `thread_id?` | `Note` | `agent.notes_off` | run |
| DELETE `/v1/agents/{agent_id}/notes/{note_id}` | `deleteAgentNote` | — | 204 | `note.not_found` | session, api_key |

Thread visibility (6.6): the user who owns a UI thread, the API key that created an API thread, and tenant admins. Notes are visible to whoever can see the agent. A `run` credential reaches only its own run's thread and its agent's notes.

**Memory under a key** (amended 2026-12-13, oaf-api#112). A run keeps one text under each key for the
later runs of the same workflow or agent:

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/memory` | `readMemory` | `key` | `key`, `found`, `text`, `saved_at` | `request.validation` | run |
| PUT `/v1/memory` | `saveMemory` | `key`, `text` | `key`, `saved_at` | `request.validation` | run |
| GET `/v1/workflows/{workflow_id}/memory` | `listWorkflowMemory` | none | `items[]`: `key`, `preview`, `characters`, `run_id`, `saved_at` | `workflow.not_found` | session, api_key |
| DELETE `/v1/workflows/{workflow_id}/memory` | `clearWorkflowMemory` | `key?` | 204 | `workflow.not_found` | session, api_key |

The owner is what the run runs, read from its scope and never an argument: a workflow, whose quick-agent
steps share it, or an agent. A save replaces what the key held. A key has at most 200 characters, a text
100,000, and an owner 200 keys; one more key is refused with `request.validation` and reason
`memory_full`. A workflow's memory is read by whoever can see the workflow, cleared by whoever can edit
it, and deleted with it. An agent's is listed and deleted with its notes, and is never handed to the
model unasked. It does not follow the notes setting: having the tools `memory.read` and `memory.save` is
what turns it on.

**Memory in slices 3 and 4** (amended 2026-11-12, S30-1). Only the two reads are served:

- `listThreads(agent_id)`: `Page[Thread]`, newest first (`created_at` descending, then `id`); a
  non-admin sees only threads whose `creator_user_id` is the caller (for an `api_key`, the user who
  created it), a tenant admin sees every thread of the agent. A caller who cannot see the agent gets
  `agent.not_found`.
- `listThreadMessages(thread_id)`: `Page[ThreadMessage]`, oldest first by `seq`; the thread's creator and tenant admins only, read-only for admins;
  anyone else gets `thread.not_found`.
- Both admit `session` and `api_key` only. `createThread`, `appendThreadMessages` and the notes
  operations are not served (deferred to P3-5); threads are created through `startRun` (M09).

### Tests (kernel shared test format; 6.8)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/agents/{agent_id}/tests` | `listAgentTests` | page | `Page[AgentTest]` | — | session, api_key |
| POST `/v1/agents/{agent_id}/tests` | `createAgentTest` | `input`, `assertions[]` (exact fields, contains, matches schema, reviewer agent judges) | `AgentTest` | `agent_test.invalid_assertion` | session, api_key |
| POST `/v1/agents/{agent_id}/tests/from-run` | `createAgentTestFromRun` | `run_id` | `AgentTest` | `agent.run_data_not_kept` | session, api_key |
| PATCH `/v1/agents/{agent_id}/tests/{test_id}` | `updateAgentTest` | fields | `AgentTest` | `agent_test.not_found` | session, api_key |
| DELETE `/v1/agents/{agent_id}/tests/{test_id}` | `deleteAgentTest` | — | 204 | `agent_test.not_found` | session, api_key |
| POST `/v1/agents/{agent_id}/tests/run` | `runAgentTests` | `test_ids?` | `TestRun` (one test snapshot, one test run per test, through M09) | `agent.not_found` | session, api_key |
| GET `/v1/agents/{agent_id}/tests/results` | `listAgentTestResults` | `snapshot_id?` (amended 2026-12-30, oaf-api#129), page | `Page[AgentTestResult]`, each row carrying `snapshot_id`, nullable (amended 2026-12-30, oaf-api#129) | — | session, api_key |
| POST `/v1/agents/{agent_id}/test-runs` | `startAgentTestRun` | `input`, `thread_key?`, `approved_action_id?` (required from `run (on-behalf-of)`) | `{run_id}` (marked as a test run; it runs a test snapshot frozen now) | `agent.not_found`, `agent.confirmation_required` | session, api_key, run (on-behalf-of, after a confirmation) |
| POST `/v1/agents/{agent_id}/examples/from-run` | `addAgentExampleFromRun` | `run_id` | `Agent` | `agent.run_data_not_kept`, `agent.lock_not_held` | session, api_key |

### Secondary reads for an on-behalf-of run (amended 2026-11-19, glue#357)

Publish and an assistant test run read the **child agents** they pin, which are not the call's target.
`agent.read` carries `run_scope = "pinned_child"` (P3S-3; the workflow actions mirror it, M01 *Phase 4
start amendments* 1 and 2), so from a `run (on-behalf-of)` that read was
refused: the version being published is what will pin them. Each operation names the reads it checks,
and M1 admits exactly those while that operation is served, with steps 2–4 evaluated for the
on-behalf-of user (M01 *How `authorize` decides* step 1, `OperationReads`). Only a read may be named,
nothing else is widened, and a plain run is unchanged. Each read is **bound** to the served
operation's target (`OperationReads.bound_to`): an agent that target does not pin is another target, and
a read on it is `auth.forbidden` even when the user can see it. The **served** operation names them, never the
internal callee it reaches: `approval_view` is reached from `M09.createPendingAction`, which names its
own reads (M09 section 3).

| Operation | Secondary reads | Bound to | Read on, and why |
|---|---|---|---|
| `publishAgent` | `agent.read` | `target_pins` | the child agents publish pins at their current published versions, and the reviewer agents the tests pin (P3S-11); the version does not exist yet, so none is in the run's `child_refs` |
| `startAgentTestRun` | `agent.read` | `target_pins` | the same child and reviewer agents, resolved into the test snapshot the run executes |

## 4. Events

Written to `m06_agents.outbox` in the transaction of the change and read through the ADR 0015 pattern
(ruling R10).

**Emitted**

| type | payload |
|---|---|
| `agents.agent.created` | `agent_id`, `name`, `specialisation` |
| `agents.agent.deleted` | `agent_id` |
| `agents.version.published` | `agent_id`, `version`, `tests_overridden: bool` |
| `agents.agent.stopped` | `agent_id`, `version`, `cancel_running` |
| `agents.version.rolled_back` (amended 2026-11-27, OpenAgenticFramework#597) | `agent_id`, `version`, `from_version` |
| `agents.knowledge_set.ready` | `agent_id`, `knowledge_set_id`, `mode`, `embedded: bool` |
| `agents.knowledge_set.failed` | `agent_id`, `knowledge_set_id`, `reason_code` |
| `agents.test_run.completed` | `agent_id`, `passed`, `failed` |

Publish and stop also call `M11.set_triggers_enabled_for` to turn the agent's entry points on and off, and `current_published` refuses a stopped agent so a late trigger cannot start a run.

**Consumed**

| type | from | use |
|---|---|---|
| `run.run.succeeded`, `run.run.failed`, `run.run.cancelled`, `run.run.timed_out` | M09 | record test results; mark an ingestion run that ended without `completeKnowledgeSet` as a failed set |

**Credential.** M06's consumer loop (in `oaf-api`, no credential) reads new event ids through the ADR
0015 pattern and, for a run of kind `agent` with `test` set or of kind `system`, calls
`m09_orchestrator.enqueue_event_job(event_id, 'm06')`: M9's own definer keyed on that event row, which
takes the tenant from it and enqueues one job per (consumer, event) (rulings R33, R38). The job runs with a `job`
credential (`oaf.dequeue_job()`) and writes only `agent_test_results`, `knowledge_sets` and `outbox`
(section 1).

## 5. Errors

| code | status | en | es |
|---|---|---|---|
| `agent.not_found` | 404 | Agent not found. | No se encontró el agente. |
| `agent.version_not_found` | 404 | That version of the agent does not exist. | Esa versión del agente no existe. |
| `agent.specialisation_not_found` | 400 | Unknown agent type. | Tipo de agente desconocido. |
| `agent.not_published` | 409 | This agent is not published. | Este agente no está publicado. |
| `agent.change_needs_approval` (amended 2026-11-27, OpenAgenticFramework#597) | 409 | This change needs a person's approval first. | Este cambio necesita primero la aprobación de una persona. |
| `agent.published_read_only` (answered by no operation since 2026-11-27, OpenAgenticFramework#597; kept so an older client's message table resolves) | 409 | A published agent cannot be edited. Stop it or make a copy first. | Un agente publicado no se puede editar. Detenlo o haz una copia primero. |
| `agent.locked` | 409 | Someone else is editing this agent. | Otra persona está editando este agente. |
| `agent.lock_not_held` | 409 | Open the agent for editing first. | Primero abre el agente para editarlo. |
| `agent.stale_draft` | 412 | The agent changed since you opened it. Reload it. | El agente cambió desde que lo abriste. Vuelve a cargarlo. |
| `agent.referenced` | 409 | This agent is used by published work and cannot be deleted. | Este agente lo usa trabajo publicado y no se puede eliminar. |
| `agent.tests_failed` | 409 | The agent's tests failed, so it was not published. | Las pruebas del agente fallaron, así que no se publicó. |
| `agent.model_lacks_capability` | 400 | The chosen model cannot do what this agent needs. | El modelo elegido no puede hacer lo que este agente necesita. |
| `agent.setting_unsupported` | 400 | The chosen engine does not support this setting. | El motor elegido no admite este ajuste. |
| `agent.child_not_published` | 409 | An agent this agent uses is not published. | Un agente que usa este agente no está publicado. |
| `agent.knowledge_not_ready` | 409 | The agent's knowledge is still being prepared. | El conocimiento del agente aún se está preparando. |
| `agent.memory_off` | 409 | Conversation memory is off for this agent. | La memoria de conversación está desactivada para este agente. |
| `agent.notes_off` | 409 | Notes are off for this agent. | Las notas están desactivadas para este agente. |
| `agent.run_data_not_kept` | 409 | That run kept only its summary, so its data cannot be used. | Esa ejecución solo guardó su resumen, así que sus datos no se pueden usar. |
| `agent.allowed_host_invalid` | 400 | An allowed host must be a public address or name, not a private or platform one. | Un host permitido debe ser una dirección o nombre público, no uno privado ni de la plataforma. |
| `agent.confirmation_required` | 403 | A person must confirm this before the assistant can do it. | Una persona debe confirmar esto antes de que el asistente pueda hacerlo. |
| `agent.tool_host_not_allowed` | 400 | A tool imported from an API description reaches a host this agent does not allow. Add the host to the agent's allowed hosts, or give the tool a connection. | Una herramienta importada de una descripción de API llega a un host que este agente no permite. Agrega el host a los hosts permitidos del agente o dale una conexión a la herramienta. |
| `agent.catalogue_entry_disabled` | 409 | This agent uses an API an admin has turned off for the workspace. | Este agente usa una API que un administrador desactivó para el espacio de trabajo. |
| `agent.template_conflict` | 409 | This agent was edited in this workspace, so the template update cannot replace it. | Este agente se editó en este espacio de trabajo, así que la actualización de la plantilla no puede reemplazarlo. |
| `agent.migration_refused` | 409 | This agent cannot move to that release: something it uses is missing there. | Este agente no puede pasar a esa versión: falta algo que usa. |
| `knowledge.set_not_found` | 404 | Knowledge set not found. | No se encontró el conjunto de conocimiento. |
| `knowledge.source_not_found` | 404 | Knowledge source not found. | No se encontró la fuente de conocimiento. |
| `knowledge.set_immutable` | 409 | This knowledge set is finished and cannot change. | Este conjunto de conocimiento está terminado y no puede cambiar. |
| `knowledge.vector_model_mismatch` | 400 | The query was embedded with a different model than the knowledge. | La consulta se vectorizó con un modelo distinto al del conocimiento. |
| `thread.not_found` | 404 | Conversation not found. | No se encontró la conversación. |
| `thread.key_invalid` | 400 | A conversation key must be 1 to 120 letters, digits or the characters . _ : - | Una clave de conversación debe tener de 1 a 120 letras, dígitos o los caracteres . _ : - |
| `note.not_found` | 404 | Note not found. | No se encontró la nota. |
| `agent_test.not_found` | 404 | Test not found. | No se encontró la prueba. |
| `agent_test.invalid_assertion` | 400 | This test check is not valid. | Esta comprobación de la prueba no es válida. |

## 6. The fake

`FakeAgents` implements `AgentDefinitions`, `AgentTemplates`, `Memory` and `Knowledge` in memory, per tenant.

- `seed_published(agent_id, frozen)` creates a published agent at version 1; `publish` increments versions and never mutates an earlier one.
- (amended 2026-11-27, OpenAgenticFramework#597) draft writes are admitted on a published agent and change no version; `publish` of a published agent makes `max + 1` current; `rollback(agent_id, version)` makes another one current and leaves the draft alone; `first_published_at` is kept through a stop.
- Publish runs the real kernel test-format evaluator against scripted outcomes (`script_test_result(test_id, pass)`), and the real pin checks against a supplied `FakeTools` (M05) and `FakeEngines` (M07).
- Edit lock follows the real kernel lock rule with an injectable clock.
- `search` does a plain substring match and returns `text_only=True` unless the set was seeded with vectors; it honours `top_k` and `token_budget`.
- Memory keeps messages in order per thread and enforces the thread visibility rule.
- `fail_next(operation, code)` raises any code in section 5 or `auth.forbidden`; `set_template_edited(agent_id)` makes `replace_template_owned` raise `agent.template_conflict`.

## 7. Contract tests

- `test_publish_creates_new_immutable_version`
- ~~`test_published_agent_is_read_only`~~ (**withdrawn 2026-11-27, OpenAgenticFramework#597**: the draft of a published agent is writable) — replaced by `test_draft_write_while_published_leaves_the_live_version_serving` (*Amendments (2026-11-27, OpenAgenticFramework#597)*).
- `test_stop_returns_to_draft_and_keeps_versions`
- `test_stop_turns_off_current_published`
- `test_copy_leaves_original_published_untouched`
- `test_publish_pins_tools_child_agents_and_knowledge_set`
- `test_publish_admits_a_write_act_tool_with_approval_on` (amended 2026-11-20,
  OpenAgenticFramework#389, P4S-43) — a write/act tool whose use leaves `approval_off` false
  publishes, and the frozen version carries both approval settings as the draft had them; the negative
  control is that `approval_off: true` publishes too, so neither value is a refusal.
- `test_newer_tool_version_does_not_change_published_pin`
- `test_newer_versions_reports_without_applying`
- `test_publish_refused_when_publisher_cannot_use_connection`
- `test_publish_refused_for_enters_box_connection_on_runner_labels`
- `test_publish_blocked_by_failing_test`
- `test_publish_override_of_failing_test_is_audited`
- `test_publish_refused_when_child_agent_not_published`
- `test_knowledge_mode_uses_smallest_window_of_pinned_and_fallback_models`
- `test_delete_refused_while_published_version_referenced`
- `test_delete_refusal_names_referrers`
- `test_edit_needs_lock_and_matching_revision`
- `test_second_editor_gets_locked_error`
- `test_admin_takeover_moves_lock`
- `test_conditional_get_returns_304_when_unchanged`
- `test_get_frozen_never_changes_for_a_version`
- `test_long_lived_marker_and_idle_pause_are_frozen_with_the_version` (amended 2026-11-18, oaf-kernel#175)
- `test_frozen_definition_carries_bound_connections_and_labels`
- `test_engine_setting_not_supported_is_refused`
- `test_conversation_memory_round_trips_tool_calls_and_results`
- `test_opaque_provider_parts_keep_their_tag`
- `test_thread_visible_to_owner_creator_key_and_admins_only`
- `test_api_threads_with_different_keys_never_share_history`
- `test_notes_agent_wide_by_default_and_per_thread_when_set`
- `test_run_credential_reaches_only_its_own_thread`
- `test_run_credential_search_limited_to_its_pinned_knowledge_set` (R13)
- `test_assistant_run_credential_admitted_only_for_allowed_operations` (R12, R20)
- `test_assistant_and_its_user_are_one_lock_holder_and_another_user_is_locked_out`
- `test_assistant_publish_or_test_run_without_approved_action_is_refused` (6.7, R14)
- `test_approved_action_is_used_once_and_only_for_its_operation_and_agent`
- `test_publish_refused_when_draft_changed_after_approval` (R26) — `pending_action.changed_since_approval`.
- `test_approval_view_renders_diff_and_refuses_stale_revision` (R26)
- `test_undo_delete_admitted_only_through_undo_context_for_assistant_created_agent` (R32)
- `test_test_run_resumes_on_its_snapshot_after_draft_changes`
- `test_publish_refuses_private_loopback_metadata_or_internal_allowed_host` (R18)
- `test_url_source_is_fetched_only_through_a_broker_route` (R18)
- `test_event_job_writes_only_listed_tables` (event-consumer rule)
- `test_job_credential_admitted_only_on_listed_tables` (ruling of 2026-10-29)
- `test_open_thread_returns_none_when_memory_off`
- `test_knowledge_set_is_immutable_once_ready`
- `test_unchanged_knowledge_reuses_set_across_versions`
- `test_search_without_embeddings_is_text_only_and_says_so`
- `test_search_refuses_vector_from_another_model`
- `test_test_from_summary_only_run_is_refused`
- `test_replace_template_owned_conflicts_after_buyer_edit`
- `test_export_definition_contains_no_secret`
- `test_count_versions_using_provider_counts_fallbacks_too`
- `test_export_for_tenant_contains_no_secret`
- `test_upgrade_check_reports_missing_tool_engine_or_node_kind`
- `test_publish_and_stop_toggle_triggers_through_m11`
- `test_every_change_is_audited`
- `test_agent_errors_have_en_and_es`
- `test_publish_refused_when_draft_changes_while_publishing` (R26; amended 2026-11-18, oaf-kernel#169) — an edit that lands while an approved publish runs leaves the publish refused with `pending_action.changed_since_approval`; the version frozen is never a draft nobody approved.
- `test_publish_refused_when_the_lock_is_lost_while_publishing` (amended 2026-11-18, oaf-kernel#169) — a lock that expires and is taken by another user mid-publish refuses it with `agent.locked`, and nothing is published.
- `test_assistant_test_run_freezes_the_approved_draft` (R26; amended 2026-11-18, oaf-kernel#169) — an assistant test run executes the draft as approved, even when a person edits it while the run starts.
- `test_a_returned_draft_is_a_copy_of_the_stored_one` (amended 2026-11-18, oaf-kernel#169) — changing a returned draft's nested settings or output schema changes neither the stored draft nor what publish freezes.
- `test_run_reads_only_its_own_threads_notes` (R13; amended 2026-11-18, oaf-kernel#169) — with per-thread notes, a run reading another thread's notes gets `thread.not_found`.
- `test_test_snapshot_read_needs_the_agents_read_access` (amended 2026-11-18, oaf-kernel#169) — `get_test_snapshot` from a user who cannot read the agent is `agent.not_found` or `agent.version_not_found`; after a share it is admitted.
- `test_child_pinned_by_a_published_parent_cannot_be_deleted` (amended 2026-11-18, oaf-kernel#169) — `agent.referenced`, naming the parent version; once the parent is deleted the child goes.
- ~~`test_knowledge_source_cannot_be_removed_from_a_published_agent`~~ (amended 2026-11-18, oaf-kernel#169; **withdrawn 2026-11-27, OpenAgenticFramework#597**: a source is the draft's, and the live version keeps its pinned knowledge set) — replaced by `test_draft_write_while_published_leaves_the_live_version_serving`.
- `test_current_published_hides_agents_the_caller_cannot_see` (amended 2026-11-18, oaf-kernel#169) — an agent the caller cannot see answers exactly as one that does not exist (`agent.not_found`).
- `test_a_run_scope_naming_no_agent_reaches_no_agent` (R13; amended 2026-11-18, oaf-kernel#169) — a run whose scope has `agent_id` None is refused (`auth.forbidden` or `agent.not_found`) on `open_thread`, `list_notes`, `save_note` and `current_published`.
- `test_draft_write_while_published_leaves_the_live_version_serving` (amended 2026-11-27, OpenAgenticFramework#597) — section 3 *Changing a published agent* item 2.
- `test_publish_while_published_makes_the_next_version_and_moves_triggers` — version `max + 1`, current, the triggers pin it; a run started before the publish stays on N.
- `test_rollback_makes_an_earlier_version_live` — current is the chosen version (and a later one can be made live again after it), triggers pin it, the draft is unchanged, audited and `agents.version.rolled_back` emitted; a run credential is refused.
- `test_rollback_refused_on_a_stopped_agent_or_a_missing_version` — `agent.not_published`, `agent.version_not_found`; the current version is answered unchanged and re-sends the entry-point move.
- `test_overlapping_publishes_end_with_triggers_on_the_newest_version` — a delayed move of N+1 after N+2 committed sends N+2.
- `test_first_published_at_survives_stop` — and `unpublished_changes` follows the draft's hash against the live version's.
- `test_a_test_is_a_draft_write` (amended 2026-11-18, oaf-kernel#169) — creating a test bumps the draft revision and needs the lock, on a published agent too since 2026-11-27 (OpenAgenticFramework#597), where it changes no published version.
- `test_a_copy_keeps_its_knowledge_when_the_original_is_deleted` (amended 2026-11-18, oaf-kernel#169) — a copy owns its knowledge set: deleting the original leaves the copy's published version searchable.

## 8. Phase

| Phase | Delivers |
|---|---|
| 2 (slice) | Amended 2026-11-08, S0-4: for the thin slice, `createAgent`, `getAgent`, `listAgents`, `updateAgentDraft`, `publishAgent`, `get_frozen` and `current_published`, with the creator's lock (S0-5). Slice agents have no tools, connections, knowledge, memory (`memory_binding` none, `NoMemory` in the kernel), child agents or fallback list: `publishAgent` refuses any of them with `agent.setting_unsupported` and never calls M5. The M06 kernel types the slice uses ship in a phase 2 kernel minor. Everything else stays phase 3 |
| 2 (slice 2) | Amended 2026-11-11, S10-5, S10-6: `publishAgent` admits built-in tools and the one connection named by the `git` engine setting, under *Publish in slice 2*. A write/act tool publishes with either approval setting (amended 2026-11-20, OpenAgenticFramework#389, P4S-43), and no slice 2 run reaches the gate that reads them. Children, knowledge, memory and fallback stay refused. Everything else stays phase 3 |
| 2 (slices 3 and 4) | Amended 2026-11-12, S30-1: the `threads` and `thread_messages` subset, the internal `open_thread`, `load_conversation` and `append_turns` for M09 only, the public `listThreads` and `listThreadMessages`, and `publishAgent` admitting `memory.conversation` on an engine that supports it. Thread create and append routes, notes and the engine reading memory itself stay phase 3 (P3-5) |
| 3 | Everything above except `AgentTemplates`. Exit check lines: a non-technical tester builds and runs an agent unaided (with M15); an agent uses a tool through a connection without its secret in any log (with M05, M07, M10). |
| 4 | `add_references` / `newer_versions` used by M08 workflows (offered from phase 3, first consumed in 4). |
| 5 | `AgentTemplates` (import, replace, digest, export) for M14; installation-scoped delegation reads. |

## Handed to other contracts

- **The Triggers & API tab** (webhook URL and test button, API example, MCP tool name, schedules): data owned by M11 (webhooks, schedules) and M12 (MCP); the M06 screen shows it through their APIs. **Amended 2026-11-13 (P3S-19, plan Gap 9):** the MCP tool-name row is **hidden** until the installation reports an MCP server, which is M12's in phase 5; the name itself comes from the kernel's `mcp_tool_name()` and never from this screen.
- **The Runs tab** and running a published agent by API/MCP: M09 (`start a run`, run list filtered by agent).
- **How an agent runs** — one-shot vs long-lived, the input queue and its sequence numbers, pausing to a workspace snapshot, resuming, limits stopping cleanly and saying which: M09 (run lifecycle, queue, pause), M07 (engine resume capability, step limit), M10 (box, snapshot through M18). M06 stores the limits.
- **Child runs** — awaited vs detached, cancellation, usage per run, "a child never leaves its parent stuck": M09. M06 pins the child agent versions.
- **Engines** (minimal, A, B; what every engine reports; failed tool call goes back to the agent): M07.
- **The run output** (final answer, files, step trace): M09 and M18.
- **Tool schema versioning** (6.6 last bullet): M05 versions; M06 pins.
- **Workflow agent nodes' memory** (no memory unless the node sets a thread key): M08 node setting; M06 honours it in `open_thread`.

## Open questions

3. **Embedding model choice.** ADR 0005 rule 4 says "if the tenant picks an embedding model"; this contract reads it from M04's tenant defaults. If it is per agent instead, `agents` gains a field.
4. ~~**Reviewer-agent assertions**~~ **Resolved 2026-11-13 (P3S-11, plan Gap 21):** the reviewer's **published version at test creation**, pinned in the test and updated only when the test is edited, so a test gives the same verdict tomorrow. An improved reviewer needs each test re-saved.
5. ~~**Long-lived runs and stop.**~~ **Resolved 2026-11-13 (P3S-12, plan Gap 15):** `stopAgent` without `cancel_running` lets a running run finish its **current input**; a long-lived run then refuses new input with M09's existing `run.not_accepting_input` (409) and ends when its queue drains, paused runs included. No new error code. A user expecting the conversation to continue after a stop starts a new one.
7. ~~**Removing test snapshots.**~~ **Resolved 2026-11-13 (P3S-13, plan Gap 23):** snapshots are **kept** in phase 3; which of the two routes removes them is decided together with M9's run retention in phase 4. **Ruled 2026-11-18 (P4S-33, phase 4 plan Gap G25):** an agent test snapshot is kept while a test or a test result inside the run retention period refers to it, then removed by M9's retention sweep, the same rule as M08's (P4S-13); phase 4 Task 7b tests it for both. The rows are small, so the cost is storage growth until then.

Owners: 3 — M6 at phase 3 start, still open (plan Gap 2, not ruled by glue#75). 4, 5 and 7 resolved at
phase 3 start (2026-11-13), rulings P3S-11, P3S-12, P3S-13.

**Resolved in the cross-check (2026-10-29):** run-token scope (was OQ 1) — ruling R13, M01's run scopes
`own_thread` and `own_agent_knowledge`; `current_published` without a credential (was OQ 2) — ruling R6,
a trigger firing is a job with a `job` credential; ingestion as a system run (was OQ 6) — M09's
`DefinitionRef(kind="system", system_task="knowledge_ingestion")`.

**Resolved in fix round 1 (2026-10-29):** the assistant's credential on M06 operations — ruling R20,
`run (on-behalf-of)`, with publish and test runs gated by a used-once approved action; the lock holder
for the assistant — its on-behalf-of user; test runs of a draft — an immutable test snapshot that M09
fetches with the run credential; allowed hosts — checked at publish, enforced on the resolved address by
the broker (ruling R18); the event consumer's credential — one job per event.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A77 (M9's `enqueue_event_job`, the `run.*` consumer; R38).
- **C:** C5 (tables admitting `job`), C16 (run-token knowledge and memory scope, R13), C17 (`run
  (on-behalf-of)`, R20), C41 (allowed hosts as `credential_free` routes, checked at publish), C45
  (assistant publish and test runs gated by a used-once approved action), C46 (the undo table, R19),
  C48 (the event-consumer rule); fix round 2: C53 (M9's own event definers), C54 (`approval_view`, the
  approval bound to the revision, R26), C64 (undo under the on-behalf-of scope, R32); phase 3 start:
  C81 (the kernel edit-lock rule, P3S-9), C82 (the default run limits, P3S-10), C86 (the kernel's
  `DefinitionVersionRef` and shared test format, which this module's `AgentVersionRef` and
  `agent_tests` use, P3S-20).

## Slice amendments (2026-11-08, S0)

Written by OpenAgenticFramework#245 for the thin slice, ahead of phase 3 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Thin slice*.

1. Section 2: the input of an agent run, `input.message` and the JSON block (S0-2).
2. Section 3: `publishAgent`'s errors gain `engine.provider_unsupported` (S0-3).
3. Section 8: the slice subset, agents with no tools, knowledge, memory, children or fallback, and the
   kernel types in a phase 2 kernel minor (S0-4).
4. Section 3 *Edit lock*: the creator holds the lock with no expiry until P3-0a; takeover deferred (S0-5).

## Slice 2 amendments (2026-11-11, S10)

Written by OpenAgenticFramework#253 for slice 2, ahead of phase 3 Task 0; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Slice 2*.

1. Section 3 *Publish in slice 2*: built-in tools only; the write/act publish rule of S10-5, since
   superseded by P4S-43, which admits a write/act tool with either approval setting
   (*Amendments (2026-11-20, OpenAgenticFramework#389)*); the `git` setting's connection is the one
   bound connection, checked with `check_usable`; children and knowledge still refused (S10-6).
2. Section 8: the slice 2 subset.

## Slices 3 and 4 amendments (2026-11-12, S30)

Written by OpenAgenticFramework#267 for slices 3 and 4, ahead of phase 3 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Slices 3 and 4*.

1. Section 2 *Threads in slices 3 and 4*: the two tables, the `thread_key` pattern, ownership through
   the caller's context, and the internal `open_thread`, `load_conversation` and `append_turns`, called
   by M9 only; section 1 points there (S30-1).
2. Section 3 *Memory in slices 3 and 4*: the public `listThreads` and `listThreadMessages` and their
   visibility; `createThread` and `appendThreadMessages` deferred (S30-1).
3. Section 3 *Publish in slices 3 and 4*: `memory.conversation` admitted where the engine supports it
   (S30-1).
4. Section 5: `thread.key_invalid`; `agent.memory_off` and `thread.not_found` already exist (S30-8).
5. Section 8: the slices 3 and 4 subset.

## Phase 3 start amendments (2026-11-13, P3S)

Written by [glue#75](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/75) from the
phase 3 plan's Gaps section. Rulings P3S-3, P3S-9 to P3S-14 and P3S-20 in
[`../rulings.md`](../rulings.md) *Phase 3 start*; README entries C81, C82 and C86. Open questions 4, 5
and 7 are closed above by the same rulings; OQ 3 (the embedding model, plan Gap 2) stays open and was
out of that ticket's scope.

1. **The edit lock's lifetime** (section 3 *Edit lock*; P3S-9, C81). 120 s lease, 30 s renewal, expired
   locks acquirable by anyone, admin takeover at any time, with the decisions in `oaf_kernel.editlock`
   so M06 now and M08 in phase 4 share one rule. This replaces S0-5's interim rule, in which
   `createAgent`'s caller held the lock with no expiry.
2. **Default run limits** (section 2; P3S-10, C82). `max_steps` 50, `max_run_time` 15 min one-shot and
   24 h long-lived, no default `max_spend`, `idle_pause_s` 10 min — per-agent values under phase 2's
   installation default and maximum, the agent's winning for an agent. The meta assistant's own
   200-steps-per-input figure is M15's and is deliberately **not** written here.
3. **Permission declarations** (section 3; P3S-3, C78 on M05's side). The same `ActionSpec` shape as
   M05: viewer reads; builder edits and publishes; operator runs; admin for lock takeover. Design 6.1's
   role table is followed rather than extended.
4. **Reviewer-agent assertions pin a version** (section 3 *Tests*; P3S-11). The reviewer's published
   version **at test creation**, re-pinned when the test is edited. Closes OQ 4.
5. **Stop and long-lived runs** (section 3; P3S-12). `stopAgent` without `cancel_running` lets the
   current input finish; further input is refused with M09's `run.not_accepting_input`, and the run ends
   when its queue drains. Closes OQ 5. No code is added to section 5.
6. **Test snapshots are kept** (P3S-13). Removal is decided with M9's retention in phase 4. Closes OQ 7.
7. **Minted credentials** (section 8; P3S-14). Every phase 3 built-in kind is brokered, so no phase 3
   built-in uses a minted credential. M10's `BoxSpec.minted` and M03's minting are still built and
   tested in this phase, exercised by tools that call `mintRunCredential` and by the OAuth access-token
   path; git in phase 6 is the first thing that depends on them. The phase 3 exit check does not.
8. **The kernel types this module uses** (sections 2, 3 *Tests*; P3S-20, C86). `AgentVersionRef` is the
   kernel's `DefinitionVersionRef` with `kind="agent"`, and `agent_tests` holds the kernel's shared test
   format (`TestCase`, `Assertion`, `evaluate`) rather than a format of its own. Recorded here; closed
   in rules.md only when P3-0a's kernel release lands.

## Amendments (2026-11-18, oaf-kernel#169 and oaf-kernel#173)

Written from the M06 kernel types, fake and suite (oaf-kernel#169) and the internal declarations
(oaf-kernel#173).

1. **Section 7 absorbs the suite's extra tests** (oaf-kernel#169 `EXTRA_TESTS`): the twelve names
   marked *amended 2026-11-18* above, seven from its first review round and five from its second. Each
   holds the real module to a rule the review of the fake found missing.
2. **Publish and assistant test runs freeze the approved snapshot** (section 3; R26). An approved
   `publishAgent` freezes the draft as approved: a draft that moves while the publish runs is refused
   with `pending_action.changed_since_approval`, and a lock lost mid-publish with `agent.locked`. An
   approved `startAgentTestRun` freezes the approved draft, so a person's concurrent edit does not reach
   that test run.
3. **A copy owns its knowledge set** (section 3 `copyAgent`). Deleting the original does not reach the
   copy's knowledge.
4. **A run scope with `agent_id` None grants no agent access** (section 2 *Callers* table; R13). Such a
   run reaches no thread, note or published-version lookup of any agent.
5. **`get_test_snapshot`** (section 2): the internal declaration `AgentsInternalV1.get_test_snapshot`,
   its callers and kinds as in the table, error `agent.version_not_found` (oaf-kernel#173 ruling 1). A
   `session` or `api_key` reads a snapshot only with read access to its agent.

## Amendments (2026-11-18, oaf-kernel#175)

1. **One-shot or long-lived, and the idle pause, are frozen** (section 2). `FrozenAgent.long_lived`
   (default false) and `AgentLimits.idle_pause_s` (always set, default 600 s) carry design 6.6's choice and
   P3S-10's default into the definition M9 reads at `startRun`. Both are additive: a stored version
   without them reads back one-shot with the 600 s pause. Section 7 gains one name.
2. **Older readers keep working** (oaf-kernel#178 review round 2). `long_lived` and `idle_pause_s` are
   serialised only when they differ from their defaults; a definition that uses them is refused by an
   older reader rather than misread.

## Phase 4 start amendments (2026-11-18, glue#81)

1. Open question 7 (test snapshot removal) ruled: P4S-33, the same retention rule as M08's test snapshots
   (P4S-13). M9's retention sweep removes a snapshot once no test or test result inside the run retention
   period refers to it. No new operation.
2. **Thread keys are namespaced per API key** (oaf-api#481, oaf-api#50; supersedes phase 3 plan Gap 16,
   which answered `thread.not_found`, and the slice rule above that an API key acts as the user who created
   it). A thread opened through an API key belongs to **that key**: a second key naming the same
   `thread_key` gets a new, empty thread of its own, with no shared history and an answer identical whether
   or not another caller used the key. **An API key reaches only the threads it created**, never its
   creating user's UI threads, through `listThreads`, `listThreadMessages` and `load_conversation`.
   Tests `test_opening_a_key_says_nothing_about_another_callers_use_of_it` and
   `test_api_threads_with_different_keys_never_share_history`.
3. **A run reaches only its own thread** (R13; README A173): the `thread_messages` wall and read policy
   compare the thread against M1's `oaf.current_run_thread()`, so a run reads every turn of the thread its
   recorded scope names and writes only under its own run id into it, in SQL as well as in the service.

## Amendments (2026-11-20, OpenAgenticFramework#389)

oaf-api#548 built phase 3's publish and dropped slice 2's refusal of a write/act tool whose use left
`approval_off` false. The refusal belonged to slice 2 and never to the full publish — publish cannot
know whether a run will see untrusted input — so the code is right and this contract was the stale
copy: a builder reading *Publish in slice 2* would have put the refusal back. Ruling **P4S-43**.

What S10-5 required to be undone before phase 3 was the **deferral**, "before any untrusted trigger
starts these agents". The refusal was one of the three bounds that made that deferral acceptable
(phase 2 slice plan, Gap G-P: "deferred with `approval_off` required at publish, `max_attempts = 1`,
inline reconcile"). The other two stand, so this **widens an accepted risk** rather than discharging
one, and point 3 is the part a coordinator has to weigh.

1. **A write/act tool publishes with approval on** (section 3 *Publish* and *Publish in slice 2*).
   Publish freezes `approval_off` and `safe_after_untrusted` as the draft gives them, both default
   false (design 6.5: approval is on by default), and refuses neither value. `agent.setting_unsupported`
   keeps every other setting it refuses — child agents, knowledge, memory, a fallback list, a `files.*`
   or `git.*` tool with no `git` setting, a bound connection that is not the `git` one,
   `memory.conversation` on an engine without it — and is not raised for either approval setting.
2. **One gate, and it is at run time** (section 3; M07 rule 4; M09 section 2 *Operation ledger*).
   `M09.beginOperation` evaluates `M05.ApprovalPolicy.approval_required(tool, use,
   run.untrusted_input_seen)` over the frozen settings and, when that answers true, answers
   `await_approval` and creates the `tool_approval` pending action itself. M06 stores and freezes the
   settings and decides nothing about them. The gate itself is not new (phase 2 built it, and the
   diagnostic pseudo-tools already pass it); what phase 3 Task 5d adds is the gate reading a **frozen
   agent's** per-tool settings and the run's untrusted marking.
3. **What the window is, until Task 5d** (section 3 *Publish in slice 2*; section 8). The rest of
   S10-5 stands: a slice run has `max_attempts = 1`, makes no `beginOperation` call, and so makes a
   write/act call whatever either setting says. Between oaf-api#548 and Task 5d an agent may therefore
   be published asking for approval and run without one. The act is bounded as S10-5 bounded it — one
   repository, the run's own branch, no deletion and no merge — but the agent no longer **declares**
   that it acts unattended, so that declaration is no longer available as evidence, and only Task 5d
   closes the window. Whether slice agents should keep running in it is the coordinator's call, not
   this contract's.
4. **Section 7** gains `test_publish_admits_a_write_act_tool_with_approval_on`, whose negative control
   is a tool published with `approval_off: true`: both publish, so neither value is a refusal.

## Amendments (2026-11-25, oaf-api#582)

1. **The assistant's confirmed publish takes the user's lock when no other user holds it** (section 3).
   The live-lease requirement is not dropped: another user's live lock is still `agent.locked`, and the
   kernel lock rule (a lapsed lease may be acquired by anyone) decides the take.
2. **`get_test_snapshot` admits the assistant's run credential for its own test snapshot** (section 2):
   `agent.test` on the snapshot's agent, decided by M1 for the on-behalf-of user, so it reads nothing that
   user could not test. Any other refusal is `agent.version_not_found`. A test run's own credential is
   checked as before.
3. **The test-run approval is used only after M9 starts the run** (section 3), keyed on the approval so
   one approval starts at most one run.

## Amendments (2026-11-25, oaf-api#587)

1. **An output schema is met by native structured output or by a forced tool call** (section 3
   *Publish*). When an agent has an `output_schema` and a model that may answer does not declare
   `structured_output_native`, publish and test runs accept the kernel's forced tool call, whose input
   schema is the output schema (ADR 0001 rule 4, `run_structured`). Only a model with neither native
   structured output nor tool calling is `agent.model_lacks_capability`.
2. **The output is validated against the schema either way**: one repair turn, then
   `llm.structured_output_invalid`, which the engine reports as `engine.output_invalid`. Nothing
   unvalidated reaches `run.output.produced`, so the guarantee does not depend on the mode.
3. **Which mode runs is the engine's.** An engine may use the native mode where the model has it. The
   minimal engine always uses the forced tool call, because the box knows no model capabilities, so
   today a model with an output schema needs tool calling at run time. Every catalogue model marked
   `structured_output_native` also has `tools`, so none passes publish and then fails the call.

## Amendments (2026-11-26, oaf-api#602)

Measured on main 338fa58 and reported from a tester build (oaf-ui#112):

- `renewAgentLock` and `releaseAgentLock` asked `agent.read` before `agent.edit`. The assistant's run
  serving either one is admitted only to `agent.edit`, so every renewal and release it made was
  `agent.not_found`. The shipped prompt told it to release the lock when done.
- Only a person's screen renewed the lease, every 30 s, and since oaf-ui#113 viewing a draft renews
  nothing. So an assistant draft write after an approval wait longer than the 120 s lease was
  `agent.lock_not_held`. So was one made after its user pressed Done (`releaseAgentLock`), because the
  two are one lock holder.

1. **The assistant's draft writes take the lock**, as its confirmed publish already does (amendment
   2026-11-25, oaf-api#582). `updateAgentDraft` from `run (on-behalf-of)` takes a free, lapsed or own
   lock for the on-behalf-of user in the write's transaction (`decide_acquire`), audited as
   `agents.lock.acquired` when newly taken, and rolled back with a refused write. So it never answers
   `agent.lock_not_held`. Another user's live lock still refuses it with `agent.locked` (details:
   holder), and nothing is written. The lock holder is unchanged: the on-behalf-of user, so the
   assistant and that user remain one holder, serialised by `If-Match`.
2. **The three lock operations check `agent.edit` first**, and `agent.read` only to word a refusal,
   as `acquireAgentLock` already did.
3. A confirmed publish refused `agent.locked` uses up nothing, so the same approval works once the
   other person is done.
4. **Section 7** gains, from `run (on-behalf-of)`:
   - `test_the_assistant_renews_and_releases_the_lock_it_holds`
   - `test_a_person_viewing_the_agent_does_not_stop_the_assistant_editing_and_publishing`, with
     waits longer than the lease between the edit, the approval and the publish
   - `test_the_users_done_no_longer_breaks_the_assistants_next_write`
   - `test_another_person_editing_blocks_the_assistant_with_a_clear_refusal`

## Amendments (2026-11-27, OpenAgenticFramework#573)

Measured on a live assistant build (the owner's "RSS News Digest", 2026-11-27): the agent ended with no
model, so it could not answer. The tenant had no `new_agent_model`, so `createAgent` stored none, and
the assistant had to type the model itself. Its four `updateAgentDraft` attempts were a provider id
with two characters dropped (twice, `request.bad_id`), a `model` object with a wrong field name
(`request.validation` 422), and a write with no `model`. Each refusal reached the model as a bare code
with no hint of the right value, and it gave up. A well-formed provider id that names no provider of
the tenant was not refused at all: the draft stored it and only publish found out.

1. **A new agent gets a model whenever the tenant's assistant has one** (section 3, `createAgent`). Its
   model is M4's `new_agent_model`; when that is unset, M4's `assistant_model`, the model the tenant's
   assistant runs on. The person can change it like any draft field. M04 requires both to be tool-capable;
   `setModelDefaults` does not check that today, so this module does not rely on it. `new_agent_model` comes first because it is the tenant's own choice for new
   agents; the assistant's model fills only the gap, so an agent built by the assistant on a tenant
   whose assistant works never starts without a model. This holds for every caller, not only the
   assistant: a person creating an agent on the same tenant had the same gap.
2. **A draft's `model` must name a model M4 knows** (section 3, `updateAgentDraft`). A non-null `model`
   that differs from the draft's stored one is checked with `M04.get_model`, as the person (R20). A
   provider id that is malformed or names no provider of the tenant, or a model its catalogue does not
   list, is `request.validation` with status 400 (the request schema's own refusal is 422), nothing is written, and the details say how to correct it:
   `{field: "model", reason: "provider_not_found" | "model_not_found", expected_fields:
   ["provider_id", "model_name"], providers: [{id, name}]}`, at most 20 of the tenant's providers the
   person can read. A malformed id answers this refusal and not `request.bad_id`, so the caller is
   told which providers exist rather than only that the id was wrong. A `model` equal to the stored one
   is not checked, so a draft whose provider was removed later can still save its other fields; publish
   refuses it as before. `null` clears the model, as before.
3. **A `model` object of the wrong shape** stays the request schema's `request.validation` (422). The
   assistant's `agents.update_draft` tool checks the shape before any call and names the two fields, and
   turns the refusal of point 2 into a message listing the providers, so the model can correct itself
   (M15 section 3; the tool, not this module, writes that message).
4. **Section 7** gains:
   - `test_a_new_agent_takes_the_assistant_model_when_no_new_agent_default_is_set`
   - `test_the_new_agent_default_wins_over_the_assistant_model`
   - `test_a_draft_model_naming_an_unknown_provider_is_refused_with_the_providers`
   - `test_a_draft_model_with_a_malformed_provider_id_is_refused_with_the_providers`
   - `test_a_draft_model_unknown_to_the_catalogue_is_refused`
   - `test_an_unchanged_stale_model_does_not_block_saving_other_fields`

## Amendments (2026-11-27, OpenAgenticFramework#593)

Reported by the beta tester on his first agent (2026-11-27): an agent built to "summarise today's
feed" has no way to run without being sent some text, because the only way to start one from the agent
page is Chat, and section 2 refuses an agent run whose input is empty. Nor can an agent say what input
it does need, so a page cannot ask for exactly that: the agent has an output schema and examples, and
nothing that describes its input.

1. **An agent may declare its input** (section 1 `agents`, section 2 `FrozenAgent`, section 3
   `updateAgentDraft` and `Agent`). The draft gains `input_schema: dict | None` (default `None`),
   frozen into the version with the rest of the definition, as `output_schema` is. A non-null value is
   a JSON Schema (draft 2020-12) whose top-level `type` is `"object"`, at most 64 KiB as compact JSON.
   `updateAgentDraft` refuses anything else, or a schema that does not compile, with
   `request.validation` (status 400) and details `{field: "input_schema", reason}`; nothing is written.
   `null` clears it. The kernel's `FrozenAgent.input_schema` is **written only when it is not null**,
   the rule `long_lived` follows (oaf-kernel#178), so a dependent pinned to a kernel from before the
   field still reads every version without one. **A version with one** is read only by a dependent on
   the kernel minor that has the field, so the rollout is ordered: the kernel minor, then every reader
   of `get_frozen` and `get_test_snapshot` (`oaf-orchestrator`, `oaf-engines`, `oaf-api`) pinned to it,
   and only then does `oaf-api`'s `updateAgentDraft` admit a non-null `input_schema`; until then it
   refuses one with `agent.setting_unsupported`. **References** in the schema are local only:
   `updateAgentDraft` refuses a schema with `$id`, `$anchor`, `$dynamicAnchor`, `$dynamicRef` or
   `$vocabulary` anywhere, with `$schema` anywhere but the root, or with a root `$schema` other than
   `https://json-schema.org/draft/2020-12/schema` (the dialect is always 2020-12), or a `$ref` that is not a JSON Pointer fragment (`#` or `#/…`), or one that does not
   resolve inside the schema itself; publish checks the same again before it freezes. No validator
   resolves anything outside the schema, so validation never reaches the network.
2. **An agent with no `input_schema` may be run with no input.** `startRun` with `input` omitted, or
   `{}`, starts the run (M09 treats an omitted `input` as `{}`). The rest of section 2's rule stands:
   `message`, when present, must be a string, and every other key is rendered as the JSON block.
3. **An agent with an `input_schema` is run only with an input that meets it.** At every start of the
   run (`startRun`, `start_triggered_run`, a workflow agent node, a child start, a test run), M9
   validates the input (an omitted one as `{}`) against the schema of the version or test snapshot it
   starts. A failure is `request.validation` (status 400) with details `{field: "input", errors:
   [{path, reason}]}`, at most 20 errors, and no run is created; a triggered start records it as M11
   records any refused start. If the validator itself fails rather than reporting a mismatch (which
   point 1's checks exist to prevent), the start is refused with `platform.unavailable`, no run is
   created, and the failure is logged with the agent version. Section 2's rule applies on top of the schema: `message`, when present,
   must be a string whatever the schema says, and is still the user turn. Chat sends
   `{message}`, so Chat to an agent whose schema refuses that input is refused like any other.
4. **The user turn of an empty input** (M07). An input with no other key and either no `message` or a
   `message` that is empty or only whitespace is rendered as the fixed platform text `Run your task.` and nothing else, so
   the model always receives a non-empty user turn. That text is the platform's, not input: the run's
   stored `input` stays as sent, and the schema is never checked against it. A thread stores that turn's text as it stores any
   user turn (section 2 *Threads*).
5. **`startAgentTestRun`** keeps `input` required in its request; `{}` is admitted for a draft with no
   `input_schema`, and point 3 applies against the snapshot's schema.
6. **Not changed:** who may start a run (M09 `startRun`, its credential kinds and M01's permission),
   and a long-lived run's later inputs (`send_input`), which this amendment does not validate.
7. **Section 7** gains:
   - `test_an_agent_with_no_input_schema_runs_with_no_input`
   - `test_an_omitted_input_is_the_empty_input`
   - `test_an_input_that_does_not_meet_the_input_schema_is_refused_with_its_errors`
   - `test_the_input_schema_is_checked_on_every_start_path` — one case each for `startRun`,
     `start_triggered_run`, a workflow agent node, a child start and `startAgentTestRun`; each refuses
     the same invalid input and creates no run
   - `test_an_empty_input_is_admitted_when_the_input_schema_accepts_it`
   - `test_a_non_string_message_is_refused_even_when_the_input_schema_admits_it`
   - `test_an_input_schema_whose_top_level_is_not_an_object_is_refused`
   - `test_an_input_schema_with_a_non_local_ref_is_refused`
   - `test_a_version_without_an_input_schema_is_frozen_without_the_field`
   - `test_an_empty_input_is_rendered_as_the_platform_user_turn` — also for a blank `message`
   - `test_an_input_schema_naming_another_dialect_is_refused`

## Amendments (2026-11-27, OpenAgenticFramework#597)

Owner decision (the maintainer, 2026-11-27): change a published agent without taking it offline.

1. **The draft is always writable** (section 3 *Changing a published agent*): every draft write and the
   edit lock are admitted on a published agent; `agent.published_read_only` is answered by no operation
   and stays in section 5 for older clients. Withdraws
   `test_knowledge_source_cannot_be_removed_from_a_published_agent` and
   `test_published_agent_is_read_only`.
2. **Nothing live reads the draft**, now a rule with its own test.
3. **`publishAgent` on a published agent** makes version `max + 1` live and moves the entry points with
   `M11.set_triggers_enabled_for`; no M11 change (it is today's republish, without the stop between).
4. **`rollbackAgent`** (`agent.publish`, session and api_key) makes any other retained version live (earlier or later), re-checking
   its connections for the caller; audited `agents.agent.rolled_back`, event
   `agents.version.rolled_back`; the draft is untouched.
5. **`Agent.first_published_at`** and **`Agent.unpublished_changes`**; `agent_versions.content_hash`.
   M15 reads `first_published_at` for "never published" (M15 *A first build*) and for the undo of a
   create, which is refused once the agent **has ever been** published, stopped or not.
6. **Review round 1:** each entry-point move sends the version current at the call, under the row
   lock, so overlapping publishes, roll backs and stops cannot leave the entry points on an older
   version; a roll back to the current version re-sends the move (the repair); the backfill of
   `first_published_at` is complete because no release deletes a single version.
7. **Section 7**: six names. **Rollout:** one order for all of OpenAgenticFramework#597, M09's (M09 *Amendments (2026-11-27,
   OpenAgenticFramework#597)* item 4): `oaf-kernel`, `oaf-box`, then `oaf-api`, where
   making a published target's draft writable ships **in the same release** as the write-boundary
   refusal, so there is no release in which a risky edit of an ever-published target is admitted
   unasked; then `oaf-orchestrator` (the gate); then `oaf-ui`.

**Risk classification and the publish diff (amended 2026-11-27, OpenAgenticFramework#597, owner decision).**
`classify_change` (section 2) applies M09's `CHANGE_RISK` to a proposed assistant draft edit and keeps no
copy of it; it answers the changed elements, whether each is outside the allowlist, and whether the agent
has ever been published. **It is also enforced here, at the write** (M09 *Changing a target that
has been published*): an assistant draft write to a agent that has ever been published, whose change
classified in the write's own transaction is outside the allowlist, is admitted only with the ledger key
(`Idempotency-Key`) of a gate entry of the same run approved by a person or by the workspace setting
(`M09.get_operation` under the run's credential, then its `tool_approval`), bound to this write as M09
says (same target, the classified revision equal to `If-Match`, every changed element set to the same
value the card showed, entry not completed; or the entry's `waived_by: setting` record); otherwise `agent.change_needs_approval` (409),
nothing written. The `change_diff` this module renders for a publish `assistant_change` is the
draft against the **last published version** -- the live one, or for a stopped target the version that was live
when it stopped (`last_live_version`, which a stop keeps
and a roll back or publish moves; with roll back it is not always the highest number) -- and against nothing only for a target never
published, so a person republishing a stopped target sees what changed since it last ran, the elements outside the
allowlist marked.

## Amendments (2026-11-27, OpenAgenticFramework#598)

M05 *Amendments (2026-11-27, OpenAgenticFramework#598)* lets an agent call web APIs: part B imports an
API as tools (a curated catalogue, GitHub first, or a description), part A is the existing web tools
(`web.fetch`, `http.get`, `http.request`) as the fallback. This module's share is the agent's
**allowed hosts** and what publish checks. Nothing here changes a draft field's shape; the allowed
hosts field already exists (6.10, C41) and is frozen into each version.

### Part B: imported tools at publish

1. **A catalogue tool with no connection** (a pinned descriptor with `source = "openapi"`, a
   `catalogue_entry` and no `connection_kind`): publish records the descriptor's
   `http_call.server_host` in the frozen version's new field **`catalogue_hosts`** (once, and only
   when it is not already one of the draft's own `allowed_hosts`). The draft's field is not written:
   the profile shows the host as *from the `<title>` API*, and it leaves the next version when no
   pinned tool of that entry remains. This is what *trusted by default* means for an agent: the
   builder allows nothing by hand.
   **A catalogue host reaches only its own tools.** M9 writes the engine spec's `allowed_hosts` as
   the union of both lists, so M10 binds a `free.<host>` route for each exactly as today and needs
   no change; the engine spec also carries `catalogue_hosts`, and the box library hands a route of
   a host that is only in `catalogue_hosts` to the pinned imported tools whose
   `http_call.server_host` is that host, **never** to `web.fetch`, `http.get`, `http.request` or
   `rss.read`, which reach only the draft's own `allowed_hosts`. So adding the GitHub entry does not
   let the agent's `http.request` write to `api.github.com`. The route carries no credential, so the
   worst a box that bypasses the library can do on it is an unauthenticated request to a public host
   an admin trusts; that is the stated limit.
2. **A catalogue entry the workspace turned off.** Publish refuses a draft that pins any tool whose
   `catalogue_entry` is off (`agent.catalogue_entry_disabled`, read from M05 at publish), so no new
   version gets its host. A version already published keeps its frozen hosts and pins (P3S-8).
3. **A document-import tool with no connection** (`catalogue_entry` null): its `server_host` must be
   in the draft's own `allowed_hosts`, or publish refuses with `agent.tool_host_not_allowed` naming
   the host. A description a builder supplied is not trusted by default.
4. **An imported tool with a connection** binds that connection as every connection tool does
   (`M05.check_usable` at publish), and runs on M05's import route, not on an allowed host, so it
   needs no allowed host (the connection's `secret_hosts` bind it, R29).
5. **Test runs** freeze the same hosts as publish would, by the same three rules, so a test run of a
   draft behaves as its version will.

### Part A: allowed hosts for the web tools

6. **The web tools reach exactly the frozen `allowed_hosts`** (C41): a host is a plain lowercase DNS
   name, never a scheme, port, path, IP literal or platform name (`agent.allowed_host_invalid` at the
   write and again at publish), and each becomes the credential-free route `free.<host>`, under M10's
   address check on the resolved address. An operator's egress allowlist admits a private range for a
   tenant and route kind `credential_free` (R30); nothing else widens the list.
7. **The assistant may set `allowed_hosts` on a draft** (ruled on oaf-box#60, written here as the
   contract): from the assistant's own `run (on-behalf-of)` with source `assistant` only (any other
   `run` is `auth.forbidden`, audited `agents.allowed_hosts.change_refused`); every host it adds is
   audited; and a host the agent's **published version lacks** is refused
   (`agent.confirmation_required` with details `{field: "allowed_hosts", version}`, audited
   `agents.allowed_hosts.widen_refused`), so a live agent's reach widens only through a person. On a
   never-published agent the hosts take effect only through the test-run or publish card, whose
   `approval_view` diff lists them. That is the fallback's path: the assistant adds `web.fetch` or
   `http.get` and the host it needs, and says which host it added.
8. **Section 7** gains:
   - `test_publish_records_a_public_catalogue_tools_host_in_catalogue_hosts_only`
   - `test_web_tools_get_no_route_for_a_host_only_in_catalogue_hosts` (negative control; run in `oaf-box`)
   - `test_publish_refuses_a_tool_of_a_catalogue_entry_turned_off`
   - `test_publish_refuses_a_document_import_tool_whose_host_is_not_allowed` (negative control for rule 1)
   - `test_connection_backed_imported_tool_needs_no_allowed_host`
   - `test_assistant_adding_a_host_the_published_version_lacks_is_confirmation_required`
   - `test_approval_view_lists_the_allowed_hosts_a_version_would_freeze`

## Amendments (2026-11-28, OpenAgenticFramework#601)

Owner decision (the maintainer, 2026-11-28): an agent's input fields may have default values, and a run that
arrives without a value gets the default. The beta tester's star checker takes an `org`. Run from an
empty Run click, a schedule or a webhook, it has to use `SemClone` without anyone typing it.

1. **Input defaults** (amends *Amendments (2026-11-27, OpenAgenticFramework#593)* points 3 and 4). A
   property in the top level of `input_schema.properties` may carry a JSON Schema `default`. At every
   start named in point 3 of that amendment, M9 fills in the input **before it validates it**: each
   top-level property that has a `default` and whose key is **absent** from the input (an omitted
   input counts as `{}`) gets a copy of that default. A key that is present is never replaced, even when its value is `null`,
   `""` or `[]`. Defaults below the top level are annotations only and are not applied. `message` is
   filled like any other key.
2. **The filled input is the input.** It is what is validated, what is stored as the run's `input`, and
   what the engine renders (section 2), so the run shows which value it used. Point 4's "the run's
   stored `input` stays as sent" now means as sent plus the filled defaults. The empty-input rule
   (point 4) is applied after the fill: an input that a default filled is not empty.
3. **A default is not checked when it is saved.** `updateAgentDraft` checks the schema as point 1 of
   that amendment says and nothing more. A default that does not meet its own property fails at
   start, as any input does, with `request.validation` and its `path`. A page that writes defaults
   should check each one against its field's type before it saves.
4. **One rule, in the kernel.** `apply_input_defaults(input_schema, input) -> dict`, next to
   `agent_input_errors`, returns a new dict and never mutates either argument. Every M9 start path
   and the test run call it, so no path fills differently. With no `input_schema`, the input is
   returned unchanged.
5. **Not changed:** a long-lived run's later inputs (`send_input`), which are not validated, are not
   filled either. Who may start a run is unchanged.
6. **Rollout:** the kernel minor with `apply_input_defaults`, then `oaf-orchestrator` pinned to it.
   Until then a default is only an annotation that a page can pre-fill. That is safe, because a run
   is filled by no one and validated as before.
7. **Section 7** gains:
   - `test_a_missing_input_field_takes_its_default_before_the_check`
   - `test_a_present_input_field_is_never_replaced_by_its_default` (also `null` and `""`)
   - `test_the_stored_run_input_carries_the_filled_defaults`
   - `test_defaults_fill_on_every_start_path` (one case each for `startRun`, `start_triggered_run`,
     a workflow agent node, a child start and `startAgentTestRun`)
   - `test_a_default_below_the_top_level_is_not_applied`
   - `test_apply_input_defaults_mutates_neither_argument`

## Amendments (2026-11-29, OpenAgenticFramework#671)

1. `publishAgent`, `rollbackAgent` and `startAgentTestRun` pass the agent as `check_usable`'s target (M05
   *Amendments (2026-11-29, OpenAgenticFramework#671)* item 6): `connection.use_forbidden`, then
   `connection.not_assigned`. Nothing else here changes in slice 1.
2. **Section 7** gains `test_publish_and_test_run_refuse_a_connection_not_assigned_to_the_agent`.

## Amendments (2026-12-09, OpenAgenticFramework#33)

1. **A frozen version's generation is backfilled after the release step, never by a migration.** When
   OpenAgenticFramework#34 has `FrozenAgent` and its test snapshot record a release generation, a
   version frozen before that column existed needs a value. The migration that adds the column leaves
   it to a step that runs after `oaf-release-record` in `migrate-api` (M05 *Amendments (2026-12-09,
   OpenAgenticFramework#33)* points 2 and 3), because on an existing install no generation row exists
   until the migrations have run. Nothing else in this contract changes on this date.

## Amendments (2026-12-09, OpenAgenticFramework#34)

**Who is affected, and why now.** Every customer who upgrades an install with published agents. A
frozen version pins its tools (section 2, `FrozenAgent`) and names an engine id and version, but records
no image: the image came from whatever release was running. So an upgrade changed what a published agent
ran, and a version's pinned package could meet an image built for another box (`CodeMismatch`). The owner
ruled on OpenAgenticFramework#34: the old keeps running. Moving a version forward is
OpenAgenticFramework#35 and is not designed here. Ruling **U6-11**.

1. **`FrozenAgent` records the release generation it was frozen against** (section 2; section 1
   `agent_versions` and `agent_test_snapshots`). `FrozenAgent.release_generation: str | None`
   (`sha256:<64 lower-case hex>`), immutable with the rest of the object. One identifier names that
   release's engine descriptors and its `oaf` package digests together (M05 *Amendments (2026-12-09,
   OpenAgenticFramework#33)* point 1), so the object needs no image digest of its own.
   - **Set from one read.** `publishAgent` and `freeze_draft_for_test` read
     `M05.current_release_generation` once, check the draft's engine and settings against that
     generation's descriptors with `M07.get_engine_in` and `M07.validate_settings`, and record the same
     generation. The check and the record cannot name two releases. This replaces M07 *Amendments
     (2026-12-09, OpenAgenticFramework#33)* point 1's use of the descriptor file for checking a draft.
   - **`None` is never served.** It exists only between the migration that adds the column and the
     backfill below, while no service runs. `get_frozen` and `get_test_snapshot` answer
     `platform.internal` for a row that still has none, so a missed backfill fails loudly instead of
     falling back to the current release.
2. **The backfill** (M05 *Amendments (2026-12-09, OpenAgenticFramework#33)* point 3; this module's
   *Amendments (2026-12-09, OpenAgenticFramework#33)*). `oaf-frozen-generation-backfill` runs in
   `migrate-api` after `oaf-release-record`. In one transaction it writes the current generation on every
   `agent_versions`, `agent_test_snapshots`, `workflow_versions` and `workflow_test_snapshots` row whose
   `release_generation` is null, and prints `frozen generation backfill: <n> rows -> <generation>`. A
   second run finds nothing and prints `0 rows`. It exits non-zero when no generation is current, so no
   service starts.
   - **What the backfill value means.** Those versions were published before any generation was stored,
     and every run of them has used the image of whichever release was running. Nothing records which
     image an older release gave them, so the best value that exists is the release they are upgraded
     into: the image their runs would get today anyway. From then on they stay on it.
   - **The limit, stated plainly.** Such a version may have pinned an `oaf` package digest its backfilled
     generation does not list. It keeps that digest (M09, same date, point 3), so if that package was
     built for an older box it fails as it would without this amendment. Re-pinning it would change a
     published version, which only OpenAgenticFramework#35's migration may do. Versions published from
     this amendment on do not have this gap.
3. **A run of a frozen version or snapshot uses that generation**, the old image and the old digests,
   for as long as the version can start (M09 *Amendments (2026-12-09, OpenAgenticFramework#34)*). A newer
   current generation changes nothing for it. This holds for runs started by a trigger, a schedule, a
   webhook, a published workflow that pins the version and a parked conversation. One exception: a run
   that already had a generation before this amendment keeps that one (M09, same date, point 4),
   because its pins were resolved against it.
4. **What this does not change.** No operation moves a version to another generation; that is #35.
   Nothing is deleted: a generation that a version names stays stored (M05 *Amendments (2026-12-09,
   OpenAgenticFramework#33)* point 6). Drafts are not frozen and keep checking against the current
   generation.
5. **Section 7 gains four names**, the last two negative controls:
   - `test_publish_records_the_current_generation_and_checks_the_draft_against_it`;
   - `test_a_test_snapshot_records_the_current_generation`;
   - `test_a_version_published_before_an_upgrade_keeps_its_generation_after_it`: publish on one
     generation, record a second as current, and `get_frozen` still answers the first;
   - `test_a_frozen_row_without_a_generation_is_platform_internal_not_the_current_one`.
6. **What must be added.** `oaf-kernel`: `FrozenAgent.release_generation` (a minor). `oaf-api`: the
   column on both tables, `publishAgent` and `freeze_draft_for_test` recording it, the backfill step
   (which also covers M08's two tables), and the section 7 names with 0 skipped. Glue: the compose
   generator runs the backfill at the end of `migrate-api`, after `oaf-release-record`. No change in
   `oaf-box`, `oaf-engines` or the broker.

## Amendments (2026-12-10, OpenAgenticFramework#35)

**Who is affected, and why now.** Every customer with published agents on an install that has been
upgraded. *Amendments (2026-12-09, OpenAgenticFramework#34)* keeps a published version on the release
generation it was frozen against, so an upgrade never changes it. Nothing yet lets a person move it
forward on purpose, so an agent stays on an old engine and old platform tools for as long as it
exists, and its generation can never be collected. Owner decision on OpenAgenticFramework#35: offer a
migration path while the old generation keeps running. Ruling **U6-12**.

1. **`migrateAgentGeneration` makes a new version from a published one, frozen against a newer
   generation** (section 2, section 3). `POST /v1/agents/{agent_id}/versions/{version}/migrate`, body
   `If-Match` (the agent's ETag, as `publishAgent`), `{target_generation?, override_failing_tests?:
   {reason}, approved_action_id?}`, answers 201 `AgentVersion`, the next version.
   - **The target.** `target_generation` names a stored generation; omitted, it is the current one
     (`M05.current_release_generation`). It must be newer than the source version's generation, by
     `recorded_at`; the same or an older one is `request.validation` (field `target_generation`). A
     name that is not stored is `request.validation` too: the caller named it, so it is input, not a
     stored reference.
   - **What moves.** The source version's frozen definition, never the draft. The engine id stays;
     the engine version becomes the target generation's newest version of that engine id
     (`M07.list_engines_in`), as a quick agent's minimal engine is picked (M08 P4S-39). Each `oaf`
     tool pin is re-pinned to the version and digest the target lists for that package. Every other
     pin, the configuration and the examples are copied as they are.
   - **The checks are publish's, against the target.** The new engine version's descriptor validates
     the settings (`M07.validate_settings`), and each re-pinned tool must exist in the target's copy
     at the pinned schema version. The confirmation from `run (on-behalf-of)` is `publishAgent`'s.
   - **Tests run against the migrated definition.** The agent's test suite runs against a test
     snapshot of the candidate version, frozen against the target generation, never against the
     source version or the draft. A failing test refuses with `agent.tests_failed`, as for
     `publishAgent`, unless `override_failing_tests` gives a reason. A test failure is not a missing
     piece: the definition can be supplied, it behaves differently. The gap checks run first; a
     migration refused for a missing piece stores no snapshot and runs no test. The candidate's test
     snapshot and results are kept like any publish attempt's, and point 1's *nothing is created*
     means no agent version.
   - **One version at a time.** The version number and the move of the current published version
     are allocated under `publishAgent`'s own lock and `If-Match`, so a migration and a publish
     racing on one agent never share a number: the second answers `agent.stale_draft` and changes
     nothing.
   - **All or nothing, and the refusal names what is missing.** If anything the source uses cannot be
     supplied, nothing is created and the answer is `agent.migration_refused` (409) with details
     `missing`, every gap found, each `{kind, name, detail}`: `kind` is `engine` (the target has no
     version of that engine id), `setting` (the new engine version does not support it; `name` is
     the setting path), `package` (the target lists no copy of that `oaf` package) or `tool` (the
     target's copy has no such tool at that schema version). Every check runs before the answer, so
     one refusal lists every gap, not only the first.
   - **What stays.** The source version is untouched and keeps running: its runs, its parked
     conversations, the workflows that pin it. The new version becomes the agent's current published
     version exactly as a publish makes one, so triggers and entry points move to it. Rolling back
     to the source version is the existing roll back.
   - **Who.** The callers `publishAgent` admits for that agent, with its permission (`agent.publish`).
     Never an operator action and never a platform action: an operator upgrading an install cannot
     move a tenant's agent.
   - **Audited**, success and refusal (`M13.record_audit`, action `agent.generation_migrated` or
     `agent.generation_migration_refused`; details: agent id, source version and generation, target
     generation, the new version on success, the `missing` list on refusal; the actor is the
     context's).
2. **Never automatic.** No release step, migration, backfill, sweep or self-check calls
   `migrateAgentGeneration`. It is the only operation that re-freezes an existing published
   version's definition on another generation; `publishAgent` from a draft freezes against the
   current generation as before.
3. **Which generations M06 still uses** (section 2, internal, for M05's collection):

   ```python
   async def generations_in_use(self, ctx: TenantContext) -> set[str]:
       """Every release_generation named by an agent_versions or agent_test_snapshots row, across the installation."""
   ```

   Kind `service` (oaf-api in-process), installation-wide, never tenant data in the answer: only
   generation digests. A version row that exists can start, so every row counts.
4. **Section 5 gains** `agent.migration_refused`.
5. **Section 7 gains seven names**, the fifth and sixth negative controls:
   - `test_migrate_makes_a_new_version_on_the_target_and_leaves_the_old_one_startable`;
   - `test_a_refused_migration_names_every_missing_piece_and_creates_nothing`: a target that has the
     engine id but whose newest version does not support a setting the source uses, and that lacks a
     tool the source pins; the refusal lists both and no version or snapshot is stored;
   - `test_migration_runs_the_tests_against_the_migrated_definition`: a test that passes on the
     source version and fails on the target's engine version refuses with `agent.tests_failed`;
   - `test_migration_copies_non_oaf_pins_configuration_and_examples_unchanged`;
   - `test_no_upgrade_step_migrates_an_agent`: with a version already frozen on a generation, record a
     newer generation and run the release step and the backfill; that version keeps its generation
     and no version is created (the backfill filling a version that had none is #34's, not a
     migration);
   - `test_migrating_to_the_same_or_an_older_generation_is_refused`;
   - `test_a_migration_racing_a_publish_takes_one_version_number`.
6. **What must be added.** `oaf-api`: the operation and route, `generations_in_use`, the audit
   actions, the error row's catalogue text, and the section 7 names with 0 skipped. `oaf-ui`: an
   entry point on the agent's page, and the `missing` list in words; the screen copy is M16's.
   `oaf-kernel`: the error code. No change in `oaf-box`, `oaf-engines` or the broker.

## Amendments (2026-12-19, OpenAgenticFramework#55)

**Who is affected, and why now.** Anyone who answers **Always for this agent** on a site card (M09
`host_access`, same date). That answer has to outlive the run, and rule 6 says nothing but the frozen
`allowed_hosts` widens the list.

1. **Rule 6 is amended.** The web tools reach the frozen `allowed_hosts` **plus the agent's host
   grants**, under the same address check. A grant is not part of the version: granting needs no
   republish and is not an `assistant_change`. M09 reads the grants when a run starts; a grant added or
   removed takes effect at the next run.
2. **`HostGrant`**: `agent_id`, `host` (a plain lowercase DNS name, the `allowed_hosts` rule), `granted_by`
   (the person who answered), `granted_at`, `from_run_id`. One per (agent, host).
3. **Operations.**
   - `Agents.list_host_grants(ctx, agent_id) -> list[HostGrant]`: who may read the agent.
   - `Agents.revoke_host_grant(ctx, agent_id, host) -> None`: who may edit the agent.
     `agent.host_grant_not_found` (404) when there is none.
   - `AgentsInternalV1.add_host_grant(HostGrantCreate) -> HostGrant`: caller `orchestrator`, kind
     `session` (the person answering the card, so M06's edit-rights check decides). Idempotent on
     (agent, host): a second call returns the first grant.
   Each grant added or removed is audited.
4. **What must be added.** `oaf-kernel`: the models, the operations and the code. `oaf-api`: the
   table, the operations and their routes. Nothing else in this contract changes on this date.
5. **Section 3 rows** for the two public operations (added 2026-12-19). The grants are not paged: one
   row per site, and the agent's page shows them all.

   | Method, path | operationId | Request | Response | Errors | Kinds |
   |---|---|---|---|---|---|
   | GET `/v1/agents/{agent_id}/host-grants` | `listAgentHostGrants` | — | `{items: [HostGrant]}` | `agent.not_found` | session, api_key |
   | DELETE `/v1/agents/{agent_id}/host-grants/{host}` | `revokeAgentHostGrant` | — | 204 | `agent.not_found`, `auth.forbidden`, `agent.host_grant_not_found`, `request.validation` (a host that is not a plain lowercase DNS name) | session, api_key |

## Amendments (2026-12-25, oaf-api#16)

A publish or a roll back that never reached M11 is found and repaired.

1. **The mark.** The write that makes a version live sets `trigger_move_pending_since` on the agent's
   row in the same transaction. M11's answer for the version that is still live clears it.
2. **The repair** sends the live version to M11 again, under the same move lock as a publish. It starts
   when a `session` or an `api_key` that may publish the agent reads the agents, beside that answer and never in its way,
   for a mark older than 30 seconds and at most once every 30 seconds for each caller. A failed repair
   stays marked.
3. **What it cannot do.** It needs a caller's credential, because M11 admits no background job. An agent
   that nobody with the right to publish it reads stays marked. Until the repair, a firing of the old
   version is refused and starts nothing.
4. **An answer about the version's own trigger settings ends it**: M11 has turned the triggers off, and
   only a new publish helps.
5. **Audit**: `agents.triggers.reconciled`.

## Amendments (2026-12-30, oaf-api#128)

**Who is affected, and why now.** Anyone reading a workspace's agent list, and every screen that wants
to offer "the ones I made". oaf-api#128 built two read fields and one filter on `listAgents`, and
section 3's row listed only `state`, `q` and the page, so the API answered more than this contract
described from the day it merged.

1. **`AgentSummary.created_by`**: the actor `createAgent` recorded, a `usr_…` or a `key_…` id, and the
   same value `getAgent` returns for that agent. The id only, never a name or an email: the screen
   resolves it, and a deleted user leaves the id readable rather than the row creatorless.
2. **`AgentSummary.unpublished_changes`**: the rule of *Changing a published agent* item 5, row by row.
   `false` on a draft and on a stopped agent, which have no live version. A row whose live version
   cannot be compared — a version published before its `content_hash` was recorded — answers **`true`**,
   so a list says "unpublished changes" once too often and never once too few, exactly as `getAgent`
   does. Neither field is writable and neither is part of a version.
3. **The `created_by` query parameter** takes `me` or an actor id. It is read with `parse_id`, so a
   malformed value is 400 `request.bad_id` before any row is read, and it is applied **in the statement
   that selects the rows, before paging**, never to the page a statement already returned.
   - **`me` is the calling actor, not the person behind it.** With an `api_key` it means the agents
     made **through that key**, not the agents of the user who owns the key. With a `delegation` it
     means the user who minted it. That is the actor `createAgent` recorded, so `created_by=me` and
     `created_by=<that actor's own id>` answer the same rows.
   - An actor id that matches no row is not a refusal: it answers an empty page, as any filter that
     matches nothing does. The filter only narrows; it never widens what the caller may read, so it
     cannot be used to find out whether an actor exists.
4. **The paging behaviour, stated until oaf-api#131 is done.** `next_cursor` is the row cursor taken
   **before** the read decision, so a page may be short, or empty, while `next_cursor` is not null. A
   caller follows the cursor until it is null and must not read a short or empty page as the end of the
   list. Section 3's row already says the cursor says nothing about the agents the caller may not read;
   this says what that costs a client today.
5. **Section 7 gains three names**, the third a negative control:
   - `test_the_agent_list_carries_the_creator_and_the_unpublished_changes_flag`;
   - `test_created_by_me_is_the_calling_actor_not_the_keys_owner`: the agents made through an API key
     answer under `created_by=me` and under that key's own id, and the key owner's own agents answer
     under neither;
   - `test_a_malformed_created_by_is_refused_before_any_row_is_read`: `request.bad_id`, and no page.
6. **What must be added.** `oaf-api`: the two fields, the filter and its `parse_id` check, and the
   section 7 names with 0 skipped — built by oaf-api#128, which this amendment records. `oaf-ui`: the
   creator on the row and the "mine" filter; the screen copy is M16's.

## Amendments (2026-12-30, oaf-api#129)

**Who is affected, and why now.** Every customer with a published agent on an install that has been
upgraded. *Amendments (2026-12-10, OpenAgenticFramework#35)* gives them `migrateAgentGeneration`, and
nothing tells them a version has somewhere to move to, or whether the move would pass its tests, short
of attempting one. oaf-api#129 built the read that answers it; section 3's `listAgentVersions` and
`listAgentTestResults` rows described neither it nor `snapshot_id`.

1. **`AgentVersionSummary.release_generation`** (nullable): the release generation the version was
   frozen against (*Amendments (2026-12-09, OpenAgenticFramework#34)*). Null on a version published
   before that amendment and not yet backfilled, which is the same null the backfill fills.
2. **`AgentVersionSummary.migration_candidate`**: a `MigrationCandidate` or null.
   `MigrationCandidate {snapshot_id, target_generation, status, tests_passed, tests_failed,
   tests_pending, created_at}`.
   - `target_generation` is the generation the candidate was frozen against, and `snapshot_id` its test
     snapshot.
   - `status` is decided **in this order**: **`outdated`** when `target_generation` is no longer the
     current release generation, else **`pending`** while any test has no result, else **`failed`**
     when any test failed, else **`passed`**. The order is the whole of it: a candidate whose target
     has since been overtaken reads `outdated` whatever its tests said, because passing against a
     generation nobody installs any more is not an answer about moving forward.
   - `tests_passed`, `tests_failed` and `tests_pending` count **the agent's current tests**, not the
     tests that existed when the candidate was frozen. A test added since reads `pending`; a test
     deleted since is counted nowhere. So the three always add up to the agent's test count today, and
     a candidate goes back to `pending` when somebody adds a test.
   - **Read only, and reading it starts nothing**: no test snapshot, no test run, no migration. It
     reports a candidate an earlier migration attempt left behind, and is null where there is none.
     *Amendments (2026-12-10, OpenAgenticFramework#35)* item 2 stands unchanged — nothing automatic
     migrates an agent — and a read of this field is not an exception to it.
3. **For a `delegation` credential `migration_candidate` is always null.** A candidate is a test
   snapshot and its results, and `listAgentTestResults` admits `session` and `api_key` only; a
   delegation reading those counts through a version list would read exactly what that row refuses it.
   The version's own fields, `release_generation` included, are unchanged for a delegation.
4. **`AgentTestResult.snapshot_id`** (nullable): the test snapshot the result was produced against.
   Null for a result recorded before the column. The optional **`snapshot_id` query parameter** on
   `listAgentTestResults` is how a screen reads one candidate's results and no others; omitted, the
   operation answers every result as before. An id that names no snapshot of **this** agent answers an
   empty page, never another agent's results.
5. **Section 7 gains four names**, the last a negative control:
   - `test_a_version_summary_reports_the_candidate_status_and_the_counts_of_todays_tests`;
   - `test_a_candidate_frozen_against_an_overtaken_generation_reads_outdated`: its tests all passed and
     the status is still `outdated`;
   - `test_a_delegation_reads_no_migration_candidate_and_still_reads_the_generation`;
   - `test_reading_a_version_list_creates_no_snapshot_and_starts_no_run`.
6. **What must be added.** `oaf-api`: the three fields, the `snapshot_id` filter and the section 7 names
   with 0 skipped — built by oaf-api#129, which this amendment records. `oaf-ui`: the candidate's state
   on the Versions tab, beside *Make this version live*.
