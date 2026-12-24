# M07 — Engines (full contract)

| | |
|---|---|
| Module | M07 Engines (`area:engines`) |
| Repositories (design 8.5) | `oaf-kernel` (this contract: the engine interface, engine descriptors' schema, the engine event types, the fake and the conformance tests); `oaf-engines` (the minimal engine, the engine A adapter for the first coding-agent CLI named in design 6.6, their box images, the static engine descriptors) |
| Owning phase | 3 (engine B: later) |
| Design | 6.6 (engines, what every engine must report, long-lived runs, the agent sees its own tool work, failed tool calls go back to the agent); 6.7 (the meta assistant runs on the minimal engine); 6.4 (no silent model switch) |
| ADRs implemented | 0001 (provider adapters used in the box through the broker; model fallback owned by the engine; usage of record is the broker's), 0005 rule 8 (the engine embeds queries and calls M06 search), 0019 (broker routes and broker token; engine A's CLI pointed at its route), 0013 (write/act tool calls go through M09's ledger), 0017 (the same engine runs on remote runners; never gets injected credentials there) |
| Rulings that bind this module | R14, R17, R22 — the 3 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on** (all called from inside the box, with the run's `run` credential, through the public API, except the in-box libraries)

| Operation | Why |
|---|---|
| `M04.LLMProvider.chat`, `.stream_chat`, `.structured`, `.embed` — the kernel adapters (M04 section 2a; ADR 0001 rule 1) | LLM calls through the run's **provider** broker route `/c/<route>` with the broker token; the broker fetches the provider key per request through `M03.credential_for_broker_provider` for a provider in the run's scope (ruling R22) |
| `M05.ToolRunner.execute`, `M05.ToolRunner.reconcile` | running pinned tools in the box. **Approval is not decided here**: M09's `beginOperation` is the one gate (it evaluates `M05.ApprovalPolicy.approval_required`), and the engine reacts to its decision |
| `M06.load_conversation`, `M06.append_messages`, `M06.list_notes`, `M06.save_note` (public: `listThreadMessages`, `appendThreadMessages`, `listAgentNotes`, `saveAgentNote`) | memory (6.6) |
| `M06.search` (public: `searchKnowledge`) | large knowledge (ADR 0005 rule 8) |
| `M09.appendRunEvents` | every engine event is a run event stored by M09 (ADR 0015); the `EventSink`, which sends the claim's `fencing` with every batch (a stale claim is refused) |
| `M09.listRunInputs` | long-lived runs: the queued input with its sequence number (6.6); the `InputSource`, also with `fencing` |
| `M09.beginOperation`, `M09.completeOperation`, `M09.getOperation` | write/act tool calls happen once (6.10, ADR 0013) |
| `M09.createPendingAction`, `M09.getPendingAction` | engine A's "ask the human a question" only (tool approvals and unknown outcomes are created by M09's `beginOperation`). The run waits; M09 resumes it after the answer (ruling R14) — in a fresh box when the engine `can_resume`, in the same box otherwise (M09 *Waiting*) |
| `M09.startRun` (with `parent_run_id`, `awaited=true`), `M09.getRun` | agents used as tools: an awaited child run (6.6); the parent waits and reads the child's outcome |
| `M15` memory endpoints (`appendAssistantTurns`, `listAssistantTurns`) | when the run spec's memory binding is the assistant's conversation (see M15) |
| `M18.createFile`, `M18.uploadFileContent` | engine A's "save an artifact"; workspace files kept by the run (owner kind `run`) |
| `M03.mintRunCredential` | a fresh minted token for a bound connection when a tool needs one in the box (6.3, secrets that expire during a run) |

M07 calls nothing on M10: design 8.1's "needs M10 box" is met by M09 calling `M10.start_box` with the
image digest from this module's engine descriptor (`get_engine`).

---

## 1. Owns

M07 owns **no database tables** and serves no endpoints. It owns:

| Thing | Where | Holds |
|---|---|---|
| Engine plug-ins | `oaf-engines` | the minimal engine; the engine A adapter for the first coding-agent CLI (6.6) |
| Box images | `oaf-engines` images | one image for the minimal engine (with the in-box tool library of M05 and the built-in tools), one image per engine A CLI (6.10) |
| Engine descriptors | `oaf-engines`, a static, versioned data file shipped with each release and importable without engine code | per engine and version: id, version, image digest, optional events supplied, `can_resume`, supported agent settings, supported provider protocols, whether it needs a workspace or a git checkout |

**Where a service reads the descriptors** (amended 2026-11-08, S0-7): the descriptor file is the
release's `engines.json`. A service reads it from the path in `OAF_ENGINES_DESCRIPTOR`, which the compose
generator sets: `oaf-orchestrator` for `get_engine` (M9), and `oaf-api` for `publishAgent`'s
`validate_settings` (M6). Tests pass a test file.

**Bedrock and the minimal engine** (amended 2026-11-08, S0-6): until P3-5e adds SigV4 signing in the
broker (M10 section 8, phase 3), the minimal engine's descriptor leaves `bedrock_converse` out of its
provider protocols, so `validate_settings` refuses an agent on a Bedrock provider with
`engine.provider_unsupported`.

Engine ids: `minimal`, and `engine_a.<cli>` per supported CLI (the slug for the first CLI of 6.6 is fixed in phase 3). An engine version is pinned by every published agent (rules.md 10) and by bundles' `requires.engines` (ADR 0018).

## 2. Internal interface

Two parts: the **engine interface** every engine implements (inside the box), and the **descriptor functions** other modules call (pure, no I/O).

```python
class Engine(Protocol):
    descriptor: EngineDescriptor
    async def start(self, spec: EngineRunSpec, sink: EventSink, inputs: InputSource) -> EngineOutcome:
        """Start a run of this agent definition in this box, stream events to sink, take input from inputs,
        return when finished, failed, or stopped. Never raises for an agent-level failure: it returns one."""
    async def stop(self, reason: StopReason) -> None:
        """Stop now (cancel, time limit, parent cancelled); the run ends with the matching outcome."""
    async def resume(self, spec: EngineRunSpec, snapshot: SnapshotRef, sink: EventSink, inputs: InputSource) -> EngineOutcome:
        """Only if descriptor.can_resume: continue a paused long-lived run from its saved workspace and memory."""

class EventSink(Protocol):  # supplied by the box harness; writes through M09
    async def emit(self, event: EngineEvent) -> None:
        """Persist one engine event as a run event; returns only once M09 has stored it."""

class InputSource(Protocol):  # supplied by the box harness; reads through M09
    async def next(self) -> RunInput | None:
        """The next queued input with its sequence number; None when the run has no more (one-shot)."""

def list_engines() -> list[EngineDescriptor]:
    """Every engine and version shipped in this release (used by M06's profile and M14's requires check)."""
def get_engine(engine_id: str, version: str) -> EngineDescriptor:
    """One descriptor; raises engine.not_found."""
def validate_settings(descriptor: EngineDescriptor, settings: AgentEngineSettings, model: ModelInfo) -> None:
    """Raises engine.setting_unsupported / engine.provider_unsupported if the agent asks for what the engine cannot do."""

def load_spec() -> EngineRunSpec:  # in the box (amended 2026-11-08, S0-1)
    """The run spec, from /run/oaf/spec.json, the token files /run/oaf/run_token and /run/oaf/fencing, and
    OAF_BROKER_TOKEN; never from any other environment variable or file."""
```

`EngineRunSpec` (built by M09 from M06's `FrozenAgent` — or its test snapshot — and the run): the frozen definition; run id, step id, parent run id; the claim's **fencing generation** (sent on every `appendRunEvents`, `listRunInputs` and ledger call); the task input; the **memory binding** (`agent_thread` with a thread id, `assistant_conversation` with a conversation id, or `none`); the broker base URL per bound connection and the broker token (ADR 0019), never a secret; the run's API base URL and run token; limits; whether the run has already read untrusted input (M09's `untrusted_input_seen`, set by M09 for triggered starts and outside tool results as well as from engine reports); for engine A, the workspace path and, for git work, the checkout.

**How the spec reaches the box** (amended 2026-11-08, S0-1): M9 puts every `EngineRunSpec` field except
the run token, the broker token and the fencing into `BoxSpec.engine_spec`, so it holds no secret, and
M10 writes it to the tmpfs file `/run/oaf/spec.json` (`0400`) as it writes the run token and fencing
files (P2-G4; M10 *Engine spec delivery*). The engine's `load_spec()` reads that file, the two token
files and the broker token from `OAF_BROKER_TOKEN`, which is the box's provider API-key setting (M10
`start_box` rules), and returns the whole spec; the run token and broker token are `SecretStr`.

`EngineOutcome`: `finished(output, files, usage_known)`, `failed(code, message)`, `stopped(reason)`, `limit_reached(limit)`.

**Broker refusals of a model call** (amended 2026-11-18, OpenAgenticFramework#340). The broker enforces
the run's limits on its own (M10 section 3 *Model limits*), so an engine must turn its refusals into the
right outcome. The kernel's `BROKER_LIMIT_CODES` holds the mapping:

| broker code (M10 section 5) | engine outcome |
|---|---|
| `broker.max_spend_reached` | `limit_reached(max_spend)` |
| `broker.max_steps_reached` | `limit_reached(max_steps)` |
| `broker.model_not_pinned` | `failed("broker.model_not_pinned", message)` |

A limit ends the run as section 2's `run.limit.reached` does: no terminal event, no further model call
and **no fallback**, because a fallback is a model call too. `broker.model_not_pinned` is not a limit:
the engine asked for a model the definition does not allow, which is a defect, so the run fails and the
engine never falls back on it. The broker counts from M9's count of `run.llm_call.started`, so an engine
that sends that event before every model call and counts the same way normally stops first; these
refusals reach an engine only when something bypassed its count.

### The minimal engine in slice 2 (amended 2026-11-11, S10-4, S10-5)

Slice 2 (`2026-11-11-repo-slice.md`) gives the
minimal engine a tool loop and a git checkout before phase 3 Task 0, which keeps everything else.

```python
Checkout(path: str, remote: str, ref: str, branch: str | None = None)  # branch added 2026-11-11, S10-4

def run_branch(run_id: str) -> str:  # kernel helper, S10-4; name amended 2026-11-12, S30-4
    """`oaf/run-<the 32 hex characters of run_id>` (slice 2 used the last 8; S30-4 below): the one
    branch a run's checkout works on and the only ref the broker lets that run push (M10 *Connection
    routes in slice 2*)."""
```

- **The `git` setting** (S10-4). The minimal engine's settings gain one key, `git: {connection_id,
  base_ref}`: a bound connection of kind `github_token` (M05) and the branch to start from. With it the
  run gets `EngineRunSpec.workspace_path = "/w"`, a `BoxRoute` per route template of that connection in
  `EngineRunSpec.routes` (`<connection_id>.github_api`, `<connection_id>.github_git`, each with
  `connection_id` set), and `EngineRunSpec.checkout = Checkout(path="/w/repo", remote=<the
  github_git BoxRoute's base_url>/<owner>/<name>.git, ref=base_ref, branch=run_branch(run_id))`, all
  built by M9 (M09 *Agent runs in the slice*). The checkout sits inside the workspace, as
  `EngineRunSpec` already requires. `Checkout.branch` is additive: `None` for every
  checkout that names no branch.
- **The checkout** (S10-4). Before the first turn the harness clones `remote` at `ref` into `path`
  (depth 50, through the broker; the box has no other way out), creates and checks out `branch`, and
  sets `core.hooksPath=/dev/null`. A failure ends the run with `failed(git.checkout_failed)` and no turn
  is taken.
- **The descriptor** (S10-4). `minimal@0.2.0`: `supported_settings` `["git"]`; `needs_workspace` and
  `needs_git_checkout` true, which from this version reads as **"may use"**: M9 gives a workspace and a
  checkout only to a run whose agent sets `git`, and nothing to one that does not. Optional events add
  `run.tool_call.completed`. `minimal@0.1.0` stays in the release's descriptor file for the agents that
  pin it (rules.md 10).
- **The tool loop.** The engine offers the agent's pinned tools (M05 *Slice 2 subset*) to the model and
  runs each call through the in-box tool library (`M05.ToolRunner.execute`); a failed call goes back to
  the agent (rule 3). `max_steps` defaults to **20** when the agent's limits leave it unset; reaching it
  ends the run with `limit_reached(max_steps)`.
- **Ledger and approval deferred** (S10-5). Rule 4 does not apply in slice 2: write/act calls (only
  `git.open_pull_request`) do **not** call `M09.beginOperation` or `M09.completeOperation`. What stands
  in for them: every slice 2 run has `max_attempts = 1`, so nothing is replayed; and
  `git.open_pull_request` reconciles inline, finding an open pull request by head before creating one.
  **The publish rule that was the third stand-in is gone** (amended 2026-11-20,
  OpenAgenticFramework#389, oaf-api#548; ruling P4S-43 supersedes that part of S10-5): M06's publish
  admits a write/act tool whatever its `approval_off` and `safe_after_untrusted` say, so in slice 2
  **nothing reads either setting** and the call is made unattended even on an agent that asked for
  approval. Phase 3 Task 5d is what has the gate read a frozen agent's per-tool settings; dropping
  the refusal ahead of it widens S10-5's accepted risk (P4S-43's cost column). Rule 7 still holds:
  `run.input.marked_untrusted` is required, and M9 records it, though no gate reads it in slice 2.

### The minimal engine in slices 3 and 4 (amended 2026-11-12, S30-4)

Slices 3 and 4 (`2026-11-12-slices-3-4.md`) give
the minimal engine a preloaded conversation and the reviewer's two tools, ahead of phase 3 Task 0,
which keeps everything else. Everything in *The minimal engine in slice 2* stands unless this
subsection says otherwise.

```python
ConversationTurn(role: Literal["user", "assistant"], text: str)   # M06's type (S30-1)

# EngineRunSpec gains one field, additive and secret-free:
conversation: tuple[ConversationTurn, ...] = ()   # prior turns of the run's thread, oldest first
```

- **Who fills it.** In slices 3 and 4 the engine never reads or writes a thread itself: M9 reads the
  thread on the engine's behalf, through `M06.load_conversation`, and fills `conversation` before the
  run is queued (M09 *Slices 3 and 4 additions*). So the engine calls none of the memory operations in
  *Depends on*, and `memory_binding` is `agent_thread` with the thread id only so the run says which
  thread it continues. A run with no thread has `conversation = ()` and `memory_binding` none.
- **Caps.** At most the latest **50** turns and **64 KiB** in total, counted as the sum of the UTF-8
  byte lengths of every turn's `text`; M9 drops the oldest turns first until both hold. The kernel
  model refuses a `conversation` over either cap, so a spec that breaks them cannot be built.
- **Rendering.** The minimal engine sends `[system, *conversation, user]`: each turn as a message of
  its own role, oldest first, between the system turn and the new user turn (rendered as before,
  `input.message` then the JSON block, M06 section 2).
- **The descriptor** is `minimal@0.3.0`: `supported_settings` `["git", "memory.conversation"]`, so
  `validate_settings` admits conversation memory only on this version and later (M06 *Publish in slices
  3 and 4*); everything else as `minimal@0.2.0`. M9 writes `conversation` into `BoxSpec.engine_spec`
  only when it is not empty, so an engine image of an earlier version never sees the key.
  `minimal@0.1.0` and `minimal@0.2.0` stay in the release's descriptor file for the agents that pin
  them (rules.md 10).
- **Tools.** The image's tool library registers the two `github.*` tools (M05 *Slices 3 and 4
  additions*) beside the four of slice 2; the tool loop is unchanged.
- **The run branch** is `run_branch(run_id)` = `oaf/run-<the 32 hex characters of the run id>`, the
  UUID of the `run_…` id (rules.md 7). Slice 2's last 8 characters carry 32 random bits, which reach
  even odds of a collision near 77,000 runs. M9 (the checkout), the broker (the push ref check, M10) and
  the tools take the name from this one kernel function and never build it themselves.

### Engine events (written through M09 as run events; M09 owns storage, names and delivery, ADR 0015)

These are M09's `run.` event types (M09 section 4, the box-reportable set). **M09 section 4 is the one
place their payloads are defined**; this table repeats them only to say which an engine must send. M09
turns `run.engine.finished` / `run.engine.failed` into its own `run.run.succeeded` / `run.run.failed`
transition.

| type | required? | payload |
|---|---|---|
| `run.engine.started` | required | `engine`, `engine_version`, `model` |
| `run.log.appended` | required | `line` (masked) |
| `run.output.produced` | required | `answer?`, `data?` (structured output), `file_ids[]` |
| `run.engine.finished` | required | `usage` (tokens if the engine knows them, else `unknown`) |
| `run.engine.failed` | required | `code` (section 5), `message` |
| `run.llm_call.started` | **always allowed** (amended 2026-11-18, oaf-kernel#176) | `provider`, `requested_model`, `fallback_of?` — sent **before** each model call, a fallback included |
| `run.llm_call.completed` | optional | `provider`, `requested_model`, `fallback_of?`, latency, `usage?` — trace only; the broker's record is the usage of record (ADR 0001 rule 7) |
| `run.tool_call.started` | optional (sent with `completed` when declared) | `tool_id`, `schema_version`, `input`, `ledger_key?` |
| `run.tool_call.completed` | optional | `tool_id`, `schema_version`, `input`, `output` or `error`, `untrusted`, `ledger_key?` |
| `run.progress.reported` | optional | `message`, `percent?` |
| `run.input.marked_untrusted` | required when it happens | `source` (`tool_result`, `knowledge_file`, `knowledge_url`, `run_input`), `ref` — M09 records the marking (8.1) |
| `run.limit.reached` | required when it happens | `limit` (`max_steps`, `max_spend`, `max_run_time`) |
| `run.input.accepted` | required for long-lived runs | `seq` |

Each descriptor lists which optional events the engine supplies; the UI shows what it has and says plainly when an engine cannot show more (6.6). Under `summary_only`, M09 stores only the metadata of these events (6.10).

**Always allowed** (amended 2026-11-18, oaf-kernel#176) is a third kind beside required and optional: an
engine may send it whatever its descriptor declares and is never required to, and a descriptor does not
list it in its optional events (the kernel's `ALWAYS_ALLOWED_EVENTS`). `run.llm_call.started` is the only
one. Its payload has no *data* field, so M09 keeps it whole even for a summary-only run, where no log line
is kept; it is a closed schema of identifiers (M09 section 4), so an engine cannot put prompt text in it.
**It is required of a resumable engine** (amended 2026-11-18, oaf-kernel#178 review round 1; the kernel's
`REQUIRED_WHEN_RESUMABLE`): an engine whose descriptor says `can_resume` sends one before every model call,
a fallback included, whatever its optional events, because a resumed box counts its spent steps from them.
For an engine that cannot resume it stays allowed and optional. **A resumed engine counts the steps an earlier box already spent** from its own run's
`run.llm_call.started` events (`listRunEvents` under its run credential), and **tells which call an
unsettled write/act item is** from the ledger: the keys in its run's `run.operation.intended` events, and
for each, `getOperation`'s state, tool pin and `args_digest` (M09 `LedgerEntry`). An engine written before
this keeps working; it simply cannot resume a summary-only run with its record intact.

### Engine behaviour every engine must keep

1. **Report** the required events above, in order: `started` first; then any others; then exactly one of `finished` or `failed` (or the run is stopped by M09).
2. **Inputs one at a time.** A long-lived run handles one input at a time in sequence order and emits `run.input.accepted` with its `seq` before working on it (6.6). **Its `max_steps` is per input** (amended 2026-11-26, oaf-runner#94): the engine's own step count restarts at 0 when it accepts an input the run has not accepted since M9 queued it, and a resumed box counts the steps since the acceptance that started the input it is finishing, as M09 defines it (the first `run.input.accepted` of that `seq` after M9's `run.input.received` for it), never the run's total. The broker's per-input count (M10 section 3 *Model limits*) is the limit; this is the first line, and an engine that counted per run would stop a conversation the platform still allows.
3. **Failed tool calls go back to the agent** as a tool result carrying the error; the engine continues. The run fails only when the agent gives up (`engine.gave_up`, `engine.page_not_read`) or a limit is hit (6.6).
4. **Write/act tool calls** follow M09's ledger: `beginOperation` before the call, `completeOperation` after; an unknown outcome is never retried blindly — M09 answers `reconcile` if the tool has one, otherwise it creates the pending action itself (6.10, ADR 0013). **Approval has one gate, M09's `beginOperation`** (6.5): when approval is required it answers `await_approval` and creates the `tool_approval` pending action; the engine creates none, reports nothing more and waits (the run goes `waiting`); after the answer the engine calls `beginOperation` again with the same step and item and gets `proceed` (approved) or `rejected`, which it returns to the agent as a tool error (rule 3) with the code **`pending_action.not_approved`** (M09's catalogued code; no other contract has a closer one), and the tool never runs (amended 2026-11-18, oaf-kernel#166).
   **An unknown outcome is a field, not a message** (amended 2026-11-28, OpenAgenticFramework#629):
   a result whose `ToolResult.outcome_unknown` is true (M05 section 2) is completed `outcome_unknown`,
   never `failed`. The engine reads `ToolResult.outcome_unknown` itself and never the error's message
   text, nor any substring of it — a message is written for the model, and a guard the model is asked
   to honour is not a guard. A call whose `ToolResult.outcome_unknown` came back true stays
   **unsettled**: the engine completes it, asks `beginOperation` again in the same loop exactly as it
   does for a runner that raised, and M09 answers `reconcile` or `await_approval` for that entry, never
   `proceed`, until a reconcile reports the effect never happened or a person approves sending it again
   (M09 section 2; that approval resumes the run under a new claim, so the one call it allows is made by
   the next box, never by the one that saw the outcome unknown). **While an entry is unsettled an
   identical write reuses its step and its item** — same tool id, schema version and `args_digest` — so
   it reuses M09's key, which is `(run, step, item)`, and M09 answers for the entry it already holds; a
   fresh step or a fresh item would be a fresh key, which is how a saved write becomes two. The step an
   engine sends is the run spec's `step_id`, or the run id when the spec has none; it is the same for
   every model turn, every input and every box of the run, and never a count of model turns. An entry a
   person declined to send again (`rejected` for an entry whose state is `outcome_unknown`) is **still
   unsettled** for this rule: an identical write in the same run reuses its step and item and is answered
   `rejected` again, never sent under a new key. When no round settles it the agent is told so as a tool error
   (rule 3) carrying M05's `tool.outcome_unknown`, and the call is reported unsettled; the engine does
   not run the tool again for that item (M09 section 2, P4S-35).
5. **No silent model switch.** The engine calls the pinned model; it falls back to another only when the frozen definition allows it, as a separate recorded call (`fallback_of`), never inside the adapter (6.4, ADR 0001 rule 6). Opaque provider parts are replayed only to the model that produced them (ADR 0001 rule 2).
6. **No secret in the box beyond the broker token and run token** for brokered connections; minted tokens are asked for through M03 when a tool needs one (6.3). Every log line passes the masking filter (ADR 0016 point 9).
7. **Untrusted input.** The engine **must** emit `run.input.marked_untrusted` the first time a run reads outside content (a read tool's result, a knowledge file or URL) — required of every engine, not optional, because read tools never reach the ledger (fix round 2, minor m-6); M09 also sets the run's flag itself for every triggered start, every ledger completion of a tool whose results come from outside, and every `run.tool_call.completed` of a tool with a connection or hosts, and applies it at the one approval gate; the engine does not decide approval.
8. **Memory** stores the tool calls and their results, not only input and final answer (6.6), through the memory binding.

### The minimal engine (phase 3)

The platform's own loop: prompt (configuration, guidelines, examples) + knowledge (small: in the prompt; large: `searchKnowledge` each turn, query embedded through the broker when the set has embeddings — otherwise text only, and the run view says so, ADR 0005 rule 4) + memory → LLM → tool calls → LLM … until done or a limit hits. Works with any configured provider through the four kernel adapters. Counts steps for `max_steps`; a broker refusal for max spend or max steps ends the run with `limit_reached(max_spend)` or `limit_reached(max_steps)` (section 2 *Broker refusals of a model call*). **Counts identical refused tool calls and stops** (amended 2026-11-22, OpenAgenticFramework#450): see *A refused tool call that repeats* below. Structured output uses `structured` with the agent's output schema (ADR 0001 rule 4). Agents used as tools are awaited child runs (`M09.startRun` with `parent_run_id` and `awaited=true`). Supplies every optional event. `can_resume: true` (all state is in memory and the definition).

#### A refused tool call that repeats (amended 2026-11-22, OpenAgenticFramework#450)

**An engine ends the run `failed("engine.refusal_loop", message)` on the third *turn* in which a
tool call with the same operation key is refused with the same code.** The message names the tool,
the refusal code and the count: `agents.create refused agent.specialisation_not_found 3 times`.

Four things an implementer must not have to guess, because a first version of this amendment left
each of them open and a review round found all four:

1. **The key is M09's.** Identical means the operation idempotency key M09 already records on
   `run.operation.failed` — computed over the tool and its arguments — together with the refusal
   code. A different key, or the same key refused with a different code, is a different pair with a
   count of its own.
2. **Cumulative, not consecutive.** The count is per `(key, code)` pair over the life of the run.
   Refusals of `(K, A)` interleaved with refusals of `(K, B)` still reach three for `A`; a rule that
   reset on any intervening difference would never fire on a model alternating two bad values.
3. **It counts turns, not calls.** Several identical calls in one model turn count **once**, because
   the model has not yet seen any of their refusals. Counting them as retries would end a run on a
   single fan-out batch before the model had a chance to react — the opposite of what this is for.
4. **The count survives a resume.** `test_the_refusal_count_survives_a_resume` (section 7) is
   its own contract test for this reason: an engine that stops after three refusals *within one
   box* satisfies `test_a_repeated_refused_tool_call_ends_the_run` and is still useless here. It
   is over the run's **recorded** operations, not engine-local memory: a resumed engine reconstructs it from `run.operation.failed` (M09; a resumable engine
   already reads the ledger through `list_run_operations`). This is the load-bearing one — the run
   this came from paused and resumed **70 times**, so a counter that restarted on resume would
   never have fired.

**What it does not catch, said plainly rather than left to be discovered.** A model that varies its
arguments, or one whose calls are refused for varying reasons, produces a new pair each time and this
bound does not stop it. Nor does it see a call that *succeeds* while making no progress — an empty
result repeated forever has no `run.operation.failed` at all. This is deliberately the narrow case:
the same request, refused the same way, over and over.

**Why a failure and not a limit.** `limit_reached(limit)` carries a `LimitName`, and those are the
agent's three configurable limits (M06 section 1 `agents`, "limits"). This is not one: nobody
configures it, and making it one would add a field to `AgentLimits`, which is `extra="forbid"` — a
dependent on an older kernel rejects a document carrying a field it does not know, so emitting it
needs the staged rollout `idle_pause_s` needed (oaf-kernel#175). A new code in the table above costs
none of that, and the message carries more than `limit_reached` can. It is not `engine.gave_up`
either: that is the **agent** choosing to stop, and this is the platform stopping it.

**Why the engine and not the broker.** The broker owns `max_spend` and `max_steps` because it sees
every model call (M10 section 3 *Model limits*). It never sees a tool refusal, so this bound cannot
live there. The asymmetry is deliberate rather than an omission.

**Three, and what it is and is not measured against.** The run this came from — glue#76,
2026-11-22 — made **66** identical refused `agents.create` calls across 70 approve-and-resume cycles
and ended only when the provider answered 403 at the 201st model call. Three is a judgement, not a
measurement: it is the smallest count that lets a model see a refusal, try once more, and be stopped.
**How many model calls it would have saved in that run is not stated here**, because that depends on
how many calls a turn makes, which varies — the claim worth making is that the run would have ended
with a code naming `agent.specialisation_not_found` instead of `engine.llm_error` three layers above
it. **A limit enforced by somebody else's account is not a limit**, which is the whole reason this
exists.

**What it does not do.** It does not make the loop correct, and it is not a substitute for the two
fixes that shorten it (oaf-api#575, which makes the refusal name the accepted values, and oaf-box#55,
which stops the invented value in the box). Those make this bound rarely reachable; this one makes
the unreachable case terminate.

### Engine A — the first coding-agent CLI (phase 3)

The box runs the CLI with its base URL set to the run's provider broker route and its API key set to the broker token (ADR 0019 rule 1; measured in the ADR 0019 spike). Only API credentials: a provider API key, AWS Bedrock or Google Vertex — never a personal subscription login (6.6). Gets the task, a workspace and, for git work, a checkout. Streams the CLI's output as log lines and uses the CLI's structured output mode to supply as much of the trace as it can (6.6). Gets a small platform-provided toolset — report progress, ask the human a question (a pending action), save an artifact (M18), search knowledge — so it behaves like other agents in the UI. Which optional events it supplies and whether it can resume are set in its descriptor once measured (Open questions). **Until `can_resume` is measured true, an engine A run keeps its box while it waits** for an approval or an answer (M09 *Waiting*): the CLI session stays alive, the run-time limit keeps counting, and the run is never paused.

## 3. Public API

**None.** M07 serves no endpoint. Runs of agents are started, watched and answered through M09's API; engine settings are edited through M06's.

## 4. Events

**Emitted:** the engine event types in section 2, always through `M09.appendRunEvents` as run events of the run being executed. M07 emits no module events of its own.

**Consumed:** none. Inputs, stop and approvals arrive through the `InputSource`, `stop` and the pending-action wait, not as events.

## 5. Errors

Codes appear in `run.engine.failed` payloads and in `validate_settings` refusals.

| code | status | en | es |
|---|---|---|---|
| `engine.not_found` | 400 | Unknown engine or engine version. | Motor o versión de motor desconocidos. |
| `engine.setting_unsupported` | 400 | This engine does not support that setting. | Este motor no admite ese ajuste. |
| `engine.provider_unsupported` | 400 | This engine cannot use that provider. | Este motor no puede usar ese proveedor. |
| `engine.cannot_resume` | 409 | This engine cannot resume a paused run. | Este motor no puede reanudar una ejecución en pausa. |
| `engine.gave_up` | 422 | The agent stopped without finishing the task. | El agente se detuvo sin terminar la tarea. |
| `engine.page_not_read` | 422 | The agent did not read the page it was given. In its instructions, tell it to read the address. | El agente no leyó la página que recibió. En sus instrucciones, dile que lea la dirección. |
| `engine.limit_max_steps` | 422 | The run stopped: it reached its maximum number of steps. | La ejecución se detuvo: alcanzó su número máximo de pasos. |
| `engine.limit_max_spend` | 422 | The run stopped: it reached its maximum spend. | La ejecución se detuvo: alcanzó su gasto máximo. |
| `engine.refusal_loop` | 422 | The agent asked for the same thing and was refused the same way too many times. | El agente pidió lo mismo y fue rechazado de la misma forma demasiadas veces. |
| `engine.llm_error` | 502 | The AI model returned an error. | El modelo de IA devolvió un error. |
| `engine.output_invalid` | 422 | The agent's answer did not match its output schema. | La respuesta del agente no coincidió con su esquema de salida. |
| `engine.cli_exited` | 502 | The coding agent stopped unexpectedly. | El agente de programación se detuvo inesperadamente. |
| `engine.child_failed` | 422 | An agent this agent called failed. | Falló un agente al que llamó este agente. |
| `git.checkout_failed` | 502 | The repository could not be checked out for the run. | No se pudo obtener el repositorio para la ejecución. |
| `git.rebase_conflict` | 409 | The branch could not be rebased onto its base: the changes conflict. | No se pudo rebasar la rama sobre su base: los cambios están en conflicto. |

`max_run_time` is enforced by M09, which owns the timed-out state (6.10); the engine reports `run.limit.reached` if it sees it first.

`broker.model_not_pinned` can appear in a `run.engine.failed` payload (section 2 *Broker refusals of a
model call*). It is defined in M10's section 5 and cited here, not restated: the kernel's catalogues are
one flat namespace.

## 6. The fake

`FakeEngine` (in `oaf-kernel`) implements `Engine` from a script: a list of steps (`emit(event)`, `ask_tool(tool_id, input)`, `need_input()`, `finish(output)`, `fail(code)`, `hit_limit(limit)`). It uses the real `EventSink` and `InputSource` protocols, so a harness can run it against fake M09 endpoints.

- `descriptor` is configurable: optional events supplied, `can_resume`.
- `stop` ends the script at the next step with `stopped`.
- `resume` raises `engine.cannot_resume` unless `can_resume`.
- `fail_with(code)` ends the run with any code in section 5.
- `FakeEventSink` records events in order and can be told to fail an `emit` (to test that an engine does not report an event it could not store). `FakeInputSource` yields scripted inputs with sequence numbers.

`list_engines`, `get_engine` and `validate_settings` are real (pure functions over the descriptor file); tests may load a test descriptor file.

## 7. Contract tests

The **engine conformance suite** runs against the fake and against every real engine (each with ADR 0001's scripted provider fake behind a fake broker, and M05's and M09's fakes).

- `test_started_is_first_and_one_terminal_event_is_last`
- `test_optional_events_only_when_declared`
- `test_finished_carries_usage_or_unknown`
- `test_failed_carries_code_and_message`
- `test_inputs_handled_one_at_a_time_in_seq_order`
- `test_input_accepted_emitted_before_work`
- `test_stop_ends_run_as_stopped`
- `test_resume_refused_when_engine_cannot_resume`
- `test_resume_continues_from_snapshot_and_memory`
- `test_resumable_engine_sends_llm_call_started_before_every_model_call` (amended 2026-11-18, oaf-kernel#178 review round 1)
- `test_failed_tool_call_returns_to_agent_and_run_continues`
- `test_write_act_call_goes_through_ledger_with_idempotency_key`
- `test_unknown_outcome_without_reconcile_waits_for_person`
- `test_an_unknown_outcome_result_is_recorded_outcome_unknown_and_stays_unsettled` (amended 2026-11-28, OpenAgenticFramework#629) — scripted with M05's `script_outcome_unknown(tool_id, as_result=True)`: the one `completeOperation` the engine sent carries `outcome_unknown`, no `failed` row is written, and the call is reported unsettled.
- `test_an_identical_write_after_an_unknown_outcome_reuses_its_step_and_item` (amended 2026-11-28, OpenAgenticFramework#629) — the agent proposes the same write again in the next model turn: the engine asks `beginOperation` under the same `step_id`, the same `item_index` and so the same key (all three asserted), also after a person's reject, the tool is dispatched exactly once, and the run ends waiting on a person or on a reconcile, never with a second effect.
- `test_await_approval_waits_then_proceeds_or_returns_rejection_to_agent`
- `test_engine_never_creates_a_tool_approval_itself`
- `test_untrusted_result_is_reported_as_marked_untrusted` — for read tools too (required, minor m-6).
- `test_events_inputs_and_ledger_calls_carry_the_claim_fencing`
- `test_non_resumable_engine_waits_in_its_own_box`
- `test_no_fallback_unless_definition_allows`
- `test_fallback_is_a_separate_recorded_call`
- `test_max_steps_stops_cleanly_with_limit`
- `test_a_repeated_refused_tool_call_ends_the_run`
- `test_the_refusal_count_survives_a_resume`
- `test_broker_spend_refusal_ends_with_max_spend`
- `test_memory_stores_tool_calls_and_results`
- `test_text_only_search_is_reported_to_run_view`
- `test_child_agent_is_awaited_child_run`
- `test_no_secret_value_in_events_or_logs`
- `test_validate_settings_refuses_unsupported_setting`
- `test_engine_errors_have_en_and_es`

Engine A also runs, on demand with a test key: `test_engine_a_runs_through_broker_route` and `test_engine_a_edits_file_and_saves_artifact` (phase 3 exit check).

## 8. Phase

| Phase | Delivers |
|---|---|
| 2 (slice) | Amended 2026-11-08, S0-4: the M07 kernel types (the engine interface, the descriptor functions, `EngineRunSpec`, `EngineOutcome`, the event lists, the fakes and the section 5 codes) ship in a phase 2 kernel minor, and the minimal engine runs agents with no tools, knowledge, memory (`memory_binding` none), child agents or fallback, for the thin slice. Everything else stays phase 3 |
| 2 (slice 2) | Amended 2026-11-11, S10-4, S10-5: `minimal@0.2.0` with the `git` setting, the checkout, the tool loop over the four built-in tools and `max_steps` defaulting to 20; `Checkout.branch` and `run_branch` in a kernel minor; write/act calls outside the ledger until phase 3 |
| 2 (slices 3 and 4) | Amended 2026-11-12, S30-4: `minimal@0.3.0` renders `EngineRunSpec.conversation` (filled by M9, capped at 50 turns and 64 KiB) between the system turn and the user turn, and admits `memory.conversation`; its image registers the two `github.*` tools; `run_branch` names the full 32-hex id; `ConversationTurn` and the field in a kernel minor. The engine reading and writing memory itself stays phase 3 (P3-5) |
| 3 | The interface, descriptors, the minimal engine (also running the meta assistant, 6.7) and engine A with the first coding-agent CLI of 6.6, their images, the conformance suite. Exit check: an engine A agent edits a file in a box and returns it as an artifact. |
| 6 | Engine A with minted git credentials and git workspaces (software factory); coding-agent templates. |
| later | Engine B: the platform's own full agent with file and git tools, for any LLM (6.6) — a new plug-in, no change to the rest of the platform. |

## Handed to other contracts

- **Run lifecycle, the input queue and sequence numbers, pausing (box destroyed, workspace snapshot) and resuming, time limits, child-run rules**: M09. M07 only declares `can_resume` and consumes inputs in order.
- **Where boxes run, images, network, the broker**: M10.
- **Recording untrusted input in the trace**: M09 (8.1: "M9 records it, M7 engines report it").
- **Usage and spend of record**: the broker (M10) through `M04.record_usage` (ADR 0001 rule 7).
- **Agent settings, limits and the frozen definition**: M06.

## Open questions

1. **Engine A resume and optional events.** Whether the first engine A CLI can resume a session from a saved workspace (so `can_resume`), and which of LLM call / tool call / progress its structured output supplies, are not measured. Until measured, engine A is never paused (6.6), keeps its box while waiting (M09 *Waiting*) and declares no optional events. **Measured 2026-11-18** (P3-6a, oaf-engines#4, [results](https://github.com/OpenAgenticFramework/oaf-engines/blob/main/measurements/results/2026-11-18.txt)): `can_resume` is **false** for engine A 0.1.0 (the CLI keeps its transcript under its HOME, outside the snapshotted workspace, and does not check a carried transcript), so engine A keeps its box while it waits; its descriptor declares `run.llm_call.completed`, `run.progress.reported`, `run.tool_call.started` and `run.tool_call.completed`. A resumable engine A is a new engine version.
2. ~~**Google Vertex for engine A.**~~ **Resolved 2026-11-13 (P3S-15, plan Gap 6):** phase 3 engine A accepts **provider API keys and Bedrock only**; Vertex answers the existing `engine.provider_unsupported` (section 5). ADR 0001 covers Bedrock signing and there is no measured way to keep a Vertex credential out of the box. Tenants on Vertex cannot use engine A until a Vertex injection kind is designed.
3. ~~**How the platform toolset reaches the CLI**~~ **Resolved 2026-11-13 (P3S-16, plan Gap 19):** a **local stdio tool server inside the engine A box**, configured as the CLI's tool source and calling the platform API with the run token. The CLI already accepts outside tool servers, and nothing leaves the box except through the API and the broker. Another CLI without that mechanism needs its own adapter.
4. **The envelope has no node/step field** (rules.md gap 6); owner: M9 with the kernel (0.2.0).

Owners: 1 — M7 at phase 3 start, measured 2026-11-18 (`can_resume` false; recorded by the phase 3 exit, glue#79). 2 and 3 resolved at phase 3 start
(2026-11-13), rulings P3S-15 and P3S-16.

**Resolved in the cross-check (2026-10-29):** event naming (was part of OQ 4) — engine events take
M09's `run.` namespace (M09 owns the run stream and its type list); memory binding (was OQ 5) — M09
builds `EngineRunSpec.memory_binding`: `agent_thread` from `M06.open_thread`, or
`assistant_conversation` from `StartRunRequest.conversation_id` for M15's assistant runs.

**Resolved in fix round 1 (2026-10-29):** one approval gate (M09's `beginOperation`; the engine only
reacts); waits of a non-resumable engine keep the box; fencing on every box call; the event table
defers to M09 section 4 for payloads (adds `run.tool_call.started`; `run.progress.reported` carries
`percent?`; the time limit is `max_run_time` everywhere).

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** none (M07 adds no definer).
- **C:** C43 (a run credential lives one claim; `EngineRunSpec` carries the claim's fencing), C44 (the one
  approval gate in M09's `begin_operation`: an engine never creates a `tool_approval`); fix round 2: C65
  (`run.input.marked_untrusted` required of every engine); phase 3 start: C83 (engine A takes provider API
  keys and Bedrock only, P3S-15); phase 6: C90 (engine A's git workspace, verification and push, reusing
  the existing `Checkout`; G6 and G7).

## Slice amendments (2026-11-08, S0)

Written by OpenAgenticFramework#245 for the thin slice, ahead of phase 3 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Thin slice*.

1. Section 2: how `EngineRunSpec` reaches the box, `/run/oaf/spec.json`, and `load_spec()` (S0-1).
2. Section 8: the slice subset and the kernel types in a phase 2 kernel minor (S0-4).
3. Section 1: the minimal engine's descriptor leaves out `bedrock_converse` until P3-5e (S0-6).
4. Section 1: services read the descriptors from `OAF_ENGINES_DESCRIPTOR` (S0-7).

## Slice 2 amendments (2026-11-11, S10)

Written by OpenAgenticFramework#253 for slice 2, ahead of phase 3 Task 0 and phase 6 Task 0; each
ruling's wording is in [`../rulings.md`](../rulings.md) *Slice 2*.

1. Section 2 *The minimal engine in slice 2*: the `git` setting, `Checkout.branch`, `run_branch`, the
   checkout, `minimal@0.2.0` and "may use", `run.tool_call.completed`, `max_steps` 20 (S10-4).
2. Section 2 *The minimal engine in slice 2*: write/act calls outside the ledger; untrusted marking
   still required (S10-5).
3. Section 5: `git.checkout_failed` (S10-7).
4. Section 8: the slice 2 subset.

## Slices 3 and 4 amendments (2026-11-12, S30)

Written by OpenAgenticFramework#267 for slices 3 and 4, ahead of phase 3 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Slices 3 and 4*.

1. Section 2 *The minimal engine in slices 3 and 4*: `EngineRunSpec.conversation` with its caps, filled
   by M9; the render order `[system, *conversation, user]`; `minimal@0.3.0` with `memory.conversation`;
   the two `github.*` tools in the image; `run_branch` naming the full 32-hex id (S30-4).
2. Section 8: the slices 3 and 4 subset.

## Phase 3 start amendments (2026-11-13, P3S)

Written by [glue#75](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/75) from the
phase 3 plan's Gaps section. Rulings P3S-15 and P3S-16 in [`../rulings.md`](../rulings.md) *Phase 3
start*; README entry C83. Open questions 2 and 3 are closed above by the same rulings.

1. **Engine A's providers in phase 3** (sections 2, 8; P3S-15, C83). Provider API keys and Bedrock only.
   Google Vertex answers `engine.provider_unsupported`, which section 5 already carries, so no error code
   is added. Design 6.6 allows Vertex and ADR 0001 signs for Bedrock; what is missing is a measured way to
   keep a Vertex credential out of the box, and until that exists the engine refuses rather than carries
   one in. Closes OQ 2.
2. **How the platform toolset reaches the CLI** (section 2; P3S-16). A local stdio tool server runs
   **inside** the engine A box and is configured as the CLI's tool source; it calls the platform API with
   the run token. Report progress, ask a question, save an artifact and search knowledge all arrive that
   way. Nothing leaves the box except through the API and the broker, so this adds no egress path. Closes
   OQ 3.

## Phase 6 amendments (2026-11-13, P6)

Written by [glue#91](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/91) from the
phase 6 plan's Gaps section, for the build-now subset. Rulings G6 and G7; README entry C90.

1. **Engine A's git settings** (sections 2, 8; G6, C90).

   ```python
   GitWorkspace(enabled: bool)
   VerifySpec(command: list[str], junit_path: str, min_tests: int = 1, timeout_s: int = 1800)
   PushSpec(enabled: bool, max_attempts: int = 3)
   ```

   Engine A's settings gain `git: GitWorkspace`, `verify: VerifySpec`, `push: PushSpec` and
   `output_file: str | None` — a workspace path whose JSON is validated against the agent's output
   schema, so an agent that writes its answer to a file is checked the same way as one that returns it
   (`engine.output_invalid`, section 5).

   `min_tests` defaults to **1** on purpose: a verification command that runs and collects nothing
   exits 0, so without a floor a suite that found no tests would read as a green verification. It is the
   same shape as the count gate the kernel contract jobs use.

   **Engine A's `git` setting is not the minimal engine's.** The minimal engine's `git` is
   `{connection_id, base_ref}` (S10-4): the agent names the connection and the branch to start from.
   Engine A's is `GitWorkspace(enabled)` only, because its repository and base ref come from the
   **run's** binding, resolved by M9 from the definition's `git.repository_from` / `git.base_ref_from`
   over the run input (M09 *Phase 6 amendments*). Settings are per engine and `supported_settings` is
   per descriptor, so one key name carrying two shapes is legal — it is named here because a reader who
   knows one would otherwise assume the other.

2. **No second checkout type** (section 2; G6, C90). The phase 6 plan proposes
   `EngineRunSpec.git: GitCheckout(repository, base_ref, branch, route_base_url) | None`. **It is not
   added.** `EngineRunSpec.checkout = Checkout(path, remote, ref, branch)` already exists from S10-4 and
   already carries what a clone needs, and M9 already builds `remote` from the `github_git` route's base
   URL and the repository — which is exactly what `route_base_url` and `repository` are for. Adding
   `GitCheckout` beside it would give one thing two names and two spellings of the same ref
   (`base_ref` against `ref`), which is the fault `glue#280` records for an error code and is worse in a
   type: both would be built by M9, and nothing would say which an engine should read.

   So engine A reads `EngineRunSpec.checkout`, and the mapping is written down once, here:
   `repository` + `route_base_url` are how `remote` is built, and `base_ref` is `ref`.

3. **What engine A reports** (section 2; G7, C90). Its run output gains two keys:

   ```python
   VerificationResult(command: list[str], exit_code: int, passed: int, failed: int,
                      errors: int, skipped: int, report_found: bool, green: bool)
   ```

   - `data.verification: VerificationResult`
   - `data.git: {branch, head_sha, pushed: bool, push_attempts}`

   `report_found` is separate from `green` because they answer different questions: a verification whose
   JUnit report is missing has not passed, and must not be reported as having done so. `green` is false
   whenever `report_found` is false, whatever the exit code said.

4. **Error codes, and the three that are not added** (section 5; G6, G7, C90). One code is new:
   **`git.rebase_conflict`** (409).

   The plan also lists `git.push_failed`, `git.checkout_failed` and `git.repository_not_permitted` as
   engine codes. **`git.checkout_failed` is already in this contract's section 5**; `git.push_failed` is
   already in **M05**'s and `git.repository_not_permitted` is defined in **M05** by this same phase 6
   batch. None is restated here. The kernel's catalogues are one flat namespace, so a code defined in two
   contracts can carry only one text — the collision `glue#280` records. Engine A raises all three and
   cites them, the way M10 cites `git.checkout_failed` from here.

## Amendments (2026-11-18, oaf-kernel#166)

1. **The code of a rejected write/act call** (rule 4). A call whose `tool_approval` was rejected or
   expired goes back to the agent as a tool error with the code `pending_action.not_approved`, defined in
   M09's section 5 and cited here, not restated: the kernel's catalogues are one flat namespace. No
   contract has a closer existing code (`pending_action.changed_since_approval` and
   `pending_action.already_used` name other refusals), so none is added. The conformance test
   `test_await_approval_waits_then_proceeds_or_returns_rejection_to_agent` asserts that the result is an
   error and that the tool never ran.

## Amendments (2026-11-18, oaf-kernel#176)

1. **`run.llm_call.started`** (section 2 event table): always allowed, sent before each model call, kept
   for a summary-only run. It replaces the log-line step markers oaf-engines#23 writes today, which a
   summary-only run loses.
2. **How a resumed engine rebuilds its record** (section 2): steps from `run.llm_call.started`; unsettled
   writes from the ledger entry's tool pin and `args_digest` (M09). No new error code; the conformance
   name for what M9 keeps is M09's.
3. **Required of a resumable engine** (oaf-kernel#178 review round 1): `run.llm_call.started` before every
   model call when the descriptor says `can_resume`. Section 7 gains
   `test_resumable_engine_sends_llm_call_started_before_every_model_call`.

## Amendments (2026-11-18, OpenAgenticFramework#340)

1. **Broker refusals of a model call** (section 2): `broker.max_steps_reached` maps to
   `limit_reached(max_steps)` as `broker.max_spend_reached` already mapped to `limit_reached(max_spend)`,
   with no fallback after either; `broker.model_not_pinned` ends the run `failed` and is never a fallback
   trigger. The kernel ships the mapping as `BROKER_LIMIT_CODES`. Before the codes existed, the runner
   answered a step refusal with `broker.run_ended` and an unpinned model with
   `broker.destination_not_bound` (oaf-runner#66), neither of which an engine could map.
2. **No new conformance name.** `test_broker_spend_refusal_ends_with_max_spend` already proves the shape
   for a broker limit; a name per code would change oaf-engines' conformance run without testing a new
   behaviour. An engine's mapping is checked by its own tests against `BROKER_LIMIT_CODES`.

## Amendments (2026-11-25, OpenAgenticFramework#456)

1. **Rule 7 on a replayed assistant conversation.** A run bound to an `assistant_conversation` (M15)
   marks itself untrusted (`run.input.marked_untrusted`, `source = tool_result`,
   `ref = memory:<binding>`) before its first model call when **any** replayed tool result part is
   outside content: its `untrusted` (M04 *Amendments (2026-11-25)*) is `true` **or not recorded**. A
   result recorded `false` does not mark the run. Unknown provenance stays untrusted: a turn written
   before the field existed, or by an engine that did not set it, marks the run exactly as every
   replayed result did before. **A run bound to an `agent_thread` is unchanged**: any replayed tool
   result marks it, whatever it records, because a thread's user turns can carry outside text that
   nothing records (a triggered start's input is a user turn). Relaxing that is a separate decision.
2. **Memory records the verdict** (rule 8) on an assistant conversation: each stored tool result part
   carries `untrusted` as the engine decided it when the result was made — whatever `ToolResult` the
   engine handed the model: the runner's (including a reconcile's), a child's, the descriptor's for a
   result read back from M09's ledger, or the engine's own for a result it wrote itself (a refusal, a
   tool the run does not offer, a tool that raised), whose text is fixed — never re-derived on
   replay. A thread's
   parts do not carry it yet, so nothing on a thread depends on a reader that knows the key.
3. **What does not change.** M09's own marking (triggered starts, ledger completions of outside tools,
   `run.tool_call.completed` of a run with an outside tool) and the gate's rule are unchanged, and so
   is every tool's approval setting: the four assistant draft tools keep `safe_after_untrusted = false`
   (M15), so once a run has genuinely read outside content they ask again.

## Amendments (2026-11-26, oaf-runner#94)

1. **Rule 2: a long-lived run's step count is per input.** The minimal engine's `StepBudget` counted
   every `run.llm_call.started` of the run, so even with the broker counting per input (M10
   *Amendments (2026-11-26, oaf-runner#94)*), the engine would stop an assistant conversation at 200
   calls in total where M15 gives it 200 per input. The engine restarts its count only for an input it
   has not accepted before; re-accepting the input a resumed box is finishing keeps that input's count.
   The engine resetting its own count raises no limit: the broker's count, which only M9 can restart, is
   the limit. No conformance name is added; oaf-engines proves the rule with its own tests.


## Amendments (2026-11-27, oaf-orchestrator#152)

1. **Rule 2: a long-lived run answers each input with its own `run.output.produced`**, after the
   `run.input.accepted` of that `seq` and before the next input's acceptance, carrying that input's
   `answer` and `file_ids`. `answer` is absent when the turn produced no text, when the input
   carried nothing to answer (it is finished all the same), and always for an agent with an
   `output_schema`: nothing unvalidated reaches `run.output.produced` (M06, amended 2026-11-25,
   oaf-api#587), and such an agent's validated output is the closing report's. The report when the
   input stream closes is unchanged. M09 keeps the latest `run.output.produced` as the run's
   output, so a run ended at idle (a closed conversation, M09 amendment of 2026-11-26) ends with its
   last per-input answer. M09 counts an input finished at the `run.output.produced` after its
   acceptance (oaf-orchestrator `long_lived/resume.py`, `run_inputs.finished_at`, 0003n), and
   pauses an idle long-lived run, or ends one whose assistant conversation has ended (M09 and M15
   amendments of 2026-11-26, glue#532), only once every input is finished. Engine A runs no
   long-lived runs and is unaffected. **Measured on 2026-11-27:** the minimal engine reported only at stream
   close, which an open conversation never reaches, so no assistant conversation was ever idle and
   two of them held both workers of an install while a published agent's chat stayed `queued`.
   Section 7 gains `test_each_input_is_answered_with_its_own_output_while_the_stream_is_open`.

## Amendments (2026-11-28, OpenAgenticFramework#629)

Follow-up to OpenAgenticFramework#627. Two paths reach an engine when a write's outcome cannot be
established, and only one of them was right.

- **The runner raised** (oaf-engines#113, and a box killed mid-call): the engine completed the entry
  `outcome_unknown` and asked M9 again. Correct, and unchanged.
- **The runner returned an error result** (oaf-box#82): the engine completed it `failed` and the call
  settled. M9's ledger then held a settled `failed` row, the next identical proposal was given a fresh
  item and a fresh key, and M9 answered `proceed`. The write happened twice, and the only thing that
  had stood against it was the error message asking the model to check first.

The difference was invisible to the engine because the two paths carry different *shapes* of the same
fact. M05 *Amendments (2026-11-28, OpenAgenticFramework#629)* gives the second path a field, and this
amendment makes the engine read it.

1. **Rule 4** (section 2) gains it: a result whose `ToolResult.outcome_unknown` is true is completed
   `outcome_unknown` and never `failed`; the call does not settle; the field is read, never the message.
2. **An unsettled entry keeps its step and its item.** M9's key is `(run, step, item)`, so reusing the
   item alone is not enough: the step must be the same too, and rule 4 now says which step an engine
   sends (the run spec's, fixed for the run, never the model turn). A person's reject leaves the entry
   `outcome_unknown`, so it does not free the content either, in the same box or a later one. This was already the rule across a box (section 2 *Engine
   events*: a resumed engine takes its unsettled write/act items from the ledger, `intended` and
   `outcome_unknown` alike). It is now stated for the same box inside the same turn, which is where the
   duplicate came from: a settled row freed the content, an unsettled one must not.
3. **What the agent is told**, when no round settles the call: a tool error carrying
   `tool.outcome_unknown` with the runner's message. A generic platform code was standing in for it,
   which tells an agent nothing it can act on and tells a person reading the run even less; there is a
   catalogued code for exactly this now, with `en` and `es` messages.
4. **The bound is unchanged.** The rounds a call may take are still bounded, and the engine still
   refuses to dispatch a key it has already dispatched and not since reconciled. Those two guards and
   this one are independent: the bound stops a spin, the dispatch guard stops a `proceed` M9 should not
   have given, and this stops the entry ever looking settled when it is not.
5. **Section 7** gains `test_an_unknown_outcome_result_is_recorded_outcome_unknown_and_stays_unsettled`
   and `test_an_identical_write_after_an_unknown_outcome_reuses_its_step_and_item`. The second is the one the
   ticket asks for: a relay that saves the write and then answers 503, the same write proposed again,
   and exactly one effect at the end.
6. **Repositories** (to the coordinator): `oaf-engines` — `outcome_of` maps such a result to
   `outcome_unknown`, `through_ledger` asks M9 again rather than returning settled, answers unsettled
   for a `rejected` whose entry is `outcome_unknown`, and the minimal engine's unsettled-item map keeps
   the content in both cases. The step is already fixed per run there (`step_id` or the run id). `oaf-box` returns the new result (M05). No kernel
   change beyond M05's. M09's rules already answer `reconcile` or `await_approval` for the entry; its
   amendment of this date only says so for an entry a box completed.

## Amendments (2026-12-03, OpenAgenticFramework#759)

**An output over M09's event limit is stored as a file of the run, never cut and never refused.**
M09 refuses an event payload over 65,536 bytes (`run.event_too_large`, measured as `json.dumps` with
its defaults, so a non-ASCII character costs six bytes), and a refused event ends the box. An agent
that answers with a large CSV therefore failed `box_exited` after it had answered. The payload shape
in M09 section 4 does not change: `file_ids[]` was always there, and M09's own words for the 413 are
"store large data as a file".

1. **`run.output.produced`** (section 2 *Engine events*, and rule 2's per-input answer): an engine
   sends the output as it is when it fits. When it does not, the engine stores the largest of
   `answer` and `data` as a file owned by the run (M18 `createFile` + `uploadFileContent` under the
   run credential, as "save an artifact" already does), then the next if needed, and lists each in
   `file_ids`. The minimal engine names them `answer.txt` (`text/plain; charset=utf-8`) and
   `output.json` (`application/json`). `answer` then carries the answer's start, a line saying how
   many of how many bytes it shows, and one line per stored field naming its file and id; a stored
   `data` is left out of the event. The file holds the masked text, exactly what the event would
   have carried, as UTF-8; an unpaired surrogate, which UTF-8 cannot carry, is escaped losslessly
   (`\uXXXX` in `output.json`; in `answer.txt` with backslashes doubled and a first line saying
   so), never replaced. A file that cannot be stored fails the run with the reason; the engine never
   sends a cut answer as if it were the output.
2. **Never a 413 from M09.** If the event would still exceed 65,536 bytes once `answer` and `data`
   are files (many `file_ids`, a large `pull_request`), the run fails `engine.gave_up` with a message
   naming the size, before anything is stored when that can be measured first and after storing
   otherwise. M07 section 5 has no output-specific code and `Failed` refuses any other; a dedicated
   code would be a kernel change (`ERROR_CODES`, `en`/`es` messages, section 5), not made here.
3. **Readers.** The run view shows the cut answer and lists the file with a download (its existing
   file list); the API answers it in `output.answer` and `output.file_ids`, and the full text
   through `listFiles` / `createDownloadLink`. An agent node's item carries it in `files`.
   **Known limit, tracked in OpenAgenticFramework#764: a downstream workflow box step cannot read
   the stored file.** A run credential reaches only its own run's files (M18 section 2 rule 7) and
   the file is the child run's; the same already holds for engine A's artifacts. Closing it is a
   change to M18, oaf-api and M09's agent item (`files` as `FileRef`), not to this module.
4. **`run.log.appended`**: a line is text for a person and may be cut to fit, saying where. The
   marker object a later box reads is never cut. Only its `line` is, which repeats the marker's
   body for a person.
5. **A call whose stored-call marker cannot fit** (an asking assistant call with a very large
   input, such as `agents.request_test_run`) is refused before `beginOperation` with a
   `run.event_too_large` tool error the model reads. Nothing reaches M09 and no card is shown.
6. **Repositories** (to the coordinator): `oaf-engines` only (oaf-engines#151). No kernel, M09, M18,
   API or UI change.

## Amendments (2026-12-09, OpenAgenticFramework#33)

**Who is affected, and why now.** Every install that is upgraded. Section 1 makes the descriptor file
the release's `engines.json`, read from `OAF_ENGINES_DESCRIPTOR`, and `get_engine` a pure function over
it. That file is part of one process image and holds one release's descriptors. A run's platform
package digests are database state. So a run could pair an image from one release with a package from
another, and after an upgrade no running process can say which image an older release gave an engine
version at all. M05 *Amendments (2026-12-09, OpenAgenticFramework#33)* stores both halves in one
release generation; this amendment makes the descriptors readable from it. Ruling **U6-8**.

1. **Each release's descriptors are stored, not only shipped.** `oaf-release-record` writes the whole
   `engines.json` into the release's `installation_release_generations` row (M05, same date, point 2).
   The file in the image is the input to that write. `OAF_ENGINES_DESCRIPTOR` keeps two jobs: it is
   what the release step reads, and what `publishAgent` uses to check a **draft** against the current
   release. It no longer decides anything for a run.
2. **The descriptor functions take the set they read** (section 2). Same answers and the same
   `engine.not_found` as the file-reading forms:

   ```python
   DescriptorSet = Sequence[EngineDescriptor]   # one generation's descriptors, in the order stored

   def list_engines_in(descriptors: DescriptorSet) -> list[EngineDescriptor]:
       """Every engine and version of that generation."""

   def get_engine_in(descriptors: DescriptorSet, engine_id: str, version: str) -> EngineDescriptor:
       """One descriptor from that generation; raises engine.not_found."""
   ```

   They stay pure functions over a descriptor set (section 6). The file-reading forms stay for the
   release step and for checking a draft. Anything resolved for a **run** uses the `_in` form with the
   run's generation (M09, same date). The caller passes the descriptors, not a generation id, because
   M07 reads no database and owns no table.
3. **A stored generation's descriptors never change**, so an engine version's image cannot change under
   a run that recorded that generation.
4. **Do not simplify the stored copy away.** A later reader will see the descriptors in two places,
   the file and the generation row, and the row will look like a cache of the file. It is not. The file
   holds one release's descriptors and the row holds each release's, and the question a later run asks
   is about a release whose file this process never had. Re-reading or reloading the file answers none
   of it. Without the stored copy, keeping a published agent on the engine it was published with
   (OpenAgenticFramework#34) cannot be built at all.
5. **What this does not change.** The descriptor's fields and schema, `can_resume`,
   `validate_settings`, the conformance suite, the engine interface and everything inside a box. No
   release metadata is added beside the descriptors: a generation is the descriptors and the platform
   package digests, nothing else. A rule that needs to know what an engine build can do is answered by
   the build, not by the release (M09, same date, point 5).
6. **Section 7 gains two names**:
   - `test_get_engine_in_answers_from_the_set_it_is_given_not_from_the_environment`;
   - `test_two_generations_give_one_engine_version_two_image_digests`, which the file-reading form
     cannot express. These test the functions only; that a run starts its own generation's image is
     M09's `test_a_run_starts_the_generations_image_when_the_loaded_descriptors_name_another`.
7. **What must be added.** `oaf-kernel`: the two `_in` forms and `DescriptorSet` (additive; the
   existing forms keep their signatures). `oaf-api`: the write of the descriptors (M05's half).
   `oaf-orchestrator`: every run-resolving call on the `_in` form. `oaf-engines`: nothing.

## Amendments (2026-12-09, OpenAgenticFramework#34)

1. **A draft is checked against the current generation, not the file** (*Amendments (2026-12-09,
   OpenAgenticFramework#33)* point 1). `publishAgent`, `publishWorkflow` and their test snapshots check
   a draft with `get_engine_in`, and pick a quick agent's newest minimal engine with `list_engines_in`,
   over the descriptors of the generation they record (M06 and M08 *Amendments (2026-12-09,
   OpenAgenticFramework#34)*), so the check and the frozen object name one release. No publish or test
   snapshot reads the file. Ruling **U6-11**. Nothing
   else in this contract changes on this date.

## Amendments (2026-12-23, oaf-engines#26)

1. **A second identical create is not run.** A resumed box runs the calls M09 holds an unspent approval
   for, from M09's copy. When that call is `agents.create` or `workflows.create`, and M09 holds a call of
   the same tool, schema version and `args_digest` as `succeeded` that was proposed in the **same input's
   turn**, the minimal engine does not run it. It gives the model the first call's stored result instead,
   and reports it in `run.progress.reported`. Before this, a model that proposed the same create twice,
   both approved, made two agents.
2. **The approval stays unspent.** If the model repeats the call, it is answered with the first one's
   result again, never made on the leftover approval.
3. **A copy asked for later is made.** The same write, a create or any other, proposed in a later input's turn is a new call, with
   its own approval where one is needed. A resumed box never answers it with an earlier turn's result.
   An input that only carries an approval asks for nothing new, so there a repeat is still answered with
   the first one's result.
4. **Every other tool is unchanged.** Two identical approved writes of another tool are both made.

## Amendments (2026-12-23, oaf-engines#28 and #29)

What the minimal engine does when a new box takes over a run. No interface, event or error code changes.

1. **The interrupted turn is shown its own writes.** Before a write/act call runs, the engine records the
   call (key, tool, input) in its own marker on the run's stream. A box that takes the interrupted input
   again reads those markers, reads each result from M09 with `getOperation`, and gives the model the calls
   and results **after** the message they answer. Before this, a model that worded the call differently
   made the write twice.
2. **A write the box was stopped in is asked about again**, under its own key, before the model is called.
   M09 decides: reconcile, ask a person, or refuse. The engine never decides that it may be sent again.
   This also holds when the input being retaken is an approval M09 now lists empty because it was used.
3. **A large input is recorded shortened** and marked so. It is shown to the model and never sent. A
   summary-only run records no input for this, so its next box works as before. When the box was stopped
   in such a write, the model is told that nobody knows whether it was made.
4. **Without a memory binding, the turns a box skips are rebuilt** from the run's inputs and the answers in
   its `run.output.produced` events. The model is not asked for them again.
5. **An input is answered only when its own `run.output.produced` follows its acceptance** (rule 2).
   `run.run.paused` proves nothing about it.
6. **Not covered.** The model's own words are not replayed. Reads and agents used as tools: see
   *Amendments (2026-12-23, oaf-engines#24)*.

## Amendments (2026-12-23, OpenAgenticFramework#69)

**An answer made from nothing is not a success.** This is about a one-shot run of the minimal engine
whose agent has a web read (`rss.read`, `web.fetch`, `http.get`), and in which no tool or child agent
gave a result. A refused or failed call gives none, and neither does `files.save_artifact`.

1. It fails, with the reason in `run.engine.failed`, when its input held web addresses and nothing
   else: `engine.page_not_read` when the agent called no tool, `engine.gave_up` when it called one that
   gave nothing (*Amendments (2026-12-23, oaf-engines#72)*). Any other word, number or switch may be what the answer was made from.
2. It finishes, with one `run.progress.reported` saying nothing was read, when that is not certain: a
   web address came with something else, or there was no input at all.
3. It never fails for this in a run bound to a thread, or when a knowledge search of the run found
   passages. An address there gets the note of point 2.

The forced call that shapes a structured answer is not a tool call here. A run that fails anyway for
an empty or cut-off answer keeps that reason. Not judged: long-lived runs, agents with no web read,
and a run in which an earlier box made write calls, since what that box read is not kept.

## Amendments (2026-12-23, oaf-engines#72)

A run that was given only web addresses, and whose agent called no tool to read them, now fails
`engine.page_not_read`, a new code in section 5, instead of `engine.gave_up`. Saving a file, or calling a
tool the agent does not have, is not trying to read them. The run page shows a person the words of the code and
never the engine's own message, so the shared code could not say that the page was not read or what to
change. When the agent called a tool or a child agent and it gave nothing, the run still fails
`engine.gave_up`: telling the agent to read the address would not help, and M9 names a refused site only
under that code (M09 *Amendments*, web access, point 10). Which runs fail does not change.

## Amendments (2026-12-23, oaf-engines#24)

A box that takes the interrupted input again is also given what the earlier box read and what its agents
answered, each at its place among the writes. No interface, event or error code changes.

1. **Reads come from `run.tool_call.completed`.** A call with no `ledger_key`, of a tool the run still
   offers and that writes nothing, is shown with its recorded result and is not made again. A result that
   was cut to fit an event is left out, so the model reads the page again: part of a page is never shown as
   the page. It still counts as read when the run is judged for having read nothing. A read whose
   `untrusted` is not known is outside content. A file saved by `files.save_artifact` before the restart
   stays in the run's `file_ids`.
2. **An agent used as a tool is reached again, not started again.** What it was asked is recorded in the
   engine's marker before the child starts. The next box calls `startRun` with the same
   `Idempotency-Key`, waits for that child, and gives the model its answer. Only an exact copy is sent. If
   the question was too large to record whole, the model is told nobody knows whether it was made.
3. **A new message asks an agent anew.** The same question in a later input starts a new child. Repeated
   word for word in the interrupted input, it is answered once by the child it already has.
4. **Not covered.** The model's own words. Reads of a run with a checkout, which each box clones afresh,
   and of an assistant conversation, whose drafts change: those are made again. A summary-only run, which
   keeps neither results nor questions.
