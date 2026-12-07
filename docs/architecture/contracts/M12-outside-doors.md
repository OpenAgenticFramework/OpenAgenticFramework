# M12 — Outside doors

## Header

| | |
|---|---|
| **Module** | M12 Outside doors: REST gateway, API versions, rate limits; later outbound webhooks, MCP server, SDKs (`area:api`) |
| **Status** | Full for phase 1, **draft** for phase 5 (phase 0, 2026-10-29) |
| **Repository** | `oaf-api` (gateway, OpenAPI document, rate limits; phase 5: webhook subscriptions and deliveries, MCP server); `oaf-sdk-python`, `oaf-sdk-typescript` (SDKs, Apache-2.0); `oaf-kernel` (this contract) — design 8.5 |
| **Owning phase** | 1 (gateway, `/v1`, OpenAPI, rate limits, API version policy) — **full**; 5 (outbound webhooks, MCP server incl. OAuth sign-in, SDKs, narrow key scopes and per-key limits) — **draft** |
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

Phase 5 (draft):
- `M01.authorize` — MCP tools are checked exactly as the REST operation they map to; a key's narrow scope is evaluated inside it (scope narrows the role, never widens it).
- `M01.issue_oauth_client_session` — MCP OAuth sign-in: the user signs in through M1's own login, and M1 issues the session for the chosen workspace.
- `M01.rate_limit_for` — per-key limit settings (phase 5).
- `M03.create_secret`, `M03.replace_secret_value`, `M03.delete_secret`, `M03.use_secret` — outbound webhook signing secrets are stored encrypted by M3 and used by M12 to sign (ruling R4; M12 joins design 6.3's out-of-run list).
- `oaf.enqueue_webhook_delivery(uuid)` (definer in M01's `oaf` schema) — each delivery is a job keyed on its delivery row (ruling R6).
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

Phase 5 (draft), same schema, every table with `tenant_id` under RLS (ADR 0014):
- `webhook_subscriptions` (`id` `whs_…`, URL, event types, active, signing-secret handle, created_by)
- `webhook_deliveries` (`id` `whd_…`, subscription, event id, attempt count, next attempt, last status,
  last response code, delivered_at) — the delivery log with "resend" (6.11)
- `mcp_oauth_clients` and authorization codes for the MCP authorization flow (only what M1 does not
  hold; sessions themselves are M1's)
- `outbox` — none planned in phase 5 (M12 emits no module events); listed so a later event has its home (ruling R10)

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

### 2b. Phase 5 (draft) — operations only

Phase 5 (ruled 2026-10-31): `WebhookDelivery`, `McpTool` and `McpResult` are defined by phase 5 Task 0b
in `oaf-kernel`; until then the kernel omits these two protocols, not even as types.

```python
class OutboundWebhooks(Protocol):
    async def deliver(self, event: Event) -> None:
        """Fan an event out to the tenant's matching subscriptions; signed, retried with back-off."""
    async def resend(self, ctx: TenantContext, delivery_id: str) -> WebhookDelivery:
        """Queue a new attempt of a logged delivery."""

class McpServer(Protocol):
    async def list_tools(self, ctx: TenantContext) -> list[McpTool]:
        """Tools the caller's role (and key scope) allows; each maps to one public operationId."""
    async def call_tool(self, ctx: TenantContext, name: str, arguments: dict) -> McpResult:
        """Run the mapped public operation with the caller's own context and permissions."""
```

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

### Phase 5 (draft) — operations listed, detail at phase 5 start

Outbound webhooks (credential kinds `session`, `api_key`; permission `webhook.manage`, Admin):

| Method and path | `operationId` |
|---|---|
| `GET /v1/webhooks` | `listWebhookSubscriptions` |
| `POST /v1/webhooks` | `createWebhookSubscription` (returns the signing secret **once**) |
| `GET /v1/webhooks/{subscription_id}` | `getWebhookSubscription` |
| `PATCH /v1/webhooks/{subscription_id}` | `updateWebhookSubscription` |
| `DELETE /v1/webhooks/{subscription_id}` | `deleteWebhookSubscription` |
| `POST /v1/webhooks/{subscription_id}/secret` | `rotateWebhookSecret` |
| `GET /v1/webhooks/{subscription_id}/deliveries` | `listWebhookDeliveries` |
| `POST /v1/webhooks/deliveries/{delivery_id}/resend` | `resendWebhookDelivery` |

MCP server (6.11): one MCP endpoint (`/v1/mcp`, streamable HTTP), authenticated by an API key **or**
by OAuth sign-in (the MCP authorization flow). Tools, each mapping to a public operation:
list and run published agents and workflows; check run status and fetch results; answer approvals;
and, for keys whose role allows it, create and change agents, workflows and connections. **Same
permissions as the REST API.** OAuth endpoints (names provisional): `getOAuthServerMetadata`,
`getProtectedResourceMetadata`, `registerOAuthClient`, `authorizeOAuth`, `exchangeOAuthToken`,
`revokeOAuthToken`. An OAuth-connected client **acts as the user who signed in, in the workspace they
chose**; the token it holds is a `session` credential issued by M1.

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

**Emitted.** Phase 1: none. Phase 5 (draft): none planned; the delivery log is a table, not events.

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

6.11's list ends in "…": the subscribable set is every event type the platform documents for
tenants, fixed at phase 5 start.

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

Phase 5 (draft): `FakeOutboundWebhooks` records deliveries instead of sending, signs with a fixed
test secret, and can be told a target fails N times; `FakeMcpServer` maps tool calls onto the module
fakes.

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

Phase 5 (draft, finished at phase 5 start):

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
| 5 | Outbound webhooks, the MCP server with API-key and OAuth sign-in, the SDKs, narrow key scopes and per-key limits (with M1). Exit: a sample website using only the SDK; an outside agent drives the platform through MCP. This draft is finished and reviewed at phase 5 start (design 8, point 2). |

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
6. **Which process delivers outbound webhooks** (`oaf-api` worker or `oaf-triggers`). How it opens a
   transaction is ruled (R6: a job keyed on the delivery row).
7. **MCP OAuth details:** dynamic client registration, refresh for MCP clients, and how a workspace
   is chosen on the consent screen (ADR 0009 leaves the redirect and consent screens to M12 and M1).
8. **Health endpoint path.** `GET /v1/health` is assumed; the phase 0 health page in `oaf-api` may use
   another path.

Owners: 2, 3, 8 — M12 at phase 1 start; 6, 7 — M12 at phase 5 start.

**Resolved in fix round 1 (2026-10-29):** where rate-limit counters live and their defaults (was OQ 1) —
Postgres, `m12_outside_doors.rate_limit_counters`, 300 per key and 1,200 per tenant per minute;
outbound-webhook egress — ruling R18, `M10.proxy_fetch`.

**Resolved in the cross-check (2026-10-29):** how `source = mcp` reaches audit entries (was OQ 4) —
ruling R5, set by the entry point and carried in the call context (kernel 0.2.0 change); outbound
webhook signing secrets (was OQ 5) — ruling R4.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A18 (`oaf.enqueue_webhook_delivery`, phase 5).
- **B:** B1 (outbound webhook signing secrets).
- **C:** C10 (routing to `oaf-orchestrator`), C24 (`check_openapi` and the thirteen-entry allowlist);
  fix round 1: C36 (outbound webhooks through the egress proxy; R18), C37 (rate-limit counters and
  defaults), C39 (the nine guarded endpoints, read from M01); after fix round 1: C50 (the forward-channel
  runner id, set only for a verified `oaf-runner`); phase 3 start: C85 (the `mcp_tool_name()` rule fixed
  in the kernel in phase 3, with the profile row hidden until an MCP server is reported, P3S-19).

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
