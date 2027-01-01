# Shared rules every module follows

Design section 8.2 says the cross-cutting rules are decided once, in phase 0, so that no silo invents
its own. This document is that list. Every rule below points at what backs it: a file in
`oaf-kernel` (tag `v0.1.0`, commit `0d53155`), a merged ADR in [`adr/`](adr/), or the design
(the platform design, in the maintainers' private notes, not published). **Where nothing backs a rule yet, it
is not stated as a rule; it is listed under [Gaps](#gaps).**

Kernel paths below are relative to `oaf-kernel/src/oaf_kernel/`.

## Amendments between ADRs (consolidated 2026-10-29)

Several ADRs amended earlier ADRs or the design and said the amendment was to be carried into the
architecture document (Task 12). The architecture document ([`README.md`](README.md)) consolidated them on
2026-10-29: each is now **applied** in the document it amends, with a dated note at that document's top,
or **open**, with the reason. The contracts' own amendments (lists A, B and C of
[`contracts/README.md`](contracts/README.md#amendments-for-task-12)) are accounted for the same way in the
architecture document, *Amendments: applied and open*.

| Amending ADR | Amends | What | State (2026-10-29) |
|---|---|---|---|
| 0006 A1 | 0014 (storage note) | No presigned bucket URLs; every link points at M18 | applied (ADR 0014 *Storage*) |
| 0006 A2 | 0014 (credential kinds) | A `job` credential kind for live-tenant sweeps, admitted only by M18's file tables and M3's `file_keys` | applied, as widened by contracts C5 and C30 (ADR 0014 *Amendments* 1) |
| 0006 A3 | 0014 (definer allowlist, guard) | `oaf.read_installation_secret(uuid)`, `oaf.enqueue_sweep_jobs()`, `oaf.enqueue_tenant_purge()`, `oaf.claim_tenant_purge()`, `oaf.complete_tenant_purge(uuid)`; two new `NOLOGIN` owner roles | applied (ADR 0014 *Amendments* 3, 4) |
| 0006 A4 | 0016 | `installation_keys` covered by master-key rotation, the destroy condition and the `vault_state` lock | applied (ADR 0016 *Amendments* 1) |
| 0006 A5 | design 6.3 | M18 joins the services that use a secret outside a run | applied (design 6.3 table) |
| 0006 A6 | 0014, M2 | Tenant deletion removes queued jobs and unexpired credentials; tombstoned ids refused at creation | applied, as widened to **all** jobs and credentials (ADR 0014 *Amendments* 6; M02) |
| 0001 rule 8 | 0019 rule 1 | A `sign (SigV4)` injection kind for Bedrock | applied (ADR 0019 *Amendments* 1) |
| 0002 rule 11 | 0019 rule 1 | A credential-free route kind (proposed, for M10 to accept) | applied, accepted (ADR 0019 *Amendments* 1; contracts C41) |
| 0010 point 7a | 0014 | Five database roles become six: `oaf_maint`. The 0014 guard also checks that no application role is a member of `oaf_maint` and that `oaf_maint` is a member of no application role | applied (ADR 0014 *Amendments* 3) |
| 0020 point 2 | 0014 (definer allowlist) | `oaf.current_credential_kind()` | applied (ADR 0014 *Amendments* 4) |
| 0020 point 3, Consequences | 0014 (definer allowlist, guard) | `oaf.service_identities` and its definer lookup, which verifies a caller's service token by hash. This is a new allowlisted function under the guard | applied (ADR 0014 *Amendments* 4) |
| 0020 point 4 | 0014 (open bug class) | A row for internal callees holding many callers' credentials | applied (ADR 0014 *The open bug class*) |
| 0017 | design 6.3 | Remote runners follow the same credential rules **except injection**, which they never get | applied (design 6.3) |
| 0004 point 3 | 0019 | The broker rejects unauthenticated requests before reading the body, caps headers, rate-limits and logs rejections | applied (ADR 0019 *Amendments* 5) |
| 0017 point 6 | 0019 | Remote broker and run tokens bound to the runner id of the mutual-TLS channel | applied (ADR 0019 *Amendments* 3) |

## 1. Tenant context

Every call carries the caller's tenant, **taken from the credential**; a module never accepts a
tenant id as an ordinary input (design 8.2). A request handler gets the caller through the FastAPI
dependency `current_context`, which returns a frozen `TenantContext` (`tenant_id`, `actor: Actor`,
`credential`, `request_id`) or answers 401 `auth.unauthenticated`. The context is resolved by a
`ContextResolver` (async `resolve(request)`); M1 supplies the real one, and tests use
`FakeContextResolver` installed with `set_context_resolver` / `reset_context_resolver`. No public
operation takes a parameter or body field that normalises to `tenantid` unless it is explicitly
allow-listed. **The allowlist is a list of `operationId`s** (Task 11 ruling R9), kept in
[`contracts/README.md`](contracts/README.md#tenant-naming-operationid-allowlist): `createBuyerTenant`,
the publisher operations that name a child buyer (`createInstallDelegation` among them since phase 5
start, 2027-01-01, glue#57: `POST /v1/install-delegations`, a publisher-admin door, not an operator
one), and the operator operations under `/v1/operator/…` that name a workspace or list tenants in
their body (`createInstallationRunnerGroup`, `updateInstallationRunnerGroup`,
`updateEgressAllowlist`); fourteen entries since phase 5 start, thirteen after Task 11 fix round 2,
which removed `createBuyerApiKey` under ruling R34 and added `updateEgressAllowlist` under ruling R30). An operation that names a tenant passes only by being on that list; passing
because a parameter is called something else (`buyer_id`, `workspace_id`, `admitted_tenants`) is not
acceptable, so `check_openapi` must also treat those names as tenant names (kernel follow-up, listed
in the contracts' amendments). The context lives only in request-scoped state, never in module or global state
(ADR 0014, *The open bug class*).

**Credential kinds** (Ruling (2026-10-29): the ADR names win). The platform credentials,
each a row in `oaf.credentials`, are `session`, `api_key`, `run`, `delegation` (ADR 0014) and `job`
(ADR 0006 A2, widened by the Task 11 contracts: every piece of tenant-scoped background work, admitted
by each module's listed tables only — contracts README C5, C30), plus,
from the Task 11 contracts (amendments C1, C56), `approval_link` (one pending action, one recipient,
single use) and `file_link` (one file and one method for one request, minted when M18 redeems a signed
link; the database admits it only on M18's `files` table, for that one row, and on M18's `outbox`, for rows
about that file — Ruling (2026-10-29) T9). A
box's **broker token** (ADR 0019 rule 2) is not a platform-API credential: it is **accepted only by the
broker**, and no platform API endpoint accepts it. The kernel's `TenantContext.credential` literal in
v0.1.0 still reads `run_token` and has no `job`. It is renamed to `run` and gains `job` in kernel
0.2.0 (see Gaps, kernel follow-ups).

**Enforced by:** `context.py` (`Actor`, `TenantContext`, `ContextResolver`, `FakeContextResolver`,
`set_context_resolver`, `reset_context_resolver`, `current_context`); `openapi_rules.py`
(`check_openapi(spec, allow)`); at the data layer, ADR 0014's database-derived tenant (section 15
below); ADR 0014 *The open bug class* for request-scoped state.

## 2. Permissions

Permissions are checked by **asking M1, in one standard way; never re-implemented locally**
(design 8.2). M1 offers "who is this caller, in which tenant, may they do X" (design 8.1); a refusal
is the kernel error `auth.forbidden` (403). The expected call shape is one operation on M1's internal
interface, `authorize(ctx: TenantContext, action, target) -> None`, raising
`ApiError("auth.forbidden", status=403)`. **Fixed by the M1 contract** (contracts C25, applied
2026-10-29): `M01.authorize(ctx, action, target)`, with each owning module declaring its actions as
`ActionSpec`s (M01 section 2, *How `authorize` decides*).

**Enforced by:** design 8.1–8.2; `messages/en.json` and `es.json` (`auth.forbidden`); the M1
contract (M01 section 2). No kernel function exists yet: it is built in phase 1 (see Gaps).

## 3. Audit

Every change is written to M13 in **one standard shape**, `AuditEntry`: `tenant_id`, `actor`,
`source` (`ui`, `api_key`, `mcp`, `assistant`, `publisher`, `system`, and `file_link` for an upload
completed through a signed link — Ruling (2026-10-29) on m4-6), `action`, `target_kind`,
`target_id`, `before`, `after`, `at`, `request_id`. **Audit records never hold a secret** (design
6.3): `before` and `after` are passed through `redact` when the entry is built, and a change to a
secret is recorded as "secret X changed" with its id and metadata. `at` must be timezone-aware and is
stored in UTC. Every secret read is audited too (design 6.13, 6.3), and tenants cannot edit or delete
entries (design 6.13). **Operator actions and setup** are audited in an **installation-scope stream**
with no tenant, readable by the operator only; the `source` is set by the entry point (M12 sets `mcp`
for MCP calls) and carried in the call context (contracts C11, applied 2026-10-29; ruling R5).

**Enforced by:** `audit.py` (`AuditEntry`, with its `before`/`after` redaction and `at` UTC
validators); `redaction.py` (`redact`, `SECRET_KEYS`, `REDACTED`, re-exported from `audit.py`);
M13's contract ("record an audit entry", design 8.1).

## 4. Events

One event envelope for every module: `Event` with `id`, `tenant_id`, `type`, `time`, `actor`,
`payload` and `schema_version` (default 1). `type` is `<module>.<noun>.<past_verb>`, lowercase with
underscores, exactly three dot-separated parts (`run.step.started`); `time` is aware and stored in
UTC. Run events are stored in Postgres and delivered over SSE (ADR 0015): an event is inserted **in
the same transaction as the state change it describes**, that transaction contains no `NOTIFY`, the
wake-up goes through the per-process coalescer after commit, and seq order is commit order within a
run. SSE ids are `<epoch>.<seq>`. Fan-out to subscribers is keyed by tenant and checked against the
subscriber's credential (ADR 0014, open bug class).

**Enforced by:** `events.py` (`Event`, `EVENT_TYPE_PATTERN = ^[a-z_]+(\.[a-z_]+){2}$`); ADR 0015
*The writer contract* (rules 1–5) and *The reader side* (rules 6–8), adopted by ADR 0013.

## 5. Errors

One error shape for the API: `{"error": {"code", "message", "message_key", "details",
"request_id"}}`, with `message_key = "errors.<code>"` (design 8.2). A module raises
`ApiError(code, *, status=400, details=None)`; `code` is `<area>.<reason>`. `install_error_handler(app)`
wires the request-id middleware (`X-Request-ID`, honoured only when it matches
`[A-Za-z0-9._-]{1,64}`, else a new `req_…` id) and renders `ApiError`, request validation, 404/405 (`request.not_found`, `request.method_not_allowed`) and any unhandled
exception (500, `platform.internal`) in the same shape. The message is chosen from `Accept-Language`
by `preferred_language` (English or Spanish, English on no match or a tie), falling back to English
and then to the code. `details` are redacted before they leave the service. **`request.validation`
has two statuses:** 400 when `PageParams` refuses a value, and 422 when FastAPI's own request
validation fails (`details.errors` lists each problem).

**Unknown and duplicated members in a request body** (ruled 2026-11-02 on OpenAgenticFramework#150,
open question 20 of the M01 contract; recorded here by OpenAgenticFramework#153). The same for every
operation on the platform, so no contract restates it and no route decides it for itself:

- An **unknown member** alongside valid ones is **refused**, never ignored. Silently dropping a
  mistyped field lets the caller believe it set something it did not, and nothing tells it otherwise:
  the most expensive kind of failure to find.
- A **duplicated recognised key** is **refused**, never resolved to the first or the last value.
  `{"access_token_minutes": 1, "access_token_minutes": 15}` resolves differently across JSON parsers,
  so without this rule the answer would come from whichever library a service links, not from a
  decision.

Both refusals use **`request.validation`** and no other code; no route invents a second code for
either. The status is the one this section already gives request validation. Not yet enforced by a
kernel helper: neither FastAPI's default model validation (which ignores extra members) nor
Python's `json` (which keeps the last duplicate) refuses these by itself, so each route must until
one exists.

**Enforced by:** `errors.py` (`ApiError`, `install_error_handler`, `error_body`,
`load_messages`, `preferred_language`, `request_id_of`, `REQUEST_ID_HEADER`); `messages/en.json` and
`messages/es.json`; kernel test `test_every_error_code_has_en_and_es`, which checks that the `en` and
`es` catalogues have the same set of keys. Internal contracts declare
their error codes in this shape too (ADR 0020 point 2).

## 6. Secrets

No module logs, returns or stores a secret value; **only M3 holds them, only M10 injects them**
(design 8.2). Outside a run, only the services named in design 6.3 use a secret, each with its own
service identity and each use audited (M4, M5, M11, M13; M18 added by ADR 0006 A5). A run gets each
credential brokered first, minted second, injected last (design 6.3). For a **brokered** connection
the egress proxy (M10) adds the credential on the way out. The box holds a **broker token in place of
the secret**: it is accepted only by the broker, dies with the run and is bound to the box's source
address (ADR 0019 rules 1–2). **Separately**, the box holds its **run token**, which the platform API
accepts (design 6.10; ADR 0019 rule 2 and *Not measured*). A **minted** credential (short-lived, at most
one hour) or an **injected** one (only for a connection a tenant admin marked "enters the box") can also
be in the box (design 6.3 rules 2–3). Remote runners never receive injected credentials (ADR 0017
amendment). A credential's sha256 hash is a bearer value
at the database layer and is treated as a secret: never logged, traced or stored outside
`oaf.credentials` (ADRs 0014, 0020). **Backstops:** `redact` replaces every `SecretStr` and every
secret-named key at any depth with `[secret]` in audit entries and error details; every log handler in
every service carries the vault's masking filter, applied to the fully formatted record (ADR 0016
point 9 and Consequences).

**Enforced by:** `redaction.py` (`redact`, `is_secret_key`, `SECRET_KEYS`, `REDACTED`), used by
`audit.py` and `errors.py`; ADR 0016 (storage: point 1; log filter: point 9; key file: point 10); ADR 0019 (broker); ADR 0017 (remote
runners); ADR 0020 point 4 (hash handling).

## 7. IDs

An id has **two representations and one rule** (Ruling (2026-10-29)):

- **In the database**, primary keys are UUIDs (uuid7), as ADR 0014 assumes: its *Not measured* table
  says "ids are UUIDs", and the definer signatures take `uuid`, for example ADR 0006 A3's
  `oaf.complete_tenant_purge(uuid)` and `oaf.read_installation_secret(uuid)`.
- **At every API, event and log boundary**, an id is the prefixed string `<prefix>_<uuid7 hex>`, made
  by `new_id(prefix)`; the prefix is 2–5 lowercase letters (`ten`, `usr`, `run`, `evt`, `req`), and ids
  of one prefix sort by creation time. An id received from outside is checked with
  `parse_id(value, prefix)`, which raises 400 `request.bad_id` on a wrong prefix or shape.
- **A module never exposes a bare UUID and never stores the prefixed string.** The UUID is the hex
  after the prefix.

In the database, unique keys include `tenant_id` and foreign keys inside a module are composite
`(tenant_id, id)` (ADR 0014 *Not measured*; ADR 0010 point 2).

**Enforced by:** `ids.py` (`new_id`, `parse_id`); ADR 0014 and ADR 0010 for keys. **Code note:** in
v0.1.0, `parse_id` checks the prefix and shape and returns the prefixed string unchanged. It does not
produce the UUID, and no kernel function goes from a UUID back to a prefixed id. Both directions are a
kernel follow-up (see Gaps).

## 8. Time

Times are timezone-aware UTC in memory and ISO-8601 with a `Z` suffix on the wire. `utcnow()` is the
clock; `isoformat_z(dt)` formats and refuses a naive datetime. `Event.time` and `AuditEntry.at` reject
naive values and convert to UTC. Expressions have no clock: their time is `run.started_at`
(ADR 0003).

**Enforced by:** `time.py` (`utcnow`, `isoformat_z`); the validators in `events.py` and `audit.py`;
ADR 0003 (determinism).

## 9. Pagination

Every list operation is cursor-paginated: the response is `Page[T]` (`items`, `next_cursor`), the
query takes `limit` (default `DEFAULT_LIMIT` = 50, 1 to `MAX_LIMIT` = 200) and an opaque `cursor`.
Handlers take `params: PageParams = Depends(page_params)`. An out-of-range `limit` is 400
`request.validation` from `PageParams`; a `limit` that is not an integer fails FastAPI's own
validation, which is 422 `request.validation` (section 5). Cursors are made with `encode_cursor` (base64url of compact JSON) and read with
`decode_cursor`, which raises 400 `request.bad_cursor` on anything malformed.

**Enforced by:** `pagination.py` (`Page`, `PageParams`, `page_params`, `encode_cursor`,
`decode_cursor`, `DEFAULT_LIMIT`, `MAX_LIMIT`).

## 10. Versioning of definitions

Every publish of an agent or workflow creates a new **immutable version**; versions are never edited
or deleted while anything published still references them (design 6.6). **Every reference from one
executable thing to another is pinned to a specific version when the referencing thing is
published** — workflow → agent, agent → agent, workflow → sub-workflow, workflow → error workflow, and
references inside a template; a thing cannot be deleted while a published version references it
(design 6.6). A published version stays pinned to the tool and node versions it was published with,
and newer versions are offered, never applied silently (design 6.15). Extension packages are
immutable `publisher/name@version` bound to one identity digest, and published agents, workflows,
bundles and templates pin `(package, version, tool schema version)` (ADR 0002 rule 7); the expression
language version is pinned per published workflow version (ADR 0003); a bundle's `requires` pins
tools, node kinds and engines (ADR 0018).

**Enforced by:** design 6.6 and 6.15; ADRs 0002, 0003, 0018; the M6 and M8 contracts (Task 11). No
kernel type yet (see Gaps).

## 11. Translations

Every string shown to users goes through translation, in **English and Spanish** (design 8.2, 6.14).
API error messages come from the kernel's `en`/`es` catalogues keyed by code, and the UI uses the
API's `message_key` (ADR 0007 point 5). The UI uses `i18next` with English and Spanish catalogues, and
a lint rule rejects literal user-facing strings in JSX (ADR 0007 point 5); canvas state labels and its
accessibility messages are translated (ADR 0008). Expression errors carry a translated plain message
(ADR 0003).

**Enforced by:** `messages/en.json`, `messages/es.json`, `errors.py` (`load_messages`,
`preferred_language`); kernel test `test_every_error_code_has_en_and_es` (the `en` and `es` key sets
match); ADR 0007 (UI lint);
ADR 0008.

## 12. Contract tests

Each module's first deliverable is a fake of its own contract, and each module has contract tests
**run against both its fake and its real implementation**, so the fake cannot drift (design 8,
points 2–3; 8.2). Internal contracts run the same tests against three implementations: fake,
in-process and HTTP (ADR 0020 point 2 and Consequences). One suite covers every adapter of an
interface together with its fake (ADR 0006 rule 12). ADR 0021 point 6 decides that every
`oaf-kernel` pull request runs every dependent repository's contract tests against that kernel
commit, failing closed on a missing result. **This fan-out is not live.** It needs two GitHub Apps,
and they are installed only after branch rules are active on every repository they reach (ADR 0021
point 10). The Team plan this needs is in place since 2026-10-29 (issue OpenAgenticFramework#7 closed;
`main` protected everywhere); the rest of point 10 and the Apps are not done. The nightly fallback of point 7 is not built either, so **today nothing runs
a dependent's contract tests against a kernel change**. ADR 0010 point 9 and ADR 0021 point 5 also
decide that the release gate runs the previous release's contract tests against the new schema.

**Enforced by:** design 8 and ADRs 0020 and 0006 for the rule. The kernel's `FakeContextResolver` is
the only fake shipped so far. **Decided by ADR 0021 points 5–7 and ADR 0010 point 9 (not yet
built):** the fan-out, the nightly fallback and the release-gate run (see Gaps).

## 13. Module data edges

Each module owns its data; no module reads or writes another module's tables or storage (design 8,
point 1). **One database, one schema per module** (`m01_identity`, `m09_orchestrator`, …) plus `oaf`,
the authority schema owned by M1; **no foreign key crosses a module schema** (ADR 0010 point 2). A
cross-module dependency that must block deletion is **modelled inside the owning module**: the module
whose row must not disappear owns the dependent row, and the other module holds a handle (the
case that set the rule: M3 owns the wrapped file keys; M18 holds handles). Each repository owns its
modules' migrations, with one Alembic version table per module; policies, grants and definer functions
are hand-written SQL, and every migration is reviewed by a person (ADR 0010 point 3). Every transaction
is opened through the kernel helper `scoped_transaction(ctx)` (ADR 0010 point 1).

**Enforced by:** review of every migration (ADR 0010 point 3). Modules inside one repository still
talk only through their contracts (design 8.5). **Decided by ADR 0010 points 1–2 and 8 (not yet
built):** a lint (a module names only its own schema and `oaf`'s allowlisted functions; no
`set_config('app.` or bare `session.begin()` outside `scoped_transaction(ctx)`), and the schema-level CI
test `test_module_edges` on a fully migrated database, which also runs in the pre-upgrade dry run.

## 14. Internal calls

Calls between `oaf-…` processes are **HTTP/JSON on a separate internal listener (`:9000`)**, typed by
the `oaf-kernel` contract, with paths carrying the contract major version (`/internal/m03/v1/…`)
(ADR 0020 points 1–2). Each contract operation declares which **service identities** may call it and
which **credential kinds** it accepts (`session`, `api_key`, `run`, `delegation`, `job`,
`approval_link`, `file_link`, or none; the `job` kind is from ADR 0006 A2, per the ruling in section 1;
the last two are contract amendments C1 and C56). The caller
sends its own service token (`Authorization: Service <token>`), and, when acting for a user or run,
`OAF-On-Behalf-Of` carrying the **credential hash** and the tenant it resolved — never the bearer
value; the callee uses the pair only to set the scope, so the database derives the tenant. The callee
reads the kind with `oaf.current_credential_kind()` right after setting the scope and refuses a
missing or disallowed kind before any data query. **Work with neither a user nor a run** (schedules,
webhooks, sweepers, retention) borrows no credential: it acts through a definer function keyed on its
own row. **Applied 2026-10-29 (contracts C6, C48; ruling R6):** that definer only enqueues; tenant-scoped
work then runs as a job under the `job` credential `oaf.dequeue_job()` mints (a `run` credential when it
is a run), and installation maintenance runs under the maintenance role through definers keyed on its own
rows (Gap 15). Every call propagates `OAF-Deadline` and `traceparent`; mutating operations carry an
idempotency key; within a contract major version changes are additive (points 6–7).

**Decided by ADR 0020.** The kernel's contract declaration format and HTTP adapter are **built** in
`oaf-kernel` `v0.2.0` (2026-10-30, commit `515fdb7`: `internal/contract.py`, `internal/http.py`, with
the `Idempotency-Key`, `OAF-Deadline` and `traceparent` middleware). **Not yet built:** M1's test that a
disallowed kind is refused with no data query (ADR 0020 Consequences; see Gaps).

## 15. Database roles

Postgres row-level security keyed on a tenant **the database derives from the presented credential**:
every transaction's first statement sets `app.credential_hash` and `app.tenant_id` with
`set_config(..., true)`, and each policy reads `oaf.current_tenant()`, which returns a tenant only when
both agree with a live credential row (ADR 0014 Decision 2). Roles: the owner, which owns every table
and runs migrations; `oaf_app` (API) and `oaf_worker` (workers), `NOSUPERUSER NOBYPASSRLS`, owning
nothing, DML only; `oaf_auth`, the only role that can call `oaf.mint_session`; `oaf_fleet`,
`NOLOGIN BYPASSRLS`, owning aggregate functions only; and, by amendment, `oaf_maint` for backup,
restore, dry run and rollback, whose credential the operator holds and no service can read
(ADR 0014 Consequences; ADR 0010 points 7–7a). Credentials and jobs are created only through definer
functions that take the tenant from database state; **no function trusts a tenant argument from an
application role** (the bounded exceptions are listed in ADR 0014 *Amendments* item 4). Definer
functions are plpgsql, `SET search_path = pg_catalog`, `EXECUTE` revoked from `PUBLIC`, and only
allowlisted ones are executable by application roles. Every tenant table and partition has RLS enabled
and forced, exactly one pinned fail-closed policy, and every view is `security_invoker`.

**`oaf_worker` and `oaf_sweeper`, the two logins behind the work nobody starts** (audit G1, G15):

- **`oaf_worker`** is the login of `oaf-orchestrator`, `oaf-triggers`, `oaf-runner` and — from phase 1
  Task 19b — the **module event worker** `oaf-worker`, a separate entry point of the `oaf-api` image.
  Like `oaf_app` it is `NOSUPERUSER NOBYPASSRLS`, owns nothing and holds DML only, so adding the event
  worker adds no role. What it may do beyond DML is exactly the definers each module allowlists for it:
  `oaf.claim_run()`, `oaf.renew_run_lease(uuid, bigint)`, `oaf.dequeue_job()`, `oaf.enqueue_due_waits()`,
  `oaf.claim_expired_runs()`, `oaf.enqueue_sweep_jobs()`, the trigger definers
  (`oaf.resolve_webhook_endpoint(text)`, `oaf.enqueue_webhook_firing(uuid, text, jsonb)`,
  `oaf.enqueue_due_schedules()`, `oaf.enqueue_trigger_run(uuid, text)`, `oaf.enqueue_watcher_polls()`,
  `oaf.enqueue_email_intake(text)`), the broker-token definers, the box-sweep definers, and **each
  emitting module's own** `<schema>.read_outbox(bigint, int)` and `<schema>.enqueue_event_job(uuid, text)`
  — it has **no `SELECT` on any outbox table** and no generic reader (R24, R33, R38; C9, C53).
  For the runner it also holds `SELECT (target, port, tenants, route_kinds)` on `m10_runner.egress_allowlist`,
  `SELECT (cidr)` on `m10_runner.egress_platform_networks`, and `EXECUTE` on the egress allowlist definers
  `m10_runner.replace_egress_allowlist(jsonb)` and `m10_runner.egress_allowlist_entries()` (A143, A144),
  never a write on either table (ruled 2026-11-03 (security check); RA1).
  **`oaf_worker` holds no purge grant** (below).
- **`oaf_sweeper`** is a login of its own for the schedules of phase 1 — the grace-end tenant purge, the
  scheduled master-key rotation, the sign-up key worker and the rate-limit window sweep — run by the
  `oaf-sweeper` process (phase 1 Task 39). **Maintainer decision D1 (OpenAgenticFramework#42, decided
  2026-10-31): option A.** It holds `CONNECT` and `EXECUTE` on exactly those jobs' definers, **no table
  grant of any kind**, and its own `0400` password file like the other service logins; the reason it is
  not `oaf_worker` is to keep bulk deletion away from the login every run touches. It is **pinned in
  `oaf-api`'s manifest role roster at phase 1 and created by `oaf-migrate bootstrap`, not by a
  migration** — `oaf_owner` has no `CREATEROLE` and the guard pins that attribute false — and it is
  pinned there as a **non-login** role until Task 39 adds its password file and flips it to a login.
  `oaf_maint` cannot do this work: its password is printed once to a person and never stored
  (ADR 0010 point 7a).
- The sign-up key worker is the one schedule whose **login is not the process's own**: `oaf-sweeper`
  wakes it, but its database work runs under M3's service login **`oaf_vault_service`**, the only role
  that may call `m03_vault.dequeue_tenant_key_job()` (T15). The architecture document's *Background work*
  table lists every loop with its process, schedule and login.

**Owner roles of the run-ahead definers** (ruled 2026-11-03 (security check); ADR 0014 *Amendment (2026-11-03)*). Each is
`NOLOGIN`, owns only the functions named, holds only the column-limited grants its contract lists, and has
no login and no application role as a member. The guard's role-attribute and membership checks read this
list and ADR 0014's, which are the same list:

| Role | Attributes | Owns | Executable by | Contract |
|---|---|---|---|---|
| `oaf_setup_writer` | `NOLOGIN NOBYPASSRLS` | A131, A132 | `oaf_app` | M01 section 1 |
| `oaf_key_revoker` | `NOLOGIN NOBYPASSRLS` | A130 | `oaf_app` | M01 section 1 |
| `oaf_auth_settings_writer` | `NOLOGIN NOBYPASSRLS` | A133, A134 | `oaf_app` | M01 section 1 |
| `oaf_invitation_accept` | `NOLOGIN BYPASSRLS` | A137, A138 | `oaf_auth` | M01 section 1 |
| `oaf_profile_owner` | `NOLOGIN NOBYPASSRLS` | A139, A140 | `oaf_app` | M01 section 2 |
| `oaf_egress_writer` | `NOLOGIN NOBYPASSRLS` | A143, A144 | `oaf_worker` | M10 section 1 |

**Decided by ADR 0014 Decision 1–8 and *The coverage guard*, and ADR 0010 points 1 and 6 (not yet
built):**
- the manifest guard: tables, policies, views, role attributes and memberships, and definer functions
  keyed by full signature and pinned to the reviewed migration text;
- the isolation suite, rewritten as product tests. The guard and the suite are to be **required CI
  checks on `oaf-api`**, and the guard also runs after every live migration;
- the lint forbidding `set_config('app.` and bare `session.begin()` anywhere outside the kernel's
  `scoped_transaction(ctx)` (ADR 0010 point 1; ADR 0014 *API*: one request dependency).

What exists today is the measured guard and suite from the phase 0 `tenant-isolation` spike, in the maintainers' private notes, not published.

**The guard's per-module landing rule** (2026-11-03, P2-G7). A phase's database objects land in several
repositories at different times, so "every pin at `phase ≤ current`" would deadlock. Instead the guard
manifest in `oaf-api` names, per module schema, the Alembic revision that completes each phase
(`manifest.PHASE_HEADS: dict[str, dict[int, str]]`, written once at the start of the phase by its guard
task — phase 2 Task 0i — for every module that phase touches). A module is **landed** at phase N when
its **own** version table has reached that revision. The guard requires a module's phase N pins only
once it is landed, and requires them **absent** before, so a half-migrated module fails rather than
passing on the pins it happens to have. No other repository edits the manifest, and the phase's exit
task asserts every module of the phase is landed.

## 16. Repositories and release

Each deployable piece has its own `oaf-…` repository; **contracts live only in `oaf-kernel`**, and a
repository depends on a pinned kernel version and never defines another module's interface (design
8.5). A contract change is a kernel release reviewed as a design change; a kernel **major** only when it
breaks callers (design 8 point 2; ADR 0021 point 8). A platform release is a set of versions:
`release.yaml` in the glue repository pins every piece by version and image digest, `compose.yaml`
and the Helm values are generated from it and drift-checked, one kernel major per release, and a
release is a tag on a `release.yaml` that passed the integration suite on those exact digests
(ADR 0021 points 1–5). Pin bumps are pull requests reviewed and merged by people (point 8).

**Enforced by:** design 8.5 (repository layout). **Decided by ADR 0021 (not yet built):**
- in the glue repository's CI: the kernel-major check, the generator drift check and the release gate;
- in `oaf-kernel`: `dependents.yaml` and the fan-out check (not live until point 10's precondition is
  met);
- in every dependent: `kernel-contract.yml`.

## 17. API versioning

The public REST API is versioned in the path (`/v1/…`). **Within a version, changes are only
additive**; a breaking change ships only in a new version, and the old one keeps working for at least
12 months after its successor is released, with deprecation headers on every response in that time
(design 6.11). The OpenAPI document is generated from `oaf-api`'s code, checked in per version, and
published with each release; `oasdiff breaking` runs on every pull request against every released
version and **fails closed** when it cannot fetch a base (ADR 0011 points 1, 5). SDKs follow the
document: additive change is a minor release, a new path version a major (ADR 0011 point 7).
Internal contracts follow the same additive rule within a major (ADR 0020 point 7).

**Enforced by:** design 6.11 for the rule. `check_openapi` keeps tenant ids out of the document
(section 1) and **runs in CI since 2026-10-31**: `oaf-api`'s `OpenAPI` workflow (commit `b735129`) runs
the drift check, the tenant-naming check and the schema-name check on every pull request and push to
`main`, then the `oasdiff` gate against every released version, failing closed when a released document
cannot be read (Gap 3). **Decided by ADR 0011 point 6, not yet built:** the downstream regeneration
checks in the SDK and UI repositories.

## 18. Budgets

The numbers a change may not cross, in one place (audit G53). Each is a **budget**, not a measurement:
the last column says which check holds it, and **three of the six are held by nothing today** — writing
a budget down is not the same as enforcing it, and this table says which is which so nobody reads an
unenforced number as a passing one. Values come from [`../overview/decisions.md`](../overview/decisions.md) part (c) unless the
source column names the design.

| Budget | Value | Where it comes from | Checked by |
|---|---|---|---|
| **UI initial JavaScript**, gzipped, for the first screen | ≤ **300 KB** | proposed value, fixed here | **nothing yet.** Task 28 builds `check:contrast`, `check:licences`, the axe tests and the two lints, but **no bundle-size check**; audit G53 proposes adding one there |
| **UI first load** on the CI browser, to interactive | ≤ **2.5 s** | proposed value, fixed here | **nothing yet**, as above |
| **API p95 for reads** on the reference host | ≤ **200 ms** | proposed value, fixed here | **nothing yet**: no task holds it (G53) |
| **Broker added time** per brokered call | ≤ **50 ms** | design 6.10 | M10, phase 2; ADR 0019 also budgets its credential cache at p95 ≤ **10 ms** on a hit and ≤ **40 ms** on a miss, with the secret cached ≤ 60 s |
| **Run-event latency**, emit to the browser, p95 | ≤ **1 s** | ADR 0015 | phase 2 Task 3, with gate 4's **200/s** on 2–4 writers (≥ 190/s on the target disk) |
| **Canvas size**, run mode | **500 nodes** render in < **1 s**, scroll ≥ **30 fps** | M16 OQ 4, ADR 0008 | phase 2 Task 8 |

Two things these budgets do **not** cover, and both are known: the RLS overhead measured in ADR 0014
(+94 µs on a one-statement transaction, +214 µs on five) is a measurement, not a budget, and is
re-measured on a quiet host in phase 1; and every upload and download passes through M18, whose
bandwidth and encryption cost is not measured at all (ADR 0006). A broker load test has no task (G31).

## Retention

How long each table's rows are kept, in one place (2026-11-03, P2-AG54, audit G54). Each period has one
owner, who sweeps it; a deleted tenant's rows go with the tenant purge after its grace, whatever the
period says. **Already designed, with a task and a definer:** run retention (M9, `oaf.claim_expired_runs()`,
phase 2 Task 3), file retention (M18, phase 2 Task 1c) and the idempotency and rate-limit sweeps. The
audit, usage and outbox sweeps have **no task and no definer yet**, and each sweep's definer joins contracts list A in the task that
builds it. The outbox period also needs each consumer's read position, which the emitting module
cannot see today; that task settles how. New periods proposed here are marked
**proposed**, with the cost if wrong in [`rulings.md`](rulings.md) *Phase 2 start*.

| Rows | Kept | Owner | Notes |
|---|---|---|---|
| Runs, steps, inputs and the run's ledger entries | until the run's `retain_until`: **30 days** after it ends by default, per tenant **1–365** | M9 | design 6.10; P2-G12 sizes the range |
| `run_events` | **with their run** (the event period is the run's) | M9 | deleted in the run's own deletion |
| Files and artifacts | with their owner (the run) unless pinned; bytes and keys deleted after a **24 h** grace | M18 | ADR 0006; P2-G27 |
| `audit_entries` | **400 days** — **proposed** | M13 | M13 OQ 4; long enough for a yearly review |
| `installation_audit` | **400 days** — **proposed** | M13 | the installation stream (R5) |
| Usage records | **400 days** — **proposed** | M4 | soft limits read only the current day and month |
| Every module's `outbox` | **7 days after every consumer has read it** — **proposed**; never deleted unread | each emitting module | a consumer that falls behind holds its rows; it never loses them |
| Internal idempotency rows | **24 hours** | each callee | ADR 0020 amendment 7 |
| `startRun`'s `Idempotency-Key` rows (`run_idempotency`) | **24 hours** | M9 | amended 2026-11-12, S30-3 (M09 *Slices 3 and 4 additions*) |
| Rate-limit counters | **10 minutes** | M12 | phase 1 |
| Backups | the operator's own policy; **the platform deletes no backup** | M17 (the operator) | the operator guide recommends at least 30 days and never fewer than the master-key retention of ADR 0016 point 7 |

## Gaps

What 8.2 or the ADRs need but nothing yet backs. These are **not** rules until a kernel release or an
ADR backs them.

1. ~~**Permission call.**~~ **Closed 2026-10-29:** the M1 contract fixes `M01.authorize(ctx, action,
   target)` (section 2). The kernel function itself is phase 1 work (Gap 2).
2. ~~**Kernel pieces decided by ADRs but not in `oaf-kernel` v0.1.0.**~~ **Closed in part 2026-10-30**
   by `oaf-kernel` `v0.2.0` (commit `515fdb7`, tagged 2026-10-30): `db/scope.py` has `scoped_transaction`, `db/migrate.py`
   the `oaf-migrate` runner under a session advisory lock with the guard hook, `db/lint.py` the lint
   rules (ADR 0010); `internal/contract.py` the contract declaration format, `internal/http.py` the
   HTTP adapter with the `Idempotency-Key`, `OAF-Deadline` and `traceparent` middleware (ADR 0020);
   `testing/harness.py` and `testing/plugin.py` the contract-suite harness that runs one suite against a
   fake, in process and over HTTP (design 8; rules 12). **Still open:** the one **shared lock rule**
   across modules (design 8.1, 8.5) — `oaf-migrate`'s own advisory lock is not it, and it has no task
   (audit G30).
3. ~~**`check_openapi` is not run on any `main`.**~~ **Closed 2026-10-31 — in `oaf-api`, not the
   kernel** (commit `b735129`): `.github/workflows/openapi.yml` runs the drift check, the tenant-naming
   check and the schema-name check on every pull request and push to `main`, then the `oasdiff` gate
   against every released version, and `tests/m12/test_openapi.py` covers it. The fourteen-`operationId`
   allowlist of `contracts/README.md` is what it checks against; the draft's one-entry allow-list is
   gone. The kernel supplies the rules (`openapi_rules.py`); the check itself lives with the document it
   checks.
4. ~~**Kernel follow-up (0.2.0): credential kinds.**~~ **Closed 2026-10-30** by `oaf-kernel` `v0.2.0` (commit `515fdb7`, tagged 2026-10-30):
   `context.py`'s `CredentialKind` is now exactly the seven — `session`, `api_key`, `run`, `delegation`,
   `job`, `approval_link`, `file_link` — so `run_token` is renamed and the three new kinds exist
   (contracts README C23). ADR 0020's list was updated on 2026-10-29.
5. **Kernel follow-up: id conversion — closed in part.** Ruled (section 7): UUIDs in the database,
   prefixed strings at the boundaries. **Closed 2026-10-30** by `oaf-kernel` `v0.2.0` (commit `515fdb7`, tagged 2026-10-30) for the
   conversion itself: `ids.py` now has `to_uuid(value, prefix)` and `from_uuid(value, prefix)` beside
   `parse_id`. **Still open:** `Event.id`, `Event.tenant_id` and `AuditEntry.tenant_id` are still plain
   `str` with no `parse_id` validator, so a malformed id still reaches an envelope or an audit entry.
6. ~~**Event envelope vs run events.**~~ **Closed 2026-11-03** by `RunEvent` (P2-G1, audit G29; contract
   text in M09 OQ 10, built by phase 2 Task 0a in kernel 0.5.0): `RunEvent` extends the kernel `Event`
   with `run_id`, `seq` (≥ 1) and `epoch` (≥ 1), so every run event is an `Event`; `node_id` and
   `step_id` stay in `payload`, where M09 section 4 already puts them, and ADR 0008's node id is read
   from there. The original gap: the kernel `Event` and ADR 0015's `run_events` rows were not tied
   together, and the kernel `Event` had no node-id field.
7. ~~**Cursor contents.**~~ **Closed 2026-10-30** by `oaf-kernel` `v0.2.0` (commit `515fdb7`, tagged 2026-10-30): `pagination.py`
   fixes what a cursor may contain — canonical unpadded base64url of canonical JSON with the keys `t`
   (the caller's tenant) and `p` (the position) and nothing else, capped at 4,096 characters — and
   `decode_cursor` answers `request.bad_cursor` for anything else, including a non-canonical encoding,
   duplicate keys, a non-finite number or another tenant's `t`. The rule it writes down is the one that
   matters: the tenant check catches a cursor carried across tenants by mistake and is **not** a security
   boundary, because a client can still write one by hand; row-level security re-applies the caller's
   scope to whatever position the cursor names.
8. ~~**Unknown error codes.**~~ **Closed 2026-10-30** by `oaf-kernel` `v0.2.0` (commit `515fdb7`, tagged 2026-10-30): `errors.py` has
   `assert_known_code(code)`, which raises `UnknownErrorCode` unless the code has a message in **both**
   catalogues, and the generated HTTP codes are catalogued (`request.http_error`, with
   `request.not_found` and `request.method_not_allowed` named for 404 and 405). The home question is
   settled the same way: the codes and their `en`/`es` messages live in the **kernel** catalogue,
   `oaf_kernel/messages/{en,es}.json` (section 11).
9. ~~**Log masking filter has no home.**~~ **Closed 2026-10-30** by `oaf-kernel` `v0.2.0` (commit `515fdb7`, tagged 2026-10-30):
   `logmask.py` ships it, so the kernel is the home and every service gets it from its one dependency.
   It retains no plaintext of a remembered value, not even a prefix: each form is indexed by keyed
   BLAKE2b digest under a per-process random key that is never persisted (ADR 0016, 9).
10. **Definition-version reference type.** No kernel type for a pinned reference
    (kind, id, version); each contract would otherwise invent one. **Ruled 2026-11-13
    ([`rulings.md`](rulings.md) *Phase 3 start* P3S-20, audit G29 and G30; still open):** the type is
    `DefinitionVersionRef(kind: Literal["agent","workflow"], id: str, version: int >= 1)`, frozen, with
    `PinnedRef = DefinitionVersionRef | ToolPin` where `ToolPin(package, package_version, tool_id,
    schema_version, identity_digest)` carries the shape of M05's `PinnedTool`. The "shared test and lock
    formats" half of Gap 2 is ruled with it (G30): one test format (`TestCase`, `Assertion` as
    `ExactFields` / `Contains` / `MatchesSchema` / `ReviewerJudges`, and `evaluate`) and one lock rule
    (120 s lease, 30 s renewal, P3S-9) in the kernel, used by M06 now and M08 in phase 4. M06's
    `AgentVersionRef` becomes `DefinitionVersionRef` with `kind="agent"` and M09's `DefinitionRef` gains
    conversion helpers. **This stays a gap until the kernel release lands:** phase 3 Task 0a creates
    `oaf_kernel.definitions`, `testformat`, `editlock` and `naming`, and Task 15 marks this closed with a
    pointer to that commit. A ruling is not a release, and the paragraph above this list is what says so.
11. ~~**Schema naming rule.**~~ **Closed 2026-10-30** by `oaf-kernel` `v0.2.0` (commit `515fdb7`, tagged 2026-10-30): `openapi_rules.py`
    writes it — `components.schemas` names are PascalCase ASCII, unique ignoring case, and must not be
    FastAPI auto-generated (`…Input`, `…Output`, `Body_…`). It runs in `oaf-api`'s `OpenAPI` workflow
    with the drift and tenant-naming checks (gap 3).
12. ~~**Full role roster.**~~ **Closed 2026-10-29:** the one list is ADR 0014 *Amendments*, item 3, and
    the architecture document's *Storage* section.
13. **Naming corrections for Task 12 (ruled).** Design 8.1 gives users, sessions, memberships and API
    keys to M1, and the runner to M10. The ADRs below name the wrong module:
    - ADR 0014 says "M2" where it should say **M1**: the authentication service in the credential
      table (*Session* row) and the paragraph after it; the *Authentication service* row of *The open
      bug class*; and the *Not measured* rows for session rows and API-key scopes, authentication
      itself, outside signed-token exchange and membership writes.
    - ADR 0014's *Installation writes* (M14 / M2) and *Delegation lifecycle* (M2) rows are tenancy and
      stay M2.
    - ADR 0019 says "M8" where it should say **M10**, in two places: Decision point 3 ("to be measured
      in M8") and Consequences ("The runner (M8)").

    **Applied 2026-10-29** in ADRs 0014 and 0019, each marked "amended 2026-10-29, was …".
14. **CI mechanisms decided but not built.** Until they exist, none of the rules they back is checked
    by a machine:
    - ADR 0014's manifest guard and isolation suite (required checks on `oaf-api`), and the guard run
      after each live migration (ADR 0010 point 6);
    - ADR 0010's lint and `test_module_edges`;
    - ADR 0021's `dependents.yaml`, kernel fan-out, nightly `kernel-contract.yml` fallback, glue-repo
      drift and kernel-major checks, and the release gate. The fan-out also waits on ADR 0021 point
      10 (the Team plan is in place since 2026-10-29; the rest of point 10 and the two Apps are not);
    - ADR 0011's downstream regeneration checks (its OpenAPI drift check, `oasdiff` gate and
      `check_openapi` went live in `oaf-api` on 2026-10-31, commit `b735129`; gap 3);
    - ADR 0020's contract declaration format and HTTP adapter are built (gap 2), but M1's test that a
      disallowed credential kind is refused **before any data query** is not.
15. ~~**How no-credential work opens a transaction.**~~ **Closed 2026-10-29** (contracts C6, C48;
    ruling R6; section 14): the definer enqueues a job and the job opens its transaction under the `job`
    credential `oaf.dequeue_job()` mints; installation maintenance uses the maintenance role through
    definers keyed on its own rows. The original gap: section 14 says work with neither a user nor a run
    acts through a definer function keyed on its own row. No ADR says how that process opens its
    transaction: `scoped_transaction(ctx)` needs a credential hash and a tenant, and ADR 0010's lint
    forbids any other way.
