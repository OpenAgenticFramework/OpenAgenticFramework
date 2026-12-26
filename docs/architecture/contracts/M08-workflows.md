# M08 — Workflows (full contract)
<!-- {% raw %} -->

**Full contract** (design 8 point 2), finished at phase 4 start (2026-11-18, glue#81). Every value fixed
then cites its ruling in [`../rulings.md`](../rulings.md) *Phase 4 start* (`P4S-<n>`).

| | |
|---|---|
| Module | M08 Workflows (`area:workflows`) |
| Repositories (design 8.5) | `oaf-kernel` (this contract; the frozen-graph schema; **the expression library**, owned by M08; the shared test format and lock rule with M06; the fake); `oaf-api` (drafts, versions, pinned samples, tests, expression preview, node-kind catalogue); `oaf-ui` (the canvas editor and mapping panel, on M16's shared canvas component) |
| Owning phase | 4 |
| Design | 6.8; 6.14 (edit lock); 6.15 (node kinds versioned, published versions pinned); 6.9 (one respond-to-webhook node per path, checked at publish); 6.10 (summary-only, runner labels, allowed hosts: stored here) |
| ADRs implemented | 0003 (CEL; the library, golden set, bounds, preview through the API), 0004 (code node source stored in the frozen graph, never run by the platform), 0008 (canvas, outline view, edit-lock polling, `dagre` layout), 0017 point 12 (publish refusal), 0002 rule 7 (tool pins) |
| Rulings that bind this module | R6, R10, R12, R14, R17, R18, R19, R20, R25, R26, R32, R33, R38 — the 13 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

| Operation | Why |
|---|---|
| `M01.authorize` | permissions; preview checks the caller may see the referenced run or sample (ADR 0003 point 10) |
| `M01.register_resource`, `M01.forget_resource` | workflows are shareable things (creator, team shares) |
| `M13.record_audit` | every change, publish overrides, approval-off per tool node |
| `M05.find_tools`, `M05.describe_tool`, `M05.pin_tools`, `M05.newer_versions` | tool nodes and their pins |
| `M05.check_usable`, `M05.check_bindable_on_runner` | publishing binds connections (6.1); ADR 0017 point 12 |
| `M06.current_published`, `M06.get_frozen`, `M06.add_references`, `M06.release_references`, `M06.newer_versions` | agent nodes pinned by version; "a newer version of agent X exists" |
| `M04.get_model` | inline "quick agent" model capabilities |
| `M07.validate_settings` | quick agents run on the minimal engine |
| `M09.start_run` | test runs and test-suite runs of a frozen test snapshot (`DefinitionRef(kind="workflow", test_snapshot_id=…)`) |
| `M09.consume_approved_action` | the meta assistant's `run (on-behalf-of)` credential may publish or start a test run only with an approved, used-once `assistant_change` pending action for that call, at the approved revision and content hash (6.7; R14, R20, R25, R26) |
| `m09_orchestrator.read_run_events(bigint, int)`, `m09_orchestrator.enqueue_event_job(uuid, text)` (M9's own definers) | the `run.run.*` consumer enqueues one tenant job per event, keyed on M9's `run_events` row (event-consumer rule; R33, R38) |
| `M09.get_run`, `M09.get_step_items` | pinned sample data; preview by reference (run, node, item index) |
| `M09.cancel_runs_of` | "stop" with cancel of running runs |
| `M11.list_triggers` (filtered by target) | trigger nodes' URLs and schedules shown on the canvas (M11 owns them) |
| `M11.set_triggers_enabled_for` | publish turns the workflow's triggers on, stop turns them off; on publish M11 reads this version's trigger nodes back through `trigger_nodes` and creates, retargets or disables the matching triggers (M11 owns them) |
| `M18.store_file` / `M18.get_file` / `M18.open_file` | pinned samples larger than the 10 MB rule are stored as files (owner kind `workflow`) |

Called by others (owner side written here): M09 (frozen graph, test snapshots, expression library), M11 (is this workflow published; `trigger_nodes`, called inside `M11.set_triggers_enabled_for`), M14 (import, export, template-owned digests), M15 (public API only, with its `run (on-behalf-of)` credential, ruling R20).

---

## 1. Owns

Schema `m08_workflows`, tenant tables under ADR 0014's RLS; template-ownable rows carry `installation_id`.

**Tables whose pinned policy admits the `job` credential** (ruling of 2026-10-29; for Task 12): `workflows` and `workflow_versions` (read only: `current_published` and `trigger_nodes` under a trigger firing's job; `current_published` and `get_frozen` of its one workflow under an `alert_rule` job, glue#372), `workflow_test_results` and `outbox` (written by the `run.run.*` event job). No other M08 table admits `job`.

| Table | Holds |
|---|---|
| `workflows` (+`installation_id`) | the draft graph: nodes (kind, kind version, settings, position), edges (ports, mapping), workflow settings (`vars`), error workflow reference, runner labels, allowed hosts, `summary_only`, `max_run_time_s` (P4S-23); per node: retry policy, on-error choice, once-per-item / once-for-all, always run, approval/form deadline and its outcome, thread key for agent nodes, approval-off and "safe after untrusted input" for tool nodes; inline quick agents; state; current version (the live one); `last_live_version` (kept by a stop, moved by every publish and roll back; backfilled with the workflow's highest-numbered version, which is exact for every row from before this amendment because no roll back existed then; amended 2026-11-27, OpenAgenticFramework#597); `first_published_at` (set by the first publish, never cleared; amended 2026-11-27, OpenAgenticFramework#597); draft revision; creator, team; template-owned digest |
| `workflow_versions` (+`installation_id`) | immutable frozen graphs: all references pinned (agent versions, sub-workflow versions, error workflow version, tool pins, node-kind versions), **expression language version** (ADR 0003 point 7), bound connections, quick agents; the `content_hash` of the draft it was frozen from (amended 2026-11-27, OpenAgenticFramework#597); the `trio` computed at publish (amended 2026-12-22, OpenAgenticFramework#193) |
| `workflow_test_snapshots` | immutable frozen graphs of a **draft** taken at test start, as M06's `agent_test_snapshots`: what a test run executes and resumes on. Kept while a test or a test result inside the run retention period refers to it, then removed by M9's retention sweep (P4S-13) |
| `version_references` | incoming pins from other workflows (sub-workflow, error workflow) and from templates (rules.md 13) |
| `edit_locks` | kernel lock rule, as M06 |
| `pinned_samples` | a node's output pinned from a past run (or an M18 file id when large) |
| `workflow_tests`, `workflow_test_results` | kernel shared test format, as M06 |
| `outbox` | this module's events (ruling R10) |
| `node_kinds` | installation table: every node kind and version shipped (triggers, agents, logic, data, tools, human, outputs — 6.8 table), with its settings schema and ports |

**Ids at the boundary** (rules.md 7): `wf_…` (workflow), `smp_…` (pinned sample), `wtst_…` (workflow test), `wtr_…` (test result). Versions are integers under a workflow; node ids are names unique within a graph; node kinds are `<group>.<name>` slugs with integer versions (P4S-1).

## 2. Internal interface

Python `Protocol`s and models in `oaf-kernel` (`oaf_kernel.contracts.m08_workflows`). Every tenant-scoped
operation takes the caller's `TenantContext` and none takes a tenant id (rules 1). Models are frozen
pydantic models with `extra="forbid"` unless a line says otherwise. Every value written here cites the
ruling that fixed it ([`../rulings.md`](../rulings.md) *Phase 4 start*, `P4S-<n>`).

### Models

```python
class WorkflowVersionRef(BaseModel):          # frozen
    workflow_id: str                          # wf_…
    version: int                              # >= 1

class Referrer(BaseModel):                    # who pins a workflow version (version_references)
    kind: Literal["workflow", "agent", "template"]
    id: str
    version: int | None                       # None for a template installation

class NewerWorkflow(BaseModel):
    workflow_id: str
    pinned_version: int
    newest_version: int

class NewerNodeKind(BaseModel):
    slug: str
    pinned_version: int
    newest_version: int

class NodeKindRef(BaseModel):                 # frozen
    slug: str                                 # "<group>.<name>", one of the 30 v1 slugs below (P4S-1)
    version: int                              # >= 1; every v1 kind is version 1

class RetryPolicy(BaseModel):                 # P4S-4
    count: int = 0                            # 0..10; 0 = no retry (6.10: no accidental repeats)
    backoff: Literal["fixed", "exponential"] = "exponential"
    delay_s: int = 5                          # 1..3600; the first wait
    max_delay_s: int = 3600                   # delay_s..3600; exponential doubling is capped here

class Position(BaseModel):
    x: float
    y: float

class Node(BaseModel):
    id: str                                   # ^[a-z][a-z0-9_]{0,63}$, unique in the graph; stable across edits
    kind: NodeKindRef
    settings: dict[str, Any]                  # validated against the kind's settings schema (catalogue below)
    position: Position
    retry: RetryPolicy = RetryPolicy()
    on_error: Literal["stop", "continue", "error_edge"] = "stop"
    mode: Literal["per_item", "all_items"]    # default: the kind's default mode (catalogue below)
    always_run: bool = False                  # run even with no input items (6.8)

class Mapping(BaseModel):
    fields: dict[str, str]                    # key ^[A-Za-z_][A-Za-z0-9_]{0,63}$, at most 200 keys; each
                                              # value a whole CEL expression, or a holed text when it
                                              # contains "{{" (ADR 0003 points 1, 5)

class Edge(BaseModel):
    from_node: str
    from_port: str
    to_node: str
    to_port: str
    mapping: Mapping | None = None            # None: items pass unchanged

class QuickAgent(BaseModel):                  # an agent.quick node's inline agent; no M06 row
    prompt: str                               # 1..32,768 characters
    model: ModelRef                           # M04's ModelRef(provider_id, model_name)
    settings: dict[str, Any] = {}             # minimal-engine settings, checked by M07.validate_settings

class WorkflowSettings(BaseModel):
    vars: dict[str, Any] = {}                 # at most 64 KiB as compact JSON; the `vars` scope
    error_workflow_id: str | None = None      # pinned to its current published version at publish
    runner_labels: list[str] = []
    allowed_hosts: list[str] = []             # first filter at publish (R18)
    summary_only: bool = False
    max_run_time_s: int | None = None         # P4S-23: None = the installation's run-time default;
                                              # at most the installation maximum (7 days)

class WorkflowGraph(BaseModel):
    nodes: list[Node]                         # at most 500
    edges: list[Edge]                         # at most 2,000

class TriggerNodeSpec(BaseModel):
    node_id: str                              # stable: a republish keeps the node's trigger, URL and secret
    kind: Literal["webhook", "schedule", "watcher", "email"]
    spec: WebhookSpec | ScheduleSpec | WatcherSpec | EmailSpec   # M11's types, from the node's settings

class DiffEntry(BaseModel):
    target: Literal["node", "edge", "setting"]
    id: str                                   # node id, "<from_node>.<from_port>-><to_node>.<to_port>", or setting name
    change: Literal["added", "removed", "changed"]
    before: Any | None
    after: Any | None

class ApprovalView(BaseModel):                # R26, as M06's
    content_hash: str                         # sha256 hex over the canonical JSON of the whole draft
    diff: list[DiffEntry]                     # against the current published version; platform-rendered

class FrozenWorkflow(BaseModel):              # a published version or a test snapshot; immutable
    workflow_id: str
    version: int | None                       # None for a test snapshot
    test_snapshot_id: str | None
    name: str
    nodes: list[Node]                         # every node's kind pinned by version
    edges: list[Edge]
    settings: WorkflowSettings
    agent_pins: dict[str, AgentVersionRef]    # node id -> M06 version (agent.published nodes)
    workflow_pins: dict[str, WorkflowVersionRef]   # node id -> version (logic.subworkflow nodes)
    error_workflow: WorkflowVersionRef | None
    tool_pins: dict[str, PinnedTool]          # node id -> M05 pin (tool.call and output.message nodes)
    quick_agent_engines: dict[str, str]       # node id -> minimal-engine version (P4S-39): a plain
                                              # version string ("0.3.0"), one entry per agent.quick
                                              # node, filled at publish and never changed
    bound_connections: list[str]
    expression_language_version: str          # ADR 0003 point 7
    workflow_image_version: str               # the one workflow box image (ADR 0004)
    content_hash: str
    def node(self, node_id: str) -> Node: ...

class WorkflowDefinitionDoc(BaseModel):       # export and templates; never a secret, connection ids only
    format_version: Literal[1]
    workflow_id: str
    name: str
    description: str
    draft: WorkflowGraph
    settings: WorkflowSettings
    versions: list[FrozenWorkflow]

class CompatibilityProblem(BaseModel):
    workflow_id: str
    version: int
    kind: Literal["node_kind_missing", "tool_missing", "expression_version_missing", "image_missing"]
    ref: str                                  # "data.filter@1", a tool pin, a language or image version

class GraphProblem(BaseModel):                # P4S-22
    code: str                                 # a section 5 code: workflow.graph_invalid,
                                              # workflow.duplicate_respond_node, workflow.node_kind_not_found,
                                              # or an expression.* code
    reason: str                               # one of the graph reasons in section 5
    node_id: str | None
    edge_index: int | None
    message_key: str                          # "graph.<reason>" or the expression code
    params: dict[str, Any] = {}
```

`FrozenWorkflow` holds code-node source as it was written (stored and forwarded, never run by the
platform, ADR 0004), the quick agents inside their nodes' settings, and everything above. A test
snapshot (`freeze_draft_for_test`) has the same shape with `version=None` and `test_snapshot_id` set.

**A quick agent's engine is pinned like everything else** (P4S-39; glue#360, oaf-kernel#230). A
`QuickAgent` names no engine, so the frozen version names one for it: `quick_agent_engines` carries one
entry per `agent.quick` node, the `minimal` engine version `M07.list_engines()` reports as its newest at
the moment of the freeze. Publish fills it in step 6 and checks the node's settings against **that**
descriptor, so the settings a published version was admitted on are the settings the engine it pinned
supports; a release that ships a newer minimal engine does not move a published quick agent, exactly as
a published agent keeps the engine version M06 froze for it. A test snapshot fills it the same way, and
publish **reuses** it: when the latest test snapshot of the workflow was frozen from the same draft
revision publish is freezing, publish copies that snapshot's `quick_agent_engines` entry for each node
instead of asking `M07.list_engines()` again, so a test run and the publish that follows it are checked
against one version even if a newer minimal engine shipped in between. With no such snapshot (none, or
one of an older revision) publish pins the newest minimal version. Unpinned, the publish-time
check and the run would read different descriptors, and a setting could stop being supported under a
version nobody chose.

### Expression models (ADR 0003)

```python
Value = None | bool | int | float | str | list["Value"] | dict[str, "Value"]
# JSON numbers enter as float; integers outside ±2^53 as int (ADR 0003 point 4)

class TextRange(BaseModel):
    start: int                                # 0-based character offset into the whole text
    end: int                                  # exclusive

class Expression(BaseModel):                  # what parse returns; the parsed tree is private to the library
    text: str
    form: Literal["cel", "holed"]             # "holed" when the text contains "{{"
    language_version: str

class ScopeShape(BaseModel):                  # field names and JSON types, for check (no values)
    item: dict[str, Any] | None               # a JSON-schema-like shape; None outside per-item scope
    items: bool = False                       # True only for an all_items node
    node: dict[str, dict[str, Any]] = {}      # earlier nodes' item shapes
    vars: dict[str, Any] = {}

class RunScope(BaseModel):                    # the `run` variable
    id: str
    workflow_version: int | None
    started_at: datetime                      # expression time; there is no now()
    trigger: dict[str, Any] | None

class Scope(BaseModel):
    item: dict[str, Any] | None
    items: list[dict[str, Any]] | None        # only for an all_items node; never a by-reference list
    node: dict[str, list[dict[str, Any]]]
    run: RunScope
    vars: dict[str, Any]

class Bounds(BaseModel):                      # P4S-2
    max_length: int = 4_096                   # characters, checked before the parser
    max_depth: int = 32                       # nesting, checked before the parser
    max_cost: int = 100_000                   # see *How max_cost is enforced* below
    max_wall_ms: int = 100                    # wall clock per evaluation
    max_string_bytes: int = 1_048_576         # any string built
    max_list_elements: int = 10_000           # any list built
DEFAULT_BOUNDS = Bounds()

class Problem(BaseModel):
    code: Literal["expression.syntax", "expression.field_missing", "expression.limit_exceeded",
                  "expression.type_mismatch", "expression.invalid"]
    position: TextRange | None
    message_key: str                          # the code
    params: dict[str, Any] = {}               # e.g. {"field": "vip", "item_index": 0}

class ExpressionError(Exception):
    problem: Problem
```

A missing field is `expression.field_missing` with `params = {"field": <name>, "item_index": <n>}` and
the English text `field "<name>" not found in item <n>` (ADR 0003 point 6); exceeding any bound is
`expression.limit_exceeded` with `params = {"bound": <field name of Bounds>}`. An `items` expression
over a list passed by reference is `expression.limit_exceeded` with `bound = "items_by_reference"`
("use a code node", P4S-17).

**How `max_cost` is enforced** (oaf-kernel#34, oaf-kernel#196). The chosen implementation has no
adjustable cost meter: the bound is its **fixed budget of 10,000 comprehension iterations** together with
the wall clock `max_wall_ms`. Exceeding either is `expression.limit_exceeded` with `bound = "max_cost"`,
one bound rather than two, because which of the two fires first depends on the machine and a node error
must be the same on every attempt. The field keeps its value for a later implementation with a meter.
**`expression.invalid`** is a construct workflows refuse (a comprehension over a map); it is an error for
that item like the other `expression.*` codes.

### Operations

```python
class WorkflowDefinitions(Protocol):
    async def get_frozen(self, ctx: TenantContext, ref: WorkflowVersionRef) -> FrozenWorkflow:
        """A published version, every reference pinned. workflow.version_not_found."""
    async def freeze_draft_for_test(self, ctx: TenantContext, workflow_id: str) -> str:
        """Freeze the current draft into an immutable test snapshot, pins resolved now; returns its id.
        Called by this module before M09.start_run for a test run."""
    async def approval_view(self, ctx: TenantContext, workflow_id: str, revision: int, *, confirmed_operation_id: str | None = None, request_digest: str | None = None) -> ApprovalView:  # the two keywords: a trigger card's view, OpenAgenticFramework#657
        """R26: refuses with pending_action.changed_since_approval unless `revision` is the current draft
        revision; content hash of the whole draft and a node- and edge-level diff against the current
        published version (all added when none)."""
    async def get_test_snapshot(self, ctx: TenantContext, snapshot_id: str) -> FrozenWorkflow:
        """The snapshot a test run executes; the same on every claim and resume."""
    async def current_published(self, ctx: TenantContext, workflow_id: str) -> WorkflowVersionRef:
        """workflow.not_published when draft or stopped."""
    async def add_references(self, ctx: TenantContext, referrer: Referrer, refs: list[WorkflowVersionRef]) -> None:
        """Record that a published version pins these workflow versions (sub-workflows, error workflow)."""
    async def release_references(self, ctx: TenantContext, referrer: Referrer) -> None:
        """Drop a referrer's pins once it can no longer run."""
    async def classify_change(self, ctx: TenantContext, workflow_id: str, operation_id: str, body: dict) -> ChangeClass:
        """Amended 2026-11-27, OpenAgenticFramework#597: as M06's, for a proposed `updateWorkflowDraft`."""
    async def newer_versions(self, ctx: TenantContext, refs: list[WorkflowVersionRef]) -> list[NewerWorkflow]:
        """'A newer version of workflow X exists', for each pinned ref; never applied."""
    async def trigger_nodes(self, ctx: TenantContext, ref: WorkflowVersionRef) -> list[TriggerNodeSpec]:
        """The version's trigger.webhook, trigger.schedule, trigger.watcher and trigger.email nodes, read
        by M11 inside set_triggers_enabled_for(enabled=True). trigger.manual, trigger.api and
        trigger.workflow have no M11 trigger."""
    async def export_for_tenant(self, ctx: TenantContext) -> AsyncIterator[WorkflowDefinitionDoc]:
        """M02's owner export (6.2): drafts and versions, connection ids only, never a secret."""
    async def check_upgrade_compatibility(self, target: PlatformRelease) -> list[CompatibilityProblem]:
        """M17's pre-upgrade check (6.15): for every published version, each pinned node-kind version is in
        the target catalogue, each tool pin is in the target's built-in set or the tenant's packages, the
        expression language version is supported, the workflow image version is shipped; then runs every
        published workflow's tests in the dry-run database (results listed, never blocking the return).
        Maintenance role in the dry-run database, no credential (ruling R6)."""

class WorkflowTemplates(Protocol):            # for M14, phase 5 (types only in phase 4)
    async def import_definition(self, ctx: TenantContext, doc: WorkflowDefinitionDoc, installation_id: str) -> str: ...
    async def replace_template_owned(self, ctx: TenantContext, workflow_id: str, doc: WorkflowDefinitionDoc, expected_digest: str) -> None: ...
        # workflow.template_conflict after a buyer edit
    async def template_owned_digest(self, ctx: TenantContext, workflow_id: str) -> str | None: ...
    async def export_definition(self, ctx: TenantContext, ref: WorkflowVersionRef) -> WorkflowDefinitionDoc: ...

class ExpressionLibrary(Protocol):            # pure, in oaf-kernel (oaf_kernel.expressions); the only evaluator
    language_version: str
    def parse(self, text: str, bounds: Bounds = DEFAULT_BOUNDS) -> Expression: ...
        # length and nesting checked before the parser; raises ExpressionError
    def check(self, expr: Expression, scope_shape: ScopeShape) -> list[Problem]: ...
        # unknown variables, fields missing from the shape, type mismatches; never evaluates
    def evaluate(self, expr: Expression, scope: Scope, bounds: Bounds = DEFAULT_BOUNDS) -> Value: ...
        # a "holed" expression evaluates to its rendered text; raises ExpressionError
    def render(self, text_with_holes: str, scope: Scope, bounds: Bounds = DEFAULT_BOUNDS) -> str: ...
        # ADR 0003 point 5: strings as-is, integral doubles without ".0", true/false, null as "", lists
        # and maps as compact JSON
```

Callers, credential kinds and refusals (every operation may also answer `auth.unauthenticated` and
`auth.forbidden`):

| Operation | Callers | Kinds | Errors |
|---|---|---|---|
| `get_frozen` | `oaf-orchestrator`, `oaf-api` | run, session, api_key, delegation; `job` only through its binding: a trigger firing's, for the version its trigger pins (oaf-kernel#219, as built), or an `alert_rule`'s, for the version `current_published` answers now for its bound workflow (glue#372); any other version, workflow or job is `auth.forbidden` | `workflow.version_not_found` |
| `freeze_draft_for_test` | `oaf-api` (this module, before `M09.start_run`) | session, api_key, run (on-behalf-of) | `workflow.not_found` |
| `approval_view` | `oaf-orchestrator` (R26) | run (on-behalf-of), session, api_key | `workflow.not_found`, `pending_action.changed_since_approval` |
| `get_test_snapshot` | `oaf-orchestrator` | run (its own test run's snapshot only, or for a quick-agent child of a test run the snapshot its `version_ref` names, P4S-39), session, api_key | `workflow.snapshot_not_found` |
| `current_published` | `oaf-triggers`, `oaf-orchestrator` | run, job, session, api_key, delegation | `workflow.not_found`, `workflow.not_published` |
| `add_references` | `oaf-api` (this module's publish; M14 in phase 5) | session, api_key, run (on-behalf-of) — the publisher's | `workflow.version_not_found` |
| `release_references` | `oaf-api` (this module; M14 in phase 5) | session, api_key, run (on-behalf-of) | none |
| `newer_versions` | `oaf-api` (`getWorkflowNewerVersions`) | session, api_key | none (an unknown ref is left out) |
| `classify_change` (amended 2026-11-27, OpenAgenticFramework#597) | `oaf-orchestrator` (M9's gate) | run (the assistant's own run) | `workflow.not_found` |
| `trigger_nodes` | `oaf-triggers` (inside `set_triggers_enabled_for`), `oaf-orchestrator` | run, job, session, api_key, delegation | `workflow.version_not_found` |
| `export_for_tenant` | `oaf-api` (M02's owner export) | session (owner) | none |
| `check_upgrade_compatibility` | M17's pre-upgrade command | none: maintenance role in the dry-run database (R6) | none |
| `import_definition`, `replace_template_owned`, `template_owned_digest`, `export_definition` | `oaf-api` (M14, phase 5) | session, api_key (publisher or buyer admin, as M14 states) | `workflow.not_found`, `workflow.version_not_found`, `workflow.template_conflict` (`replace_template_owned`), `request.validation` (`import_definition`) |

A run credential reads `get_frozen` and `current_published` only for the sub-workflow and error-workflow
versions its own version pins, through M01's `pinned_child` run scope (P4S-9). The expression library is
a kernel import, not a call.

**Quick agents** (inline agents of one node) have no M06 row: M09 starts their child runs with
`DefinitionRef(kind="quick_agent", id=<workflow id>, version=<workflow version>, node_id=<node>)` (or the
test snapshot's id for a test run) and reads the definition from this module's frozen graph; their model
is checked with `M04.get_model` and their settings with `M07.validate_settings` at publish, on the
engine version the frozen version pinned for that node (`quick_agent_engines`, P4S-39). A quick agent
has no memory and no thread (P4S-10).

**A quick-agent run reads its own version, and only it** (P4S-39). A run of
`DefinitionRef(kind="quick_agent", …)` has no definition of its own, so `M01.record_run_scope` writes its
parent workflow version as the run's `RunScope.version_ref`
(`workflow:<workflow id>:<version>`, or `workflow:<workflow id>:<snapshot id>` for a test run: the parent
workflow's `workflow:` prefix, not the run's own kind `quick_agent`; amended 2026-11-26, glue#411), and the `pinned_child` scope of
`workflow.read` admits `get_frozen` of **exactly that version** — it is how the run reads its own node's
prompt, model, settings and pinned engine version. That version is the run's whole scope: a quick-agent
run does **not** inherit its parent workflow run's `child_refs`, so its `child_refs` are empty and the
sub-workflow and error-workflow versions the parent version pins are not admitted to it. `get_frozen` of
any other version under that credential — another version of the same workflow, another workflow's
version, one of the parent's sub-workflow or error-workflow pins, or one that does not exist — answers
`workflow.version_not_found`, the same code and body an unknown version answers, so the refusal says
nothing about whether that version exists. A quick-agent child of a **test run** reads its definition
with `get_test_snapshot` of exactly the snapshot named by its `version_ref`, never with `get_frozen`
(which takes only a published `WorkflowVersionRef`); any other snapshot id answers
`workflow.snapshot_not_found` as an unknown one does.

### The node-kind catalogue, version 1 (P4S-1; design 6.8, 6.9)

Thirty kinds, each `version=1`, shipped in `oaf_kernel.workflows.node_kinds.CATALOGUE_V1` and seeded into
`node_kinds`. **Step** says where the node runs (P4S-15): *platform* nodes are executed by M09 in the
orchestrator and need no box; *box* nodes are executed by the step executor in the workflow box.
**Ports** are the fixed port names; every node whose `on_error` is `error_edge` also has an output port
`error`. "Holed" settings are texts with `{{ … }}` holes; "CEL" settings are whole expressions; both are
evaluated by M09 per item (or once, with `items`, in `all_items` mode) before the node runs, so the box
never evaluates (ADR 0003). The catalogue carries each kind's settings JSON schema; the fields below are
its required content.

| Slug | Step | Default mode | Inputs | Outputs | Settings |
|---|---|---|---|---|---|
| `trigger.manual` | platform | all_items | — | `main` | `input_schema?` (JSON schema of the run form) |
| `trigger.webhook` | platform | all_items | — | `main` | M11's `WebhookSpec` fields (`auth_mode`, `response_mode`, `timeout_s`) |
| `trigger.schedule` | platform | all_items | — | `main` | M11's `ScheduleSpec` fields |
| `trigger.watcher` | platform | all_items | — | `main` | M11's `WatcherSpec` fields |
| `trigger.email` | platform | all_items | — | `main` | M11's `EmailSpec` fields (6.9 inbound email) |
| `trigger.api` | platform | all_items | — | `main` | `input_schema?`; the entry of a run started by `startRun` |
| `trigger.workflow` | platform | all_items | — | `main` | `input_schema?`; the entry of a sub-workflow or error-workflow run |
| `agent.published` | platform | per_item | `main` | `main` | `agent_id` (pinned to its current published version at publish); `thread_key?` (holed, empty = no memory, P4S-10); `keep_source?` (boolean, default `false`; amended 2026-12-23, oaf-orchestrator#9). The incoming mapping builds `{task, fields?}`: `task` is the child's message, and an item whose `task` is absent, null or blank fails `step.agent_message_missing` before its child starts (amended 2026-11-27, OpenAgenticFramework#534); or `{input}`, an object that is the child's structured input for an agent with input fields (amended 2026-11-28, OpenAgenticFramework#645); each output item is exactly `{answer, data, files, run}`, plus `source` when `keep_source` is on |
| `agent.quick` | platform | per_item | `main` | `main` | `quick_agent: QuickAgent`; `keep_source?` and the output item as `agent.published` |
| `logic.if` | platform | per_item | `main` | `true`, `false` | `condition` (CEL, boolean) |
| `logic.switch` | platform | per_item | `main` | `case_1` … `case_<n>`, `default` | `cases` (1..20 CEL booleans; the first true case wins) |
| `logic.loop` | platform | all_items | `main`, `loop_back` | `body`, `done` | none; `body` carries one item at a time into the inner section, whose end connects to `loop_back`; `done` carries the collected results in input order |
| `logic.merge` | platform | all_items | `in_1` … `in_<n>` | `main` | `inputs` (2..10); waits until every incoming branch delivered or was skipped; appends in port order |
| `logic.wait` | platform | all_items | `main` | `main` | exactly one of `until` (CEL yielding an RFC 3339 time), `for_s` (1..2,592,000), `event_key` (holed; P4S-19) |
| `logic.subworkflow` | platform | all_items | `main` | `main` | `workflow_id` (pinned to its current published version at publish); `awaited` (default true: output = the child's output items; false: output = `{run}` at once) |
| `logic.stop_error` | platform | all_items | `main` | — | `message` (holed); fails the run |
| `data.set` | box | per_item | `main` | `main` | `fields: Mapping`, merged into the item (P4S-7) |
| `data.map` | box | per_item | `main` | `main` | `fields: Mapping`, replaces the item (P4S-7) |
| `data.filter` | box | per_item | `main` | `main` | `keep` (CEL, boolean) |
| `data.sort` | box | all_items | `main` | `main` | `key` (CEL, per item), `order` (`asc` \| `desc`, default `asc`); stable |
| `data.aggregate` | box | all_items | `main` | `main` | `op` (`count` \| `sum` \| `min` \| `max` \| `list`), `value?` (CEL, per item), `group_by?` (CEL, per item) |
| `data.code` | box | per_item | `main` | `main` | `source` (Python 3.12, at most 64 KiB, defining `run`), `timeout_s` (1..300, default 30; M09 section 9) |
| `tool.call` | box | per_item | `main` | `main` | `tool` (package, tool id; pinned at publish), `connection_id?`, `args: Mapping`, `approval_off` (default false), `safe_after_untrusted` (default false) |
| `human.approval` | platform | all_items | `main` | `approved`, `rejected` | `subject`, `description` (holed), `recipients` (user ids; P4S-5), `deadline_s?` or `deadline?` (CEL, RFC 3339), `deadline_outcome` (`reject` \| `fail_run`; required with a deadline; never `approve`, P4S-11). `per_item` mode asks once per item |
| `human.form` | platform | all_items | `main` | `submitted`, `rejected` | `form_schema` (JSON schema), `subject`, `description`, `recipients`, `deadline_s?`/`deadline?`, `deadline_outcome` as approval; the submitted values become the output item |
| `output.respond_webhook` | platform | all_items | `main` | `main` | `status` (100..599, default 200), `headers` (only `Content-Type`, `Cache-Control`), `body` (a `Mapping` or one CEL expression); the first respond node reached answers (P4S-3) |
| `output.webhook` | box | per_item | `main` | `main` | `connection_id`, `path` (holed, starts with `/`), `body: Mapping?`, `approval_off` (default false), `safe_after_untrusted` (default false); a JSON POST to the path under the connection's base URL, through the platform's `http.request` version 2 and the broker; the node names no tool and publish pins that one (P4S-12; *Amendments (2026-12-25, oaf-api#17)*) |
| `output.write_file` | box | per_item | `main` | `main` | `name` (holed), `content_type`, `content` (CEL); the item gains `file` (`FileRef`). A step made again saves one file per item, not one per attempt, and M09 creates no pending action for it (M09 *Amendments (2026-11-28, OpenAgenticFramework#655)*) |
| `output.artifact` | box | per_item | `main` | `main` | as `output.write_file`; the file is also listed in `run.output.produced.file_ids` |
| `output.message` | box | per_item | `main` | `main` | `tool` (the pinned email or Gmail send tool), `connection_id?`, `to`, `subject`, `body` (holed) (P4S-12) |

### Graph rules (`oaf_kernel.workflows.graph.validate`)

`validate(frozen_or_draft, catalogue) -> list[GraphProblem]` is pure and is run on every draft save
(problems returned as warnings, never refusing the save, P4S-22) and at publish (any problem refuses).
Reasons, in the order checked:

1. `duplicate_node_id` — two nodes share an id.
2. `unknown_node_kind` — a node's `(slug, version)` is not in the catalogue (code `workflow.node_kind_not_found`).
3. `settings_invalid` — settings fail the kind's schema, or `mode` is not allowed for the kind (trigger and logic kinds take only their default; `human.approval`, `human.form`, `data.code`, `tool.call`, the agent kinds and the box output kinds take either).
4. `no_entry_trigger` — no node of a `trigger.*` kind.
5. `trigger_has_input` — an edge ends at a trigger node.
6. `port_not_found` — an edge names a node or port that does not exist (including `error` on a node whose `on_error` is not `error_edge`).
7. `cycle_outside_loop` — a cycle that does not pass through a `logic.loop` node's `body` output and return on its `loop_back` input.
8. `respond_paths_conflict` — one `output.respond_webhook` node is reachable from another (code `workflow.duplicate_respond_node`, P4S-3). Respond nodes on branches that never meet (the two ports of one `logic.if`) are allowed.
9. `deadline_outcome_not_allowed` — an approval or form node's `deadline_outcome` is `approve` (R25, P4S-11).
10. `expression_invalid` — a setting or mapping fails `parse` or `check` (code: the expression's own code; `position` in `params`).
11. `agent_task_missing` — an edge into an `agent.published` or `agent.quick` node has a mapping with no `task` field, or has no mapping and starts at a `trigger.schedule` or `trigger.email` node (amended 2026-11-27, OpenAgenticFramework#534).  An `input` field satisfies it for `agent.published` (amended 2026-11-28, OpenAgenticFramework#645).
12. `agent_input_missing` — an edge into an `agent.published` node whose agent declares input fields has no `input` in its mapping (only when the caller passes `agent_input_fields`; amended 2026-11-28, OpenAgenticFramework#645).
13. `node_unreachable` — a node of a known kind other than a trigger that no path of edges from any trigger node reaches (not checked when there is no trigger; amended 2026-11-28, OpenAgenticFramework#649).

Codes are `workflow.graph_invalid` unless a reason names another.

## 3. Public API

Served by `oaf-api`. Every operation may also answer `auth.unauthenticated` and `auth.forbidden`. All paths under `/v1`; lists are `Page[T]` with `limit` and `cursor` (rules 9);
mutating calls take an `Idempotency-Key` header. Every write is audited (source `ui`, `api_key`, `mcp`,
`assistant`). Draft writes need the edit lock and `If-Match: <draft revision>`. **The revision is an `int`**: a
monotonic counter per workflow, starting at 1 and raised by every draft write, the same type as M09's
`ConfirmedCall.revision`; in `ETag` and `If-Match` it is sent as the quoted decimal (`"7"`) (P4S-38).

`run (on-behalf-of)` is the meta assistant's credential (rulings R12, R20), with the same rules as M06:
its lock holder is the on-behalf-of user, and `publishWorkflow` / `startWorkflowTestRun` from it need an
`approved_action_id` checked and used up through `M09.consume_approved_action`, with the draft's current
content hash (`workflow.confirmation_required`; `pending_action.changed_since_approval` when the draft
moved after the approval, R26).

**Draft saves** (`createWorkflow`, `updateWorkflowDraft`) never refuse a graph problem: unknown node
kinds, bad ports, cycles, respond conflicts and expression problems come back in `problems` and the save
is kept (P4S-22). They refuse only a request that fails its field rules — the body's schema
(`request.validation`) and the allowed-host first filter (`workflow.allowed_host_invalid`), as M06's draft
saves do.

**Response models.** `Workflow(id, name, description, state: "draft" | "published", published_version:
int | None, revision: int, graph: WorkflowGraph, settings: WorkflowSettings, lock: Lock | None, problems:
list[GraphProblem], created_by, team_id: str | None, created_at, updated_at)` with `ETag: <revision>`;
`WorkflowSummary(id, name, description, state, published_version, revision, settings, lock, created_by,
team_id, created_at, updated_at, trio: WorkflowTrio | None)` (amended 2026-12-22,
OpenAgenticFramework#193: `Workflow` without `graph`, `problems`, `first_published_at`,
`last_live_version`, `unpublished_changes` and `last_test`, plus `trio`); `WorkflowVersion(workflow_id, version,
frozen: FrozenWorkflow, published_by, published_at, tests_overridden: bool)`; `Lock` as M06's;
`NodeKind(slug, version, group, step: "platform" | "box", default_mode, modes, inputs, outputs,
settings_schema, label_key, deprecated: bool)`; `PinnedSample(id, workflow_id, node_id, source_run_id,
item_count, items: list[Item] | None, file_id: str | None, created_by, created_at)` (`items` null when
stored as a file); `WorkflowTest(id, workflow_id, name, input, node_id: str | None, assertions:
list[Assertion])` (the kernel's shared test format; `node_id` None applies the assertions to the run's
output, otherwise to that node's output items); `WorkflowTestResult(id, test_id, run_id,
test_snapshot_id, passed, failures: list[str], created_at)`; `WorkflowNewerVersions(agents:
list[NewerAgent], workflows: list[NewerWorkflow], tools: list[NewerTool], node_kinds:
list[NewerNodeKind])`.

### Workflows and versions

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/node-kinds` | `listNodeKinds` | `group?`, page | `Page[NodeKind]` (the installed catalogue, every version) | — | session, api_key, run (on-behalf-of) |
| GET `/v1/recipes` | `listRecipes` | `q` (1–200 characters), `limit?` (1–10, default 3) | `RecipeSearch` (amended 2026-12-03, OpenAgenticFramework#743: the recipes that match, best first, and the index of every recipe) | `request.validation` | session, api_key, run (on-behalf-of) |
| GET `/v1/workflows` | `listWorkflows` | `state?`, `q?`, page | `Page[WorkflowSummary]`, paged over the workflows the caller may read, so the cursor says nothing about the others (amended 2026-12-26, oaf-api#186) | — | session, api_key, delegation, run (on-behalf-of) |
| POST `/v1/workflows` | `createWorkflow` | `{name, description?, graph?, settings?}` | 201 `Workflow` (draft; the caller holds the lock; graph problems in `problems`, P4S-22) | `workflow.allowed_host_invalid`, `request.validation` | session, api_key, run (on-behalf-of) |
| GET `/v1/workflows/{workflow_id}` | `getWorkflow` | `If-None-Match?` | `Workflow` or 304 (ADR 0008 point 3) | `workflow.not_found` | session, api_key, delegation, run (on-behalf-of) |
| PATCH `/v1/workflows/{workflow_id}` | `updateWorkflowDraft` | `If-Match`; any of `name`, `description`, `graph`, `settings` (a given field replaces that field whole) | `Workflow` (graph problems in `problems`, the save kept; P4S-22) | `workflow.not_found`, `workflow.locked`, `workflow.lock_not_held`, `workflow.stale_draft`, `workflow.allowed_host_invalid`, `request.validation` | session, api_key, run (on-behalf-of) |
| DELETE `/v1/workflows/{workflow_id}` | `deleteWorkflow` | — | 204 | `workflow.not_found`, `workflow.referenced` (details: referrers) | session, api_key; M15's undo context (R19, R32: the reversing call of an assistant `createWorkflow`, one call, one workflow) |
| POST `/v1/workflows/{workflow_id}/copy` | `copyWorkflow` | `{name?}` | 201 `Workflow` (new draft from the draft, or from the published version when published; the original untouched) | `workflow.not_found` | session, api_key |
| POST `/v1/workflows/{workflow_id}/publish` | `publishWorkflow` | `If-Match`; `{override_failing_tests?: {reason}, approved_action_id?}` | 201 `WorkflowVersion` (the next version; amended 2026-11-27, OpenAgenticFramework#597) | `workflow.not_found`, `workflow.lock_not_held`, `workflow.stale_draft`, `workflow.locked` (the lock was lost while publishing), `workflow.confirmation_required`, `workflow.graph_invalid`, `workflow.duplicate_respond_node`, `workflow.node_kind_not_found`, `workflow.reference_not_published`, `workflow.quick_agent_invalid`, `tool.version_not_found`, `connection.use_forbidden`, `connection.enters_box_on_remote_runner`, `workflow.allowed_host_invalid`, `workflow.tests_failed`, `pending_action.changed_since_approval`, `pending_action.not_approved`, `pending_action.already_used` (in check order below) | session, api_key, run (on-behalf-of, after a confirmation) |
| POST `/v1/workflows/{workflow_id}/stop` | `stopWorkflow` | `{cancel_running: bool = false}` | `Workflow` (draft again) | `workflow.not_found`, `workflow.not_published` | session, api_key |
| POST `/v1/workflows/{workflow_id}/triggers/start` (amended 2026-11-28, OpenAgenticFramework#657) | `startWorkflowTriggers` | `{version, approved_action_id?}` | `WorkflowTriggersState` (`workflow_id`, `version`, `enabled`, `on`) | `workflow.not_found`, `workflow.not_published`, `workflow.live_version_changed`, `workflow.confirmation_required`, `pending_action.not_approved`, `pending_action.already_used`, `pending_action.changed_since_approval`, and M11's refusals | session, api_key, run (on-behalf-of) |
| POST `/v1/workflows/{workflow_id}/triggers/stop` (amended 2026-11-28, OpenAgenticFramework#657) | `stopWorkflowTriggers` | as `startWorkflowTriggers` | as `startWorkflowTriggers` | as `startWorkflowTriggers` | session, api_key, run (on-behalf-of) |
| POST `/v1/workflows/{workflow_id}/rollback` (amended 2026-11-27, OpenAgenticFramework#597) | `rollbackWorkflow` | `{version}` | `Workflow` (that version live) | `workflow.not_found`, `workflow.not_published`, `workflow.version_not_found`, `connection.use_forbidden`, `connection.enters_box_on_remote_runner` | session, api_key |
| GET `/v1/workflows/{workflow_id}/versions` | `listWorkflowVersions` | page | `Page[WorkflowVersion]` without `frozen` | `workflow.not_found` | session, api_key, delegation |
| GET `/v1/workflows/{workflow_id}/versions/{version}` | `getWorkflowVersion` | — | `WorkflowVersion` | `workflow.version_not_found` | session, api_key, delegation |
| GET `/v1/workflows/{workflow_id}/newer-versions` | `getWorkflowNewerVersions` | — | `WorkflowNewerVersions` (against the draft's pins, or the published version's when published) | `workflow.not_found` | session, api_key |

**Publish** runs these steps in this order. A refusal in steps 1 to 11 answers its code and **nothing is
written** — no version, no reference, no trigger change, and the approved action is not used — so a retry
after a fix works with the same approval:

1. Lock held and `If-Match` current — `workflow.lock_not_held`, `workflow.stale_draft` (a published workflow is published again as its next version since 2026-11-27, OpenAgenticFramework#597). From `run (on-behalf-of)` only another user's live lock is refused here (`workflow.locked`), and the lock is taken with the final checks (amended 2026-11-26, oaf-api#602).
2. From `run (on-behalf-of)`: `approved_action_id` present — `workflow.confirmation_required`. It is only checked for presence here; it is used in step 11.
3. `graph.validate` and every expression `parse` and `check` — `workflow.graph_invalid` (details: `problems`), `workflow.duplicate_respond_node` (P4S-3).
4. Node kinds exist at their versions — `workflow.node_kind_not_found`.
5. Agent nodes pin `M06.current_published`; sub-workflow nodes and the error workflow pin this module's `current_published` — `workflow.reference_not_published`.
6. Quick agents: each `agent.quick` node pins into `quick_agent_engines` the version the latest test snapshot of the same draft revision pinned for it, or, with no such snapshot, the newest `minimal` version `M07.list_engines()` reports; then `M04.get_model` has the capabilities the settings need and `M07.validate_settings` passes on **that pinned** engine descriptor (`M07.get_engine("minimal", <the pinned version>)`) — `workflow.quick_agent_invalid` (details: node id, the provider's or engine's code, and the setting and rule; P4S-24, P4S-39, *Amendments (2026-12-03, OpenAgenticFramework#769)*).
7. `M05.pin_tools` for `tool.call` and `output.message` nodes — `tool.version_not_found`. `output.webhook` names no tool; it is pinned `http.request` version 2 of `oaf/builtin`, and the same tool id of any other package is `tool.version_not_found` (*Amendments (2026-12-25, oaf-api#17)*).
8. `M05.check_usable` for every bound connection — `connection.use_forbidden`; with runner labels, `M05.check_bindable_on_runner(…, remote=True)` — `connection.enters_box_on_remote_runner` (ADR 0017 point 12).
9. Every allowed host passes M06's first filter (not private, loopback, link-local, metadata, CGNAT or platform-internal) — `workflow.allowed_host_invalid` (the broker checks the resolved address, R18).
10. Tests pass, or `override_failing_tests.reason` is given — `workflow.tests_failed`; an override is audited and the version records `tests_overridden=true`. A workflow with no tests passes.
11. **In one transaction** (P4S-27): re-check the lock and revision under a row lock on the draft (`workflow.locked`, `workflow.stale_draft`); write the immutable version with the expression language and workflow image versions, `M06.add_references` and this module's `version_references`; then, from `run (on-behalf-of)` only and as the **last** call before commit, `M09.consume_approved_action(ctx, id, ConfirmedCall("publishWorkflow", "workflow", workflow_id, revision), content_hash)` — `pending_action.changed_since_approval`, `pending_action.not_approved`, `pending_action.already_used` roll the transaction back. Commit. M09 is another service, so one case is not atomic: if the commit fails after the approval was used, nothing is published and the assistant needs a new confirmation; it is never the other way round.
12. After the commit, `M11.set_triggers_enabled_for(ctx, TriggerTarget("workflow", workflow_id, version), True)` (M11 reads the committed version through `trigger_nodes`), then emit `workflows.version.published`. If M11 refuses, the response is that error, with `details` carrying `version` (the committed version) and `triggers_inactive: true` (P4S-38), so the caller knows the version exists; the version stays committed with its triggers off and no published event; stopping and publishing again repairs it. A publish that never reached M11 is repaired by the platform (*Amendments (2026-12-25, oaf-api#16)*).

**Stop:** `M11.set_triggers_enabled_for(…, False)`; with `cancel_running`, `M09.cancel_runs_of`; the
workflow is a draft again (its versions kept, still runnable where others pin them);
`workflows.workflow.stopped`. In-flight runs stay on the version they started with.

**Changing a published workflow** (amended 2026-11-27, OpenAgenticFramework#597) follows M06 section 3
*Changing a published agent* item for item, with this module's names: the draft is always writable
(`updateWorkflowDraft` and `acquireWorkflowLock` on a published workflow change the draft only, and
`workflow.published_read_only` is answered by no operation); nothing that serves the live workflow reads
the draft (a trigger firing starts the version its M11 trigger pins, whose `trigger_nodes` it read, so
the firing's configuration and the graph it runs are one version; a manual or API start reads the version
`current_published` names; a parent's
sub-workflow and error-workflow pins keep the version its own frozen definition pinned, as today); `publishWorkflow` on a published workflow runs steps 1 to 12 on the
draft and makes version `max + 1` current, step 12 moving the trigger nodes (a republish keeps a
node's trigger, URL and secret, as today) with the version current at the call, re-read under the
workflow's row lock and held until M11 answers, as M06 item 3 says, with `details.triggers_moved: false`
if M11 refuses, which is step 12's existing case (steps 1 to 11 have committed, and the response says
so with `details.version`), not a refusal of steps 1 to 11 (with the same stated limit as M06 item 3: two writes in two services, repaired by a
roll back to the current version, not detected);
`rollbackWorkflow(version)` (`workflow.publish`, session and api_key) makes any other retained version (earlier or later) of a
published workflow live, re-running steps 8 and 9 for the caller and not the tests, moves the trigger
nodes by the same rule (a roll back to the current version changes nothing but re-sends the move, the
repair after `triggers_moved: false`), audits `workflows.workflow.rolled_back`, emits
`workflows.version.rolled_back`, and leaves the draft alone; `Workflow` gains `first_published_at` and
`unpublished_changes` (the draft's `content_hash` against the live version's), `first_published_at`
backfilled from the oldest version, as M06 item 5 says. Screens: **Change with
the assistant** in every state (M15), **Edit next version** on a published workflow, and **Make this
version live** in Versions.

### Edit lock (the kernel lock rule, `oaf_kernel.editlock`; 6.14; ADR 0008 point 3)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/workflows/{workflow_id}/lock` | `acquireWorkflowLock` | — | `Lock` | `workflow.not_found`, `workflow.locked` (details: holder) | session, run (on-behalf-of; holder is the on-behalf-of user) |
| PUT `/v1/workflows/{workflow_id}/lock` | `renewWorkflowLock` | — | `Lock` | `workflow.lock_not_held` | session, run (on-behalf-of) |
| DELETE `/v1/workflows/{workflow_id}/lock` | `releaseWorkflowLock` | — | 204 | `workflow.lock_not_held` | session, run (on-behalf-of) |
| POST `/v1/workflows/{workflow_id}/lock/takeover` | `takeOverWorkflowLock` | — | `Lock` | `auth.forbidden` (admin only) | session |

The lease and renewal are M06's (P3S-9: 120 s lease, renewed every 30 s). Viewers poll `getWorkflow`
every 2–3 s with `If-None-Match`; no event for draft saves.

### Pinned samples, tests and test runs

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/workflows/{workflow_id}/samples` | `pinSampleData` | `{run_id, node_id}` | 201 `PinnedSample` (stored as an M18 file, owner kind `workflow`, when over the run's item-reference threshold) | `workflow.not_found`, `run.not_found`, `run.step_not_found`, `workflow.run_data_not_kept` (summary-only run, P4S-14) | session, api_key |
| GET `/v1/workflows/{workflow_id}/samples` | `listSampleData` | `node_id?`, page | `Page[PinnedSample]` | `workflow.not_found` | session, api_key |
| DELETE `/v1/workflows/{workflow_id}/samples/{sample_id}` | `unpinSampleData` | — | 204 | `sample.not_found` | session, api_key |
| POST `/v1/workflows/{workflow_id}/samples/{sample_id}/to-test` | `createWorkflowTestFromSample` | `{name?}` | 201 `WorkflowTest` (the source run's input becomes the test input; the sample's items become exact-fields assertions on that node) | `workflow.not_found`, `sample.not_found`, `workflow.run_data_not_kept`, `workflow.lock_not_held` | session, api_key |
| GET `/v1/workflows/{workflow_id}/tests` | `listWorkflowTests` | page | `Page[WorkflowTest]` | `workflow.not_found` | session, api_key |
| POST `/v1/workflows/{workflow_id}/tests` | `createWorkflowTest` | `{name, input, node_id?, assertions}` | 201 `WorkflowTest` | `workflow.not_found`, `workflow.lock_not_held`, `request.validation` | session, api_key |
| PATCH `/v1/workflows/{workflow_id}/tests/{test_id}` | `updateWorkflowTest` | any of the create fields | `WorkflowTest` | `workflow_test.not_found`, `workflow.lock_not_held` | session, api_key |
| DELETE `/v1/workflows/{workflow_id}/tests/{test_id}` | `deleteWorkflowTest` | — | 204 | `workflow_test.not_found`, `workflow.lock_not_held` | session, api_key |
| POST `/v1/workflows/{workflow_id}/tests/run` | `runWorkflowTests` | — | 202 `{test_snapshot_id, run_ids}` (one snapshot; one test run per test) | `workflow.not_found` | session, api_key |
| GET `/v1/workflows/{workflow_id}/tests/results` | `listWorkflowTestResults` | `test_id?`, page | `Page[WorkflowTestResult]` | `workflow.not_found` | session, api_key |
| POST `/v1/workflows/{workflow_id}/test-runs` | `startWorkflowTestRun` | `{input, approved_action_id?}` | 202 `{run_id, test_snapshot_id}` | `workflow.not_found`, `workflow.confirmation_required`, `pending_action.changed_since_approval`, `pending_action.not_approved`, `pending_action.already_used` | session, api_key, run (on-behalf-of, after a confirmation) |

Test runs are `M09.start_run` with `DefinitionRef(kind="workflow", id, version=None, test_snapshot_id)`
and `test=True`; a test run starts no error workflow (P4S-21). Results are written by the `run.run.*`
event job only (section 4). **Summary-only runs give no pinned sample and no test** (P4S-14).
**Test snapshots are kept** while a test or a test result inside the run retention period refers to them,
then removed by M9's retention sweep (P4S-13).

### Expressions

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/expressions/preview` | `previewExpression` | `{expression, scope: "item" \| "items" = "item"}` and exactly one source: `{run_id, node_id, item_index?}` or `{sample_id, item_index?}` (`item_index` required for `scope="item"`); **no field accepts item data** | `{value: Value, type: str}` | `run.not_found` / `sample.not_found` (404; a run the caller may not see answers exactly as an unknown one), `expression.syntax`, `expression.field_missing`, `expression.type_mismatch`, `expression.limit_exceeded` (also a result over 64 KiB), `expression.preview_rate_limited` (with `Retry-After`), `workflow.run_data_not_kept`, `request.validation` | session, api_key, run (on-behalf-of) |
| POST `/v1/expressions/check` | `checkExpression` | `{expression}` and at most one of `scope_shape`, `{sample_id}`, `{run_id, node_id}` | 200 `{problems: list[Problem], type: str \| None}` | `run.not_found`, `sample.not_found`, `request.validation` | session, api_key, run (on-behalf-of) |

Preview loads the item through `M09.get_step_items` or the pinned sample, evaluates with
`DEFAULT_BOUNDS` and `run.started_at` of the source run, and is limited to **60 per minute per user and
600 per minute per tenant** (P4S-2; M12's limiter scopes `expression_preview_user` and
`expression_preview_tenant`). Errors carry a `Problem` with its position.

### Actions declared for M1 (P4S-6)

| `ActionSpec.name` | Operations | `min_role` | `reads_only` | `shareable` | `run_scope` | `job_ok` |
|---|---|---|---|---|---|---|
| `workflow.read` | `listWorkflows`, `getWorkflow`, `listWorkflowVersions`, `getWorkflowVersion`, `getWorkflowNewerVersions`, `listSampleData`, `listWorkflowTests`, `listWorkflowTestResults`, `listNodeKinds`, `listRecipes`, `checkExpression`, `previewExpression`; `get_frozen`, `current_published`, `trigger_nodes` | `viewer` | true | true | `pinned_child` | true |
| `workflow.edit` | `createWorkflow`, `updateWorkflowDraft`, `copyWorkflow`, the lock operations but takeover, samples and tests writes, `runWorkflowTests`, `startWorkflowTestRun` | `builder` | false | true | `none` | false |
| `workflow.publish` | `publishWorkflow`, `stopWorkflow`, `rollbackWorkflow` (amended 2026-11-27, OpenAgenticFramework#597), `startWorkflowTriggers`, `stopWorkflowTriggers` (amended 2026-11-28, OpenAgenticFramework#657) | `builder` | false | true | `none` | false |
| `workflow.delete` | `deleteWorkflow` (the creator, or an admin) | `builder` | false | true | `none` | false |
| `workflow.lock_takeover` | `takeOverWorkflowLock` | `admin` | false | false | `none` | false |
| `workflow.run` | `M09.start_run` of a published workflow under a `job` bound to an `alert_rule` only (glue#372) | `admin` | false | false | `none` | true |

**`workflow.run` is checked for one start only** (amended 2026-11-20, glue#372, P4S-40): M9's
`start_run` under a `job` bound to an alert rule whose channel is a workflow (M09 section 2 *Runs*).
M01 admits that `job` to `workflow.run` on the one workflow its `bound_scope` names, and of
`workflow.read` only to `current_published` of it and `get_frozen` of the version that answers; to no
other workflow, operation or `job_ok` action. No `session`, `api_key`, `run` or `delegation` start is
checked against it; those starts keep the checks they have. `min_role` is `admin` and the action is not
shareable, so a role or a share never reaches it by accident.

### Secondary reads for an on-behalf-of run (amended 2026-11-19, glue#357)

Two of these operations read things that are **not** the call's target, and from a `run (on-behalf-of)`
every one of those reads was refused: `workflow.read` and `agent.read` carry `run_scope =
"pinned_child"`, and what a publish is about to pin is not yet a pinned child of the assistant's run.
So each operation names the reads it checks, and M1 admits exactly those while that operation is
served, with steps 2–4 evaluated for the on-behalf-of user (M01 *How `authorize` decides* step 1,
`OperationReads`). Nothing else is widened, only a read may be named, and a plain run is unchanged.
Each read is **bound** to the served operation's target (`OperationReads.bound_to`): a version the
workflow being published or tested does not pin is another target, and a read on it is
`auth.forbidden` even when the user can see it. The assistant's own `getWorkflow`, `listNodeKinds`,
`previewExpression` and `checkExpression` are named in M15 section 3 (the last two since glue#367),
which is where the tools that call them are listed.
The **served** operation names them, never the internal callee it reaches.

| Operation | Secondary reads | Bound to | Read on, and why |
|---|---|---|---|
| `publishWorkflow` | `workflow.read`, `agent.read` | `target_pins` | the sub-workflows and the error workflow step 5 pins through `current_published`, and the agents of `agent.published` nodes through `M06.current_published`. The version does not exist yet, so none of them is in the run's `child_refs` |
| `startWorkflowTestRun` | `workflow.read`, `agent.read` | `target_pins` | the same pins, resolved by `freeze_draft_for_test` into the test snapshot the run executes |

`approval_view` needs no row of its own: it is reached from `M09.createPendingAction`, which names
`workflow.read` there (M09 section 3), and M1 reads the operation being served.

## 4. Events

Events are written to `m08_workflows.outbox` and read through the ADR 0015 pattern (ruling R10). Payloads
are unchanged at phase 4 start.

**Emitted:** `workflows.workflow.created` (`workflow_id`, `name`); `workflows.workflow.deleted` (`workflow_id`); `workflows.version.published` (`workflow_id`, `version`, `tests_overridden`); `workflows.workflow.stopped` (`workflow_id`, `version`, `cancel_running`); `workflows.version.rolled_back` (`workflow_id`, `version`, `from_version`; amended 2026-11-27, OpenAgenticFramework#597); `workflows.test_run.completed` (`workflow_id`, `passed`, `failed`). Trigger nodes are turned on and off by the call to `M11.set_triggers_enabled_for`, not by these events. No event for draft saves (ADR 0008).

**Consumed:** `run.run.succeeded`, `run.run.failed`, `run.run.cancelled`, `run.run.timed_out` (M09) — test results. Credential as M06: the consumer loop calls M9's `m09_orchestrator.enqueue_event_job(event_id, 'm08')` (R38) for test runs of kind `workflow`, and a `job` writes `workflow_test_results` and `outbox` only.

## 5. Errors

| code | status | en | es |
|---|---|---|---|
| `workflow.not_found` | 404 | Workflow not found. | No se encontró el flujo de trabajo. |
| `workflow.version_not_found` | 404 | That version of the workflow does not exist. | Esa versión del flujo de trabajo no existe. |
| `workflow.not_published` | 409 | This workflow is not published. | Este flujo de trabajo no está publicado. |
| `workflow.change_needs_approval` (amended 2026-11-27, OpenAgenticFramework#597) | 409 | This change needs a person's approval first. | Este cambio necesita primero la aprobación de una persona. |
| `workflow.published_read_only` (answered by no operation since 2026-11-27, OpenAgenticFramework#597; kept for older clients) | 409 | A published workflow cannot be edited. Stop it or make a copy first. | Un flujo de trabajo publicado no se puede editar. Detenlo o haz una copia primero. |
| `workflow.locked` | 409 | Someone else is editing this workflow. | Otra persona está editando este flujo de trabajo. |
| `workflow.lock_not_held` | 409 | Open the workflow for editing first. | Primero abre el flujo de trabajo para editarlo. |
| `workflow.stale_draft` | 412 | The workflow changed since you opened it. Reload it. | El flujo de trabajo cambió desde que lo abriste. Vuelve a cargarlo. |
| `workflow.referenced` | 409 | This workflow is used by published work and cannot be deleted. | Este flujo de trabajo lo usa trabajo publicado y no se puede eliminar. |
| `workflow.tests_failed` | 409 | The workflow's tests failed, so it was not published. | Las pruebas del flujo de trabajo fallaron, así que no se publicó. |
| `workflow.graph_invalid` | 400 | The workflow has a problem that stops it from running. | El flujo de trabajo tiene un problema que impide ejecutarlo. |
| `workflow.duplicate_respond_node` | 409 | Only one "respond to webhook" node may answer the same path. | Solo un nodo "responder al webhook" puede responder a la misma ruta. |
| `workflow.reference_not_published` | 409 | An agent or workflow this workflow uses is not published. | Un agente o flujo de trabajo que usa este flujo no está publicado. |
| `workflow.node_kind_not_found` | 400 | Unknown node kind or version. | Tipo o versión de nodo desconocidos. |
| `workflow.quick_agent_invalid` | 400 | A quick agent in this workflow uses a model or setting that is not available. | Un agente rápido de este flujo usa un modelo o ajuste que no está disponible. |
| `workflow.run_data_not_kept` | 409 | That run kept only its summary, so its data cannot be used. | Esa ejecución solo guardó su resumen, así que sus datos no se pueden usar. |
| `workflow.allowed_host_invalid` | 400 | An allowed host must be a public address or name, not a private or platform one. | Un host permitido debe ser una dirección o nombre público, no uno privado ni de la plataforma. |
| `workflow.live_version_changed` (amended 2026-11-28, OpenAgenticFramework#657) | 409 | The live version changed since this was asked for. Look at the new version and ask again. | La versión publicada cambió desde que se pidió esto. Revisa la nueva versión y vuelve a pedirlo. |
| `workflow.confirmation_required` | 403 | A person must confirm this before the assistant can do it. | Una persona debe confirmar esto antes de que el asistente pueda hacerlo. |
| `workflow.tool_host_not_allowed` | 400 | A tool imported from an API description reaches a host this workflow does not allow. Add the host to the workflow's allowed hosts, or give the tool a connection. | Una herramienta importada de una descripción de API llega a un host que este flujo de trabajo no permite. Agrega el host a los hosts permitidos del flujo o dale una conexión a la herramienta. |
| `workflow.catalogue_entry_disabled` | 409 | This workflow uses an API an admin has turned off for the workspace. | Este flujo de trabajo usa una API que un administrador desactivó para el espacio de trabajo. |
| `workflow.template_conflict` | 409 | This workflow was edited in this workspace, so the template update cannot replace it. | Este flujo de trabajo se editó en este espacio de trabajo, así que la actualización de la plantilla no puede reemplazarlo. |
| `workflow_test.not_found` | 404 | Test not found. | No se encontró la prueba. |
| `workflow.snapshot_not_found` | 404 | That test snapshot of the workflow does not exist. | Esa instantánea de prueba del flujo de trabajo no existe. |
| `workflow.migration_refused` | 409 | This workflow cannot move to that release: something it uses is missing there. | Este flujo de trabajo no puede pasar a esa versión: falta algo que usa. |
| `sample.not_found` | 404 | Pinned sample not found. | No se encontró la muestra fijada. |
| `expression.syntax` | 400 | The expression has a mistake at the marked position. | La expresión tiene un error en la posición marcada. |
| `expression.field_missing` | 400 | A field the expression reads is missing from the item. | Falta en el elemento un campo que la expresión lee. |
| `expression.limit_exceeded` | 400 | The expression is too large or took too long. | La expresión es demasiado grande o tardó demasiado. |
| `expression.type_mismatch` | 400 | The expression combines values of types that don't fit together. | La expresión combina valores de tipos que no encajan. |
| `expression.invalid` | 400 | The expression uses something workflows don't allow here, such as a loop over a map. | La expresión usa algo que los flujos de trabajo no permiten aquí, como un recorrido sobre un mapa. |
| `expression.preview_rate_limited` | 429 | Too many previews. Wait a moment. | Demasiadas vistas previas. Espera un momento. |

Also returned: `run.not_found`, `run.step_not_found` (M09), `pending_action.*` (M09), `tool.version_not_found`,
`connection.use_forbidden`, `connection.enters_box_on_remote_runner` (M05), and the kernel codes
`auth.unauthenticated`, `auth.forbidden`, `request.validation`, `request.bad_id`, `request.bad_cursor`.

**Graph reasons** (`GraphProblem.message_key = "graph.<reason>"`; text in the kernel catalogue, P4S-22):

| key | en | es |
|---|---|---|
| `graph.duplicate_node_id` | Two steps have the same name. | Dos pasos tienen el mismo nombre. |
| `graph.unknown_node_kind` | This step's kind is not installed. | El tipo de este paso no está instalado. |
| `graph.settings_invalid` | This step's settings are not complete or not valid. | La configuración de este paso no está completa o no es válida. |
| `graph.no_entry_trigger` | The workflow needs a trigger to start it. | El flujo de trabajo necesita un disparador que lo inicie. |
| `graph.trigger_has_input` | A trigger cannot receive a connection. | Un disparador no puede recibir una conexión. |
| `graph.port_not_found` | This connection points to a step or port that does not exist. | Esta conexión apunta a un paso o puerto que no existe. |
| `graph.cycle_outside_loop` | Steps can only repeat inside a loop. | Los pasos solo pueden repetirse dentro de un bucle. |
| `graph.respond_paths_conflict` | Two "respond to webhook" steps are on the same path. | Hay dos pasos "responder al webhook" en el mismo camino. |
| `graph.deadline_outcome_not_allowed` | When the deadline passes, a request can only be rejected or fail the run. | Al vencer el plazo, una solicitud solo puede rechazarse o hacer fallar la ejecución. |
| `graph.expression_invalid` | An expression in this step has a problem. | Una expresión de este paso tiene un problema. |
| `graph.agent_task_missing` | An agent step needs its message: map it into "task" on the connection that leads to it. For an agent with input fields, map one field named "input" to a map of them instead, for example input = {"title": item.title, "summary": item.summary}. | Un paso de agente necesita su mensaje: asígnalo a "task" en la conexión que llega a él. Para un agente con campos de entrada, asigna en su lugar un solo campo llamado "input" a un mapa con ellos, por ejemplo input = {"title": item.title, "summary": item.summary}. |
| `graph.node_unreachable` | This step is not connected to a trigger, so it never runs. Connect it to the step before it. | Este paso no está conectado a un disparador, así que nunca se ejecuta. Conéctalo al paso anterior. |

## 6. The fake

`FakeWorkflows`: in-memory drafts and immutable versions; the real kernel lock rule, `graph.validate`,
`CATALOGUE_V1` and test evaluator; publish runs the real checks of section 3 in their order against
`FakeTools`, `FakeAgents` and `FakeTriggers`; `fail_next(operation, code)` for any code above or
`auth.forbidden`; `set_template_edited(workflow_id)`; and (amended 2026-11-27, OpenAgenticFramework#597) draft writes on a published workflow, publish of a published workflow as `max + 1`, and `rollback(workflow_id, version)`, as section 3 *Changing a published workflow* says. The **expression library has no fake**: the fake and
every test use the real library, held to the golden set (ADR 0003 point 8).

## 7. Contract tests

`M08WorkflowsSuite` in `oaf_kernel.testing.m08_workflows`, run against the fake (Task 0a) and the real
module (Tasks 1, 1b, 1c, 7b, 7c). Each name asserts what it says; where the assertion is not obvious it
is given.

- `test_publish_creates_new_immutable_version` — two publishes give versions 1 and 2; version 1's frozen graph is unchanged.
- ~~`test_published_workflow_is_read_only`~~ (**withdrawn 2026-11-27, OpenAgenticFramework#597**) — replaced by:
- `test_draft_write_while_published_leaves_the_live_version_serving` — after `updateWorkflowDraft` on a published workflow that removes a trigger node and changes another's settings, a trigger firing of either node starts version N, `getWorkflowVersion` of N is unchanged, and M11's triggers still pin N with their URLs and secrets.
- `test_publish_while_published_makes_the_next_version_and_moves_triggers` — `max + 1` is current and its trigger nodes keep their node ids, URLs and secrets; an in-flight run stays on N.
- `test_rollback_makes_an_earlier_version_live` — and the draft is unchanged; a run credential is refused.
- `test_rollback_refused_on_a_stopped_workflow_or_a_missing_version` — and a roll back to the current version re-sends the move.
- `test_overlapping_publishes_end_with_triggers_on_the_newest_version`
- `test_first_published_at_survives_stop` — and `unpublished_changes` follows the draft's hash against the live version's.
- `test_stop_turns_off_triggers_and_keeps_versions`
- `test_copy_leaves_original_untouched`
- `test_publish_pins_agents_subworkflows_error_workflow_tools_and_node_kinds` — every agent, sub-workflow, error workflow, tool and node kind is named by version in the frozen graph.
- `test_publish_records_expression_language_version` (needs the library)
- `test_publish_refuses_duplicate_respond_node_on_same_path` — a second respond node reachable from the first is `workflow.duplicate_respond_node`.
- `test_respond_nodes_on_exclusive_branches_allowed`, `test_respond_node_reachable_from_another_refused`
- `test_graph_refuses_cycle_outside_loop_body`, `test_graph_refuses_approval_deadline_outcome_approve`, `test_catalogue_has_every_6_8_node_kind` (exactly the 30 slugs, each version 1)
- `test_publish_refuses_approval_deadline_outcome_approve`, `test_publish_refuses_expression_that_no_longer_checks`
- `test_publish_refused_when_publisher_cannot_use_connection`
- `test_publish_refused_for_enters_box_connection_on_runner_labels`
- `test_publish_blocked_by_failing_test`, `test_publish_override_is_audited`
- `test_failed_publish_writes_nothing` — after any refused check: no version, no reference, no M11 call, and the approved action is still unused.
- `test_assistant_publish_retry_after_refused_check_uses_same_approval` — a publish refused at a graph or test check, fixed, and retried with the same `approved_action_id` publishes.
- `test_delete_refused_while_referenced`
- `test_newer_agent_version_is_offered_not_applied`
- `test_published_workflow_stays_on_old_node_kind_version_after_catalogue_gains_v2`
- `test_edit_needs_lock_and_matching_revision` — another user is `workflow.locked`; a stale `If-Match` is `workflow.stale_draft` (412).
- `test_draft_save_with_graph_problem_is_kept_with_warnings`, `test_assistant_and_its_user_are_one_lock_holder`
- `test_conditional_get_returns_304_when_unchanged` (real only)
- `test_pinned_sample_from_summary_only_run_is_refused` — `workflow.run_data_not_kept`.
- `test_sample_to_test_in_one_call`, `test_large_sample_stored_as_file`
- `test_preview_takes_reference_not_data` — a body with item data is `request.validation`.
- `test_preview_refuses_run_caller_cannot_see` — another tenant's run and an unknown run get the same 404 body.
- `test_preview_uses_same_library_and_bounds_as_m09`, `test_preview_rate_limited_per_user`, `test_preview_result_capped`, `test_check_reports_field_missing_against_sample_shape` (position `{start: 3, end: 13}` for `{{ item.email }}`)
- `test_expression_golden_set_passes`, `test_missing_field_is_error_not_null`, `test_text_holes_render_every_json_type`, `test_mixed_int_double_arithmetic`, `test_expression_bounds_are_node_errors` (each needs the library)
- `test_code_node_source_is_stored_not_run`
- `test_replace_template_owned_conflicts_after_buyer_edit` (phase 5)
- `test_export_for_tenant_contains_no_secret` (real only)
- `test_upgrade_check_reports_missing_node_kind_or_tool`, `test_upgrade_check_runs_every_workflows_tests_and_lists_failures`
- `test_publish_and_stop_toggle_triggers_through_m11`, `test_trigger_nodes_keep_node_ids_across_republish`
- `test_test_run_resumes_on_its_snapshot_after_draft_changes`, `test_test_result_written_by_event_job_only`, `test_assertion_on_named_node_output`, `test_unreferenced_test_snapshot_removed_after_retention` (P4S-13)
- `test_quick_agent_run_names_workflow_version_and_node`
- `test_quick_agent_run_reads_its_own_version_and_pinned_engine` (P4S-39) — a quick-agent child run's `RunScope.version_ref` is its parent workflow version; under its credential `get_frozen` of that version returns the frozen graph, whose `quick_agent_engines` names the `minimal` version publish pinned for that node, and `validate_settings` on that descriptor admits the node's settings.
- `test_quick_agent_run_refused_other_versions` (P4S-39) — under the same credential, `get_frozen` of another version of the same workflow, of another workflow's version, of a sub-workflow or error-workflow version the parent version pins, and of a version that does not exist all answer `workflow.version_not_found` with the same body; a test run's quick-agent child reads its snapshot with `get_test_snapshot` and another snapshot id answers `workflow.snapshot_not_found`.
- `test_publish_reuses_the_tested_quick_agent_engine` (P4S-39) — a test snapshot pins minimal engine N, engine N+1 is then registered, and publishing the same draft revision pins N; publishing after a draft change pins N+1.
- `test_publish_refuses_private_or_internal_allowed_host`
- `test_assistant_run_credential_admitted_only_for_allowed_operations` (real only), `test_assistant_publish_without_approved_action_is_refused`, `test_publish_refused_when_draft_changed_after_approval` (R26)
- `test_job_credential_admitted_only_on_listed_tables` (real only), `test_every_change_is_audited` (real only)
- Starting and stopping a live version's triggers (amended 2026-11-28, OpenAgenticFramework#657); held by the kernel's fake tests and each module's own tests, not by the shared suite, whose harnesses cannot drive M11: `test_a_person_stops_and_starts_a_published_workflows_triggers`, `test_the_assistant_stops_triggers_only_with_an_approval_of_exactly_that`, `test_a_triggers_approval_is_bound_to_the_published_version_it_was_given_at`, `test_a_triggers_card_that_names_no_published_version_is_refused`, `test_an_assistant_without_the_operation_cannot_touch_triggers`, `test_a_publish_between_the_check_and_the_write_is_refused_and_keeps_its_triggers`, `test_a_triggers_card_shows_the_published_version_and_is_refused_unbound`, `test_m11s_reads_are_admitted_as_the_trigger_operation_they_serve`
- The workflow list's trio (amended 2026-12-22, OpenAgenticFramework#193); held by oaf-api's own tests, not by the shared suite: `test_trio_rule_names_every_catalogue_kind`, `test_trio_order_rules`, `test_published_workflow_lists_its_published_versions_trio`
- `test_workflow_errors_have_en_and_es` — every section 5 code and graph reason has both texts, identical to this contract's.

## 8. Phase

| Phase | Delivers |
|---|---|
| 0 | The draft. |
| 4 | This contract, everything above except `WorkflowTemplates`: canvas editor, the 30 node kinds, mappings and the expression library, tests, pinned samples, versions, edit lock, the outline view. Exit checks with M09: the webhook → agent → branch → approval → output workflow runs end to end; a non-technical tester builds one (with M15). |
| 5 | `WorkflowTemplates` for M14; M12's signed subscriptions give `output.webhook` and `output.message` a version 2 (P4S-12). |

## Handed to other contracts

- **Interpreting a run** — which step runs next, routing items, applying mappings, branches, merge, loops, skipping nodes with no input, retries and back-off, on-error choices, error edges, running the error workflow, waiting without a box, deadlines on approval and form nodes and what happens when they pass, the 10 MB by-reference rule and its tenant setting, agent-node output items `{answer, data, files, run}`, the step executor and the one workflow box image: **M09** (6.8 "M9 is the interpreter"). M08 stores the settings; M09 executes them.
- **The run view** (node states and colours, timeline, past runs read-only): M09's screens on the shared canvas component (ADR 0008 point 1).
- **Trigger endpoints** (webhook URLs, schedules, watchers, inbound email): M11. M08 stores the trigger nodes' settings and offers `trigger_nodes`, which M11 reads inside `set_triggers_enabled_for` at publish to create, retarget or disable the triggers.
- **The canvas component itself** (React Flow, theming, accessibility, outline view's keyboard check): M16 hosts the shared component; node and panel content are M08's (ADR 0008 Consequences).

## Open questions

All closed at phase 4 start (2026-11-18, glue#81); each names its ruling in [`../rulings.md`](../rulings.md) *Phase 4 start*.

1. ~~**Expression implementation**~~ **Ruled (P4S-8), measured 2026-11-18** ([RESULTS.md](https://github.com/OpenAgenticFramework/oaf-kernel/blob/main/measurements/cel_candidates/RESULTS.md), oaf-kernel#34): `cel-expr-python==0.1.4`, the first candidate in the order `cel-python`, `common-expression-language`, `cel-expr-python` to pass every check. Rulings that bind the library: a comprehension macro (`all`, `exists`, `exists_one`, `map`, `filter`) whose range is a map is refused with `expression.invalid` (at parse or check where the type is known, otherwise when the range is evaluated), so a result never depends on map order across retries; over lists it is allowed. `default(x, d)` is not in the language, since no macro can be registered: the mapping panel writes `item.?x.orValue(d)`. A chain of more than about 33 binary operators is refused at parse as `expression.limit_exceeded` (`max_depth`). ADR 0003's status quotes the measurement.
2. ~~**Wall-clock bound**~~ **Ruled (P4S-8), measured 2026-11-18:** the cost limit alone did not bound time, so evaluation runs in a killable worker process (ADR 0003 fallback), SIGKILL at `max_wall_ms` (100 ms); the clock counts evaluation, not loading the item into the worker.
3. ~~**"Set fields" and "map/transform"**~~ **Ruled (P4S-7):** separate node kinds, `data.set` and `data.map`, whose settings are mappings, resolved by M09 and applied by the executor.
5. ~~**Where the 10 MB tenant setting lives**~~ **Ruled (P4S-17):** M09's `run_settings.item_reference_threshold_mb` (default 10, installation maximum 100), an additive field on `getRunSettings` / `updateRunSettings`.
6. ~~**Run-token scope for sub-workflows**~~ **Ruled (P4S-9):** M01's `pinned_child` run scope covers `current_published` and `get_frozen` of the pinned sub-workflow and error-workflow versions (`workflow.read` declares `run_scope = "pinned_child"`); phase 4 Task 3b's tests confirm it under a run credential.

**Resolved in the cross-check (2026-10-29):** who turns trigger nodes on (was OQ 4) — M08 calls
`M11.set_triggers_enabled_for` at publish and stop, as M11's contract defines.

**Resolved in fix round 1 (2026-10-29):** the `trigger_nodes` edge (M11 reads it inside
`set_triggers_enabled_for`); test runs of a draft (immutable test snapshot); quick agents' run reference
(`DefinitionRef(kind="quick_agent", …, node_id)`); the assistant's credential (R20) and its confirmation
gate; the event consumer's credential (one job per event); `job` tables listed.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A77 (M9's `enqueue_event_job`, the `run.*` consumer; R38).
- **C:** C5 (tables admitting `job`), C17 (`run (on-behalf-of)`, R20), C41 (allowed hosts checked at
  publish), C45 (confirmation gate), C46 (the undo table, R19), C48 (the event-consumer rule); fix round 2:
  C53 (M9's own event definers), C54 (`approval_view`, the approval bound to the revision, R26), C64
  (undo under the on-behalf-of scope, R32). Phase 4 start (glue#81): C92 (the node-kind catalogue), C93 (expression bounds and
  preview limits), C98 (approval recipients, `max_run_time_s`, draft warnings).

## Amendments (2026-11-20, glue#372)

1. **`workflow.run`** (section 3 *Actions declared for M1*; P4S-40): `job_ok`, `admin`, not shareable,
   checked only by M9's `start_run` under a `job` bound to an alert rule, on the workflow that rule
   targets (M09 *Amendments (2026-11-20, glue#372)*). The version started is the one `current_published`
   answers. M13's delivery of an alert whose channel is a workflow (oaf-api#64) is the one caller.
2. **`get_frozen` admits `job` through its binding** (section 2 table): a trigger firing's for the version
   its trigger pins, which oaf-kernel#219 built and this table did not yet say, and an `alert_rule`'s for
   the version `current_published` answers now for its workflow. The `workflows` and `workflow_versions`
   wall (section 1) admits the `alert_rule` job for those two reads only.

## Amendments (2026-11-26, glue#411)

1. **A quick-agent run's `version_ref` is prefixed `workflow:`** (section 3, *A quick-agent run reads
   its own version, and only it*; P4S-39): `workflow:<workflow id>:<version>`, and
   `workflow:<workflow id>:<snapshot id>` for a quick-agent child of a test run. The parenthesis there
   had dropped the prefix, which is the parent workflow's kind, not the run's own `quick_agent`.
   The implementations already write it (oaf-api M08 `_runs_this_version` and `get_test_snapshot`,
   the oaf-kernel fake, oaf-orchestrator `workflow_children.py`); M01 does not spell the string. A
   correction of the text only: no operation, scope or code changes.

<!-- {% endraw %} -->

## Amendments (2026-11-26, oaf-api#602)

M8's lock has M6's shape, and the same defect: a lease that nothing renews while a person approves.
M06 *Amendments (2026-11-26, oaf-api#602)* items 1 and 3 apply here, with `workflow.*` codes and
no audit entry for the take (M08 audits no lock acquire, `acquireWorkflowLock` included):

1. `updateWorkflowDraft` and the confirmed `publishWorkflow` from `run (on-behalf-of)` **take** a free,
   lapsed or own lock for the on-behalf-of user in the transaction that writes, and only another user's
   live lock refuses them (`workflow.locked`). The publish's first check writes nothing. Neither
   answers `workflow.lock_not_held` after an approval wait longer than the lease.
2. Section 7 gains `test_a_workflow_edit_after_an_approval_wait_still_succeeds` and
   `test_another_person_editing_a_workflow_blocks_the_assistant`.

## Amendments (2026-11-27, OpenAgenticFramework#534)

The assistant built webhook → `agent.published` → respond with the edge mapping
`{"question": "item.body.question"}`. An agent node's message is the mapped `task` (section 2's
node-kind table), so the child ran with an empty message, and nothing on save said so.

1. **Graph rule 11, `agent_task_missing`** (code `workflow.graph_invalid`; `node_id` the agent node,
   `edge_index` the edge): an edge into an agent node whose mapping has no `task` field, or an unmapped
   edge from a `trigger.schedule` or `trigger.email` node, whose items have a fixed shape with no
   `task`. An unmapped edge from any other node is not flagged, so a working workflow is never
   refused at publish: a webhook's item is the object its caller posted, which may carry `task`;
   a manual, api or workflow trigger carries the caller's input, a watcher the watched source's
   items, and an earlier step may have built `task` itself. Those are left to the run-time check. Like every
   rule it is a warning on a draft save and refuses a publish. `GraphReason` and `GRAPH_REASONS` gain
   it last, so the check order of the first ten is unchanged.
2. At run time the interpreter's own check (M09 *Amendments (2026-11-27, OpenAgenticFramework#534)*)
   covers what this static rule cannot see: a `task` that renders empty for the item.
3. The section 7 suite's graphs that run a webhook into an agent node, published or quick, map `task`.

## Amendments (2026-11-27, OpenAgenticFramework#562)

The assistant's confirmed `publishWorkflow` commits its version, then calls
`M11.set_triggers_enabled_for` under the forwarded `run (on-behalf-of)` credential (section 3 step
12). M1 admits that credential only while it serves one of the run's `allowed_operations`, and the
operation set in `oaf-api` does not cross into `oaf-triggers`. So M11's own `workflow.publish` check,
then its `current_published` and `trigger_nodes` reads back into this module, were all refused:
the publish answered `auth.forbidden` (later `trigger.target_not_published`) with
`triggers_inactive`, and **every workflow the assistant published had no trigger at all**
(measured on a kept install, 27 Nov 2026: published v1, zero rows in `m11_triggers.triggers`).

1. **`CurrentPublishedRequest` and `TriggerNodesRequest` gain `operation_id: str | None`**, optional
   and additive within this major (ADR 0021 point 8), like `AuthorizeRequest.operation_id`
   (oaf-kernel#212) and `ApprovalViewRequest.operation_id` (oaf-kernel#228). A caller on an earlier
   kernel sends none and is decided exactly as before.
2. **Only `publishWorkflow` is accepted there**, and it changes which check is made, never who
   passes it: when `operation_id` is `publishWorkflow`, the handler checks **`workflow.publish` on
   the workflow named** (the action `publishWorkflow` checks) inside
   `serving_operation("publishWorkflow")`, instead of `workflow.read`. A caller allowed to publish
   a workflow may read its live version reference and that version's trigger nodes; `workflow.publish`
   needs `builder`, `workflow.read` `viewer`, so for a person nothing widens. For the assistant's run M1
   still requires `publishWorkflow` in the run's recorded `allowed_operations` and the user's own
   standing now (R12); no run scope, secondary read or `OperationReads` row is added. Any other
   non-null value is refused `auth.forbidden` before the read. **The claim checks itself against
   the live version:** under `publishWorkflow`, `trigger_nodes` answers only for the workflow's
   current published version (`state = published` and `ref.version = current_version`), and any
   other version is `workflow.version_not_found`; `current_published` answers only the live version
   by definition. So a caller that names the operation outside a real publish reads nothing beyond
   the live version's reference and trigger nodes of a workflow its user may publish now.
   A `job` credential naming the operation is refused (`workflow.publish` is not `job_ok`); the
   trigger-firing and alert-rule paths of `current_published` and `trigger_nodes` are unchanged.
3. **M11 sends it only on a publish's follow** (`set_triggers_enabled_for(enabled=True)` for a
   workflow target): on its M1 check (`AuthorizeRequest.operation_id`), on `current_published` and
   on `trigger_nodes`. A stop or delete sends none. M11 keeps its own binding to the live version:
   `require_published` under the workflow's lifecycle lock still refuses a version that is not the
   live one, so a follow can only arm the version that was just published.
4. **Why not M11's own service credential.** Every M08 internal read is decided for a tenant
   credential (`KINDS`; ADR 0014, M11 rule 3: no worker passes a tenant id or borrows a user's
   credential), and a publish by a person already arms under that person's `session`. A service path
   would be a new credential kind or definer, which is larger than naming the operation, and would
   decide the arm without the publisher's standing at all.
5. The kernel's confirmation-read suite gains
   `test_a_publish_follow_reads_the_live_version_as_the_publish` and
   `test_a_follow_read_refused_without_the_publish_or_on_another_workflow` (no operation, another
   operation, another user's workflow, a version that is not the live one).

The agent side has the same gap (`M06.current_published` from M11's agent follow, and M06's
`_follow_triggers` logs the refusal instead of answering it); it is tracked separately and not
changed here.

## Amendments (2026-11-27, OpenAgenticFramework#597)

Owner decision (the maintainer, 2026-11-27): change a published workflow without taking it offline, as M06
*Amendments (2026-11-27, OpenAgenticFramework#597)* does for agents.

1. **The draft is always writable**; `workflow.published_read_only` is answered by no operation (kept in
   section 5). Withdraws `test_published_workflow_is_read_only`.
2. **`publishWorkflow` on a published workflow** makes version `max + 1` live; step 12 moves the trigger
   nodes; no M11 change.
3. **`rollbackWorkflow`** (`workflow.publish`, session and api_key), audited
   `workflows.workflow.rolled_back`, event `workflows.version.rolled_back`; the draft is untouched.
4. **`Workflow.first_published_at`**, **`Workflow.unpublished_changes`**, `workflow_versions.content_hash`.
5. **Review round 1** as M06's item 6.
6. **Section 7**: six names. **Rollout** as M06's.

**Risk classification and the publish diff (amended 2026-11-27, OpenAgenticFramework#597, owner decision).**
`classify_change` (section 2) applies M09's `CHANGE_RISK` to a proposed assistant draft edit and keeps no
copy of it; it answers the changed elements, whether each is outside the allowlist, and whether the workflow
has ever been published. **It is also enforced here, at the write** (M09 *Changing a target that
has been published*): an assistant draft write to a workflow that has ever been published, whose change
classified in the write's own transaction is outside the allowlist, is admitted only with the ledger key
(`Idempotency-Key`) of a gate entry of the same run approved by a person or by the workspace setting
(`M09.get_operation` under the run's credential, then its `tool_approval`), bound to this write as M09
says (same target, the classified revision equal to `If-Match`, every changed element set to the same
value the card showed, entry not completed; or the entry's `waived_by: setting` record); otherwise `workflow.change_needs_approval` (409),
nothing written. The `change_diff` this module renders for a publish `assistant_change` is the
draft against the **last published version** -- the live one, or for a stopped target the version that was live
when it stopped (`last_live_version`, which a stop keeps
and a roll back or publish moves; with roll back it is not always the highest number) -- and against nothing only for a target never
published, so a person republishing a stopped target sees what changed since it last ran, the elements outside the
allowlist marked.

## Amendments (2026-11-27, OpenAgenticFramework#598)

M05 *Amendments (2026-11-27, OpenAgenticFramework#598)* part B makes imported API tools runnable, and
M15 lets the assistant put them in a workflow (`workflows.add_node`) as in an agent. A workflow's
`tool.call` nodes run in the workflow box with the frozen version's `allowed_hosts` (M10, P4S-35), so
publish needs the same three rules as an agent's (M06 *Amendments (2026-11-27,
OpenAgenticFramework#598)* rules 1 to 5), applied to the tools the graph's `tool.call` nodes pin:

1. **A catalogue tool with no connection**: publish adds its `http_call.server_host` to the frozen
   version's `catalogue_hosts` (M06 rule 1: bound by M10 like an allowed host, and handed by the
   box library only to the imported tools of that host, never to the web tools); the draft's settings
   are not written.
2. **A catalogue entry the workspace turned off**: publish refuses a graph that pins any of its tools
   (`workflow.catalogue_entry_disabled`, read from M05 at publish). A published version keeps its
   pins and frozen hosts (P3S-8).
3. **A document-import tool with no connection**: its `server_host` must be in
   `settings.allowed_hosts`, or publish refuses with `workflow.tool_host_not_allowed` naming the host.
4. **An imported tool with a connection** binds that connection as any tool node does and needs no
   allowed host. Test runs freeze the same hosts as publish would.
5. These checks join publish's check 9 (allowed hosts), in that order after it, so the existing
   check order is otherwise unchanged. **Section 7** gains
   `test_publish_records_a_public_catalogue_tool_nodes_host_in_catalogue_hosts`,
   `test_publish_refuses_a_tool_node_of_a_catalogue_entry_turned_off` and
   `test_publish_refuses_a_document_import_tool_node_whose_host_is_not_allowed`.

## Amendments (2026-11-28, OpenAgenticFramework#612)

The tester's RSS-triggered workflow was tested with an empty `{}` item every time: the first test
failed `expression.field_missing` (no `title`), the assistant made the fields optional, the next
test "passed" with nothing translated. **A test run of a trigger-driven workflow now uses a real
sample from its trigger, and fails clearly when none can be had.**

1. **`startWorkflowTestRun`** takes `{input?, input_source?: "given" | "trigger", approved_action_id?}`.
   `input_source` defaults to `given` when `input` is present and `trigger` when it is absent; `input`
   with `input_source = "trigger"` is `request.validation`. `given` is today's behaviour, including an
   explicit `{}` (a person who chooses an empty sample gets one). With `trigger`, M08 builds the input
   from the **entry node** the test run starts at (M09 section 9 *Entry node*), before the snapshot is
   frozen or anything is started:

   | Entry node | The input |
   |---|---|
   | `trigger.watcher`, source `rss` or `http_poll` | `M11.sample_watcher(ctx, <the node's settings>)`: the newest item, exactly as a poll would hand that item's run |
   | `trigger.schedule` | `{slot}` for the current minute in the node's time zone, as the schedule loop gives a slot (a schedule-driven workflow's own fetch nodes fetch during the test) |
   | `trigger.webhook` | the input of the latest run started by this workflow's trigger for that node (M9 `listRuns?trigger_id=`, then the run's kept input); none kept is `workflow.test_input_required` |
   | `trigger.manual`, `trigger.api` | `{}` when the node's `input_schema` (if any) requires no field, after its defaults; else `workflow.test_input_required` |
   | `trigger.email`, connector `trigger.watcher`, `trigger.workflow` | `workflow.test_input_required` (details `{node_id, kind}`) |

   M11's `trigger.sample_failed`, `trigger.sample_empty` and `trigger.sample_unavailable` are answered as
   **`workflow.trigger_sample_failed`** (502; details `{node_id, reason}`, `reason` M11's code, or its
   `details.reason` for `trigger.sample_failed`). The UI and the assistant say "Could not fetch a sample
   from the trigger: <reason>". Nothing is frozen, started or spent (an approval is still unused).

2. **The answer says which sample was used**: 202 `{run_id, test_snapshot_id, sample}`,
   `sample = {source: "given" | "trigger", node_id, kind, item_key?, title?, fetched_at?}`. The run's
   input is the item itself, so the run shows it (the tester's run shows the newest post's title).

3. **The assistant's approval binds the source** (oaf-kernel#204's digest). For `given`,
   `request_digest` is unchanged (`{"input": <input>}`). For `trigger` it is the digest of
   `{"input_source": "trigger"}`: the person approves "a test with the newest item from the trigger,
   fetched when the test starts", and the card says so; the two shapes never collide, because a given
   input always has the key `input`. No approval made before this amendment changes meaning.

4. **Errors** (section 5) gain `workflow.trigger_sample_failed` (502, "Could not fetch a sample from
   the trigger." / "No se pudo obtener una muestra del disparador.") and `workflow.test_input_required`
   (422, "This test needs an input: give a sample." / "Esta prueba necesita una entrada: proporciona
   una muestra.").

5. **The fake** answers `trigger` from M11's fake (`feed_url`) and records the sample on the answer.
   **Section 7** gains `test_test_run_of_a_feed_workflow_uses_the_newest_item`,
   `test_test_run_sample_fetch_failure_is_trigger_sample_failed_and_starts_nothing`,
   `test_test_run_with_an_explicit_empty_input_still_runs_it`,
   `test_test_run_of_a_webhook_workflow_uses_the_last_received_payload`,
   `test_test_run_trigger_source_digest_binds_the_source_not_an_input`, and
   `test_test_run_answer_names_the_sample`.

6. **The assistant** (M15 *Amendments (2026-11-28, OpenAgenticFramework#612)*): `workflows.request_test_run`
   takes `input` as optional and sends `input_source: "trigger"` when it is omitted; its prompt says to
   test a trigger-driven workflow with the trigger's sample, never to make fields optional so an empty
   item passes, and on `workflow.trigger_sample_failed` to tell the person the reason (a host to allow,
   a feed that does not answer) or ask them for a sample.

## Amendments (2026-11-28, OpenAgenticFramework#628)

On the tester's install the assistant built the Hacker News classifier digest, every test run failed,
and the workflow was published anyway. Three causes, measured there: the mappings were guessed
(`item.title` on a watcher, whose item is `{item, watcher}`), because no node kind says what it
outputs; the expression check found nothing, because with no sample it only parses; and publish
refused nothing, because a workflow with no saved tests passes step 10 whatever its test runs did. A
fourth fault came from the same conversation (OpenAgenticFramework#627 point 4): after an approval the
assistant called `createWorkflow` again and left a second workflow. **Product owner, 2026-11-28: a
request like that one works at its first test run.**

1. **Node kinds declare their output shape.** `NodeKind` (section 3; the kernel's
   `oaf_kernel.workflows.node_kinds.NodeKind`) gains
   `output_shape: dict | None` and `output_shape_variants: list[{when: {<setting>: <value>}, shape}]`,
   in the shape form of `check` (section 2, *Expression models*). The first variant whose `when`
   matches the node's settings wins (a dotted setting path, compared for equality), else
   `output_shape`; `null` means the kind does not know (its output depends on what it reads or is
   given). An object with `properties` is **closed**: a field outside it is `expression.field_missing`.
   An object without `properties` is **open**: anything under it is accepted, as `check` already
   treats it. Every output port carries the same shape (the `error` port excepted, which keeps M09's
   error item).

   | Kind | Declared item shape |
   |---|---|
   | `trigger.watcher`, `source` `rss` | `{item: {guid, title, link, summary, published}, watcher: {source, item_key}}`; each `item` field `string` or `null`, both `watcher` fields `string`. In an expression: `item.item.title`, `item.watcher.item_key` |
   | `trigger.watcher`, `source` `http_poll` or a connector | `{item: <open object>, watcher: {source, item_key}}` |
   | `trigger.schedule` | `{slot}` (`string`, RFC 3339) |
   | `trigger.email` | M11's `InboundEmailRunInput`, from the kernel model |
   | `agent.published`, `agent.quick` | `{answer, data, files, run}`: `answer` `string` or `null`, `data` open, `files` an array of `FileRef` (amended 2026-12-16, OpenAgenticFramework#37), `run` `string`; with `keep_source` on, also `source`, open (amended 2026-12-23, oaf-orchestrator#9) |
   | `logic.subworkflow`, `awaited = false` | `{run}` |
   | every other kind | `null` in this version (follow-up: `trigger.manual`/`api`/`workflow` from `input_schema`, `data.map` from its mapping's keys) |

   A declared shape changes no run and no graph's meaning, so it is added to **version 1** of each
   kind, not as a new kind version (the catalogue's rename rule is about meaning). The seeded
   `node_kinds` rows gain the two columns. `listNodeKinds` returns them, and the assistant's
   `workflows.list_node_kinds` passes them through (M15 *Amendments (2026-11-28,
   OpenAgenticFramework#628)*). **The producer pins its own shape**: oaf-triggers tests that an `rss`
   watcher's `run_input` conforms to the kernel's declared variant, so the two cannot drift apart
   silently.

2. **The expression check uses a sample, and names what is there.**
   1. **`expression.field_missing` from `check` lists the fields that exist** where the path
      stopped: `params = {field, available}`, `available` the sorted field names at that level, at
      most 50 (`available_truncated: true` beyond). The run-time error already says it
      (oaf-orchestrator#169: `field "id" not found in item 0; item has: item, watcher`); the check now
      says the same before anything runs.
   2. **`checkExpression` takes a supplied sample**: a fourth source `{sample_items}`, a list of 1 to
      20 JSON objects, at most 64 KiB serialised (else `request.validation`). M8 builds the shape with
      `scope_shape_from_items` and checks against it. Nothing is evaluated and no tenant row is read,
      so it is source-free exactly as `scope_shape` is (M01 `OperationReads.bound_to`: targetless
      `workflow.read`, admitted to the assistant as `listNodeKinds` is). `previewExpression` still
      accepts **no** item data: it evaluates, and evaluates only kept items (ADR 0003 point 10).
   3. **`checkExpression` takes a node of a draft**: a fifth source `{workflow_id, node_id}`, checked
      against that node's draft scope shape (point 2.4); `workflow.not_found`, `request.validation`
      for a node not in the draft. It reads the draft, so it is bound to the workflow as `getWorkflow`
      is (`run_workflows` for the assistant). A node with no shape answers parse problems only, and
      `type: null`.
   4. **Draft scope shapes** (what `graph.validate`'s `scope_shapes` reads, in `createWorkflow` and
      `updateWorkflowDraft` problems, the test freeze and publish step 3): for a node fed by exactly
      one node, the item shape is that node's newest pinned sample (today), else **its declared output
      shape** (point 1). A node fed by more than one node, or by a node with neither, keeps no shape
      and is only parsed. So `item.title` after an `rss` watcher is a draft problem the moment it is
      written, `expression.field_missing` with `available: ["item", "watcher"]`, and publish step 3
      refuses it as `workflow.graph_invalid`.

3. **The publish gate: the latest completed test of the draft being published must have passed.**
   1. **A record of test runs.** New table `workflow_test_runs` (`run_id`, `workflow_id`,
      `test_snapshot_id`, `tested_digest`, `started_by_operation` `startWorkflowTestRun` |
      `runWorkflowTests`, `outcome` `running` | `passed` | `failed` | `cancelled`, `started_at`,
      `finished_at`): a row is written when either operation starts a run, and finished by the
      `run.run.*` event job M8 already runs (section 4): `run.run.succeeded` is `passed` (for
      `runWorkflowTests`, only when that run's test result passed), `run.run.failed` and
      `run.run.timed_out` are `failed`, `run.run.cancelled` is `cancelled`. Section 1's list of tables
      whose pinned policy admits the `job` credential gains it (`UPDATE` of `outcome`, `finished_at`
      only). `tested_digest` is the sha256 of the canonical JSON of the draft's `graph` and `settings`
      as frozen into the snapshot; name and description are not in it, so renaming after a test needs
      no new test.
   2. **The rule is about the current draft only.** The draft's **latest completed test** is the
      newest row (by `finished_at`) whose `tested_digest` equals the draft's digest and whose
      `outcome` is `passed` or `failed`. A `running` or `cancelled` row is never it, and a test of
      another digest never decides anything. Publish needs it to exist and be `passed`. Otherwise
      **`workflow.test_not_passed`** (409; details `{reason, run_id?}`, `reason` either
      `last_test_failed`, naming that run, or `no_passing_test`, when the current draft has no
      completed test), unless `override_failing_tests.reason` is given. A test still running is not
      waited for and does not count: the person sees "no passing test" until it finishes.
   3. **Checked in the publish's own transaction.** Step 10 becomes **10a**, today's step 10 unchanged
      (saved tests pass; none passes), and **10b**, the rule above. 10b is run early as a check that
      writes nothing, and **again inside step 11's transaction, after the draft's row lock is taken**:
      the digest is computed from the locked draft (so the revision checked is the revision frozen),
      and **every** `workflow_test_runs` row of the workflow with that digest, `running` ones included,
      is read `FOR SHARE`, so the event job finishing any of them (its `UPDATE` of `outcome`) waits for
      the publish to commit. An edit committed in between changes the revision
      (`workflow.stale_draft`) or the digest (`no_passing_test`). A test of that digest that finishes in
      between is either committed before the read, and decides, or waits behind the publish and
      finishes after the version exists. A test started after the read tests a draft the version
      already froze, and cannot change what was decided. Nothing can slip past the
      check between the check and the freeze.
   4. **The override** (`override_failing_tests.reason`, 1 to 500 characters) covers 10a and 10b and
      is open to **every person with `workflow.publish`** on the workflow. It is audited on the
      publish's audit entry (`reason`, and which checks it overrode). The version records
      `tests_overridden = true` and the new `WorkflowVersion.override_reason`. The event
      `workflows.version.published` is unchanged (`tests_overridden`, with no person's text in it).
   5. **Only a caller acting under its own credential overrides**: a `session`, or an `api_key`,
      which a person issued and which carries `workflow.publish` itself (as today's step 10 override
      does: a release pipeline that publishes despite a test is a decision its key's issuer made).
      From any `run` credential, on-behalf-of included, and from a `delegation`,
      `override_failing_tests` is `request.validation` (details: the field). An approved card is not
      enough, because a card can be answered by the build waiver or the workspace setting (M15 *A
      first build*), so a model could otherwise publish a failing workflow with nobody asked. The
      assistant's publish card carries the override field (point 3.6). Submitting it is the person's
      own `publishWorkflow` under their session, never the run's approved action.
   6. **Where it is shown.** `Workflow` (section 3) gains `last_test: {run_id, outcome, finished_at} |
      null`, the latest completed test of the **current** draft as point 3.2 defines it, and
      `approval_view` carries the same field computed the same way. So the dialog, the card and the
      gate read one fact, and none of them reads a running test. The UI (M16) shows it on the
      workflow's publish dialog and on the assistant's publish card: **"Last test failed"** (the run
      linked) or **"No passing test"**, with the override field (a reason) for a person with
      `workflow.publish`.
   7. **Not gated:** `rollbackWorkflow` (the version was published once already), `stopWorkflow`, and
      M14's template paths, which do not call `publishWorkflow`. **A person's manual publish is gated
      too, and so is the next publish of a workflow published before this amendment**: it needs a
      passing test of its current draft, or an override reason (coordinator, 2026-11-28, on #633).

4. **A build conversation creates its own target once.** `workflows` gains `created_by_run` (the run
   id when the workflow was created under a `run` credential, else NULL, and not returned).
   `createWorkflow` under a `run` credential asks M15 in process for the run's build mode
   (`M15.build_mode`, M15 *Amendments (2026-11-28, OpenAgenticFramework#628)*). **Only when it is
   `build_workflow`**, whose own target kind is a workflow, it takes `pg_advisory_xact_lock` on the
   tenant and run, and refuses when a workflow whose `created_by_run` is that run still exists:
   **`workflow.build_target_exists`** (409; details `{workflow_id}`, the one it created). A deleted
   workflow, including one whose create was undone, frees the run to create again. A conversation is
   one run (M15 section 3, `Conversation.run_id`). So this is "one workflow per workflow-build
   conversation", decided in M8's own transaction, with no window between a create and its recorded
   change. M15's prompt continues the existing target on this code. **Not refused:** a build's
   helper agents (`createAgent` in any mode; M06 is unchanged, and a workflow build creates one per
   agent node), and a workflow created by a conversation whose target kind is not a workflow
   (coordinator, 2026-11-28, on #633).

5. **Errors** (section 5) gain `workflow.test_not_passed` (409, "This workflow's latest test did not
   pass, so it was not published. Test it, or give a reason to publish
   anyway." / "La última prueba de este flujo de trabajo no pasó, así que no se publicó. Pruébalo, o da un motivo para publicarlo de todos modos.") and
   `workflow.build_target_exists` (409, "This conversation already created a workflow. Keep building
   that one, or start a new conversation for another." / "Esta conversación ya creó un flujo de trabajo.
   Sigue construyendo ese, o empieza una conversación nueva para otro."). `publishWorkflow`'s error list
   gains `workflow.test_not_passed` after `workflow.tests_failed`; `createWorkflow`'s gains
   `workflow.build_target_exists`.

6. **The kernel** (to the coordinator): `NodeKind.output_shape` and `output_shape_variants`, the
   shapes of point 1 in `CATALOGUE_V1`, a resolver `output_shape_for(kind, node)`; `check`'s
   `available`; the two error codes in `ERROR_CODES`; `checkExpression`'s two new sources;
   `Workflow.last_test`, `ApprovalView.last_test`, `WorkflowVersion.override_reason`; the fake
   (`_scope_shapes` falls back to the declared shape; the fake records test-run outcomes and applies
   10b inside the publish transaction and point 4). **Section 7** gains
   `test_node_kind_declares_the_rss_watcher_output_shape`,
   `test_draft_problem_for_a_field_the_declared_upstream_shape_lacks_lists_available_fields`,
   `test_check_expression_against_supplied_sample_items_reads_no_tenant_row`,
   `test_check_expression_against_a_draft_node_uses_its_scope_shape`,
   `test_publish_refused_when_the_latest_test_run_failed`,
   `test_publish_refused_with_no_passing_test_of_the_current_digest`,
   `test_publish_after_a_passing_test_of_the_same_digest_is_not_refused`,
   `test_cancelled_test_runs_do_not_count_as_the_latest`,
   `test_publish_override_by_a_person_is_audited_and_recorded_on_the_version`,
   `test_publish_override_from_a_run_is_refused`,
   `test_publish_rechecks_the_gate_under_the_draft_row_lock`,
   `test_a_test_of_the_same_digest_finishing_during_publish_waits_for_its_commit`,
   `test_a_running_test_is_not_the_latest_completed_test`,
   `test_second_create_in_a_workflow_build_is_refused_and_helper_agents_are_not`,
   `test_second_create_in_a_workflow_build_is_build_target_exists_naming_the_first`, and
   `test_create_after_the_first_was_deleted_is_admitted`.

## Amendments (2026-11-28, OpenAgenticFramework#645)

M09 *Amendments (2026-11-28, OpenAgenticFramework#645)* lets an `agent.published` node's mapped item
carry `input`, an object that becomes the child's structured input when the agent declares input
fields (M06 `input_schema`, OpenAgenticFramework#593). Until now a workflow could not call such an
agent at all.

1. **The node-kind table** (section 2, *The node-kind catalogue*), `agent.published`: the incoming
   mapping builds `{task, fields?}` **or** `{input}`. `input` is an object of the agent's input
   fields (its `input_schema`'s properties), for example
   `input = {"title": item.item.title, "summary": item.item.summary}`; the start fills the schema's
   defaults and checks it. When `input` is mapped, `task` is not needed and is ignored. `agent.quick`
   is unchanged.
2. **Graph rule 11, `agent_task_missing`**: an edge into an `agent.published` node whose mapping has an
   `input` field is not missing its message. For `agent.quick` the rule is unchanged.
3. **Graph rule 12, `agent_input_missing`** (new, checked after rule 11; code `workflow.graph_invalid`;
   `node_id` the agent node, `edge_index` the edge). `validate` takes an optional
   `agent_input_fields: Mapping[str, bool]` (node id -> whether the agent the node names declares an
   `input_schema`). For a node marked `True`, an edge into it whose mapping has no `input` field, or
   that has no mapping, is a problem: its child would be refused at every run. A node absent from the
   map, or a call without it, is not checked. M8 passes it wherever it already reads the agents of
   `agent.published` nodes (publish step 5 and the test freeze); `createWorkflow` and
   `updateWorkflowDraft` may pass it from the same read and report it as a warning. Message
   (kernel catalogue):

   | key | en | es |
   |---|---|---|
   | `graph.agent_input_missing` | This agent has input fields: on the connection into it, map one field named "input" to a map of them, for example input = {"title": item.title, "summary": item.summary}, and no "task". | Este agente tiene campos de entrada: en la conexión que entra a él, asigna un solo campo llamado "input" a un mapa con ellos, por ejemplo input = {"title": item.title, "summary": item.summary}, y ningún "task". |

4. **The builder's tool docs** (M15 *Amendments (2026-11-28, OpenAgenticFramework#628)*) say the same:
   for an agent whose `input_schema` has properties, map `input` to an object of those properties,
   read from the agent; otherwise map `task`.
5. **The two graph texts name the form** (amended the same day, after the live test: the assistant
   tried mapping keys `input.title`, which the key pattern refuses, and gave up). `graph.agent_task_missing`
   and `graph.agent_input_missing` spell it out: one field named `input` on the connection into the
   agent step, whose CEL expression is a map literal of the agent's fields (section 5 table).

## Amendments (2026-11-28, OpenAgenticFramework#649)

On the tester's install the assistant published a workflow whose edges were hn/ars/verge →
`feeds_merge` → `classify`, and separately `build_digest` → `save_digest`, with no edge
`classify` → `build_digest`. The test run succeeded (it ended after `classify`), so step 10b's
latest test was `passed`, and the publish went through. The digest and its file never run.

1. **Graph rule 13, `node_unreachable`** (new, checked after rule 12; code `workflow.graph_invalid`;
   `node_id` the node). A node whose kind is known and not a trigger, which no path of edges from any
   trigger node reaches, is a problem: no run ever reaches it. Every edge between two existing nodes
   is a path, whatever its ports (an `error` edge and a `loop_back` edge included, and one rule 6
   reports, so a step whose only edge names a wrong port is not reported twice). Not checked when the
   graph has no trigger (rule 4 already says so), nor for a node of an unknown kind (rule 2 already
   names it). Like every rule it is a warning on a draft save and refuses the test freeze and publish
   step 3. `GraphReason` and `GRAPH_REASONS` gain it last. Message (kernel catalogue; section 5
   table):

   | key | en | es |
   |---|---|---|
   | `graph.node_unreachable` | This step is not connected to a trigger, so it never runs. Connect it to the step before it. | Este paso no está conectado a un disparador, así que nunca se ejecuta. Conéctalo al paso anterior. |

2. **A passing test reaches an output.** A test run of a workflow that has output steps, which
   succeeded, counts as `passed` only when at least one of them ran; otherwise it **passed, but
   produced no output**, and does not satisfy step 10b. A workflow with no output step at all (its
   effect a `tool.call`, say) is judged as before: rule 13 already refuses a step left unconnected.
   1. An **output step** is a node whose kind's group is `output` (`output.respond_webhook`,
      `output.webhook`, `output.write_file`, `output.artifact`, `output.message`, and any later
      `output.*` kind).
   2. `workflow_test_runs` (*Amendments (2026-11-28, OpenAgenticFramework#628)* point 3.1) gains
      `output_nodes text[]`: the ids of the frozen draft's output steps, written with the row when
      the test run starts. A row written before this amendment has `NULL` and is finished as before.
      `outcome` gains **`no_output`**.
   3. The `run.run.*` job that would finish a row `passed` first asks M9 `get_step_items` (the read
      M09 admits that job for an ended workflow test run, glue#507) for each of `output_nodes`, and
      the row is `passed` only when one of them **ran**: items answered (an empty list included), or
      `request.validation` with `reason = items_by_reference`. `run.step_not_found` is a step that did
      not run, and so is `run.data_not_kept` (a summary-only run keeps nothing to show it ran):
      nothing unavailable is ever a pass. Any other refusal or failure finishes nothing: the job
      fails and is retried, as when `get_run` fails, and the row stays `running` (which never
      satisfies step 10b) until it is read. An empty `output_nodes` (a workflow with no output
      step) is not asked, and the row is `passed`.
   4. **The latest completed test** (point 3.2 of that amendment) is the newest row of the digest whose
      `outcome` is `passed`, `failed` or `no_output`. Step 10b refuses a `no_output` one with
      `workflow.test_not_passed`, `details.reason = last_test_no_output` and its `run_id`;
      `TestNotPassedReason` gains it. The override (point 3.4) covers it as it covers the others.
   5. `Workflow.last_test` and `ApprovalView.last_test` report a `no_output` row as `outcome:
      "failed"`: it did not pass, and their readers on older kernels know only the two values. The
      reason a person or the assistant reads is the refusal's `last_test_no_output`.
   6. A row started before this amendment (`output_nodes` `NULL`) is finished as before. Such a row
      is of a run already under way at the upgrade; the next test of the draft is judged by this
      rule.
3. **The builder's prompt** (M15) gains one rule: after editing, check that every trigger connects,
   step by step, to an output step.
4. **The kernel** (to the coordinator): rule 13, its message in `en.json` and `es.json`, and the
   suite's text table; `TestNotPassedReason`'s new value; the fake's test-run record takes
   `no_output` (its `plant_test_run` seam can plant one), its `last_test` reports it as `failed`, and
   its step 10b refuses it as `last_test_no_output`. The fake does not judge which steps a run reached.
   **Section 7** gains `test_test_freeze_and_publish_refuse_an_unreachable_node` and
   `test_publish_refused_when_the_latest_test_produced_no_output`.

## Amendments (2026-11-28, OpenAgenticFramework#657)

A person asks the assistant to "start the watchers" of a published workflow (OpenAgenticFramework#656,
item 4). The assistant could publish, which arms the triggers, and nothing else. The kernel declared
the operations and the tool first (oaf-kernel#312, `d0593e9`); this amendment is the design they
implement, **with three corrections to it** (points 4, 5 and 6), which the kernel follows before any
service pins it.

1. **Two operations, `startWorkflowTriggers` and `stopWorkflowTriggers`.** Turn on or off every
   trigger of the workflow's **current published version**, without publishing or stopping the
   workflow. Two, not one with a flag: an approval is compared on its `operation_id`, so an approved
   stop can never be used to start. Action `workflow.publish`; kinds session, api_key and
   run (on-behalf-of). A start turns on **all** the version's triggers, one a person turned off by hand
   included, as a publish does; a trigger off for a suspension stays off (M11). The next publish
   or roll back turns them on again, as it always has. Neither is recorded for undo (as a publish is
   not): the reversal is the other operation, with its own card.
2. **Check order.** `workflow.publish` (a person without it but with `workflow.read` is
   `auth.forbidden`; without either `workflow.not_found`); a live version, else
   `workflow.not_published`; `version` in the request **is** that version, else
   `workflow.live_version_changed` with `details.version` the live one. **Every caller names the
   version**, a person included, so a change decided while v1 was live never lands on v2. Then, for
   `run`: `approved_action_id`, else `workflow.confirmation_required`.
3. **The approval binds the published version.** The assistant's approval is an `assistant_change`
   whose `confirms` is `{operation_id, target_kind: "workflow", target_id, revision, request_digest}`:
   `revision` the draft revision, as for every `assistant_change`, and `request_digest` =
   `body_digest({"version": <version>})`. The triggers that change are the live version's, and the
   draft revision alone does not name it. M09 compares a digest only when the approval carries one
   (oaf-kernel#204), so **M08 requires it**: before the consume it reads the action under the run
   (`getPendingAction`) and refuses one whose digest is absent or another version's with
   `pending_action.not_approved`, leaving it unused; it then consumes with the same digest
   and the draft's `content_hash` (M09 R14). Consumed once, **before** M11 is called: an approval spent
   on a call M11 then refuses is spent, and a new card is needed.
   **What the two bindings are for, and how long each must hold.** `revision` and `content_hash` are the
   draft's, as for every `assistant_change`, and are checked once, when the approval is used: a draft
   that moved since the person looked makes the card stale and a new one is asked. They are **not**
   held through M11's write, and a draft edit that lands between the two is not a race to refuse: the
   operation reads and changes nothing of the draft. Its whole effect is the triggers of the live
   **version**, which is frozen and which no draft edit can alter. That version is the binding that must
   hold through the write, and it does (point 4). Only a publish, roll back or stop moves it.
4. **M11 decides the version, at the write** (correction: in `d0593e9` M08's check and M11's write
   were two steps with a publish possible between them, and M11's stop rule **applies** a stop it
   cannot prove late, so an approved stop at v1 could have turned v2's triggers off). M08 calls M11's
   `set_triggers_enabled_for` with `operation_id` = the operation; M11 re-reads the live version under
   the workflow's lifecycle lock, which `publishWorkflow`, `stopWorkflow` and `rollbackWorkflow` take,
   and in the transaction that writes (M11 *Amendments (2026-11-28, OpenAgenticFramework#657)*). M11's
   `trigger.target_not_published` is answered from a fresh read of the workflow:
   `workflow.live_version_changed`, or `workflow.not_published`, or, when the requested version **is** still the
   live one (M11 could not read it), `platform.unavailable`: nothing changed. Any other refusal of M11's is the
   answer, with `version` in its details. The audit entry (`workflows.triggers.started` /
   `workflows.triggers.stopped`, with the version) is written only after M11 answered.
   **Against a publish's own follow.** M08 makes the M11 call under the workflow's trigger-move lock, which
   a publish, roll back and stop hold from their re-read of the live version until M11 answers
   (OpenAgenticFramework#597). So a follow being served finishes first and cannot turn back on what a later
   stop turned off. A start or stop that overlaps a publish which has committed and not yet begun its
   follow, so before that publish has answered anybody, is ordered **before** it: the publish then arms the version's
   triggers, which is what a publish does, and its answer is the later one. Held by
   `test_a_trigger_stop_waits_for_a_publish_follow_in_flight` (oaf-api).
5. **The card is the platform's** (correction: `d0593e9` left the card's text to the tool and its diff
   to the draft's, so a card for a stop showed unrelated draft edits and the bound version appeared
   only as a digest nobody can read). `ApprovalViewRequest` gains `confirmed_operation_id` and
   `request_digest`, sent by M09 **only** for these two operations. `approval_view` then answers the
   draft's `content_hash` and one diff entry, `{target: "setting", id: "triggers", change: "changed",
   after: {version, enabled}}`, and refuses with `pending_action.changed_since_approval` unless the
   workflow is published and the digest is its live version's: a card bound to nothing, or to another
   version, is never created. Any other `confirmed_operation_id` is `request.validation`.
6. **A field an older listener forbids is not sent empty** (correction). Internal calls dump every
   field, and the request models forbid unknown keys, so `operation_id: null` on
   `SetTriggersEnabledForRequest` would have made an `oaf-triggers` on an earlier kernel refuse **every
   publish, stop and roll back** of a newer `oaf-api`. It, and the two fields of point 5, are left out
   of the dump when absent.
7. **`current_published` and `trigger_nodes`** accept `startWorkflowTriggers` and
   `stopWorkflowTriggers` as `operation_id` beside `publishWorkflow`, on the terms of *Amendments
   (2026-11-27, OpenAgenticFramework#562)* point 2: `workflow.publish` inside `serving_operation` of the
   value sent, the live version only, and **that** operation in the run's recorded list.
8. **The fake** (section 6): `set_triggers`, `live_version` (what M11 reads) and
   `interleave_next_triggers`, which runs an action between M08's checks and M11's write.

## Amendments (2026-11-29, OpenAgenticFramework#671)

1. **A test run's freeze checks its connections as publish does** (`M05.check_usable`,
   `check_bindable_on_runner` with runner labels). Measured 2026-11-29: it makes no check, so a person
   without `connection.use` could test-run a draft that names a connection; harmless only while no step
   could use one. It ships before, or with, M09's item 1 of this date, never after. **For the
   assistant's `run (on-behalf-of)`, M05's pins and connection checks are asked for its user**, as M06
   asks them (R20): measured, M08 passes the run's own credential, which `pin_tools` and `check_usable`
   do not admit, so an assistant's test run pins no tool and its publish of a workflow with a tool step
   is refused.
2. Publish step 8, `rollbackWorkflow` and the test freeze pass the workflow as `check_usable`'s target
   (M05 *Amendments (2026-11-29, OpenAgenticFramework#671)* item 6): `connection.use_forbidden`, then
   `connection.not_assigned`.
3. **A `tool.call` or `output.message` node's connection must fit its tool**, at publish and at the test
   freeze: the tool's own `connection_kind`, or an HTTP kind for `http.get` and `http.request`; a tool
   that takes none takes none. A tool with a `connection_kind` and no connection on the node is refused
   too. Both are `workflow.graph_invalid` (`details.problems` naming the node). A version frozen before
   this is not re-checked here; M9 makes the same check before it hands out the step (M09 amendment of
   this date, item 1).
4. **Section 7** gains `test_a_test_run_needs_connection_use_as_publish_does`,
   `test_publish_and_test_run_refuse_a_connection_not_assigned_to_the_workflow` and
   `test_publish_and_test_run_refuse_a_connection_that_does_not_fit_the_nodes_tool`.

## Amendments (2026-12-03, OpenAgenticFramework#743)

**The recipe catalogue.** The node-kind catalogue says what each kind is and what it cannot do. It does not say which kinds to combine for a task, in which order, or what goes wrong when they are combined another way. Until now that layer was prose in the assistant's prompt, one rule per failure. It is now a catalogue beside the node kinds: `oaf_kernel.workflows.recipes`, version 1, shipped with the kernel. Like the node kinds, it is installation data with no tenant row.

1. **`Recipe`**: `slug`, `title`, `use_when`, `keywords` (search words, English and Spanish), `node_kinds` (catalogue slugs, in step order), `tools` (`oaf/builtin` tool ids), `steps`, `limits`, and `example` (a `WorkflowGraph`, or `null` for a recipe about an agent). Recipe text is English. A limit that belongs to one kind is written on that kind's settings-schema `description`, never in a recipe.
2. **`listRecipes`** answers `RecipeSearch`: `items`, each a `RecipeMatch` (the recipe's fields, plus `kinds`, each named kind as `{slug, description}` with the installed catalogue's own description), at most `limit`, best first; and `index`, every recipe's `{slug, title}`, always complete. So an empty `items` means *these words matched nothing*, never *there is nothing*.
3. **The search is lexical and deterministic** (`search_recipes`). The words are lower-cased, accents folded and stop words dropped. Two words match when they are equal, or when the shorter is at least 4 letters long and is a prefix of the other. A recipe scores, per query word, the weight of its strongest matching field: a keyword 3, the title or `use_when` 2, a step, a limit, a named kind or tool, or a named kind's description 1. Only a score above 0 is answered, and ties keep the catalogue's order. No model is called.
4. **Authorization**: `workflow.read`, like `listNodeKinds`. The assistant's on-behalf-of run is admitted by M15's *Secondary reads* row `listRecipes`, bound to `catalogue`.
5. **The check** (`recipe_problems`, run by the kernel's tests). Every named kind is in the catalogue. Every example has no problem under `graph.validate`, with the expression library and `draft_scope_shapes`, which is what a draft save reports. The kinds an example uses are exactly the named ones. Slugs are unique. oaf-box checks that every named tool is one `oaf/builtin` shipped.

Section 7 gains, in `M08WorkflowsSuite`: `test_list_recipes_answers_the_kernel_search` and `test_list_recipes_refuses_an_empty_query_or_a_limit_out_of_range`.

## Amendments (2026-12-03, OpenAgenticFramework#769)

**A refused quick agent names its step, setting and rule.** Step 6's refusal said only the node and the provider's or engine's code. On the assistant bench (glue#746, task `classify_inbound_email`) that was not enough to fix the step. Additive; `node_id` and `cause` keep their meaning.

1. **`workflow.quick_agent_invalid` details**: `node_id`; `cause`, the provider's or engine's code (`request.validation` for a `QuickAgent` of the wrong shape); `setting`, the path in the node's settings at fault (`quick_agent`, `quick_agent.prompt`, `quick_agent.model`, `quick_agent.model.provider_id`, `quick_agent.settings.<name>`, …); and `reason`, one of `required`, `invalid`, `not_allowed`, `not_found`, `unsupported`, `provider_unsupported`, `engine_not_found`. For `unsupported` only, also `unsupported` (every engine setting the pinned descriptor refused, by name) and `supported` (the names it takes, possibly none). A key the caller wrote is named only when it is a plain name (letters, digits, `_`, `-`, `.`; at most 48 characters); any other is said as its parent. The kernel's `oaf_kernel.workflows.quick_agent_refusal` builds them; the fake and oaf-api answer the same.
2. **M4 is asked as the person.** Step 6's two M4 reads (`get_model`, `get_provider`) are made on the publisher's own context, and for the assistant's `run (on-behalf-of)` on its user's, as a session (M8's `_as_person`), as M06 asks M4 for an agent's model at publish. M4's `get_provider` admits no `run`, so on the run's own context every quick agent the assistant published was refused.
3. **An answer about the caller is not the node's.** M4 answering `platform.unavailable` or any `auth.*` code is raised as it came, never as `workflow.quick_agent_invalid`.

Section 7: `test_publish_reuses_the_tested_quick_agent_engine` asserts the whole refusal on the newer pin.

## Amendments (2026-12-09, OpenAgenticFramework#34)

The owner's ruling on OpenAgenticFramework#34, the old keeps running, applies to a published workflow
as to a published agent. This is the workflow half of M06 *Amendments (2026-12-09,
OpenAgenticFramework#34)*. Ruling **U6-11**.

1. **`FrozenWorkflow.release_generation: str | None`** (section 2; section 1 `workflow_versions` and
   `workflow_test_snapshots`), set by `publishWorkflow` and `freeze_draft_for_test` from one read of
   `M05.current_release_generation`, the same read whose descriptors check the draft's quick agents
   (`quick_agent_engines`, P4S-39, through `M07.get_engine_in`). Backfilled by M06's
   `oaf-frozen-generation-backfill`. `None` is never served: `get_frozen` answers `platform.internal` for
   a row that still has none, and so does `get_test_snapshot`, as M06 point 1 does.
2. **A run of a frozen graph or snapshot uses that generation** (M09 *Amendments (2026-12-09,
   OpenAgenticFramework#34)*). A quick agent has no version of its own, so its child run takes the
   generation of the workflow version or test snapshot it came from. A pinned agent version takes its own, as M06 records it, which may
   differ from the workflow's.
3. **The workflow box image is not covered, and this is a known gap.** `workflow_image_version` is frozen (section 2), but the
   workflow image is not in a generation (M09 *Amendments (2026-12-09, OpenAgenticFramework#33)* point
   3), so a workflow box still starts the running release's workflow image. Putting it in the
   generation is a separate change and is not designed here. Until then an upgrade can change the
   workflow executor under a published workflow, though never its graph, its pins or its agents' engines.
4. **Section 7 gains two names**:
   - `test_publish_records_the_current_generation_on_the_workflow_version`;
   - `test_a_quick_agents_child_run_takes_the_workflow_versions_generation`.
5. **What must be added.** `oaf-kernel`: the field (a minor). `oaf-api`: the column on both tables, the
   two writes and the section 7 names with 0 skipped. No change in `oaf-box`, `oaf-engines` or the
   broker.

## Amendments (2026-12-10, OpenAgenticFramework#35)

The workflow half of M06 *Amendments (2026-12-10, OpenAgenticFramework#35)*. Ruling **U6-12**.

1. **`migrateWorkflowGeneration`**: `POST /v1/workflows/{workflow_id}/versions/{version}/migrate`,
   `If-Match`, body `{target_generation?, override_failing_tests?: {reason}, approved_action_id?}`,
   201 `WorkflowVersion`. It is M06's operation for a frozen graph: the same target rule, publish's
   own checks against the target, tests run against the migrated graph, `publishWorkflow`'s lock and
   `If-Match`, the same callers and permission as `publishWorkflow`, never automatic, audited
   (`workflow.generation_migrated`, `workflow.generation_migration_refused`), and all or nothing.
   - **What moves.** Each quick agent's minimal engine becomes the target's newest minimal version
     (`quick_agent_engines`, P4S-39) and is checked against it; each `oaf` tool pin is re-pinned to the
     target's copy. Pinned agent versions, sub-workflow versions and the error workflow stay as they
     are: each keeps its own generation, and each is moved by its own owner through its own
     migration.
   - **Child runs keep their own generation.** A run of the migrated workflow is fixed to the target
     generation; a child run it starts for a pinned agent version or sub-workflow version takes that
     version's generation, as U6-11 fixes any run of a frozen object, never the parent's. A quick
     agent is part of the graph, so its child run takes the workflow version's generation.
   - **The refusal** is `workflow.migration_refused` (409), details `missing` as M06 defines it, with
     the extra `kind` `quick_agent` (`name` the node id) when a quick agent's settings fail the new
     minimal engine.
2. **Which generations M08 still uses** (section 2, internal, for M05's collection, as M06's):

   ```python
   async def generations_in_use(self, ctx: TenantContext) -> set[str]:
       """Every release_generation named by a workflow_versions or workflow_test_snapshots row."""
   ```
3. **Section 5 gains** `workflow.migration_refused`.
4. **Section 7 gains five names**, the last a negative control:
   - `test_migrate_workflow_makes_a_new_version_and_leaves_the_old_one_startable`: the new version
     moves quick agents and `oaf` pins, keeps pinned agent versions, and the source version still
     starts on its own generation;
   - `test_a_migrated_workflows_child_run_of_a_pinned_agent_takes_the_agents_generation`, and the same
     for a pinned sub-workflow and the error workflow, whose pins the migration leaves unchanged;
   - `test_a_refused_workflow_migration_names_the_quick_agent_node`;
   - `test_workflow_migration_runs_the_tests_against_the_migrated_graph`;
   - `test_no_upgrade_step_migrates_a_workflow`.
5. **What must be added.** `oaf-api`: the operation, route, `generations_in_use`, audit actions and
   the section 7 names with 0 skipped. `oaf-ui`: the entry point, with M06's. `oaf-kernel`: the code.

## Amendments (2026-12-22, OpenAgenticFramework#193)

**A workflow says how it starts, what it does and what it produces.** A card in the workflow list
shows a name, a description and a state, and `listWorkflows` answers no graph, so the list could not
tell a person which workflows run on a schedule or wait for their approval without one `getWorkflow`
per card. `WorkflowSummary` gains a three-slot summary derived from the graph alone, by a fixed rule,
with no model call. Additive: no operation, code, graph rule or `Workflow` field changes.

1. **`WorkflowSummary.trio: WorkflowTrio | None`** (section 3 *Response models*), where
   `WorkflowTrio(input: TrioInput, process: TrioProcess, output: TrioOutput)` and each slot is one slug
   of a closed set:
   - `TrioInput`: `manual`, `schedule`, `api`, `email`, `feed`, `event`, `form`, `chat`, `file`,
     `unclassified`;
   - `TrioProcess`: `approval`, `agent`, `tool`, `decision`, `loop`, `wait`, `transform`,
     `unclassified`;
   - `TrioOutput`: `notify`, `document`, `api`, `record`, `external`, `handoff`, `report`,
     `unclassified`.

   `chat`, `file` and `report` are **reserved**: no source in catalogue version 1 gives them, and they
   are in the sets now so that a later source adds no enum value clients read (amended by *Amendments
   (2026-12-22, OpenAgenticFramework#199)* item 1: OUTPUT's fallback gives `report`, so only `chat` and
   `file` stay reserved). `unclassified` is the
   value of a slot that nothing matched (since *Amendments (2026-12-22, OpenAgenticFramework#199)*
   item 1 the rule derives it nowhere; it stays in the sets for compatibility). The field is
   optional in the schema: a server that implements this amendment fills it on every row, and a
   client reading an older server sees it absent and shows nothing for it; a client treats `null`
   the same way.

   `TrioInput`, `TrioProcess` and `TrioOutput` are contract names only, not OpenAPI component names:
   oaf-kernel's schema-name check refuses component names ending in `Input` or `Output`. `oaf-api` serves
   the three slots as inline enums under the one component `WorkflowTrio`.
2. **The rule** (`trio_of(graph) -> WorkflowTrio`) is a pure function of one graph: the draft's
   `WorkflowGraph`, or a version's frozen graph. It reads only node kinds, edges, `trigger.watcher`'s
   `source`, and `tool.call`'s `settings.tool.tool_id` and `settings.tool.package` (amended by
   *Amendments (2026-12-22, OpenAgenticFramework#199)* item 3: also each tool's declared effect,
   frozen at publish). A tool id below matches only when `settings.tool.package` is absent, `null`
   or `oaf/builtin`. **No model or provider is called**, and the same graph always gives the same
   trio.
   - **INPUT**, from the trigger nodes. When several match, the first in this order wins, so an
     automatic trigger wins over a manual one:

     | Slug | Source |
     |---|---|
     | `schedule` | `trigger.schedule` |
     | `api` | `trigger.webhook`, `trigger.api` |
     | `email` | `trigger.email`; `trigger.watcher` whose `source.kind` is `gmail.new_message` or `imap.new_message` |
     | `feed` | `trigger.watcher` whose `source` is `rss` or `http_poll` |
     | `event` | `trigger.workflow`; `trigger.watcher` whose `source.kind` is `github.new_issue` |
     | `form` | `trigger.manual` with an edge to a `human.form` node |
     | `manual` | any other `trigger.manual` |

   - **PROCESS**, from the nodes that are not triggers: the first present in this order. Human approval
     comes first because the workflow stops and waits for a person, which is what that person most needs
     to see.

     | Order | Slug | Source |
     |---|---|---|
     | 1 | `approval` | `human.approval`, `human.form` |
     | 2 | `agent` | `agent.published`, `agent.quick` |
     | 3 | `tool` | `tool.call`, except a tool id OUTPUT reads and `memory.read` |
     | 4 | `decision` | `logic.if`, `logic.switch` |
     | 5 | `loop` | `logic.loop` |
     | 6 | `wait` | `logic.wait` |
     | 7 | `transform` | `data.set`, `data.map`, `data.filter`, `data.sort`, `data.aggregate`, `data.code`, `logic.merge` |

   - **OUTPUT**, from every node of the graph, not only the last ones: the first present in this
     order. The output that reaches a person wins over a document or a record, and a record counts
     only when nothing else matched.

     | Order | Slug | Source |
     |---|---|---|
     | 1 | `notify` | `output.message`; `tool.call` of `gmail.send` or `email.send` |
     | 2 | `document` | `output.write_file`, `output.artifact`; `tool.call` of `files.save_artifact` |
     | 3 | `api` | `output.respond_webhook`, `output.webhook` |
     | 4 | `external` | `tool.call` of `http.request`, `calendar.create_event`, `github.create_issue` or `github.comment` |
     | 5 | `handoff` | `logic.subworkflow` with no outgoing edge other than one from its `error` port |
     | 6 | `record` | `tool.call` of `memory.save` |

   - **Kinds no slot reads**: `logic.stop_error`; `logic.subworkflow` with an outgoing edge other than
     `error`; and `tool.call` of `memory.read`. With the three tables this covers every one of the
     thirty kinds of catalogue version 1 (section 2): the seven `trigger.*` kinds in INPUT, and every
     other kind in PROCESS, in OUTPUT or in this list. A kind added to the catalogue later reads as no
     slot until the rule names it.
3. **When it is computed.**
   - **At publish**, from the frozen graph, and stored in a `trio` column of the version row, written
     in the transaction that writes that row (publish step 11). It is not part of `frozen`, so
     `FrozenWorkflow` and `WorkflowVersion` do not change. A version is immutable, so its trio never
     changes.
   - A version row with no stored trio (one published before this amendment) is derived from its
     frozen graph when read, by the same rule, so it answers the trio a publish would have stored. No
     version row is rewritten.
   - **A draft** is derived from its draft graph when read. `listWorkflows` already reads the graph,
     so this adds no query per row.
   - **Which graph a row shows**: a workflow with a `published_version` shows that version's trio,
     even while its draft has unpublished changes, because that version is the one that runs. A
     workflow with none (never published, or stopped) shows its draft's.
4. **Section 7 gains**, held by oaf-api's own tests and not by the shared suite, because oaf-kernel
   defines no `WorkflowSummary` model and its fake does not implement `listWorkflows` (as *Amendments (2026-11-28,
   OpenAgenticFramework#657)* holds its names outside it):
   - `test_trio_rule_names_every_catalogue_kind`: every slug of `CATALOGUE_V1` is mapped to a slot or
     listed in item 2's *Kinds no slot reads*, and the test fails on a kind that is neither;
   - `test_trio_order_rules`: an automatic trigger wins over `trigger.manual`; `human.approval` wins
     over an agent; `gmail.send` wins over `output.write_file` and `memory.save`; a graph with only a
     trigger answers `transform` for PROCESS and `report` for OUTPUT (amended by *Amendments
     (2026-12-22, OpenAgenticFramework#199)* item 5; was `unclassified` for both);
   - `test_published_workflow_lists_its_published_versions_trio`: after a draft change that would
     change the trio, `listWorkflows` still answers the published version's.
5. **What must be added.** `oaf-api`: the rule, the stored trio at publish, the field on
   `WorkflowSummary`, its OpenAPI document (additive only under the gate) and the section 7 names with
   0 skipped. `oaf-ui`: the header on each workflow card, which draws its symbols from its own SVG
   sprite (ADR 0007 point 6). No change in `oaf-kernel`, `oaf-orchestrator`, `oaf-box` or the broker.

## Amendments (2026-12-22, OpenAgenticFramework#199)

**The trio always says something true, and a tool that writes is an output.** Under *Amendments
(2026-12-22, OpenAgenticFramework#193)* a slot that nothing matched answers `unclassified`, which
ordinary drafts reach (an empty graph, a trigger alone, a graph that ends in `data.map`), and a
`tool.call` of a package or imported tool that writes counts only as a PROCESS `tool`. This amendment
adds a fallback to each slot and reads the effect M05 declares for each tool. No enum value, field,
operation, error code or graph rule changes.

1. **The rule never answers `unclassified`.** Each slot of item 2 of that amendment gains a fallback,
   used only when its table matched nothing:
   - **INPUT**: `manual`. Only a draft reaches this: publish refuses a graph with no trigger (graph
     rule 4, `no_entry_trigger`), and every trigger kind and watcher source M11 allows has a row, so
     only a draft's trigger with no `source` chosen yet matches nothing.
   - **PROCESS**: no node of the PROCESS table gives `transform`.
   - **OUTPUT**: the **terminal steps** decide. A terminal step is a node with no outgoing edge from a
     port other than `error`, whatever the number of its `error` edges.

     | Terminal kind | Gives |
     |---|---|
     | `agent.published`, `agent.quick` | `report` |
     | `data.set`, `data.map`, `data.filter`, `data.sort`, `data.aggregate`, `data.code`, `logic.merge`, `logic.if`, `logic.switch`, `logic.loop`, `logic.wait`, `human.approval`, `human.form`, `tool.call` | `record` |
     | `trigger.*`, `logic.stop_error`, and any kind this table does not name | no answer of its own |

     When the terminal steps give both, `report` wins: it is the one a person reads. When they give
     neither (an empty graph, a trigger with no step after it, only `logic.stop_error`, or no terminal
     step at all), the answer is `report`: the run's own result, shown in the run view. The
     `output.*` kinds and a terminal `logic.subworkflow` never reach this fallback, because the OUTPUT
     table matched them already. With the table this decides every one of the thirty kinds of
     catalogue version 1. A terminal `tool.call` of `memory.read`, which no slot of that amendment
     reads, gives `record` here like any other terminal `tool.call`.

   `unclassified` **stays** in `TrioInput`, `TrioProcess` and `TrioOutput`, for compatibility: a trio
   stored before this amendment may hold it (item 4), and a client that reads it keeps working. A
   client must still accept it; a server implementing this amendment derives it nowhere.
2. **A tool is classified by its declared effect** (M05 `ToolDescriptor.effect`, `read` or
   `write_act`):
   - A `tool.call` whose tool id a table names, with `settings.tool.package` absent, `null` or
     `oaf/builtin`, keeps that table's slot: the name is the more specific answer. A built-in
     `memory.read` keeps its place in *Kinds no slot reads*, whatever its effect.
   - Any other `tool.call`, whatever its package: effect `write_act` gives OUTPUT `external` (row 4),
     and is not a PROCESS `tool`, as the named output tools are not; effect `read` is a PROCESS
     `tool` (row 3), as before. A tool whose effect cannot be read (none chosen yet in a draft, or a
     tool M05 no longer describes) counts as `read`.
   - A package tool is never matched by its name, so a package cannot claim `notify` or `document`.
     A more specific slug for one needs its own row in a table, by amendment.

   PROCESS row 3 therefore reads: *`tool.call`, except a built-in tool id named in the OUTPUT table
   (whichever OUTPUT slug wins), a built-in `memory.read`, and any other tool whose effect is
   `write_act`*, where built-in means `settings.tool.package` absent, `null` or `oaf/builtin`.
   OUTPUT row 4 gains: *a `tool.call` that no table names whose tool's effect is `write_act`*.
3. **Where the effect comes from, so a version's trio stays a function of the version.** Item 2's
   *reads only* clause becomes: the rule reads node kinds, edges, `trigger.watcher`'s `source`,
   `tool.call`'s `settings.tool.tool_id` and `settings.tool.package`, **and the effect of each
   `tool.call`'s tool**, passed in by the caller: `trio_of(graph, effects) -> WorkflowTrio`, with
   `effects` mapping a node id to `read` or `write_act`. Still no model or provider call.
   - **A version**: the effects of its pinned tool versions (`FrozenWorkflow.tool_pins`), read with
     `M05.describe_tool` when the trio is computed at publish and kept in the stored trio. A pinned
     schema version's descriptor never changes, so the effect is **frozen at publish** with the
     version. `FrozenWorkflow`, `PinnedTool` and `WorkflowVersion` do not change.
   - **A version row with no stored trio** is derived from its pins' effects the same way when read.
   - **A draft**: the effect M05 declares now for the tool its node names (the schema version the
     node names, or the tool's current one when it names none). A draft node with no tool chosen has
     no entry in `effects`.
   - **One lookup per page.** The effects that one page of `listWorkflows` needs, for its drafts and
     for its version rows with no stored trio, are read in one lookup for the page, so there is still
     no query per row. A stored trio needs no lookup. If that lookup fails, the effects it would have
     given cannot be read and count as `read` (item 2), and the page still answers.
   - **Which credential reads them**: the caller's, the one `listWorkflows` was called with. M05's
     `describe_tool` admits session, api_key and run (M05 section 2), and M05's admission does not
     change. A caller whose credential M05 does not admit for reads (a `delegation`, which
     `listWorkflows` admits) therefore has every tool effect counted as `read`, as for a failed
     lookup: its draft rows and its version rows with no stored trio may show PROCESS `tool` where a
     session sees OUTPUT `external`. Stored trios are unaffected, because publish computes them.
4. **Trios already stored: no backfill, no rewrite.** A stored trio was computed by the rule in force
   when its version was published, and a version is immutable, so its row is not rewritten. A version
   row with no stored trio, and every draft, take the new rule at their next read; a published
   workflow takes it at its next publish. A stored trio that holds `unclassified` stays valid until
   then, which is why the value stays in the sets (item 1).
5. **Section 7** (held by oaf-api's tests, as for #193):
   - `test_trio_order_rules` changes its last case: a graph with only a trigger answers `transform` for
     PROCESS and `report` for OUTPUT (was `unclassified` for both);
   - `test_trio_never_answers_unclassified`: the empty graph, a one-node graph of every kind of
     catalogue version 1, and that node after a trigger, each answer a slug other than `unclassified`
     in every slot;
   - `test_trio_terminal_steps_decide_output`: a graph ending in `data.map` answers `record`, one
     ending in `agent.quick` answers `report`, and one with both answers `report`;
   - `test_trio_reads_the_tools_declared_effect`: a package tool with effect `write_act` answers OUTPUT
     `external` and is not PROCESS `tool`; with `read` it answers PROCESS `tool`; a named built-in keeps
     its table slot;
   - `test_published_trio_keeps_the_effect_pinned_at_publish`: a newer schema version of the tool with
     another effect does not change the published version's trio.
6. **What must be added.** `oaf-api`: the fallbacks, the effect read at publish, for a version row
   with no stored trio and per page for drafts, and the section 7 names with 0 skipped. No change in
   `oaf-ui` (no new slug), `oaf-kernel` (`ToolDescriptor.effect` exists), `oaf-orchestrator`,
   `oaf-box` or the broker.

## Amendments (2026-12-23, oaf-orchestrator#9)

An agent step's output item names nothing of the item that fed it: the mapping on the incoming edge
builds `{task, fields?}` or `{input}`, and what the mapping leaves out (a feed entry's link and title)
is gone from the step's output. "Classify each item, then build one digest" could only work by making
the agent repeat its input.

1. **A setting on both agent kinds.** `agent.published` and `agent.quick` gain
   `keep_source: boolean`, default `false`, in catalogue version 1. It is a literal, never an
   expression. A node that leaves it out behaves as before, so no draft, published version or export
   changes.
2. **The output shape** (*Amendments (2026-11-28, OpenAgenticFramework#628)*, item 1). Both kinds gain a
   variant, `when: {"keep_source": "true"}`, whose shape is `{answer, data, files, run, source}`, with
   `source` an open object. With the setting off, the shape stays `{answer, data, files, run}`, and
   `item.source` is `expression.field_missing`.
3. **What `source` holds** is M09's (*Amendments (2026-12-23, oaf-orchestrator#9)*): the item the
   incoming edge delivered, before its mapping. For a feed watcher, `item.source.item.link`.
4. **Why `source` and not `input`.** An `agent.published` node takes an item whose `input` is an object
   as its structured input (*Amendments (2026-11-28, OpenAgenticFramework#645)*). An agent step with no
   mapping after one that put out `input` would start its child with the wrong data.
5. **Section 7**: `test_agent_kinds_declare_source_only_when_kept` (the shape of both kinds with the
   setting on, off and absent) and `test_keep_source_must_be_a_boolean`.
6. **What must be added.** `oaf-kernel`: the setting, the variant and the recipe text. `oaf-orchestrator`:
   M09's part. `oaf-api`: the kernel pin. `oaf-ui`: the setting's label, `Keep the original item` (en) and
   `Conservar el elemento original` (es). No change in `oaf-box`.

## Amendments (2026-12-25, oaf-api#17)

`output.webhook` could not run. It took a `url`, publish pinned no tool for it, and a workflow box
holds only the routes of a step's own connection, so every run of the step failed `no_tool_pinned`.
oaf-api#137 then hid the kind and refused it at publish. It now runs as a `tool.call` step does.

1. **Section 2, `output.webhook@1`**, changed in place. Settings: `connection_id` and `path`, both
   required, `body: Mapping?`, `approval_off` and `safe_after_untrusted`, both a boolean, default
   false. `path` is holed and its text starts with `/`. There is no `url`: an address with no
   connection would be a new way out of the box, which this change does not open.
2. **Section 3, publish step 7.** The node still names no tool. Publish and the test freeze pin
   `http.request` version 2 of `oaf/builtin` (`node_kinds.FIXED_TOOLS`). The same tool id of any other
   package is `tool.version_not_found`. `connection_fits` applies as for `http.request`, and since the
   schema requires a connection, "no connection" never reaches it. `http_basic` fits by that rule and
   has no route, so a step that names one fails `broker.destination_not_bound`; the editor does not offer it.
3. **The step** posts `body` as JSON (`{}` when unset) to `path` under the connection's base URL. The
   site always comes from the connection, whatever the path holds, and only a request the connection's
   `limits` allow is sent. A path made from data is percent-encoded once, before anybody is asked: a
   space, a letter outside ASCII, `#`, a `%` that starts no escape, and `://` in the query. A control
   character, a `\` or a `://` before the query is `setting_invalid`. `..` is left as written and the
   broker refuses it. The item gains `webhook`, the tool's output. An answer such as 404 does not
   fail the step.
4. **Approval** is `tool.call`'s: the step waits for a person unless `approval_off` is true, and in a
   run that read outside content unless `safe_after_untrusted` is true as well. Only the value `true`
   counts.
5. **Drafts and versions saved before.** A release older than 2026.12.25 let a workflow with this step be
   published, so a version whose step holds a `url` can exist. It still loads and is shown, and its
   step still fails `no_tool_pinned`, with nothing sent. A draft with a `url` loads with the problem
   `settings_invalid`, which names the settings, and is refused at publish and at a test run. The editor
   and `workflows.set_mapping` drop the `url` when they write the step's `connection_id` or `path`.
6. **What must be added.** `oaf-kernel`: the kind, `FIXED_TOOLS`, the recipe and the fake. `oaf-box`: the
   request, and the assistant's checks before it adds the step or asks to publish. `oaf-orchestrator`:
   the pin and the path's mapping. `oaf-api`: the pin, and the refusal of oaf-api#137 removed. `oaf-ui`:
   the connection choice and the label `Path under the connection's address` (en), `Ruta en la dirección
   de la conexión` (es).

## Amendments (2026-12-25, oaf-api#16)

A workflow publish or roll back that never reached M11 is found and repaired by the rules of M06
*Amendments (2026-12-25, oaf-api#16)*: the same mark on the workflow's row, started by a caller who may
publish the workflow and reads the workflows. **Audit**: `workflows.triggers.reconciled`.
