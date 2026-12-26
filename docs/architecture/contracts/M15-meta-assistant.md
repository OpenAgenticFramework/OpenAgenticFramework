# M15 — Meta assistant (full contract)

| | |
|---|---|
| Module | M15 Meta assistant (`area:meta-assistant`) |
| Repositories (design 8.5) | `oaf-kernel` (this contract, the fake); `oaf-api` (conversations, onboarding profile, undo log, the assistant's frozen definition); `oaf-box`/`oaf-engines` image (the assistant's platform-provided tools, which run in the assistant's box on the minimal engine); `oaf-ui` (Home's assistant place, the split builder view, on M16) |
| Owning phase | 3 (agents) — **full**; 4 (workflows) — **full**, finished at phase 4 start (2026-11-18, glue#81; ruling P4S-34) |
| Design | 6.7; 7.1–7.4; 6.4 (the assistant's model is a tenant default) |
| ADRs implemented | 0001 rule 8 (the assistant is an agent on the minimal engine in a box; its model calls go through the broker), 0003 point 10 and Consequences (assistant-built workflows checked by M08's preview endpoint — phase 4), 0008 point 7 (automatic layout of assistant-built workflows — phase 4) |
| Rulings that bind this module | R5, R10, R12, R14, R17, R19, R20, R22, R25, R26, R32, R33, R38 — the 13 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on** — 8.1: "the public API only (M12), like any outside client; M4 for its own model". Every call below is a public operation reached through M12's gateway, except M04's.

| Operation | Why |
|---|---|
| `M04.get_defaults` | the tenant's default model for the meta assistant (6.4) |
| `M04.get_model` | whether that model supports tool calling (6.7) |
| `M04.listProviders` | "no provider yet" → the provider form (6.7, 7.1) |
| `M09.start_run` | start the assistant's long-lived run: `DefinitionRef(kind="assistant")` with the platform-shipped definition and `conversation_id`, under the user's session; M9 records the on-behalf-of run scope with `M01.record_run_scope` (ruling R12) |
| `M09.sendRunInput` | each user message is the run's next input (6.6 long-lived runs) |
| `M09.list_pending_actions`, `M09.cancel_run` (amended 2026-11-29, OpenAgenticFramework#664; internal calls under the caller's session, like `M09.start_run`) | whether a build that created nothing waits on the person; ending the run of a discarded conversation |
| `M09.createPendingAction` | publish, run on live data, connect an account — always confirmed by a person (6.7); after approval M9 signals the assistant's run, which performs the call (ruling R14) |
| `M09.getRun` / `M09.listRuns` / `M09.listRunEvents` | explain a failed run (6.7); the live log pane |
| M06 public operations: `createAgent`, `getAgent`, `updateAgentDraft`, `acquireAgentLock`, `renewAgentLock`, `releaseAgentLock`, `getAgentVersion`, `listAgents`, `startAgentTestRun` and `publishAgent` (each after a confirmation, with `approved_action_id`) | building and changing agents |
| M05 public operations: `listTools`, `getTool`, `getToolVersion`, `listConnections`, `listConnectionKinds` | choosing tools; finding or asking for a connection |
| M08 public operations (phase 4): `createWorkflow`, `getWorkflow`, `updateWorkflowDraft`, `acquireWorkflowLock`, `renewWorkflowLock`, `releaseWorkflowLock`, `previewExpression`, `checkExpression`, `listNodeKinds`, `listRecipes` (amended 2026-12-03, OpenAgenticFramework#743), `startWorkflowTestRun` and `publishWorkflow` (the last two each after a confirmation) | building workflows |
| `M05.pin_tools` (amended 2026-11-20, oaf-orchestrator#6; an in-process call in `oaf-api`, like `M09.start_run`) | `get_assistant_definition`'s `tool_pins`: the section 3 tools pinned to the newest installed `oaf/assistant`, on a run's first definition only |
| `M13.query_audit` (with the assistant's `run` credential: only its own run's entries, by `request_id`) | `recordAssistantChange` reads the audit entry of the forward call the run just made, to derive the reversal server-side (ruling R19) |
| `deleteAgent`, `updateAgentDraft` (M06); `deleteWorkflow`, `updateWorkflowDraft` (M08, phase 4) | the reversing calls of the undo table, made by `undoAssistantChange` **under the assistant's on-behalf-of scope** narrowed to that one call (rulings R19, R32) |
| `M01.on_behalf_of_undo_context` | the undo's context: the conversation run's on-behalf-of scope (the user's permissions as the ceiling), narrowed to the one derived reversing operation on the one target, audit source `assistant` (fix round 2, ruling R32; an in-process call in `oaf-api`, like `M09.start_run`) |
| `m09_orchestrator.read_run_events(bigint, int)`, `m09_orchestrator.enqueue_event_job(uuid, text)` (M9's own definers) | the `run.*` consumer's credential (event-consumer rule; R33, R38) |
| `M04.listModels`, `M04.listProviders` (amended 2026-11-28, OpenAgenticFramework#653) | the workspace's model catalogue and its providers' ids and names, for the `providers.list_models` tool. Unlike the three M04 rows above, which M15's platform side reads in process for `status`, these are the **public routes through M12's gateway**, called by the assistant's box under the run's on-behalf-of credential, like every other tool |
| `M13.record_audit` | M15's own writes (conversations, profile, undo); the changes the assistant makes are audited by the module that receives the call, with source `assistant` (set in the call context, ruling R5) |

**Credential kinds on the callee side (ruling R20).** Every operation above that the assistant's tools
call lists `run (on-behalf-of)` in its owner's Kinds column. That set — and only it — is the
`allowed_operations` M9 records for the assistant's run (`M01.record_run_scope`, ruling R12). It never
contains `createConnection`, `deleteConnection`, an answer to a pending action, `stopAgent`, or any
operation outside this list.

---

## 1. Owns

Schema `m15_assistant`, tenant tables under ADR 0014's RLS.

| Table | Holds |
|---|---|
| `onboarding_profiles` | per (tenant, user): user type, technical level, goals, `completed`/`skipped`, number of questions asked (at most five), and the one `suggestion` of what to build first (amended 2026-11-27, OpenAgenticFramework#569) |
| `conversations` | per user: mode (`onboarding`, `build_agent`, `change_agent`, `explain`; phase 4: `build_workflow`, `change_workflow`), target (agent, workflow or run id), the assistant run id, state, and `build_without_asking_at` (amended 2026-11-27, OpenAgenticFramework#591: when the conversation's user turned on *Build and publish without asking*; null is off, and it is never set outside `build_agent` / `build_workflow`; section 3 *A first build, and building without asking*; amended 2026-11-28, OpenAgenticFramework#634: also set in `change_agent` / `change_workflow`, where it is *Change and publish without asking*, section 3 *Changing without asking*) |
| `turns` | the conversation memory in the ADR 0001 neutral format, tool calls and results included (the assistant is an agent like any other, 6.6 memory rule) |
| `outbox` | this module's events (ruling R10) |
| `workspace_settings` (amended 2026-11-27, OpenAgenticFramework#572) | one row per tenant: `act_without_asking` (bool, default false), `changed_by` (the `usr_…` who last changed it), `changed_at`, `revision`. No row is the setting off. Section 3 *Acting without asking* |
| `changes` | the undo log (6.7): per change the conversation, the forward call's `request_id`, the public operation it called (`operationId`, target kind and id), the target's revision after the change, **the reversing call derived server-side** from the audited change (`operationId` and body, ruling R19; null when not undoable), state (`applied`, `undone`, `superseded`) |

**Ids at the boundary** (rules.md 7): `asc_…` (conversation), `atn_…` (turn), `ach_…` (change). The onboarding profile is keyed by the user.

**Tables whose pinned policy admits the `job` credential** (ruling of 2026-10-29; for Task 12):
`conversations` (the `run.run.*` event job closes a conversation whose run ended) and `outbox`. No
other M15 table admits `job`.

The assistant's **frozen definition** (prompt, platform-provided tools, memory binding to `turns`, limits) is shipped with M15's code and versioned with the platform; its model is read from M04's tenant default at run start and **recorded in the run's scope then** (`RunScope.providers`, written by M9 with `M01.record_run_scope`, ruling R22), so a run keeps the provider it started on and a later change of the tenant default reaches only the next run. It is not a tenant agent row in M06. M9 reads it for a started run with `get_assistant_definition` (section 2).

## 2. Internal interface

M15 offers other modules exactly one operation — `get_assistant_definition`, which M9 reads at every claim of an assistant run (amended 2026-11-20, glue#377) — and nothing else beyond its public API, except the memory operations its own box calls through that API. The Protocol below is what the in-process implementation, the HTTP adapter and the fake share.

```python
class Assistant(Protocol):
    async def status(self, ctx: TenantContext) -> AssistantStatus:
        """needs_provider | model_cannot_use_tools(model) | ready(model) — what the assistant's place shows (6.7)."""
    async def start_conversation(self, ctx: TenantContext, mode: Mode, target: str | None) -> Conversation:
        """Open a conversation and its long-lived assistant run; refuses unless status is ready."""
    async def send_message(self, ctx: TenantContext, conversation_id: str, text: str) -> Accepted:
        """Queue the user's message as the run's next input; returns its sequence number."""
    async def list_turns(self, ctx: TenantContext, conversation_id: str, params: PageParams) -> Page[Turn]:
        """The conversation, tool calls included."""
    async def append_turns(self, ctx: TenantContext, conversation_id: str, run_id: str, turns: list[Message]) -> None:
        """Memory writes from the assistant's own run (memory binding 'assistant_conversation', see M07)."""
    async def record_change(self, ctx: TenantContext, conversation_id: str, change: ChangeIn) -> Change:
        """Called by the assistant's tools after each successful change, with the forward call's reference
        only (`request_id`, operationId, target, revision after). M15 reads that call's audit entry with
        `M13.query_audit` under the run's credential, refuses unless it was made by this run with source
        `assistant`, and derives the reversing call itself from the undo table (ruling R19)."""
    async def undo(self, ctx: TenantContext, change_id: str) -> Change:
        """Requested by the conversation's user; makes the derived reversing call under
        M01.on_behalf_of_undo_context — the assistant's on-behalf-of scope narrowed to that one operation
        on that one target (rulings R19, R32) — only for a change the assistant made (undo table), while
        the target's revision is unchanged."""
    async def get_profile(self, ctx: TenantContext) -> OnboardingProfile: ...
    async def save_profile(self, ctx: TenantContext, profile: OnboardingProfileIn) -> OnboardingProfile:
        """Kept on the user's profile and used to tune later screens (6.7)."""
    async def get_assistant_definition(self, ctx: TenantContext, run_id: str) -> AssistantDefinition:
        """The frozen definition of the assistant run `run_id` (amended 2026-11-20, glue#377), for M9 at
        every claim of that run, before `M10.start_box`, where an agent run's claim reads
        `M06.get_frozen`. Nothing here is read from a live tenant row: the prompt, the tools and the
        memory binding are shipped with M15's code (section 1), and the provider is the
        `RunScope.providers` entry M9 recorded at run start (ruling R22), never a fresh read of M04's
        tenant default — a conversation's run is long-lived, and a default changed under it would
        otherwise move its provider mid-run."""
        # Kinds: run — that assistant run's own credential only. Another run's credential, another
        # assistant run's included, is `auth.forbidden`: the `run_id` is checked against the forwarded
        # credential's own run before the definition is built. A run that is not an assistant run is
        # `assistant.not_assistant_run`. Callers: oaf-orchestrator (M9) alone.
        # It is an internal call M9 makes, never an operation the assistant's box may call: it is on no
        # public path and is not in the run's `allowed_operations`, so `ASSISTANT_ALLOWED_OPERATIONS ==
        # ops(ASSISTANT_TOOLS) | {recordAssistantChange, appendAssistantTurns, listAssistantTurns}`
        # (section 3, rulings R12 and R20) is unchanged by it.
```

`AssistantDefinition(prompt, platform_tools, tool_pins, tool_settings, memory_binding, limits, provider_ref, act_without_asking, build_waiver)`
(`tool_pins` amended 2026-11-20, oaf-orchestrator#6; `tool_settings` amended 2026-11-23,
OpenAgenticFramework#456; `act_without_asking` amended 2026-11-27, OpenAgenticFramework#572;
`build_waiver` amended 2026-11-27, OpenAgenticFramework#591), what a claim needs and nothing more:

| Field | Holds |
|---|---|
| `prompt` | the platform-shipped system prompt of the conversation's mode, versioned with the platform (section 1) |
| `platform_tools` | the platform-provided tools and their steps of section 3, each with the public operation it wraps — `ASSISTANT_TOOLS`, whose operations together with the memory and change ones (`recordAssistantChange`, `appendAssistantTurns`, `listAssistantTurns`) are the `ASSISTANT_ALLOWED_OPERATIONS` M9 recorded as the run's `allowed_operations` at start. The phase 4 workflow tools are in it from phase 4 (P4S-34); it never names a tool outside section 3 |
| `tool_pins` (amended 2026-11-20, oaf-orchestrator#6) | one `ToolPin` per tool of `platform_tools` that is a section 3 tool (a step is part of its tool and has no pin of its own), each naming package `oaf/assistant`, the version and identity digest of the installation's stored copy of that platform package, and the tool's schema version in that copy's manifest. Resolved once per run, at the run's first `get_assistant_definition`, and answered unchanged for that run afterwards, so a long-lived run keeps the package it started with across an upgrade. M9 builds the box's `PackagePin` and the run's `RunPins.packages` from them. See *The `oaf/assistant` package* below |
| `tool_settings` (amended 2026-11-23, OpenAgenticFramework#456) | the approval settings of the tools that have any, as `{tool_id: ToolUseSetting}` (M05). **Absent or empty is every tool gated**, which is what it meant before this field existed. That is true of the value and **not of the wire**: an empty map is still serialised as `"tool_settings": {}`, and this model forbids extra fields, so a reader on an older kernel refuses the payload even when no settings are in it. There is no window in which a new server may answer an old reader, which makes the rollout order below a rule rather than advice. M09's one approval gate reads it when it resolves an assistant run's pins, in place of taking every pin bare; a tool with no entry keeps approval. **Per tool, never a sweep** -- a blanket bypass for assistant calls was proposed and rejected once (`ledger/gate.py`), and the rejection stands: this field names tools, it does not switch the gate off |
| `memory_binding` | `assistant_conversation`, bound to this conversation's `turns` (M07; M9 builds the binding from `StartRunRequest.conversation_id` at start, and this is the same binding read back) |
| `limits` | the definition's frozen run limits: steps, run time, spend and the idle pause of a long-lived run |
| `act_without_asking` (amended 2026-11-27, OpenAgenticFramework#572) | `ActWithoutAsking(enabled_by, enabled_at, targets)` while the workspace's setting is on, else absent (`null`). Absent too unless `changed_by` is **still a member with role admin or higher**, re-read at each call (M01 steps 2–4 for that user): the setting answers in that admin's name, so it lapses with their role, as an approval link does with its recipient's. `targets` are the ids of the agents and workflows this conversation's run created (its recorded `createAgent` / `createWorkflow` changes) plus the conversation's own `target`, the same set M01's `run_workflows` binding names for workflows: the only targets whose publish or test run the setting answers. **Read from `workspace_settings` and `changes` at every call, never frozen with the run**: `tool_pins` are fixed for a run, this is not, so turning the setting off reaches a running conversation at its next tool call. Unlike `tool_settings` it names no tool: M09 keeps its own list of what it waives (section 3 *Acting without asking*). Wire: absent and `null` are both off; the rollout order of *The order this has to land in* applies unchanged |
| `build_waiver` (amended 2026-11-27, OpenAgenticFramework#591) | `BuildWaiver(owner, created, unpublished, without_asking_at)` for a conversation in mode `build_agent` or `build_workflow`, else absent (`null`). Absent too unless `owner` -- the conversation's user -- is **still a member with role builder or higher**, re-read at each call (M01 steps 2–4 for that user). `created` are the ids of the agents and workflows this conversation's run created (its recorded `createAgent` / `createWorkflow` changes, derived from the audit, ruling R19) and nothing else: a target the conversation was handed and did not create is never in it, whatever field names it, and neither is any other agent or workflow the user can see. `unpublished` is the part of `created` that has **no published version** at this call, asked of the owning module (M06 for an agent, M08 for a workflow) as **has never been published** (`first_published_at` null, amended 2026-11-27, OpenAgenticFramework#597), not as "has a published version now": a stopped agent was published; a target whose state cannot be read is left out, never assumed unpublished. `without_asking_at` is the conversation's `build_without_asking_at` (null: the switch is off). **Read at every call, never frozen with the run**, like `act_without_asking`. It names no tool and no card: M09 decides what it waives (section 3 *A first build, and building without asking*). Wire: absent and `null` are both "no waiver"; the rollout order of *The order this has to land in* applies unchanged |
| `change_waiver` (amended 2026-11-28, OpenAgenticFramework#634) | `ChangeWaiver(owner, target_kind, target_id, without_asking_at)` for a conversation in mode `change_agent` or `change_workflow` **while its switch is on**, else absent (`null`). `owner` is the conversation's user; `target_kind` / `target_id` are the conversation's own target (`agent` for `change_agent`, `workflow` for `change_workflow`) and nothing else; `without_asking_at` is the conversation's `build_without_asking_at`, never null here. Absent too unless `owner` is **still a member with role builder or higher and still holds `agent.publish` / `workflow.publish` on that target**, re-read at each call (M01 steps 2–4 for that user, then M01 `authorize` of that action on the target): the switch answers in the owner's name, so it lapses with their role or their share of the target. A target or permission that cannot be read leaves it absent, never assumed. **Read at every call, never frozen with the run**, like `build_waiver`. It names no tool and no card: M09 decides what it waives (section 3 *Changing without asking*). Wire: absent and `null` are both "no waiver"; the rollout order of *The order this has to land in* applies unchanged |
| `provider_ref` | the run's provider: the `RunScope.providers` entry M9 recorded at run start (ruling R22), and the model id resolved at that same start — one source, read once, so a change of the tenant default afterwards moves neither. A reference, never a key: the key is fetched per request by the broker through `M03.credential_for_broker_provider` |

| Operation | Callers | Credential kinds |
|---|---|---|
| `status`, `start_conversation`, `send_message`, `list_turns`, `undo`, `get_profile`, `save_profile` | `oaf-api` (behind the public endpoints) | session |
| `append_turns`, `record_change`, `save_profile` (from the onboarding tool) | the assistant's box, through the public endpoints | run (the assistant's own run only) |
| `get_assistant_definition` (amended 2026-11-20, glue#377) | `oaf-orchestrator` (M9, at every claim of an assistant run, before `M10.start_box`) — no other service and no box | run (that assistant run's own credential only; another run's is `auth.forbidden`, a non-assistant run `assistant.not_assistant_run`) |

**The internal declaration of `get_assistant_definition`** (ADR 0020 point 2; amended 2026-11-20,
glue#377). M15's platform side runs in `oaf-api` and M9 runs in `oaf-orchestrator`, so this is an
internal call, not an in-process one: `AssistantInternalV1.get_assistant_definition` in
`oaf_kernel.contracts.m15_meta_assistant`, served on the API process's internal listener
(`/internal/m15/v1/…`), `GetAssistantDefinitionRequest(run_id)` →
`GetAssistantDefinitionResponse(definition: AssistantDefinition)`. Caller `oaf-orchestrator` (the bare
service name `orchestrator`, ADR 0020 point 3) and no other; kind `run`; not mutating; **holds no
secret** — `provider_ref` names a provider and a model, not a key, and no field of the response is a
credential. Errors `assistant.not_assistant_run` and `auth.forbidden`, which is also what an unknown
`run_id` answers: a run the credential does not own and a run id that does not exist are one code, so
the call tells a caller nothing about runs it may not see.

## 3. Public API

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/assistant/status` | `getAssistantStatus` | — | `AssistantStatus` | — | session |
| GET `/v1/assistant/profile` | `getOnboardingProfile` | — | `OnboardingProfile` | — | session |
| PUT `/v1/assistant/profile` | `saveOnboardingProfile` | `user_type?`, `technical_level?`, `goals?`, `skipped?`, `suggestion?` (amended 2026-11-27, OpenAgenticFramework#569) | `OnboardingProfile` (with `suggestion`) | `request.validation` | session, run |
| POST `/v1/assistant/conversations` | `createAssistantConversation` | `mode`, `target_id?` | `Conversation` (with its `run_id` for the live log) | `assistant.needs_provider`, `assistant.model_cannot_use_tools`, `assistant.mode_unavailable`, `assistant.target_not_found` | session |
| GET `/v1/assistant/conversations` | `listAssistantConversations` | `mode?`, page | `Page[Conversation]` | — | session |
| GET `/v1/assistant/builds` (amended 2026-11-29, OpenAgenticFramework#664) | `listAssistantBuilds` | `mode?` (`build_agent` or `build_workflow`) | `{items: AssistantBuild[]}`, at most 20 (*Builds in progress*) | `request.validation` | session |
| GET `/v1/assistant/conversations/{conversation_id}` | `getAssistantConversation` | — | `Conversation` | `assistant.conversation_not_found` | session |
| POST `/v1/assistant/conversations/{conversation_id}/messages` | `sendAssistantMessage` | `text` | `{seq}` | `assistant.conversation_not_found`, `assistant.conversation_closed` | session |
| POST `/v1/assistant/conversations/{conversation_id}/discard` (the conversation's user; amended 2026-11-29, OpenAgenticFramework#664) | `discardAssistantConversation` | — | `Conversation` (state `closed`) | `assistant.conversation_not_found` | session |
| GET `/v1/assistant/conversations/{conversation_id}/turns` | `listAssistantTurns` | page | `Page[Turn]` | `assistant.conversation_not_found` | session, run |
| POST `/v1/assistant/conversations/{conversation_id}/turns` | `appendAssistantTurns` | `turns[]` | 204 | `assistant.conversation_not_found` | run |
| POST `/v1/assistant/conversations/{conversation_id}/changes` | `recordAssistantChange` | `request_id`, `operation_id`, `target_kind`, `target_id`, `revision_after` — **no reversing call**: the box cannot supply one | `Change` (with `undoable`) | `assistant.conversation_not_found`, `assistant.change_not_recorded` | run |
| GET `/v1/assistant/changes` | `listAssistantChanges` | `conversation_id?`, `target_id?`, page | `Page[Change]` (each with `undoable` now) | — | session |
| POST `/v1/assistant/changes/{change_id}/undo` | `undoAssistantChange` | — | `Change` (state `undone`) | `assistant.change_not_found`, `assistant.change_superseded`, `assistant.change_not_undoable` | session |
| GET `/v1/assistant/settings` (amended 2026-11-27, OpenAgenticFramework#572) | `getAssistantSettings` | — | `AssistantSettings` (`act_without_asking`, `changed_by?`, `changed_at?`, `ends_at?`: amended 2026-12-02, OpenAgenticFramework#572, section 3 *It switches itself off after 24 hours*) | — | session |
| PUT `/v1/assistant/settings` (admin+; amended 2026-11-27, OpenAgenticFramework#572) | `updateAssistantSettings` | `act_without_asking` | `AssistantSettings` | `request.validation`, `auth.forbidden` | session |
| PUT `/v1/assistant/conversations/{conversation_id}/settings` (the conversation's user, builder+; amended 2026-11-27, OpenAgenticFramework#591) | `updateAssistantConversationSettings` | `build_without_asking` (in a change conversation, *Change and publish without asking*; amended 2026-11-28, OpenAgenticFramework#634) | `Conversation` (with `build_without_asking`, `build_without_asking_at?`) | `request.validation`, `assistant.conversation_not_found`, `assistant.conversation_closed`, `assistant.build_switch_unavailable`, `auth.forbidden` | session |

A `run` credential is accepted only from the conversation's own assistant run. The user who owns a conversation, and tenant admins, can read it.

### The assistant's behaviour (rules this contract owns)

1. **It is an agent like any other** on the minimal engine (M07), in a box, with platform-provided tools that each wrap one public operation. Each tool call is one engine `tool_call` event — that is the live log pane (6.7, 7.3): one line per API call it made.
2. **It needs a provider and a capable model.** `status` is `needs_provider` until the tenant has a provider (7.1: the assistant's place shows the provider form, M04's screen), and `model_cannot_use_tools` when the default assistant model lacks tool calling in M04's catalogue — the place says so plainly and offers the provider form (6.7).
3. **Onboarding wizard** (7.2): questions generated as the conversation goes, **never more than five** — the onboarding tool refuses a sixth (`assistant.onboarding_question_limit`). The user then chooses agent or workflow; a skip link goes straight to the empty Agents or Workflows screen and sets `skipped`. Answers are kept on the profile and later screens read `technical_level` (fewer raw settings and plain-language text for a non-technical user; JSON views by default for a technical one).
   **The wizard ends with one suggestion** (amended 2026-11-27, OpenAgenticFramework#569). The final `onboarding.save_profile` carries, with the answers, one `suggestion` built from them: `{kind: agent | workflow, title, request}` (see *The onboarding suggestion* below). Home then shows it first, with **Build this**, and the agent-or-workflow choice below it as "Or start from scratch". A profile with no suggestion (the model gave none, the save was refused, the run failed after it, or the person skipped) shows the choice alone, never an empty place.
4. **Builds by conversation** (7.3): asks clarifying questions, then builds through the public API with the user's permissions; every field it fills can be edited by hand, and every hand edit is visible to it on its next turn — each turn starts by re-reading the target (`getAgent`). Its draft writes take the agent's edit lock themselves (6.14; amended 2026-11-26, oaf-api#602), so it holds no lock across an approval wait. **The lock holder is the on-behalf-of user** (M06): the assistant and that user's own hand edits in the split view are one holder, so neither locks the other out; their writes are serialised by the draft revision (`If-Match`), and a write that loses the race gets `agent.stale_draft` and is redone after re-reading. Another user still sees the draft locked.
5. **Never acts on its own beyond building configuration** (6.7): it does not publish, run against live data (including test runs) or connect accounts. For each of those it creates a **pending action** through M09 and waits (a first build's test runs, and a build with *Build and publish without asking* on, have that action answered at creation instead: section 3 *A first build, and building without asking*, amended 2026-11-27, OpenAgenticFramework#591); any permitted client (UI, API, MCP) may approve or reject; **the assistant can never approve its own** (enforced by M09: a `run` credential answers nothing, ruling R12). After approval M9 signals the assistant's run, which then makes the confirmed call with its own credential, passing the action's id as `approved_action_id`; the receiving module uses it up through `M09.consume_approved_action`, so one approval allows exactly the one call it names and the assistant cannot publish or run without one (rulings R14, R20). Connecting an account is never a call the assistant makes: the person completes it in M05's screen. Its run credential is an **on-behalf-of** credential for the user who started the conversation, limited to the public operations its tools wrap, with that user's permissions as the ceiling (ruling R12). A missing connection pauses the build and the UI shows the connection set-up inline (M05's screen) through the pending action (7.3).
6. **Explains** any agent, workflow or failed run in plain words (`explain` mode), reading definitions, runs and events through the public API.
7. **Undo** (6.7; ruling R19): after each change the tool records only a reference to the forward call. **M15 derives the reversal server-side** from the audit entry of that call (its `before` values), and only through this fixed table; anything else is recorded as not undoable:

   | Forward call (made by this run, source `assistant`) | Reversing call |
   |---|---|
   | `createAgent` (audited by M06 as `agents.agent.created`) | `deleteAgent` of that agent, empty body, **refused once the agent has a published version** (`assistant.change_superseded`; fix round 2, minor m-2), and since 2026-11-27 once it **has ever been published** (`first_published_at` set, stopped or not; OpenAgenticFramework#597) |
   | `updateAgentDraft` (audited by M06 as `agents.agent.updated`) | `updateAgentDraft` with the audited `before` values of exactly the fields the forward call changed |
   | `createWorkflow` (phase 4) | `deleteWorkflow` of that workflow, refused once it has ever been published (amended 2026-11-27, OpenAgenticFramework#597) |
   | `updateWorkflowDraft` (phase 4) | `updateWorkflowDraft` with the audited `before` values |

   Never undoable: publish, stop, test runs, lock operations, any pending-action answer, any connection
   change, any delete the assistant did not cause by its own create. `undoAssistantChange` is accepted
   only from the conversation's user, and makes the reversing call **under the assistant's on-behalf-of
   scope** (fix round 2, ruling R32): M15 obtains `M01.on_behalf_of_undo_context(user session, run,
   reversing operation, target)`, whose `authorize` is the run's on-behalf-of evaluation (the user's
   permissions as the ceiling, source `assistant`) narrowed to that one operation on that one target, and
   calls with `If-Match: revision_after` (taking the edit lock if it is free) — so undo never reaches past
   the assistant's on-behalf-of scope: it can only take back a
   configuration write the assistant made inside that scope (a `deleteAgent` reversal only of an agent
   this conversation's run created) — and only while the target's current revision equals `revision_after`; otherwise
   `assistant.change_superseded` ("changed since — can't undo") and the UI offers to ask the assistant
   for the change instead.

   **How a row is applied** (amended 2026-11-18, oaf-kernel#171; the table is `oaf_kernel.undo.UNDO_TABLE`
   and `derive_reversal`, read-only at run time):
   - Every reversal carries `if_match` = the target's revision after the forward call, **as the receiving
     module audited it** (`after["revision"]`), never as the box claims it. A `ChangeIn` whose
     `revision_after` differs from the audited one does not describe the call and is not recorded.
   - The audit entry must match the claimed call: its action is the row's audit action, and its target,
     request id and source (`assistant`) are the `ChangeIn`'s. Otherwise `record_change` answers
     `assistant.change_not_recorded`, so a box cannot pass off an edit of a person's agent as a create and
     get a `deleteAgent` out of it.
   - Recorded as not undoable: an update that changed nothing, a changed field with no audited `before`,
     and an entry with any redacted value in its `before` or `after`.
   - `updateAgentDraft`'s reversal needs the receiving module to audit the `before` and `after` values of
     the changed fields, not only their names; without them every assistant update is not undoable.
   - Undoing twice is `assistant.change_not_undoable`; a target changed since the forward call is
     `assistant.change_superseded`.
   - M15 obtains the undo context bound to the exact reversing request:
     `M01.on_behalf_of_undo_context(..., body_digest=body_digest(reversal.body), if_match=reversal.if_match)`,
     and makes the call under `serving_operation` and `serving_request` (M01 *Amendments (2026-11-18,
     oaf-kernel#173)*).

### The onboarding suggestion (amended 2026-11-27, OpenAgenticFramework#569)

`OnboardingSuggestion`, kept on the profile (section 1) and answered by `getOnboardingProfile` as
`suggestion` (null when there is none):

| Field | Holds |
|---|---|
| `kind` | `agent` or `workflow`: which builder the request goes to |
| `title` | 1 to 120 characters: one line naming the thing, in the person's words, such as "A support agent that answers order and shipping questions in English and Spanish" |
| `request` | 1 to 2000 characters: the first message the builder's conversation is sent, written as the person would ask for it |

No other field (`extra` forbidden). A wrong `kind`, a length out of range or an unknown field is
`request.validation`, and the save writes nothing; the `onboarding.save_profile` tool's input schema
carries the same limits, so a wrong shape is refused in the box before any call.

- **It belongs to the save that completes the wizard.** In order of precedence, the first that
  applies decides:
  1. a save with `skipped: true` sets it to null, whatever else it carries: the skip is recorded and
     never refused for them, and its `question_asked` is ignored (no question is counted, so the
     five-question limit cannot refuse a skip), so a person who skipped is shown the generic choice
     only;
  2. a save with `question_asked: true` (and no skip) that carries `suggestion` is
     `request.validation` and writes nothing (a question counted is not the end of the wizard); one
     without the field leaves it;
  3. any other save that completes the wizard (it sets an answer, rule 3) sets it to what it carries,
     null when the field is absent, so a repeat onboarding (oaf-orchestrator#147) that ends without
     one does not keep a suggestion made from the older answers;
  4. a save that carries `suggestion` and no answer and no `skipped` sets it (`null` clears it) and
     completes nothing: a suggestion is not an answer, so the `completed_at` rule of
     oaf-orchestrator#147 is unchanged.

  `onboarding.save_profile` is the tool that sends it; `onboarding.ask` does not.
- **It never leaves the profile.** `assistant.onboarding.completed` carries no answers and no
  suggestion; the audit entry of the save names the field (`suggestion`), never its text.
- **What Home does with it** (oaf-ui, on M16). After onboarding, wherever the choice of what to build
  is shown, a profile whose `suggestion` the person may build (`agent.edit` for an agent,
  `workflow.edit` for a workflow, and `assistant.converse`) is shown first with its `title`,
  **Build this** and **Dismiss**.
  - **Build this opens the builder and sends nothing.** It opens a new `build_agent` or
    `build_workflow` conversation the normal way (`createAssistantConversation`) and goes to that
    conversation's builder with `request` **prefilled in the message box**. The person reads it,
    may edit it, and presses Send; that send is the normal `sendAssistantMessage`. No operation
    exists for "start a suggestion", and nothing is sent on the person's behalf, so there is no
    duplicate to prevent and nothing to recover.
  - **It is cleared when the person sends that conversation's first message**, through the normal
    send path, or on **Dismiss**: either clears it with `saveOnboardingProfile` and
    `suggestion: null` (rule 4 above). Opening the builder and leaving does not clear it, so it is
    offered again; a clear that fails leaves it offered, which is harmless.
  - **Continue building** is shown next to it whenever the person has an open build, never hidden by
    it. The generic choice stays below as "Or start from scratch".
  - The place reads the profile when Home is shown. The UI never builds a suggestion of its own from
    the answers.
- **The prompt asks for it.** The shipped prompt tells the model, at the end of onboarding, to send the
  answers and the suggestion in one `onboarding.save_profile` call and to call no other tool in
  onboarding after it, so a run that fails afterwards (oaf-engines#99) has already kept both; and,
  if that save is refused, to save the answers again without the suggestion, so a wrong suggestion
  never costs the answers. The prompt is in `oaf-api` and the tool's input schema in the
  `oaf/assistant` package, which reach an install separately; the prompt therefore asks for a
  suggestion only **when the tool's schema offers the field**, so an `oaf-api` that ships first leaves
  the model with nothing to send and the wizard completes as before.

### Platform-provided tools

Phase 3: `agents.list`, `agents.get`, `agents.create`, `agents.update_draft` (set prompt, model, settings, examples, limits), `agents.add_tool` / `agents.remove_tool`, `agents.lock`, `tools.find`, `tools.describe`, `connections.list`, `connections.request_setup` (pending action), `agents.request_test_run` (pending action), `agents.request_publish` (pending action), `runs.get`, `runs.events`, `onboarding.ask`, `onboarding.save_profile`, `assistant.record_change` (called by every changing tool, not by the model).

**Tool steps** (amended 2026-11-18, oaf-kernel#171). A tool that makes a second public call names it as
a step, `<tool>.<step>`, so every operation the assistant may call belongs to exactly one tool or step
(kernel `TOOL_STEPS`; `SECTION_3_TOOLS` keeps the names above exactly):

| Tool step | Operation |
|---|---|
| `agents.get.version` | `getAgentVersion` |
| `agents.lock.renew` | `renewAgentLock` |
| `agents.lock.release` | `releaseAgentLock` |
| `tools.describe.version` | `getToolVersion` |
| `connections.list.kinds` | `listConnectionKinds` |
| `runs.get.list` | `listRuns` |
| `connections.request_setup.status`, `agents.request_test_run.status`, `agents.request_publish.status` | `getPendingAction` (reads the request's pending action back) |
| `agents.request_test_run.confirmed` | `startAgentTestRun`, after the approval, with `approved_action_id` |
| `agents.request_publish.confirmed` | `publishAgent`, after the approval, with `approved_action_id` |

So the run's `allowed_operations` equal the operations of the tools and their steps plus the memory and
change operations: `ASSISTANT_ALLOWED_OPERATIONS == ops(ASSISTANT_TOOLS) | {recordAssistantChange,
appendAssistantTurns, listAssistantTurns}` (`test_allowed_operations_equal_the_tool_list`).

Phase 4 (P4S-34): `workflows.create`, `workflows.get`, `workflows.add_node`, `workflows.remove_node`, `workflows.connect_nodes`, `workflows.disconnect`, `workflows.set_mapping`, `workflows.check_expression` (M08's preview, ADR 0003 point 10), `node_kinds.list`, `workflows.lock`, `workflows.request_test_run`, `workflows.request_publish`, `workflows.request_triggers` (amended 2026-11-28, OpenAgenticFramework#657). Layout of assistant-built graphs is done by the canvas with `dagre` (ADR 0008 point 7); the assistant writes nodes and edges only. Each turn re-reads the workflow (`getWorkflow`) first, as for agents.

| Tool or tool step (phase 4) | Operation |
|---|---|
| `workflows.create` | `createWorkflow` |
| `workflows.get` | `getWorkflow` |
| `workflows.add_node`, `workflows.remove_node`, `workflows.connect_nodes`, `workflows.disconnect`, `workflows.set_mapping` | `updateWorkflowDraft` (each sends the whole changed `graph` with `If-Match`) |
| `workflows.check_expression` | `previewExpression` |
| `workflows.check_expression.check` | `checkExpression` |
| `node_kinds.list` | `listNodeKinds` |
| `recipes.find` (amended 2026-12-03, OpenAgenticFramework#743) | `listRecipes` |
| `workflows.lock` | `acquireWorkflowLock` |
| `workflows.lock.renew` | `renewWorkflowLock` |
| `workflows.lock.release` | `releaseWorkflowLock` |
| `workflows.request_test_run`, `workflows.request_publish` | `createPendingAction` (`assistant_change`) |
| `workflows.request_test_run.status`, `workflows.request_publish.status` | `getPendingAction` |
| `workflows.request_test_run.confirmed` | `startWorkflowTestRun`, after the approval, with `approved_action_id` |
| `workflows.request_publish.confirmed` | `publishWorkflow`, after the approval, with `approved_action_id` |
| `workflows.request_triggers` (amended 2026-11-28, OpenAgenticFramework#657) | `createPendingAction` (`assistant_change`) |
| `workflows.request_triggers.status` | `getPendingAction` |
| `workflows.request_triggers.start`, `workflows.request_triggers.stop` | `startWorkflowTriggers`, `stopWorkflowTriggers`, after the approval, with `approved_action_id` and the approved `version` |

`updateWorkflowDraft` is the one operation five tools share (P4S-34): the drafted editing tools are what
the model sees, and each makes the same call. The kernel's tool map therefore allows exactly that one
shared **M08** operation; every other M08 operation still belongs to exactly one tool or step. The rule is
read over M08's operations only: M09's `createPendingAction` and `getPendingAction` are the confirmation
gate every request tool shares (phase 3's agent request tools already do), not an exception to it, and
`ASSISTANT_ALLOWED_OPERATIONS == ops(ASSISTANT_TOOLS) | {recordAssistantChange, appendAssistantTurns,
listAssistantTurns}` still holds. `workflows.lock` is added to the drafted list because the assistant
holds the edit lock on a workflow as it does on an agent (its draft writes take it since
2026-11-26, oaf-api#602). The undo table's `createWorkflow` and
`updateWorkflowDraft` rows apply as written, with M08 auditing the `before` and `after` of the changed
fields (`graph`, `settings`, `name`, `description`).

Web APIs (amended 2026-11-27, OpenAgenticFramework#598): `apis.describe`, `apis.request_add`, and two
more steps of `tools.find`. The rules are in *Amendments (2026-11-27, OpenAgenticFramework#598)*.

| Tool or tool step (OpenAgenticFramework#598) | Operation |
|---|---|
| `tools.find` | `listTools`, now always with `with_general = true` |
| `tools.find.catalogue` | `listApiCatalogue`, with the same words |
| `apis.describe` | `getApiCatalogueEntry` |
| `apis.request_add` | `createPendingAction` (`assistant_change`, confirming `importApiFromCatalogue`) |
| `apis.request_add.status` | `getPendingAction` |
| `apis.request_add.confirmed` | `importApiFromCatalogue`, after the approval, with `approved_action_id` |

Models (amended 2026-11-28, OpenAgenticFramework#653): `providers.list_models`. The rules are in
*Amendments (2026-11-28, OpenAgenticFramework#653)*.

| Tool or tool step (OpenAgenticFramework#653) | Operation |
|---|---|
| `providers.list_models` | `listModels`, always with `order = "price"` |
| `providers.list_models.providers` | `listProviders`, one page of 200, only when no provider id was sent |

Approval for the configuration-building tools is turned off in the assistant's frozen definition (they are its purpose); the actions 6.7 reserves for a person go through pending actions instead.

### The `oaf/assistant` package (amended 2026-11-20, oaf-orchestrator#6)

The tools above run in the assistant's box as the signed platform package `oaf/assistant@<platform
version>` (oaf-box `src/oaf_box/assistant_tools/`). **It is a platform package exactly like
`oaf/builtin`**, and every step below is the one `oaf/builtin` takes or, where `oaf/builtin` does not
take it yet, the one both take:

| Step | `oaf/assistant` |
|---|---|
| Build and sign | oaf-box's release workflow, in the same job and the same signing step as `oaf/builtin` (`python -m oaf_box.builtin.build release --package assistant`), signed by the platform root as publisher `oaf`, then verified against `OAF_PLATFORM_ROOT_FINGERPRINT` before anything is published. No other workflow signs it. The development and test signing path is `oaf/builtin`'s: image CI signs with a throwaway root made inside the job, and an installation whose release names no platform root (`release.yaml`'s all-zero `platform_root_fingerprint`, until glue#77) trusts neither package |
| Store | an M05 `installation_packages` row (scope installation, publisher `oaf`; M05 section 1 already holds built-in tool packages there, ADR 0002 rule 9), installed with M05's install verification (ADR 0002 rule 4, no package code run) against the pinned platform root. Its archive is stored under `extension_archive` by identity digest and its signatures and certificates under `extension_signature`, as for any installed package, so `M05.package_mounts` and the runner's object fetch serve it unchanged. Both platform packages are installed by the release's install step on the maintenance path (ADR 0006 rule 8), at setup and at each upgrade, from the version and identity digest the release names; a copy whose digest differs is refused (M05 *Amendments (2026-11-20, oaf-orchestrator#6)*) |
| Pin | `AssistantDefinition.tool_pins` (section 2): the section 3 tools pinned with `M05.pin_tools` to the newest stored `oaf/assistant`, at the run's first definition, then fixed for that run. No stored copy, or one whose manifest lacks a tool of `platform_tools`, is `platform.unavailable`: the claim fails before any box, as it did before the box could be built |
| Freeze into the run | M9 puts `tool_pins` on the engine spec's frozen definition, and one `PackagePin` built from them on `BoxSpec.packages` and the run's `RunPins.packages`, recorded before `M10.start_box` (M09 *Amendments (2026-11-20, oaf-orchestrator#6)*) |
| Mount | M10, through the normal pins path: `M05.package_mounts` admits only the caller run's own pins, and the runner mounts the package at `/oaf/packages/<64 hex>/` with its `*.sig` and `*.cert`, and the trust root at `/oaf/trust/`. **No image carries `/opt/oaf/assistant`** |
| Read | the minimal engine builds the assistant's tool library from the mount of its `oaf/assistant` pin, verified against the run's mounted trust root, and accepts only package `oaf/assistant` signed by publisher `oaf` (whom the default policy approves for the platform root alone, ruling R15). An assistant spec with no `oaf/assistant` pin is refused (`engine.setting_unsupported`) before any model call, in every environment: no pin, no tools from anywhere. `OAF_ASSISTANT_DIR` is a **development fallback only**: when set explicitly it changes only where the engine looks for the mount of the pinned package (`<dir>/<64 hex>/` in place of `/oaf/packages/<64 hex>/`), and the mount found there must still have the pin's identity digest and pass the same verification, so it can never supply a package the run did not pin. No released image sets it |

The owner's platform root key (glue#77) therefore matters for production signing only, as it already does
for `oaf/builtin`.

### Which assistant tools carry settings (amended 2026-11-23, OpenAgenticFramework#456; workflows 2026-11-26, OpenAgenticFramework#508; onboarding 2026-11-26, oaf-api#600; publishing 2026-11-26, OpenAgenticFramework#529; after outside content 2026-11-27, OpenAgenticFramework#548 and #571)

**A draft is not live.** Editing one changes nothing a customer sees, so the tools that only touch a
draft carry `approval_off = true` (`ASSISTANT_DRAFT_TOOLS`), and since 2026-11-27 every tool of the
set also carries `safe_after_untrusted = true` (owner decision, OpenAgenticFramework#571, below):

```
agents.update_draft    agents.add_tool    agents.remove_tool    agents.lock
workflows.add_node     workflows.remove_node    workflows.connect_nodes
workflows.disconnect   workflows.set_mapping    workflows.lock
onboarding.ask         onboarding.save_profile
agents.request_publish    workflows.request_publish     (their card is the approval; see below)
agents.request_test_run   workflows.request_test_run    (their card is the approval; see below)
workflows.request_triggers                              (its card is the approval; OpenAgenticFramework#657)
```

The onboarding row (oaf-api#600, 2026-11-26): not draft tools, and in the set for the same reason.
Both send `saveOnboardingProfile` and nothing else: the on-behalf-of person's own profile and
question count, which no other person reads (the wizard's completion also emits
`assistant.onboarding.completed`, which carries no answers). The wizard has no approve button, so
gated per call they left a new person's first conversation in `run.run.waiting` (measured live).
Since 2026-11-27 they carry `safe_after_untrusted` like the rest of the set (OpenAgenticFramework#571).

**The onboarding kickoff (oaf-api#600).** Rule 3's wizard starts with the assistant's question, and
the run acts only on a queued input, so `start_conversation` queues one first input for an
`onboarding` conversation through `M09.sendRunInput` (M17 step 7: the assistant *starts* the
wizard). It is the platform's, not the person's: the run's memory keeps it, and
`listAssistantTurns` leaves it out for every other reader. No other mode gets one; in those the
person speaks first.

The workflow row (OpenAgenticFramework#508, owner decision 2026-11-26): the five editing tools each
send the changed `graph` to `updateWorkflowDraft` and nothing else, and `workflows.lock` takes the
draft's edit lock and writes no content. **Not draft tools, and gated:** `workflows.create` (as
`agents.create`). `workflows.request_test_run` and `workflows.request_publish` were listed here too;
both are approved on their change card since 2026-11-26 (below).
Measured before: 46 `tool_approval` rows for three workflows on Phase 4 exit line 3.

**Where the workflow row reaches further than the agent row.** On an agent, `tools`, `approval_off`
and `safe_after_untrusted` are not the assistant's to set. On a workflow they can be: a `tool.call`
node's settings carry `approval_off` and `safe_after_untrusted`, `workflows.add_node` and
`workflows.set_mapping` write node settings, and `workflows.remove_node` can remove a
`human.approval` node. None of it goes live without a person (publication is bound to the approved
revision; a test run is its own approval). Since 2026-11-27 (OpenAgenticFramework#571) the editing
tools can do it after the run has read outside content too; it still reaches nothing live until a
person approves the test-run or publish card for that revision. What remains is that a person approving a **test
run** is shown its input, not the graph it runs.

**Publishing is the gate that matters and keeps its approval -- on its change card (amended
2026-11-26, OpenAgenticFramework#529).** The approval that shows a person what they are approving is
the `assistant_change` pending action the two-call protocol creates, and M06 / M08 refuse
`publishAgent` / `publishWorkflow` from a run without it: call 2 sends `approved_action_id`, which
must name an action approved by a person (their session, API key or approval link; never a run),
created by this run, confirming this call at this draft revision and `content_hash`, and unused (M09 R14, `consume_approved_action`). The gate's per-call
approval was a second prompt in front of that card for call 1 and a third after it for call 2.
So `agents.request_publish` and `workflows.request_publish` carry `approval_off = true` **and
`safe_after_untrusted = true`** (amended 2026-11-27, OpenAgenticFramework#548; until then
`safe_after_untrusted` was refused on them). After outside content a per-call prompt in front of a
request call protects nothing the card does not: call 1 only puts a card in front of the person, and
call 2 only carries out the action the person approved on it, bound to the revision and content hash
(and, for a workflow test run, the request, which M08 binds; for an agent test run the box tool
checks the input against the digest on the card, M06 binding only revision and hash) whatever the
model has read since. Measured on 2026-11-27: a
workflow build whose model read its test run's result (`runs.get`, outside content) asked per call
again for the confirming publish, four prompts where the person had decided twice. **Test runs the
same way:** `agents.request_test_run` and
`workflows.request_test_run` follow the same two-call protocol (call 1 the "Run a test" card, call 2
`startAgentTestRun` / `startWorkflowTestRun` with `approved_action_id`, which M06 and M08 refuse from
a run without that approval at the revision and content hash, M08 also binding the request), so they
carry `approval_off` and `safe_after_untrusted` on the same terms (`ASSISTANT_REQUEST_TOOLS`).
Creating keeps its per-call approval (except in a `build_agent` / `build_workflow` conversation since
2026-11-27, OpenAgenticFramework#591: section *A first build, and building without asking*). What call 1 now does
without a prompt is put a card in front of the person; each card is bound to the revision and hash
it shows, so a model that asks repeatedly can tire the person but cannot publish.

**`safe_after_untrusted` is `true` on every tool of the set** (owner decision 2026-11-27,
OpenAgenticFramework#571, superseding "`safe_after_untrusted` stays `false` on every draft tool"; the
request tools carried it first, OpenAgenticFramework#548). **Tools that act outside the draft still
ask after outside content:** every tool outside `ASSISTANT_DRAFT_TOOLS` (`agents.create`,
`workflows.create`, and any tool an agent or workflow calls) carries no setting, and M9's gate honours
the setting on the exemptable set only. M09's
gate asks `(not approval_off) or (untrusted_input_seen and not safe_after_untrusted)`, so with
**both set to true** a call is **never** gated again, including after the run has read outside
content -- what these carry since 2026-11-27. With `approval_off` true and `safe_after_untrusted`
false -- what they carried before -- the expression reduces to `untrusted_input_seen`: ungated in an
ordinary run, and gated again the moment the run reads outside content. A review round read the first wording as describing that second case,
so both are spelled out rather than left to the formula. An agent draft's
fields include `prompt` and `guidelines`, so a model that has just read a web page or an outside
tool result could rewrite a published agent's instructions with nobody asked; on an agent draft
`tools`, `approval_off` and `safe_after_untrusted` are not the assistant's to set, so the reach
stops there, but the instructions are inside it (a workflow draft reaches further, as above). The publish card does not yet show a diff of what changed
(OpenAgenticFramework#457), so the person approving publication would not see it either. **Turning
`safe_after_untrusted` on for the draft tools removes a human control on a path that ends in a
published agent, and is not a change to make without the owner's decision** -- and the owner made it
on 2026-11-27 (OpenAgenticFramework#571): a draft is never live, and the card a person approves
before anything runs or goes public (the test-run or publish `assistant_change`, bound to the revision
and content hash and used once) is the checkpoint. What the draft holds when that card is shown is
what the person approves; an edit made after the approval cannot ride it. **Since 2026-11-27
(OpenAgenticFramework#591) a first build's test run has no such card**: the checkpoint for a target the
conversation created and never published is its first publish (section *A first build, and building
without asking*, which says what that gives up).

**Settings the type refuses**, so the rule lives in the contract rather than in each
implementation's care. A review round found the first version of this accepting both of the things
the paragraphs above forbid, which is why they are refusals and not guidance:

* a key naming a tool the definition does not **pin** — it would never reach the gate, so it reads
  as applied and is not, and a misspelling is the ordinary way to make one;
* a key naming a tool outside `ASSISTANT_DRAFT_TOOLS` — `agents.create` carrying `approval_off`
  would make something with nobody asked (the publish and test-run request tools are in the set
  since 2026-11-26, because their approval is the change card, above);
* (no longer refused by the type: `safe_after_untrusted` on a draft tool, admitted since 2026-11-23,
  OpenAgenticFramework#456, and served on every tool of the set since 2026-11-27,
  OpenAgenticFramework#571).

An empty map and a partial one are both valid, as is an entry with `approval_off` false: the field
says what a definition **claims**, and claiming nothing is the state every definition was in before
it existed.

**What M15 claims and what M09 grants are two lists, and they may differ.** This field is M15
saying which of its tools it believes need no per-call approval; M09's gate decides which it will
actually exempt, and keeps its own list. A definition may legitimately carry a setting for a pinned
tool the gate never honours — the gate grants the exemption, M15 does not claim it — so the two are
not the same list and a reader must not treat a setting here as proof that a call went ungated.

**The order this has to land in**, which follows from the wire fact above: `oaf-kernel`, then
`oaf-orchestrator` reading the field and tolerating an empty map, then `oaf-api` emitting it. If the
last two are swapped, every assistant run fails validation. `idle_pause_s` (oaf-kernel#175) is the
precedent.

**What this is measured against.** On the run of glue#76, 2026-11-22: 120 `tool_approval` rows for
`agents.update_draft` in thirty minutes, every one approved, none spent, no agent published, each
showing a person only *"The run wants to call agents.update_draft, which writes or acts"*. That run
recorded **no `run.input.marked_untrusted` event at all**, so `approval_off` alone would have removed
every one of those 120 approvals without touching the untrusted-input guard.

**The box and the gate now disagree on purpose.** `oaf-orchestrator`'s `engine/boxspec.py` sets
`approval_off=True` for **every** assistant pin on the box's own spec. That is the box's statement of
what it may attempt; `tool_settings` is the gate's decision about each call. They are different
questions and the answers differ by design -- said here because the next reader to find them will
otherwise take one for a bug.

### Secondary reads for an on-behalf-of run (amended 2026-11-19, glue#357, glue#367)

Four of the workflow tools' operations are reads that `workflow.read`'s `run_scope = "pinned_child"`
refused to the assistant's `run (on-behalf-of)`, even on the workflow it had just created (measured on
oaf-api#503, oaf-kernel#210, and for the expression tools on oaf-api#525): a workflow being built is not
a pinned child of the conversation's run. All four are in the tool-to-operation table above, and each
names its read here, bound to the targets it may reach (M01 *How `authorize` decides* step 1,
`OperationReads`). M1 admits exactly these for an on-behalf-of run only, with steps 2–4 evaluated for
the on-behalf-of user; a plain run, a session and an API key are unchanged, and `listWorkflows` is not
widened.

| Operation | Secondary reads | Bound to | Read on, and why |
|---|---|---|---|
| `getWorkflow` | `workflow.read` | `run_workflows` | `workflows.get`, the read each turn starts with: only a workflow this conversation's run created (a recorded `createWorkflow` change) or the conversation's own `change_workflow` target. Any other workflow, even one the user can see, is `auth.forbidden` |
| `listNodeKinds` | `workflow.read` | `catalogue` | `node_kinds.list`: the installed node-kind catalogue, an installation table with no tenant row; the binding reaches no workflow or agent |
| `listRecipes` | `workflow.read` | `catalogue` | `recipes.find` (amended 2026-12-03, OpenAgenticFramework#743): the recipe catalogue, shipped with the kernel beside the node kinds and with no tenant row; the binding reaches no workflow or agent |
| `previewExpression` | `workflow.read` | `run_workflows` | `workflows.check_expression` (ADR 0003 point 10): the source's workflow — the workflow of the run named by `run_id`, or the one the pinned sample `sample_id` belongs to — whose kept items and draft `vars` the preview evaluates against. Only a workflow in `run_workflows` is admitted, as for `getWorkflow`: a run or sample of any other workflow is `auth.forbidden`, even one the user can see. The run's items are then read through `M09.get_step_items` under the same credential, and **M9 admits that read** only while `previewExpression` is served and only for a run whose workflow is in `run_workflows` (it re-asks this row's bound `workflow.read` on the run's workflow; any other run, even one the user can see, is `auth.forbidden`); it needs no row here. A preview with a missing or unresolved source is refused, never admitted targetless |
| `checkExpression` | `workflow.read` | `run_workflows` | `workflows.check_expression.check`: with `{run_id, node_id}` or `{sample_id}`, the source's workflow, bound as for `previewExpression`. With only a `scope_shape`, or no source at all, M8 asks `workflow.read` with no target: the check runs against the shape the request supplies and reads no tenant row, which `run_workflows` admits as `catalogue` admits `listNodeKinds` (M01 `OperationReads.bound_to`). That source-free form is the only targetless read admitted: a named source that does not resolve is refused, never checked targetless |

### Acting without asking (amended 2026-11-27, OpenAgenticFramework#572)

**Owner decision (the maintainer, 2026-11-27, OpenAgenticFramework#572):** a workspace setting, **off by
default**, that only an admin can turn on, "Let the assistant act without asking". While it is on, the
assistant's own actions in the builder and onboarding are carried out without a card. It exists
because cards slow testing a great deal; it is a deliberate trade the admin makes for the workspace,
and every rule below is about keeping that trade visible, attributable and confined to the assistant.

**Who can change it.** `updateAssistantSettings` is action `assistant.settings.manage`
(`min_role = admin`, `run_scope = "none"`, not `shareable`, not `job_ok`), declared by M15 like its
other actions (M01 `ActionSpec`; no M01 change). Kinds **session only**: an API key, a delegation (a
support grant included), a `job` and every `run` credential are refused (`auth.forbidden`) whatever
role stands behind them, so the setting is turned on or off only by a person signed in as an admin of
that workspace. Two independent fences keep a run out, and neither depends on the other: the route accepts a
`session` and nothing else, and `updateAssistantSettings` is in no tool's operation and so not in
`ASSISTANT_ALLOWED_OPERATIONS` (R12, R20; `test_allowed_operations_equal_the_tool_list` keeps it so),
which is the only way M01 admits the assistant's on-behalf-of run to an operation. `run_scope = "none"`
also refuses every other `run` credential at M01 step 1. No platform tool, published agent, workflow or trigger can reach it.
`getAssistantSettings` is `assistant.read` (viewer+, session): every member sees the banner.
`Assistant` (section 2) gains `get_settings(ctx) -> AssistantSettings` and
`update_settings(ctx, AssistantSettingsIn) -> AssistantSettings` behind these two endpoints;
`AssistantSettings(act_without_asking, changed_by?, changed_at?)`,
`AssistantSettingsIn(act_without_asking)` and `ActWithoutAsking(enabled_by, enabled_at, targets)`
are kernel types of this contract.

**What a change records.** Every change of the value (not a write of the same value, which is
answered unchanged and records nothing) is audited by M15 with `M13.record_audit` as
`assistant.settings.updated`, target the workspace (`target_kind = "workspace"`), `before` and
`after` = `{"act_without_asking": <bool>}`, actor the admin, source the caller's `ctx.source` (`ui`; the operation is session-only), in the transaction
order of every M15 write. `changed_by` and `changed_at` are kept on the row. So the audit log answers
"who turned it on, when, and who turned it off".

**What it waives, and what it does not.** M15 only states the setting (`act_without_asking` on the
definition, section 2); **M09 decides what that waives**, with its own lists, as it does for
`tool_settings` (M09 *Amendments (2026-11-27, OpenAgenticFramework#572)*):

| Card | While on | Bound by |
|---|---|---|
| `tool_approval` raised by M09's gate for an **assistant run's** pinned tool (`agents.create`, `workflows.create`, the draft edits after outside content, every other write/act tool of section 3) | not raised: the gate treats the pin as `approval_off` and `safe_after_untrusted` | M09's own list of the section 3 tools it will waive; a pin outside it stays gated |
| `assistant_change` created by an **assistant run** confirming `publishAgent`, `publishWorkflow`, `startAgentTestRun` or `startWorkflowTestRun` **on one of `act_without_asking.targets`** (an agent or workflow this conversation created, or its own target; a publish of any other agent or workflow is created open and waits for a person) | stored **already approved**, answered by the setting (`answered_by_kind = "setting"`, actor the admin in `enabled_by`); the run is not put in `waiting` and gets the approval signal as it would after a person's answer | everything R14, R25 and R26 bind is unchanged: one call, this run, this operation and target, the revision and `content_hash` shown, used once |
| a `form` (the connection set-up of `connections.request_setup`; the call that creates it asks no approval of its own, *Amendments (2026-11-28, OpenAgenticFramework#667)*) | unchanged: a person completes it in M05's screen | the assistant never connects an account (rule 5) |
| any card of a run that is **not** an assistant run: an agent's or workflow's own tool approvals, `human.approval` nodes, `workflow_approval`, `form`, `unknown_outcome` | unchanged | M09 reads the run's kind from its own row, never from the request or the box |
| the trust policy, connections, M05's tool settings, an agent's own `approval_off` / `safe_after_untrusted` | unchanged | nothing here writes any of them |

**It is read at the moment of each decision**, through `get_assistant_definition` under the run's own
credential: at each gated call's `begin_operation` and at each `assistant_change` creation. Turning it
off therefore reaches a running conversation at its next call: the next create asks again, and the
next publish waits for a person. An action already answered by the setting before it was turned off
stays approved and is still bound to its revision and hash and used once; nothing is re-asked
retroactively. A tool call already allowed is not called back.

**It switches itself off after 24 hours** (amended 2026-12-02, OpenAgenticFramework#572; owner
decision, the maintainer, 2026-12-02: "the workspace setting switches itself off 24 h after it was turned on").

* **When.** `ends_at` = the `changed_at` of the change that turned it on, plus
  `ACT_WITHOUT_ASKING_LIFETIME` (24 hours, a kernel constant of this contract). No new column: while
  the stored value is on, `changed_at` is when it was turned on, because a write of the value it
  already has records nothing. A `updateAssistantSettings` of `true` while it is on is that write: it
  does **not** extend the 24 hours. To start a new 24 hours, turn it off and on again.
* **Checked on every read, so no background job.** The setting is effectively on only while the stored
  value is on, its changer is still admin or higher, **and the time is before `ends_at`**. That one
  computation answers `getAssistantSettings`, `updateAssistantSettings` and `get_assistant_definition`.
  So at `ends_at` exactly, the next gated call asks again and the next publish waits for a person,
  whether or not anyone has looked at the setting. `AssistantSettings.ends_at` is set only while it
  is effectively on, and null otherwise.
* **Its end is audited once.** The first `getAssistantSettings` or `updateAssistantSettings` that reads
  the stored value as on at or after `ends_at` does three things in one transaction, holding the row
  lock that `updateAssistantSettings` already takes:
  - it stores the value as off;
  - it bumps `revision`, keeping `changed_by` / `changed_at` as who turned it on and when;
  - it records `assistant.settings.lapsed` with `M13.record_audit`: target the workspace,
    `before = {"act_without_asking": true}`,
    `after = {"act_without_asking": false, "enabled_by": <usr_…>, "enabled_at": <changed_at>, "ended_at": <ends_at>}`.

  **The time is read once the lock is held**, not before, so a request that waited on the lock
  while the 24 hours ran out sees them over. A second reader waits on the lock, then reads off and
  records nothing. M13 binds an entry's actor and
  source to its request's context, so the entry's actor is the member whose read recorded the end, not
  somebody who ended it. **When it ended is `after.ended_at`, exact whenever it is recorded.**
  `get_assistant_definition` (a `run` credential) never writes: it answers `act_without_asking` absent.
  An `updateAssistantSettings` that turns it on after an unrecorded end records the end first and then
  its own `assistant.settings.updated`, in that order.
* **Why not a sweep.** A scheduled pass would need a definer that walks every workspace, pinned in the
  guard manifest, and a `job` credential per workspace to write each audit entry, all for one timer.
  It would still leave its interval as a window, unless reads checked the time anyway. Checking on
  read has no window and no new definer. The one thing it defers is writing the audit entry, and
  nothing can act unasked while that entry is unwritten.
* The lapse with the changer's role (above) is unchanged and records nothing, as before.

**What the history records.** Each call the gate let through because of the setting carries
`approval: "act_without_asking"` and `enabled_by` on its `run.operation.*` event, as
`approval: "safe_after_untrusted"` does today; each `assistant_change` the setting answered is a
`run.pending_action.approved` event with the same two fields, and its row keeps
`answered_by_kind = "setting"` and the admin as answering actor. Those events are the assistant's
history (the live log pane, 7.3). The change itself is audited by the module that receives it, with
source `assistant`, exactly as today, so the audit log holds every change the assistant made, and the
setting's own entries above say over which interval it acted unasked and on whose authority.

**Undo** is unchanged (rule 7): the forward call is still made by the run with source `assistant`, so
`record_change` and `undo` read and match it as before.

**Visible while on.** The UI (M16) shows a banner on Home and in both builders whenever
`getAssistantSettings` answers `act_without_asking = true`, naming who turned it on and **when it ends**
(`ends_at`, in the viewer's time; amended 2026-12-02, OpenAgenticFramework#572: "The assistant is acting
without asking until {ends} (turned on by {name})." / "El asistente está actuando sin preguntar hasta
{ends} (activado por {name})."), with a one-click
"Turn off" for an admin (a `updateAssistantSettings` of `false`); a member who is not an admin sees the
banner and is told to ask an admin. The settings screen shows the toggle to admins only, off by
default, with the warning that the assistant will then create, edit, test and publish without asking,
and that it switches itself off 24 hours after it is turned on (amended 2026-12-02,
OpenAgenticFramework#572: "It switches itself off 24 hours after it is turned on." / "Se desactiva sola
24 horas después de activarla.").

**What the admin accepts, said plainly.** With the setting on, a model that has read outside content
can publish an agent or workflow with nobody asked: the human checkpoint the publish card was (section
*Which assistant tools carry settings*) is gone for the assistant, by design. What remains: the
on-behalf-of ceiling (R12, the user's own permissions), the per-call binding of each publish to the
revision and hash recorded on the action, undo of drafts, the audit, and the banner. The setting never
reaches a published agent or workflow at run time, so what was published runs under its own rules.

### A first build, and building without asking (amended 2026-11-27, OpenAgenticFramework#591)

**Owner decision (the maintainer, 2026-11-27, OpenAgenticFramework#591, option A):** while the assistant builds
something new, nothing is live, so it asks nothing until the first publish. The first publish keeps
**exactly one** card, removed only by a per-build switch, *Build and publish without asking*, or by the
workspace setting of *Acting without asking* above. Measured before, on the beta tester's install on
2026-11-27: a new workflow reached "ready to publish" only after a create card and a test-run card, on
a draft that had never been built or published.

**What a first build is.** In a conversation of mode `build_agent` or `build_workflow`, a **first-build
target** is an agent or workflow that **this conversation's run created** (a recorded `createAgent` /
`createWorkflow` change, which `record_change` admits only from the audit entry of the run's own call,
rule 7) **and that has never been published**. It is `BuildWaiver.unpublished` on the definition
(section 2). Membership is decided by the recorded create alone: an existing agent or workflow the
conversation was handed (its `target_id` at start) is never one, because the run did not create it,
and a target the run did create is one whatever field of the conversation later names it. A target stops being a first-build target the moment it is first
published, whoever published it (the assistant through its card, or a person by hand), and stopping it
later does not make it one again.

**The per-build switch.** `conversations.build_without_asking_at`, changed only with
`updateAssistantConversationSettings`:

* **Who:** the conversation's user, signed in (Kinds **session only**: an API key, a delegation, a `job`
  and every `run` credential are `auth.forbidden`), with role **builder or higher** (action
  `assistant.build_settings`: `min_role = builder`, `run_scope = "none"`, not `shareable`, not `job_ok`,
  declared by M15 like its other actions; no M01 change). A tenant admin who can read another person's
  conversation is `auth.forbidden`; anyone who cannot read it is `assistant.conversation_not_found`. The
  operation is in no tool's operation, so not in `ASSISTANT_ALLOWED_OPERATIONS` (R12, R20), and
  `run_scope = "none"` refuses every run at M01 step 1: the assistant can never turn it on.
* **Where:** a conversation of mode `build_agent` or `build_workflow`, and (amended 2026-11-28,
  OpenAgenticFramework#634) `change_agent` or `change_workflow`, where the same column and operation
  are *Change and publish without asking* with the rules of section 3 *Changing without asking*;
  `explain` and `onboarding` are `assistant.build_switch_unavailable`. A closed conversation is
  `assistant.conversation_closed`.
* **Scope:** this conversation only. It never writes `workspace_settings` and is never read by another
  conversation, another user or a run that is not this conversation's.
* **Off by default**; turning it on sets `build_without_asking_at` to now, off sets it null. A write of
  the value it already has is answered unchanged and records nothing.
* **Audited like the workspace setting:** every change is recorded by M15 with `M13.record_audit` as
  `assistant.conversation.settings_updated`, target the conversation (`target_kind = "conversation"`,
  its `asc_…`), `before` / `after` = `{"build_without_asking": <bool>}`, actor the user, source the
  caller's `ctx.source`, in the transaction of the write.
* `Conversation` gains `build_without_asking` (bool, false outside the two build modes and, from
  OpenAgenticFramework#634, the two change modes) and
  `build_without_asking_at?`; `ConversationSettingsIn(build_without_asking)` and
  `BuildWaiver(owner, created, unpublished, without_asking_at)` are kernel types of this contract, and
  `Assistant` (section 2) gains `update_conversation_settings(ctx, conversation_id,
  ConversationSettingsIn) -> Conversation`.

**What is waived.** M15 states the facts on `AssistantDefinition.build_waiver` (section 2); **M09
decides what they waive**, with its own lists (M09 *Amendments (2026-11-27, OpenAgenticFramework#591)*),
for an assistant run only, read at the moment of each decision:

| Card (in a `build_agent` / `build_workflow` conversation) | Switch off | Switch on |
|---|---|---|
| `tool_approval` for `agents.create` / `workflows.create` | not raised: a new draft is not live | not raised |
| the draft edits, locks and request tools | not raised (unchanged since OpenAgenticFramework#571) | not raised |
| `assistant_change` for `startAgentTestRun` / `startWorkflowTestRun` on a target in `unpublished` | stored **already approved** at creation | stored already approved |
| `assistant_change` for `publishAgent` / `publishWorkflow` on a target in `unpublished` (**the first publish**) | **created open: the one card** | stored already approved |
| `assistant_change` for a test run or publish on a target in `created` that has since been published | created open | stored already approved |
| `assistant_change` for any other target (one the conversation was handed, any agent or workflow it did not create) | created open | created open |
| `form` (connection set-up), and every card of a run that is not an assistant run | unchanged | unchanged |

An action answered this way is stored as the workspace setting's are (`answered_by_kind = "setting"`,
OpenAgenticFramework#572): approved inside M09 at creation, the run not put in `waiting`, every R14 / R25
/ R26 binding kept (this run, this operation and target, the revision and `content_hash` shown, used
once), and the answering actor is `owner`, the conversation's user. Its `run.pending_action.approved`
event says which rule answered it: `approval: "first_build"` or `approval: "build_without_asking"`, with
`enabled_by` = `owner`. No new answer kind is added, so `consume_approved_action` and the copies of who
may approve kept by M06 and M08 are unchanged.

**A change conversation keeps its cards** (issue rule 4): `change_agent` / `change_workflow` carry no
`build_waiver`, so only the workspace setting can answer their publish and test-run cards, exactly as
before, unless their own switch is on (amended 2026-11-28, OpenAgenticFramework#634: section 3
*Changing without asking*, through `change_waiver`).

**Read at every call.** The switch turned off reaches a running conversation at its next card; a target
published by hand leaves `unpublished` at the next call; the owner demoted below builder loses the whole
waiver at the next call. An action already answered stays approved and bound, as for the workspace
setting.

**Visible.** The builder (M16) shows the switch, labelled *Build and publish without asking*, in a
`build_agent` / `build_workflow` conversation to its user when their role is builder or higher, off by
default, with the line "For this build only. The assistant publishes without asking you. The workspace
setting does not change." It is not shown in a change, explain or onboarding conversation, nor to
anyone but the conversation's user. While it is on, the builder says so beside the switch. The
workspace banner of *Acting without asking* is unchanged. While the workspace setting is on, the
builder also says beside the switch, whatever the switch's own state, "Acting without asking is on for
the workspace: the assistant publishes without asking you, whatever this switch says." (es: "Actuar sin
preguntar está activado para el espacio de trabajo: el asistente publica sin preguntarte, diga lo que
diga este interruptor."), because M09 reads the workspace setting first and it answers every card the
switch would; the switch keeps its own value, which applies again once the workspace setting is off
(amended 2026-12-02, OpenAgenticFramework#572).

**What this gives up, said plainly.** Until now a person approved every test run the assistant made.
In a first build the test run runs with nobody asked: it runs the draft against the connections the
workspace already has, so an agent draft's tools act for real (each still raising its own run-time
`tool_approval` where the tool asks, since an agent's `tools`, `approval_off` and
`safe_after_untrusted` are not the assistant's to set), and a workflow draft can go further, because its
`tool.call` node settings are the assistant's to write (section *Which assistant tools carry
settings*), including after the run has read outside content (OpenAgenticFramework#571). Put end to end, in a
first build a model that has read outside content (a web page, a tool's result) can create a draft,
write it, and test-run it with nobody asked, because the create tools are waived after outside content
too: a create makes only a new draft, and the owner decided that nothing before the first publish asks.
That is the
trade the owner accepted: nothing is published, and the first publish is the checkpoint, bound to the
revision and hash it shows. With the switch on, that checkpoint is gone too, for this conversation's
own targets, on the authority of the person who turned it on. What remains: the on-behalf-of ceiling
(R12; call 2 of each action is authorised under the user's own permissions), the per-call binding of
each answered action, undo of drafts, the audit, and the switch's visible state.

### Changing an existing agent or workflow (amended 2026-11-27, OpenAgenticFramework#597)

**Owner decision (the maintainer, 2026-11-27, OpenAgenticFramework#597):** the assistant can change any agent or
workflow, in any state, and a published one keeps serving while it is changed.

1. **Opened from any agent or workflow page.** `createAssistantConversation` with mode `change_agent` /
   `change_workflow` and a `target_id` is admitted for a target in **any** state (draft, stopped,
   published) that the user can read; `assistant.target_not_found` otherwise, as today. The page's
   **Change with the assistant** opens it (M16), in every state.
2. **It changes the draft.** Every edit goes to the target's draft through the same tools. On a
   published target the draft is its **next version** (M06 section 3 *Changing a published agent*, M08
   *Changing a published workflow*): the live version keeps serving, nothing a customer sees moves, and
   publishing makes the next version live. The shipped prompt says so on a published target, in those
   words: the live version keeps running; the change goes to the next version; the person is asked
   before it is published.
3. **Approvals: risk-based (owner decision, 2026-11-27, OpenAgenticFramework#597, with
   OpenAgenticFramework#591 decision A).** On a target that **has ever been published**
   (`first_published_at` set, stopped or not), a draft edit asks only when it changes what the target
   can do or reach, as M09's one list `CHANGE_RISK` says (M09 section 2 *Changing a target that has been
   published*): tools, connections, allowed hosts, child agents, repository access, triggers, raising a
   limit, the model or provider, `long_lived`, runner labels, knowledge sources and workflow mappings
   ask; name, purpose, instructions and guidelines, examples, output schema, memory, reasoning strategy,
   creativity, max tokens, `summary_only` and lowering a limit do not. Its test-run and publish
   cards are raised as today, and the publish card shows the whole change against the last published version (for a stopped
   target, the version that was live when it stopped).
   The workspace setting of *Acting without asking* removes all of them, and so, for this
   conversation's own target only, does its *Change and publish without asking* switch (amended
   2026-11-28, OpenAgenticFramework#634: *Changing without asking* below). **Without either**, only a
   never-published target created in the same build conversation skips the cards (*A first build, and
   building without asking*); a never-published draft somebody made by hand and handed to a change
   conversation keeps its test-run and publish cards (unless its switch is on), and its edits are
   unclassified (nothing of it was ever live).
4. **Undo** of a draft edit on a published target is an ordinary draft write and is admitted, whatever
   it restores: the person asks for it in their own session, which is the approval (M09's write boundary
   covers only writes under the run's credential); undo of
   a create is refused once the target has ever been published (rule 7).

### Changing without asking (amended 2026-11-28, OpenAgenticFramework#634)

**Why.** Measured on the beta tester's install on 2026-11-28, in a `change_workflow` conversation
opened with **Change with the assistant**: every fix and every test run asked for an approval again,
because the per-build switch did not exist there (OpenAgenticFramework#591 left it out on purpose,
so that #597's risk-based cards applied). He asked for the same switch while changing as while
building.

**The switch.** The same column and operation as the per-build switch (`build_without_asking_at`,
`updateAssistantConversationSettings` with `build_without_asking`), so no new field crosses the
wire; in a `change_agent` / `change_workflow` conversation it is *Change and publish without asking*.
Everything the per-build switch says about **who** (the conversation's user, session only, builder+,
action `assistant.build_settings`, `run_scope = "none"`, in no tool's operation: the assistant can
never turn it on), **scope** (this conversation only), **off by default**, writes of the same value
and the closed conversation holds unchanged, with three additions:

* **Only a person who may publish the target.** Turning it on also needs `agent.publish` (for
  `change_agent`) or `workflow.publish` (for `change_workflow`) on the conversation's target, asked of
  M01 for that user at the write; without it the write is `auth.forbidden` and nothing changes.
  Turning it off skips that check (the per-build switch's other rules apply). The permission is asked again at every
  `get_assistant_definition` (section 2, `change_waiver`), so losing it ends the waiver at the next
  call even though the column stays set.
* **Off every time a change conversation starts.** It is a column of the conversation, so a new
  conversation on the same target starts with it off; nothing carries it from an earlier one.
* **Audited** as the per-build switch is (`assistant.conversation.settings_updated`, target the
  conversation, `before` / `after` = `{"build_without_asking": <bool>}`, actor the user, source the
  caller's `ctx.source`), with `mode` and `target_id` added to `after` so the audit log reads which
  target the conversation was changing.

**What it waives.** M15 states the facts on `AssistantDefinition.change_waiver` (section 2), only
while the switch is on; **M09 decides what they waive** (M09 *Amendments (2026-11-28,
OpenAgenticFramework#634)*), for this conversation's assistant run and **its own target only** (the
operation binding the target's kind, as M09 *Amendments (2026-11-27, OpenAgenticFramework#591)* item 2
binds it), read at the moment of each decision:

| Card (in a `change_agent` / `change_workflow` conversation) | Switch off | Switch on |
|---|---|---|
| `tool_approval` raised by `CHANGE_RISK` for a draft edit of the conversation's target (M09 section 2 *Changing a target that has been published*) | raised when the edit widens reach | **not raised**: the gate still classifies and records the change, marked as answered, so the write boundary has its record |
| `assistant_change` for `startAgentTestRun` / `startWorkflowTestRun` on the conversation's target | created open | stored already approved |
| `assistant_change` for `publishAgent` / `publishWorkflow` on the conversation's target | created open | stored already approved |
| any card for another agent or workflow (a helper agent, one it reads), `apis.request_add`'s import, `agents.create` / `workflows.create` | as today | as today |
| `form` (connection set-up), and every card of a run that is not an assistant run | unchanged | unchanged |

An action answered this way is stored as the per-build switch's are: approved inside M09 at
creation, `answered_by_kind = "setting"`, answering actor `owner`, the run not put in `waiting`,
every R14 / R25 / R26 binding kept, and its `run.pending_action.approved` event carries
`approval: "change_without_asking"` and `enabled_by` = `owner`. A draft edit the switch let through
carries `waived: "change_without_asking"` and `enabled_by` on its `run.operation.*` events beside
`approval: "change_risk"` and its elements. No new answer kind. The workspace setting is read first, as for the build waiver.

**The publish gate still holds** (M08 *Amendments (2026-11-28, OpenAgenticFramework#628)* point 3).
The switch answers the publish **card**; it does not touch M08's own refusal. `workflows.request_publish`
still creates no action while the draft's `last_test` is not `passed`, and a confirmed
`publishWorkflow` under the run's credential is still refused `workflow.test_not_passed` by step 10b,
because `override_failing_tests` is never admitted from a `run` credential. So with the switch on, a
workflow whose latest test of its current draft failed is not published, and the model is told to fix
and test again; only a person, in their own session, can publish it anyway with a reason. Nothing in
this section adds a way round that.

**Visible.** The builder (M16) shows the switch beside **Send** in a `change_agent` /
`change_workflow` conversation, labelled *Change and publish without asking*, to the conversation's
user when they may publish the target (the UI asks the target's own permissions, which it already
reads for the page's Publish button; the server's refusal above is the control), off by default, with
the line "For this conversation only. The assistant changes, tests and publishes this agent (or
workflow) without asking you. A workflow whose latest test failed is still not published. The
workspace setting does not change." While it is on, the builder says so beside the switch. While the
workspace setting is on, the builder says beside this switch too what section 3 *A first build, and
building without asking* has it say beside the build switch (amended 2026-12-02,
OpenAgenticFramework#572). It is loaded with the builder, so it adds nothing to the first load.

**What this gives up, said plainly.** On a target that is published, the switch removes the three
checkpoints #597 kept: a person seeing a change that widens what the target can do or reach (tools,
connections, hosts, limits raised), a person approving a test run that can act outside, and a person
approving the publish. With it on, a model that has read outside content can add a host or a tool to
a live agent and publish it with nobody asked, for this one target, on the authority of the person who
turned it on and could have published it themselves. What remains: the on-behalf-of ceiling (R12),
the binding of each answered action to the revision and hash it was created at, the write boundary's
record of every risky change, undo of the draft edits, the audit entries of the switch and of every
change, the switch's visible state, and, for a workflow, the publish gate on a failed test.

## 4. Events

Events are written to `m15_assistant.outbox` and read through the ADR 0015 pattern (ruling R10).

**Emitted**

| type | payload |
|---|---|
| `assistant.conversation.started` | `conversation_id`, `mode`, `target_id?`, `run_id` |
| `assistant.change.recorded` | `change_id`, `conversation_id`, `operation_id`, `target_kind`, `target_id` |
| `assistant.change.undone` | `change_id`, `target_id` |
| `assistant.onboarding.completed` | `user_id`, `skipped: bool`, `questions_asked` |

**Consumed**

| type | from | use |
|---|---|---|
| `run.pending_action.approved`, `run.pending_action.rejected` | M09 | the assistant's run resumes after a confirmation or rejection (M09 signals the run, ruling R14; M15 marks the conversation) |
| `run.run.succeeded`, `run.run.failed`, `run.run.cancelled`, `run.run.timed_out` | M09 | close the conversation when its assistant run ends (limit, failure, idle) |

**Credential (event-consumer rule).** M15's consumer loop (no credential) calls
M9's `m09_orchestrator.enqueue_event_job(event_id, 'm15')` (rulings R33, R38) for events of runs of kind
`assistant`; the job (`job` credential) writes only `conversations` and `outbox`. The pending-action
events need no write here: M9 itself signals the run (ruling R14), and the conversation's state follows
from the run's.

## 5. Errors

| code | status | en | es |
|---|---|---|---|
| `assistant.needs_provider` | 409 | Add an AI provider first so the assistant can talk. | Agrega primero un proveedor de IA para que el asistente pueda hablar. |
| `assistant.model_cannot_use_tools` | 409 | This model can't use tools, so it can't build for you. Pick another. | Este modelo no puede usar herramientas, así que no puede construir por ti. Elige otro. |
| `assistant.mode_unavailable` | 400 | The assistant can't do that yet. | El asistente aún no puede hacer eso. |
| `assistant.target_not_found` | 404 | The assistant could not find what you asked about. | El asistente no encontró lo que pediste. |
| `assistant.conversation_not_found` | 404 | Conversation not found. | No se encontró la conversación. |
| `assistant.conversation_closed` | 409 | This conversation has ended. Start a new one. | Esta conversación terminó. Empieza una nueva. |
| `assistant.change_not_found` | 404 | Change not found. | No se encontró el cambio. |
| `assistant.change_superseded` | 409 | Changed since — can't undo. Ask the assistant for the change instead. | Cambió desde entonces: no se puede deshacer. Pide el cambio al asistente. |
| `assistant.change_not_recorded` | 409 | That change was not made by this assistant, so it was not recorded. | Ese cambio no lo hizo este asistente, así que no se registró. |
| `assistant.change_not_undoable` | 409 | This change cannot be undone. | Este cambio no se puede deshacer. |
| `assistant.onboarding_question_limit` | 409 | The onboarding wizard asks at most five questions. | El asistente de bienvenida hace como máximo cinco preguntas. |
| `assistant.not_assistant_run` | 409 | That run is not an assistant run, so it has no assistant definition. | Esa ejecución no es una ejecución del asistente, así que no tiene definición del asistente. |
| `assistant.build_switch_unavailable` | 409 | Without asking is only for building or changing an agent or workflow. | Sin preguntar es solo para construir o cambiar un agente o un flujo de trabajo. |
| `assistant.turn_budget_reached` | 409 | The assistant reached its limit of changes or test runs for this message. Tell it how to continue. | El asistente llegó a su límite de cambios o pruebas para este mensaje. Dile cómo seguir. |

## 6. The fake

`FakeAssistant` implements `Assistant` in memory.

- `set_status(status)` scripts `needs_provider`, `model_cannot_use_tools(model)` or `ready(model)`.
- `start_conversation` creates a conversation with a fake run id and records the mode; phase 4 modes raise `assistant.mode_unavailable` unless `enable_workflows()` is called. After `enable_workflows()` the `build_workflow` and `change_workflow` modes start, and the workflow tools reach a `FakeWorkflows` through the public operations of the table above.
- `send_message` returns increasing sequence numbers; `script_reply(conversation_id, turns, changes)` appends turns and records changes as if the run had made them.
- `undo` compares a per-target revision kept in the fake (`bump_revision(target_id)` simulates another person's edit) and raises `assistant.change_superseded` when it moved.
- `record_change` derives the reversal from a scripted audit entry (`script_audit(request_id, actor_run, operation_id, before, after)`) through the real undo table; a request id with no entry, or one made by another actor, raises `assistant.change_not_recorded`.
- Onboarding counts questions and raises `assistant.onboarding_question_limit` on the sixth. `save_profile` keeps a `suggestion` in the order of section 3 *The onboarding suggestion*, as the service does: a skip clears it and counts no question; `question_asked` with it and no skip is `request.validation`; a save that completes the wizard sets it, **clearing it when the field is omitted**; a save of it alone sets it (amended 2026-11-27, OpenAgenticFramework#569).
- `get_assistant_definition(ctx, run_id)` returns the frozen definition of a conversation's assistant run: the shipped prompt, section 3's tool list, the `assistant_conversation` memory binding to that conversation's turns, the limits, and the `provider_ref` the fake recorded when `start_conversation` ran — a later `set_status(ready(other_model))` does not move it, which is ruling R22's point. Any other run's credential raises `auth.forbidden`, as does a run id the fake never started; a run id scripted as another kind (`script_non_assistant_run(run_id)`) raises `assistant.not_assistant_run`.
- The fake's definition carries `tool_pins` of a scripted stored `oaf/assistant` (`install_assistant_package(version, identity_digest)`), fixed at the run's first definition; a later `install_assistant_package` of a newer version moves the next run's pins, not this run's. With none installed, `get_assistant_definition` raises `platform.unavailable`.
- `set_act_without_asking(on, by)` (amended 2026-11-27, OpenAgenticFramework#572) sets the workspace setting as an admin session would; `get_assistant_definition` then answers `act_without_asking` from it at every call (absent while `by` is not admin+ in the fake's roles; `targets` from the conversation's recorded create changes and its own target), so a later `set_act_without_asking(False, ...)` reaches a run already started. `update_settings` refuses a `run`, `api_key` or `delegation` credential and a role below admin with `auth.forbidden`. Its clock is the fake's (`advance` moves it): the setting ends 24 hours after it was turned on, and the first `get_settings` / `update_settings` after that records `assistant.settings.lapsed` once (amended 2026-12-02, OpenAgenticFramework#572).
- `update_conversation_settings` and `script_published(target_id)` (amended 2026-11-27, OpenAgenticFramework#591): the switch as section 3 *A first build, and building without asking* says (session only, the conversation's user only, builder+, build modes only, audited on change); `get_assistant_definition` answers `build_waiver` at every call from the conversation's mode, its recorded create changes, the switch, and the targets scripted as published (absent while the user is not builder+ in the fake's roles).
- `update_conversation_settings` in a change conversation and `script_may_publish(user_id, target_id, allowed)` (amended 2026-11-28, OpenAgenticFramework#634): the switch as section 3 *Changing without asking* says (refused with `auth.forbidden` when the user may not publish the target); `get_assistant_definition` answers `change_waiver` at every call from the conversation's mode, its own target, the switch and the scripted publish permission (absent while the user is not builder+ in the fake's roles or may not publish).
- `fail_next(operation, code)` raises any code in section 5 or `auth.forbidden`.

## 7. Contract tests

Phase 3:

- `test_status_needs_provider_without_provider`
- `test_status_refuses_model_without_tool_calling`
- `test_conversation_refused_unless_ready`
- `test_messages_get_increasing_sequence_numbers`
- `test_turns_round_trip_tool_calls`
- `test_run_credential_reaches_only_its_own_conversation`
- `test_onboarding_refuses_sixth_question`
- `test_onboarding_skip_is_recorded`
- `test_profile_belongs_to_the_user`
- `test_onboarding_suggestion_is_kept_with_the_profile` (amended 2026-11-27, OpenAgenticFramework#569)
- `test_onboarding_skip_clears_the_suggestion` (amended 2026-11-27, OpenAgenticFramework#569)
- `test_change_is_recorded_with_reversing_call_derived_from_audit` (R19)
- `test_record_change_carries_no_box_supplied_reverse` (R19)
- `test_record_change_refuses_request_not_made_by_this_run`
- `test_undo_refuses_reverse_outside_reversible_table` (R19)
- `test_undo_cannot_answer_a_pending_action` (R19)
- `test_undo_never_publishes_connects_or_deletes_outside_its_own_creates` (R19)
- `test_undo_only_by_the_conversations_user`
- `test_undo_makes_reverse_under_on_behalf_of_scope_narrowed_to_one_call` (R32) — the context admits no other operation or target, and the audit source is `assistant`.
- `test_undo_of_create_refused_once_target_has_a_published_version` (minor m-2)
- `test_undo_refused_when_target_changed_since`
- `test_undo_twice_is_refused`
- `test_publish_goes_through_pending_action`
- `test_test_run_goes_through_pending_action`
- `test_assistant_cannot_approve_its_own_pending_action` (asserts M09's refusal through the public API)
- `test_allowed_operations_equal_the_tool_list` (R12, R20)
- `test_publish_without_approved_action_is_refused_by_m06` (R14, R20)
- `test_assistant_and_its_user_share_the_lock_and_race_on_revision` (m11)
- `test_assistant_changes_are_audited_with_source_assistant`
- `test_workflow_modes_unavailable_before_phase_4`
- `test_assistant_definition_admitted_for_its_own_run` — the five parts, and `provider_ref` is the run's recorded `RunScope.providers` entry (R22), unmoved by a later change of the tenant default
- `test_assistant_definition_refuses_another_run` (`auth.forbidden`, as for a run id that does not exist)
- `test_assistant_definition_refuses_a_non_assistant_run` (`assistant.not_assistant_run`)
- `test_assistant_definition_pins_the_stored_assistant_package` — one pin per section 3 tool of `platform_tools`, each `oaf/assistant` at the stored copy's version and identity digest (amended 2026-11-20, oaf-orchestrator#6)
- `test_assistant_definition_pins_are_fixed_for_the_run` — a newer `oaf/assistant` installed after the run's first definition moves neither version nor digest for that run
- `test_assistant_definition_without_a_stored_assistant_package_is_unavailable` (`platform.unavailable`: no box starts without its tools)
- `test_assistant_errors_have_en_and_es`
- `test_act_without_asking_is_off_by_default` (amended 2026-11-27, OpenAgenticFramework#572)
- `test_act_without_asking_only_an_admin_session_can_change_it` — a builder session, an admin's API key, a delegation and a run credential are each `auth.forbidden`
- `test_act_without_asking_is_not_an_assistant_operation` — `updateAssistantSettings` is not in `ASSISTANT_ALLOWED_OPERATIONS` and `assistant.settings.manage` has `run_scope = "none"`
- `test_act_without_asking_change_is_audited` — `assistant.settings.updated` with `before`, `after`, the admin and source `ui`; a write of the same value records nothing
- `test_act_without_asking_lapses_when_the_enabling_admin_loses_the_role` — demoted below admin, the next definition answers it absent
- `test_act_without_asking_targets_are_the_conversations_own` — `targets` holds the agents and workflows this conversation's run created and its own target, never another agent the user can see
- `test_assistant_definition_reads_act_without_asking_at_every_call` — turned off after the run's first definition, the next definition answers it absent
- `test_act_without_asking_ends_24_hours_after_it_was_turned_on` (amended 2026-12-02, OpenAgenticFramework#572) — `ends_at` is `changed_at` + 24 h; 1 second before it, the settings and the definition still answer it on; at it, **the definition is asked first**, while the stored value is still on and no settings read has recorded the end, and answers it absent (so the definition checks the time itself, not a value a settings read cleared); only then do the settings answer off with `ends_at` null
- `test_act_without_asking_end_is_audited_once` — after `ends_at`, a definition read records nothing; the next two `get_settings` record exactly one `assistant.settings.lapsed`, `before` / `after` as section 3 says, `ended_at` = `ends_at`. **Two first reads at once** after `ends_at` also record exactly one: that needs a real database's row lock, so it is the implementation's own real-only test (oaf-api `test_two_members_reading_after_the_end_record_it_once`, the first entry held open while the second read starts), with a second: a `updateAssistantSettings` that waits on the row lock while the 24 hours run out still records the end, because the time is read once the lock is held (oaf-api `test_a_put_that_waits_on_the_lock_across_the_end_records_the_end`)
- `test_act_without_asking_on_again_while_on_does_not_extend_it` — a `true` written while it is on keeps `ends_at` and records nothing
- `test_act_without_asking_turned_on_after_its_end_starts_a_new_24_hours` — `assistant.settings.lapsed` then `assistant.settings.updated`, and `ends_at` 24 h from the new change
- `test_build_waiver_only_in_a_build_conversation` (amended 2026-11-27, OpenAgenticFramework#591) — a `build_agent` and a `build_workflow` conversation's definition carries `build_waiver`; `change_agent`, `change_workflow`, `explain` and `onboarding` carry none
- `test_build_waiver_unpublished_is_the_conversations_own_never_published_creates` — `created` holds the agents and workflows this conversation's run created and never a target it was handed at start or another agent the user can see; one published (by hand or through its card) leaves `unpublished` at the next definition
- `test_build_waiver_lapses_when_the_user_loses_builder` — demoted below builder, the next definition answers it absent
- `test_build_switch_only_the_conversations_user_in_a_build_mode` — another user (an admin included), an API key, a delegation, a run credential and a viewer are refused; an `explain` or `onboarding` conversation is `assistant.build_switch_unavailable` (a change conversation admits it from OpenAgenticFramework#634)
- `test_build_switch_is_not_an_assistant_operation` — `updateAssistantConversationSettings` is not in `ASSISTANT_ALLOWED_OPERATIONS` and `assistant.build_settings` has `run_scope = "none"`
- `test_build_switch_change_is_audited` — `assistant.conversation.settings_updated` with `before`, `after`, the user and source `ui`; a write of the same value records nothing; the workspace setting is unchanged
- `test_change_conversation_opens_on_a_target_in_any_state` (amended 2026-11-27, OpenAgenticFramework#597) — `change_agent` on a draft, a stopped and a published agent each start; the definition carries no `build_waiver` in any of them
- `test_undo_of_create_refused_once_ever_published` — published then stopped, the undo of its create is `assistant.change_superseded`
- `test_build_switch_is_read_at_every_call` — turned off after the run's first definition, the next definition answers `without_asking_at` null
- `test_change_switch_carries_a_change_waiver_for_the_conversations_own_target` (amended 2026-11-28, OpenAgenticFramework#634) — on in a `change_agent` and a `change_workflow` conversation, the definition carries `change_waiver` naming the conversation's target and kind, and no `build_waiver`; off, it carries neither
- `test_change_switch_only_for_a_user_who_may_publish_the_target` — a builder without `agent.publish` / `workflow.publish` on the target is `auth.forbidden` and nothing is written; another user, an admin of another person's conversation, an API key, a delegation and a run credential are refused as for the build switch
- `test_change_waiver_lapses_with_the_role_or_the_publish_permission` — demoted below builder, or the target's share removed, the next definition answers it absent while the column stays set
- `test_change_switch_change_is_audited` — `assistant.conversation.settings_updated` with `before`, `after` and the conversation's mode and target; a write of the same value records nothing
- `test_change_switch_is_off_in_a_new_change_conversation` — a new `change_*` conversation on a target whose earlier conversation had it on starts with it off

The model list (amended 2026-11-28, OpenAgenticFramework#653):

- `test_list_models_tool_passes_its_arguments_through_in_the_price_order` — each of the seven arguments, `capability` among them, reaches `listModels` as sent, and every call sends `order = "price"`
- `test_assistant_prompt_asks_for_the_tools_capability` — `en` and `es`: the lines set `capability = "tools"` for a target with tools or an output schema, and name no value M04's `Capability` does not have
- `test_list_models_tool_reports_each_rate_as_its_source_row_has_it` — a null rate answers `null`, a known `0` answers `0`, any other its per-million value; a row with one null rate is `price_known: false`
- `test_list_models_tool_answers_the_reference_row` — with `cheaper_than`, the reference's row is in the answer in the same fields as a model, and `null` with `empty_because: "reference_price_unknown"` when it is not listed
- `test_assistant_prompt_sets_only_a_model_that_meets_every_requirement` — `en` and `es`: every requirement from the row, follow `next_cursor` while no row meets them, and when none is left say so and ask; never none while `next_cursor` is set
- `test_assistant_prompt_resolves_a_named_provider_to_its_exact_id` — `en` and `es`: an exact name ignoring case, never `query`, the chosen row's `provider_id` equal to it, and no match, several or `providers_more` asks
- `test_list_models_tool_reads_providers_once_and_only_without_a_provider_id` — one `listProviders` call with `limit = 200`, ids and names only, `providers_more` from its `next_cursor`; none when `provider_id` was sent
- `test_assistant_prompt_with_no_current_model_says_so_and_compares_nothing` — `en` and `es`: no model is set, so ask or list without `cheaper_than`, with no "cheaper" claim and no use of `empty_because`
- `test_list_models_tool_answers_the_reason_it_is_empty` — with `cheaper_than`, each of M04's four `empty_because` values is in the answer as M04 gave it, and an error is the tool's error, never an empty answer
- `test_list_models_is_not_gated_and_carries_no_setting` (negative control) — effect `read`, so no `tool_approval` is created for it, and a `tool_settings` entry naming it is refused by the type
- `test_model_list_prompt_is_served_only_to_a_run_whose_pins_carry_the_tool` — a conversation whose `tool_pins` were fixed on a package without the tool, claimed again by an `oaf-api` that ships the prompt lines: its prompt does not name the tool; a new conversation on the newer package gets them
- `test_a_model_change_on_a_published_target_still_raises_its_card` — the `agents.update_draft` that follows, changing `model`, raises its `tool_approval` with `change_risk` as `CHANGE_RISK` says, with the switch and the workspace setting off

Phase 4: `test_builds_workflow_through_public_api`, `test_checks_expressions_through_preview_endpoint`, `test_workflow_publish_goes_through_pending_action`, `test_workflow_test_run_goes_through_pending_action`, `test_workflow_tools_map_to_allowed_operations` (only `updateWorkflowDraft` is shared), `test_undo_of_assistant_created_workflow_refused_once_published`; `test_workflow_modes_unavailable_before_phase_4` still passes without `enable_workflows()`.

## 8. Phase

| Phase | Delivers |
|---|---|
| 3 | **Full:** status and model check, onboarding wizard and profile, agent build/change by conversation in the split view, explain, pending actions for publish/test/connect, undo. Exit checks: the 15-minute setup target on a clean VM; a non-technical tester builds and runs an agent unaided. |
| 4 | **Full (phase 4 start, P4S-34):** `build_workflow` and `change_workflow` modes, the workflow tools, expression checks through M08's preview, the same split view with the canvas in the right half (7.4). Exit check: a non-technical tester builds and runs a simple workflow unaided. |

## Handed to other contracts

- **Pending actions, approving them, and refusing the assistant's self-approval**: M09 (6.7: "Approvals of tools and of workflow steps use the same pending-action resource").
- **The provider form** shown in the assistant's place: M04's screen.
- **The connection set-up shown inline**: M05's screen.
- **Recording source `assistant`** on audit entries: the receiving module, from the credential (M01 resolves it; see Open questions).
- **The split view's right pane** (agent profile, canvas): M06's and M08's screens on M16 components.

## Open questions

3. **Onboarding profile scope.** 6.7 keeps answers "on the user's profile". This contract keeps them per (tenant, user), because the user identity is a global record with no tenant data (6.2). If they should follow the user across tenants, the profile becomes a global record not in 6.2's list.

Owners: 3 — M15 at phase 3 start.

**Resolved in fix round 1 (2026-10-29):** undo as a confused deputy — reversals derived server-side
from the audited change through a fixed table (ruling R19); the callee Kinds columns admit
`run (on-behalf-of)` (ruling R20); the assistant's lock holder is its user; publish and test runs need a
used-once approval.

**Resolved in the cross-check (2026-10-29):** the assistant's credential (was OQ 1) — ruling R12; who
performs a confirmed action (was OQ 2) — ruling R14; memory binding (was OQ 4) — M09 builds the
`assistant_conversation` binding from `StartRunRequest.conversation_id`; starting the assistant's run
(was OQ 5) — M09's `DefinitionRef(kind="assistant")`, started by `oaf-api` for M15 under the user's
session (an internal call, the one exception to "public API only").

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A77 (M9's `enqueue_event_job`, the `run.*` consumer; R38).
- **C:** C5 (tables admitting `job`), C17 (the assistant's on-behalf-of credential, R12, R20), C18
  (confirmed actions performed by the assistant's run, R14), C21 (`M09.start_run` with
  `kind="assistant"`), C45 (the confirmation gate), C46 (the undo table, R19); fix round 2: C53 (M9's own
  event definers), C54 (approvals bound to the revision, never by deadline, R25, R26), C64 (undo under the
  on-behalf-of scope, R32). Phase 4 start (glue#81): C101 (the workflow tools and the one shared
  operation).

## Amendments (2026-11-18, oaf-kernel#171)

Written from the M15 kernel types, undo table, fake and suite (oaf-kernel#171, rulings 1 to 4).

1. **Tool steps** (section 3 *Platform-provided tools*). The confirmed calls and second reads are named
   steps of the tool that makes them, for example `agents.request_publish.confirmed` → `publishAgent`
   and `agents.lock.renew` → `renewAgentLock`. Section 3's tool names are unchanged.
2. **The undo table's audit actions and revision** (rule 7). `createAgent` → `deleteAgent` (empty body)
   and `updateAgentDraft` → `updateAgentDraft` with the audited `before` values of the changed fields.
   Each row names the audit action of its forward call; the reversal's `If-Match` is the audited revision
   after the call; an entry that does not match the claimed call is `assistant.change_not_recorded`.
3. **Not undoable**: an update that changed nothing, a field with no audited `before`, a redacted value.
   Undoing twice is `assistant.change_not_undoable`; a target changed since is
   `assistant.change_superseded`.
4. **The undo context is bound to the reversing request** (M01 *Amendments (2026-11-18,
   oaf-kernel#173)*): its body digest and `If-Match`.

## Amendments (2026-11-19, glue#367)

1. **The expression tools' reads are named** (section 3 *Secondary reads for an on-behalf-of run*).
   `workflows.check_expression` (`previewExpression`) and `workflows.check_expression.check`
   (`checkExpression`) were refused for the assistant's run, because `workflow.read` carries
   `pinned_child` and no table named a read for them (measured on oaf-api#525). Each gains a row bound
   to `run_workflows`: a run or pinned sample of the workflow the run built or was asked to change, and
   for a check against a supplied `scope_shape` no tenant row at all (M01 *Amendments (2026-11-19,
   glue#367)*). A run or sample of any other workflow is still `auth.forbidden`.
2. **The run-item read is M9's** (M09 *Amendments (2026-11-19, glue#367)*): `get_step_items` admits
   the on-behalf-of run only while `previewExpression` is served and only for a run whose workflow is in
   `run_workflows`, re-asking the bound read on the run's workflow itself (round 1); a missing or
   unresolved target is refused for every read but a source-free `checkExpression`. Section 7's `test_checks_expressions_through_preview_endpoint` runs against these rows.

## Amendments (2026-11-20, glue#377)

1. **M15 declares one internal operation** (section 2). `DefinitionRef(kind="assistant")` named a
   platform-shipped definition that no module offered, so M9 could build no `EngineRunSpec` for an
   assistant run and the claim could start no box (oaf-orchestrator#110; oaf-kernel#238 was parked on
   it). `get_assistant_definition(ctx, run_id) -> AssistantDefinition` answers it: prompt,
   `platform_tools`, `memory_binding`, `limits` and `provider_ref`. Section 2's opening said M15 offers
   other modules nothing; it now says what it offers and to whom.
2. **The provider is the recorded one, not the current default** (section 1, the `provider_ref` row).
   `provider_ref` is the `RunScope.providers` entry M9 recorded at run start (ruling R22, now cited in
   the header list), never a fresh `M04.get_defaults`. A conversation's run is long-lived, so a tenant
   that changes its assistant model mid-conversation would otherwise move the running box's provider —
   and to a provider outside the scope the broker admits, which fails every later model call rather
   than the next run's.
3. **One caller, one credential** (section 2's operation table and the internal declaration). Caller
   `oaf-orchestrator` alone, kind `run`, and only that assistant run's own credential: another run's,
   and a `run_id` that does not exist, are both `auth.forbidden`; a run that is not an assistant run is
   `assistant.not_assistant_run` (new code, section 5, `en` and `es`). It is an internal call on
   `/internal/m15/v1/…`, not a public operation: it is not in the run's `allowed_operations`, so R12's
   `ASSISTANT_ALLOWED_OPERATIONS == ops(ASSISTANT_TOOLS) | {recordAssistantChange, appendAssistantTurns,
   listAssistantTurns}` still holds and the assistant's box cannot call it.
4. **The fake and the suite** (sections 6 and 7). The fake returns the frozen definition for an
   assistant run with the provider recorded at `start_conversation`, and refuses the two ways above;
   section 7 names `test_assistant_definition_admitted_for_its_own_run`,
   `test_assistant_definition_refuses_another_run` and
   `test_assistant_definition_refuses_a_non_assistant_run`.

## Amendments (2026-11-20, oaf-orchestrator#6)

The assistant's box started with no tools: the minimal engine offers only pins of the signed
`oaf/assistant` package, and no contract said how that package is stored or pinned, so nothing
supplied those pins (oaf-orchestrator#6 item 2). Four links were missing: `platform_tools` maps tool to
operation and names no package version or digest; oaf-box's release signs only `oaf/builtin`; the
engine reads `OAF_ASSISTANT_DIR=/opt/oaf/assistant`, which no image fills; and no installation stores
an assistant package to serve.

1. **`oaf/assistant` is a platform package like `oaf/builtin`** (section 3, *The `oaf/assistant`
   package*): built and signed in the same release step, stored in the installation the same way, and
   trusted under the same root, with the same development signing path.
2. **`AssistantDefinition` gains `tool_pins`** (section 2): one `ToolPin` per section 3 tool of
   `platform_tools`, at the version and identity digest of the stored copy, resolved at the run's first
   definition with `M05.pin_tools` (new *Depends on* row) and fixed for that run. No stored copy is
   `platform.unavailable`. `platform_tools` is unchanged and still decides the run's
   `allowed_operations` (R12).
3. **The pins are the run's frozen pins and reach the box through the normal path** (M09 and M05
   amendments of this date): `RunPins.packages`, `M05.package_mounts`, the runner's mount at
   `/oaf/packages/<64 hex>/`.
4. **The engine reads the pin mount** and refuses an assistant spec with no `oaf/assistant` pin;
   `OAF_ASSISTANT_DIR` stays a development fallback that only relocates the pinned identity's mount,
   which must still match the pin's digest and verify.
5. **The fake and the suite** (sections 6 and 7): `install_assistant_package` and three names,
   `test_assistant_definition_pins_the_stored_assistant_package`,
   `test_assistant_definition_pins_are_fixed_for_the_run` and
   `test_assistant_definition_without_a_stored_assistant_package_is_unavailable`.

## Amendments (2026-11-26, oaf-api#602)

1. **Rule 4: the assistant's draft writes take the edit lock** (M06 and M08 *Amendments (2026-11-26,
   oaf-api#602)*), so no tool holds it across an approval wait or a turn. Another user's live lock
   refuses `agents.update_draft`, `agents.add_tool`, `agents.remove_tool`, the workflow editing tools
   and a confirmed `agents.request_publish` / `workflows.request_publish`. Each answers
   `agent.locked` / `workflow.locked` with a plain sentence: another person is editing by hand, so tell
   the person being helped and try again once they say that editor is done. None of them is retried.
2. **The shipped prompt** no longer tells the assistant to hold and release the lock. `agents.lock` and
   `workflows.lock` stay in the tool set unchanged.

## Amendments (2026-11-26, oaf-orchestrator#147)

**Why.** An idle conversation held an orchestrator worker for its whole life: the onboarding run never
ended after the wizard, and the definition served the kernel's 600 s idle pause, so two idle
conversations held both workers of an install and the person's first agent run stayed `queued`
(M09 *Amendments (2026-11-26, oaf-orchestrator#147)*).

1. **The assistant's idle pause is 90 seconds** (section 1 *the limits*; section 2 `AssistantDefinition`
   `limits`). `get_assistant_definition` answers `limits.idle_pause_s = 90` for every conversation:
   a conversation waiting 90 s for the person is paused by M9 to a workspace snapshot and resumes on
   the next message, and the person sees only that answer. Its memory is the conversation's turns
   (`assistant_conversation`), which the resumed box reads again, so nothing said is lost. The wire
   carries the field because it differs from the kernel's default; every M9 reader since
   oaf-kernel#175 reads it.
2. **An onboarding conversation ends when its profile completes** (rule 3). `onboarding_profiles`
   gains `completed_at`, written by every save that sets an answer or `skipped` (not a
   `question_asked` count), including one on a profile already complete, and by no other. An `onboarding` conversation **has ended**
   once its person's `completed_at` is at or after the conversation's start. From then on:
   `get_assistant_definition` for its run answers `assistant.conversation_closed` (409), and
   `send_message` to it answers `assistant.conversation_closed` too, even before the run-ended job
   has closed the row (M9 itself refuses input to a run it is ending, so a message racing the
   completion is refused by one or the other). M9 asks only when the run is
   idle, so the assistant's turn in progress when the profile completes is finished and stored first,
   unless its box is lost first (M09 amendment of the same date, item 2);
   M9 then ends the run and the run-ended job closes the conversation as for any run end. A repeat
   onboarding conversation on a profile completed before it started is served until a save of its own
   completes the wizard again. Other modes are unchanged.
3. **Section 5:** `assistant.conversation_closed` is also `get_assistant_definition`'s and
   `send_message`'s answer for an ended onboarding conversation. **Rollout:** after the oaf-orchestrator
   that ends a run on that answer (M09 amendment of the same date). **Section 7** gains `test_assistant_definition_idle_pause_is_short`
   and `test_assistant_definition_of_a_completed_onboarding_is_closed`.

## Amendments (2026-11-26, OpenAgenticFramework#529)

1. **Publishing and test runs are approved on their change card, not per call.**
   `agents.request_publish`, `workflows.request_publish`, `agents.request_test_run` and
   `workflows.request_test_run` join `ASSISTANT_DRAFT_TOOLS` for `approval_off` only, as
   `ASSISTANT_REQUEST_TOOLS` (section *Which assistant tools carry settings*). Measured in the browser
   E2E of 2026-11-26: publishing one agent the assistant built asked the person three times -- a
   `tool_approval` for call 1, the "Publish this agent" `assistant_change` card, and a `tool_approval`
   again for call 2 -- and the third, after the card was approved, left the agent unpublished with
   nothing on screen saying why. What does not change: nothing is published without a person
   approving the card (M06 and M08 require `approved_action_id` from a run and consume it bound to
   the revision and `content_hash`); `safe_after_untrusted` is refused on both and never honoured by
   the gate, so after outside content both calls ask per call again (superseded 2026-11-27 by
   OpenAgenticFramework#548 and #571); `agents.create` and
   `workflows.create` keep their per-call approval. The test runs showed the same pattern in the
   same E2E (a per-call approval for the request, then the "Run a test" card) and take the same
   rule: nothing is run without a person approving the card, bound to the revision and content hash
   (and, for a workflow, the request). Lands in the order of section
   *The order this has to land in*: `oaf-kernel` (the set and the refusal), `oaf-orchestrator`
   (accepts the settings, and keeps its own `NEVER_SAFE_AFTER_UNTRUSTED`), then `oaf-api` (serves
   them).

## Amendments (2026-11-27, OpenAgenticFramework#548)

1. **The request tools carry `safe_after_untrusted` too.** `agents.request_publish`,
   `workflows.request_publish`, `agents.request_test_run` and `workflows.request_test_run`
   (`ASSISTANT_REQUEST_TOOLS`) carry `approval_off = true` and `safe_after_untrusted = true`; the
   2026-11-26 amendment above refused the second, and the type and M9's gate no longer do. Measured
   in the browser E2E of 2026-11-27: in the workflow builder the model read its test run's result
   with `runs.get` (outside content, rule 7), which raised `untrusted_input_seen`, so the confirming
   `workflows.request_publish` and a later request call each asked per call again -- four prompts for
   two decisions. The agent builder showed two because its model did not read a run before
   publishing. After outside content the card is still the decision: call 1 creates a card the person
   answers, and call 2 carries out only what the person approved, bound to the revision and content
   hash (and, for a workflow test run, the request; for an agent test run the box checks the input
   digest on the card) and used once. What a model that has read outside text can
   still do is write the card's `reason` line; the subject, the input shown and the binding are the
   platform's. Draft edits keep `safe_after_untrusted` false (superseded the same day by
   OpenAgenticFramework#571); `agents.create` and `workflows.create`
   keep their per-call approval in every case.

## Amendments (2026-11-27, OpenAgenticFramework#572)

Owner decision (the maintainer, 2026-11-27): a workspace setting that lets the assistant act without approval
cards, admin-only and off by default, to be built now.

1. **`workspace_settings`** (section 1) holds the setting per tenant, and **`getAssistantSettings` /
   `updateAssistantSettings`** (section 3) read and change it. Changing it is
   `assistant.settings.manage`: admin+, session only, `run_scope = "none"`, in no tool's operation.
   Every change is audited as `assistant.settings.updated` (section 3 *Acting without asking*).
2. **`AssistantDefinition.act_without_asking`** (section 2) carries the setting to M09, read at every
   `get_assistant_definition`, never frozen with the run's pins. Absent is off.
3. **M09 decides what it waives** (M09 *Amendments (2026-11-27, OpenAgenticFramework#572)*): the
   gate's `tool_approval` for an assistant run's section 3 tools, and the person's answer to an
   assistant run's publish and test-run `assistant_change`, which the setting answers
   (`answered_by_kind = "setting"`) with every R14/R25/R26 binding kept. Connection set-up, every card
   of a run that is not an assistant run, and every run-time approval of a published agent or
   workflow are unchanged.
4. **Supersedes for the setting's duration only** the rule of section *Which assistant tools carry
   settings* that `safe_after_untrusted` stays off on the draft tools and that creating keeps its
   per-call approval: with the setting off both stand exactly as written, and glue#571's change to the
   draft tools is independent of this one.
5. **Sections 6 and 7**: `set_act_without_asking` on the fake, and seven test names.
6. **Review round 1:** the audit source is `ui` (the caller's `ctx.source`), not a kind; the setting
   lapses while its `changed_by` is no longer admin+; it answers a publish or test run only on the
   conversation's own targets (`targets`).
7. **Rollout:** `oaf-kernel` (types, action, fake), then `oaf-orchestrator` (reads the field and
   tolerates its absence; the `setting` answer kind), then `oaf-api` (serves the setting and emits the
   field), then `oaf-ui` (the toggle and the banner).

## Amendments (2026-11-27, OpenAgenticFramework#571)

1. **Owner decision A: draft edits do not ask per call after outside content.** Every tool of
   `ASSISTANT_DRAFT_TOOLS` -- the agent and workflow draft edits, the two locks, the onboarding tools
   and the request tools -- carries `approval_off = true` and `safe_after_untrusted = true`, and M9's
   gate honours `safe_after_untrusted` on that set (minus `agents.create` and `workflows.create`,
   which it never exempts). This supersedes the rule "`safe_after_untrusted` stays `false` on every
   draft tool" (section *Which assistant tools carry settings*). Measured live on 2026-11-27: with
   one model, `tools.find` marked the run untrusted (`run.input.marked_untrusted`) and from then on
   every `agents.update_draft` raised a `tool_approval` -- four or more in two minutes before the
   publish. Why it holds: a draft is never live, and nothing in it runs or goes public until a
   person approves the test-run or publish card, which is bound to the revision and content hash
   it shows and used once. **Unchanged:** tools that act outside the draft still ask after outside
   content -- `agents.create` and `workflows.create` always, and every tool outside the set carries no
   setting. What this gives up, stated: a model that has read outside text can now edit a draft's
   instructions (or, on a workflow, node settings) without a per-call prompt. Nothing in the draft
   runs or is published until a person approves a test-run or publish card for that revision; what
   that card shows is unchanged by this amendment (a test-run card shows its input, and the publish
   card's diff is OpenAgenticFramework#457).

## Amendments (2026-11-27, OpenAgenticFramework#569)

**Why.** Onboarding asked up to five questions and saved the answers, then Home showed every person
the same "Build an agent / Build a workflow" choice: nothing visible used the answers. Measured on
2026-11-27: one run's last words were "Next, I can create a draft agent for that", which no screen
shows; another called `tools.find` after `onboarding.save_profile`, apparently to shape a
suggestion, and its box then failed (oaf-engines#99), so nothing was kept at all.

1. **The profile keeps one suggestion** (section 1; section 3, *The onboarding suggestion*):
   `OnboardingSuggestion {kind: agent | workflow, title (1-120), request (1-2000)}`, on
   `OnboardingProfile.suggestion` (null when none) and `OnboardingProfileIn.suggestion?`. Structured,
   because the screen needs which builder to open and what to send it, and free text from the run's
   last turn says neither reliably.
2. **The model fills it.** The final `onboarding.save_profile` carries it with the answers, in one
   call, and the shipped prompt asks for it and for no tool after it. `onboarding.save_profile`'s input
   schema gains `suggestion` with the limits above (an optional property, so its `schema_version` stays
   1). A skip clears it, whatever else the save carries; the save that completes the wizard sets it
   (null when absent); a suggestion alone completes nothing; `question_asked` with a suggestion and
   no skip is `request.validation`; a skip counts no question, so the limit never refuses it. If the
   save is refused, the model saves the answers again without it.
3. **Home shows it first** (rule 3): **Build this** opens the suggested builder (a new conversation,
   the normal way) with `request` prefilled in the message box and **not sent**; the person presses
   Send. The suggestion is cleared when that conversation's first message is sent, or on Dismiss.
   **Continue building** shows next to it whenever a build is open, and the generic choice stays
   below as "Or start from scratch". No suggestion, or one the person may not build, is the generic
   choice alone. No new operation: `createAssistantConversation`, `sendAssistantMessage` and
   `saveOnboardingProfile` as they are.
4. **The fake and the suite** (sections 6 and 7): `FakeAssistant.save_profile` keeps the suggestion as
   above; `test_onboarding_suggestion_is_kept_with_the_profile` (which also asserts that a suggestion
   alone completes nothing and that a completing save without it clears it) and
   `test_onboarding_skip_clears_the_suggestion` (with a skip at the five-question limit).
5. **Rollout.** `oaf-kernel` (the two models, the fake, the tests) first, because `OnboardingProfile`
   forbids extra fields and a reader on an older kernel refuses a profile that carries `suggestion`;
   then `oaf-api` (the column, the save, the prompt); then `oaf-box` (the tool's schema and code, which
   reach an install through the `oaf-engines` images that install `oaf-box`); then `oaf-ui`. Each step
   alone is safe: the prompt asks for a suggestion only when the tool's schema offers it, so an
   `oaf-api` ahead of the package changes nothing the model can send; until the package sends one,
   every profile has `suggestion: null` and Home shows the generic choice, as today.

## Amendments (2026-11-27, OpenAgenticFramework#591)

Owner decision A (the maintainer, 2026-11-27): no approval cards during a first build of a never-published
target the conversation created; one card at the first publish; a per-build switch, *Build and publish
without asking*, scoped to the conversation.

1. **`conversations.build_without_asking_at`** (section 1) holds the switch, and
   **`updateAssistantConversationSettings`** (section 3) changes it: the conversation's user only,
   session only, builder+, action `assistant.build_settings` (`run_scope = "none"`, in no tool's
   operation), `build_agent` / `build_workflow` only (else `assistant.build_switch_unavailable`, a new
   section 5 code). Every change is audited as `assistant.conversation.settings_updated`. `Conversation`
   gains `build_without_asking` and `build_without_asking_at?`.
2. **`AssistantDefinition.build_waiver`** (section 2) carries the facts to M09, read at every
   `get_assistant_definition`: the owner, the targets this conversation's run created, those of them
   with no published version, and the switch. Absent outside the two build modes and while the owner is
   below builder.
3. **M09 decides what it waives** (M09 *Amendments (2026-11-27, OpenAgenticFramework#591)*): the
   create tools' `tool_approval` in a build conversation; the test-run `assistant_change` of a
   first-build target; and, with the switch on, the publish and test-run `assistant_change` of any
   target the conversation created. Each is answered with the existing `setting` kind, actor the
   conversation's user, every R14/R25/R26 binding kept. The first publish of a first-build target stays
   open unless the switch or the workspace setting is on. A change conversation keeps its cards.
4. **Supersedes, for build conversations only,** "Creating keeps its per-call approval" and the
   statement of OpenAgenticFramework#571 that a person approves a test-run card before anything in a
   draft runs (section *Which assistant tools carry settings*; both now say so where they stand). Rule 5
   points at the new section. The workspace setting of OpenAgenticFramework#572 is unchanged and is read
   first.
5. **What "zero cards before publish" counts.** A first build's test runs still create an
   `assistant_change` row, stored approved (`status = "approved"`, `answered_by_kind = "setting"`,
   event `approval: "first_build"`), because the two-call protocol and its bindings are what make the
   test-run call safe. A card is an `open` pending action, so the check of the issue's first *Done when*
   line is: no pending action with `kind = "assistant_change"` and `status = "open"` before the publish
   request, and no `tool_approval` of the conversation's run.
6. **Sections 6 and 7:** `update_conversation_settings` and `script_published` on the fake, and seven
   test names.
7. **Rollout,** the order of OpenAgenticFramework#572: `oaf-kernel` (types, action, fake, suite), then
   `oaf-orchestrator` (reads `build_waiver` and tolerates its absence; the waivers), then `oaf-api`
   (the column, the endpoint, emits the field, and the shipped prompt stops telling the person a first
   build's test run waits for them), then `oaf-ui` (the switch). Each step alone is safe: until
   `oaf-api` emits the field every card is raised as today. The field and the prompt change ship in the same `oaf-api` release. A
   conversation whose run started before it keeps the prompt it started with (section 1), so its
   assistant may still say a first build's test run waits for the person; the run then gets the
   approval at once. That is a wrong sentence, not a wrong action: the waiver is the owner's decision
   for every first build, and no prompt is a control on it.

## Amendments (2026-11-27, OpenAgenticFramework#597)

Owner decision (the maintainer, 2026-11-27): change any agent or workflow with the assistant, in any state; a
published one keeps serving while its next version is changed.

1. **`change_agent` / `change_workflow`** open on a target in any state (section 3 *Changing an
   existing agent or workflow*), from **Change with the assistant** on every agent and workflow page.
2. **Edits go to the draft**, which on a published target is the next version (M06 / M08
   *Amendments (2026-11-27, OpenAgenticFramework#597)*). The prompt says so.
3. **A target that has ever been published asks by risk**: a draft edit asks when M09's `CHANGE_RISK`
   says it widens what the target can do or reach (M09 *Amendments (2026-11-27,
   OpenAgenticFramework#597)*); its test-run and publish cards as today, the publish card showing the
   whole change. The workspace setting removes all of them. Only a never-published target created in
   the same build conversation skips them (OpenAgenticFramework#591).
4. **"Never published"** for `BuildWaiver.unpublished` and for the undo of a create is
   `first_published_at` null (M06, M08), so stopping a published target never makes it first-build or
   undoable again.
5. **Section 7**: two names. **Rollout:** after OpenAgenticFramework#591's code, one order for all of OpenAgenticFramework#597, M09's (M09 *Amendments (2026-11-27,
   OpenAgenticFramework#597)* item 4): `oaf-kernel`, `oaf-box`, then `oaf-api`, where
   making a published target's draft writable ships **in the same release** as the write-boundary
   refusal, so there is no release in which a risky edit of an ever-published target is admitted
   unasked; then `oaf-orchestrator` (the gate); then `oaf-ui`.

## Amendments (2026-11-27, OpenAgenticFramework#598)

Measured on the beta tester's install, 2026-11-27: asked for *"a simple agent that checks the GitHub
stars of all public repos of an organization"*, the assistant called `tools.find` five times and
answered that no tool could list an organisation's repositories or read their star counts. Two
things were true at once: no tool reached GitHub's public API, and `web.fetch`, which could have
fetched it, was never surfaced, because `listTools` matched the whole query as one substring. M05
*Amendments (2026-11-27, OpenAgenticFramework#598)* adds the API catalogue and imported tools that
run (part B) and tightens the web tools (part A). This module's share is the assistant's tools and
the order it tries them in.

### Part B: the assistant adds an API

1. **`tools.find` searches both lists.** It sends `listTools` with `with_general = true` and, in the
   same tool call, `listApiCatalogue` with the same words (step `tools.find.catalogue`), and returns
   three groups: matching tools, matching catalogue entries that still have operations to add (*can
   be added*, each with `addable_public`, `addable_with_connection` and the `imports` it already
   has, so the model uses the tools that exist and adds only what is missing), and the general web
   tools. What is addable is judged **for this person and per mode**: an operation that exists only
   in a connection-backed import is still offered as a public import when it needs no connection,
   and one imported only through a connection the person cannot use is still offered with a
   connection. The assistant prefers a public import whenever the operations it needs are in
   `addable_public` (rule 3). An entry is left out of the second group only when both lists are
   empty. So one search shows the model that the GitHub API can be added even when
   no tool exists yet, and that `web.fetch` is there either way.
2. **`apis.describe`** reads one entry (`getApiCatalogueEntry`): its operations, which need a
   connection, and the connection kinds it accepts. A read; no setting.
3. **`apis.request_add`** follows the two-call protocol of the other request tools (section 3
   *Which assistant tools carry settings*). Call 1 creates an `assistant_change` through M09
   confirming `importApiFromCatalogue` on target kind `api_catalogue_entry`, id the slug, at the
   entry's `settings_revision` as `apis.describe` or `tools.find.catalogue` read it, with the content hash and the diff of `M05.approval_view` (the API, its
   host, each operation and the connection or *public data only*). Call 2, after the approval, is
   `importApiFromCatalogue` with `approved_action_id`; M05 uses it up once (R14, R26), and a retry
   with the same action id after a lost answer finishes the same import (M05 B3). Call 1 names
   `for_target_id`, the agent or workflow the API is for, which the content hash covers. The tool asks
   for **the fewest operations the request needs** (for the stars agent, `repos/list-for-org`), never
   the whole entry, and **no connection unless an operation needs one**; when one does and the
   person has none, it uses `connections.request_setup` first (rule 5: the assistant never connects
   an account). Then it adds the new tools to the draft with `agents.add_tool` /
   `workflows.add_node` as for any tool.
4. **Its approval rule** (following OpenAgenticFramework#572 and #591). Adding an API changes the
   **workspace's** tool list, which every builder then sees; it is not a change to a draft. So:
   - its card is raised by default, and `apis.request_add` carries `approval_off` and
     `safe_after_untrusted` like the other request tools (it joins `ASSISTANT_REQUEST_TOOLS` and
     `ASSISTANT_DRAFT_TOOLS`): the card is the approval, and a second per-call prompt in front of it
     protects nothing;
   - **the workspace's *Act without asking*** (#572) answers it at creation: M09 adds
     `importApiFromCatalogue` to the operations its setting answers (M09 *Amendments (2026-11-27,
     OpenAgenticFramework#598)*), `answered_by_kind = "setting"`, event `approval:
     "act_without_asking"`;
   - **a build conversation's waiver** (#591) answers it **only for a read-only, connection-free
     import of an enabled (trusted) entry, for a target this conversation created and never
     published** (coordinator decision on OpenAgenticFramework#602, 2026-11-27): `for_target_id` is
     in `build_waiver.unpublished` and `M05.approval_view` answers `first_build_eligible`. It is then
     stored approved with `approval: "first_build"`, so the stars agent's first build shows no card
     until its publish. **A connection-backed import, an import with any write operation, and one
     for a published target (or with no `for_target_id`) keep their card** (adding tools that reach
     private data or act is a card, the risk-based rule of OpenAgenticFramework#597).
5. **The assistant never imports a description** from a URL or a file (M05 B4): only catalogue
   entries, which are curated and pinned by digest.

### Part A: the fallback

6. **When nothing in the catalogue fits**, the assistant adds a general web tool to the draft
   (`web.fetch` to read a page or a public API's answer, `http.get` for a JSON API with headers,
   `http.request` only to write) and the host it needs to the draft's `allowed_hosts` (M06
   *Amendments (2026-11-27, OpenAgenticFramework#598)* rule 7), and says in the conversation which
   host it added and why. It prefers part B whenever an entry fits, because an API's operations
   return structured data where a page's text is fragile.
7. **When an entry is turned off**, `tools.find.catalogue` does not list it, and the same request
   falls back to rule 6 (for the stars agent, `http.get` with `api.github.com`).

### Contract shape

8. `ASSISTANT_ALLOWED_OPERATIONS` gains `listApiCatalogue`, `getApiCatalogueEntry` and
   `importApiFromCatalogue`; `createPendingAction` and `getPendingAction` are the shared gate, as for
   every request tool, and `test_allowed_operations_equal_the_tool_list` keeps the two lists equal.
   The prompt (en and es) states the order of rules 1, 3 and 6.
9. **Section 7** gains:
   - `test_tools_find_returns_catalogue_entries_and_general_tools_with_its_matches`
   - `test_request_add_creates_one_assistant_change_with_the_import_diff`
   - `test_request_add_confirmed_imports_once_and_a_second_use_is_refused`
   - `test_request_add_asks_for_no_connection_when_no_chosen_operation_needs_one`
   - `test_request_add_is_answered_by_act_without_asking`
   - `test_request_add_public_read_only_import_for_an_unpublished_target_is_answered_by_the_first_build_waiver`
   - `test_request_add_with_a_connection_or_for_a_published_target_keeps_its_card` (negative control)
   - `test_tools_find_offers_the_remaining_operations_of_a_partly_imported_entry`
   - `test_assistant_never_calls_create_openapi_import`

## Amendments (2026-11-28, OpenAgenticFramework#612)

1. **`workflows.request_test_run`** (oaf-box): `input` becomes optional. Omitted, the action's
   description says "Input: the newest item from the trigger, fetched when the test starts" and the
   confirmed `startWorkflowTestRun` sends `input_source: "trigger"`, bound by the digest M08 defines for
   it (M08 *Amendments (2026-11-28, OpenAgenticFramework#612)* point 3). Its `done` answer carries
   M08's `sample`, and `workflow.trigger_sample_failed` reaches the model with its `reason`.
2. **The prompt** (oaf-api, `en` and `es`): test a workflow that starts from a feed, a schedule or a
   webhook **without an input**, so the test uses the trigger's real sample; never make fields optional
   or add defaults so that an empty item passes a test; when the test answers that no sample could be
   fetched, tell the person why in plain words (a host to allow, a feed that does not answer) and ask for
   a sample if they want to test anyway.

## Amendments (2026-11-28, OpenAgenticFramework#611)

**The prompt is in the person's interface language, and says so** (section 2, the `prompt` row; the
onboarding kickoff). On an English install the onboarding assistant opened in Spanish: the prompt says
to reply in the language the person writes in, and before they write anything there is nothing to go
on. `get_assistant_definition` now serves the shipped prompt of the conversation's person's interface
language (M01 `users.language`, which the UI shows itself in), read from `M01.describe_users` at every
call like the two waivers, and **only** that one, ending with one line that names the language and says
to use it until the person writes in another. A language that cannot be read is the `en` prompt with no
such line, as before, never a guess. The onboarding kickoff names the same language, and
`listAssistantTurns` leaves out every kickoff text, with or without it (oaf-api#639).

## Amendments (2026-11-28, OpenAgenticFramework#628)

**A request like the Hacker News classifier digest works at its first test run** (product owner,
2026-11-28). M08 *Amendments (2026-11-28, OpenAgenticFramework#628)* gives the facts; this is how the
assistant uses them. The prompt half of it shipped in oaf-api#642.

1. **The procedure** (the shipped prompt, `build_workflow` and `change_workflow`): read the kinds'
   declared output shapes (`workflows.list_node_kinds`); get a real sample (a test run with the
   trigger's sample, M08 *Amendments (2026-11-28, OpenAgenticFramework#612)*, or the upstream node's
   items from the last test run); write a mapping only from fields the shape or the sample has; check
   it (`workflows.check_expression` with `{run_id, node_id}`, `{workflow_id, node_id}` or
   `sample_items`) and fix every `expression.field_missing` from its `available` list; test; on a
   failure fix and test again; **ask to publish only after a passing test of the current draft**
   (`Workflow.last_test.outcome = "passed"`, which M8 computes for the current draft only). It never makes fields optional so that an
   empty item passes.
2. **Tools.** `workflows.list_node_kinds` returns `output_shape` and `output_shape_variants`, and its
   description says what they are for. `workflows.check_expression` gains `sample_items` and
   `workflow_id` + `node_id` (at most one source, as today). `workflows.request_publish` creates **no
   card** while the draft's `last_test` is not `passed`; it answers the tool call with
   `workflow.test_not_passed` and that `reason`, so the model fixes and tests instead of asking a person
   to approve a publish M8 would refuse. It never sends `override_failing_tests`, which M8 refuses from
   a run anyway.
3. **Refusals the model is told how to answer** (the box's refused-call messages): on
   `workflow.test_not_passed`, nothing was published; test, read the failure, fix, test again, and do
   not ask the person to override (they can publish anyway from the workflow's page, and the card
   says so); on `workflow.build_target_exists`, a workflow already exists for this conversation:
   continue `details.workflow_id` (`workflows.get`), never create again.
4. **The publish card** shows `last_test` (M08 point 3.6): "Last test failed" (the run linked) or "No
   passing test". It also carries the override field, a reason, for a person with `workflow.publish`.
   Submitting a reason is that person's own `publishWorkflow` under their session (M08 point 3.5),
   never the run's approved action. The card reads `approval_view` when it is shown, so a test that
   failed after the card was created shows as failed.
5. **A new internal operation** (section 2's operation table gains this row):

| Operation | Callers | Credential kinds |
|---|---|---|
| `build_mode` (2026-11-28, OpenAgenticFramework#628) | `oaf-api` (M08's `createWorkflow`, in process) alone | run (the run in scope, never an argument) |

   `build_mode(ctx) -> "build_agent" | "build_workflow" | None`: the mode when the run in scope is the
   run of a conversation in one of the two build modes, else `None`, never an error. M08's refusal of
   a second create of the conversation's own target uses it (M08 point 4). Nothing else of the
   conversation is read.
6. **Section 7** gains `test_build_mode_names_only_the_run_in_scope`, `test_list_node_kinds_tool_passes_output_shapes_through`,
   `test_check_expression_tool_sends_sample_items_and_draft_node_sources`,
   `test_request_publish_creates_no_card_without_a_current_passing_test`,
   `test_request_publish_never_sends_an_override`, and
   `test_build_target_exists_is_answered_as_continue_the_existing_workflow`.

## Amendments (2026-11-28, OpenAgenticFramework#634)

Beta tester, 2026-11-28: while the assistant fixed his workflow in a change conversation, every fix and
test asked for approval again. The per-conversation switch now exists in change conversations too.

1. **The switch in `change_agent` / `change_workflow`** (section 3 *Changing without asking*): the
   same column (`build_without_asking_at`) and operation (`updateAssistantConversationSettings`),
   labelled *Change and publish without asking*; `explain` and `onboarding` stay
   `assistant.build_switch_unavailable`, whose text no longer says "only for building". Turning it on
   also needs `agent.publish` / `workflow.publish` on the conversation's target. Audited as the
   per-build switch is, with `mode` and `target_id` in `after`. Off whenever a conversation starts.
2. **`AssistantDefinition.change_waiver`** (section 2): `ChangeWaiver(owner, target_kind, target_id,
   without_asking_at)`, present only in a change conversation with the switch on, the owner still
   builder+ and still allowed to publish the target, read at every call.
3. **M09 decides what it waives** (M09 *Amendments (2026-11-28, OpenAgenticFramework#634)*): for the
   conversation's own target only, the `CHANGE_RISK` `tool_approval` (recorded `waived_by: setting`, so
   the write boundary of OpenAgenticFramework#597 is unchanged), and the test-run and publish
   `assistant_change`, answered with the existing `setting` kind, actor the owner, event
   `approval: "change_without_asking"`. Nothing for any other target, no import, no create.
4. **M08's publish gate stands** (OpenAgenticFramework#628 point 3): the switch answers a card, never
   M08's step 10b, and no run may send `override_failing_tests`, so a workflow whose latest test failed
   is still not published.
5. **Supersedes** the per-build switch's "the switch never exists on a change conversation" and the
   sentence of section 3 *A first build* that only the workspace setting answers a change
   conversation's cards; both now say so where they stand.
6. **Sections 5, 6 and 7:** the error's text; `script_may_publish` and the change modes on the fake;
   `test_build_switch_only_the_conversations_user_in_a_build_mode` no longer expects a change
   conversation to be refused; five new names.
7. **Rollout,** the order of OpenAgenticFramework#591: `oaf-kernel` (`ChangeWaiver`, the field, the
   fake, the suite, the error text), then `oaf-orchestrator` (reads `change_waiver`, tolerates its
   absence, the waivers), then `oaf-api` (the switch admitted in the change modes with the publish
   check, emits the field), then `oaf-ui` (the switch beside Send in a change conversation). Each
   step alone is safe: until `oaf-api` admits the switch in a change mode, no definition carries the
   field and every card is raised as today.

## Amendments (2026-11-28, OpenAgenticFramework#637)

Beta tester, 2026-11-28: a workflow's `output.artifact` step failed with a bare `box_exited` and no
reason, and the assistant kept adding and removing nodes and testing again, without end. With no cause
to read it tried random changes. These rules stop that.

1. **A per-turn budget, enforced by the engine** (M07's minimal engine, for a run whose memory binding
   is `assistant_conversation`). A turn is one input of the long-lived run, the unit `max_steps`
   already counts per (M07 rule 2). Per turn, at most **3 test-run requests**
   (`TURN_TEST_RUN_BUDGET`: calls of `agents.request_test_run` or `workflows.request_test_run`
   **without** `action_id`, the call that asks; the call that carries out an approved action is not
   counted again), and at most **8 draft edits once the turn is fixing** (`TURN_DRAFT_EDIT_BUDGET`:
   calls of `TURN_DRAFT_EDIT_TOOLS` = `agents.update_draft`, `agents.add_tool`, `agents.remove_tool`
   and the five workflow graph edits, counted from the turn's first test-run request or the first
   failed test run it reads with `runs.get`). Building before that is not counted: the three
   recorded sample builds take 7 to 9 edits in one turn, and the loop this stops is test, fail,
   change, test, whose edits all follow a test. This is intended: the budget limits fix churn, not building, and a
   turn's edits before its first test request or failed test are bounded by its step limit
   (`max_steps`, per input). A call past either is
   not made: the engine answers it as the tool's error `assistant.turn_budget_reached`, whose message
   tells the model to make no more changes this turn, end the turn with a summary of what it changed
   and tried, and ask the person how to go on. Nothing reaches M09 or the box for it. The constants
   and the two tool sets are the kernel's (`oaf_kernel.contracts.m15_assistant`).
2. **Repeated failures are named on the result.** Within one run, when `runs.get` shows a failed test
   run with the same `failed_step` and `status_reason` as an earlier failed test run of the same
   definition (a passing test run of it in between resets that), the engine adds `platform_note`
   to that result: the step, the code, how many times, and the instruction to stop changing things,
   say what was tried, and ask. The same note goes on a tool error with the same tool and code as an
   earlier one in the same turn, in its message.
3. **A failure with no cause is not guessed at.** When `runs.get` shows a failed test run whose
   `status_reason` is `box_exited`, an `exit_<n>` code or none, `platform_note` says no cause was
   recorded: read `runs.events` for that run once, and if no cause is there, tell the person it
   cannot be seen and stop, changing nothing.
4. **No add-then-remove churn.** When a turn removes a workflow node (`workflows.remove_node`) or an
   agent tool (`agents.remove_tool`) that the same turn added, the result carries `platform_note`
   saying so, and that the model must not add it back this turn but stop and ask.
5. **The prompt** (en and es) states rules 1 to 4 in the model's terms, and `LIMITS` in oaf-api's
   definition carries the two numbers beside `max_steps`. They are not fields of `AgentLimits`: the
   served definition is unchanged, and an engine that predates this enforces nothing (the prompt
   still says it).
6. **Section 5** gains `assistant.turn_budget_reached`.
7. **Rollout:** `oaf-kernel` (the code, its messages, the constants), then `oaf-engines` (the guard),
   and `oaf-api` (the prompt) in any order. The prompt alone is safe before the engine ships.

## Amendments (2026-11-28, OpenAgenticFramework#653)

**Why.** Beta tester, 2026-11-28, in a `change_agent` conversation: *"switch this agent to a smaller,
cheaper model from our OpenRouter provider"* was answered with *"Which model should I switch to?"*,
while `m04_providers.models` held 440 rows for that provider. M04 *Amendments (2026-11-28,
OpenAgenticFramework#653)* gives the route its filters and the comparison; this is the tool.

### 1. The tool

**`providers.list_models`** is a **read** (`effect = read`, M05) over `listModels`. The
box passes `provider_id`, `model_name`, `query` (M04's `q`), `cheaper_than {provider_id, model_name}`,
`capability` (M04's one value, as `listModels` already takes it), `limit` (1 to 50, **default 20**) and `cursor` through as sent, each optional, and always sends
`order = "price"`. With no `provider_id` sent, the step
`providers.list_models.providers` adds `providers`, each `{provider_id, name}`, and
`providers_more`, `true` when that one page is not all of them. Provider names are not unique and a
page of models may hold none of a provider's rows, so this list, and not `models`, resolves a name.

The answer is M04's: `models`, `next_cursor` (not `null` means the list is **not complete**)
and, only with `cheaper_than`, `reference` (the `cheaper_than` model's own row, or `null`) and
`empty_because`. Each model, the
reference too, is `provider_id`, `provider_name`, `provider_status`, `model_name`, `tools`,
`images`, `reasoning_modes`, `structured_output_native`, `embeddings`, `context_window`,
`price_per_million_input`, `price_per_million_output` and `price_known`, `true` only when **both** rates
are known. **An unknown (`null`) rate is never rendered as `0`, and a known `0` rate stays `0`.**

### 2. What the prompt says (`oaf-api`, `en` and `es`)

- **A provider the person names is resolved to its exact `provider_id`**: the one entry of `providers`
  whose `name` equals it, ignoring case, passed as `provider_id` and **never through `query`**. No
  match, several, or `providers_more`: ask. **Before the change is proposed, the chosen row's
  `provider_id` must equal it.**
- For "cheaper" or "smaller" (the catalogue has no size: say it is read as cheaper), call it with
  `cheaper_than` the target's current model and, when the target has tools or an output schema,
  `capability = "tools"`. **Set a model only if its row meets every requirement** of the target; one
  the row does not state is not met. If no row on the page does and `next_cursor` is set, **follow it**;
  if none is left, **say so and ask**. M04 takes one value and `tools` covers both, since M06 accepts a
  tools-capable model for an output schema; `structured_output_native` would leave those out. Anything
  else the target uses (images, a reasoning mode, the context it needs) is read from the row. Say which and why, with **both rates** of both models (the current one's
  from `reference`), and set it.
- **Never say no suitable model exists while `next_cursor` is set.**
- When `cheaper_than` answers no such model, say why from `empty_because`, **state the trade-off and
  ask**. When it answered models and **none meets the target's requirements**, `empty_because` is
  `null`, since the list was not empty: name the requirement they fail instead.
- **With no current model, say that no model is set, so nothing can be compared**, and ask, or list
  without `cheaper_than` and **without calling any of them cheaper**. Such a list has no
  `empty_because`: when it is empty, say only that nothing was listed.
- **Never call a model cheaper from what it remembers** about prices, and **never claim speed**: the
  catalogue has no latency.

**These lines are served only when the run's `tool_pins` name `providers.list_models`.** `tool_pins` are
fixed for a run (section 2) and `prompt` is not: M15 answers the prompt shipped with the `oaf-api` that
serves the claim, and M9 reads the definition at every claim, so a run resumed after an upgrade would
otherwise be told to call a tool its package does not carry.

**The same holds for `platform_tools`**: the definition answered at a claim names a package tool, and
its steps, only when the run's `tool_pins` name it, since the pins are exactly the package tools of
`platform_tools` (section 2). A run that pins a tool the release no longer has is
`assistant.conversation_closed`, and M9 ends it as it does a finished onboarding.

### 3. What this does not change

- **The change-risk card still comes up** (#597). `model` is not in `CHANGE_RISK`'s allowlist (M09
  section 2 *Changing a target that has been published*), so the `agents.update_draft` that sets it asks
  as before, unless #634's switch or #572's setting is on.
- **The read is not gated.** A `read` never reaches the one approval gate, the tool is outside
  `ASSISTANT_DRAFT_TOOLS` and **carries no `tool_settings` entry**, and it **names no `agent_id` or
  `workflow_id`**, so `CHANGE_RISK` has no row for it.

### 4. Contract shape and rollout

1. `ASSISTANT_ALLOWED_OPERATIONS` gains `listModels` and `listProviders`, and
   `test_allowed_operations_equal_the_tool_list` keeps the two lists equal. `SECTION_3_TOOLS` gains
   `providers.list_models` and `TOOL_STEPS` its one step.
2. **Section 7** gains the twelve names of *The model list* there.
3. **Rollout:** `oaf-kernel`, then `oaf-api` (M04's routes), then `oaf-box` (the tool and its
   `oaf/assistant` manifest entry), and the **prompt last**. An installation takes the `oaf-api` whose
   tool list has the tool in the same release as that package or after it: a stored copy without it is
   `platform.unavailable` for every new conversation (*The `oaf/assistant` package*, Pin). `oaf-ui` is
   unchanged.

## Amendments (2026-11-28, OpenAgenticFramework#667)

1. **`connections.request_setup` asks no call approval** (M09 *Amendments (2026-11-28,
   OpenAgenticFramework#667)* item 1). Rule 5 is unchanged: the assistant never connects an account.
2. **`connections.list` works for an assistant run.** M05 section 3 already admits `run
   (on-behalf-of)` to `listConnections` and `listConnectionKinds`; `oaf-api` did not. Both now do, for
   metadata only. `listConnections` is a user read of `connection.read`: exactly the connections the
   conversation's user may read, and a plain run none. Nothing else of M05's connections admits a run.
3. **What this install can connect** (M05 section 3). `ConnectionKind` gains `setup_needed`, the
   operator's work before a connection of that kind can be completed here, empty when there is none:
   `oauth_app` (the workspace has no OAuth app for the kind's provider), `public_https_address` (the
   API's recorded public origin is one the provider refuses as a redirect: Google takes only
   `https://` on a public host name, or `localhost`), `mail_route` (the email kind, until
   OpenAgenticFramework#668). It is guidance, never a permission: nothing is refused because of it.
4. **The prompt** (en and es): look with `connections.list` (and `kinds: true`) before asking; when
   `setup_needed` is not empty, say what the operator must set up instead of asking; only the status
   `connected` means connected, any other answer is said as "not connected" and not asked again until
   the person says so.
5. **The screen** shows a connection form as the Connect account set-up in both builders and wherever
   pending actions are answered, never as a plain approval, and answers the form itself once the
   connection is set up, so the build goes on.

## Amendments (2026-11-29, OpenAgenticFramework#664)

Beta tester, 2026-11-29: the assistant's place offered "Continue building" for any open build
conversation, a health check that created nothing and a build published hours before included, and no
operation could close one.

1. **`target_id` stays null in a build conversation.** A `build_*` conversation is opened before its
   target exists, and a conversation's target never changes after its insert (section 1). What a build
   made is its recorded `createAgent` / `createWorkflow` changes (ruling R19), the set
   `BuildWaiver.created` and M08's one-build-target rule (OpenAgenticFramework#628 point 4) already use;
   neither is changed.
2. **Builds in progress** (`listAssistantBuilds`, action `assistant.read`). An open `build_agent` /
   `build_workflow` conversation of the caller is **in progress** when one of these holds, where
   its creates are those of the kind its mode builds (`createAgent` in `build_agent`, `createWorkflow` in
   `build_workflow`) and a create of the other kind counts for nothing:
   - **it has a draft:** a target it created (a create that is not `undone`) exists, is visible to the caller and has
     **never been published** (`first_published_at` null, the test of `BuildWaiver.unpublished`);
   - **it has no recorded create, an undone one included, and waits on the person:** its run has an open pending action, or the last
     stored turn is the assistant's own message and its text ends with a question mark.

   A run that ends closes its conversation (section 4), so an ended run is offered at most until that
   job runs; its conversation then says it ended.

   So a build whose targets are all published, deleted, undone or no longer visible is finished
   whatever its last message says, and a chat that created nothing and asks nothing is not a build in
   progress. Nothing is stored: it is read at each call, so rows from before this amendment need no
   data repair. Newest conversation first, every open build conversation looked at until 20 builds are
   found. A pending action is read from M09 under the caller's own session, and only when a conversation could be
   in progress for nothing else. M09 never refuses it to that session: `list_pending_actions` is
   tenant-wide, admits every session of the workspace and asks no role or sharing (M09 section 2,
   *Credential kinds*, and section 3 `listPendingActions`), so `listAssistantBuilds` declares no refusal
   of it. An M09 that cannot be reached is the platform's `platform.unavailable`, as on every operation
   that calls it, never "nothing waits".
3. **`AssistantBuild`** is `{conversation: Conversation, draft: {kind, id, name, updated_at} | null,
   waiting: bool}`: the draft it would continue (the one touched last when there are several), or null
   with `waiting` true. The UI's notice names the draft and when it was last touched, and offers
   **Discard**.
4. **Discard** (`discardAssistantConversation`, action `assistant.converse`, the conversation's user
   only; anyone else, an admin included, is answered `assistant.conversation_not_found`). It closes the
   conversation with `closed_reason = 'discarded'` and audits `assistant.conversation.discarded`, in one
   transaction, and does nothing else. A conversation already closed, for whatever reason, is answered
   as it is. **It writes nothing to the draft, its changes or their undo.** The run is ended by the rule an
   ended onboarding already has (*Amendments (2026-11-26, oaf-orchestrator#147)*): `send_message`
   refuses a closed conversation, and `get_assistant_definition` for the run of a conversation closed as
   `discarded` answers `assistant.conversation_closed`, so M09 ends it at idle, or at its next claim if
   it was paused. Discard is not a stop button: a turn already under way may
   still finish, and what it changes is recorded and undoable like any change of the conversation:
   `recordAssistantChange` and `appendAssistantTurns` take the run's own writes whatever the
   conversation's state, as they do today, and neither goes through the definition read.
   A card it had asked stays until it is answered or expires, and answering
   it starts no box.
   Neither operation is in `ASSISTANT_ALLOWED_OPERATIONS`; no event is emitted.
5. **Dependencies** gain `M09.list_pending_actions`, whose Kinds admit the session. `closed_reason` gains `discarded`.
6. **Section 7** gains, in `oaf-api` over the real database,
   `test_builds_in_progress_are_drafts_and_waiting_conversations`,
   `test_a_published_build_is_not_in_progress`,
   `test_discard_closes_the_conversation_not_the_draft`,
   `test_discard_is_the_conversations_user_alone` (another user and an admin are
   `assistant.conversation_not_found`, a run is refused its kind),
   `test_discard_of_a_closed_conversation_keeps_its_reason` and
   `test_assistant_definition_of_a_discarded_conversation_is_closed`.
7. **Rollout:** no kernel type changes: both shapes are M15's own section 3 bodies, as `ConversationPage`
   is. `oaf-api`, then `oaf-ui`.

## Amendments (2026-11-29, OpenAgenticFramework#664: Discard ends the run)

Follow-up to *Amendments (2026-11-29, OpenAgenticFramework#664)* point 4, which left a run whose box was
up and idle able to take a direct `sendRunInput` until M09 next asked.

1. **After its close is committed, `discardAssistantConversation` cancels the conversation's run** with
   `M09.cancel_run` (reason `conversation_discarded`) under the caller's session. A paused or waiting run
   ends there, its open cards with it; a claimed one is ended by its lease holder, and takes no input
   meanwhile (M09, same date). This supersedes point 4's "and does nothing else" and its last sentence
   about a card, for a run that was cancelled.
2. **The close is never undone by the cancel.** `run.not_found`, `run.not_cancellable` (it ended already)
   and `auth.forbidden` (the caller may not run agents, so may not cancel) are not errors: the
   conversation is discarded, and the definition read of point 4 stays the rule that ends the run. Any
   other refusal, an M09 that cannot be reached included, is answered; a repeat of a conversation closed
   as `discarded` writes nothing and cancels again, so a retry finishes it. A conversation closed for
   another reason is answered as it is and nothing is cancelled.
3. **A start that fails after a discard does not rewrite it:** the failed start's close writes only a
   conversation that is still open.
4. **Dependencies** gain `M09.cancel_run`, whose Kinds admit the session.
5. **Section 7** gains, in `oaf-api`, `test_discard_cancels_the_run_after_it_closes_the_conversation` and
   `test_a_discard_repeated_retries_the_cancel`.
6. **Rollout:** `oaf-orchestrator` (M09 *Amendments (2026-11-29, OpenAgenticFramework#664)* item 1),
   then `oaf-api`. The other way round, a run asked to cancel could still accept an input nobody answers.

## Amendments (2026-11-28, OpenAgenticFramework#657)

1. **`workflows.request_triggers`** starts or stops a published workflow's triggers. Input:
   `workflow_id`, `enabled` (true to start), `reason?`, and on call 2 `action_id`.
   - **Call 1** reads the workflow. Not published: the tool's error `workflow.not_published`, no card (the
     model is told publishing is what arms the triggers). Otherwise it creates an `assistant_change` at
     the draft revision confirming `startWorkflowTriggers` or `stopWorkflowTriggers`, with
     `request_digest` = `body_digest({"version": <live version>})` and the version and the workflow's
     name in the description. The card's title is M09's and its diff M08's, whatever the tool sends
     (M09 and M08 *Amendments (2026-11-28, OpenAgenticFramework#657)*, points 1 and 5).
   - **Call 2** reads the action back and makes `.start` or `.stop` **only** for an approved, unused
     action of this run that confirms that operation on that workflow, with the version read from the
     live workflow, and only when the action's digest is that version's. `enabled` must be the
     direction the card confirms: a card of the other one is refused. A publish in between is
     `workflow.live_version_changed` and needs a new card; the tool says so and does not ask by itself.
2. **The card and "without asking".** Starting or stopping what is live is the change-risk card's
   *triggers* row (OpenAgenticFramework#597): **a card, always, unless the existing rule for a
   change-risk card waives it** (M09 *Amendments (2026-11-28, OpenAgenticFramework#657)* point 2). So
   with the workspace's *Act without asking* on, for this conversation's targets, or a change
   conversation's *Change and publish without asking* on, for its own target, the card is answered at
   creation and the tool answers `approved`. A build conversation's *Build and publish without asking*
   does **not** answer it: it answers the publish that arms the triggers, and a change to a
   published workflow's triggers asks.
3. `startWorkflowTriggers` and `stopWorkflowTriggers` join `ASSISTANT_ALLOWED_OPERATIONS`.
   `stopWorkflow` does not: the assistant never stops a workflow.
   `ASSISTANT_REQUEST_TOOLS`, `ASSISTANT_DRAFT_TOOLS`, `PHASE_4_TOOLS` and `M08_OPERATIONS` gain the
   tool and its operations.
4. **The prompt** (en and es): when a person asks to start, stop, pause or resume a published
   workflow's triggers, schedules or watchers, use this tool, say which version the card is for, and
   wait for the approval; never publish again to restart them. **Served only when the run's `tool_pins`
   name the tool**, as *Amendments (2026-11-28, OpenAgenticFramework#653)* section 2 says and why.
5. **Rollout.** Code merges in this order, and merging deploys nothing (an install runs what
   `release.yaml` pins): this contract; `oaf-kernel`, a library no install runs until a service pins it;
   `oaf-triggers` (honours `operation_id`); `oaf-orchestrator` (its platform-tool list knows the tool, else
   it refuses the run's spec with `engine_spec_invalid`); `oaf-box` (the executor) and `oaf-engines`
   (which ships it); `oaf-api` last. **On an install**, `oaf-triggers`, `oaf-orchestrator` and the engines
   may be upgraded at any time before `oaf-api`, in any order, with no effect: an api on an earlier
   kernel names neither the tool nor the operations, so nothing offers or sends them, and it pins from
   the new `oaf/assistant` package only the tools it knows. **`oaf-api` on the new kernel starts only on an
   install that already has all three**: its definition names every kernel tool in `platform_tools` and pins
   them from the stored package, so with an older package every assistant run is `platform.unavailable`.
   The release pins the four in one change, the api's entry never ahead of the others, and the platform
   package is installed by the release's install step before the api starts (section 3 *The
   `oaf/assistant` package*). A rollback of the engines rolls the api back with it.
6. **Section 7:** `test_triggers_request_goes_through_pending_action` (oaf-api).

## Amendments (2026-12-02, OpenAgenticFramework#572: the switch while the workspace setting is on)

Measured on the fake and in the UI code on 2026-12-02: with the workspace's *Act without asking* on, the
builder still showed "Build and publish without asking (off)" beside **Send**, which reads as "you will
be asked" while M09 answers the card by the workspace setting (read first, M09 *Amendments
(2026-11-27, OpenAgenticFramework#591)* item 2).

1. **Section 3 *Visible*** (both switches): while `getAssistantSettings` answers
   `act_without_asking = true`, the builder says beside the switch that the workspace setting is on and
   the assistant publishes without asking, whatever the switch's state. The switch is still shown with
   its own value and can still be changed: it applies again once the workspace setting is off.
2. **No wire change.** The builder already reads `getAssistantSettings` for the banner; nothing is
   added to any operation, type, event or audit entry, and no module but M16 changes.

## Amendments (2026-12-02, OpenAgenticFramework#572: it switches itself off after 24 hours)

Owner decision (the maintainer, 2026-12-02, OpenAgenticFramework#572): the workspace setting switches itself
off 24 hours after it was turned on; customers keep it, admins only, as built; the banner and the
audit log are enough notice.

1. **Section 3 *It switches itself off after 24 hours***: `ends_at` = turned-on `changed_at` +
   `ACT_WITHOUT_ASKING_LIFETIME` (24 h); effectively on only before it, checked by the one computation
   every read uses; no background job, with the reason; the end recorded once as
   `assistant.settings.lapsed` by the first settings read or change after it, holding `ended_at`.
2. **`AssistantSettings` gains `ends_at?`** (non-null only while effectively on). An optional
   response field: no request changes, no new operation, no migration (`changed_at` already holds the
   start). `ACT_WITHOUT_ASKING_LIFETIME` is a kernel constant of this contract.
3. **Visible**: the banner names when it ends, and the settings warning says it ends by itself, in en
   and es.
4. **Section 6**: the fake's clock decides the end. **Section 7**: four test names.
5. **Rollout.** Kernel first (the type and the fake), then `oaf-api` (the check, the audit, the field in
   `openapi/v1.json`), then `oaf-ui` (the banner). An api on the old kernel never ends it, which is
   today's behaviour; a UI before the api shows no end time, as today. No other module changes: M9
   reads only whether the definition carries `act_without_asking`.

## Amendments (2026-12-03, OpenAgenticFramework#743)

**The assistant searches recipes instead of carrying one prompt rule per case.** Between 30 Nov and 3 Dec the prompt gained a paragraph after each failure on the beta tester: a feed watcher's item shape, a workflow's `tool.call` reaching a site only through its connection, publishing a workflow's agent before its test, collecting several sources in one scheduled run, and downloads through `files.save_artifact`. Each was served on every turn, in two languages, and checked against nothing. Those paragraphs are now recipes in M08's catalogue (M08 *Amendments (2026-12-03, OpenAgenticFramework#743)*).

1. **Tool `recipes.find`** wraps exactly `listRecipes` (rule 1). It takes `{q, limit?}` and is a read. It joins `WORKFLOW_TOOLS`, `PHASE_4_TOOLS` (so `ASSISTANT_PACKAGE_TOOLS`: `oaf/assistant` 0.6.0 carries it) and `M08_OPERATIONS`, and `listRecipes` joins `ASSISTANT_ALLOWED_OPERATIONS`. Its answer is the platform's own text, so the box does **not** mark it untrusted. It counts against no turn budget.
2. **Its secondary read**: the row `listRecipes`, `workflow.read`, bound to `catalogue`, as `listNodeKinds`.
3. **The prompt.** The moved paragraphs leave both prompts. A run whose `tool_pins` carry `recipes.find` is served one line through the per-tool lines (*Amendments (2026-11-28, OpenAgenticFramework#653)* section 2): before it builds, changes, tests or repairs a workflow or agent, it calls `recipes.find` with what the person asked for and follows the recipe's steps and limits. The trigger is unconditional, on purpose: a condition such as "a node kind or tool new to this conversation" leaves gaps a model reasons its way through. **A run whose pins do not carry it** (started on a copy before 0.6.0, or an install whose box is not re-pinned yet) is served every recipe as text instead (`render_recipes`), so it keeps today's guidance, from the same source.
4. **A copy without it** (`OPTIONAL_PACKAGE_TOOLS = {recipes.find}`). M15's `pin_package_tools` refuses an `oaf/assistant` copy whose manifest lacks a package tool (`platform.unavailable`), except a tool in this set. A run whose newest stored copy lacks `recipes.find` is pinned without it, its `platform_tools` lack it, and it is served the recipes as text (item 3). So an `oaf-api` that knows `recipes.find` still starts conversations on an install whose box carries an earlier copy. Every other package tool a copy lacks is still `platform.unavailable`.

## Amendments (2026-12-09, OpenAgenticFramework#33)

**Why this ships with the M05, M07 and M09 amendments of the same date.** Without it the contracts
contradict each other. Section 2's `tool_pins` row has M15 answer the `oaf/assistant` identity digest
from the installation's stored copy, while M09 *Amendments (2026-12-09, OpenAgenticFramework#33)* point
2 has the run's release generation supply every `oaf` digest. Both cannot be true, and the contract
checker cannot see it: every name in both sentences resolves. Ruling **U6-10**.

1. **`tool_pins` carry no identity digest** (section 2, the `tool_pins` row; section 3 *The
   `oaf/assistant` package*, rows *Pin* and *Freeze into the run*). M15 answers one `ToolPin` per
   section 3 tool of `platform_tools`, naming package `oaf/assistant`, its version, the tool id and the
   tool's schema version, and leaves `identity_digest` unset. M9 fills it from the run's
   `release_generation`. `ToolPin.identity_digest` is already `str | None` (M09 section 2 *Shared
   pins*), so the shape does not change; only who answers it does.
2. **The version comes from the run's generation, not from the newest stored copy.** M15 reads the
   run's `release_generation` with `M09.get_run_pins` (an internal call to `oaf-orchestrator`, as its
   other M9 calls are, under the assistant run's own credential that `get_assistant_definition` is
   called with) and the `oaf/assistant` version that
   generation lists with `M05.get_release_generation`, and pins that version with
   `M05.pin_tools(..., package_version=...)` (M05 *Amendments (2026-12-09, OpenAgenticFramework#33)*
   point 5) instead of the newest stored copy (section 3, row *Pin*). M9 writes the generation on the
   run at the start of the first claim, before it asks for the definition (M09, same date, point 2),
   so `get_run_pins` already answers it. M15 still pins once, at the run's first definition, which is
   the only time it calls `pin_tools`, and answers those pins unchanged at every later claim, as
   section 2 says. One exception: a run first claimed before this amendment gets a generation at its
   next claim (M09, same date, point 2), and that claim is treated as its first definition, so its pins
   can change once, at the upgrade into this release. The current generation names the copy the release installed, which is the newest stored
   one unless an operator installed a newer version by hand; then the run gets the release's copy,
   which pairs with the release's image. When a queued run's pins are fixed is
   OpenAgenticFramework#34's to state.
3. **`platform.unavailable` keeps its meaning** (section 3 *Pin*): the run's generation names no
   `oaf/assistant`, or that copy's manifest lacks a tool of `platform_tools`. A tool section 3 already
   lets a copy lack (`recipes.find`, served as text) is still not a cause. It is never answered by
   substituting another copy.
4. **The fake** (section 6): `install_assistant_package(version, identity_digest)` gains a `generation`
   argument naming the generation that lists that copy, and `script_run_generation(run_id,
   generation)` records a scripted run's generation. A definition answers the version that run's
   generation lists, and answers pins without a digest, so a test that expects M15 to supply one
   fails.
5. **Section 7.** `test_assistant_definition_pins_the_stored_assistant_package` keeps its name, drops
   the digest from what it asserts, and now installs a newer `oaf/assistant` by hand first: the pins
   name the version the run's generation lists, not the newer copy. New: `test_the_assistant_definition_answers_no_identity_digest`.
   M15's answer leaves `identity_digest` unset on every pin, and the digest M9 fills is the one the
   run's generation names. It is the negative control for the contradiction above: it fails if anyone
   puts the digest back here.
6. **What must be added.** `oaf-api`: `get_assistant_definition` answering pins without a digest and
   taking the version from the run's generation, the section 7 names with 0 skipped, and the fake's
   `generation` argument. `oaf-orchestrator`: fills the digest (M09's half). `oaf-kernel`: nothing.

## Amendments (2026-12-09, OpenAgenticFramework#34)

**The `tool_pins` promise is now true for a queued run** (section 2, the `tool_pins` row). That row
says a long-lived run keeps the package it started with across an upgrade, but the pins are made at the
first `get_assistant_definition`, which is the first claim, and a queued run has had no claim. M09
*Amendments (2026-12-09, OpenAgenticFramework#34)* point 1 fixes the run's generation at creation, and
*Amendments (2026-12-09, OpenAgenticFramework#33)* point 2 already takes the `oaf/assistant` version
from the run's generation. So a run created before an upgrade and first claimed after it pins the
version of the generation it was created on, the same version it would have pinned before the upgrade.
This closes the question point 2 of that amendment left to OpenAgenticFramework#34. Ruling **U6-11**.

1. **Nothing in M15's answer changes.** It still pins once, at the first definition, still answers no
   digest, and still reads the version through `M09.get_run_pins` and `M05.get_release_generation`.
2. **Section 7 gains** `test_a_queued_assistant_run_claimed_after_an_upgrade_pins_its_creation_generations_version`:
   script a run's generation, install a newer `oaf/assistant` under a newer generation, then ask for
   the definition. The pins name the first generation's version. It tests M15's lookup only; that the
   generation is fixed at creation is M09's
   `test_a_run_queued_before_an_upgrade_and_claimed_after_resolves_its_original_generation`.
3. **What must be added.** `oaf-api`: the section 7 name with 0 skipped. Nothing else.

## Amendments (2026-12-23, OpenAgenticFramework#29)

**Why.** Some models edited the draft after a person approved its publish card and before the call that
uses the approval. The approval is bound to the revision the person saw, so it matched nothing and a new
card appeared. One build took five cards for one publish.

**The choice.** Two options were weighed: refuse the assistant's edits while an approval waits to be
used, or withdraw the card when the draft changes. This picks the first. Withdrawing needs a new card
state in M09 and still asks the person again for every edit. Refusing needs no new state, and the
approval the person gave is the one that is used.

1. **An approval is used before the draft changes.** When a turn's input carries `approved_action_id`,
   the engine (the per-turn guard of the 2026-11-28 amendment, OpenAgenticFramework#637) does not make a
   call of `TURN_DRAFT_EDIT_TOOLS`, nor a call without `action_id` of `agents.request_publish`,
   `workflows.request_publish`, `agents.request_test_run` or `workflows.request_test_run`, until the
   model has made a call with that `action_id`. The call is answered as the tool's error
   `pending_action.changed_since_approval`, whose message names the action to use first. Nothing reaches
   M09 or the box for it, and it spends none of the turn's budget. A box resumed after a card was
   answered applies the rule from the start, for the card whose stored answer it shows the model: the
   input that carries the approval comes after the one it is finishing.
2. **It never blocks a fix.** Whatever the call with that `action_id` answers, a refusal included, edits
   are open again. So does the person's next message.
3. **While a card is still open** nothing changes: the run is `waiting`, and M09 already refuses every new
   call from it.
4. **What it does not cover.** A person who edits the draft by hand after approving still makes that
   approval stale. A box restarted part way through the approval's own turn does not apply the rule
   again.
5. **What must be added.** `oaf-engines`: the rule in the turn guard, with a test of an edit made before
   the approved call. Nothing in `oaf-kernel`, `oaf-orchestrator` or `oaf-api`.

## Amendments (2026-12-23, OpenAgenticFramework#68)

**`agents.request_publish` needs a test run.** An agent whose draft never had a test run gets no
publish card (`test_not_passed`), and an approval given earlier is not used until a test succeeds.
In a `build_workflow` or `change_workflow` conversation it is not needed: the agent is a step, M08
refuses to test the workflow until the agent is published, and that required test runs it. The mode is
read from the run's own input (`{mode, target}`), and any other or missing mode needs the test.
M06's `publishAgent` is unchanged: a person may still publish an untested agent.

## Amendments (2026-12-25, OpenAgenticFramework#27)

**A `tool_approval` card of an assistant run shows the call it gates**, as any other run's does
(M09 *Amendments (2026-12-25, OpenAgenticFramework#27)*): each argument the assistant would send, as
plain text. A builder holds its cards from `listPendingActions`, which never carries the call, so it
reads the one action. The card of a published target's change still names the changed fields without
their old values: those are draft content, which a member who may not edit the target may not read.
