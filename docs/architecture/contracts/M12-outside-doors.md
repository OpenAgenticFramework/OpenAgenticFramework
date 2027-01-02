# M12 — Outside doors

## Header

| | |
|---|---|
| **Module** | M12 Outside doors: REST gateway, API versions, rate limits; later outbound webhooks, MCP server, SDKs (`area:api`) |
| **Status** | Full (phase 0, 2026-10-29; the phase 5 sections written at phase 5 start, 2027-01-01, glue#57) |
| **Repository** | `oaf-api` (gateway, OpenAPI document, rate limits; phase 5: webhook subscriptions and deliveries, MCP server); `oaf-sdk-python`, `oaf-sdk-typescript` (SDKs, Apache-2.0); `oaf-kernel` (this contract) — design 8.5 |
| **Owning phase** | 1 (gateway, `/v1`, OpenAPI, rate limits, API version policy); 5 (outbound webhooks, MCP server incl. OAuth sign-in, SDKs, narrow key scopes and per-key limits) |
| **Design sections** | 6.11; 6 (*the UI has no private API*; UI and backend deployed separately); 6.1 (*API keys by phase*: "M1 owns the keys and their limits; M12 enforces them"); 6.2 (suspended tenant: webhook deliveries pause); 8.1 row M12; 8.1 *owners*: "MCP OAuth sign-in: M12 (with M1 issuing the sessions)"; 9 (phase 1: "the API version policy"; phase 5 exit) |
| **ADRs implemented** | 0011 (whole: document, drift check, `oasdiff` gate, clients, deprecation); 0009 (M12's consequences: CORS, `Origin` and `X-OAF-Auth` check, 5-second SSE re-check); 0014 (*open bug class*, row "API request context", owner API / M12); 0015 (SSE delivery and resume, with M9's hubs); 0020 (internal calls); 0021 (released documents pinned in `release.yaml`); rulings R5, R9, R11, R18 |
| **Database schema** | `m12_outside_doors` (phase 1: rate-limit counters; phase 5: webhooks, MCP OAuth) |
| **Rulings that bind this module** | R4, R5, R6, R9, R10, R11, R17, R18 — the 8 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on** (operations M12 calls on other modules):

Phase 1 (full):
- `M01.ContextResolver.resolve` — the real `ContextResolver` M1 supplies (M01 section 2), which M12 installs with `set_context_resolver` (rules section 1). M12 sets the audit `source` (`mcp` for MCP calls) and, for a verified `oaf-runner` forward, the forward-channel runner id in the call context before it (ruling R5; section 2a point 9).
- `M01.authorize` — permission checks inside each module's handlers; M12 itself calls it only for its own operations.
- `M01.rate_limit_for` — the presented API key's own limit; `None` means M12's default tenant limit (6.1: "M1 owns the keys and their limits").
- `M01.is_credential_live` — the 5-second re-check of an open stream's access token (ADR 0009 point 6).
- `M17.get_public_origins` — the API's public origin and the recorded UI origins, for CORS and the `Origin` check (ADR 0009 points 3–5).
- `M09.streamRunEvents` and every other `/v1/runs…`, `/v1/pending-actions…`, `/v1/settings/runs` operation — **routed** by the gateway to `oaf-orchestrator`, which serves them (ruling R11); M9 owns the stream's content and path.

Phase 5:
- `M01.authorize` — MCP tools are checked exactly as the REST operation they map to; a key's narrow scope is evaluated inside it (scope narrows the role, never widens it).
- `M01.issue_oauth_client_session` — MCP OAuth sign-in: the user signs in through M1's own login, and M1 issues the session for the chosen workspace.
- `M01.rate_limit_for` — per-key limit settings (phase 5).
- `M03.create_secret`, `M03.replace_secret_value`, `M03.delete_secret`, `M03.use_secret` — outbound webhook signing secrets are stored encrypted by M3 and used by M12 to sign (ruling R4; M12 joins design 6.3's out-of-run list).
- `oaf.enqueue_webhook_delivery(uuid, text, text)` (definer in M01's `oaf` schema) — each delivery is a job keyed on its delivery row (ruling R6).
- `oaf.dequeue_delivery_job()`, `oaf.mint_bound_job_credential(text, uuid)`, `oaf.delivery_binding(uuid)`, `oaf.finish_delivery_job(uuid, integer, text)` — taking a due delivery job, the bound credential minted for that one attempt, its scope, and its outcome (README A190, A95, A186, A187).
- The emitters' `<schema>.enqueue_event_job(uuid, text)` (A77) — how a subscribable event becomes a job whose credential already carries the event's tenant (README *Event consumers: which credential*, step 2).
- `M13.record_audit` — subscription changes; every MCP action is audited with source `mcp`, set by M12 in the call context (ruling R5).
- `M10.proxy_fetch` — every outbound webhook delivery (and the subscription's address check) goes through M10's egress proxy, which refuses private, loopback, link-local, cloud-metadata and platform-internal ranges and connects only to the address it checked (ruling R18); a subscription URL that resolves there is `webhook.url_invalid`.
- `M02.get_tenant_state` — deliveries pause while a tenant is suspended.
- Every module's public operations (the MCP tools map onto them).

**Called by:** every module in `oaf-api` (mounting its router behind the gateway); M16 and M15 (as
clients of the public API, through the generated client).

---

## 1. Owns

Phase 1:
- **The OpenAPI document per served version**, `openapi/v1.json` in `oaf-api`, generated from the code
  and checked in (ADR 0011 point 1), and the **versions file** each release publishes (version, release
  date, successor's release date). Not database data.
- **Rate-limit counters** (decided in fix round 1; was OQ 1), schema **`m12_outside_doors`** from phase 1:
  `rate_limit_counters(tenant_id, scope, subject_id, window_start, count)`, key `(tenant_id, scope,
  subject_id, window_start)`, under tenant RLS (ADR 0014). `scope` is `api_key` or `tenant`; windows are
  fixed one-minute buckets, incremented with one `INSERT … ON CONFLICT DO UPDATE` in its own short
  transaction under the request's credential, so every API replica shares them; buckets older than
  ten minutes are deleted by a sweep job. **Defaults** (installation settings): **300 requests per minute
  per API key** and **1,200 per minute per tenant**; sessions count toward the tenant limit only. Phase
  5 adds per-key settings from `M01.rate_limit_for`.
- **The gateway middleware stack** of `oaf-api` (no data).

Phase 5, same schema. Three tables carry `tenant_id` and are under RLS, forced (ADR 0014); one does
not, and says why:

| Table | Scope | Holds |
|---|---|---|
| `webhook_subscriptions` | tenant | `id` (`whs_…`), URL, `event_types text[]`, `active`, the M3 handle of the signing secret, `created_by`, `created_at`, `paused_by_suspension` (set and cleared by the tenancy events of section 4, never by the tenant) |
| `webhook_deliveries` | tenant | `id` (`whd_…`), subscription, **`emitter`** (the schema the event came from) and **`event_id`**, `status` (`queued`, `sending`, `delivered`, `failed`, `dropped`), `attempt_count`, `next_attempt_at`, `delivered_at`, `resend_of`, `created_at`. Two columns for the event, not one: an event is identified by its emitter **and** its id, because each module writes its own outbox and an id is only unique within one (README *Event consumers: which credential*). Unique on `(subscription_id, emitter, event_id, resend_of)` **`NULLS NOT DISTINCT`** (PostgreSQL 15+; the image ships 16). Without that clause the constraint would not constrain the ordinary case at all: `resend_of` is null for every first delivery, nulls are distinct to a unique index by default, and a consumer that ran twice would insert two rows and deliver twice. This is the one row per subscription per event that section 7's test asserts. The delivery log the "resend" button reads (6.11) is this table joined to the attempts belor subscription however many times its consumer runs, and a resend is a new row naming the one it repeats |
| `webhook_delivery_attempts` | tenant | `id`, delivery, `attempt_no`, `started_at`, `finished_at`, `response_code` (null for a transport failure), `error`, `outcome` (`delivered`, `retrying`, `failed`, `dropped`). **One row per attempt, inserted and never updated.** The delivery row carries the current state and `attempt_count`; the history lives here. A mutable last-response field on the delivery row cannot answer "what did this endpoint do the last six times", which is the question a tenant debugging a webhook actually has, and the contract promising every attempt is kept needs somewhere to keep them |
| `mcp_authorization_codes` | tenant | the MCP authorization flow's short-lived codes: code hash, client, user, the workspace the user chose, PKCE challenge and method, redirect URI, `expires_at` (60 s), `used_at`. Tenant-scoped because the code already names the workspace the session will act in |
| `mcp_oauth_clients` | **installation** | `id` (`mcc_…`), client name, redirect URIs, registration method (`dynamic` or `operator`), `created_at`, `disabled_at`. **No `tenant_id`, and this is not an oversight:** a client registers itself (RFC 7591) *before* anybody signs in, and the same client is used by people in different workspaces, so there is no tenant to attribute it to at the moment it is written. What is tenant-scoped is the *code* and the *session*, both of which name the workspace the user chose. Written only through `m12_outside_doors.register_oauth_client(text, text[], text)` (A189), read by the flow; no row of it is ever returned to a caller of another workspace, because it belongs to none |
| `outbox` | — | none in phase 5: M12 emits no module events. Listed so a later event has its home (ruling R10) |

## 2. Internal interface

### 2a. Gateway (phase 1, in-process in `oaf-api`)

```python
class Gateway(Protocol):
    def mount(self, module: str, router: APIRouter, version: str = "v1") -> None:
        """Serve a module's router under /<version>; every route then gets context, limits, errors, CORS."""
    def install(self, app: FastAPI) -> None:
        """Install the error handler, request id, context resolver, CORS, auth-origin check, rate limits, version headers."""

class RateLimiter(Protocol):
    async def check(self, ctx: TenantContext) -> RateDecision:
        """Count this request against the caller's key and tenant limits; raise `api.rate_limited` (429) when over."""

class StreamGuard(Protocol):
    async def guard(self, ctx: TenantContext, stream: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """Close the stream at the access token's expiry, and within 5 s of its revocation."""

class ApiVersions(Protocol):
    def served(self) -> list[ApiVersionInfo]:
        """Each served version, its release date and its successor's release date (from the versions file)."""
    def response_headers(self, version: str) -> dict[str, str]:
        """Deprecation headers for a version whose successor is released; empty otherwise."""

class RateDecision(BaseModel):
    """An allowed request's count. Phase 1 sends no rate-limit headers on allowed requests, only
    `Retry-After` on 429 (ruled 2026-10-31); naming such headers later is an additive change (6.11)."""
    scope: Literal["api_key", "tenant"]   # the tighter of the two limits that applied
    limit: int                            # requests per window for that scope
    remaining: int                        # left in the window after this request
    window_start: datetime                # start of the one-minute window

class ApiVersionInfo(BaseModel):
    version: str                          # "v1"
    released_on: date
    successor_released_on: date | None    # set once the next version is released (deprecation starts)
```

What the gateway guarantees to every mounted module (and its tests check):

1. **One error shape.** `install_error_handler(app)` from the kernel: request id (`X-Request-ID`),
   `ApiError`, validation (400/422), 404/405 and unhandled 500 rendered as
   `{"error": {code, message, message_key, details, request_id}}`, message by `Accept-Language`
   (rules section 5).
2. **Tenant context.** The context comes only from M1's resolver through `current_context`, held only
   in request-scoped state (a `contextvar`), never in module or global state; a concurrent multi-tenant
   integration test checks it (ADR 0014, *open bug class*, row "API request context", owner M12).
3. **No tenant id in.** `check_openapi(spec, ALLOWLIST)` runs on the generated document in CI and fails
   the build on any violation (rules section 1; closes rules Gap 3). `ALLOWLIST` is the explicit list of
   tenant-naming operationIds in `contracts/README.md` (ruling R9); an operation never passes because of
   a parameter's name.
4. **CORS** allows exactly the UI origins from `M17.get_public_origins`; `Access-Control-Allow-Credentials:
   true` only on `/v1/auth/*`; allowed request headers `Authorization`, `Content-Type`,
   `Idempotency-Key`, `If-Match`, `If-None-Match`, `Last-Event-ID`, `X-OAF-Auth`, `traceparent`; exposed
   response headers `Deprecation`, `ETag`, `Retry-After`, `Sunset`, `X-Request-ID` (ADR 0009 point 5,
   amended by ruling S0-9; the kernel's `CORS_ALLOWED_HEADERS` from v0.5.2; `If-None-Match` amended
   2026-11-26, oaf-api#605, see *Amendments (2026-11-26, oaf-api#605)* below).
5. **The auth-origin check.** Every endpoint **M01 marks †** (the nine cookie-guarded endpoints of
   M01 section 3: `loginWithPassword`, `completeSecondFactor`, `completeLogin`, `refreshSession`,
   `switchTenant`, `stepUp`, `logout`, `logoutEverywhere`, `createRestoreSession`) is refused unless the
   `Origin` header equals a recorded UI origin (`auth.origin_refused`) **and** `X-OAF-Auth: 1` is present
   (`auth.auth_header_required`) (ADR 0009 point 4). M1 serves the endpoints and owns the list and the
   codes; M12 enforces the check in front, reading the list from M01's contract, never keeping its own.
6. **Rate limits** per API key and per tenant, with a clear error (6.11): 429 `api.rate_limited`,
   `Retry-After` header, `details` = `{scope: "api_key" | "tenant", retry_after_seconds}`. Phase 1:
   a default limit (6.1); phase 5: per-key settings. Unauthenticated endpoints are limited to 60
   requests per minute per client address (phase 1 ruling 9), **except `/v1/hooks/*`** (amended
   2026-11-03, P2-G6): webhooks are limited to **1,200 per minute per client address** at the gateway,
   and M11's per-trigger limits (`max_running`, `max_starts_per_minute`) are the designed control behind
   it. The gateway routes `/v1/triggers…` and `/v1/hooks/…` to `oaf-triggers` as R11 routes M9's paths
   (P2-G5).
7. **Streams.** SSE responses (ADR 0015) are served by `oaf-orchestrator` (ruling R11), which applies the
   same `StreamGuard` rule there: closed at the presenting
   token's `expires_at`, and the token's row re-checked every **5 s** while open, closing on
   revocation (ADR 0009 point 6). Resume by `Last-Event-ID` or `?after=` is M9's hub behaviour,
   passed through unchanged.
8. **Version policy** (6.11, ADR 0011): paths are `/v1/…`; within a released version only additive
   changes; a released version keeps working for at least 12 months after its successor is released,
   and every response in that time carries deprecation headers; its operations are marked
   `deprecated` in its document (ADR 0011 point 8).
9. **The remote-runner forward channel** (M10 fix I10; phase 6). Requests that `oaf-runner` forwards
   from a remote runner's `/runner/v1/forward/…` channel arrive with an `oaf-runner` service token
   (ADR 0020 point 3) and the channel's runner id. The gateway verifies the service token
   (`oaf.verify_service_token`) and only then puts the runner id in the call context as the
   **forward-channel runner id**, before M1's resolver runs; on every other request it strips any
   forward-channel header and sets none. M1's resolver admits a runner-bound `run` credential only with a
   matching forward-channel runner id (M01 section 2), so a run token lifted from a remote box is refused
   on the public endpoint.

### 2b. Outbound webhooks and the MCP server (phase 5)

Written at phase 5 start (2027-01-01, glue#57), from the rulings and design sections this contract
already cites. `WebhookDelivery`, `McpTool` and `McpResult` are defined by phase 5 Task 0b in
`oaf-kernel` (ruled 2026-10-31); this section says what they hold.

```python
class OutboundWebhooks(Protocol):
    async def deliver(self, event: Event) -> None:
        """Fan an event out to the tenant's matching subscriptions; signed, retried with back-off.
        Called by the event job, under a credential whose tenant the emitter's own definer set: it
        enqueues one delivery row and one job per matching subscription through
        `oaf.enqueue_webhook_delivery(uuid, text, text)` (A18) and returns. The consumer loop itself holds
        nothing and only turns a subscribable event into that job. The sending is the job's."""
    async def resend(self, ctx: TenantContext, delivery_id: str) -> WebhookDelivery:
        """Queue a new attempt of a logged delivery: a new row naming the one it repeats, with the
        same emitter, event id and body, attempt count back to 0."""

class McpServer(Protocol):
    async def list_tools(self, ctx: TenantContext) -> list[McpTool]:
        """Tools the caller's role (and key scope) allows; each maps to one public operationId."""
    async def call_tool(self, ctx: TenantContext, name: str, arguments: dict) -> McpResult:
        """Run the mapped public operation with the caller's own context and permissions."""

class WebhookSubscription(BaseModel):
    id: str                               # whs_…
    url: str                              # https only, re-checked at every delivery
    event_types: list[str]                # from the subscribable set below
    active: bool
    paused_by_suspension: bool            # the tenant is suspended; the tenant cannot clear this
    created_by: str
    created_at: datetime

class WebhookDelivery(BaseModel):
    id: str                               # whd_…
    subscription_id: str
    event_type: str
    emitter: str                          # the schema the event came from
    event_id: str                         # unique only within that emitter, so both are carried
    attempt_count: int                    # 0 before the first send; the attempts themselves are rows
    status: Literal["queued", "sending", "delivered", "failed", "dropped"]
    next_attempt_at: datetime | None
    resend_of: str | None                 # the delivery this one repeats
    created_at: datetime
    delivered_at: datetime | None

class McpTool(BaseModel):
    name: str                             # the public operationId, or an agent's mcp_tool_name()
    title: str
    description: str
    input_schema: dict                    # JSON Schema, from the published OpenAPI document
    operation_id: str                     # the one public operation it maps to
    effect: Literal["read", "write_act"]  # M05's word, so one vocabulary covers both MCP sides

class McpResult(BaseModel):
    content: list[dict]                   # MCP content blocks
    is_error: bool
    structured: dict | None               # the operation's response body, unchanged
```

#### Outbound webhooks

**What can be subscribed to.** The subscribable set is every event type this contract's section 4
names as a phase 5 consumer, and nothing else: `run.run.succeeded`, `run.run.failed`,
`run.pending_action.created`, `templates.version.published` and `observability.alert.raised`. 6.11's
list ends in "…" and this is where it stops ending in one. A type outside the set is
`webhook.event_type_unknown` (400) at subscribe time, not silently ignored at delivery time, because
a subscription that never fires is indistinguishable from a platform that never delivers.

**Where the body comes from.** A run event is read from M9's `run_events` through
`m09_orchestrator.read_run_events(bigint, int)`, and a module event from its emitter's own
`<schema>.read_outbox(bigint, int)` — the event-consumer rule of `README.md`, step 1, unchanged. The
delivery body is the event's **curated** payload: type, event id, occurred-at, tenant id, and the id
fields the outbox read returns. **It is never the event's data fields.** A run's output, a log line or
a tool call's arguments are not sent to a subscriber's URL, because the subscriber is outside the
platform and the run's data is the tenant's; the body names the run and the subscriber fetches what it
is allowed to fetch with its own credential. That also keeps a delivery small enough to retry.

**Signing.** Each subscription has one signing secret, stored encrypted by M3 (`M03.create_secret`,
purpose `webhook_signing`, ruling R4 and README B1) and shown **once**, at `createWebhookSubscription`
or `rotateWebhookSecret`. Every request carries **one** header,
`OAF-Signature: t=<unix seconds>,v1=<hex hmac-sha256>`, whose `v1` is computed over
`<t>.<raw body>`, with the secret read through `M03.use_secret` under the delivery's own `job`
credential (ruling R6). A verifier rejects a timestamp more than five minutes old, and the SDKs'
`verify_webhook_signature` is specified to do exactly this and to be the documented way to do it
(ADR 0011 point 4). **It is not written yet**: measured 2027-01-02, the function is absent from both
SDKs at `origin/main`, which have no `src` tree there yet at all, so that sentence describes what the
SDKs owe a subscriber rather than what one can call today. The present tense was this section's from the start and read as a statement of fact;
it is a requirement, and the amendment below is only able to say no subscriber has been told either
spelling because it is still outstanding.

**One header and not two** (amended 2027-01-02, see below). This section said
`OAF-Signature: v1=<hex>` beside a separate `OAF-Timestamp: <unix seconds>`. Every other record that
names the header says the combined form: `oaf-sdk-python` and `oaf-sdk-typescript` in both their SPEC
and their `how-it-works`, `oaf-api`'s SPEC, and the design comment on `oaf-kernel#17`.
The signed message is `<t>.<raw body>` either way, so only the encoding was ever in question. The
combined form wins because the SDKs had already specified a verifier that can only take it:
`oaf-sdk-typescript`'s SPEC gives the signature as
`verifyWebhook(secret, rawBody, signatureHeader, opts?)` — **one** header parameter, a string — and a
verifier built to that signature cannot be handed a second header at all. The `t=` and `v1=` parameters are comma-separated, in that order, and a verifier reads
`t` from the header it is checking rather than from a second one a proxy may not have forwarded.

**The delivery job, and the credential it holds.** Delivery is work with neither a user nor a run, so
it follows the shape M11's firings already have, definer for definer (ruling R6, README C67):

1. The consumer loop, holding nothing, reads the **emitter's** outbox through that emitter's own
   reader (`<schema>.read_outbox`, or `m09_orchestrator.read_run_events` for run events), which
   answers ids and types and no payload body. For a subscribable type it calls the **emitter's**
   `<schema>.enqueue_event_job(uuid, 'm12')` (A77), which **takes the tenant from its own
   event row** and enqueues one event job. This is step 2 of README *Event consumers: which
   credential*, unchanged and not a new path: M12 is an ordinary event consumer here, and the reason
   it must be is that no definer of M12's may read another module's tables (rulings R24, R33, R38),
   so nothing M12 owns can learn an event's tenant by looking the event up.
2. `oaf_worker` takes that job with `oaf.dequeue_event_job('m12')` (A156) and runs it
   under the event job's `job` credential, **whose tenant is the event's**, established by the
   emitter's own definer in step 1. Under that credential it calls
   `oaf.enqueue_webhook_delivery(uuid, text, text)` (A18) with the event id, the emitter's schema
   name and the **event type**. All three ride the job row: A77 reads them from the emitter's own
   event row, A92 records them and A156 hands them back, the emitter among the columns A156 returns.

   **`m12` and `webhook_delivery` are two different fields and both are right.** `m12` is the
   **consumer**, A92's fixed set, which is module-named like `m06` and `m13`; `webhook_delivery` is
   A95's **source kind**, beside `oauth_flow` and `webhook_firing`. They are written two lines apart
   and the temptation to make them match is the reason this sentence is here. The type decides which subscriptions match,
   so it is no more the caller's word than the tenant is.
   A18 therefore reads **no** emitter table and takes **no** tenant from its caller: the tenant is
   already the credential's, which is the same trick that lets every other event job work. It matches
   that tenant's active subscriptions, inserts one `webhook_deliveries` row per match, and enqueues
   one `queued` delivery job per row. **It mints nothing.**
3. A worker takes a due delivery job with `oaf.dequeue_delivery_job()` (A190), which mints the
   **bound** `job` credential through `oaf.mint_bound_job_credential('webhook_delivery',
   delivery_id)` (A95), whose tenant and scope come from M12's own binding definer
   `oaf.delivery_binding(uuid)` (A186). A190 is `oaf.dequeue_firing_job` for deliveries, and it is
   where every attempt is minted, the first and the retries alike.

   **One minting site is the point.** Minting at enqueue would leave the first attempt's credential
   made at a different moment, by a different definer, from the retries', and a retry can be 24 hours
   later than the enqueue while a bound credential lives ten minutes. Scheduling a retry with no
   definer authorised to mint when it came due is the gap this closes: the rule existed and the
   caller did not.
4. The delivery job runs under that bound credential, which reaches **one** delivery row, **one**
   subscription and **one** secret. It sends through `M10.proxy_fetch` (ruling R18, README C36) — never
   directly — so the address is re-checked at every attempt and DNS rebinding buys nothing.
5. `oaf.finish_delivery_job(uuid, integer, text)` (A187) takes the job, the **HTTP status the target
   returned** (null for a transport failure) and an error string. Not a boolean: the rule below turns
   on *which* failure it was, and 410 and a connection reset both arrive as "false". It inserts the
   `webhook_delivery_attempts` row, sets the delivery's next attempt time or its final status, and
   revokes the credential either way, as A172 does for a firing. A retry is a fresh credential for a
   fresh attempt, never the same one held open.

   **A95 gains the clause that lets this work at all.** It admits a source row inserted in the
   current transaction, and a delivery row is committed long before A190 picks its job up — at the
   first attempt as much as at the sixth. So a `webhook_delivery` whose `next_attempt_at` has arrived
   may be minted for, the same exception A95 already makes for a reopened firing. Without it no
   delivery attempt is mintable and the schedule below is unreachable.

**Retries.** 2xx is delivered. Anything else, and any transport failure, is retried at **30 s, 2 min,
10 min, 30 min, 1 h, 3 h, 6 h and 12 h** — eight attempts after the first, nine in all, the last about
23 hours out — then the delivery is `failed` and stays in the log. A 410 from the target is `dropped`
at once with no retry, and the subscription is deactivated: 410 is the target saying the endpoint is
gone, and retrying it for a day is how a decommissioned URL becomes an outage somebody has to notice.

**Nine attempts and not seven** (amended 2027-01-02, see below). This section said six retries at
1 min, 5 min, 30 min, 2 h, 6 h and 24 h, about 33 hours. Three other records said the schedule above:
`docs/overview/decisions.md`'s P5-1b row, `oaf-api`'s SPEC and the design comment on `oaf-kernel#17`.
The nine win on weight of record, and the first attempt in that schedule is written as `0` because it
is sent immediately, so the eight delays here and the nine attempts are the same statement counted two
ways. The reasoning this section previously gave for 410 — that a day and a half of retries hides a
dead endpoint — survives the change and reads better at 23 hours than at 33. Every attempt is a row in
`webhook_delivery_attempts` with its response code and outcome; none is overwritten, and the delivery
row's `attempt_count` is a count of them rather than the record of them.

**Suspension and deletion** (6.2). `tenancy.tenant.suspended` sets `paused_by_suspension` on the
tenant's subscriptions and stops the jobs; queued deliveries stay queued and their `next_attempt_at`
is pushed, so a short suspension loses nothing. `tenancy.tenant.reactivated` clears the flag and
resumes them. `tenancy.tenant.deleted` stops the deliveries and **drops the queued ones**;
`tenancy.tenant.restored` re-enables nothing, the same rule M11 follows for triggers (M02 *The
deletion transaction*).

#### The MCP server

**One endpoint**, `POST /v1/mcp`, streamable HTTP (the MCP transport), authenticated by an API key in
`Authorization: Bearer` **or** by an OAuth session from the flow below. It is a `/v1` path, so it is
behind the same gateway, the same rate limits and the same error shape as everything else.

**The protocol version** is negotiated in `initialize`. The server names the versions it implements;
a client that asks for none of them is `mcp.protocol_version_unsupported` (400). It is a refusal and
not a best-effort downgrade, because the one thing worse than a client that cannot connect is a client
that connects and mis-reads every tool schema.

**The tool set.** Each tool maps to exactly **one** public `operationId`, and its `input_schema` is
that operation's request schema from the published OpenAPI document (ADR 0011) — generated, never
hand-written, so a tool cannot drift from the operation it calls. The set:

| Group | Tools |
|---|---|
| Run things | `listAgents`, `getAgent`, `listWorkflows`, `getWorkflow`, `startRun`, `getRun`, `listRuns`, `listRunEvents`, `sendRunInput`, `cancelRun` |
| Answer approvals | `listPendingActions`, `getPendingAction`, `approvePendingAction`, `rejectPendingAction` |
| Build, where the role allows it | `createAgent`, `updateAgentDraft`, `publishAgent`, `createWorkflow`, `updateWorkflowDraft`, `publishWorkflow`, `listTools`, `getTool`, `listConnections`, `listConnectionKinds` |
| One per published agent | the agent's own `mcp_tool_name(agent_name, agent_id)` (section 2b *The agent's MCP tool name*), which starts a run of that agent |

**Permissions are not re-implemented.** `call_tool` runs the mapped operation with the caller's own
context, through the same service call the REST route makes, so `M01.authorize` decides, a narrow key
scope narrows it, and a suspended tenant refuses exactly as it does over REST. `list_tools` shows only
the tools whose operation the caller could call — it asks the same question, it does not keep a second
table of who may see what. **A tool the caller may not call is not listed and is not callable**; an
unknown or unlisted name is `mcp.tool_not_found` (404), one code for both, so the tool list is not an
oracle for what the workspace contains.

**"May not call" is about the operation, not the target** (amended 2027-01-01, oaf-kernel#17, with
M01's matching amendment). `M01.permitted_actions`, which `list_tools` asks, answers about actions:
role ∩ scope with the kind rules **and a suspended tenant** applied, and targets and shares ignored.
Suspension is in because it restricts by action and M1 holds that state itself, so a suspended
tenant is not shown write tools it could not call; targets and shares are out because they would
mean re-reading every module's rows on every listing. So a tool whose operation
this credential can never invoke is absent from the list and refused if named, as above; a tool it
can invoke is listed even when every target for it has been deleted or unshared, and those calls are
refused on the target exactly as the REST route refuses them. Filtering the list by target would
mean re-reading every module's rows on every listing, and would still not change what a call does.

`call_tool` asks `permitted_actions` too, before it dispatches, and that is what makes an unlisted
tool and an unknown one give one code: without it a `viewer` naming the real tool for `run.start`
would be refused by `M01.authorize` with `auth.forbidden` and would learn the tool exists, where the
promise above is `mcp.tool_not_found`. The gate only ever refuses — a tool in the set still goes
through `authorize` for the real decision — so nothing here is a second authorization path.

**Audit.** Every call is audited with `source = mcp` (ruling R5), set by this entry point and carried
in the call context; M1's source table (section 2 of M01) already gives `mcp` precedence over the
credential's own source for any request on this endpoint.

#### MCP OAuth sign-in

The six names below are **settled**. Each was marked unsettled in this contract from phase 0 until
glue#57 wrote this section; the *Was* column says what each used to read. Where a name changed, the
reason is that the RFC the endpoint implements already names the thing, and an operationId that
disagrees with the document it serves is a second thing to keep in step.

This is also the shape `check_contracts.py` check 11 refuses in a contract the module map calls full:
an operation name nobody settled is a name no caller can safely generate a client from, and it had
sat here for five phases with nothing that would report it.

| Method and path | `operationId` | Implements | Was |
|---|---|---|---|
| `GET /.well-known/oauth-protected-resource` | `getOAuthProtectedResourceMetadata` | RFC 9728 | `getProtectedResourceMetadata` |
| `GET /.well-known/oauth-authorization-server` | `getOAuthAuthorizationServerMetadata` | RFC 8414 | `getOAuthServerMetadata` |
| `POST /v1/oauth/clients` | `registerOAuthClient` | RFC 7591 dynamic registration | unchanged |
| `GET /v1/oauth/authorize` | `startOAuthAuthorization` | the consent redirect | `authorizeOAuth` |
| `POST /v1/oauth/token` | `createOAuthToken` | RFC 6749 code exchange and refresh | `exchangeOAuthToken` |
| `POST /v1/oauth/revocation` | `revokeOAuthToken` | RFC 7009 | unchanged |

The two metadata documents sit at the **root**, not under `/v1`: RFC 8414 and RFC 9728 fix those paths
and a client looks for them there. They are the only operations of this module outside `/v1`, they
carry no credential, and they return no tenant data.

**The flow**, and the four decisions in it that are this contract's and not the RFCs':

1. **Registration is dynamic and unauthenticated** (RFC 7591), written through
   `m12_outside_doors.register_oauth_client(text, text[], text)` (A189) because no credential exists
   yet. A registered client is a **name and a set of redirect URIs and nothing else** — it grants
   nothing until a person signs in and consents. Redirect URIs are matched **exactly**, never by
   prefix; a mismatch is `mcp.oauth_redirect_uri_invalid` (400) **shown to the user, not redirected**,
   because redirecting a bad redirect URI is how an open redirector is built. An operator can disable
   a client (`disabled_at`) through `PATCH /v1/operator/oauth/clients/{client_id}`
   (`setOAuthClientDisabled`, section 3), and a disabled or unknown client is
   `mcp.oauth_client_not_found` (404).

   **That path needs no definer, and the difference is worth stating** because section 1 says the
   table is written through `register_oauth_client` (A189). A definer exists for work with **no
   user** (ruling R6): registration is unauthenticated by definition, so it needs one. An operator
   disabling a client has an operator session, so `oaf-api` writes the row under that credential the
   way it writes every other installation row. A definer here would be a second, weaker way into the
   same table, which is the thing definers exist to avoid.
2. **PKCE is required**, `S256` only (no `plain`). A request without a challenge is
   `mcp.oauth_invalid_request` (400). These clients are public clients on people's machines; the code
   is the whole secret, and without PKCE anything that can see a redirect can spend it.
3. **The workspace is chosen on the consent screen** (this closes OQ 7). The user signs in with M1 as
   they would for the UI, and the consent screen then asks two things on one page: *which workspace*,
   from their own memberships, and *do you allow this client to act as you there*. The choice is
   written into the authorization code's row, so the code already names the workspace before it is
   ever exchanged — the client cannot choose, and cannot change it afterwards by presenting the code
   somewhere else. **One code, one workspace**: a client that wants two workspaces runs the flow twice
   and holds two sessions, which is also what makes "which workspace is this agent acting in" a
   question with one answer.
4. **The token is a `session` credential M1 issues**, not a token of M12's own
   (`M01.issue_oauth_client_session`, design 8.1). `createOAuthToken` consumes the code through
   `m12_outside_doors.consume_authorization_code(text)` (A188) — single use, keyed on the code's own
   row hash, 60 s lifetime, answering the client, user, workspace and PKCE challenge and never a
   tenant id to an unauthenticated caller — verifies the PKCE verifier, and then asks M1 for the
   session.

   **The whole exchange is one transaction, and a failed PKCE check rolls it back**, so `used_at`
   is committed only by an exchange that succeeded. The definer marks the code used before the
   verifier is checked because it must: the mark and the read have to be one statement or two
   requests race for one code. But if that were the end of it, anyone who intercepted a code without
   its verifier could burn it by presenting it with a wrong one, and the legitimate client would lose
   a sign-in to an attacker who gained nothing. Rolling back is what makes single-use mean "used
   once, successfully" rather than "touched once, by anybody". So there is one session mechanism in the platform (ADR 0009), one revocation path, and an
   MCP client's access dies with the user's access rather than outliving it. Refresh is the session
   refresh M1 already has; `revokeOAuthToken` revokes that session through M1.

**What this flow does not do.** It issues no credential wider than the user's own, it never issues an
`api_key`, and it has no client-credentials grant: there is no way through these endpoints to get a
token that is nobody's. A machine that wants to act on its own behalf uses an API key, which an admin
creates and can see in the list.

**The agent's MCP tool name** (amended 2026-11-13, P3S-19, plan Gap 9). The naming rule is fixed in
`oaf_kernel.naming` **now**, by P3-0a, although the MCP server itself is phase 5:
`mcp_tool_name(agent_name: str, agent_id: str) -> str` is a lower-case ASCII slug of the name with `_`
separators, at most 48 characters, then `_` and the last 6 hex characters of the id, and it matches
`^[a-z][a-z0-9_]{0,63}$` (so `mcp_tool_name("Lead Scorer (ES)", "agt_0190f6a1b2c3d4e5")` is
`lead_scorer_es_c3d4e5`). Fixing it now means `list_tools` in phase 5 inherits the name every agent
profile has been showing rather than renaming them all. Design 6.6 puts "its MCP tool name" on the
agent profile in phase 3; because no installation reports an MCP server until this module ships it,
**M06 hides that row until one is reported** — a name shown before it works would mislead a tester.

Delivery is work with neither a user nor a run, so it acts through a definer function keyed on its
own delivery row (ADR 0020 point 4); details at phase 5 start. Every delivery's HTTP request goes
through `M10.proxy_fetch` (ruling R18); `createWebhookSubscription` and `updateWebhookSubscription`
refuse a URL whose resolved address is private, loopback, link-local, cloud-metadata or
platform-internal with `webhook.url_invalid`, and the proxy re-checks at each delivery (no DNS
rebinding).

## 3. Public API

### Phase 1 (full)

M12's own operations are few: the gateway's job is everyone else's operations.

| Method and path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|
| `GET /v1/openapi.json` | `getOpenApiDocument` | — | the checked-in OpenAPI 3.1 document for `v1` | — | none (public) |
| `GET /v1/docs` | `getApiDocs` | — | interactive docs serving the same document (HTML; excluded from the document itself) | — | none (public) |
| `GET /v1/health` | `getHealth` | — | `{status: "ok", version}` — liveness only; platform health detail is M13's | `api.database_unreachable` (503) | none (public) |

Headers M12 adds to **every** `/v1` response: `X-Request-ID`; deprecation headers while `v1` is
deprecated — exactly `Deprecation: @<unix seconds of the successor's release>` (RFC 9745) and
`Sunset: <IMF-fixdate of the successor's release + 12 months>` (RFC 8594), both on every response, no
other deprecation header (OQ 3, ruled 2026-10-31); `Retry-After` on 429.

The **tenant-naming operations** are allow-listed explicitly (ruling R9; the list is in
`contracts/README.md`). M12 owns the allowlist's CI check, never the operations.

### Phase 5

Outbound webhooks (permission `webhook.manage`, Admin; section 2b *Outbound webhooks*):

| Method and path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|
| `GET /v1/webhooks` | `listWebhookSubscriptions` | `limit`, `cursor` | `Page[WebhookSubscription]` | `request.bad_cursor` | `session`, `api_key` |
| `POST /v1/webhooks` | `createWebhookSubscription` | `{url, event_types[]}` | 201 `{subscription, secret}` — the signing secret **shown once** | `webhook.url_invalid`, `webhook.event_type_unknown` | `session`, `api_key` |
| `GET /v1/webhooks/{subscription_id}` | `getWebhookSubscription` | — | `WebhookSubscription` | `webhook.not_found` | `session`, `api_key` |
| `PATCH /v1/webhooks/{subscription_id}` | `updateWebhookSubscription` | `{url?, event_types?, active?}` | `WebhookSubscription` | `webhook.not_found`, `webhook.url_invalid`, `webhook.event_type_unknown` | `session`, `api_key` |
| `DELETE /v1/webhooks/{subscription_id}` | `deleteWebhookSubscription` | — | 204 | `webhook.not_found` | `session`, `api_key` |
| `POST /v1/webhooks/{subscription_id}/secret` | `rotateWebhookSecret` | — | `{secret}` — shown once | `webhook.not_found` | `session`, `api_key` |
| `GET /v1/webhooks/{subscription_id}/deliveries` | `listWebhookDeliveries` | `limit`, `cursor`, `status?` | `Page[WebhookDelivery]` | `webhook.not_found`, `request.bad_cursor` | `session`, `api_key` |
| `POST /v1/webhooks/deliveries/{delivery_id}/resend` | `resendWebhookDelivery` | — | 202 `WebhookDelivery` (the new attempt) | `webhook.delivery_not_found` | `session`, `api_key` |

`active: false` stops deliveries and keeps the log; `DELETE` removes the subscription and its secret
and keeps nothing. Neither clears `paused_by_suspension`, which only the tenancy events of section 4
set and clear: a suspended workspace cannot switch its own deliveries back on.

MCP server (6.11; section 2b *The MCP server*):

| Method and path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|
| `POST /v1/mcp` | `callMcp` | an MCP message (streamable HTTP) | an MCP message, streamed | `mcp.tool_not_found`, `mcp.protocol_version_unsupported`, `auth.forbidden` | `api_key`, `session` (from the flow below) |

MCP OAuth sign-in (section 2b *MCP OAuth sign-in*; the names are settled):

| Method and path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|
| `GET /.well-known/oauth-protected-resource` | `getOAuthProtectedResourceMetadata` | — | RFC 9728 metadata | — | none (public) |
| `GET /.well-known/oauth-authorization-server` | `getOAuthAuthorizationServerMetadata` | — | RFC 8414 metadata | — | none (public) |
| `POST /v1/oauth/clients` | `registerOAuthClient` | `{client_name, redirect_uris[]}` | 201 `{client_id, ...}` | `mcp.oauth_invalid_request`, `mcp.oauth_redirect_uri_invalid` | none (public, RFC 7591) |
| `PATCH /v1/operator/oauth/clients/{client_id}` | `setOAuthClientDisabled` | `{disabled: bool}` | `McpOAuthClient` | `mcp.oauth_client_not_found` | `session`, `api_key` (operator) |
| `GET /v1/operator/oauth/clients` | `listOAuthClients` | `limit`, `cursor` | `Page[McpOAuthClient]` | `request.bad_cursor` | `session`, `api_key` (operator) |
| `GET /v1/oauth/authorize` | `startOAuthAuthorization` | `client_id`, `redirect_uri`, `code_challenge`, `code_challenge_method=S256`, `state` | 302 to the consent screen, then to `redirect_uri` with the code | `mcp.oauth_client_not_found`, `mcp.oauth_redirect_uri_invalid`, `mcp.oauth_invalid_request`, `mcp.oauth_access_denied` | none at the start; the consent screen needs a `session` |
| `POST /v1/oauth/token` | `createOAuthToken` | `{grant_type, code, code_verifier, client_id, redirect_uri}` or a refresh | `{access_token, token_type, expires_in, refresh_token}` — an M1 `session` | `mcp.oauth_invalid_request`, `mcp.oauth_client_not_found` | none (the code and the verifier are the proof) |
| `POST /v1/oauth/revocation` | `revokeOAuthToken` | `{token}` | 200 | `mcp.oauth_invalid_request` | none (RFC 7009) |

An OAuth-connected client **acts as the user who signed in, in the workspace they chose on the consent
screen**; what it holds is a `session` credential issued by M1, with M1's own lifetime, refresh and
revocation. Neither `startOAuthAuthorization` nor `createOAuthToken` takes a workspace from the client.

SDKs (`oaf-sdk-python`, `oaf-sdk-typescript`, Apache-2.0): generated from the published document
(`openapi-python-client`; `openapi-typescript` + `openapi-fetch`), plus a hand-written layer that is
the documented interface: API key auth, pagination helpers over `Page[T]`, SSE run-event streaming
with resume by `Last-Event-ID`, **webhook signature verification**, typed errors from the 8.2 shape
(ADR 0011 points 3–4). Versioning: additive document change → SDK minor; new path version → SDK major
(ADR 0011 point 7).

Narrow API-key scopes ("run workflow X only") and per-key rate-limit settings: **M1 owns the keys,
their scopes and their limits; M12 enforces the limits** (6.1). Scope evaluation sits in
`M01.authorize` (scope narrows the role, never widens it); M12 reads the per-key limit.

## 4. Events

**Emitted.** None, in either phase: the delivery log is a table, not a stream of events.

**Consumed.**

| `type` | From | Phase | What M12 does |
|---|---|---|---|
| `run.run.succeeded` | M9 | 5 | outbound webhook "run finished" (read from `run_events`) |
| `run.run.failed` | M9 | 5 | outbound webhook "run failed" |
| `run.pending_action.created` | M9 | 5 | outbound webhook "approval needed" |
| `templates.version.published` | M14 | 5 | outbound webhook "template updated" |
| `observability.alert.raised` (channel `webhook`) | M13 | 5 | deliver the alert to the rule's subscription (`subscription_id` in the payload) |
| `tenancy.tenant.suspended` | M2 | 5 | pause the tenant's deliveries (6.2) |
| `tenancy.tenant.reactivated` | M2 | 5 | resume them |
| `tenancy.tenant.deleted` | M2 | 5 | stop the tenant's deliveries and drop queued ones (6.2: deletion does everything suspension does); `tenancy.tenant.restored` re-enables nothing (M02 *The deletion transaction*) |
| `identity.api_key.revoked`, `identity.api_key.role_changed` | M1 | 1 | drop the key's cached limit |

Module events are read from each emitter's outbox through the ADR 0015 pattern (ruling R10).

6.11's list ends in "…". **The subscribable set is fixed here** (glue#57): the five phase 5 rows
above and nothing else — `run.run.succeeded`, `run.run.failed`, `run.pending_action.created`,
`templates.version.published`, `observability.alert.raised`. Adding a type is an additive change to
this table and to the document; a type not in it is `webhook.event_type_unknown` at subscribe time.

## 5. Errors

| Code | Status | Phase | `en` | `es` |
|---|---|---|---|---|
| `api.rate_limited` | 429 | 1 | Too many requests. Wait a moment and try again. | Demasiadas solicitudes. Espera un momento e inténtalo de nuevo. |
| `api.database_unreachable` | 503 | 1 | The service cannot reach its database right now. Try again shortly. | El servicio no puede conectarse a su base de datos en este momento. Inténtalo de nuevo en un momento. |
| `webhook.not_found` | 404 | 5 | The webhook was not found. | No se encontró el webhook. |
| `webhook.url_invalid` | 400 | 5 | The webhook address is not valid. | La dirección del webhook no es válida. |
| `webhook.delivery_not_found` | 404 | 5 | The webhook delivery was not found. | No se encontró el envío del webhook. |
| `webhook.event_type_unknown` | 400 | 5 | This event type does not exist. | Este tipo de evento no existe. |
| `mcp.tool_not_found` | 404 | 5 | This tool does not exist. | Esta herramienta no existe. |
| `mcp.oauth_invalid_request` | 400 | 5 | The sign-in request is not valid. | La solicitud de inicio de sesión no es válida. |
| `mcp.oauth_access_denied` | 403 | 5 | Sign-in was not allowed. | No se permitió el inicio de sesión. |
| `mcp.oauth_client_not_found` | 404 | 5 | This application is not registered, or has been turned off. | Esta aplicación no está registrada, o fue desactivada. |
| `mcp.oauth_redirect_uri_invalid` | 400 | 5 | This return address does not match the one registered for the application. | Esta dirección de retorno no coincide con la registrada para la aplicación. |
| `mcp.protocol_version_unsupported` | 400 | 5 | This client asks for an MCP version the server does not speak. | Este cliente pide una versión de MCP que el servidor no habla. |

Also rendered by the gateway, from the kernel catalogue: `auth.unauthenticated`, `auth.forbidden`,
`request.validation`, `request.bad_id`, `request.bad_cursor`, `request.not_found`,
`request.method_not_allowed`, `platform.internal`. From M1 (raised by the auth-origin check, one code
per refusal whichever module refuses): `auth.origin_refused`, `auth.auth_header_required`.

## 6. The fake

**`FakeGateway`** (phase 1): mounts routers on a test FastAPI app with the kernel error handler and a
`FakeContextResolver`, so any module's tests run "behind the gateway" without M1. Its `RateLimiter`
counts in memory per `(tenant, credential)` with a configurable limit and can be told to answer
`api.rate_limited` on the next N calls; its auth-origin check uses a configured origin list; its
`StreamGuard` closes on a fake clock and on an explicit "revoke" call, so modules can test stream
expiry and revocation without waiting 5 s. It can be told to raise `api.rate_limited`,
`api.database_unreachable`, `auth.origin_refused`, `auth.auth_header_required`.

Phase 5: `FakeOutboundWebhooks` records deliveries instead of sending, signs with the same HMAC rule
over a fixed test secret (so a test can verify a real signature), walks the real retry schedule on a
fake clock, and can be told a target fails N times or answers 410. `FakeMcpServer` maps tool calls
onto the module fakes and asks the configured `authorize` for every one, so a test that widens a role
sees the tool list widen with it; `FakeOAuthClients` holds registered clients in memory and issues
codes through the same single-use rule.

## 7. Contract tests

Phase 1 (full):

- `test_every_error_renders_one_shape_with_request_id`
- `test_error_message_follows_accept_language`
- `test_context_is_request_scoped_under_concurrent_tenants`
- `test_no_operation_names_a_tenant_unless_allowlisted` (the explicit list in `contracts/README.md`, R9)
- `test_buyer_id_and_workspace_id_treated_as_tenant_names` (README C24)
- `test_openapi_document_matches_code` (drift check, ADR 0011 point 1)
- `test_oasdiff_fails_on_breaking_change_in_released_version` (planted removed field, new required field, narrowed type — ADR 0011 *What this does not settle*)
- `test_oasdiff_fails_closed_when_base_cannot_be_fetched`
- `test_dropping_a_version_fails_before_successor_is_12_months_old`
- `test_first_release_bootstrap_skips_only_on_empty_release_list`
- `test_deprecated_version_sends_deprecation_headers_on_every_response`
- `test_cors_allows_only_recorded_ui_origins`
- `test_credentials_allowed_only_on_auth_paths`
- `test_auth_cookie_endpoint_refuses_wrong_origin` (each of the nine endpoints M01 marks †)
- `test_auth_cookie_endpoint_refuses_missing_x_oaf_auth` (each of the nine)
- `test_guarded_endpoint_list_read_from_m01`
- `test_rate_limit_per_api_key_returns_429_with_retry_after`
- `test_rate_limit_per_tenant_returns_429_with_retry_after`
- `test_rate_limit_counts_shared_across_replicas` (two gateway instances, one database)
- `test_rate_limit_defaults_300_per_key_and_1200_per_tenant`
- `test_stream_closes_at_token_expiry`
- `test_stream_closes_within_5s_of_revocation`
- `test_stream_resume_by_last_event_id_passes_through`
- `test_health_needs_no_credential_and_returns_no_tenant_data`
- `test_forward_channel_runner_id_set_only_for_verified_oaf_runner` (M10 fix I10) — a client-supplied forward header is stripped; a forged service token sets nothing.
- `test_every_error_code_has_en_and_es`

Phase 5:

- `test_webhook_delivery_is_signed_and_sdk_verifies_it`
- `test_webhook_retries_with_backoff_and_logs_each_attempt`
- `test_webhook_resend_creates_new_attempt`
- `test_webhook_signing_secret_shown_once`
- `test_webhooks_pause_while_tenant_suspended`
- `test_webhooks_stop_when_tenant_deleted`
- `test_webhook_url_to_private_or_internal_address_refused` (R18)
- `test_webhook_delivery_goes_through_egress_proxy` (R18)
- `test_mcp_tool_obeys_same_permissions_as_rest`
- `test_mcp_lists_only_tools_the_role_allows`
- `test_mcp_api_key_and_oauth_both_authenticate`
- `test_mcp_oauth_client_acts_as_user_in_chosen_workspace`
- `test_mcp_actions_audited_with_source_mcp`
- `test_webhook_body_carries_no_event_data_fields` (the run's output never leaves in a delivery)
- `test_webhook_410_drops_and_deactivates_without_retrying`
- `test_one_event_produces_one_delivery_per_subscription_however_often_the_consumer_runs`
- `test_delivery_job_credential_reaches_one_delivery_and_one_secret`
- `test_subscribing_to_an_unlisted_event_type_is_refused_at_subscribe_time`
- `test_mcp_unknown_and_unpermitted_tool_answer_the_same_code` (the list is no oracle)
- `test_mcp_protocol_version_mismatch_is_refused_not_downgraded`
- `test_oauth_redirect_uri_mismatch_is_shown_not_redirected`
- `test_oauth_requires_pkce_s256_and_refuses_plain`
- `test_oauth_code_is_single_use_and_expires_in_60s`
- `test_oauth_code_carries_the_chosen_workspace_and_the_client_cannot_change_it`
- `test_oauth_token_is_an_m1_session_and_dies_with_the_users_access`
- `test_no_client_credentials_grant_exists`
- `test_narrow_key_scope_never_widens_role`
- `test_per_key_rate_limit_setting_enforced`
- `test_sdk_streams_run_events_and_resumes`
- `test_sdk_errors_are_typed_from_error_shape`

## 8. Phase

| Phase | Delivers |
|---|---|
| 0 | `docker compose up` brings up an empty app with a health page (9, phase 0 exit) — `getHealth`. |
| 1 | The gateway (2a, points 1–8), `/v1`, the OpenAPI document with drift check, `oasdiff` gate failing closed, versions file, interactive docs, `check_openapi` in CI, CORS and the auth-origin check, default rate limits per key and per tenant (counters in `m12_outside_doors`), the stream guard, the API version policy (9: phase 1). |
| 2 | The run-event SSE stream (M9's hub) goes through `StreamGuard`; first real use of the 5 s re-check. |
| 5 | Outbound webhooks, the MCP server with API-key and OAuth sign-in, the SDKs, narrow key scopes and per-key limits (with M1). Exit: a sample website using only the SDK; an outside agent drives the platform through MCP. The phase 5 sections were written and reviewed at phase 5 start (design 8, point 2; 2027-01-01, glue#57). |

## Handed to

- **M1:** the `/v1/auth/*` endpoints themselves, sessions and refresh cookies (ADR 0009); API keys,
  their scopes and limit settings (6.1); the session issued at the end of MCP OAuth sign-in (8.1).
- **M9:** the content and path of the run-event stream and its resume semantics (ADR 0015).
- **M16:** the generated UI client and its middleware (ADR 0011 point 2). The UI does not depend on
  the published TypeScript SDK.
- **M17:** recording the UI origin and the API's public origin at setup (ADR 0009, M17 consequences).
- **Glue repository / ADR 0021:** pinning each released document in `release.yaml`; cross-repo
  regeneration of clients (ADR 0011 point 6).

## Open questions

2. **Unauthenticated endpoints** (login, setup, health) have no key or tenant to limit by; whether
   they are limited per client address is not in the design. *Phase 1 ruling 9:* 60/min per client
   address. *Amended 2026-11-03 (P2-G6):* `/v1/hooks/*` gets 1,200/min per client address instead
   (section 2 point 6).
3. ~~Deprecation header names~~ **Ruled 2026-10-31:** the standard `Deprecation` (RFC 9745, value
   `@<unix seconds>` of the successor's release) and `Sunset` (RFC 8594, IMF-fixdate of that release
   + 12 months), and nothing else; see "Headers M12 adds". The suite pins both names and both formats.
6. ~~Which process delivers outbound webhooks~~ **Decided 2027-01-01 (glue#57):** the `oaf-worker`
   process, which already runs this module's event consumers and M13's (architecture section 1). Not
   `oaf-triggers`: that process exists for inbound work and holds the trigger schemas' grants, and
   outbound delivery needs neither. The job is keyed on its delivery row and holds a bound `job`
   credential (R6), so the process it runs in is an operational choice and not a permission one,
   which is why it could be left this long.
7. ~~MCP OAuth details~~ **Decided 2027-01-01 (glue#57),** in section 2b *MCP OAuth sign-in*:
   registration is dynamic (RFC 7591) and grants nothing by itself; refresh is M1's session refresh,
   because the token is an M1 session; and the workspace is chosen by the user on the consent screen
   and written into the authorization code, so the client never names one.
8. **Health endpoint path.** `GET /v1/health` is assumed; the phase 0 health page in `oaf-api` may use
   another path.

Owners: 2, 3, 8 — M12 at phase 1 start. 6 and 7 were M12's at phase 5 start and are closed above
(2027-01-01, glue#57).

**Resolved in fix round 1 (2026-10-29):** where rate-limit counters live and their defaults (was OQ 1) —
Postgres, `m12_outside_doors.rate_limit_counters`, 300 per key and 1,200 per tenant per minute;
outbound-webhook egress — ruling R18, `M10.proxy_fetch`.

**Resolved in the cross-check (2026-10-29):** how `source = mcp` reaches audit entries (was OQ 4) —
ruling R5, set by the entry point and carried in the call context (kernel 0.2.0 change); outbound
webhook signing secrets (was OQ 5) — ruling R4.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A18 (`oaf.enqueue_webhook_delivery`, phase 5; its owner, grants and body written 2027-01-01,
  glue#57), A186 (`oaf.delivery_binding(uuid)`), A187 (`oaf.finish_delivery_job(uuid, integer,
  text)`), A190 (`oaf.dequeue_delivery_job()`), A188
  (`m12_outside_doors.consume_authorization_code(text)`), A189
  (`m12_outside_doors.register_oauth_client(text, text[], text)`).
- **B:** B1 (outbound webhook signing secrets).
- **C:** C10 (routing to `oaf-orchestrator`), C24 (`check_openapi` and the fourteen-entry allowlist);
  fix round 1: C36 (outbound webhooks through the egress proxy; R18), C37 (rate-limit counters and
  defaults), C39 (the nine guarded endpoints, read from M01); after fix round 1: C50 (the forward-channel
  runner id, set only for a verified `oaf-runner`); phase 3 start: C85 (the `mcp_tool_name()` rule fixed
  in the kernel in phase 3, with the profile row hidden until an MCP server is reported, P3S-19);
  phase 5 start: C108 (outbound webhooks in full), C109 (the MCP server in full), C110 (MCP OAuth in
  full, with the operation names settled), C111 (`createInstallDelegation` and the fourteen-entry
  allowlist). C24 now reads fourteen entries.

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. Section 2 point 6 and OQ 2: `/v1/hooks/*` is exempt from the 60/min unauthenticated limit and gets
   1,200/min per client address (P2-G6); the gateway routes `/v1/triggers…` and `/v1/hooks/…` to
   `oaf-triggers` (P2-G5).

## Phase 3 start amendments (2026-11-13, P3S)

Written by [glue#75](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/75) from the
phase 3 plan's Gaps section. Ruling P3S-19 in [`../rulings.md`](../rulings.md) *Phase 3 start*; README
entry C85. No open question of this contract is closed by it.

1. **`mcp_tool_name()` is fixed now, the profile row waits** (section 2b; P3S-19, C85). This module ships
   in phase 5, but design 6.6 shows an agent's MCP tool name on its profile in phase 3, so the *name
   rule* is fixed in `oaf_kernel.naming` by P3-0a while the *row* stays hidden until an installation
   reports an MCP server. The rule is in section 2b above. Phase 5 must keep it, or every agent's tool is
   renamed once. Nothing in this contract's phase 1 surface changes.

## Amendments (2026-11-26, oaf-api#605)

1. **`If-None-Match` is an allowed request header** (section 2a point 4; oaf-api#605). M06's `getAgent`
   and M08's `getWorkflow` take `If-None-Match` and answer 304 when the draft has not moved; a viewer
   of an agent or workflow someone else is editing polls with it (M06 section 3, M08). It is a request
   header of the public API itself, so it is in the allowed list for the same reason `If-Match` is
   (ruling S0-9). Without it the browser refuses the preflight and a UI on another origin than the API
   never re-reads an open agent or workflow (measured in the browser E2E of 2026-11-26: the builder
   kept showing "Not published" after the agent was published). The kernel's `CORS_ALLOWED_HEADERS`
   carries it; the gateway keeps answering every preflight with that list, and a test in oaf-api
   preflights every header parameter of the published OpenAPI document (which the UI client is
   generated from) and every header the UI client sets itself; a new header parameter in the document
   fails that test, and a header the client sets by hand has to be added to its list. Nothing else
   changes: no new exposed header (`ETag` already is), no new origin, no credentials change.

## Phase 5 start amendments (2027-01-01, glue#57)

Written by [glue#57](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/57), which is
this contract's phase 5 Task 0: the sections design 8 point 2 says are finished and reviewed at phase
5 start. README entries A186–A190 and C108–C111. Open questions 6 and 7 are closed.

1. **This contract is now full** (header; the module map in `README.md` and in
   [`../README.md`](../README.md)). It read "Full for phase 1, **draft** for phase 5" from phase 0
   until today. `check_contracts.py` gained a check for exactly that shape (check 11): a contract the
   module map calls full may not also call itself draft or provisional, in its kind cell, its header
   rows, its headings, or a parenthesis naming something provisional. The check fails against main's
   text, which is how it was shown to read the real thing before the text was written.

2. **Outbound webhooks in full** (sections 1, 2b, 3, 4, 5, 6, 7; C108). The tables with their columns
   and the delivery's uniqueness key; the subscribable set fixed at five event types; the signing
   rule and header names; the retry schedule and what 410 means; the delivery job, its bound `job`
   credential and the three definers behind it; suspension, deletion and what a tenant may not switch
   back on itself.

   **The body carries the event's ids, never its data.** A run's output, its log lines and its tool
   calls do not leave in a delivery: the subscriber is outside the platform, so it is told which run
   finished and fetches what its own credential allows. That also keeps a body small enough that six
   retries are cheap.

3. **The MCP server in full** (sections 2b, 3, 5, 7; C109). One endpoint, the negotiated protocol
   version and its refusal, the tool set with each tool mapped to one public `operationId` and its
   schema generated from the published document, and the rule that permissions are asked of
   `M01.authorize` rather than re-implemented — so `list_tools` and `call_tool` answer the same
   question and an unlisted tool and an unknown one give one code.

4. **MCP OAuth in full, names settled** (sections 1, 2b, 3, 5; C110, closes OQ 7). Six operations,
   named after the RFCs they implement; the two metadata documents at the root, which is where the
   RFCs put them. Dynamic registration that grants nothing by itself, exact redirect-URI matching with
   a mismatch shown rather than redirected, PKCE `S256` required, the workspace chosen on the consent
   screen and written into the code, and the token being an **M1 session** so there is one session
   mechanism and one revocation path. No client-credentials grant: these endpoints cannot produce a
   credential that is nobody's.

   `mcp_oauth_clients` is **installation-scope, with no `tenant_id`** — a correction to section 1's
   phase 0 line, which listed it among the tenant tables. A client registers itself before anyone
   signs in and is used from several workspaces, so there is no tenant to attribute the row to at the
   moment it is written. What carries the tenant is the authorization code and the session.

5. **`createInstallDelegation`** (C111, with M02). A publisher installing a template into its own
   buyer is an outside call now that the SDKs and the MCP server exist, and the in-process
   `M02.issue_install_delegation` had no public door. M02 gains one; it names `{buyer_id}`, so it joins
   the tenant-naming allowlist, which goes from thirteen entries to fourteen. C24's wording and every
   index that repeats the count are updated with it.

6. **Three error codes** (section 5), each in this contract only, with `en` and `es`:
   `mcp.oauth_client_not_found` (404), `mcp.oauth_redirect_uri_invalid` (400),
   `mcp.protocol_version_unsupported` (400).

7. **Open question 6 closed**: `oaf-worker` delivers. It already runs this module's consumers, and the
   job's bound credential means the choice of process is operational, not a permission.

### Review round (2027-01-01, glue#57)

The first round on [#253](https://github.com/OpenAgenticFramework/OpenAgenticFramework/pull/253)
found that the delivery half of this contract did not hold together, and the repairs are above
rather than in a later issue because a Task 0 that ships a rule nobody can implement has not done
its job. What changed, and why each was wrong:

1. **A18 read the emitter.** It was written to take the event's tenant from the emitting module's own
   row, and no definer of M12's may read another module's tables (R24, R33, R38), so its exhaustive
   grant list could not contain the grant its body needed. M12 is now an ordinary event consumer: the
   emitter's own `enqueue_event_job` sets the tenant, and A18 runs under that credential.
2. **A18 took one id for a two-part key.** Each module writes its own outbox and an event id is
   unique only within one, so two emitters could collide. It takes the emitter and the id.
3. **A95 would not have let the enqueue mint.** Its `EXECUTE` list named the owners of A39 and A80
   and M12's role is neither. A grant to call a definer is not a grant that definer's callee honours.
4. **A95 would not have let a retry mint**, and round 2 found that **nothing was authorised to mint
   one anyway**: A187 scheduled the next attempt and no definer could serve it. Both go away with
   A190, which takes a due delivery job and mints for it, first attempt and retries alike.
5. **A18 matched on an event type it had no way to know** (round 2). It reads no emitter table by
   design, and the job row did not carry the type, so the match had no row behind it. A92 records the
   type from the emitter's own row and A156 returns it.
6. **M01 and the README declared two different signatures** for `finish_delivery_job`, and check 7
   passed them, because it confirmed a row existed rather than that it agreed. The check compares
   normalised signatures now, which found two more disagreements that predate this issue.
7. **`Phase 5 (draft):` survived in this contract's own body** (round 2), past a check written to
   stop exactly that: it is not a header row, not a heading, and says draft rather than provisional.
   Check 11 reads label lines now, and a planted fault covers it.
8. **The delivery uniqueness did not constrain the ordinary case.** `resend_of` is null on every
   first delivery and a unique index treats nulls as distinct, so the same event could insert twice
   and deliver twice. `NULLS NOT DISTINCT`.
9. **A187 could not tell a 410 from a reset.** It took a boolean, and the rule turns on which failure
   it was: one deactivates the subscription, the other retries.
10. **Every attempt was promised a row with nowhere to put it.** `webhook_delivery_attempts` exists.

## Amendments (2027-01-02, oaf-kernel#17)

Two values this contract stated were each contradicted by **every** other record that named them, and
the kernel could not implement both. Ruled in favour of the records and the contract brought into line.
The signature is named by `oaf-sdk-python` and `oaf-sdk-typescript` in both their SPEC and their
`how-it-works`, by `oaf-api`'s SPEC and by the design comment on `oaf-kernel#17`; the schedule by
`docs/overview/decisions.md`'s P5-1b row, `oaf-api`'s SPEC and the same comment. None of them changed,
because none of them was wrong.

1. **The signature is one header, not two.** `OAF-Signature: t=<unix seconds>,v1=<hex hmac-sha256>`,
   `v1` over `<t>.<raw body>`. There is no `OAF-Timestamp` header and nothing should send one. The
   signed message is unchanged, so a digest computed under the old wording is still correct; only the
   encoding moved. Shipped in `oaf-kernel#72` as `sign_payload` and `verify_payload`, pinned against a
   digest computed outside Python so the wire format cannot drift silently.
2. **The retry schedule is nine attempts**, at 0, 30 s, 2 min, 10 min, 30 min, 1 h, 3 h, 6 h and 12 h,
   totalling 22 h 42 m 30 s after the first send. Shipped in `oaf-kernel#74` as `RETRY_DELAYS`, whose
   tests name the losing schedule so that a future change in that direction reads as a decision rather
   than a typo.

**Both were found by implementing, not by reading.** Neither contradiction is visible from this
document alone: each needed the kernel, the SDK SPECs and `decisions.md` open beside it. A value
restated across documents gets a fresh chance to be right in each of them and one chance to be
consistent across all of them, and the only reliable check on the second is somebody trying to build
against every copy at once.

**The sources above are named and not counted**, deliberately. Three successive corrections to this
section were all arithmetic: a count that said three while listing four, then a count right for one
value and wrong for the other, then a total the previous two corrections had falsified. None touched
the ruling. A count of the documents stating a value is a second fact to keep in step with the list of
them, and keeping two facts in step is the thing this whole amendment exists because nobody did.

**No subscriber has been told either spelling.** The kernel has implemented the combined header —
that is what the two entries above record — but nothing has yet put it on a wire a subscriber reads:
measured 2027-01-02, `verify_webhook_signature` is absent from both SDKs at `origin/main`, and M12's
delivery job is unbuilt. So this amendment changes a document and a library and no integration.

That is the whole reason it went ahead of `oaf-kernel#17`'s remaining work rather than after it. The
digest is unaffected either way, but the **header a receiver parses** is not: had an SDK shipped the
two-header form first, correcting it would have been a breaking change for every receiver that had
integrated, and the window for making it a documentation fix instead closes the moment one does.
