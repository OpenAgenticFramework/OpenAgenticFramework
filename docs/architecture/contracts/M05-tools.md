# M05 — Tools & connections (full contract)

| | |
|---|---|
| Module | M05 Tools & connections (`area:tools`) |
| Repositories (design 8.5) | `oaf-kernel` (this contract, the manifest schema, the tool descriptor, the approval rule, the fake); `oaf-api` (registry, imports, connections, install); `oaf-box` (the in-box tool library and built-in tools) |
| Owning phase | 3 (OpenAPI import: 4; `mcp-stdio` runtime: when M05 schedules it; per-buyer OAuth app: 5) |
| Design | 6.5; 6.3 (connection secrets, minted tokens, OAuth refresh, "needs attention"); 6.14 (OAuth app on the consent screen) |
| ADRs implemented | 0002 (extension packages), 0013 (ledger: idempotency support and reconcile are declared here), 0018 (one verifier, trust root passed in; **the trust policy — pinned roots, revocation lists, approved publishers — is owned here from phase 3, ruling R15**), 0019 (broker route specs come from connections), 0006 (archives in installation scope), 0016 (secrets live in M3) |
| Rulings that bind this module | R3, R5, R6, R10, R15, R17, R18, R20, R22, R28, R29, R33, R38 — the 13 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

| Operation | Why |
|---|---|
| `M01.authorize` | every permission check, including `connection.use` vs `connection.read` (6.1) |
| `M01.run_scope`, `M01.filter_authorized` | the agent or workflow a run executes, and the assigned targets a caller may read (amended 2026-11-29, OpenAgenticFramework#671) |
| `M01.register_resource`, `M01.forget_resource` | connections are shareable things: creator and team shares live in M01, which evaluates them inside `authorize` |
| `M03.create_secret` | a pasted key or OAuth token set on connection create; an OAuth app's client secret |
| `M03.replace_secret_value` | replacing a connection's secret; writing a refreshed OAuth access token |
| `M03.delete_secret` | connection delete |
| `M03.use_secret` | the 6.3 out-of-run uses by M05's service identity: connection test, OAuth refresh (a job, ruling R6), MCP import (reason `mcp_import`); each audited by M03 with the reason. M05's vault client is built with `vault.for_module("M5")`, the module identity M3 records (M03 *Module identity*); M05's tests use the M3 fake's `for_module("M5")` |
| `M03.installation_root_public_key`, `M03.sign` (scope `installation_root`) | the trust policy this module owns from phase 3 (ruling R15): the own root, root-signed revocation lists (ADR 0018) |
| `M13.record_audit` | every change (rules.md 3) |
| `M13.record_installation_audit` | operator changes to the trust policy and installation-scope packages (ruling R5) |
| `M18.put_installation_object` | extension archives and signatures, by identity digest (ADR 0006 rule 8) |
| `M18.store_file` / `M18.get_file` / `M18.open_file` | tenant-private extension archives (owner kind `extension_package`); OpenAPI documents uploaded by a builder (owner kind `openapi_import`) |
| `oaf.enqueue_oauth_refresh(uuid)`, `oaf.enqueue_due_oauth_refreshes()` (definers in M01's `oaf` schema) | an OAuth refresh is a job keyed on the connection row (ruling R6): one connection on demand (a refresh-on-use after the broker or a watcher sees an expired token), or every connection whose access token expires within 10 minutes (the refresh loop in `oaf-api`, no credential) |
| `M10.proxy_fetch` | **every platform-side outbound call M05 makes** — MCP `tools/list` at registration and refresh, the connection test, the OAuth code exchange and refresh against the provider's or the tenant's own OAuth app endpoints, any OpenAPI document named by URL — goes through M10's egress proxy, which resolves the name, refuses private, loopback, link-local, cloud-metadata and platform-internal ranges and connects only to the address it checked (ruling R18) |
| `m05_tools.consume_oauth_flow(text)` (M5's own definer) | the OAuth callback with no credential (fix round 2, ruling R28; was OQ 4): keyed on the `oauth_flows` row found by its state hash, single use |
| `oaf.mint_bound_job_credential(text, uuid)` (M1's definer; fix round 3) and M5's own `oaf.oauth_flow_binding(uuid)` | the callback's credential: a `job` credential bound to the consumed flow row (single use, ≤ 10 minutes), which M1 mints after reading the flow's tenant and secret handles through M5's binding definer |
| `M09.consume_approved_action`, `M09.get_pending_action` | `importApiFromCatalogue` from the assistant's `run (on-behalf-of)` uses up the person's approval of that exact import once, and reads it back to finish a retry safely (amended 2026-11-27, OpenAgenticFramework#598; R14, R26) |
| M5's own event definers `m05_tools.read_outbox(bigint, int)`, `m05_tools.enqueue_event_job(uuid, text)` | others consume M5's events through them (rulings R33, R38); M05 itself consumes no events |

Called by others (owner side written here): M06, M08 (pins, connection checks), M09 (descriptors for the ledger and the one approval gate), M10 (broker route specs — ruling R3 — box package mounts, the trust policy), M11 (connections for watchers, under the watcher job's `job` credential), M03 (connection spec for minting), M14 (the trust policy, ruling R15), M07 and M09's step executor (the in-box tool library).

---

## 1. Owns

Schema `m05_tools` (ADR 0010). Tenant tables carry `tenant_id` under ADR 0014's RLS; rows that can belong to a template installation also carry a nullable `installation_id` (ADR 0014, installation-scoped delegation). Installation tables have no `tenant_id` and are written only through operator-authorised paths (ADR 0006 rule 8).

**Tables whose pinned policy admits the `job` credential** (ruling of 2026-10-29, extending ADR 0006 A2; listed for Task 12): `connections` (read by M11's watcher jobs; read and status/token-expiry update by the OAuth refresh job), `oauth_apps` (read by the refresh job: client id and secret handle), `outbox` (the refresh job's `tools.connection.needs_attention`). No other M05 table admits `job`.

| Table / storage | Scope | Holds |
|---|---|---|
| `connection_kinds` | installation | the shipped catalogue of services a **tool** reaches (`gmail`, `github`, `http_api_key`, …; never an LLM provider — an LLM provider's key and route are M04's, rulings R3 and R22): auth method (`oauth`, `api_key`, `basic`, `ssh_key`, `aws_key_pair`, …), upstream base URL template, injection kind (`header`, `sign_sigv4` per ADR 0001 rule 8, `none` per ADR 0002 rule 11), whether a minted token can be made (6.3 way 2), method/path limits |
| `installation_packages` | installation | extension packages installed for the whole install: `publisher/name`, version, identity digest, manifest, M18 handles of archive and signatures, installed by, at. Built-in tool packages are rows here too (ADR 0002 rule 9) |
| `tenant_packages` | tenant | the same, for an extension private to one tenant (ADR 0006 rule 8) |
| `installation_tool_versions` | installation | one row per (tool, tool schema version) from built-in or installation packages |
| `tenant_tool_versions` | tenant | one row per (tool, tool schema version) from tenant packages, MCP-server snapshots and OpenAPI imports |
| `mcp_servers` | tenant | a registered outside MCP server: URL, connection id, current snapshot |
| `mcp_snapshots` | tenant | immutable `tools/list` snapshots, each producing tool versions (ADR 0002 rule 10) |
| `openapi_imports` | tenant | document handle (M18), chosen operations, connection id, current snapshot (phase 4); `catalogue_entry` and `document_digest` (amended 2026-11-27, OpenAgenticFramework#598) |
| `api_catalogue` | installation | the curated, shipped APIs and their pinned document digests (amended 2026-11-27, OpenAgenticFramework#598) |
| `api_catalogue_settings` | tenant | per workspace, whether each catalogue entry is on (amended 2026-11-27, OpenAgenticFramework#598) |
| `catalogue_import_claims` | tenant | one row per approved assistant import, so a retry finishes it without a second approval (amended 2026-11-27, OpenAgenticFramework#598) |
| `openapi_snapshots` | tenant | immutable snapshots of chosen operations (phase 4) |
| `connections` | tenant (+`installation_id`) | name, connection kind, M03 secret handle(s) — **never a value** —, **`secret_hosts`** (fix round 2, ruling R29: the hosts this connection's secret may ever be sent to — the kind's upstream host, plus hosts the connection's creator or a tenant admin adds), status (`ok`, `needs_attention`, `untested`), last test, last used, OAuth access-token expiry (for the due-refresh scan), **`last_refresh_run`** (amended 2026-11-20, oaf-runner#5: the run that last asked for an on-use refresh of this connection, which is how "one refresh per connection per run" survives a new broker process), `enters_box` (set only by a tenant admin, 6.3 way 3), OAuth app choice, creator, team sharing, per-connection method/path limits, **`assignment_required`** (amended 2026-11-29, OpenAgenticFramework#671) |
| `connection_assignments` | tenant | one row per (connection, agent or workflow) that may use it: target kind and id, assigned by, at, first use (run, at) (amended 2026-11-29, OpenAgenticFramework#671) |
| `oauth_apps` | tenant | a tenant's own (or, phase 5, per-buyer) OAuth client: provider, client id, M03 handle of the client secret, `installation_id` for a per-buyer app |
| `oauth_flows` | tenant | in-flight OAuth consent: state value hash, connection id, PKCE verifier handle, the token endpoint and OAuth app recorded at start, expiry, `consumed_at` (single use, R28) |
| `approved_publishers` | installation | publishers the operator approved (6.12 curated catalogue; ADR 0002 rule 4); the platform publisher by default (ruling R15) |
| `trust_roots` | installation | pinned root fingerprints: the installation's own root automatically, others pinned by the operator (ADR 0018) |
| `revocation_lists` | installation | the current root-signed revocation list per pinned root (ADR 0018) |
| `outbox` | tenant and installation | this module's events, written in the transaction of the change (ruling R10) |

No secret value is stored in any M05 table (rules.md 6).

**Ids at the boundary** (rules.md 7): `tool_…` (tool), `pkg_…` (extension package), `mcps_…` (MCP server), `opi_…` (OpenAPI import), `snap_…` (MCP or OpenAPI snapshot), `conn_…` (connection), `oapp_…` (OAuth app). Tool schema versions are integers under a tool; connection kinds are slugs.

## 2. Internal interface

Kernel types: `TenantContext`, `Page`, `PageParams`, `ApiError`. No operation takes a tenant (ADR 0014); every operation runs in the caller's forwarded credential scope (ADR 0020 point 4) unless marked *no credential*.

```python
ToolRef = TypedDict  # {"tool_id": str, "schema_version": int}
PinnedTool = TypedDict  # {"tool_id", "schema_version", "package": "publisher/name"|None,
                        #  "package_version": str|None, "identity_digest": str|None}

class ToolCatalogue(Protocol):
    async def find_tools(self, ctx: TenantContext, query: ToolQuery, params: PageParams) -> Page[ToolSummary]:
        """Tools visible to the caller: built-in, installation and tenant packages, MCP and OpenAPI imports."""
    async def describe_tool(self, ctx: TenantContext, ref: ToolRef) -> ToolDescriptor:
        """The full descriptor of one tool schema version (ADR 0002 rule 2 fields)."""
    async def pin_tools(self, ctx: TenantContext, refs: list[ToolRef]) -> list[PinnedTool]:
        """Resolve refs to immutable pins at publish (rules.md 10); refuses an unknown or withdrawn version."""
    async def newer_versions(self, ctx: TenantContext, pins: list[PinnedTool]) -> list[NewerTool]:
        """For each pin, the newest schema/package version if newer — offered, never applied (6.15)."""
    async def package_mounts(self, ctx: TenantContext, pins: list[PinnedTool]) -> list[PackageMount]:
        """Identity digests and M18 handles of the packages a box must mount for these pins (ADR 0002 rule 5)."""

class Connections(Protocol):
    async def get_connection(self, ctx: TenantContext, connection_id: str) -> ConnectionInfo:
        """Connection metadata; never a secret value."""
    async def check_usable(self, ctx: TenantContext, connection_ids: list[str],
                           target: AssignmentTarget | None) -> None:
        """Publishing binds connections (6.1): raises unless the caller may use every one, and
        (amended 2026-11-29, OpenAgenticFramework#671) every restricted one is assigned to `target`
        (`connection.not_assigned`). `target` has no default; None is M14's binding check only."""
    async def record_first_use(self, ctx: TenantContext, connection_id: str,
                               assignment_id: str) -> None:
        """Called by M03 as its last check before it releases a restricted connection's value (amended
        2026-11-29, OpenAgenticFramework#671): confirms that **this** assignment instance still exists for
        the run's own target and, the first time, records its first use with its audit entry, in one
        transaction. Gone, another connection's or another target's: `connection.not_assigned`, nothing
        written. A run credential only."""
    async def check_bindable_on_runner(self, ctx: TenantContext, connection_ids: list[str], remote: bool) -> None:
        """Refuses an 'enters the box' connection when the target is a remote runner (ADR 0017 point 12)."""
    async def route_specs(self, ctx: TenantContext, connection_ids: list[str]) -> list[RouteSpec]:
        """Broker route per bound connection: upstream base URL, injection kind, M03 secret handle,
        delivery way (brokered/minted/injected), `auth` (`oauth` | `api_key`, amended 2026-11-20,
        oaf-runner#5: what a 401 on this route means), method/path limits (ADR 0019 rule 1).
        Never a value."""
    async def mint_spec(self, ctx: TenantContext, connection_id: str) -> MintSpec:
        """What M03 needs to mint a short-lived token for this connection (6.3 way 2); refuses if the kind cannot mint."""
    async def report_needs_attention(self, ctx: TenantContext, connection_id: str, reason: str) -> None:
        """Mark a connection 'needs attention' (revoked, refresh failed); emits the event M13 alerts on (6.3, 6.13).
        Idempotent on the status: a connection already needs_attention is not marked again and emits
        no second event, so M13 raises one alert however many reporters saw the same failure."""
    async def request_token_refresh(self, ctx: TenantContext, connection_id: str) -> TokenRefreshOutcome:
        """Refresh this connection's OAuth access token now, asked by the broker after a 401 on an
        `oauth` route (amended 2026-11-20, oaf-runner#5): `refreshed`, `already_asked` or `failed`.
        At most one provider call per connection per run, recorded in `last_refresh_run`.
        Never returns a token."""
    async def refresh_access_token(self, ctx: TenantContext, connection_id: str) -> None:
        """Refresh an OAuth access token: a job enqueued by oaf.enqueue_oauth_refresh (one connection) or
        oaf.enqueue_due_oauth_refreshes (every connection expiring within 10 minutes), keyed on the connection
        row and run with a `job` credential (ruling R6); the token request goes through M10.proxy_fetch
        (ruling R18); writes the new token through M03.replace_secret_value."""

class ApiCatalogue(Protocol):  # amended 2026-11-27, OpenAgenticFramework#598, part B
    async def list_entries(self, ctx: TenantContext, q: str | None, params: PageParams) -> Page[ApiCatalogueEntry]:
        """listApiCatalogue."""
    async def get_entry(self, ctx: TenantContext, slug: str) -> ApiCatalogueEntryDetail:
        """getApiCatalogueEntry."""
    async def import_entry(self, ctx: TenantContext, slug: str, body: CatalogueImportIn) -> str:
        """importApiFromCatalogue: the workspace's one import of this entry for this connection; its opi_ id."""
    async def update_settings(self, ctx: TenantContext, slug: str, body: ApiCatalogueSettingsIn) -> ApiCatalogueEntry:
        """updateApiCatalogueEntrySettings (admin, session only)."""
    async def approval_view(self, ctx: TenantContext, slug: str, revision: int, body: CatalogueImportIn) -> CatalogueImportView:
        """Content hash, diff and first_build_eligible of an assistant's catalogue import, for M09's
        `assistant_change` (R26; part B3)."""

class TrustPolicy(Protocol):  # ruling R15: owned here from phase 3; M14 consumes it in phase 5
    async def get_trust_policy(self) -> TrustRoot:
        """Pinned roots, current revocation lists and approved publishers, for the one kernel verifier
        (extension install, box mounts, and M14's bundle checks)."""

ToolUseSetting = TypedDict  # {"approval_off": bool, "safe_after_untrusted": bool} — the per-tool settings
                           # of one tool's use, stored and pinned by M06 (agent) or M08 (tool node)

class ApprovalPolicy(Protocol):  # pure function in oaf-kernel; evaluated only by M09's begin_operation (the one gate)
    def approval_required(self, tool: ToolDescriptor, use: ToolUseSetting, run_read_untrusted: bool) -> bool:
        """6.5: write_act needs approval unless turned off; after untrusted input it needs approval anyway
        unless the tool is marked 'safe after untrusted input'. read tools never need it."""
```

**The in-box tool library** (`oaf-box`; a library, not an HTTP service; used by M09's step executor and by M07's engines):

```python
class ToolRunner(Protocol):
    async def prepare_box(self, mounts: list[PackageMount], trust: TrustRoot) -> None:
        """Box start: recompute each identity digest, verify a signature against the runner-supplied trust root,
        check Python/ABI, install offline into one venv per package, check manifest against code (ADR 0002 rules 5-6)."""
    async def execute(self, call: ToolCall) -> ToolResult:
        """Validate input, run the pinned tool through its route base URLs, validate output.
        A failure is returned as ToolResult(error=...), never raised, so the agent can decide (6.6).
        call.idempotency_key is passed for tools that accept one (ADR 0002 rule 8).
        A call whose outcome it could not establish is returned as
        ToolResult(outcome_unknown=True, error=tool.outcome_unknown) (amended 2026-11-28,
        OpenAgenticFramework#629), never as a plain failure."""
    async def reconcile(self, call: ToolCall) -> ReconcileOutcome:
        """Run the tool's named reconcile operation: done(result) | not_done | unknown.
        Raises tool.no_reconcile if the manifest names none (6.10)."""
```

`ToolResult` carries `output | error`, `untrusted: bool` (true for any result that came from outside the tenant, 6.5), **`outcome_unknown: bool`** (amended 2026-11-28, OpenAgenticFramework#629) and timing. The library does **not** decide approval, write the ledger or retry; its caller does, through M09.

**`ToolResult.outcome_unknown`** (new, default `false`; amended 2026-11-28, OpenAgenticFramework#629)
means the runner dispatched the call and **could not establish whether its effect happened**: the call
timed out, the service answered 5xx, or its answer could not be read. It is the one thing a caller reads
to tell an unknown outcome from a failure, and a caller **never** reads the error's message text for it
(M07 rule 4). The kernel's model admits it **only** with an error whose code is `tool.outcome_unknown`
(section 5) and refuses it either way round — the field without that code, or that code without the field
— so the two are one fact; `output` is never set with it. A read tool's runner never sets it: an unknown
outcome is a question about an effect, and a caller holding no ledger entry treats such a result as the
plain error it carries. `untrusted` is decided exactly as before.

`PackageMount` (amended 2026-11-18, oaf-box#24): `package`, `package_version`, `identity_digest`,
`archive_object`, `signature_objects` and **`certificate_objects`**, the M18 installation-object handles of
the publisher key certificates stored with the package's signatures at install. The kernel field is
additive and empty by default (amended 2026-11-19, oaf-kernel#185); over the listener a mount is a
`CertifiedPackageMount`, with at least one certificate. In the box, the runner mounts each package at
`/oaf/packages/<64 hex>/` (the identity digest without `sha256:`) holding `package.oafx`, the signatures
as `*.sig` and **the certificates beside them as `*.cert`**. `prepare_box` checks the certificates against
the pinned root, wherever they came from.

### Slice 2 subset (amended 2026-11-11, S10-1, S10-2, S10-7)

Slice 2 (`2026-11-11-repo-slice.md`) builds this
subset of M05 before phase 3 Task 0, which keeps everything else.

**Connection kind `github_token`** (S10-1). One shipped `connection_kinds` row:

| Field | Value |
|---|---|
| auth method | `api_key` |
| secret | M3 kind `key_value`, exactly one field, `token` (write-only, never returned) |
| non-secret settings | `repository`: exactly one `owner/name` (owner and name each 1–100 of `A-Z a-z 0-9 - _ .`, name not `.` or `..`, no `.git` suffix); anything else is `connection.repository_invalid` |
| `secret_hosts` | `["api.github.com", "github.com"]` |
| delivery | `brokered` (6.3 way 1); not mintable (`mint_spec` answers `connection.cannot_mint`); cannot enter the box |
| route templates | `github_api` and `github_git`, below |

| Template | Upstream | Injection | Allowed, exactly (method, path under `/c/<route>`, query) |
|---|---|---|---|
| `github_api` | `https://api.github.com` | header `Authorization`, scheme `Bearer`, encoding `raw` | `GET /repos/{repository}/pulls` with query keys `head` and `state` only; `POST /repos/{repository}/pulls` with no query; four more entries from slices 3 and 4 (amended 2026-11-12, S30-6: *Slices 3 and 4 additions* below) |
| `github_git` | `https://github.com` | header `Authorization`, encoding `basic_x_access_token` (`Basic base64("x-access-token:" + token)`) | `GET /{repository}.git/info/refs` with query exactly `service=git-upload-pack`; `POST /{repository}.git/git-upload-pack`; `GET /{repository}.git/info/refs` with query exactly `service=git-receive-pack`; `POST /{repository}.git/git-receive-pack`; no query on either POST |

`{repository}` is the connection's own `repository`, so each route's paths are fixed per connection;
one repository per connection, and `RouteSpec` has no scope field yet. Any other method, path,
`service` value or extra query key is refused by the broker (`broker.path_refused`; M10 *Connection
routes in slice 2*). `route_specs` returns one `RouteSpec` per (connection, template), named
`<connection_id>.<template>`, carrying the allowlist above as exact entries, never a path prefix.

`createConnection` for `github_token` takes `settings: {repository}` beside `secret: {token}`;
`connection.kind_not_found` and `connection.secret_required` keep their meaning. The connection row
holds `repository` as a non-secret setting.

**A static built-in catalogue** (S10-2). `find_tools`, `describe_tool` and `pin_tools` read a JSON file
shipped with `oaf-api` holding four `ToolDescriptor`s, each at schema version 1, `source` `builtin`
(six from slices 3 and 4, amended 2026-11-12, S30-5: *Slices 3 and 4 additions* below):

| Tool | `effect` | `connection_kind` | Does |
|---|---|---|---|
| `files.list` | `read` | — | lists paths under the checkout |
| `files.read` | `read` | — | reads one file under the checkout |
| `files.write` | `read` (workspace only, no outside effect) | — | writes one file under the checkout; never under `.git/` |
| `git.open_pull_request` | `write_act` | `github_token` | commit, push and open a pull request as one call, in the order below (reconcile inline, by head; no `reconcile_operation`) |

**`git.open_pull_request`, in this order**, so a retry after a lost answer reconciles instead of
failing or duplicating:

1. `GET /repos/{repository}/pulls?head=<owner>:<branch>&state=open` on the `github_api` route; if a pull
   request exists, return it and do nothing else.
2. **Only if the working tree is dirty**, commit every change on the run's branch (author from the
   engine settings; no co-author trailer). A clean tree is not an error and is not committed.
3. If the branch has no commit beyond `base_ref`, return `git.nothing_to_commit`.
4. If the remote branch is missing or behind the local head, push the run's branch on the `github_git`
   route (never forced, never a `+` refspec); if the remote already has the local head, skip the push.
   A refused or failed push is `git.push_failed`.
5. `POST /repos/{repository}/pulls` from the run's branch to `base_ref`, and return it.

So a clean tree whose run branch already carries its commit, pushed or not, goes on to step 4 or 5:
the case of a push that succeeded and a pull request create whose answer was lost, or a crash between
steps 4 and 5.

The three `files.*` tools refuse any path that normalises outside the checkout or reaches outside it
through a symbolic link (`tool.path_outside_workspace`), and `files.read` refuses a file over its size
cap (`tool.file_too_large`). Pins carry `package=None`, `package_version=None` and
`identity_digest=None`; `package_mounts` returns nothing for them (the tools are in the engine image,
M07 section 1). No package, MCP or OpenAPI tables exist in slice 2, so no other tool can be pinned
(slices 3 and 4 add the two `github.*` tools to the same catalogue, S30-5).

**Untrusted results.** `files.list` and `files.read` (repository content is outside content) and
`git.open_pull_request` (its results come from the `github_api` and `github_git` routes) **always**
return `ToolResult.untrusted = true`, success or error, so the engine's first
`run.input.marked_untrusted` (M07 rule 7) and M9's `untrusted_input_seen` fire on the first such
result. `files.write` returns only what it wrote and is `untrusted = false`.

**Errors the built-in tools return** (S10-7) are `ToolResult.error` codes, returned to the agent and
never raised: `tool.path_outside_workspace`, `tool.file_too_large`, `git.push_failed`,
`git.nothing_to_commit`, `github.forbidden`, `github.not_found` and `github.validation_failed`
(section 5). The status column for them is the HTTP status a caller would see if one ever crossed an
HTTP boundary; inside a box they are codes only.

### Slices 3 and 4 additions (amended 2026-11-12, S30-5, S30-6, S30-8)

Slices 3 and 4 (`2026-11-12-slices-3-4.md`) add a
reviewer's two tools and the routes they need, ahead of phase 6 Task 0, which keeps everything else.
Everything in *Slice 2 subset* stands unless this subsection says otherwise.

**Two more built-in tools** (S30-5). The catalogue JSON (S10-2) holds **six** `ToolDescriptor`s: the
four above and these two, each at schema version 1, `source` `builtin`, pinned with `package=None`:

| Tool | `effect` | `connection_kind` | Input | Output |
|---|---|---|---|---|
| `github.get_pull_request_files` | `read` | `github_token` | `{number}` | `{files: [{filename, status, additions, deletions, patch, patch_missing}], truncated, truncated_reasons}` |
| `github.post_pull_request_review` | `write_act` | `github_token` | `{number, verdict, body}` | `{review_id, verdict, html_url}` |

`number` is an integer from 1 to 9,999,999,999 (the `{number}` placeholder below); anything else is
`tool.input_invalid`. Both tools call only the `github_api` route of the agent's bound `github_token`
connection, so an agent can have them only with the `git` setting (M06 *Publish in slice 2*).

**`github.get_pull_request_files`** reads `GET /repos/{repository}/pulls/{number}/files` with
`per_page=100`, page 1 upwards, at most **10 pages**, and stops at the first page with fewer than 100
entries.

- `status`, `additions` and `deletions` are GitHub's. `patch` is GitHub's patch text, or `null` when
  GitHub omits it (binary or very large files); `patch_missing` is true exactly then.
- **Caps.** Each `patch` is cut at **64 KiB** of UTF-8, on a character boundary. Entries are added in
  GitHub's order while the serialised result stays at or under **512 KiB**; the first entry that would
  pass it, and every entry after it, are left out.
- `truncated` is true when any cut happened or the page limit stopped the listing (the tenth page came
  back full). `truncated_reasons` lists each reason that applies, once, from `patch_cut`,
  `result_cut` and `page_limit`, and is empty when `truncated` is false. GitHub lists at most 3,000
  files, so a large pull request reaches `page_limit` at 1,000.

**`github.post_pull_request_review`** posts a review as event `COMMENT`, always. GitHub refuses
`APPROVE` and `REQUEST_CHANGES` from a pull request's author, and in slice 4 one token both opens and
reviews, so the verdict travels in the body instead.

- **Input.** `verdict` is one of `approve`, `request_changes` and `comment`; `body` is 1 to 60,000
  characters and must not contain the text `<!-- oaf-run:` anywhere (`tool.input_invalid`), so no
  agent's text, and no text another run steered it to write, can carry a marker.
- **The posted body** is exactly `Verdict: <verdict>`, a blank line, `body`, a blank line, then the
  run's **marker** `<!-- oaf-run:<run_id> -->`, where `run_id` is the run's full `run_…` id from
  `EngineRunSpec`, as the body's **exact final line**. The **verdict line** is the body's first line, and it parses only as
  `Verdict: approve`, `Verdict: request_changes` or `Verdict: comment`, with nothing else on the line.
- **It reconciles inline, and fails closed**, in this order:
  1. `GET /user` on the `github_api` route: the token's own login.
  2. Every page of `GET /repos/{repository}/pulls/{number}/reviews` with `per_page=100`, at most 10
     pages. If the tenth page comes back full, the tool cannot see every review and returns
     `github.review_failed`.
  3. Of those reviews, only the ones whose `user.login` is the tool's own login count, and of those,
     only the ones whose body's **final line is exactly** the run's marker; a marker anywhere else in
     a body does not bind. **A marker in anyone else's review is ignored.**
  4. **Exactly one** such review: return it, `{review_id, verdict, html_url}`, with `verdict` **parsed
     from that review's posted verdict line**, never taken from this call's input. A verdict line that
     does not parse is `github.review_failed`.
  5. **Two or more** such reviews: `github.review_failed`.
  6. **None:** `POST /repos/{repository}/pulls/{number}/reviews` with `{body: <the posted body>, event:
     "COMMENT"}`, and return the created review with this call's `verdict`.
- A run calls its tools one at a time, so one run never posts two reviews concurrently; a retry after
  a lost answer finds its own review in step 4.
- **Stated limit: the marker is not proof.** The broker admits `POST …/reviews` from anything in the
  run's box, and it cannot tell the tool's request from other code there, so a compromised box can post
  a review carrying any marker, its own run's included. That is why step 5 fails closed on two or more
  of its own login's marker reviews rather than picking one, and why a consumer of the verdict (the
  factory driver, README *The factory driver*) takes it **only from the reviewer run's own
  `run.tool_call.completed` event** for this tool, never from reading the pull request's reviews.
- Like `git.open_pull_request`, it is a write/act tool outside the ledger in slices 3 and 4 (S10-5): it
  has no `reconcile_operation`, and no slice run reaches the approval gate, so its use's `approval_off`
  is read by nothing there. Publish refuses neither value of it (M06; amended 2026-11-20,
  OpenAgenticFramework#389, ruling P4S-43, which supersedes that part of S10-5).

**Untrusted results.** Both tools **always** return `ToolResult.untrusted = true`, success or error:
their results come from the `github_api` route, and a pull request's files, patches and reviews are
outside content.

**Errors** (S30-8): GitHub's 403 is `github.forbidden`, 404 is `github.not_found` and 422 is
`github.validation_failed`, as for `git.open_pull_request`; any failure to reconcile safely, as above,
is `github.review_failed` (section 5). They are `ToolResult.error` codes, returned to the agent and
never raised.

**Four more `github_api` entries, and the `{number}` placeholder** (S30-6). The `github_api` route
template's exact allowlist (*Slice 2 subset*) gains exactly these four entries:

| Method | Path under `/c/<route>` | Query |
|---|---|---|
| `GET` | `/repos/{repository}/pulls/{number}/files` | keys `per_page` and `page` only |
| `GET` | `/repos/{repository}/pulls/{number}/reviews` | keys `per_page` and `page` only |
| `POST` | `/repos/{repository}/pulls/{number}/reviews` | none |
| `GET` | `/user` | none, so the review tool can tell its own reviews apart |

`{repository}` is still filled in when the route is built. **`{number}`** is a placeholder that
the broker matches per request (the other is `{id}`, *Amendments (2026-11-19, oaf-kernel#187)*): exactly one path segment of 1 to 10 ASCII digits with no leading zero
(`[1-9][0-9]{0,9}`), compared against the raw path before any percent-decoding (M10 *Connection routes
in slice 2*). So `0`, `01`, an 11-digit number, `1/2` and `%31` are refused, as are every other method
and path under a pull request (`…/comments`, `DELETE` on a review, `PUT` or `POST …/merge`), `GET /user`
with any query and `GET /users/<login>`; each is `broker.path_refused`. `route_specs` carries the four
entries as exact `AllowedRequest`s with `{number}` left in the path.

| Operation | Callers (service identity) | Credential kinds |
|---|---|---|
| `find_tools`, `describe_tool` | `oaf-api` (M06, M08, M15), `oaf-orchestrator` (`describe_tool` only, for M09's approval gate and untrusted marking: internal `ToolsInternalV1.describe_tool`, amended 2026-11-20, oaf-engines#30; until then the orchestrator could describe no tool, so every write/act call waited for a person whatever `approval_off` said; and its batch form `describe_tools`, amended 2026-12-11, oaf-kernel#41) | session, api_key, run |
| `pin_tools`, `newer_versions` | `oaf-api` (M06, M08, M14; `pin_tools` also M15, in process, for `oaf/assistant`'s tools only, amended 2026-11-20, oaf-orchestrator#6) | session, api_key, delegation; for M15's call, run (that assistant run's own credential, at its first `get_assistant_definition`) |
| `package_mounts` | `oaf-orchestrator`, `oaf-runner` (internal `ToolsInternalV1.package_mounts`, amended 2026-11-19, oaf-kernel#185: takes the run's `PackagePin`s, not tool pins; `package.not_found` for any package the caller's own run does not pin, digest included) | run |
| `get_connection` | `oaf-api`, `oaf-triggers` (connector watchers, phase 4) | session, api_key, delegation, run, job (a watcher poll is a job, ruling R6) |
| `check_usable`, `check_bindable_on_runner` | `oaf-api` (M06, M08, M14) | session, api_key, delegation |
| `record_first_use` (amended 2026-11-29, OpenAgenticFramework#671) | `oaf-api` (M03) | run |
| `route_specs` | `oaf-runner` (broker), `oaf-orchestrator` | run |
| `get_connection` (also) | `oaf-api` (M03, for the secret handle and `enters_box`) | run |
| `mint_spec` | `oaf-api` (M03) | run |
| `report_needs_attention` | `oaf-runner` (the broker; internal `ToolsInternalV1.report_connection_needs_attention`, amended 2026-11-20, oaf-runner#5), `oaf-triggers`, `oaf-api` | run, session, api_key, job (watcher polls and the refresh job) |
| `request_token_refresh` | `oaf-runner` (the broker, after a 401 on an `oauth` route; internal `ToolsInternalV1.request_token_refresh`, amended 2026-11-20, oaf-runner#5) | run |
| `refresh_access_token` | M05's refresh job worker in `oaf-api` | `job` (ruling R6) |
| `get_trust_policy` | `oaf-api` (M05 install, M14), `oaf-runner` (box mounts; internal `ToolsInternalV1.get_trust_policy`, amended 2026-11-19, oaf-kernel#185) | none (installation data, no tenant) |

`run (on-behalf-of)` below is the meta assistant's run credential (ruling R20): admitted only for the
operations in its `allowed_operations`, evaluated for the on-behalf-of user (M01 `authorize` step 1).

## 3. Public API

All under `/v1`; errors in the rules.md 5 shape; lists are `Page[T]` with `limit`/`cursor`. Every write is audited (rules.md 3).

### Tools (read-only catalogue)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/tools` | `listTools` | query: `source` (`builtin`, `extension`, `mcp`, `openapi`), `effect` (`read`, `write_act`), `connection_kind`, `q`, page | `Page[ToolSummary]` | `request.validation` | session, api_key, run, run (on-behalf-of) |
| GET `/v1/tools/{tool_id}` | `getTool` | — | `Tool` (latest descriptor + list of schema versions) | `tool.not_found` | session, api_key, run, run (on-behalf-of) |
| GET `/v1/tools/{tool_id}/versions/{schema_version}` | `getToolVersion` | — | `ToolDescriptor` | `tool.not_found`, `tool.version_not_found` | session, api_key, run, run (on-behalf-of) |

`ToolDescriptor`: `tool_id`, `name`, `description`, `schema_version`, `input_schema`, `output_schema`, `effect`, `connection_kind`, `accepts_idempotency_key`, `reconcile_operation`, `hosts`, `source`, `package` (+version, identity digest).

### Extension packages

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/extension-packages` | `installExtensionPackage` | `archive_file_id`, `signature_file_ids[]` (uploaded through M18), `scope` (`installation` \| `tenant`) | `ExtensionPackage` | `package.signature_invalid`, `package.untrusted_publisher`, `package.digest_mismatch`, `package.manifest_invalid`, `package.entry_refused`, `package.version_conflict`, `package.platform_too_old`, `auth.forbidden` | session |
| GET `/v1/extension-packages` | `listExtensionPackages` | page | `Page[ExtensionPackage]` | — | session, api_key |
| GET `/v1/extension-packages/{package_id}` | `getExtensionPackage` | — | `ExtensionPackage` (manifest, tools, digest, signers) | `package.not_found` | session, api_key |

Install runs ADR 0002 rule 4 and **runs no package code**. It also takes the publisher key certificates
beside the signatures (the kernel's install and `verify_package` take both), and stores them with the
signatures for `PackageMount.certificate_objects` (amended 2026-11-18, oaf-box#24).

**Install rules the kernel settled** (amended 2026-11-18, oaf-kernel#167, rulings 4, 7, 8 and review round 1):
- **Tool namespace.** A publisher's tools are named `<publisher>.…` (a `-` in the publisher written `_`),
  so no publisher can name another's tool. The platform publisher `oaf` is exempt: its built-ins keep names
  like `files.read`.
- **Collisions** are `package.manifest_invalid` (section 5 has no collision code): a tool id a built-in
  holds, a tool id another publisher's package holds, and a schema version already registered with
  different contents. An unchanged tool in a newer package version keeps its first registration, so its
  pins never move.
- **Extraction limits** (`oaf_kernel.packages.extract.ExtractLimits`, kernel defaults, overridable per
  call): 10,000 members, 256 MiB per member, 1 GiB in total, 200 uncompressed bytes per archive byte,
  16 MiB of header and padding over the file budget, and 1 MiB for a single read (which caps one PAX or
  long-name record). Each limit is checked on the member's header as it streams, before anything is
  written. Plain or gzip tar only. A refusal is `package.entry_refused`.
- **Every supplied signature must verify.** A package is refused if any envelope supplied, or any entry
  in one, fails; a bad signature is never set aside for a good one beside it. Several valid signatures
  after a key rotation still verify (ADR 0002). Installation scope needs the operator's permission; tenant scope needs tenant admin — which of these phase 3 opens is ADR 0002's open question (see Open questions).

### MCP servers

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/mcp-servers` | `registerMcpServer` | `name`, `url`, `connection_id?` | `McpServer` (status `importing`) | `mcp_server.unreachable`, `mcp_server.invalid_tools`, `mcp_server.url_invalid`, `connection.not_found`, `connection.host_not_allowed` (R29) | session, api_key |
| GET `/v1/mcp-servers` | `listMcpServers` | page | `Page[McpServer]` | — | session, api_key |
| GET `/v1/mcp-servers/{mcp_server_id}` | `getMcpServer` | — | `McpServer` (+snapshots) | `mcp_server.not_found` | session, api_key |
| POST `/v1/mcp-servers/{mcp_server_id}/refresh` | `refreshMcpServer` | — | `McpSnapshot` (new tool schema versions; pinned versions unchanged) | `mcp_server.not_found`, `mcp_server.unreachable`, `mcp_server.invalid_tools` | session, api_key |
| DELETE `/v1/mcp-servers/{mcp_server_id}` | `deleteMcpServer` | — | 204 | `mcp_server.not_found` | session, api_key |

**Two MCP sides, two namespaces** (2027-01-01, glue#57). This section is about MCP servers the
platform **imports from**: somebody else's server, reached outbound, its tools snapshotted into tool
versions. The platform's own MCP server — the one an outside agent drives the platform through — is
M12's (M12 section 2b *The MCP server*). They share a protocol and nothing else: different direction,
different tables, different operations. Their error codes are deliberately in **different
namespaces**, `mcp_server.*` here and `mcp.*` in M12, because the kernel's catalogue is one flat
namespace and a shared prefix is how two contracts end up owning one message (the collision
[glue#280](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/280) records for
`webhook.not_found`). M12's server exposes four of this module's public operations as tools —
`listTools`, `getTool`, `listConnections`, `listConnectionKinds` — with the caller's own permissions
through `M01.authorize`; this module adds nothing for it and keeps no list of who may see what.

**Where the MCP server is contacted (decided; was OQ 3; ruling R18).** Registration and refresh fetch
`tools/list` **platform side through `M10.proxy_fetch`**, never with a direct socket from `oaf-api`: the
proxy resolves the URL's host, refuses private, loopback, link-local, cloud-metadata and
platform-internal ranges (and any redirect to them) and connects only to the address it checked; an
operator allowlist (M10) may admit specific on-premises servers. A connection's secret, when one is
named, is attached by the proxy request as a 6.3 out-of-run use (`M03.use_secret`, reason
`mcp_import`) — **only when the URL's host is in that connection's `secret_hosts`** (fix round 2, ruling
R29); otherwise `connection.host_not_allowed`, before any fetch. A builder with only `connection.use`
cannot add a host: `secret_hosts` is changed only by the connection's creator or a tenant admin. The same
rule binds an OpenAPI import's server URL, and the run-time broker route of an MCP server (`route_specs`
names only a host in `secret_hosts`). **The error is generic**: a refused address, a DNS failure, a timeout and a closed port all
answer `mcp_server.unreachable` with the same message and status, so the endpoint is no oracle for
what the platform can reach; only a URL that is not `https` (or `http` on an operator-allowlisted host)
answers `mcp_server.url_invalid`. At run time the box reaches the server only through a broker route,
which applies the same address check (M10, ruling R18).

### OpenAPI imports (phase 4)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| POST `/v1/openapi-imports` | `createOpenApiImport` | `document_file_id` \| `document_url`, `expected_digest` (required; both amended 2026-11-27, OpenAgenticFramework#598), `operations[]`, `connection_id?` | `OpenApiImport` | `openapi_import.invalid_document`, `openapi_import.unknown_operation`, `openapi_import.document_changed`, `connection.host_not_allowed` (the document's server host is not in the connection's `secret_hosts`, R29) | session, api_key |
| GET `/v1/openapi-imports` | `listOpenApiImports` | page | `Page[OpenApiImport]` | — | session, api_key |
| GET `/v1/openapi-imports/{openapi_import_id}` | `getOpenApiImport` | — | `OpenApiImport` | `openapi_import.not_found` | session, api_key |
| PUT `/v1/openapi-imports/{openapi_import_id}/operations` | `setOpenApiImportOperations` | `operations[]`, `expected_digest` (required; amended 2026-11-27, OpenAgenticFramework#598) | `OpenApiSnapshot` (new versions) | `openapi_import.not_found`, `openapi_import.unknown_operation`, `openapi_import.document_changed` | session, api_key |
| DELETE `/v1/openapi-imports/{openapi_import_id}` | `deleteOpenApiImport` | — | 204 | `openapi_import.not_found` | session, api_key |
| POST `/v1/openapi-imports/preview` (amended 2026-11-27, OpenAgenticFramework#598) | `previewOpenApiDocument` | `document_file_id` \| `document_url` | `OpenApiPreview` (`server_host`, `document_digest`, `operations[]`: key, method, path, summary, `effect`), nothing stored | `openapi_import.invalid_document` | session, api_key |

### API catalogue (amended 2026-11-27, OpenAgenticFramework#598, part B)

A curated, installation-shipped list of trusted APIs a workspace can turn into tools without hunting
for a description. GitHub is the first entry. The rules are in *Amendments (2026-11-27,
OpenAgenticFramework#598)* part B below; this table is the surface.

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/api-catalogue` | `listApiCatalogue` | query: `q`, page | `Page[ApiCatalogueEntry]` (slug, title, description, `server_host`, `keywords`, `enabled`, `settings_revision` (the workspace's `api_catalogue_settings.revision` for this entry, 1 when it has no row, since M09's `ConfirmedCall.revision` is at least 1; what `apis.request_add` sends as the confirmed `revision`), `document_digest`, `imports`: the workspace's imports of this entry, each `{openapi_import_id, connection_id \| null, usable, operations}` where `usable` says whether the caller may use that import's connection (always true for the public import), and `addable_public`: the entry's operation keys with `needs_connection` false that are not in the workspace's **public** import, and `addable_with_connection`: the keys in no import whose connection the caller may use) | `request.validation` | session, api_key, run (on-behalf-of) |
| GET `/v1/api-catalogue/{slug}` | `getApiCatalogueEntry` | — | `ApiCatalogueEntry` (with `settings_revision` and `document_digest`) + `operations[]` (key, method, path, summary, `effect`, `needs_connection`) + `connection_kinds[]` | `api_catalogue.not_found` | session, api_key, run (on-behalf-of) |
| POST `/v1/api-catalogue/{slug}/import` | `importApiFromCatalogue` | `operations[]`, `connection_id?`, `for_target_id?` (the agent or workflow it is for; recorded on the import's audit entry and covered by the approval's hash), `approved_action_id?` (required from `run (on-behalf-of)`) | `OpenApiImport` (the workspace's one import of this entry for this connection, created or extended) | `api_catalogue.not_found`, `api_catalogue.entry_disabled`, `openapi_import.unknown_operation`, `api_catalogue.connection_required`, `connection.not_found`, `connection.use_forbidden`, `connection.host_not_allowed`, `connection.imports_not_allowed`, `pending_action.not_approved`, `pending_action.already_used`, `pending_action.changed_since_approval`, `auth.forbidden` | session, api_key, run (on-behalf-of) |
| PUT `/v1/api-catalogue/{slug}/settings` | `updateApiCatalogueEntrySettings` | `enabled` | `ApiCatalogueEntry` | `api_catalogue.not_found`, `auth.forbidden` | session (tenant admin) |

### Connections

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/connection-kinds` | `listConnectionKinds` | page | `Page[ConnectionKind]` | — | session, api_key, run (on-behalf-of) |
| GET `/v1/connections` | `listConnections` | `kind`, `status`, page | `Page[Connection]`, paged over the connections the caller may read, so the cursor says nothing about the others (amended 2026-12-26, oaf-api#186) | — | session, api_key, delegation, run (on-behalf-of) |
| POST `/v1/connections` | `createConnection` | `name`, `kind`, `secret` (write-only; for key kinds), `settings?` (the kind's non-secret settings; `repository` for `github_token`, amended 2026-11-11, S10-1), `team_id?`, `assign_to?` (`session` only; from an `api_key` it is `auth.credential_kind_not_accepted`, before anything is stored) (amended 2026-11-29, OpenAgenticFramework#671) | `Connection` (status `untested`) | `connection.kind_not_found`, `connection.assign_forbidden`, `connection.assign_target_not_found`, `connection.not_restricted`, `connection.secret_required`, `connection.repository_invalid` (S10-1), `auth.forbidden` | session, api_key |
| GET `/v1/connections/{connection_id}` | `getConnection` | — | `Connection` (no secret: name, kind, status, last test, last used, `enters_box`, and `used_by` — a `ConnectionUsage` or null, filled by this operation only; amended 2026-12-30, oaf-api#129) | `connection.not_found` | session, api_key, delegation |
| PATCH `/v1/connections/{connection_id}` | `updateConnection` | `name?`, `team_id?`, `enters_box?` (tenant admin only), `limits?`, `secret_hosts?` (the connection's creator or a tenant admin only, R29), `allows_imported_operations?` (the connection's creator or a tenant admin only; amended 2026-11-27, OpenAgenticFramework#598) | `Connection` | `connection.not_found`, `connection.enters_box_admin_only`, `connection.kind_cannot_enter_box`, `connection.hosts_admin_only` | session, api_key |
| PUT `/v1/connections/{connection_id}/secret` | `replaceConnectionSecret` | `secret` (write-only) | `Connection` | `connection.not_found`, `connection.secret_required` | session, api_key |
| DELETE `/v1/connections/{connection_id}` | `deleteConnection` | — | 204 | `connection.not_found` | session, api_key |
| POST `/v1/connections/{connection_id}/test` | `testConnection` | — | `ConnectionTest` (`ok`, plain reason) | `connection.not_found`, `connection.test_failed` | session, api_key |
| POST `/v1/connections/{connection_id}/oauth/start` | `startConnectionOAuth` | `oauth_app` (`tenant`; `platform` answers `oauth_app.not_found` in phase 3, amended 2026-11-13, P3S-2; per-buyer app id, phase 5), `redirect_after` | `{authorize_url}` | `connection.not_found`, `connection.not_oauth`, `oauth_app.not_found` | session, api_key |
| GET `/v1/connections/oauth/callback` | `completeConnectionOAuth` | query: `state`, `code` / `error` | redirect to `redirect_after` | `connection.oauth_state_invalid`, `connection.oauth_denied` | none (bound to the `oauth_flows` row through `m05_tools.consume_oauth_flow`, single use; R28) |
| GET `/v1/connections/{connection_id}/assignments` (amended 2026-11-29, OpenAgenticFramework#671) | `listConnectionAssignments` | page | `Page[ConnectionAssignment]`, paged over the agents and workflows the caller may read, so the cursor says nothing about the others (amended 2026-12-26, oaf-api#186) | `connection.not_found` | session, api_key |
| PUT `/v1/connections/{connection_id}/assignments/{target_kind}/{target_id}` (amended 2026-11-29, OpenAgenticFramework#671) | `assignConnection` | — | `ConnectionAssignment` (idempotent) | `connection.not_found`, `connection.assign_forbidden`, `connection.assign_target_not_found`, `connection.not_restricted`, `auth.credential_kind_not_accepted` | session |
| DELETE `/v1/connections/{connection_id}/assignments/{target_kind}/{target_id}` (amended 2026-11-29, OpenAgenticFramework#671) | `unassignConnection` | — | 204 (idempotent) | `connection.not_found`, `connection.assign_forbidden`, `connection.not_restricted`, `auth.credential_kind_not_accepted` | session |
| GET `/v1/connection-assignments` (amended 2026-11-29, OpenAgenticFramework#671) | `listTargetConnections` | `target_kind`, `target_id`, page | `Page[TargetConnection]`, paged over the connections the caller may read, so the cursor says nothing about the others (amended 2026-12-26, oaf-api#186) | `connection.assign_target_not_found` | session, api_key |
| GET `/v1/oauth-apps` | `listOAuthApps` | page | `Page[OAuthApp]` (no secret) | — | session, api_key |
| POST `/v1/oauth-apps` | `createOAuthApp` | `provider`, `client_id`, `client_secret` (write-only), `installation_id?` (phase 5) | `OAuthApp` | `oauth_app.provider_unknown` | session, api_key |
| DELETE `/v1/oauth-apps/{oauth_app_id}` | `deleteOAuthApp` | — | 204 | `oauth_app.not_found` | session, api_key |

### Trust policy (operator; ruling R15, moved from M14)

| Method, path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|
| GET `/v1/operator/approved-publishers` | `listApprovedPublishers` | page | `Page[ApprovedPublisher]` | — | session (operator) |
| POST `/v1/operator/approved-publishers` | `approvePublisher` | `publisher`, `root_fingerprint` | `ApprovedPublisher` | `trust.root_not_found` | session (operator) |
| DELETE `/v1/operator/approved-publishers/{publisher}` | `revokePublisherApproval` | — | 204 | `trust.publisher_not_found` | session (operator) |
| GET `/v1/operator/trust-roots` | `listTrustRoots` | page | `Page[TrustRootView]` | — | session (operator) |
| POST `/v1/operator/trust-roots` | `pinTrustRoot` | `fingerprint` (obtained out of band), `name` | `TrustRootView` | `trust.root_already_pinned` | session (operator) |
| DELETE `/v1/operator/trust-roots/{fingerprint}` | `unpinTrustRoot` | — | 204 | `trust.root_not_found` | session (operator) |
| POST `/v1/operator/revocations` | `revokePublisherKey` | `key_id`, `reason` | the new root-signed revocation list | `trust.root_not_found` | session (operator) |
| GET `/v1/trust/revocations` | `getRevocationList` | — | the current signed list (fetched by connected installations) | — | none (public, signed) |

Every trust change is audited in the installation stream (`M13.record_installation_audit`, ruling R5).
Until the operator changes it, phase 3's policy is the installation's own root and the platform
publisher only.

A connection test is one 6.3 out-of-run secret use under M05's service identity, audited with reason `connection_test`; its request goes through `M10.proxy_fetch` (ruling R18), and a refused address answers `connection.test_failed` with the same plain reason as an unreachable one. Every refresh also goes through `M10.proxy_fetch` (as a job), so a tenant's own OAuth app cannot point the platform at an internal address.

**The OAuth callback and code exchange** (decided in fix round 2; was OQ 4; ruling R28). The browser
returns with no platform credential. `completeConnectionOAuth` calls `m05_tools.consume_oauth_flow(state)`,
M5's own definer (owned by a minimal M5 role with grants on `oauth_flows`, `connections` and `oauth_apps`
only), which finds the flow by its state hash, refuses an unknown, expired or already consumed one, marks
it consumed (**single use**) and returns the flow id, the token endpoint and OAuth app recorded at
`startConnectionOAuth`, and a **bound `job` credential** from `oaf.mint_bound_job_credential('oauth_flow',
flow_id)` (fix round 3), never a tenant id. M1 reads the flow's tenant and scope through M5's own
`oaf.oauth_flow_binding(uuid)` (same owner; refuses a flow not consumed in the current transaction):
the scope is the OAuth app's client-secret handle and the connection's secret handle. The credential
expires within 10 minutes, is **single use** (M1 revokes it when `replace_secret_value` stores the
tokens, or when the callback ends), and `authorize` admits it only for `secret.use` of that one client
secret and `secret.replace` of that one connection secret — never any other secret or `job_ok` action.
The connection's `oauth_token_set` secret already exists at the callback: `startConnectionOAuth` creates
it empty when the connection has none, so the callback only replaces it (minor m3-4). The **code exchange itself** is an installation-scoped fetch:
`M10.proxy_fetch` in mode **`oauth_exchange`**, with no tenant credential, bound to that consumed flow
(flow id and the recorded token endpoint; POST only; no redirect followed; audited with the flow id). The
job credential is used only for M3: reading the OAuth app's client secret (`use_secret`, reason
`oauth_exchange`) and storing the tokens (`replace_secret_value`). A replayed `state` finds a consumed row
and is refused. Setting `enters_box` is audited and needs tenant admin (6.3 way 3). Seeing a connection's settings (`connection.read`) and using it (`connection.use`) are separate permissions (6.1).

## 4. Events

Envelope: kernel `Event`. Payloads carry ids, never secret values. Written to `m05_tools.outbox` and read
through the ADR 0015 pattern (ruling R10).

**Emitted**

| type | payload |
|---|---|
| `tools.connection.created` | `connection_id`, `kind`, `name` |
| `tools.connection.updated` | `connection_id`, `changed` (field names; `secret` when replaced) |
| `tools.connection.deleted` | `connection_id` |
| `tools.connection.assigned`, `tools.connection.unassigned` (amended 2026-11-29, OpenAgenticFramework#671) | `connection_id`, `target_kind`, `target_id` |
| `tools.connection.tested` | `connection_id`, `ok`, `reason_code` |
| `tools.connection.needs_attention` | `connection_id`, `reason_code` (`revoked`, `refresh_failed`, `test_failed`) — M13 raises the 6.13 alert |
| `tools.tool_version.registered` | `tool_id`, `schema_version`, `source` — lets M06/M08 show "newer version exists" |
| `tools.package.installed` | `package_id`, `package`, `version`, `identity_digest`, `scope` |
| `tools.mcp_server.imported` | `mcp_server_id`, `snapshot_id`, `tool_count` |
| `tools.openapi_import.imported` | `openapi_import_id`, `snapshot_id`, `tool_count` (phase 4), `catalogue_entry` (the slug, or null for a document import; amended 2026-11-27, OpenAgenticFramework#598) |
| `tools.api_catalogue.entry_updated` | `slug`, `enabled` (amended 2026-11-27, OpenAgenticFramework#598: a tenant admin turned a catalogue entry on or off for the workspace) |

**Consumed:** none. (Revocation and refresh failures arrive as calls to `report_needs_attention`, not events.)

## 5. Errors

| code | status | en | es |
|---|---|---|---|
| `tool.not_found` | 404 | Tool not found. | No se encontró la herramienta. |
| `tool.version_not_found` | 404 | That version of the tool does not exist. | Esa versión de la herramienta no existe. |
| `tool.no_reconcile` | 409 | This tool has no reconcile check, so it cannot be retried automatically. | Esta herramienta no tiene verificación de conciliación, así que no se puede reintentar automáticamente. |
| `tool.input_invalid` | 400 | The tool input does not match its schema. | La entrada de la herramienta no coincide con su esquema. |
| `tool.output_invalid` | 502 | The tool returned output that does not match its schema. | La herramienta devolvió una salida que no coincide con su esquema. |
| `tool.manifest_mismatch` | 500 | The extension's code does not match its signed manifest. | El código de la extensión no coincide con su manifiesto firmado. |
| `tool.abi_mismatch` | 500 | The extension was built for a different box image. | La extensión se compiló para otra imagen de caja. |
| `tool.path_outside_workspace` | 400 | That path is outside the run's workspace. | Esa ruta está fuera del espacio de trabajo de la ejecución. |
| `tool.file_too_large` | 413 | That file is too large to read. | Ese archivo es demasiado grande para leerlo. |
| `git.push_failed` | 502 | The branch could not be pushed to the repository. | No se pudo enviar la rama al repositorio. |
| `git.nothing_to_commit` | 409 | There are no changes to open a pull request with. | No hay cambios con los que abrir una solicitud de cambios. |
| `git.repository_not_permitted` | 403 | This run is not allowed to work on that repository. | Esta ejecución no tiene permiso para trabajar en ese repositorio. |
| `github.forbidden` | 403 | GitHub refused the request: check the token's permissions on the repository. | GitHub rechazó la solicitud: revisa los permisos del token sobre el repositorio. |
| `github.not_found` | 404 | GitHub could not find the repository or branch. | GitHub no encontró el repositorio o la rama. |
| `github.validation_failed` | 422 | GitHub did not accept the pull request. | GitHub no aceptó la solicitud de cambios. |
| `github.rate_limited` | 429 | GitHub is rate limiting this installation; try again later. | GitHub está limitando la frecuencia de esta instalación; inténtalo más tarde. |
| `github.review_failed` | 409 | The review could not be posted or matched safely on the pull request. | No se pudo publicar o identificar con seguridad la revisión en la solicitud de cambios. |
| `package.not_found` | 404 | Extension package not found. | No se encontró el paquete de extensión. |
| `package.signature_invalid` | 400 | The package signature is not valid. | La firma del paquete no es válida. |
| `package.untrusted_publisher` | 403 | The package publisher is not trusted on this installation. | El editor del paquete no es de confianza en esta instalación. |
| `package.digest_mismatch` | 400 | The package contents do not match its identity. | El contenido del paquete no coincide con su identidad. |
| `package.manifest_invalid` | 400 | The package manifest is not valid. | El manifiesto del paquete no es válido. |
| `package.entry_refused` | 400 | The package contains a file that is not allowed (link, device or unsafe path). | El paquete contiene un archivo no permitido (enlace, dispositivo o ruta insegura). |
| `package.version_conflict` | 409 | This package version already exists with different contents. | Esta versión del paquete ya existe con otro contenido. |
| `package.platform_too_old` | 409 | This package needs a newer platform version. | Este paquete necesita una versión más nueva de la plataforma. |
| `mcp_server.not_found` | 404 | MCP server not found. | No se encontró el servidor MCP. |
| `mcp_server.unreachable` | 502 | The MCP server could not be reached. | No se pudo contactar al servidor MCP. |
| `mcp_server.url_invalid` | 400 | The MCP server address is not valid; use an https URL. | La dirección del servidor MCP no es válida; usa una URL https. |
| `mcp_server.invalid_tools` | 502 | The MCP server returned tools that cannot be imported. | El servidor MCP devolvió herramientas que no se pueden importar. |
| `openapi_import.not_found` | 404 | OpenAPI import not found. | No se encontró la importación OpenAPI. |
| `openapi_import.invalid_document` | 400 | The OpenAPI document is not valid. | El documento OpenAPI no es válido. |
| `openapi_import.unknown_operation` | 400 | That operation is not in the OpenAPI document. | Esa operación no está en el documento OpenAPI. |
| `openapi_import.document_changed` | 409 | The API description changed since it was previewed. Preview it again. | La descripción de la API cambió desde la vista previa. Vuelve a previsualizarla. |
| `api_catalogue.not_found` | 404 | That API is not in the catalogue. | Esa API no está en el catálogo. |
| `api_catalogue.entry_disabled` | 409 | An admin has turned this API off for the workspace. | Un administrador desactivó esta API para el espacio de trabajo. |
| `api_catalogue.connection_required` | 400 | These operations read private data, so they need a connection. | Estas operaciones leen datos privados, así que necesitan una conexión. |
| `connection.imports_not_allowed` | 403 | This connection's key may only be used by its own tools. Ask the connection's owner or an admin to allow imported API operations. | La clave de esta conexión solo la pueden usar sus propias herramientas. Pide al dueño de la conexión o a un administrador que permita operaciones de API importadas. |
| `tool.address_literal` | 400 | Use a host name, not an IP address: the platform reaches named hosts only. | Usa un nombre de host, no una dirección IP: la plataforma solo llega a hosts con nombre. |
| `tool.host_not_allowed` | 403 | This agent may not reach that host. Add it to the agent's allowed hosts. | Este agente no puede llegar a ese host. Agrégalo a los hosts permitidos del agente. |
| `tool.redirect_refused` | 502 | The site redirected to an address this agent may not reach. | El sitio redirigió a una dirección a la que este agente no puede llegar. |
| `tool.outcome_unknown` | 502 | The outcome of this call is unknown: it may already have been saved. It will not be sent again until the platform has checked. | No se conoce el resultado de esta llamada: puede que ya se haya guardado. No se enviará de nuevo hasta que la plataforma lo haya comprobado. |
| `connection.not_found` | 404 | Connection not found. | No se encontró la conexión. |
| `connection.kind_not_found` | 400 | Unknown connection kind. | Tipo de conexión desconocido. |
| `connection.repository_invalid` | 400 | The repository must be one owner/name, such as acme/website. | El repositorio debe ser un único propietario/nombre, por ejemplo acme/website. |
| `connection.repository_not_listed` | 400 | That repository is not one of this connection's repositories. | Ese repositorio no es uno de los repositorios de esta conexión. |
| `connection.secret_required` | 400 | This connection needs a key or password. | Esta conexión necesita una clave o contraseña. |
| `connection.not_oauth` | 400 | This connection does not use OAuth. | Esta conexión no usa OAuth. |
| `connection.oauth_state_invalid` | 400 | This sign-in link is invalid or has expired. | Este enlace de inicio de sesión no es válido o ha caducado. |
| `connection.oauth_denied` | 400 | Access was not granted by the service. | El servicio no concedió el acceso. |
| `connection.host_not_allowed` | 403 | This connection's key cannot be sent to that address. Ask the connection's owner or an admin to allow it. | La clave de esta conexión no se puede enviar a esa dirección. Pide al dueño de la conexión o a un administrador que la permita. |
| `connection.hosts_admin_only` | 403 | Only the connection's creator or a workspace admin can change where its key may be sent. | Solo quien creó la conexión o un administrador del espacio de trabajo puede cambiar adónde se puede enviar su clave. |
| `connection.test_failed` | 422 | The connection test failed. | La prueba de la conexión falló. |
| `connection.use_forbidden` | 403 | You are not allowed to use this connection. | No tienes permiso para usar esta conexión. |
| `connection.not_assigned` | 403 | This secret is not assigned to this agent or workflow. Ask the secret's owner or an admin to assign it. | Este secreto no está asignado a este agente o flujo de trabajo. Pide al dueño del secreto o a un administrador que lo asigne. |
| `connection.assign_forbidden` | 403 | Only the secret's creator or a workspace admin, who may also edit that agent or workflow, can choose who may use it. | Solo quien creó el secreto o un administrador del espacio de trabajo, que además pueda editar ese agente o flujo de trabajo, puede elegir quién lo usa. |
| `connection.not_restricted` | 409 | Any agent or workflow may use this connection, so it takes no assignments. | Cualquier agente o flujo de trabajo puede usar esta conexión, así que no admite asignaciones. |
| `connection.assign_target_not_found` | 404 | That agent or workflow was not found. | No se encontró ese agente o flujo de trabajo. |
| `connection.enters_box_admin_only` | 403 | Only a workspace admin can let a connection enter the box. | Solo un administrador del espacio de trabajo puede permitir que una conexión entre en la caja. |
| `connection.mail_endpoint_invalid` | 400 | This mail server address, port or mailbox name is not one we can use. | Esta dirección, puerto o nombre de buzón del servidor de correo no es uno que podamos usar. |
| `connection.kind_cannot_enter_box` | 400 | This kind of connection is never given to the box. | Este tipo de conexión nunca se entrega a la caja. |
| `connection.enters_box_on_remote_runner` | 409 | A connection that enters the box cannot be used on a remote runner. | Una conexión que entra en la caja no se puede usar en un ejecutor remoto. |
| `connection.cannot_mint` | 409 | This connection cannot issue a short-lived token. | Esta conexión no puede emitir un token de corta duración. |
| `connection.needs_attention` | 409 | This connection needs attention: reconnect it or replace its key. | Esta conexión necesita atención: vuelve a conectarla o reemplaza su clave. |
| `oauth_app.not_found` | 404 | OAuth app not found. | No se encontró la aplicación OAuth. |
| `oauth_app.provider_unknown` | 400 | Unknown OAuth provider. | Proveedor OAuth desconocido. |
| `trust.root_not_found` | 404 | That trusted root is not pinned on this installation. | Esa raíz de confianza no está fijada en esta instalación. |
| `trust.root_already_pinned` | 409 | That root is already pinned. | Esa raíz ya está fijada. |
| `trust.publisher_not_found` | 404 | That publisher is not approved on this installation. | Ese editor no está aprobado en esta instalación. |

## 6. The fake

`FakeTools` (in `oaf-kernel`) implements `ToolCatalogue`, `Connections` and `ToolRunner` in memory, per `TenantContext.tenant_id`.

- Seeded with two built-in tools: `http.get` (`read`, no connection) and `email.send` (`write_act`, connection kind `smtp`, accepts an idempotency key, reconcile operation `email.find_sent`), each at schema version 1. `add_tool(descriptor)` registers more; `add_schema_version(tool_id, …)` adds a newer version.
- Connections hold a fake secret handle (`sec_fake…`), never a value. `set_test_outcome(connection_id, ok, reason)` scripts tests; `set_usable(connection_id, user_or_key, bool)` scripts `connection.use`.
- `ToolRunner.execute` returns results from `script_result(tool_id, input_match, result)`; `script_outcome_unknown(tool_id, as_result=False)` makes `execute` raise a timeout after recording the call, so callers can exercise "outcome unknown", and with `as_result=True` (amended 2026-11-28, OpenAgenticFramework#629) it **returns** `ToolResult(outcome_unknown=True, error=tool.outcome_unknown)` after recording the call, which is the other way a runner reports one; `script_reconcile(tool_id, outcome)`. Every call is recorded with its idempotency key for assertions. Results from tools with a connection or hosts carry `untrusted=True`.
- `prepare_box` accepts mounts whose digest is in `trusted_digests` and raises `package.signature_invalid` otherwise.
- `fail_next(operation, code)` makes the next call of `operation` raise that `ApiError` — any code in section 5, plus `auth.forbidden`.
- `approval_required` is the real kernel function, not faked.
- `set_trust(roots, approved, revoked)` sets what `get_trust_policy` returns; the default is one test root and the platform publisher.

## 7. Contract tests

Run against the fake, the in-process implementation and the HTTP adapter (rules.md 12).

- `test_find_tools_lists_builtin_and_tenant_tools`
- `test_find_tools_never_shows_another_tenants_imports`
- `test_describe_tool_returns_all_manifest_fields`
- `test_pin_tools_is_stable_after_newer_version_registered`
- `test_pin_tools_refuses_unknown_version`
- `test_newer_versions_offers_without_changing_pin`
- `test_install_refuses_bad_signature`
- `test_install_refuses_tampered_payload`
- `test_install_refuses_symlink_hardlink_device_and_dotdot_entries`
- `test_install_refuses_same_version_different_digest`
- `test_install_refuses_untrusted_publisher`
- `test_install_refuses_a_tool_that_shadows_a_builtin` (amended 2026-11-18, oaf-kernel#167) — `package.manifest_invalid`.
- `test_install_refuses_a_tool_owned_by_another_publisher` (amended 2026-11-18, oaf-kernel#167) — `package.manifest_invalid`.
- `test_install_runs_no_package_code`
- `test_prepare_box_refuses_digest_mismatch`
- `test_prepare_box_refuses_manifest_code_mismatch`
- `test_prepare_box_refuses_abi_mismatch`
- `test_execute_returns_tool_error_as_result_not_exception`
- `test_execute_returns_an_unknown_outcome_as_a_result_with_the_field` (amended 2026-11-28, OpenAgenticFramework#629) — the result carries `outcome_unknown=True` and `tool.outcome_unknown`, and no `output`.
- `test_a_result_refuses_the_unknown_outcome_field_without_its_code_and_the_code_without_the_field` (amended 2026-11-28, OpenAgenticFramework#629) — both ways round, and the field with an `output`.
- `test_execute_validates_input_and_output_schemas`
- `test_execute_passes_idempotency_key_when_tool_accepts_one`
- `test_execute_marks_outside_results_untrusted`
- `test_reconcile_raises_no_reconcile_when_manifest_names_none`
- `test_approval_required_by_default_for_write_act`
- `test_approval_off_is_overridden_after_untrusted_input`
- `test_safe_after_untrusted_keeps_approval_off`
- `test_read_tool_never_requires_approval`
- `test_mcp_refresh_creates_new_versions_and_keeps_old`
- `test_mcp_registration_refuses_private_loopback_link_local_metadata_and_internal_addresses` (R18)
- `test_mcp_refused_and_unreachable_answer_the_same_error` (R18)
- `test_platform_side_fetches_go_only_through_proxy_fetch` (MCP import and refresh, connection test, OAuth exchange and refresh; R18)
- `test_connection_never_returns_secret_value`
- `test_connection_create_stores_secret_through_vault`
- `test_check_usable_refuses_without_use_permission`
- `test_check_usable_refuses_a_connection_not_assigned_to_the_target` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_a_run_of_an_unassigned_target_gets_no_route_handle_or_mcp_secret` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_unassigning_refuses_the_running_runs_next_call` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_a_test_run_is_refused_an_unassigned_connection` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_the_target_is_read_from_the_run_scope_and_never_from_the_request` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_a_child_agents_use_is_decided_by_the_childs_own_assignment` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_an_assignment_does_not_replace_connection_use` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_an_unrestricted_connection_is_used_as_before` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_only_the_two_key_kinds_are_created_restricted` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_no_connection_is_restricted_before_every_process_enforces` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_are_refused_on_an_unrestricted_connection` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_only_the_creator_or_an_admin_who_may_edit_the_target_assigns` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_refuse_an_api_key` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_refuse_a_run` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_refuse_the_assistants_run_on_behalf_of_an_admin` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_refuse_a_delegation` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_refuse_a_job` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_refuse_an_approval_link` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_and_unassign_refuse_a_file_link` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_create_connection_refuses_assign_to_from_an_api_key_and_stores_nothing` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_a_refused_kind_learns_nothing_about_the_connection_or_target` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_first_use_is_recorded_on_the_checked_assignment_instance_only` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_assign_unassign_and_first_use_are_audited_once` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_another_tenants_target_or_connection_is_never_assigned` (amended 2026-11-29, OpenAgenticFramework#671)
- `test_see_settings_without_use_permission_is_refused_at_publish`
- `test_enters_box_needs_tenant_admin`
- `test_check_bindable_refuses_enters_box_on_remote_runner`
- `test_route_specs_carry_handles_not_values`
- `test_imap_smtp_route_specs_answer_both_mail_templates_brokered` (P4S-42) — one `MailRoute` per
  template, `brokered`, carrying the host, the `(port, tls)` pair, the username, the `sender` on
  `mail_send` and the mailbox list, and the M03 handle, never a value.
- `test_imap_smtp_mail_endpoint_refuses_a_port_or_host_outside_the_admitted_pairs` (P4S-42) — negative
  control: `143`, `25`, a port with the wrong TLS mode, a host that is not a plain DNS name and a
  mailbox name outside the character set, each `connection.mail_endpoint_invalid`, nothing stored.
- `test_imap_smtp_cannot_enter_the_box_and_is_bindable_on_a_remote_runner` (P4S-42) — negative control
  for the superseded P3S-4: `enters_box` is `connection.kind_cannot_enter_box`, and
  `check_bindable_on_runner` admits the kind for a remote target.
- `test_report_needs_attention_emits_event`
- `test_route_specs_name_auth_oauth_or_api_key_for_every_route` (amended 2026-11-20, oaf-runner#5)
- `test_route_spec_without_auth_does_not_validate` (amended 2026-11-20, oaf-runner#5) — the negative
  control of the field: there is no default, so a spec that omits it is a validation error.
- `test_oauth_callback_refuses_unknown_or_expired_state`
- `test_oauth_callback_state_is_single_use` (R28) — a replayed state is refused.
- `test_oauth_callback_credential_reaches_only_its_flows_secrets` (fix round 3) — another of the tenant's secrets, read or replaced, is `auth.forbidden`. Probed while the credential is live: after A39 consumes the flow and **before** the token store, through the harness step `oauth_consume` (amended 2026-11-19, oaf-kernel#187).
- `test_oauth_callback_credential_revoked_after_token_store` (fix round 3) — after the whole callback the credential reaches nothing; it runs on the fake too (amended 2026-11-19, oaf-kernel#187).
- `test_oauth_code_exchange_goes_through_proxy_in_oauth_exchange_mode_without_tenant_credential` (R28)
- `test_mcp_registration_refuses_connection_secret_for_host_outside_secret_hosts` (R29, N-I4)
- `test_builder_with_only_use_cannot_add_secret_host` (R29)
- `test_openapi_import_server_host_must_be_in_connection_secret_hosts` (R29, phase 4)
- API catalogue and imports as tools (amended 2026-11-27, OpenAgenticFramework#598, part B):
  `test_catalogue_ships_github_with_a_pinned_document_digest`,
  `test_catalogue_document_whose_digest_differs_is_refused_and_nothing_is_listed` (negative control),
  `test_catalogue_import_is_one_import_per_entry_and_connection_and_extends_its_operations`,
  `test_catalogue_import_of_a_public_operation_needs_no_connection`,
  `test_catalogue_import_of_a_private_operation_without_a_connection_is_connection_required`,
  `test_catalogue_entry_disabled_by_an_admin_is_hidden_and_refuses_import`,
  `test_catalogue_settings_refused_for_a_builder_an_api_key_and_a_run`,
  `test_catalogue_import_from_an_assistant_run_needs_its_approved_action_once`,
  `test_catalogue_import_retry_after_consume_finishes_without_a_second_approval`,
  `test_catalogue_import_refused_consume_imports_nothing` (negative control),
  `test_catalogue_import_already_used_action_of_another_request_imports_nothing` (negative control),
  `test_catalogue_import_retry_after_the_entry_changed_revision_or_digest_imports_nothing` (negative control),
  `test_catalogue_import_two_concurrent_calls_with_one_action_import_once` (step 3 locks the claim row and rechecks `claimed`; coordinator's approval of #602),
  `test_catalogue_import_extension_after_a_digest_change_is_refused_unless_it_names_every_held_operation` (negative control; coordinator's approval of #602),
  `test_approval_view_first_build_eligible_only_for_an_enabled_connection_free_read_only_import`,
  `test_imported_tool_descriptor_carries_its_http_call_and_document_digest`,
  `test_import_route_spec_names_only_the_runs_pinned_operations_of_that_import`,
  `test_import_route_refused_unless_the_connection_allows_imported_operations` (negative control),
  `test_import_route_and_executor_refuse_dot_segment_path_values` (negative control),
  `test_create_import_refuses_a_document_whose_digest_differs_from_the_preview` (negative control),
  `test_find_tools_matches_any_word_and_ranks_by_words_matched`,
  `test_find_tools_reads_keywords_and_a_plural_matches_its_singular`,
  `test_find_tools_with_general_lists_the_web_tools_on_the_first_page_after_a_full_page_of_matches`,
  `test_import_route_is_built_from_pinned_descriptors_not_the_imports_current_snapshot`.
- The web tools (amended 2026-11-27, OpenAgenticFramework#598, part A; run in `oaf-box`):
  `test_web_tools_refuse_an_ip_literal_before_any_request`,
  `test_web_tools_refuse_a_host_not_in_allowed_hosts_naming_the_host`,
  `test_web_fetch_follows_a_redirect_to_an_allowed_host_through_its_own_route`,
  `test_web_fetch_refuses_a_redirect_to_a_host_not_allowed_and_never_contacts_it` (negative control),
  `test_http_request_never_follows_a_redirect`,
  `test_web_tools_stop_at_their_size_and_time_caps`,
  `test_http_request_json_body_sets_content_type_and_refuses_both_body_and_json`,
  `test_web_tool_results_are_untrusted_success_or_error`.
- `test_trust_policy_defaults_to_own_root_and_platform_publisher` (R15)
- `test_trust_changes_need_operator_and_are_audited_in_installation_stream` (R15, R5)
- `test_revocation_list_is_root_signed_and_refuses_revoked_key` (R15)
- `test_oauth_refresh_runs_as_job_credential` (R6)
- `test_due_oauth_refreshes_enqueue_one_job_per_expiring_connection` (R6)
- `test_get_connection_accepts_watcher_job_credential` (R6)
- `test_job_credential_admitted_only_on_listed_tables` (ruling of 2026-10-29)
- `test_assistant_run_credential_lists_tools_and_connections_only_within_allowed_operations` (R20)
- `test_every_change_is_audited`
- `test_tool_and_connection_errors_have_en_and_es`

The runner's two connection operations, in their own suite `M05RunnerConnectionAttentionSuite`
(amended 2026-11-20, oaf-runner#5):

- `test_runner_report_needs_attention_marks_the_connection_and_emits_one_event` — and marking a
  connection that already needs attention emits no second event, so M13 raises one alert.
- `test_runner_report_needs_attention_of_a_connection_the_run_does_not_use_is_not_found`
- `test_runner_report_needs_attention_admits_only_a_run_credential`
- `test_runner_request_token_refresh_answers_refreshed_and_stores_the_new_token`
- `test_runner_request_token_refresh_twice_in_one_run_is_already_asked_with_no_provider_call` — the
  second ask comes from a different broker process, so the bound is read from `last_refresh_run`
  and not from anything the caller holds.
- `test_runner_request_token_refresh_failure_marks_refresh_failed_and_answers_failed`
- `test_runner_request_token_refresh_of_a_connection_already_needing_attention_makes_no_provider_call`
- `test_runner_request_token_refresh_never_answers_a_token`

## 8. Phase

| Phase | Delivers |
|---|---|
| 2 (slice 2) | Amended 2026-11-11, S10-1, S10-2: the `github_token` connection kind (one repository, two route templates, delivery `brokered`) with `createConnection`, `getConnection`, `listConnections`, `deleteConnection`, `get_connection`, `check_usable` and `route_specs`; the static built-in catalogue of four tools (`find_tools`, `describe_tool`, `pin_tools`); the four tools in `oaf-box` (`ToolRunner.execute` only). Everything else stays phase 3 |
| 2 (slices 3 and 4) | Amended 2026-11-12, S30-5, S30-6: the catalogue's two more tools, `github.get_pull_request_files` (`read`) and `github.post_pull_request_review` (`write_act`, a `COMMENT` review carrying the verdict line and the run's marker, reconciled inline by own login), both in `oaf-box` with untrusted results; the `github_api` route's four more exact entries and the `{number}` placeholder. Everything else stays phase 3 and phase 6 |
| 3 | Everything above except as below: the trust policy (own root, platform publisher, operator approvals and pins; ruling R15), built-in tools (signed by the platform key), `python` extension runtime and install, MCP-server import, connections with OAuth (the tenant's own app only, amended 2026-11-13, P3S-2) and key kinds, tests, needs-attention, route specs for the broker, approval rule, in-box tool library. Exit check: an agent uses a tool through a connection without its secret in any log. |
| 4 | OpenAPI import (node kinds at the end of phase 4 include OpenAPI-imported tools, 6.8). |
| 4 (OpenAgenticFramework#598) | Part B first: the API catalogue (GitHub), catalogue and document imports runnable in a box (the descriptor's HTTP call, the import route), the Tools screen's *Add an API*, tool search by words and keywords. Part A after it: the web tools' limits and redirects, a JSON body on `http.request`. |
| 5 | Per-buyer OAuth app (6.14) with M14 installations; M14 consumes `get_trust_policy` for bundles and its curated catalogue (ruling R15). |
| later | `mcp-stdio` extension runtime, when M05 schedules it (ADR 0002). |

## Handed to other contracts

- **Turning approval off per tool, and "safe after untrusted input"** (6.5): these are settings of a tool's use in an agent (M06) or a workflow node (M08); each stores and audits its own setting and shows it on the profile. M05 owns only the rule (`approval_required`).
- **Waiting for an approval, the pending action, and approving it by UI, API, MCP or chat** (6.5): M09 (pending actions), M13 (chat-message approvals).
- **Marking untrusted input in the trace** (6.5): M09 records it, M07 engines report it (8.1). M05 supplies `ToolResult.untrusted`.
- **The ledger** (6.10, ADR 0013): M09. M05 declares `accepts_idempotency_key` and `reconcile_operation` and runs reconcile when asked.
- **The run-facing "fresh minted token" endpoint** (6.3, secrets that expire during a run): M03, which calls `mint_spec`.
- **The broker, its routes, the credential-free route kind** (ADR 0019, ADR 0002 rule 11): M10, which calls `route_specs`.

## Open questions

1. ~~**Who may install extensions**~~ **Resolved 2026-11-13 (P3S-3, plan Gap 8):** installation scope, by the **operator only**, in phase 3; a tenant-scope install answers `auth.forbidden`. The contract keeps both scopes so tenant scope can open later without a schema change.
4. ~~**A buyer with no users and a platform-hosted connection page** (6.12)~~ **Resolved 2026-11-13 (P3S-6, audit G39):** through the installation's hosted link from the operator's installation flow, which carries no tenant credential of its own; there is no self-service route for a userless buyer in phase 3. P5-5b proves it. (The callback's credential, the first half of this question, was already decided: ruling R28, section 3.)
5. ~~**Deleting a connection that published versions bound.**~~ **Resolved 2026-11-13 (P3S-7, plan Gap 12):** allowed, with a plain warning that published agents using it will fail with "connection needs attention". The screen does **not** list the bound versions: M05 cannot know them without reading M06, and a later M06 lookup can add the names without reopening this.
6. ~~**Removing an extension package version** while published versions pin it~~ **Resolved 2026-11-13 (P3S-8, plan Gap 25):** no operation in phase 3, because published pins must stay valid. A bad version stays installed; revoking its key stops new runs from using it.

Owners: 1, 4, 5, 6 — all resolved at phase 3 start (2026-11-13), rulings P3S-3, P3S-6, P3S-7, P3S-8.

**Resolved in the cross-check (2026-10-29):** trust policy before phase 5 (was OQ 2) — ruling R15, M5
owns it from phase 3; sharing data for `connection.use` (was OQ 7) — M01 keeps creator and shares
(`register_resource`) and reads them itself; non-run event transport (was OQ 8) — ruling R10.

**Resolved in fix round 1 (2026-10-29):** where the MCP `tools/list` snapshot is fetched (was OQ 3) —
platform side through `M10.proxy_fetch` (ruling R18), with a generic error; which connections are due
for an OAuth refresh — `oaf.enqueue_due_oauth_refreshes()`; who owns an LLM provider's route — M04
(rulings R3, R22), so `connection_kinds` lists no LLM provider.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A19 (`oaf.enqueue_oauth_refresh(uuid)`), A39 (`m05_tools.consume_oauth_flow(text)`, the OAuth-callback
  definer, R28), A82 (`oaf.enqueue_due_oauth_refreshes()`), A76 and A77 (M5's own `read_outbox` and
  `enqueue_event_job`, R38), A95 and A96 (`oaf.mint_bound_job_credential`,
  `oaf.oauth_flow_binding(uuid)`; fix round 3). M05 consumes no events.
- **C:** C5 (tables admitting `job`: `connections`, `oauth_apps`, `outbox`), C14 (the trust policy from
  phase 3, R15), C22 (its operator endpoints, moved from M14's `/v1/installation-admin/…`, under
  `/v1/operator/…`), C17 (`run (on-behalf-of)` on the operations the assistant's tools call, R20), C42 (every
  outbound call through `M10.proxy_fetch`, R18); fix round 2: C53 (per-module event definers), C57 (the
  OAuth exchange mode, R28), C58 (a connection's `secret_hosts`, R29); fix round 3: C67 (the
  callback's bound job credential); phase 3 start: C77 (tenant OAuth apps only, P3S-2), C78 (the
  `ActionSpec`s and operator-only extension install, P3S-3), C79 (`imap_smtp` injection-only, P3S-4),
  C80 (an imported MCP tool's effect and `read_tools`, P3S-5); phase 6: C87 (the `github_app`
  connection kind, mintable and repository-scoped, G1 and G4); C102 (the MCP route's method set and
  `tools/call` tool-name rule, oaf-runner#86); phase 5 start: C109 (M12's own MCP server, whose tool
  set includes four of this module's read operations, and the two MCP namespaces); C103 (the broker's OAuth 401 rule:
  `report_connection_needs_attention`, `request_token_refresh` and `RouteSpec.auth`, oaf-runner#5); C104 (the `mail` route kind and `imap_smtp` brokered,
  superseding C79, OpenAgenticFramework#382).

## Slice 2 amendments (2026-11-11, S10)

Written by OpenAgenticFramework#253 for slice 2, ahead of phase 3 Task 0; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Slice 2*.

1. Section 2 *Slice 2 subset*: the `github_token` connection kind, its `repository` setting and its two
   route templates with exact allowlists (S10-1).
2. Section 2 *Slice 2 subset*: the static built-in catalogue of four tools and `package=None` pins (S10-2).
3. Section 5: `connection.repository_invalid`, `tool.path_outside_workspace`, `tool.file_too_large`,
   `git.push_failed`, `git.nothing_to_commit`, `github.forbidden`, `github.not_found`,
   `github.validation_failed` (S10-7).
4. Section 8: the slice 2 subset.

## Slices 3 and 4 amendments (2026-11-12, S30)

Written by OpenAgenticFramework#267 for slices 3 and 4, ahead of phase 6 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Slices 3 and 4*.

1. Section 2 *Slices 3 and 4 additions*: the tools `github.get_pull_request_files` and
   `github.post_pull_request_review`, their inputs, outputs and size caps, the verdict line, the run's
   marker and the inline reconcile by own login; both always untrusted (S30-5).
2. Section 2 *Slices 3 and 4 additions*: the `github_api` route's four more exact entries, `GET /user`
   among them, and the `{number}` placeholder (S30-6).
3. Section 5: `github.review_failed` (S30-8).
4. Section 8: the slices 3 and 4 subset.

## Phase 3 start amendments (2026-11-13, P3S)

Written by [glue#75](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/75) from the
phase 3 plan's Gaps section. Rulings P3S-2 to P3S-8 in [`../rulings.md`](../rulings.md) *Phase 3 start*;
README entries C77 to C80. Open questions 1, 4, 5 and 6 are closed above by the same rulings.

1. **OAuth: tenant apps only in phase 3** (section 3 *Connections*; section 8 row 3; P3S-2, C77, audit
   G14). `oauth_app` accepts `tenant` for every provider, Google and GitHub included. `platform` answers
   the existing `oauth_app.not_found` (section 5), because no table or setting holds a platform app's
   client secret and phase 3 does not invent an installation-wide OAuth store. The per-buyer app stays
   phase 5. Each tenant therefore registers its own Google and GitHub app; the 15-minute path needs no
   connection, so the exit check above is unaffected. The platform-hosted app's future is the maintainer decision
   D3, recorded in section 6 row 38 of [`../README.md`](../README.md).
2. **Permission declarations** (section 3; P3S-3, C78). The `ActionSpec`s for this module and M06:
   **viewer** reads; **builder** edits, publishes and manages shared connections; **operator** runs;
   **admin** for `enters_box`, OAuth apps and lock takeover. This follows design 6.1's role table and
   6.12's curated default rather than adding a role.
3. **Who installs an extension** (section 3 *Extension packages*; P3S-3, C78). Installation scope, the
   operator alone, in phase 3; a tenant-scope install answers `auth.forbidden`. Both scopes stay in the
   contract so tenant scope can open later without a schema change. Closes OQ 1.
4. ~~**Connection kind `imap_smtp` is injection-only**~~ **Superseded 2026-11-20
   (OpenAgenticFramework#382, ruling P4S-42): the kind is `brokered`** — see *Amendments (2026-11-20,
   OpenAgenticFramework#382)* below. As ruled here (sections 2, 3; P3S-4, C79): the broker carries HTTP
   only, so an IMAP/SMTP password cannot be brokered and must enter the box (design 6.3 way 3); the kind
   therefore requires the tenant admin's `enters_box` marking
   (`connection.enters_box_admin_only`), says so on the screen that sets it, is not mintable, and is
   refused on remote runners through the existing `check_bindable` rule and
   `connection.enters_box_on_remote_runner` (ADR 0017 point 12). No new error code. A tenant wanting
   email without injection uses Gmail, which is OAuth and brokered. The first clause stopped being true
   when M10 gained mail routes, and the password never worked in a box anyway: the box has no route off
   its own network except the broker.
5. **The effect of an imported MCP tool** (section 3 *MCP servers*; P3S-5, C80). An imported tool takes
   effect **`write_act`** unless the builder marks it `read` at registration, through an additive
   `read_tools` on `registerMcpServer` naming the tools to admit as reads. MCP annotations stay
   untrusted and are never the source of an effect. No imported tool carries a reconcile check, so an
   unknown outcome waits for a person instead of being retried automatically
   (`tool.no_reconcile`). Approval on by default is the safe side of design 6.5; the cost is more
   prompts for a read-only server until the builder marks it.

## Phase 6 amendments (2026-11-13, P6)

Written by [glue#91](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/91) from the
phase 6 plan's Gaps section, for the build-now subset: the GitHub App connection kind and its minted
routes. Rulings G1 and G4; README entry C87. The remote-runner, Kubernetes, M14 and template
amendments of that plan are **not** here and are still owed.

1. **Connection kind `github_app`** (sections 1, 2, 3, 5; G1, G4, C87). A second shipped
   `connection_kinds` row beside `github_token`. It is the **mintable** form: nothing long-lived enters
   the box, and the broker injects an installation token made per run for **one** repository.

   | Field | Value |
   |---|---|
   | auth method | `github_app` (new) |
   | secret | M3 kind `key_value`, exactly two fields, `app_id` and `private_key` (write-only, never returned) |
   | non-secret settings | `installation_id`; `repositories`, a list of `owner/name` with **at least one** entry, each spelled as `github_token`'s `repository` is (owner and name each 1–100 of `A-Z a-z 0-9 - _ .`, name not `.` or `..`, no `.git` suffix); a bad spelling is `connection.repository_invalid`, and a repository asked for that is not on the list is `connection.repository_not_listed` |
   | `secret_hosts` | `["api.github.com", "github.com"]` |
   | delivery | **`minted`** (6.3 way 2); mintable, so `mint_spec` answers a `GitHubAppMint` rather than `connection.cannot_mint`; cannot enter the box |
   | route templates | `github_api` and `github_git`, below |

   | Template | Upstream | Injection | Allowed, exactly (method, path under `/c/<route>`, query) |
   |---|---|---|---|
   | `github_api` | `https://api.github.com` | header `Authorization`, scheme `Bearer`, encoding `raw` | paths under `/repos/{repository}/` only. `/repos/{repository}` itself is **refused**, and so is `/search/issues` |
   | `github_git` | `https://github.com` | header `Authorization`, encoding `basic_x_access_token` (`Basic base64("x-access-token:" + token)`) | `GET /{repository}.git/info/refs`; `POST /{repository}.git/git-upload-pack`; `POST /{repository}.git/git-receive-pack` |

   Both encodings already exist for `github_token`, so nothing new is invented in the injection layer.

   **`{repository}` is the run's, not the connection's**, and that is the difference that matters. A
   `github_token` connection names one repository, so its routes are fixed when the connection is made.
   A `github_app` connection may list many, and the one a run may touch is chosen at run start and
   recorded on the run (M09's `git_binding`). So `RouteSpec` gains a scope:

   - **`RouteSpec.delivery` gains `minted`** beside `brokered`, naming where the credential comes from.
   - **`RouteSpec.scope: {repository, branch_prefix} | None`** — the one repository this route admits for
     this run, and the ref prefix a push may touch. `None` keeps every existing route exactly as it is.

   **`MintSpec` gains the variant `GitHubAppMint(app_secret_id, installation_id, repository,
   permissions: dict[str, Literal["read","write"]], token_url)`.** It carries a secret **handle**, never a
   value: the App's private key stays in M3 and the JWT is signed there (M03 *Phase 6 amendments*).

   `createConnection` for `github_app` takes `settings: {installation_id, repositories}` beside
   `secret: {app_id, private_key}`. `connection.kind_not_found` and `connection.secret_required` keep
   their meaning.

2. **Error codes, and the six that are not added** (section 5; G1). Three codes are new here:
   `connection.repository_not_listed` (400), `github.rate_limited` (429) and
   `git.repository_not_permitted` (403).

   The phase 6 plan also lists `github.not_found`, `github.forbidden`, `github.validation_failed` and
   `git.push_failed` for the GitHub tools. **All four were already in this contract's section 5** and are
   not added again; `git.checkout_failed` is already M07's and `broker.git_ref_refused` already M10's.
   The kernel's catalogues are one flat namespace, so a code defined twice can only have one text — the
   collision `glue#280` records for `webhook.not_found`. `git.push_failed` is the one worth naming: the
   plan lists it under M07's engine codes, and **it is defined here**, so M07 cites it rather than
   restating it.

   `git.repository_not_permitted` is defined **once, here**, and cited by M07, following the way
   `git.checkout_failed` is defined in M07 and cited by M10. It is the answer when a tool or an engine
   asks for a repository the run is not bound to — the box-side refusal, where
   `broker.git_ref_refused` is the broker's and `run.git_repository_not_allowed` is M09's refusal before
   the run ever claims.

## Amendments (2026-11-16, oaf-api#27)

1. A96's binding definer lives in the `oaf` schema (see M01 *Amendments (2026-11-16, oaf-api#27)*);
   owner and execute list unchanged.

## Amendments (2026-11-18, oaf-kernel#167 and oaf-box#24)

1. **Tool namespace and collisions** (section 3 *Extension packages*; oaf-kernel#167 ruling 8). Tools
   are `<publisher>.…`, `oaf` exempt; a collision with a built-in, with another publisher's tool or with
   a registered schema version of other contents is `package.manifest_invalid`. Section 7 gains the two
   install tests above.
2. **Extraction limits** (section 3; oaf-kernel#167 review round 1): the kernel's `ExtractLimits`
   defaults, refused as `package.entry_refused`.
3. **Every supplied signature must verify** (section 3; oaf-kernel#167 ruling 4).
4. **Where certificates come from** (section 2 `PackageMount`; oaf-box#24 ruling 1). `PackageMount`
   gains `certificate_objects`, and the runner mounts the certificates beside the signatures as `*.cert`
   in `/oaf/packages/<64 hex>/`. Install takes and stores them with the signatures. The additive kernel
   field and the runner side (oaf-runner, P3-2e) follow this text.

## Amendments (2026-11-19, oaf-kernel#185)

M10's `start_box` mounts each package the box names, with its trust root, but `ToolsInternalV1`
declared neither read for `oaf-runner`, so production refused every spec with packages
(`box.package_unavailable`).

1. **`ToolsInternalV1.package_mounts`**: `PackageMountsRequest(packages: list[PackagePin])`, 1 to 64
   packages, each with its identity digest and named once, answered with `PackageMounts(mounts)`, one
   `CertifiedPackageMount` per package asked. Caller `runner`, kind `run`, not mutating. Every package
   must equal one of the caller's own run's pins (`M09.get_run_pins` under the forwarded credential),
   digest included, and be installed; anything else (another run's or tenant's pin, the same name and
   version under another digest, a package not installed) is `package.not_found`, one answer for all of
   them, and nothing is answered for the rest. The listener takes `PackagePin`s because that is what the
   runner holds (`BoxSpec.packages`, `RunPins.packages`); the in-process form keeps its tool pins.
2. **`ToolsInternalV1.get_trust_policy`**: `TrustPolicyQuery()` answered with `TrustRoot`. Caller
   `runner`, **no credential**: the adapter refuses a call that forwards one.
3. **Every handle a listener mount carries is one M18 can fetch** (review round 1): the archive is
   the package's identity digest, and each signature and certificate is `sha256:` and the hex of its
   bytes (oaf-api#466 ruling 6). `CertifiedPackageMount` refuses any other form, and an archive handle
   other than the identity digest.
4. **`PackageMount.certificate_objects`** is in the kernel (item 4 of the 2026-11-18 amendments),
   empty by default so earlier mounts validate. `CertifiedPackageMount` requires at least one, matching
   oaf-api's `StoredPackageMount` and oaf-runner's local subclass, which both retire in favour of it.
5. **Section 6**: `FakeToolsInternal` over `FakeTools` and a stand-in for `M09.get_run_pins`; the fake's
   install records the certificates' handles as `sha256:` and the hex of their bytes (oaf-api#466 ruling
   6). **Section 7** gains six names in their own suite (`M05RunnerPackagesSuite`):
   `test_runner_package_mounts_of_its_run_pins_carry_certificates`,
   `test_runner_package_not_pinned_by_its_run_is_not_found`,
   `test_runner_package_pinned_under_another_digest_is_not_found`,
   `test_runner_package_pinned_in_another_tenant_is_not_found`,
   `test_runner_package_mounts_admit_only_a_run_credential`,
   `test_runner_trust_policy_takes_no_credential`. The flow across M05 and M18 is M10's
   `RunnerBoxStartSuite` (M10 *Amendments (2026-11-19, oaf-kernel#185)* item 5).

## Amendments (2026-11-19, oaf-kernel#187)

oaf-api#474 (OAuth connections and refresh) stopped at three kernel gaps; two are M05's.

1. **Route templates for the OAuth kinds may use `{id}`** (M10 *Amendments (2026-11-19,
   oaf-kernel#187)* item 1): one raw path segment of 1 to 255 of `A-Z a-z 0-9 - _ . @`, never `.`,
   `..` or a segment holding `..`, never `/` or `%`, matched per request by the broker. So `gmail`,
   `google_calendar` and `github_oauth` can carry exact `AllowedRequest`s such as
   `GET /gmail/v1/users/me/messages/{id}` or `GET /calendar/v3/calendars/{id}/events/{id}`, with `{id}`
   left in the path by `route_specs` exactly as `{number}` is. A tool that fills an `{id}` from its
   input checks it with the kernel's `id_segment_valid` and answers `tool.input_invalid` otherwise.
   Like `{number}`, it is a whole segment only. Which entries each OAuth kind ships is `oaf-api`'s
   catalogue row, not this amendment.
2. **The token refresh's fetch** (`refresh_access_token`, ruling R6): `M10.proxy_fetch` with route kind
   `oauth`, from `oaf-api` under the refresh job's bound `job` credential, one POST to the token endpoint
   recorded for the connection, no redirect (M10 *Amendments (2026-11-19, oaf-kernel#187)* item 2). The
   refresh token travels in the form body, which is never logged; the client secret in the form or as
   `injected_headers.authorization` (`client_secret_basic`).
3. **The two OAuth callback names no longer contradict** (section 7). The reach test probed the
   callback's bound credential after the callback, which had already spent it at the token store,
   while the revocation test required it spent there. The reach test now probes it after A39 consumes
   the flow and before the code exchange, through a new harness step, **`oauth_consume(state)`**: A39
   alone, answering the bound credential (`OAuthCallback`), exchanging and storing nothing; the flow is
   consumed, so a callback with the same state is refused. It also checks the credential is still live
   after its refusals. The revocation test is unchanged. The fake spends the credential at the store,
   so `test_oauth_callback_credential_revoked_after_token_store` leaves `REAL_ONLY` and one
   implementation passes both.
4. **What `oaf-api` must add with its pin bump**: `oauth_consume` on its `M05ToolsHarness` (A39's
   consume and bind, no exchange or store), and both OAuth callback names on again with 0 skipped; the
   two token requests through `RunnerInternalV1.oauth_exchange` and `proxy_fetch` route kind `oauth`
   (retiring `UnwiredTokenEndpoint`); and the OAuth kinds' route templates in its catalogue, using
   `{id}` where a path names a resource.


## Amendments (2026-11-19, oaf-kernel#192)

oaf-runner#77 binds one broker route per MCP server a run pins, named by the server id
(`mcps_<32 hex>`, read by the box as `OAF_ROUTE_MCPS_<ID>`, oaf-box#27). Nothing served the server's
endpoint or its credential to the runner, so every such route was refused.

1. **`ToolsInternalV1.mcp_server_route`**: `McpServerRouteRequest(server_id)` answered with
   `McpServerRoute(server_id, base_url, inject_header?, inject_scheme?, inject_encoding?, secret_field?)`.
   Caller `runner`, kind `run`, not mutating, `returns_secret` false. The server must be the forwarded
   credential's tenant's, not deleted, and pinned by the run's own version (a tool `<server_id>.<name>`
   among its frozen definition's pins). Anything else (unknown, deleted, another tenant's, not pinned)
   is `mcp_server.not_found`, one answer for all. `Connections.mcp_server_route(ctx, server_id)` is the
   in-process form.
2. **What the answer carries.** `base_url` is the endpoint exactly as registered (`https`). The
   injection fields are set only when the server has a connection **and** the endpoint's host is in that
   connection's `secret_hosts` (R29), and they place the secret as the connection kind's own test
   request does (oaf-api#473 ruling 6). Header, encoding and secret field come together: each is null
   exactly when nothing is injected, and a route that injects nothing names no scheme either. Never a value and never a secret handle: the broker reads the
   secret from `M03.credential_for_broker` with `mcp_server_id` (M03 *Amendments (2026-11-19,
   oaf-kernel#192)*).
3. **The broker's use** (M10, oaf-runner#77): only `POST` to `base_url`, sent as registered, address
   check route kind `mcp`, the secret injected at the broker and never in the box. This is the route's
   shape only: which JSON-RPC methods a run may send on it, and how a `tools/call` is matched to a
   pin, are M10 section 3 *MCP routes* (amended 2026-11-19, oaf-runner#86; restated in *Amendments
   (2026-11-19, oaf-runner#86)* below).
4. **Section 6**: `FakeTools.pin_run_tools(tenant_id, run_id, tool_ids)`, pins keyed by tenant and run
   (a run of another tenant with the same run id inherits none), and `mcp_server_route` (the injection
   is the connection kind's first route template's); `FakeToolsInternal.mcp_server_route`. **Section 7**
   gains five names in their own suite (`M05RunnerMcpSuite`):
   `test_runner_mcp_route_of_a_pinned_server_is_its_registered_endpoint`,
   `test_runner_mcp_route_injects_only_for_a_host_in_secret_hosts`,
   `test_runner_mcp_server_not_pinned_by_its_run_is_not_found`,
   `test_runner_mcp_server_of_another_tenant_is_not_found`,
   `test_runner_mcp_route_admits_only_a_run_credential`.
5. **What `oaf-api` must add with its pin bump**: `mcp_server_route` on its M05 listener (it mounts
   `ToolsInternalV1`, and `mount_internal` needs every operation), and an `M05RunnerMcpSuite` harness
   as service `runner` with 0 skipped.
6. **A registered server's endpoint is immutable** (oaf-api#499). `url` and `connection_id` of an
   `mcp_servers` row never change under its id: no application login holds `UPDATE` on either column,
   and a trigger refuses the change from every role, the owner included (pinned in the guard
   manifest). A new endpoint is a new registration, so a new id, which no published version pins. This
   is what binds the host a route was answered with to the host the server's secret is later released
   for, since `BrokerCredential` names the server and no host (M03 *Amendments (2026-11-19,
   oaf-kernel#192)* point 1).
7. **What M3 asks M5 in process**: the connection whose secret the route injects **and the host the
   route sends to** (the host of `base_url`), under the same checks as the route, or none.

## Amendments (2026-11-19, oaf-runner#86)

oaf-runner#86 builds the broker's per-tool check on an MCP route. The rules live in M10 section 3
*The broker*, **MCP routes**; they are restated here because the second one is a rule about M05's
pins, and a reader of M05 who follows *Amendments (2026-11-19, oaf-kernel#192)* point 3 would
otherwise take the route's shape for the whole rule.

1. **The method set.** The broker parses the body of every `POST` to a pinned MCP server: one
   JSON-RPC 2.0 request object, strict UTF-8 JSON, no duplicate keys, no `NaN` and no `Infinity`.
   `initialize`, `notifications/initialized`, `tools/list` and `ping` are admitted with no pinned tool
   (protocol and listing methods, no tool side effect); `tools/call` is admitted only when it names a
   pinned tool (point 2); a batch, an encoded body and anything that does not parse as one request
   object are refused 403 `broker.request_form_refused`; every method that parses and is not one of
   the above is refused 403 `broker.path_refused`. So a run
   can list a pinned server's tools and call the ones its own version pinned, and nothing else — a
   server's `resources/*` and `prompts/*` are not reachable from a box.
2. **The tool name is the pin's id segment.** A `tools/call` is admitted only when `params.name` is,
   byte for byte, the id segment of a tool the run pins on that server (`<server_id>.<segment>` among
   the frozen definition's pins — the same pins *Amendments (2026-11-19, oaf-kernel#192)* point 1
   reads to answer the route at all). Anything else is 403 `broker.path_refused`, and the broker
   normalises nothing.
3. **A `ToolPin` carries the oaf-api segment, not the snapshot's published MCP name.** So a tool
   published under a name that differs from its segment — published as `Get-Issue`, pinned as
   `get_issue` — cannot be called from a box at all, because the only name the broker will match is
   the segment. **The follow-up** this names: an M05 amendment that carries each pinned tool's
   **published name**, either on `ToolPin` or on `McpServerRoute` (point 1), taken from the
   `mcp_snapshots` row the tool version came from; after it lands the broker matches `params.name`
   against that published name and the segment only names the pin. It is not part of this amendment.
   Nothing in the box or the broker may stand in for it by re-deriving a name from the segment: the
   published name is data from the snapshot, not a transformation of the pin.
4. Nothing else in M05 changes: no new operation, model, event, error code or section 7 name. The
   broker's new cases are M10 section 7's `test_mcp_route_…` names.

## Amendments (2026-11-20, oaf-runner#5)

oaf-runner#5 part 2 is an OAuth connection the provider **revokes** mid-run. The broker met the
provider's 401 and had nothing to do with it: no way to mark the connection, no way to ask for one
refresh, and no way to tell an OAuth route from an API-key route — so a revoked Gmail connection
looked exactly like a tool returning 401, every call in the run met the same refusal, nobody was
told, and a box that retried asked the provider again for as long as the run lasted. These two
operations and one route field are what that path needs. The compose-level test of the whole path
(a provider stub that revokes mid-run, the one alert, the box's refusal) is **glue's**, in the
phase 3 exit run; this amendment is the contract it will read.

```python
@contract(module="m05", major=1)
class ToolsInternalV1(Protocol):            # the two operations this amendment adds
    async def report_connection_needs_attention(self, request: ReportNeedsAttention) -> None: ...
    async def request_token_refresh(self, request: RequestTokenRefresh) -> TokenRefreshOutcome: ...
```

1. **`ToolsInternalV1.report_connection_needs_attention`**: `ReportNeedsAttention(connection_id,
   reason_code)` answered with nothing. Caller `runner`, kind `run`, mutating (idempotency key
   required), `returns_secret` false. The subject must be a **connection the run uses**: one the
   forwarded run credential's own run is bound to (`RunScope`, the same bound set the broker's
   routes come from). A connection of another tenant, one the run does not use, and an unknown id
   are all
   `connection.not_found`, one answer for every one of them, and nothing is marked. `reason_code` is
   `revoked` only: the broker is the one caller that can tell a refused credential it has just
   refreshed from one that expired, and the other two codes belong to the halves that can see them
   (`refresh_failed` to the refresh, `test_failed` to the connection test). The in-process form is
   the existing `Connections.report_needs_attention`, whose section 2 docstring now carries the rule
   both forms keep: the mark is **idempotent on the status**, so a connection already
   `needs_attention` is not marked again and **emits no second event**, and M13 raises the one alert
   (M13 section 4) however many halves reported the same failure.
2. **`ToolsInternalV1.request_token_refresh`**: `RequestTokenRefresh(connection_id)` answered with
   `TokenRefreshOutcome(outcome, reason_key)`, where `outcome` is `refreshed`, `already_asked` or
   `failed`. Caller `runner`, kind `run`, mutating (idempotency key required), `returns_secret`
   **false**: the answer names an outcome and **never returns a token**, so the broker's fresh
   credential still comes from `M03.credential_for_broker` and the box never sees either. The same
   subject and the same single refusal as point 1 — a connection the run uses, and
   `connection.not_found` for a connection the run is not bound to, another tenant's, or an unknown
   id. A connection whose kind is not OAuth is `connection.not_oauth`, and one already
   `needs_attention` answers `failed` with reason key
   `needs_attention` and makes **no provider call and no second mark**. The provider is asked
   **once per connection per run**: M05 records the asking run in the connection's `last_refresh_run`
   (section 1) and answers `already_asked` to every later ask of the same run without touching the
   provider. The bound is M05's on purpose — a count kept in the broker process resets when the run
   gets a new box or the broker restarts, which is exactly the shape of gap that lets a looping box
   hammer a provider. The refresh itself is the existing `refresh_access_token` work under
   `oaf.enqueue_oauth_refresh`'s rules (ruling R6): the token request goes through
   `M10.proxy_fetch` route kind `oauth` and the new token is written with
   `M03.replace_secret_value`, and a refresh that the provider refuses marks the connection
   `refresh_failed` and emits the event, exactly as the scheduled refresh does today. So each reason
   code has **one reporter per reason** and the broker reports nothing of its own for a failed
   refresh.
3. **`RouteSpec.auth`: `Literal["oauth", "api_key"]`, required, with no default** (section 2
   `route_specs`; M10's `UpstreamRoute.auth` carries the same value). It names what a 401 on the
   route means, which is the one thing the broker cannot work out for itself. `oauth` for a route
   whose credential is a stored OAuth access token — the kind's auth method is `oauth` and its
   delivery is `brokered`: `gmail`, `google_calendar`, `github_oauth`. `api_key` for every other
   brokered route, `github_token` among them, and for the **minted** `github_app` routes, where a
   401 is a question about **re-minting** the installation token (`M03.mint_for_run`) and not about
   an OAuth refresh; re-minting on a 401 is **not** decided here, and a third value is what a later
   amendment would add for it rather than this field quietly standing in. `imap_smtp` never reaches
   the broker at all. **The field is required and additive-with-a-default was refused**: a default
   of `api_key` would silently opt every OAuth connection out of the refresh, which is the defect
   this amendment exists to fix and one whose only symptom is a connection nobody marks; a default
   of `oauth` would ask the provider for a refresh on a pasted key. The cost is that every place
   that builds a `RouteSpec` or an `UpstreamRoute` is updated with the kernel bump — `oaf-api`'s
   catalogue, the fakes, and the slice 2 route tests — which is a compile-time list, not a silence.
4. **Section 6**: `FakeTools.request_token_refresh`, with
   `fake.script_refresh_outcome(connection_id, outcome)` and the once-per-run record, so a second
   ask in one run answers `already_asked` from the fake as it does from the real one;
   `report_needs_attention` on the fake is idempotent and records one event; `FakeToolsInternal`
   gains both operations. Every seeded route spec carries an `auth` value, and the fake refuses one
   that does not.
5. **Section 7** gains the two route-field names above and eight in their own suite
   (`M05RunnerConnectionAttentionSuite`):
   `test_runner_report_needs_attention_marks_the_connection_and_emits_one_event`,
   `test_runner_report_needs_attention_of_a_connection_the_run_does_not_use_is_not_found`,
   `test_runner_report_needs_attention_admits_only_a_run_credential`,
   `test_runner_request_token_refresh_answers_refreshed_and_stores_the_new_token`,
   `test_runner_request_token_refresh_twice_in_one_run_is_already_asked_with_no_provider_call`,
   `test_runner_request_token_refresh_failure_marks_refresh_failed_and_answers_failed`,
   `test_runner_request_token_refresh_of_a_connection_already_needing_attention_makes_no_provider_call`,
   `test_runner_request_token_refresh_never_answers_a_token`.
6. **No new error code, no new event and no new definer.** `connection.not_found`,
   `connection.not_oauth` and `connection.needs_attention` are section 5's already;
   `tools.connection.needs_attention` already carries `connection_id` and the `revoked` reason code
   (section 4); the refresh keeps `oaf.enqueue_oauth_refresh(uuid)` (A19).
7. **What `oaf-api` must add with its pin bump**: both operations on its M05 listener (it mounts
   `ToolsInternalV1`, and `mount_internal` needs every operation), the `last_refresh_run` column and
   its write inside the refresh's transaction, `auth` on every row of its connection-kind catalogue,
   and an `M05RunnerConnectionAttentionSuite` harness as service `runner` with 0 skipped.

## Amendments (2026-11-20, OpenAgenticFramework#382)

M10 gained a `mail` broker route kind (M10 section 3 *Mail routes*, *Amendments (2026-11-20,
OpenAgenticFramework#382)*; ruling P4S-42), so the connection kind `imap_smtp` is **brokered** and its
two route templates are M05's to answer. Nothing specified the kind's own fields before this, which is
the second reason the email built-ins could not work: `route_specs` had nothing to answer with.

1. **Connection kind `imap_smtp`**, spelled out as `github_token` is (section 2 *Slice 2 subset*).

   | Field | Value |
   |---|---|
   | auth method | `api_key` (a mailbox password or a provider's app password) |
   | secret | M3 kind `key_value`, exactly one field, `password` (write-only, never returned) |
   | non-secret settings | `imap_host` and `smtp_host`, each a plain lowercase DNS name; `imap_port` (`993`) and `smtp_port` (`465` or `587`); `username`; `sender`, the address every message is sent from (default `username` when it is an address, and required when it is not); `mailboxes`, 1 to 10 names, each 1 to 255 of `A-Z a-z 0-9 - _ . @` (default `["INBOX", "Sent"]`) |
   | `secret_hosts` | `[imap_host, smtp_host]`, set from those two settings at create; changed only by the connection's creator or a tenant admin, as every kind's is (ruling R29) |
   | delivery | **`brokered`** (6.3 way 1); not mintable (`mint_spec` answers `connection.cannot_mint`); **cannot enter the box** (`connection.kind_cannot_enter_box`) |
   | route templates | `mail_read` (IMAP) and `mail_send` (SMTP), below |

   | Template | Upstream | Credential | Allowed, exactly |
   |---|---|---|---|
   | `mail_read` | `imap_host`:`imap_port`, TLS `implicit` | `password` as the password of `username` in `LOGIN`, placed by the broker | `GET /mailboxes/{id}/messages`; `GET /mailboxes/{id}/messages/{number}`; `POST /mailboxes/{id}/messages/{number}/seen` |
   | `mail_send` | `smtp_host`:`smtp_port`, TLS `implicit` on `465`, `starttls` on `587` | `password` in `AUTH PLAIN`, placed by the broker | `POST /messages` |

   `route_specs` answers one `RouteSpec` per (connection, template), named `<connection_id>.mail_read`
   and `<connection_id>.mail_send`, `delivery` `brokered`, `auth` `api_key`, carrying the host, port,
   TLS mode, `username`, the `sender` (on `mail_send` only; M10's `MAIL FROM` is built from it), the
   M03 secret field and the `mailboxes` list instead of a base URL and an injection rule — never a value and never a handle the box could use. The broker reads them through its own
   `ConnectionRoutes.connection_route` port, which answers these two templates as a `MailRoute` rather
   than an `UpstreamRoute` (M10 section 3 *Mail routes*). Every rule about what
   those requests may carry, what the broker sends upstream, the TLS requirement and the caps is M10's,
   in **M10 section 3 *Mail routes***, and is not restated here. A host, port, TLS pair, username,
   `sender` that is not one address (printable ASCII, no `CR`, `LF`, comma, `<` or `>`) or mailbox
   name outside the sets above is `connection.mail_endpoint_invalid` (section 5) at create or
   update, and nothing is stored.

2. **Ruling P3S-4 is superseded** (its point 4 in *Phase 3 start amendments (2026-11-13, P3S)* now says
   so). Its reason was that the **broker carries HTTP only**, which stopped being true when M10 gained
   mail routes. So:
   - the kind is `brokered`, not injected, and the mailbox password never enters a box;
   - it needs no `enters_box` marking and no longer admits one: `updateConnection` answers the existing
     `connection.kind_cannot_enter_box`, and no new code is added;
   - `check_bindable_on_runner` no longer refuses it for a remote target, so
     `connection.enters_box_on_remote_runner` is not this kind's answer any more. The code keeps its
     meaning for the kinds that do enter a box.
   - The old path was never usable: injection put the password in the box, and the box still had no
     route to the mail server, which is why the built-ins answered `platform.unavailable` rather than
     failing to authenticate. Nothing is migrated, because nothing worked.
3. **Section 7** gains three names, two of them negative controls:
   `test_imap_smtp_route_specs_answer_both_mail_templates_brokered`,
   `test_imap_smtp_mail_endpoint_refuses_a_port_or_host_outside_the_admitted_pairs` and
   `test_imap_smtp_cannot_enter_the_box_and_is_bindable_on_a_remote_runner`.
4. **A follow-up, named and not changed here**: section 6's seeded fake built-in `email.send` names
   connection kind `smtp`, which no `connection_kinds` row defines; the phase 3 catalogue's kind is
   `imap_smtp`. That seed is phase 1 text and changing it moves a fake every module's tests use, so it
   belongs in the task that rewrites the email built-ins (`oaf-box`), not in this amendment.
5. **What `oaf-api` must add** with its pin bump: the `imap_smtp` row in its `connection_kinds`
   catalogue with the settings and both route templates, the `MailRoute` answers from `route_specs`,
   `connection.mail_endpoint_invalid`, and the three section 7 names with 0 skipped.

## Amendments (2026-11-20, oaf-orchestrator#6)

Section 1 says built-in tool packages are `installation_packages` rows (ADR 0002 rule 9), but nothing
installed one: `oaf/builtin` is carried in oaf-box's images and verified at image build and box start,
and M18's `builtin_package` kind has no writer. The meta assistant's tools (M15 section 3, *The
`oaf/assistant` package*) must reach the assistant's box through a run's pins, which only an installed
package can be.

1. **Platform packages are installed packages.** `oaf/builtin` and `oaf/assistant`, publisher `oaf`,
   are `installation_packages` rows at scope installation, installed with this module's install
   verification (ADR 0002 rule 4, no package code run) against the pinned platform root, and stored as
   any installed package is: the archive under `extension_archive` by identity digest, signatures and
   certificates under `extension_signature`. So `package_mounts`, `ToolsInternalV1.package_mounts` and the
   runner's object fetch serve them with no new path.
2. **Who installs them.** The release's install step, on the maintenance path (ADR 0006 rule 8), at
   setup and at each upgrade, from the signed packages of oaf-box's release, refusing a package whose
   version or identity digest is not the one the release names. An operator's
   `installExtensionPackage` of a newer platform package version is the same install and is allowed; an
   older or same version under another digest is `package.version_conflict` as for any package. Tenant
   scope never holds a platform package.
3. **`pin_tools` admits M15's in-process call** under an assistant run's own credential, for tools of
   `oaf/assistant` only (section 2's caller table), so M15 can pin the assistant's tools to the stored
   copy at the run's first definition.
4. **An installation whose release names no platform root** (`release.yaml`'s all-zero
   `platform_root_fingerprint`, until glue#77) cannot verify either package, so it stores neither: the
   assistant's claim is then `platform.unavailable`, as for an agent pinning a package that is not
   installed.

## Amendments (2026-11-27, OpenAgenticFramework#598)

**Who is affected, and why now.** The beta tester asked the assistant for an agent that reports the
GitHub stars of every public repository of an organisation, and it answered that no tool could do
it: no agent could call a public web API it had no hand-written tool for, and the assistant's tool
search did not surface the web tools that did exist. **Owner decision (the maintainer, 2026-11-27,
OpenAgenticFramework#598): both. B is the base; A is the fallback.** The two parts below are
independent and are built in that order; part A changes nothing part B needs.

**Where each part runs.** M05's registry, catalogue, imports and route specs: `oaf-api`. Imported
tools and the web tools: `oaf-box` (the in-box tool library), never `oaf-api`. Every outbound
request from a box: the broker (`oaf-runner`), under M10's address check (ruling R18). The agent's
allowed hosts: M06 (`oaf-api`). The assistant's tools: M15 (`oaf/assistant`, `oaf-box`).

### Part B: an API becomes tools

**B1. What exists, and what is missing.** `oaf-api` already parses an OpenAPI description into one
tool per chosen operation (oaf-api#66: `parse_document`, tools named `<opi id>.<operation>`,
immutable snapshots, the document bounded to 4 MiB and every `$ref` local). Nothing **runs** one: the
box library runs built-ins, packages and MCP tools only, no route reaches an imported tool's host,
and no screen and no assistant tool reach the import. Part B adds the catalogue, the run path, the
screen's operations and the search.

**B2. The catalogue: what is stored, and how it is pinned.**

- **Table `api_catalogue`** (installation; section 1): `slug` (`github`), `title`, `description`,
  `keywords` (at most 16 lowercase words, used by search, B7), `server_host` (`api.github.com`),
  `upstream` (the published description it was cut from and that description's version),
  **`document_digest`** (`sha256:` of the exact bytes of the shipped document), `operations` (the
  curated list: operation key, method, path, summary, effect, `needs_connection`),
  `connection_kinds` (the kinds whose secret may be sent: `github_token` for GitHub) and
  `default_enabled`. Written only by `oaf-api`'s migrate step from files shipped inside `oaf-api`
  (one entry file and one document per slug); nothing is fetched at run time, so no catalogue
  document passes through `M10.proxy_fetch` at all. **At start `oaf-api` recomputes each shipped
  document's digest; an entry whose document does not hash to its `document_digest` is not
  listed** and the start logs which (fail closed: a catalogue that cannot prove what it ships
  ships nothing). Changing an entry or its document is a reviewed `oaf-api` change carrying the new
  digest.
- **GitHub's document is a curated subset**, cut from GitHub's published OpenAPI description at a
  named version and trimmed to the listed operations and the components they use. The full
  description is about 11 MB, past the import's 4 MiB bound, and nearly all of it is not needed.
  The first list is read-only (`GET`, effect `read`), every operation `needs_connection` false
  because GitHub serves public data without a credential: `orgs/get`, `repos/list-for-org`,
  `repos/list-for-user`, `repos/get`, `repos/list-languages`, `repos/list-contributors`,
  `repos/list-tags`, `repos/list-releases`, `repos/get-latest-release`, `search/repositories`,
  `issues/list-for-repo`, `pulls/list`, `users/get-by-username`,
  `activity/list-stargazers-for-repo`. With a connection the same calls also see what its token
  can see. Write operations are a later, separate entry change; when one is added it is
  `write_act` and gated like any write tool (`approval_required`).
- **Table `api_catalogue_settings`** (tenant): `slug`, `enabled`, `revision`, `changed_by`,
  `changed_at`. No row means the entry's `default_enabled`. GitHub ships `default_enabled = true`:
  that is what *trusted by default* means here (B6).
- **Pins.** Every import row records `catalogue_entry` (the slug, or null for a document import)
  and the **`document_digest`** of the bytes it parsed; every snapshot records the digest it was
  taken from; and `ToolDescriptor` gains `document_digest` and `catalogue_entry` (both null for every
  other source), which is how M06 tells a catalogue tool from a document import at publish. Tool
  versions are immutable (the existing trigger), so a pin never moves: a release that ships a new
  catalogue digest changes nothing already pinned. The workspace's import is re-read only when
  someone imports or chooses operations again; an operation whose descriptor changed then registers
  the next schema version, which `newer_versions` offers and never applies (6.15). **After the
  shipped digest changed, an extension is refused** (`openapi_import.document_changed`) unless the
  request names every operation the import already holds: a full re-import, whose approval card
  lists every operation and so every one that changed, so an extension never registers a changed
  descriptor for an operation nobody approved (coordinator's approval of #602).

**B3. Importing from the catalogue** (`importApiFromCatalogue`).

- **One import per entry and connection.** A workspace holds at most one import per (`slug`,
  `connection_id` or none). A second import of the same pair adds the chosen operations to it (a new
  snapshot of the union), so the assistant asking twice, or two builders, never makes two sets of
  the same tools. Tool ids stay `<opi id>.<operation key>`.
- **Operations** must be keys of the entry's list (`openapi_import.unknown_operation`). The document
  is the shipped copy, parsed by the same `parse_document` with the same bounds.
- **Public vs connection-backed.** With no `connection_id`, only operations with
  `needs_connection = false` may be chosen (`api_catalogue.connection_required` otherwise), and the
  tools carry `connection_kind = null`. With one, the caller must hold `connection.use` on it, its
  kind must be one of the entry's `connection_kinds` (`api_catalogue.connection_required` names the
  kinds otherwise), the entry's `server_host` must be in its `secret_hosts` (R29,
  `connection.host_not_allowed`) and the connection must allow imported operations (below,
  `connection.imports_not_allowed`).
- **`connections.allows_imported_operations`** (bool, default false; section 1's `connections`
  row gains it). A connection kind's own routes admit exact paths only (a `github_token` reaches
  its one repository's pull requests and issues). An import route (B5) admits whatever operations
  an import pins, under that connection's secret, which is a wider use of the key than its creator
  agreed to. So it is off until the connection's **creator or a tenant admin** turns it on
  (`updateConnection`, `connection.hosts_admin_only` for anyone else, as for `secret_hosts`), and
  turning it off removes every import route of that connection at the next run start.
- **Disabled.** An entry the workspace turned off answers `api_catalogue.entry_disabled`.
- **Who may add an API.** A new action **`openapi_import.manage`**: `min_role = builder`, not
  `job_ok`, `run_scope = "none"` (so a run reaches it only as the assistant's `run (on-behalf-of)`
  through its `allowed_operations`, R20). It covers `createOpenApiImport`,
  `setOpenApiImportOperations`, `deleteOpenApiImport`, `previewOpenApiDocument` and
  `importApiFromCatalogue`, and replaces `oaf-api`'s interim reuse of `mcp_server.manage`. Turning an
  entry on or off is a new action **`api_catalogue.manage`**: `min_role = admin`, **session only**
  (an API key, a delegation, a `job` and every `run` are `auth.forbidden`), audited as
  `tools.api_catalogue.entry_updated` with `before` and `after` `{enabled}`.
- **From the assistant.** `importApiFromCatalogue` from `run (on-behalf-of)` requires
  `approved_action_id`. M05 uses it up through `M09.consume_approved_action` with
  `ConfirmedCall(operation_id = "importApiFromCatalogue", target_kind = "api_catalogue_entry",
  target_id = slug, revision = the entry's settings revision)` and the content hash below; a missing,
  unapproved, used or changed action is M09's code (`pending_action.not_approved`,
  `pending_action.already_used`, `pending_action.changed_since_approval`) and nothing is imported.
  The card and its approval rule are M15's (M15 *Amendments (2026-11-27,
  OpenAgenticFramework#598)*).
- **A lost answer never loses the approval, and nothing is imported without one.** M09 is another
  process, so the consume and the import cannot be one transaction. They are made idempotent on the
  action id instead, through a claim row `catalogue_import_claims` (tenant: `approved_action_id`
  unique, `content_hash`, `created_by_run`, `settings_revision` and `document_digest` (the entry's,
  as the approval confirmed them), `state` `claimed` | `done`, `openapi_import_id`, at):
  1. **Claim** (one transaction, row locked): no row writes one, `claimed`. A row with another
     `content_hash` is `pending_action.changed_since_approval`, and a row whose `created_by_run` is
     not the calling run is `pending_action.already_used` (an approval is bound to the run that
     asked for it, R14). **Before any step, and again before step 3**, the entry's current
     settings revision and shipped `document_digest` must equal the claim's (and the entry must be
     enabled); otherwise the claim is deleted unless `done`, and the call answers
     `pending_action.changed_since_approval` (or `api_catalogue.entry_disabled`): an entry turned off
     and on again, or re-shipped under a new digest, between the consume and a retry never imports
     the old approval's view. A `done` row with the same hash and run answers its import as it is, with no second consume and no new snapshot: the retry of a call
     whose answer was lost.
  2. **Consume** with `M09.consume_approved_action`. Any refusal other than
     `pending_action.already_used` deletes a row this call wrote and answers that refusal; nothing is
     imported. On `pending_action.already_used`, the refusal alone proves nothing about **this**
     request, so M05 reads the action with `M09.get_pending_action` under the same run credential and
     goes on to step 3 **only if** it was created by this run, its `confirms` is
     `importApiFromCatalogue` on this slug **at the claim's `settings_revision`**, and its stored
     `content_hash` equals this claim's hash (which covers `document_digest`).
     `consume_approved_action` only ever uses an action whose hash matches the call, so such an
     action was used for exactly this request by an earlier attempt that failed before step 3, and
     re-importing it changes nothing. Otherwise the row this call wrote is deleted and the call
     answers `pending_action.already_used`; nothing is imported.
  3. **Import** (one transaction, which **locks the claim row `FOR UPDATE` and rechecks it is still
     `claimed`**, so two concurrent calls with one action end with exactly one import): the import of B3 (the union of operations, so doing it twice gives
     the same snapshot) and the claim row set `done` with the import's id, together.

  So a retry with the same action id and the same request re-imports to the same result, and a
  failure between steps 2 and 3 is finished by the next try instead of needing a second card.
  Section 7 names both cases.
- **`approval_view` for an import** (R26). `ApiCatalogue` (section 2) has
  `approval_view(ctx, slug, revision, body) -> CatalogueImportView`, M06's `ApprovalView` shape
  plus one field: `content_hash` (one kernel function, `catalogue_import_hash`)
  is the `sha256` of the canonical JSON of `{slug, document_digest, operations (sorted),
  connection_id, for_target_id}` (`for_target_id`: the agent or workflow the assistant is adding the
  API for, or null), and `first_build_eligible` is true exactly when the entry is enabled, there is
  no `connection_id` and every chosen operation is `read` with `needs_connection` false (M09 reads it
  for the first-build rule, M09 *Amendments (2026-11-27, OpenAgenticFramework#598)*). The confirmed
  call recomputes the hash from its own request (`for_target_id` included, so it must send the same
  value call 1 named), so a call for another target, or one that drops the target, is
  `pending_action.changed_since_approval`; and `diff` lists the API's title and host, each operation's method, path and
  summary, and the connection's name or *no connection: public data only*. M09 calls it at the
  creation of an `assistant_change` whose `target_kind` is `api_catalogue_entry` (M09 *Amendments
  (2026-11-27, OpenAgenticFramework#598)*).

**B4. Document imports and the screen.** The Tools screen gains **Add an API** (M16), with two ways
in: *From the catalogue* (`listApiCatalogue`, `getApiCatalogueEntry`, then
`importApiFromCatalogue`) and *From a description* (a URL or an uploaded file:
`previewOpenApiDocument` lists the operations with the same parse and bounds, answers the
`document_digest` of the bytes it parsed and stores nothing, the person picks, then
`createOpenApiImport`, which takes `document_url` beside `document_file_id` as `oaf-api` already
parses it). **Creation is bound to what was previewed**: `createOpenApiImport` **requires**
`expected_digest` (the preview's), from every client and not only the screen, and refuses with `openapi_import.document_changed`
when the bytes it fetched or read hash to anything else, before anything is stored; the same holds for
`setOpenApiImportOperations`. So a description that changes between preview and import (a URL
serving other content the second time) cannot import operations, hosts or effects the person never
saw. A description named by URL is fetched through
`M10.proxy_fetch` as today. **The assistant never imports from a URL or a file**: a description is
outside input a person chose, and only a catalogue entry, curated and pinned by digest, is the
assistant's to add.

**B5. Running an imported tool in a box.**

- **The descriptor carries the call.** `ToolDescriptor` gains `http_call: HttpCall | None`, set for
  source `openapi` only: `method`, `path` (the template, `{name}` placeholders), `server_host`,
  `parameters` (`[(name, in: path | query | header, required)]`) and `body` (`none` | `json`), the
  `CallSpec` `oaf-api` already stores. Null for every other source.
- **The box library gains an OpenAPI executor** beside the MCP one: it builds the request from the
  input's `path`, `query`, `header` and `body` groups (each path value percent-encoded as exactly one
  segment on a credential-free route, and held to `{id}`'s set on an import route, below), sends it on the route below with the broker token as its only credential, follows no
  redirect, and returns `{status, body}` (JSON when the answer is JSON, else text), the body cut at
  1 MiB with `truncated`. Any status the service answers is a result, as for `http.*`; only a broker
  refusal or no answer is a `ToolResult.error`. One call may take 60 s. Results are always
  `untrusted` (the descriptor has `hosts`, so M9 marks them too).
- **Connection-backed: an import route.** For each connection the run binds, `route_specs` also
  answers one `RouteSpec` per OpenAPI import that names that connection **and** has at least one
  tool pinned by the run's frozen definition. **The route is built from the pinned tool versions,
  never from the import's current state**: its upstream is the `http_call.server_host` of those
  pinned descriptors (they must all name one host, or no route is answered), and its allowlist is
  their `http_call`s, so a later snapshot of the same import (an extended operation list, a new
  catalogue digest, a re-read description) changes nothing a running or published version reaches.
  Name `<connection_id>.<opi id>`, upstream `https://<server_host>`, the connection kind's
  injection, `delivery` `brokered`, `auth` the kind's, and an allowlist of **exactly the pinned
  operations**: method, path with each `{name}` written as
  M10's existing `{id}` placeholder (one raw segment of `A-Z a-z 0-9 - _ . @`, nothing
  percent-encoded, and **never `.`, `..` or a segment containing `..`**, so no dot segment an
  upstream or an intermediary could normalise ever reaches it with the injected secret. **The
  broker already enforces this**, which is why M10 needs no change: M10 section 3, *The `{id}`
  placeholder* (amended 2026-11-19, oaf-kernel#187), reads *"It matches exactly one raw path segment
  of 1 to 255 characters of `A-Z a-z 0-9 - _ . @`, and never `.`, `..` or a segment containing
  `..`"*, *"compared before any percent-decoding through the one kernel matcher
  (`allowed_path_matches`, which holds the rule as `id_segment_valid`)"*, and *"So `a%2Fb`, `%2e%2e`,
  `a..b`, `a/b`, an empty segment and 256 characters are `broker.path_refused`"*. A box that calls the
  route directly therefore gets `broker.path_refused`), and query keys exactly the operation's declared query
  parameters. A path value outside that set cannot be sent on this route, and the executor answers
  `tool.input_invalid` before sending (GitHub's owner, repository and user names are inside it).
  The executor refuses a `.` or `..` path value, or one containing `..`, on **every** route, the
  credential-free one included, the same way.
  It is answered only while `allows_imported_operations` is true and that pinned `server_host` is in
  `secret_hosts`; otherwise there is no route and the tool's call is
  `broker.destination_not_bound`. The secret is placed by the broker from M3 as for every
  connection route; nothing new reaches M3 or the box.
- **Public: the credential-free route.** A tool with no connection is sent on `free.<server_host>`,
  the route M10 binds for each host of the engine spec's `allowed_hosts`. A catalogue entry's host
  goes in the version's `catalogue_hosts` at publish, which M9 adds to that list and the box library
  hands only to that entry's tools (M06 *Amendments (2026-11-27, OpenAgenticFramework#598)*); a
  document import's host must be one the builder allowed, or publish refuses.

**B6. "Trusted by default", and how an admin removes it.** For an enabled catalogue entry: the
builder adds no allowed host for its public tools (M06 adds the entry's host at publish), and no
egress allowlist entry is needed, because `api.github.com` resolves to public addresses that M10's
address check admits. **No egress default is added by this amendment**: the egress allowlist only
admits private or platform ranges for a tenant and route kind (ruling R30), and a trusted public
API needs none. A tenant admin turns the entry off with `updateApiCatalogueEntrySettings`: it leaves
search and the assistant's catalogue, `importApiFromCatalogue` refuses it, and M06 refuses to
publish a version that pins its tools. **Versions already published keep running as pinned**, as
every published pin does (P3S-8); turning an entry off is not a stop button, and the settings
screen says so beside the toggle. **Turning an entry off withdraws the curated tools and their
default trust, not the host itself**: as the issue's own check requires, the same request then falls
back to part A, and a web tool reaches `api.github.com` only once the host is in the agent's allowed
hosts, which a person approves on the test-run or publish card (M06 rule 7). An admin who wants a
host unreachable stops the agents that allow it; a workspace-wide host deny list is not part of this
design.

**B7. Tool search.** `ToolQuery.q` (at most 200 characters) is split into words (lowercased, split
on anything not a letter or digit, words of one character dropped, a trailing `s` dropped from a
word of four or more on both sides, so `repos` matches `repo` and `stars` matches `star`). A tool
matches when **any** word is found in its id, name, description or **`keywords`**
(`ToolDescriptor.keywords`, new: at most 16 lowercase words of at most 32 characters, from the
package manifest, or for an imported tool from its catalogue entry and the operation's tags), and
results are ordered by the number of distinct words matched, then by the catalogue order. The old
rule was one substring of the whole query, so *"list an organisation's repositories with their
stars"* matched nothing. `listTools` gains `with_general` (bool, default false): when true, the
general web tools of part A (`web.fetch`, `http.get`, `http.request`) are added after the matches
when they did not match, in a separate `general` list on the **first page** of the answer (the kernel's `ToolList`) (never
inside `items`, so a full page of matches cannot push them out), each with `ToolSummary.general =
true`; a caller that searches always sees the fallback. `listApiCatalogue` applies the same word rule to entries.

**B8. Kernel, fake and repositories.** `oaf-kernel`: `ToolDescriptor.http_call`, `.document_digest`
and `.keywords`; `HttpCall`; `ToolQuery.with_general` and the word rule as one function both the fake
and `oaf-api` call; `ApiCatalogueEntry`; the two actions; the section 5 codes; `FakeTools` gains
`add_catalogue_entry(entry, document)` and `set_catalogue_enabled(slug, on)`. `oaf-api`: the two
tables, the shipped GitHub entry, the four endpoints, `previewOpenApiDocument`, `approval_view`, the
import route specs, `allows_imported_operations`. `oaf-box`: the OpenAPI executor. `oaf-ui`: Add an
API. Section 7 names them.

### Part A: the web tools, as the fallback

**A1. They exist.** `oaf/builtin` already ships `web.fetch` (read: one page as text), `http.get`
(read) and `http.request` (write/act, never retried after an unknown outcome), reaching only the
agent's allowed hosts through their credential-free routes `free.<host>` (C41), and `http.*` also a
path under an HTTP connection's route. The beta tester's assistant found `web.fetch` with
`tools.describe` and a test run used it. **Part A extends these three; it adds no `http.request`
of its own** (the name is taken by the existing tool). Checked against the issue's list:

| Required | Today | Change |
|---|---|---|
| methods | `web.fetch`, `http.get`: `GET`; `http.request`: `POST`, `PUT`, `PATCH`, `DELETE` | none; no `HEAD`, `OPTIONS`, `CONNECT` or `TRACE` |
| headers, JSON or text body | headers (at most 32, each at most 8 KiB; `Authorization`, `Cookie`, `Proxy-Authorization`, `Host` refused); `body` as text, at most 1 MiB | `http.request` schema version 2 adds `json` (any JSON value, at most 1 MiB serialised), exclusive with `body` (`tool.input_invalid` for both), sending `content-type: application/json` unless the input sets one |
| only the agent's allowed hosts | a host with no `free.<host>` route is `broker.destination_not_bound` | the same check, answered `tool.host_not_allowed` naming the host, so the agent and the assistant can say which host to add |
| and the egress allowlist | the broker's address check admits a private range only through an `egress_allowlist` entry for this tenant and route kind `credential_free` (R30) | none; no default entry (B6) |
| no private, loopback or link-local address after resolution | the broker resolves once, refuses any private, loopback, link-local, metadata, CGNAT or platform address and connects only to the address it checked (M10, R18) | an IP literal in the URL is refused in the box first, `tool.address_literal`, before anything is sent; a name that resolves to a refused address stays the broker's `broker.upstream_refused` |
| no redirect off the list | no redirect is followed; a 3xx is returned without its `Location` | `web.fetch` and `http.get` follow at most 5 (below); `http.request` still follows none |
| bounded time and size | 60 s per request; response read at most 4 MiB, `web.fetch` page 2 MiB and 200,000 characters of text, `http.*` body 1 MiB | 60 s for the **whole call**, every redirect included; sizes unchanged |
| responses untrusted | the box marks a result untrusted when a route was given | always untrusted, success or error, also judged by M9 (below) |

**A2. Redirects.** `web.fetch` and `http.get` follow a `301`, `302`, `303`, `307` or `308`, at most 5
in one call. The `Location`, resolved against the URL of the hop that returned it, must be `http`
or `https` with no user, password, port or fragment and a host that is a plain DNS name whose
`free.<host>` route the box was given; each hop is then **a new request on that host's own route**,
so the broker runs its address check on the hop's resolved address exactly as on the first. Each hop
is a `GET` with no body, and the input's headers are dropped when the host changes. A `Location`
that fails any of this, an IP literal, and a sixth redirect are `tool.redirect_refused`, and the
refused hop is never contacted. `http.request` follows none: the status comes back and the
`Location` does not.

**A3. Untrusted, judged by the platform.** The kernel's `UNTRUSTED_RESULT_TOOLS` gains `web.fetch`,
`http.get`, `http.request` and `rss.read`. Their descriptors cannot carry `hosts` (an agent's hosts
are not the manifest's), so M9's rule "a pinned tool with a connection or hosts" did not reach them
and only the engine's own report marked their results; M9 now also reads this set (M09 *Amendments
(2026-11-27, OpenAgenticFramework#598)*).

**A4. Found by search.** The manifest gives `web.fetch` the description *"Reads a web page, or a
public web API's JSON or text answer, from one of the agent's allowed hosts"* and `http.get` *"Calls
a web API with GET …"*, and keywords to both (`web`, `page`, `website`, `url`, `http`, `api`,
`rest`, `json`, `fetch`, `download`, `read`), so B7's word search finds them for *read a web page* or
*call an API*, and `with_general` lists them whatever the words were.

**A5. What the assistant does with them.** When no imported or catalogue tool fits, it adds a web
tool and the host it needs to the agent's draft (M06 and M15 amendments of the same date); the
host's first use goes through the person's test-run or publish card, which lists the hosts.

**A6. Repositories.** `oaf-box`: the redirect rule, the two box refusals, `json`, the descriptions
and keywords. `oaf-kernel`: the three codes, the set. No `oaf-api`, broker or schema change.

## Amendments (2026-11-28, OpenAgenticFramework#629)

Follow-up to OpenAgenticFramework#627. A write whose outcome the in-box runner could not establish
came back as an ordinary error result: the error carried a message telling the model "the platform may
have saved this; check before retrying", and nothing else said so. The caller holding the ledger entry
(M07 rule 4) therefore recorded it `failed`, the call counted as settled, and an identical write
proposed next turn got a fresh item, a fresh key and M9's `proceed` — a second write. **The only guard
between a saved write and its duplicate was a sentence addressed to the model**, which nothing enforces
and nothing can test.

So the runner says it in a field, not in prose.

1. **`ToolResult.outcome_unknown: bool`**, default `false` (section 2). The runner dispatched the call
   and could not establish whether its effect happened. What counts is the runner's judgement, not the
   caller's: a call that timed out, a 5xx answer, an answer that could not be read. It is **the one
   thing a caller reads** to tell this from a failure; no caller matches the error's message, and no
   caller matches a substring of it.
2. **The field and the code are one fact.** It is admitted only with an error whose code is
   `tool.outcome_unknown`, and the kernel's model refuses each without the other, in both directions,
   and refuses it with an `output`. What that buys: a runner — or a fake — that sets one and not the
   other does not hand its caller a result that reads as a settled failure, because the refusal happens
   where the result is built, inside the box, and a raise out of `execute` is the path the caller
   already treats as an unknown outcome (M07 rule 4). The unsafe spelling fails safe.
3. **`tool.outcome_unknown`** (section 5, status 502), with `en` and `es` messages. It replaces nothing:
   before this amendment such a result carried whatever code the failure had, which is why a caller
   could only read the message.
4. **A read tool never sets it.** An unknown outcome is a question about an effect. The kernel's model
   cannot hold this one — a `ToolResult` does not carry the tool's effect class — so it is a rule on the
   runner, and a caller holding no ledger entry reads such a result as the plain error it carries.
5. **The fake** (section 6): `script_outcome_unknown(tool_id, as_result=False)` keeps raising a timeout,
   so every existing test is unchanged; `as_result=True` makes `execute` return the result instead.
   Both paths must be scriptable or M07's rule has no test that can fail — the raise was already
   handled correctly, and it is the returned result that was not.
6. **Section 7** gains `test_execute_returns_an_unknown_outcome_as_a_result_with_the_field` and
   `test_a_result_refuses_the_unknown_outcome_field_without_its_code_and_the_code_without_the_field`.
7. **The kernel** (to the coordinator): the field on `ToolResult` with that validator, the code and its
   `en`/`es` messages, the fake's `as_result` seam, the two section 7 names. **Repositories:** `oaf-box`
   returns the new result where its executor returned a plain error for an unknown outcome;
   `oaf-engines` reads the field (M07 *Amendments (2026-11-28, OpenAgenticFramework#629)*). No
   `oaf-api`, broker or schema change.

## Amendments (2026-11-29, OpenAgenticFramework#671)

Beta tester, 2026-11-29: "we should need a way to assign that secrets to an agent or workflow, so it
get able to use it." This is **slice 1**: a workflow step that names a connection works end to end
(M09 amendment of this date), and a secret is usable only by the agents and workflows it is assigned
to. A secret is a connection, in the one store, with the one broker path. What is **not** in slice 1,
and what happens meanwhile, is item 10.

1. **Which connections.** Connections of kind `http_api_key` and `http_bearer` **created from release 2
   of item 9** are **restricted** (`assignment_required = true`). Every existing connection, and every
   connection of another kind, is **unrestricted**: it works exactly as before and needs no assignment.
   Nothing changes a connection from one to the other in slice 1. A connector watcher polls `github_token` and
   `gmail` connections only, and a minted or injected secret is never one of the two kinds, so neither
   meets a restricted connection.
2. **An assignment** says one agent or workflow may use one restricted connection:
   `AssignmentTarget = {target_kind: "agent" | "workflow", target_id}`. It names the agent or workflow,
   not a version: every version, test run and rollback of it. A copy or an import has another id and
   starts with none. A run is decided by its **own** definition, so a child agent by its own
   assignment, never its caller's. Table `connection_assignments`: key (`tenant_id`, `connection_id`, `target_kind`, `target_id`), `id` (`asg_…`, new at every insert, so a removal and a
   new assignment of the same pair are two instances), `assigned_by`, `assigned_at`, `first_used_run`,
   `first_used_at`; a foreign key to `connections` with delete cascade. ADR 0014's wall; a `delegation` neither reads nor
   writes it; a `run` reads it and sets the two first-use columns only. Ids are never reused, so a row
   of a deleted agent grants nothing.
3. **It only narrows.** A use needs everything it needs today (the publisher's `connection.use`, the
   version's `bound_connection_ids`, `secret_hosts`, `limits`) and the assignment. An assignment grants
   a person nothing.
4. **Enforced by M05 on every use.** Under a `run` credential M05 reads the definition of the
   credential's own run from `M01.run_scope` (`version_ref`: `agent:<id>:<…>` or `workflow:<id>:<…>`;
   any other shape is refused), never from a request field, and refuses `connection.not_assigned` before
   it answers a handle, a route or a server: `route_specs` (the whole list, as for a deleted
   connection), `get_connection`, `mcp_server_route` and the read behind `credential_for_broker_mcp`;
   imported-API routes come from `route_specs`. The order: the run's bound scope (`auth.forbidden`, as
   today), then the assignment, so an unbound connection stays indistinguishable from an unknown one.
   `details`: `connection_id`, `connection_name`, `target_kind`, `target_id`. `ConnectionInfo` gains
   `assignment_id | null`: the instance the check found, null for an unrestricted connection and for any
   credential but a `run`. Each check reads committed
   rows in a transaction that begins after the request arrived. A failed read is `platform.unavailable`,
   never an answer.
5. **When a removal takes effect:** for every request whose check begins after `unassignConnection` has
   answered (M03 amendment of this date, item 3). Routes and secrets are not cached between requests. A
   request already past its check finishes. A run that is between two calls meets it at the next call.
6. **At publish and at test start, an early answer.** `check_usable` takes the target, with **no
   default**, so every caller is found when the kernel moves. M06 and M08 pass the agent or workflow;
   `None` is M14's check of a binding before the installed item exists, and checks `connection.use`
   only. It raises `connection.not_assigned` after `connection.use_forbidden`. Run time is the boundary.
7. **Who assigns.** `assignConnection` and `unassignConnection` need the connection's **creator or a
   workspace admin** (as `secret_hosts`, R29; not shareable); assigning also needs permission to edit
   the target. Otherwise `connection.assign_forbidden`. **Both take a signed-in person's `session` and nothing else** (owner decision, 2026-11-29). Every
   other kind (`api_key`, `run`, the assistant's `run (on-behalf-of)` included, `delegation`, `job`,
   `approval_link`, `file_link`) is `auth.credential_kind_not_accepted` (403), decided on the kind alone
   before the connection or the target is read, so the answer is the same for one that does not exist.
   Neither operation is in any run's `allowed_operations`, in the approval link's operations or in the
   delegation's actions. Both are idempotent (an assignment that exists is answered as it is, its
   instance kept) and refused `connection.not_restricted` on an unrestricted connection. `createConnection` takes `assign_to?` (at most 20 targets, each checked as an assignment, in the row's own transaction; a `session` only, while the rest of
   `createConnection` keeps its kinds). That a target exists is read at the API layer from M06
   or M08 under the caller's credential (`connection.assign_target_not_found`, the same answer for an
   unknown id, another tenant's and one the caller may not read); M05 depends on neither module.
8. **Audit, events, views.** `connection.assign` and `connection.unassign` in the change's transaction;
   one `connection.first_use` per assignment **instance**, naming the run (`record_first_use`: an
   update of that instance's row where `first_used_at` is null, so concurrent first uses write one, and a
   pair removed and assigned again records the first use of each; none for an unrestricted connection).
   M03's `vault.secret.used` stays one per read. Events `tools.connection.assigned` and `.unassigned`.
   `ConnectionAssignment {target_kind, target_id, assigned_by, assigned_at, first_used_at | null}`,
   less the targets the caller may not read (`M01.filter_authorized`). `TargetConnection {connection,
   assigned, restricted}`: the connections assigned to the target or named by its draft or live
   version, less those the caller may not read. `ConnectionView` gains `assignment_required` and
   `may_assign`.
9. **Rollout, two releases**, because an older API process ignores the table while it still serves.
   **Release 1:** the column (`false`), the table, the enforcement and the list operations; no write
   operation is registered and a `CHECK (NOT assignment_required)` keeps every row unrestricted.
   **Release 2:** drops the check, registers `assignConnection`, `unassignConnection` and `assign_to`,
   creates the two kinds restricted, and ships the screens. From release 1 it may roll, since every
   process enforces; from an older release the upgrade stops every container of the API image before
   the migration and starts only release 2's. A rollback below release 1 is refused once a row is
   restricted. The release gate's upgrade check names both.
10. **Later slices, and what happens until each ships** (none is built here):

   | Later slice | Until it ships |
   |---|---|
   | **Restrict existing connections, and the other kinds** | they stay unrestricted, and their page says so; a person who wants an existing key restricted makes a new connection. Its preview must count active runs of old versions, not only definitions that name the connection now |
   | **Watchers by target** (an M11 contract: the target on the watcher row and the poll's binding) | a watcher polls as today; the kinds it polls are never restricted (item 1). The kinds slice above waits for this one |
   | **Template installs** (an M14 contract: assignments written with the installed items) | M14 is not built. A template bound to a restricted connection would install and then be refused at publish, test and run with `connection.not_assigned` until its creator or an admin assigns it on the secret's page; nothing is assigned by an installation |
   | **Agent tools pick a connection by name** | an agent's connections bind as today and the assignment is enforced on them; a tool with two connections that fit is still refused at the call |
   | **The assistant** (list assigned, ask to assign, its card) | it cannot assign. A step it adds that names an unassigned secret is refused at test and publish with `connection.not_assigned`, which it reports; a person assigns. #597's card for a connection on a step and #667's set-up form are unchanged, and no "without asking" switch answers anything new |
   | **Pasted keys** caught at save, publish and in chat | nothing is caught, as today |
   | **Names in exports** | exports carry connection ids, as today; an import assigns nothing |
   | **`http_basic`, any path under an address** | `http_basic` has no route; a secret reaches only its exact `limits`, as today |
   | **Other tool steps in a workflow**: `output.webhook` (until M08 *Amendments (2026-12-25, oaf-api#17)*), web tools on allowed hosts, imported APIs, MCP tools | they fail, as today (M09 amendment of this date, item 1) |

**Screens** (oaf-ui, release 2): a secret's page lists *Who may use this* (who assigned it, when, first
used, Add, Remove) and *What it may be used for* (the exact method and path entries of `limits`, which
no screen sets today); the set-up form takes name, address, how it is sent and the value, and *who may
use it*; an agent's and a workflow's page lists *Secrets and connections it may use*; a `tool.call` step
picks a connection by name. A refusal reads "The secret *<name>* is not assigned to *<agent or
workflow>*", with a link for someone who may assign; a viewer who may not read the connection sees "a
secret". English and Spanish.

**Not changed:** plaintext never enters a step, a prompt, an expression or a code node. The assignment
is per agent or workflow, not per step.

**Build order** (each ships alone):

| Part | Repositories, in order | Done when |
|---|---|---|
| **1a A step that names a connection works** (M09) | `oaf-kernel` (`StepAssignment`, the M05 and M09 suites), `oaf-api` (M08's test freeze check), `oaf-box` (package preparation and per-step routes; nothing changes until M9 sends a pin), `oaf-orchestrator` (pins, packages, routes, `get_run_pins`, the gate; only on an install whose workflow image is that box release or newer), `oaf-ui` (the step's picker and the `limits` editor); `oaf-runner`: no code expected, proved by a live box | in a browser, a published workflow's `http.get` step with a connection gets 200 from a service that answers 401 without the key; the same step with no connection does not; two connections in one workflow each go to their own service |
| **1b Release 1: enforce** | `oaf-kernel` and `oaf-api` in one pin move, `oaf-runner` (the refusal code) | every existing run behaves the same; the suites plant a restricted row |
| **1c Release 2: assign** | `oaf-api`, `oaf-ui` | in a browser on a fresh install: a key assigned to one workflow works; a second workflow is refused, naming both; Remove while a run waits between two calls refuses the second; the key and its base64 form appear in no event, step item, log, run page or artifact, with a planted key as the positive control |

**Decisions.** 1 to 5 are the owner's (2026-11-29, on the ticket); 6 and 7 are the design's.

| # | Decision | Answer |
|---|---|---|
| 1 | Existing connections and the other kinds stay unrestricted in slice 1 | yes: nothing that works breaks silently, and each page says so |
| 2 | Who may assign: the creator or an admin who may edit the target, or anyone with `connection.use` | creator or admin |
| 3 | A workflow reaches a secret through an agent it calls, by the agent's own assignment | yes |
| 4 | An assignment covers later versions of the agent or workflow | yes; the screen says so |
| 5 | An `api_key` may assign, as it may create a connection | **no**: a signed-in person only (item 7) |
| 6 | A version that binds an unassigned connection fails at its start, not only at the step | yes, as for a deleted connection |
| 7 | No per-step limits inside one workflow | yes for slice 1 |

## Amendments (2026-12-02, OpenAgenticFramework#668)

Building the `imap_smtp` mail routes (M10 *Amendments (2026-12-02, OpenAgenticFramework#668)*):

1. **The kind keeps its shipped secret.** M3 secret kind `username_password`, fields `username` and
   `password`, both write-only, as `oaf-api` ships it; the 2026-11-20 table's `key_value` with
   `password` alone and `username` as a setting is not taken. `route_specs` answers each mail
   `RouteSpec` with `username` `None` and `secret_field` `password`, and the broker reads the user name
   from the secret (M10, same date, point 1). The spec still carries no value and no handle the box
   could use.
2. **Settings deferred.** `imap_port`, `smtp_port`, `sender` and `mailboxes` are not stored yet. Until
   they are, `route_specs` answers `imap_host`:`993` `implicit`, `smtp_host`:`465` `implicit`,
   `sender` `None` (the user name) and `mailboxes` `["INBOX", "Sent"]`. So
   `test_imap_smtp_mail_endpoint_refuses_a_port_or_host_outside_the_admitted_pairs` and
   `connection.mail_endpoint_invalid` arrive with those settings; a host that is not a plain DNS name
   is refused at create today as `request.validation`, unchanged.
3. **Ruling P3S-4 stays superseded as written**: `delivery` `brokered`, `can_enter_box` false, and
   `check_bindable_on_runner` admits the kind for a remote target. A connection stored with
   `enters_box` true before this change gets brokered routes all the same; the mark no longer means
   anything for this kind, and nothing writes its secret into a box.
4. **No shipped kind enters the box, and the catalogue refuses one that would** (coordinator
   decision, #668 review round 1): `oaf-api`'s kind loader refuses `can_enter_box` true and
   `delivery` `injected` at import. So `test_enters_box_needs_tenant_admin` and
   `test_check_bindable_refuses_enters_box_on_remote_runner`, which each need such a kind, run
   against the fake only, and the real module carries the loader's refusal test instead. A
   connection still marked `enters_box` from before reads `enters_box` false through
   `get_connection`, so M03's way 3 refuses it `vault.not_injectable`. Follow-up for the kernel
   suite: retire or re-scope those two names.

## Amendments (2026-12-02, OpenAgenticFramework#671 slice 1c)

Release 2 of the *Amendments (2026-11-29, OpenAgenticFramework#671)* item 9, built in `oaf-api` and
`oaf-ui`. Points 1 and 2 are the owner's decisions of 2026-12-02 on the ticket; 3 to 5 write down how
the kernel's `M05AssignmentWritesSuite` (oaf-kernel#333) already reads item 7, so the text and the
suite say one thing.

1. **A connection made with an API key is assigned by an admin only.** Its creator is the key
   (`created_by` is the key's actor), and a key may not assign (item 7), so no person is its
   creator: only a workspace admin's `session` assigns or removes it, and `may_assign` is true for
   an admin only. The person who owns the key is not its creator here. The secret's page says so
   beside *Who may use this*.
2. **A refusal names the secret to whoever may see the run.** When a run, a test or a publish is
   refused `connection.not_assigned`, its `details.connection_name` is shown to everyone who may
   read that run, test or draft; the value never is. This supersedes the item's *Screens* sentence
   "a viewer who may not read the connection sees 'a secret'": the screen reads "The secret
   *<name>* is not assigned to *<agent or workflow>*" for every viewer, with the link to the
   secret's page only for one who may assign.
3. **The order of the writes' refusals** (item 7, and the 1b plan's text gaps 12 and 13):
   credential kind (`auth.credential_kind_not_accepted`, on the kind alone); the connection, for
   who may read it (`connection.not_found` otherwise, the answer an unknown id and another tenant's
   get, so one who may only use it learns nothing); creator or admin
   (`connection.assign_forbidden`); restricted (`connection.not_restricted`); then, for
   `assignConnection` and `assign_to` only, the target as the caller may read it
   (`connection.assign_target_not_found`) and edit it (`connection.assign_forbidden`).
   `unassignConnection` reads no target, so it answers the same for one that is assigned, one that
   is not and one the caller may not read. `assign_to` bounds the entries **submitted** (at most 20,
   a repeat counted, `request.validation` otherwise); within the bound a repeat is one assignment,
   one audit entry and one event.
4. **`createConnection` answers the caller's view**, as `getConnection` does: its creator, a
   signed-in person, reads `may_assign` true on the restricted connection it just made (an API key
   reads it false, point 1).
5. **A rollback below release 2 is decided by what the database to be put back contains, never by
   when its backup was taken.** A database is started under a release before 2 only if it holds no
   restricted connection and no assignment. A backup proves that by its schema alone when its
   `m05_tools.connections` has no `assignment_required` column (before release 1) or still carries
   release 1's `connections_no_assignment_required_in_release_1` (in `pg_restore --schema-only`): such a
   database cannot hold a restricted row. Any other backup may hold restricted connections and
   assignments (one taken while release 2 or later ran, for instance before an upgrade from release 2
   to a later one), and is put back only under release 2 or later, or after its restored copy is
   checked to hold none (`SELECT count(*) FROM m05_tools.connections WHERE assignment_required` and
   `SELECT count(*) FROM m05_tools.connection_assignments`, both 0). `oaf-admin rollback` starts the
   release whose backup it restores (ADR 0010 point 9), so it meets this for the backup of that
   release; a restore into any other release must make the check. The upgrade page carries the
   procedure, and the release gate's upgrade line names which of the two releases the pair it ran
   crosses, read from both databases.

## Amendments (2026-12-09, OpenAgenticFramework#33)

**Who is affected, and why now.** Every install that is upgraded. A run's box image comes from the
engine descriptor file in the orchestrator's image (M07 section 1, S0-7) and its `oaf` package digests
come from this module's store. Those are two sources moved by two different steps, so a run can record
an image and a digest that do not belong together, and the box refuses that pair (`CodeMismatch`) for
the life of the run. A process also holds only its own release's descriptors, so after an upgrade
nothing on the install can say which image an older release gave an engine. This amendment adds one
record that names both halves together. It is the mechanism only: no published agent is frozen on it
yet (OpenAgenticFramework#34) and nothing is migrated or kept longer (OpenAgenticFramework#35). Rulings
**U6-7** to **U6-9**.

1. **`installation_release_generations`** (installation scope, section 1). One row per release
   generation: `generation` (the key), `engine_descriptors` (the release's whole `engines.json`
   content), `platform_packages` (each `oaf` package the release ships as `(publisher, name, version,
   identity_digest)`), `recorded_at`, and `is_current`, true on exactly one row once any row exists.
   - **The key is a content digest**: `sha256:<64 lower-case hex>` over the RFC 8785 canonical JSON of
     `{"engines": <the engines.json content>, "platform_packages": [<{"publisher", "name", "version",
     "identity_digest"} per package, sorted by publisher, then name, then version>]}`. Two releases that ship the same engines and the
     same platform packages are the same generation, so a release that changes neither writes no new
     row. A release that changes only a platform package writes a new one, even when the gate's line
     says `covers: nothing` (U6-6), which watches images only.
   - **A row is immutable.** It is inserted once and never updated, except that `is_current` moves.
     A release with different descriptors or packages is a different generation by construction.
2. **The release writes it, not `oaf-platform-install`.** `migrate-api` runs, in this order: the schema
   migrations; `oaf-platform-install` (unchanged, *Amendments (2026-11-20, oaf-orchestrator#6)* point 2);
   then **`oaf-release-record`**, a step of its own. It reads the release's `engines.json` from
   `OAF_ENGINES_DESCRIPTOR` and the platform package list the release names (the same names, versions
   and identity digests `oaf-platform-install` installs and refuses others against), checks that every digest
   on that list is stored, inserts the row when it is absent and makes it the current one, all in one
   transaction. It prints one line, `release generation: <generation> (<outcome>)`, the outcome
   `recorded` or `already recorded`. A digest that is not stored, or a descriptor file that does not
   parse, exits non-zero, so `migrate-api` fails and no service starts. On an install whose release
   names no platform root the release stores no platform package (*Amendments (2026-11-20,
   oaf-orchestrator#6)* point 4), so its list is empty, the step records a generation of engines only, and an assistant claim is
   `platform.unavailable` as today. On an install upgraded into
   this release the first run of the step writes the install's first row.
3. **No schema migration reads or needs a generation row.** The table is created empty by a migration,
   and is filled only by point 2's step, which runs after every migration. A value that has to name a
   generation, such as the generation of an object frozen before this amendment
   (OpenAgenticFramework#34), is written by a step that runs after `oaf-release-record` in the same
   `migrate-api`, never inside a migration. This is the order the parked design got wrong: it had a
   migration record the install's generation, which on an existing install does not exist until after
   the migrations have run.
4. **An image belongs to every generation whose descriptors name it.** One image digest can be named
   by several generations (a release that changed only a platform package, or another engine), and a
   generation names several images. The link is read from the descriptors and is never stored on the
   image. Anything that keeps images per generation, such as a runner's list of admitted images, keys
   on `(generation, image digest)`; a table keyed by the image digest alone cannot hold a second
   generation and must not carry one.
5. **Read operations** (section 2, `ToolsInternal`):

   ```python
   async def get_release_generation(self, ctx: TenantContext, generation: str) -> ReleaseGeneration:
       """One stored generation; raises platform.internal when it is not stored."""

   async def current_release_generation(self, ctx: TenantContext) -> ReleaseGeneration:
       """The current generation; raises release.no_current_generation (404) when none is
       recorded (oaf-kernel#31). platform.unavailable keeps its meaning: no answer, try again."""
   ```

   `pin_tools` gains an optional argument, additive, used only by M15's call:

   ```python
   async def pin_tools(self, ctx: TenantContext, refs: list[ToolRef], package_version: str | None = None) -> list[PinnedTool]:
       """With package_version, pins to that stored version of oaf/assistant; without it, as today."""
   ```

   `ReleaseGeneration(generation: str, engine_descriptors: list[EngineDescriptor], platform_packages:
   list[PlatformPackage], recorded_at: datetime)` and `PlatformPackage(publisher: str, name: str,
   version: str, identity_digest: str)` live in the kernel beside the shared pins. A run's
   `PackagePin` for one of them is `package = "<publisher>/<name>"`, the version and the digest. Callers:
   `oaf-orchestrator` (M9, at a run's claims) and `oaf-api` (M15, for the assistant's
   definition), kinds `run` (own run), `session` and `api_key` for the operator's screens, none of them
   tenant data. A stored generation the caller names and that is not there is a bug, not a state, so it
   is `platform.internal`.
6. **What this does not change.** Platform package installation and its refusals,
   `package.version_conflict`, `pin_tools` for every caller but M15, `package_mounts` and retention are
   untouched. No digest is
   moved and nothing is deleted; when an old generation's packages and images may go is
   OpenAgenticFramework#35.
7. **Section 7 gains four names**, the last a negative control:
   - `test_release_record_writes_the_generation_after_platform_install`;
   - `test_a_release_with_the_same_engines_and_packages_writes_no_new_generation`;
   - `test_release_record_fails_when_a_named_package_is_not_stored`, and no service starts;
   - `test_no_migration_reads_release_generations`: no migration reads the table's rows (a select,
     join or subquery on it); creating it and adding an index or constraint are allowed. A planted
     migration that selects from it is the positive control. It guards the order, and passes with
     nothing built; the first name in this list is the one that fails when the step is missing.
8. **What must be added.** `oaf-api`: the table, `oaf-release-record` in `migrate-api` after
   `oaf-platform-install`, the two read operations, `pin_tools`'s `package_version`, and the section 7 names with 0 skipped.
   `oaf-kernel`: `ReleaseGeneration`. Glue: the compose generator runs the new step at the end of `migrate-api` and gives that service
   `OAF_ENGINES_DESCRIPTOR`, as it already does the orchestrator. No change in
   `oaf-box`, `oaf-engines` or the broker.

## Amendments (2026-12-09, OpenAgenticFramework#34)

1. **Two more callers of the generation reads** (*Amendments (2026-12-09, OpenAgenticFramework#33)*
   point 5). `current_release_generation`: M06 and M08 in `oaf-api` (in-process), at publish and at a
   test snapshot, and M09 at `start_run`. `get_release_generation`: `oaf-runner` (M10, internal
   `ToolsInternalV1`, kind `run`), at `start_box` for the run's own generation. The answers and the
   codes are unchanged. Ruling **U6-11**. Nothing else in this contract changes on this date.

## Amendments (2026-12-10, OpenAgenticFramework#35)

**Who is affected, and why now.** Every install that is upgraded more than once. Each release that
changes engines or platform packages adds a generation row, and the images and package archives it
names stay on disk, because *Amendments (2026-12-09, OpenAgenticFramework#33)* point 6 deletes
nothing. Once published versions can be moved forward (M06 and M08, same date), an old generation can
become unused, and an operator needs a safe way to drop it. Ruling **U6-12**.

1. **A generation is collected only when nothing resolves against it.** `collect_release_generations`
   deletes a generation row only when all of these hold, read in one pass:
   - it is not the current one;
   - `M06.generations_in_use` and `M08.generations_in_use` do not name it (no published version and
     no test snapshot);
   - `M09.generations_in_use` does not name it (no run that can still be claimed).

   **No reference can appear during a collection.** The call first marks each candidate
   `collecting`, under the installation lock the release step takes to change the current
   generation (a database advisory lock every service reaches). **Every write that stores a
   `release_generation`** (a publish, a test snapshot, a migration, a run's creation) takes the same
   lock, shared, from reading the generation until its row is stored. So a collection waits for
   every such write already in flight, and one that starts later reads a generation that is either
   current or already named by a stored row, or sees the mark. A generation marked `collecting` is refused as a
   migration target (`request.validation`) and can never become current. It then reads M06 and M08, then M09. A run
   created after M09 answers names the current generation or one a version or test snapshot names
   (U6-11), and every such generation was already excluded, so no new run can name a candidate. A
   candidate that turns out to be in use goes back to stored, and so does every candidate when the
   collection stops for any reason.

   **An answer that cannot be read keeps everything.** If any of the three cannot answer, nothing is
   deleted and the operation says which one could not answer. A generation is never collected on a
   guess.
2. **The operation** (section 2, `ToolsInternal`):

   ```python
   async def collect_release_generations(self, ctx: TenantContext, *, dry_run: bool) -> GenerationCollection:
       """Delete every generation nothing resolves against; with dry_run, only say which."""
   ```

   `GenerationCollection(collected: list[str], kept: list[KeptGeneration], unreferenced_images:
   list[str])`, where `KeptGeneration(generation, reasons)` names why each was kept (`current`,
   `agent_version`, `workflow_version`, `test_snapshot`, `run`) and `unreferenced_images` lists every
   image digest the collected generations named that no remaining generation names. Caller: M17's
   `oaf-admin collect-generations` only, under the maintenance credential like every `oaf-admin`
   command. **Nothing calls it on its own**: no release step, sweep or upgrade.
3. **A package archive goes with its last generation.** A platform package copy (publisher `oaf`)
   that no remaining generation lists and that no frozen pin names may then be removed by the same
   call; a copy something still pins is kept whatever the generations say.
4. **Section 7 gains seven names**, the last a negative control:
   - `test_collect_removes_a_generation_nothing_names`;
   - `test_collect_keeps_a_generation_a_published_version_or_a_waiting_run_names`, each reason
     reported;
   - `test_collect_keeps_a_generation_only_a_test_snapshot_names`;
   - `test_a_collecting_generation_is_refused_as_a_migration_target`;
   - `test_a_collection_waits_for_a_migration_in_flight_and_keeps_its_target`;
   - `test_a_publish_that_read_the_old_current_generation_keeps_it_from_collection`: a publish reads
     G, a release makes H current, a collection starts; G is kept;
   - `test_collect_deletes_nothing_when_a_module_cannot_answer`: and every candidate is a valid
     migration target again afterwards.
5. **What must be added.** `oaf-api`: the operation, the three calls and the section 7 names with 0
   skipped. `oaf-kernel`: `GenerationCollection` and `KeptGeneration`.

## Amendments (2026-12-11, oaf-kernel#41)

**Who is affected, and why now.** Every assistant run, at every tool call. M09's gate describes each
of a run's pins at every `begin_operation` and every untrusted marking. On the hosted install that was
about 36 `describe_tool` calls, eight at a time, taking 1.35 s of a 1.5 to 1.7 s gap before each
tool call, with `oaf-api`'s internal listener as the bottleneck.

1. **`describe_tools`** (section 2, internal `ToolsInternalV1`):

   ```python
   async def describe_tools(self, request: DescribeToolsRequest) -> DescribedTools:
       """describe_tool for each ref, in one call: one DescribedTool per ref, in the order asked."""
   ```

   `DescribeToolsRequest(refs: list[ToolRef])` takes 1 to `MAX_DESCRIBE_TOOLS` (128) refs. A caller
   with more asks in parts. `DescribedTools(results: list[DescribedTool])`, where
   `DescribedTool(descriptor: ToolDescriptor | None, error: str | None)` carries exactly one of the
   two, and `error` is a catalogued code.
2. **Per ref, exactly what `describe_tool` answers.** A ref that `describe_tool` would refuse gets
   that refusal's code in its own entry (`tool.not_found`, `tool.version_not_found`, or any other
   refusal), and the other refs are still answered. A refusal never becomes a descriptor, and one
   ref's refusal never refuses the list. A failure that is not a refusal of one ref fails the
   whole call.
3. **Same callers, same kinds, same fail-closed reading.** Caller `oaf-orchestrator`, kind `run`,
   as `describe_tool`. Not mutating, and it returns no secret. M09 checks each descriptor against
   its own pin, as before. A pin with an `error` entry is unknown. So is every pin of a call that
   fails, or of an answer that does not carry exactly one entry per ref. Every write/act call of an
   unknown tool waits for a person.
4. **Nothing is cached.** Every call reads the catalogue as it stands, and M09 asks again at every
   pass, so a tool setting turned off reaches the very next call. M15's `get_assistant_definition`
   is read once per pass, as it already was.
5. **What must be added.** `oaf-kernel`: the operation and its three models. `oaf-api`: the
   handler, one `describe_tool` per ref. `oaf-orchestrator`: the gate's one call per pass.
   `describe_tool` is unchanged and stays for the workflow step's single read.

## Amendments (2026-12-13, oaf-kernel#42)

Two services that need only a key: SerpApi for Google search and yt2txt for YouTube transcripts.

1. **Connection kinds `serpapi` and `yt2txt`.** Auth method `api_key`, one secret field `api_key`, no
   settings, brokered only. Each has one route template of the same name, with an exact allowlist.
2. **`serpapi` sends its key in the query** (`api_key`), because the service takes it nowhere else. Its
   route uses `inject_encoding` `query` (M10 section 8). A kind that does this cannot be used for an
   MCP server, and an OpenAPI import never sends its key.
3. **`yt2txt` sends its key in the `X-API-Key` header.**
4. **The tests** are `GET /account.json` and `GET /v1/account`. Neither uses a search or a video.
5. **Tools**, in `oaf/builtin` 0.1.7, all `read`: `serpapi.search`, `yt2txt.transcribe` and
   `yt2txt.get_transcript`. What they return comes from outside, so it marks a run as untrusted.

## Amendments (2026-12-17, OpenAgenticFramework#55)

`web.fetch` returns a page's links, so an agent can open the pages a list points to.

1. **`links`.** A list of `{text, url}` in page order, for each `<a href>` outside a script, style,
   template, svg or noscript block. `url` is absolute: resolved against the page's `<base href>`, if
   any, and the URL the page was finally read from after redirects. Only `http` and `https`, without
   the fragment, each URL once with its first text. At most 500; `truncated` is also true when more
   were found. Text is whitespace-collapsed and cut at 200 characters; a URL over 2,048 characters is
   left out. An answer that is not HTML has `links: []`.
2. **Versions.** `web.fetch` schema version 2, in `oaf/builtin` 0.1.8. `text` and every other field
   are unchanged (`url` is still the URL given). A version pinned to `web.fetch` 1 keeps it; moving
   that version to a newer release generation is refused for `web.fetch@1` until the agent is
   republished, as for any retired schema version.
3. **Repositories.** `oaf-box` only. No kernel, API or broker change.

## Amendments (2026-12-19, OpenAgenticFramework#55)

**Who is affected, and why now.** Anyone whose agent opens pages it finds while working. Today a site
the agent was not given is refused with nobody asked, and a missing page reads as a platform fault.
This adds the workspace's web access policy (M09, same date) and says what a missing page is.

1. **Three codes for the web tools** (section 5):
   - `tool.page_not_found` (502): the page answered 404 or 410. The message names the status.
   - `tool.page_refused` (502): the page answered any other 4xx. The message names the status.
   - `tool.host_denied` (403): the person denied the site, or its card ran out of time (M09
     `host_access`). The model reads it and may work around it.
   A 5xx keeps `platform.unavailable`. An error page is still never returned as page text.
2. **Unlisted hosts go through the broker under `ask` and `any_public`.** The web tools (`web.fetch`,
   `http.get`, `http.request`, `rss.read`) send a host that is not one of the run's `free.<host>`
   routes through the route `free.*` (M10, same date) instead of refusing it in the box. Under
   `listed_only` and `none` they refuse in the box as today (`tool.host_not_allowed`). A
   `403 broker.host_denied` from the broker is returned as `tool.host_denied`. A
   `409 broker.host_access_pending` is not an answer: the tool sends the same request again about
   every 2 seconds until it gets anything else. Each try keeps the 60 second cap; the wait itself is
   bounded by the card's deadline.
3. **Redirects** under `ask` to a host the run may not reach ask exactly like a first request. Under
   `listed_only` they stay `tool.redirect_refused`.
4. **What must be added.** `oaf-kernel`: the three codes. `oaf-box`: the 4xx mapping, the `free.*`
   route and the resend. Nothing else in this contract changes on this date.

## Amendments (2026-12-30, oaf-api#129)

**Who is affected, and why now.** Anyone about to change the secret on a connection, or delete one. The
screen could not answer "what stops working if I do", so the only safe move was to leave every
connection alone and let dead ones pile up. oaf-api#129 built the answer, and section 3's
`getConnection` row described no such field.

1. **`Connection.used_by`** is a `ConnectionUsage` or null, and **only `getConnection` fills it**.
   `listConnections`, `createConnection`, `updateConnection`, `replaceConnectionSecret` and
   `testConnection` answer null. One connection's usage costs a read of the agents and a read of the
   workflows; a page of twenty connections would cost forty reads for a column nobody is looking at.
2. **`ConnectionUsage {agents: [{id, name}], workflows: [{id, name}], hidden}`.**
   - `agents` and `workflows` are the ones whose **draft or live version names the connection** and
     **the caller may read**, **oldest first** (by creation, then id), so a second read does not shuffle
     the list under the reader. A retained version that is neither the draft nor the live one does not
     count: the question is what uses the connection, not what once did.
   - `hidden` is **how many of the others are in the caller's own workspace**, and nothing else about
     them: no id, no name, no kind, no split between agents and workflows. A builder who may not read
     an agent still learns that one exists and can ask its owner. That was the decision on
     oaf-ui#132, taken because "0 agents" on a connection four teams use is worse than "2 agents, and 3
     you cannot see".
   - **Never across workspaces.** `hidden` counts the caller's own workspace only, so it can never
     report that another tenant uses the connection, and a connection with uses in no other workspace
     is indistinguishable from one with none anywhere.
3. **Null means "unknown", never "nothing".** An older API process, and every operation of point 1,
   leave it null. A client must not read null as "nothing uses this" and must not present a delete as
   safe on it. "Nothing uses this" has its own value: `{agents: [], workflows: [], hidden: 0}`.
4. **A failure of those reads fails `getConnection`** — `platform.unavailable`, as every other failed
   read in this contract — rather than answering the connection with `used_by` null. Null is the one
   value a caller cannot tell from an answer that was never obtained, so a read that could not be made
   must never be reported as one that was.
5. **Where it is read.** At the API layer, from M06 and M08 under the **caller's** credential, exactly
   as `assign_to`'s target check is (*Amendments (2026-11-29, OpenAgenticFramework#671)* item 7); M05
   itself still depends on neither module. The filter is `M01.filter_authorized`, the one
   `ConnectionAssignment` already uses, and `hidden` is the count of what it removed within the
   workspace.
6. **No cap yet.** Neither list is bounded until oaf-api#133 is done, so a connection a hundred agents
   name answers a hundred rows. Until then a client must not assume a short list, and a screen shows a
   bounded number of them itself.
7. **Section 7 gains two names**, the second a negative control:
   - `test_get_connection_names_the_uses_the_caller_may_read_and_counts_the_rest_of_the_workspace`;
   - `test_used_by_is_null_on_every_other_operation_and_a_failed_usage_read_fails_get_connection`:
     null from `listConnections` and from `updateConnection`, and `platform.unavailable` rather than a
     connection with `used_by` null.
8. **What must be added.** `oaf-api`: the field, the two reads, the filter and the section 7 names with
   0 skipped — built by oaf-api#129, which this amendment records. `oaf-ui`: the uses and the hidden
   count on the connection's page, and the delete confirmation that reads them.

## Phase 5 start amendments (2027-01-01, glue#57)

Written by [glue#57](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/57), which
writes M12's phase 5 sections. README entry C109. No operation, definer or error code changes here.

1. **Two MCP sides, two namespaces** (section 3 *MCP servers*). This module imports from somebody
   else's MCP server, outbound; M12 serves one, inbound. They share a protocol and nothing else, and
   their error codes stay in separate namespaces, `mcp_server.*` here and `mcp.*` in M12, because the
   kernel's catalogue is one flat namespace and a shared prefix is how two contracts come to own one
   message. That is the defect
   [glue#280](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/280) records for
   `webhook.not_found`, and it is cheaper to say the rule here than to discover it a second time.

2. **Four of this module's read operations are MCP tools** (C109). `listTools`, `getTool`,
   `listConnections` and `listConnectionKinds` are in M12's tool set, each mapping to the one public
   operation of that name and running with the caller's own permissions through `M01.authorize`.
   Nothing is added here for them: an MCP caller is an API caller, and this module cannot tell them
   apart, which is the point.
