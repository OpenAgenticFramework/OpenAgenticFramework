# M04 — Providers

## Header

| | |
|---|---|
| **Module** | M04 Providers: LLM providers, model catalogue, usage counts (`area:llm`) |
| **Status** | Full (phase 0, 2026-10-29) |
| **Repository** | `oaf-kernel` (the provider interface, neutral message format, stream event types, the four protocol adapters, the scripted fake, this contract); `oaf-api` (the M4 service: providers, catalogue, key tests, usage store) — design 8.5, ADR 0001 *Placement* |
| **Owning phase** | 1 |
| **Design sections** | 6.4; 6.3 (service table: "M4 Providers — testing a provider key when it is added"); 6.6 (max spend per run, fallback); 6.13 (usage screen, soft spend limit alert); 8.1 row M4 |
| **ADRs implemented** | 0001 (the whole of it, M4's side); 0005 (catalogue marks embedding models and dimensions); 0019 (broker routes for providers, as a consumer); 0020 (internal calls); 0010 (schema `m04_providers`); 0014 (tenant derived from the credential); rulings R3, R18, R22 |
| **Database schema** | `m04_providers` |
| **Rulings that bind this module** | R2, R3, R10, R11, R16, R17, R18, R22 — the 8 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on** (operations M4 calls on other modules):

- `M01.authorize` — every public operation's permission check (rules section 2).
- `M03.create_secret` — store a pasted provider key (or an AWS access key pair, kind `aws_access_key`) as a tenant vault secret; returns its `sec_…` id, kept as the handle.
- `M03.replace_secret_value` — replace the key behind a handle (key rotation from the providers screen).
- `M03.delete_secret` — delete the secret when the provider is deleted.
- `M03.use_secret` — the plaintext of one secret for one platform-side operation by M4's service identity, audited with the reason (design 6.3 table: "testing a provider key when it is added").
- `M06.count_versions_using_provider` — phase 3: `provider.in_use` counts published agent versions that pin one of the provider's models.
- `M13.record_audit` — one `AuditEntry` per change (rules section 3).
- `M10.proxy_fetch` — every key test and model listing reaches the provider's address through M10's
  egress proxy (ruling R18): a tenant-supplied `base_url` (`openai_compatible`, `ollama`) could otherwise
  reach the internal listener, the database network or cloud metadata. Needed from phase 1 (M10 delivers the
  address check and `proxy_fetch` in phase 1 for this).

The soft spend limit alert is **not** a call: M4 emits `provider.spend_limit.passed` and M13 consumes it
and raises the alert (one path, so a tenant gets one email).

**Called by**: M10 broker (`record_usage`, `get_run_spend`, `get_prices`, `get_provider_route`; ruling R3: M10 owns the route table, M4 supplies provider routes); M3 (`get_provider_secret_handle`, inside `credential_for_broker_provider`, ruling R22); M9 (`get_run_spend` for the run view); M13 (`query_usage`, `provider_error_rates`); M6, M8, M15 (`get_model`, `list_models`, `get_defaults`); M14 (`get_provider`, installation bindings, phase 5); M7 minimal engine and `oaf-box` tools (the `LLMProvider` adapters, in boxes, through the broker); M15 and M16 screens (the public API); M17 first-run step 4 (the public API).

---

## 1. Owns

Schema **`m04_providers`** (ADR 0010 point 2). Every table carries `tenant_id`, has RLS enabled and
forced with one policy on `oaf.current_tenant()` (ADR 0014), and keys are composite
`(tenant_id, id)`.

| Table | Holds |
|---|---|
| `providers` | `id` (uuid; `prv_…` at the boundary), `tenant_id`, `kind` (`anthropic`, `openai`, `openrouter`, `bedrock`, `gemini`, `ollama`, `openai_compatible`), `protocol` (`openai_chat`, `anthropic_messages`, `bedrock_converse`, `gemini`; derived from `kind`), `name`, `base_url` (required for `ollama` and `openai_compatible` and accepted for **no other kind**: any other kind sending one is `request.validation`; scheme `http` or `https`; at most 2,048 characters; the upstream address of every other kind is the default shipped in `model_table.json`), `region` (its own nullable column, `bedrock` only and refused for every other kind; it replaces the earlier "`base_url` is the region for `bedrock`") (ruled 2026-11-03 (run-ahead), oaf-api#17), `secret_handle` (an M3 handle, never the value; null for a keyless Ollama; the secret is an M3 secret of `purpose = provider_key`, `bound_ref` = the `prv_` id, name `provider:<prv_id>` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17)), `status` (`untested`, `ok`, `failing`), `state` (`active` or `deleting`: `deleting` is set by `deleteProvider` before the secret is deleted; a `deleting` row is never used and never listed; see *The provider key in M3*) (ruled 2026-11-03 (run-ahead), review round 1), `last_tested_at`, `last_test_error` (an error code, never provider text that could echo a key), `created_by`, `created_at`, `updated_at` |
| `models` | `tenant_id`, `provider_id`, `model_name` (the provider's model string), `capabilities` (tools, images, long context, reasoning modes, native structured output, embeddings), `context_window`, `embedding_dimensions`, `source` (`listed` from the provider, `maintained` from the shipped table), `seen_at`, `stale_since` (nullable: a refresh keeps a model the provider no longer lists for 30 days, with this set, then deletes it) (ruled 2026-11-03 (run-ahead), oaf-api#17) |
| `model_defaults` | one row per tenant: `assistant_model`, `new_agent_model`, `fallback_order` (list of `(provider_id, model_name)`) — 6.4 *Tenant defaults* |
| `usage_records` | `id` (`use_…`), `tenant_id`, `source` (`broker` or `platform`), `run_id` (null for platform-side key tests), `version_ref` (the run's agent or workflow version, **trusted**: the broker takes it from M1's `BrokerGrant`, not from the box; null for key tests), `provider_id`, `requested_model`, `answered_model`, `input_tokens`, `output_tokens`, `cached_tokens` (each nullable: **unknown is null, never estimated**, ADR 0001 rule 7), `estimated_cost` (`numeric(20,10)`, nullable; `(input_tokens - cached_tokens) * price_in + cached_tokens * price_cached + output_tokens * price_out` from the price table at the time of the call; a needed count or price that is unknown makes the call **unpriced**: cost NULL and the totals' `unpriced_calls` goes up by one; an error call is costed only when the provider returned usage) (ruled 2026-11-03 (run-ahead), oaf-api#17), `latency_ms`, `status` (`ok` or `error`) (ruled 2026-11-03 (run-ahead), review round 1), `label_step_id` and `label_agent_version` (**untrusted labels** from the box, ADR 0001 rule 7), `engine_mismatch` (the engine's event disagreed; broker wins), `at` |
| `outbox` | this module's events, written in the transaction of the change (ruling R10) |
| `spend_limits` | `tenant_id`, `period` (`day` or `month`), `amount numeric(20,6)`, `last_reported_period_start timestamptz`; primary key `(tenant_id, period)`, so at most one row per period; the soft limits that warn (6.4), and the start of the period each was last reported passed in. It replaces "one row per tenant" (ruled 2026-11-03 (run-ahead), oaf-api#17) |

**Not a table: the maintained model table** (capabilities and prices per token where known,
ADR 0001 rule 9) ships as versioned package data in `oaf-api`, released with the platform. It has no
tenant and is never written at run time. Its file is `model_table.json`, shape `{"version": int, "models": [{"kind", "match": "exact" | "prefix", "name", "capabilities", "context_window", "embedding_dimensions", "price_per_input_token", "price_per_output_token", "price_per_cached_token"}]}`, validated by a unit test; it also carries the upstream default address per kind: anthropic `https://api.anthropic.com`, openai `https://api.openai.com/v1`, openrouter `https://openrouter.ai/api/v1`, gemini `https://generativelanguage.googleapis.com`. A listed model's own capabilities win and the table fills only the fields the listing left null (ruled 2026-11-03 (run-ahead), oaf-api#17). It may be seeded from LiteLLM's MIT-licensed model table with
attribution (allowed, not required).

M4 stores **no secret value**: only M3 handles (rules section 6).

## 2. Internal interface

Two interfaces. Types not in the kernel (`ChatRequest`, `Message`, …) are defined by this contract
in `oaf-kernel` next to the protocol.

### 2a. `LLMProvider` — the one provider interface (ADR 0001 rule 1), in `oaf-kernel`

Implemented by the four protocol adapters (`openai_chat`, `anthropic_messages`, `bedrock_converse`,
`gemini`) and by the scripted fake. An adapter instance is constructed with a **base URL and a
credential**: on the platform side **no adapter is constructed**: key tests and model listings are plain requests built by M4 and sent through `M10.proxy_fetch` (section 3), and the adapters' own transport is used only behind the broker (phase 2), never platform-side (ruled 2026-11-03 (run-ahead), review round 1);
inside a box, the broker route `/c/<connection>` and the run's broker token (ADR 0001 rule 8). It
takes no tenant: it has none to take.

```python
class LLMProvider(Protocol):
    async def chat(self, req: ChatRequest) -> ChatResponse:
        """One non-streaming call; tools and a response schema are optional fields of `req`."""
    def stream_chat(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        """Typed events: text delta, reasoning delta, tool-call start / argument delta / end, usage, stop."""
    async def structured(self, req: ChatRequest, schema: JsonSchema) -> StructuredResponse:
        """Answer validated against `schema`; native mode or forced tool call; at most one repair turn."""
    async def embed(self, req: EmbedRequest) -> EmbedResponse:
        """A batch of texts to vectors; raises `llm.capability_missing` on a model that does not embed."""
    async def list_models(self) -> list[ModelInfo]:
        """Models the credential can reach, with the capabilities the provider reports."""
```

Shared types (kernel): `Message` is the **neutral message format** — roles system, user, assistant,
tool call, tool result, file/image parts — plus **opaque parts tagged with the provider and model that
produced them** (signed reasoning blocks, provider tool-call ids), replayed only to that same model
and dropped with a trace note otherwise (rule 2). `ChatResponse` and the `usage` stream event carry
`answered_model` and token counts as the provider reported them, `None` where not reported.

Adapter behaviour that is part of the contract:

- **No fallback, no cross-model retry** (rule 6). The adapter retries only the same call to the same
  model on transport errors and provider 408/429/5xx, a bounded number of times, then raises
  `llm.provider_unavailable` (no answer from the provider), `llm.provider_timeout` (408),
  `llm.rate_limited` (429) or `llm.provider_error` (5xx). The last three carry
  `details.provider_status`. A 5xx the broker made, because it could not reach the provider, is
  `llm.provider_unavailable` (oaf-kernel#12).
- **Structured output is always validated** (rule 4); a second failure raises
  `llm.structured_output_invalid`, never an unvalidated answer.
- **Streams always ask for usage** (e.g. OpenAI `stream_options.include_usage`) (rule 7).
- Fallback to another model is **not here**: it is the engine's (M7), only when the agent allows it,
  as a separate recorded call.

### 2b. `Providers` — the M4 service, called by other modules (ADR 0020, `/internal/m04/v1/…`)

The internal listener `/internal/m04/v1/` is **not phase 1**: `PostgresProviders` is in-process only until a caller in another process needs it (ruled 2026-11-03 (run-ahead), oaf-api#17).

```python
class Providers(Protocol):
    async def get_model(self, ctx: TenantContext, provider_id: str, model_name: str) -> ModelInfo:
        """One catalogue entry with capabilities and price; `model.not_found` if not in the tenant's catalogue."""
    async def list_models(self, ctx: TenantContext, capability: Capability | None, params: PageParams,
                          *, provider_id: str | None = None, model_name: str | None = None,
                          q: str | None = None, cheaper_than: ModelRef | None = None,
                          order: Literal["listed", "price"] = "listed") -> ModelList:
        """The tenant's catalogue, optionally filtered by one capability (e.g. embeddings), and by a
        provider, an exact name, words, or "cheaper than this model" (amended 2026-11-28,
        OpenAgenticFramework#653). Left out, each keeps the pre-amendment rows and order."""
    async def get_defaults(self, ctx: TenantContext) -> ModelDefaults:
        """The tenant's assistant default, new-agent default and fallback order."""
    async def get_provider(self, ctx: TenantContext, provider_id: str) -> Provider:
        """One provider of ctx's tenant as `getProvider` returns it (kind, name, status, last key test; never
        the key or its handle); `provider.not_found` for another tenant's or a deleted one. For M14's
        installation bindings that name a provider (fix round 1)."""
    async def get_provider_route(self, ctx: TenantContext, provider_id: str) -> ProviderRoute:
        """Ruling R22: `provider_id`, upstream base URL, protocol and injection kind (header, or `sign (SigV4)` for Bedrock), for the route table; **never a secret handle** (the broker gets the key from M03.credential_for_broker_provider)."""
    async def get_provider_secret_handle(self, ctx: TenantContext, provider_id: str) -> str | None:
        """M3 only, in-process, inside credential_for_broker_provider after M3 checked the run's providers: the provider's `sec_…` handle (None for a keyless Ollama)."""
    async def get_prices(self, ctx: TenantContext, provider_id: str, model_name: str) -> ModelPrice | None:
        """Price per token where known, for the broker's running cost; None when unknown."""
    async def record_usage(self, ctx: TenantContext, record: UsageRecordIn) -> UsageRecord:
        """Store one LLM call's usage; the broker is the only source of record for calls from boxes."""
    async def get_run_spend(self, ctx: TenantContext, run_id: str) -> RunSpend:
        """The run's recorded total cost and calls, so a restarted broker reloads its running total."""
    async def query_usage(self, ctx: TenantContext, query: UsageQuery, params: PageParams) -> Page[UsageAggregate]:
        """Tokens and estimated cost grouped by provider, model, run, version (agent or workflow, from the trusted `version_ref`) or day; the box's agent-version label is never a grouping key."""
    async def provider_error_rates(self) -> dict[str, float]:
        """Platform health: error rate per provider kind over the last hour, counts only, no tenant data
        (through the `oaf_fleet` aggregate `oaf.provider_error_rates()`, which returns `(kind, error_rate)`
        only: no tenant id, provider id or count, and a kind used by fewer than 3 tenants in the hour is omitted
        so no single tenant is identifiable) (ruled 2026-11-03 (run-ahead), review round 1) (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17)."""
```

`ProviderRoute` (kernel): `provider_id`, `base_url`, `protocol`, `injection` (`header` with the header
name and scheme, or `sign_sigv4` with the region). No handle, no key.

Per-operation declaration (ADR 0020 point 2):

| Operation | Callers (service identity) | Credential kinds accepted | Mutating (idempotency key) | Errors |
|---|---|---|---|---|
| `get_model`, `list_models`, `get_defaults` | `oaf-api` (in-process: M6, M8, M15), `oaf-orchestrator` | `session`, `api_key`, `run`, `delegation` | no | `model.not_found`, `provider.not_found` |
| `get_provider` | `oaf-api` (in-process: M14, phase 5) | `session`, `api_key`, `delegation` (a publisher installing into its buyer) | no | `provider.not_found` |
| `get_provider_route`, `get_prices` | `oaf-runner` (broker), `oaf-orchestrator` (M9, `BoxSpec`; the route only: internal `ProvidersInternalV1.get_prices` is the broker's alone, amended 2026-11-19, oaf-kernel#187) | `run` (the hash the broker resolved from the broker token, ruling R2) | no | `provider.not_found` |
| `get_provider_secret_handle` | `oaf-api` (**in-process only**: M3) | `run` | no | `provider.not_found` |
| `get_run_spend` | `oaf-runner` (broker), `oaf-orchestrator` (run view, ruling R11; and a run tree's total, the sum over the run and its children, amended 2026-11-18, oaf-kernel#173) | `run`, `session`, `api_key`, `delegation` | no | `usage.run_not_found` |
| `provider_error_rates` | `oaf-api` (M13, in-process) | none (installation scope, counts only) | no | — |
| `record_usage` | `oaf-runner` (broker) | `run` — the broker forwards the run's credential hash it resolved from the broker token (`M01.resolve_broker_token` → `BrokerGrant.run_credential_hash`, ruling R2) | yes — the broker's per-call id is the key, so a retried record is stored once | `provider.not_found`, `auth.credential_kind_not_accepted`, `auth.forbidden` (amended 2026-11-16, oaf-api#395: the record's `run_id` is not the forwarded credential's run, or a record stored under the same `call_id` belongs to another run; nothing is written or returned) |
| `query_usage` | `oaf-api` (M13, in-process) | `session`, `api_key`, `delegation` | no | `request.validation` |

`record_usage` input (`UsageRecordIn`), as ADR 0001 rule 7 lists what the **broker derives itself**:
`call_id`, `run_id`, `version_ref` (from the `BrokerGrant`), `provider_id` (from the route), `requested_model` (request body),
`answered_model` (response body or stream), `input_tokens`, `output_tokens`, `cached_tokens`
(nullable), `latency_ms`, `status`; and, **as untrusted labels only**, `label_step_id`,
`label_agent_version`; plus `engine_mismatch` when the broker logged a disagreement. M4 computes
`estimated_cost` from the price table; nothing is billed, limited or enforced on the labels.
**Max-spend refusal is the broker's** (M10), not M4's: M4 only stores and totals.

## 3. Public API

All under `/v1`, all through M12's gateway, all checked with `M01.authorize`. No operation takes a
tenant id. Ids are `prv_…` (provider) and `use_…` (usage record). Lists are `Page[T]` with `limit` and
`cursor` (rules section 9). **No response ever contains a key**, and no request field that carries a
key is ever echoed (6.3: write-only).

| Method and path | `operationId` | Request | Response | Errors | Credential kinds | Permission (action) |
|---|---|---|---|---|---|---|
| `GET /v1/providers` | `listProviders` | `limit`, `cursor` | `Page[Provider]` (never a `state = deleting` row; a list finishes any such delete first) | `request.validation`, `request.bad_cursor` | `session`, `api_key`, `run (on-behalf-of)` (amended 2026-11-28, OpenAgenticFramework#653) | `provider.read` |
| `POST /v1/providers` | `createProvider` | `kind`, `name`, `base_url?` (`ollama` and `openai_compatible` only), `region?` (`bedrock` only), `key?` (write-only; `AwsAccessKey {access_key_id, secret_access_key}` for `bedrock` only, a string for every other kind; **key rules** below) | `201 Provider` including `test: KeyTestResult` and the models found | `provider.kind_unsupported` (including `kind = bedrock` until phase 2), `provider.base_url_required`, `provider.key_required`, `provider.unreachable`, `request.validation` | `session`, `api_key` | `provider.manage` (Admin, 6.1) |
| `GET /v1/providers/{provider_id}` | `getProvider` | — | `Provider` | `provider.not_found`, `request.bad_id` | `session`, `api_key` | `provider.read` |
| `PATCH /v1/providers/{provider_id}` | `updateProvider` | `name?`, `base_url?`, `region?` | `Provider` | `provider.not_found`, `provider.base_url_required`, `provider.key_rejected` (400) and `provider.unreachable` (502) (a new `base_url` tests the **new** value first, through `proxy_fetch`, before anything is stored; on either failure the row and the stored key are unchanged) (ruled 2026-11-03 (run-ahead), review round 1), `request.validation` | `session`, `api_key` | `provider.manage` |
| `PUT /v1/providers/{provider_id}/key` | `replaceProviderKey` | `key` (write-only) | `Provider` with a new `test` | `provider.not_found`, `provider.key_rejected` (400) and `provider.unreachable` (502) (the **new** key is tested first, through `proxy_fetch`; on either failure the stored key and the row are unchanged) (ruled 2026-11-03 (run-ahead), review round 1) | `session`, `api_key` | `provider.manage` |
| `POST /v1/providers/{provider_id}/test` | `testProvider` | — | `KeyTestResult` (`ok`, `error_code?`, `models_found`, `tested_at`) | `provider.not_found`, `provider.unreachable` | `session`, `api_key` | `provider.manage` |
| `DELETE /v1/providers/{provider_id}` | `deleteProvider` | — | `204` | `provider.not_found`, `provider.in_use` | `session`, `api_key` | `provider.manage` |
| `GET /v1/providers/{provider_id}/models` | `listProviderModels` | `limit`, `cursor` | `Page[ModelInfo]` | `provider.not_found` | `session`, `api_key`, `delegation` | `provider.read` |
| `POST /v1/providers/{provider_id}/models/refresh` | `refreshProviderModels` | — | `Page[ModelInfo]` (first page) (the listing is the section 3 request through `proxy_fetch`) | `provider.not_found`, `provider.key_rejected`, `provider.unreachable` | `session`, `api_key` | `provider.manage` |
| `GET /v1/models` | `listModels` | `provider_id?`, `capability?`, `model_name?`, `q?`, `cheaper_than_provider_id?` with `cheaper_than_model_name?`, `order?`, `limit`, `cursor` (all but `capability`, `limit` and `cursor` amended 2026-11-28, OpenAgenticFramework#653) | `ModelList` (`Page[ModelInfo]` and additive optional fields; same amendment) | `request.validation`, `request.bad_cursor`, `provider.not_found` | `session`, `api_key`, `delegation`, `run (on-behalf-of)` (amended 2026-11-28, OpenAgenticFramework#653) | `provider.read` |
| `GET /v1/model-defaults` | `getModelDefaults` | — | `ModelDefaults` | — | `session`, `api_key` | `provider.read` |
| `PUT /v1/model-defaults` | `setModelDefaults` | `assistant_model?`, `new_agent_model?`, `fallback_order` | `ModelDefaults` | `model.not_found`, `model.capability_missing`, `request.validation` | `session`, `api_key` | `provider.manage` |
| `GET /v1/spend-limits` | `getSpendLimits` | — | `SpendLimits` | — | `session`, `api_key` | `provider.read` |
| `PUT /v1/spend-limits` | `setSpendLimits` | soft limit(s), nullable to remove | `SpendLimits` | `request.validation` | `session`, `api_key` | `provider.manage` |

Shapes:

`SpendLimits` (OQ 4, ruled 2026-10-31):

```python
class SpendLimit(BaseModel):
    period: Literal["day", "month"]       # UTC calendar day / UTC calendar month
    amount: Decimal                       # > 0
    currency: Literal["USD"]              # provider prices are in USD; other currencies are later work

class SpendLimits(BaseModel):
    limits: list[SpendLimit]              # at most one per period; [] removes all
```

The total compared is the tenant's estimated spend in that UTC period. `record_usage` takes the limit row `FOR UPDATE`, sums the UTC period, and emits the event only when the total first reaches the amount in that period, which `last_reported_period_start` records (ruled 2026-11-03 (run-ahead), oaf-api#17). `provider.spend_limit.passed` is
emitted **once per limit per period**, by the `record_usage` that first makes the total reach `amount`;
a new period starts fresh. Two limits with the same period are `request.validation`.

- `Provider`: `id`, `kind`, `protocol`, `name`, `base_url`, `region`, `has_key` (boolean), `status`,
  `last_tested_at`, `last_test_error`, `created_by`, `created_at`, `updated_at`. Never the key.
- `ModelInfo`: `provider_id`, `model_name`, `capabilities` {`tools`, `images`, `long_context`,
  `reasoning_modes` (list, empty when none — 6.4: screens offer only what a model supports),
  `structured_output_native`, `embeddings`}, `context_window`, `embedding_dimensions`,
  `price_per_input_token`, `price_per_output_token`, `price_per_cached_token` (each nullable: "where
  known").
- `ModelRef`: `provider_id`, `model_name`. `ModelDefaults`: `assistant_model: ModelRef | null`,
  `new_agent_model: ModelRef | null`, `fallback_order: list[ModelRef]`.

**Key and address rules** (ruled 2026-11-03 (run-ahead), oaf-api#17). A key is required for every kind but `ollama` (`provider.key_required`); a key sent to `ollama` is `request.validation`. `AwsAccessKey {access_key_id, secret_access_key}` is accepted only for `bedrock`; every other kind takes a string. `base_url` is accepted only for `ollama` and `openai_compatible` and `region` only for `bedrock`; sending either to another kind is `request.validation`, as is a scheme other than `http` or `https` or an address over 2,048 characters. `updateProvider` and `replaceProviderKey` follow the same rules.

**Model defaults** (ruled 2026-11-03 (run-ahead), oaf-api#17). `setModelDefaults` replaces all three fields (`assistant_model`, `new_agent_model`, `fallback_order`) in one write. `fallback_order` has at most 8 entries and no duplicates (`request.validation`). `assistant_model` and `new_agent_model` must have `tools = true` (`model.capability_missing`). Every entry must exist in the tenant's catalogue (`model.not_found`).

**Key test at once (6.4).** `createProvider` and `replaceProviderKey` **test the new key first, then store it** (ruled 2026-11-03 (run-ahead), review round 1) (this replaces "store first, then test"): M4 holds the plaintext from the request (and, for `updateProvider` and `testProvider`, obtains it through
`M03.use_secret` for that one operation), builds the request itself (below), holds the plaintext only in memory for
that call, and records the call's usage itself with `source = platform` (ADR 0001 rule 7, last
bullet). **Every such request goes through M10's egress proxy** (`M10.proxy_fetch`, ruling R18): the
proxy resolves the name, refuses private, loopback, link-local, cloud-metadata and platform-internal
ranges, and connects only to the address it checked. An operator allowlist (M10's) admits a specific
on-premises target such as a local Ollama.

**How a key test is built (replaces "calls `list_models` on the platform-side adapter" (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17)).** M4 builds
a plain HTTP request and sends it through `M10.proxy_fetch` with `route_kind = "key_test"`; the secret
travels only in `injected_headers`, and the adapters' own transport is never used for a key test. The
response is parsed in M4.

`<base>` is the provider's `base_url`, or the kind's default from `model_table.json` (all are the same request for a key test and for a model listing) (ruled 2026-11-03 (run-ahead), review round 1).

| Kinds | Request | Default `<base>` | Header carrying the key |
|---|---|---|---|
| `openai` | `GET <base>/models` | `https://api.openai.com/v1` | `Authorization: Bearer <key>` |
| `anthropic` | `GET <base>/v1/models` | `https://api.anthropic.com` | `x-api-key: <key>`, plus `anthropic-version: 2023-06-01` |
| `openrouter` | `GET <base>/models` | `https://openrouter.ai/api/v1` | `Authorization: Bearer <key>` |
| `gemini` | `GET <base>/v1beta/models` | `https://generativelanguage.googleapis.com` | `x-goog-api-key: <key>` |
| `openai_compatible` | `GET <base>/models` | none (`base_url` as the operator gives it, normally ending `/v1`) | `Authorization: Bearer <key>` |
| `ollama` | `GET <base>/api/tags` | none (`base_url` required) | none: no auth header is sent |

Model listing (`refreshProviderModels`, and the models found at `createProvider`) uses these same requests
through `proxy_fetch` with `route_kind = "key_test"` (M10 covers key tests and model listings), never an
adapter's `list_models()` platform-side; the adapters' own transport is used only behind the broker
(phase 2) (ruled 2026-11-03 (run-ahead), review round 1).

A `401` or `403` is `provider.key_rejected`; anything else unreachable or non-2xx is
`provider.unreachable`. Bedrock needs SigV4 signing, which M10 does not do until phase 2, so
`kind = bedrock` is refused with `provider.kind_unsupported` (400) until then and is never stored
untested.

**A refused address is not told apart from a failure.** `M10.proxy_fetch` gives one `egress.unreachable`
for a refused address and a failed connection alike (no oracle, Ruling 4), so M4 answers
`provider.unreachable` (502) for both. The separate refused-address code, with its message, is withdrawn (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17).

**What a key test changes (ruled 2026-11-03 (run-ahead), review round 1).** A key test that cannot reach its target (`provider.unreachable`):
no provider row is created and no stored value changes; the usage row (`source = platform`) and the
`provider.key.tested` event are still recorded; and `testProvider` on an unreachable target sets
`status = failing`.

- `createProvider`: allocate the id, test the plaintext held from the request (it is not yet in M3), and only then store. Unreachable: nothing is created and the answer is `502`. A key the provider **rejected** (`401` or `403`): the provider is stored with `status = failing` and the answer is `201` with `test.error_code = provider.key_rejected` (open question 3, ruled 2026-10-31 stands); `provider.key_rejected` is never raised on this route. This supersedes the earlier "a failed test still creates the provider", which now covers rejection only.
- `updateProvider` with a new `base_url` and `replaceProviderKey` test the **new** value first, through `proxy_fetch`, before storing anything: a rejected value answers `provider.key_rejected` (400), an unreachable one `provider.unreachable` (502), and in both cases the row and the stored key are unchanged.

**The provider key in M3.** The key is an M3 secret of `purpose = provider_key` with `bound_ref` = the
`prv_` id and name `provider:<prv_id>`. M3's public secret routes do not list, replace or delete it (the
`webhook_signing` pattern, R24); only M4 does, through M3's in-process interface, which admits replace and delete of a `provider_key` secret only for caller module M4 (any other caller is `vault.service_not_allowed`) (ruled 2026-11-03 (run-ahead), review round 1). **Create order:** allocate
the id, test (above), `M03.create_secret`, insert the provider row; if the insert fails, delete the secret.
A crash between `create_secret` and the row insert leaves an **orphan secret**: accepted, and named so: it
is unreachable, holds no tenant-visible data, and is removed at tenant purge (ruled 2026-11-03 (run-ahead), review round 1). **Delete
order:** `deleteProvider` sets the row's `state = deleting`, calls `M03.delete_secret`, then deletes the row.
A crash leaves a `deleting` row, which the next `deleteProvider` call (or the next list) finishes; a
`deleting` row is never used (no route, no `get_provider*`, no broker route) and never listed. This replaces
the earlier outbox retry (ruled 2026-11-03 (run-ahead), review round 1). *Whether a failed test
should instead refuse creation is listed under Open questions.*

**Usage views are not here.** The usage screen and the public usage query are M13's (8.1: M13 offers
"query runs, usage, audit"); M13 reads M4's records through `query_usage`. **Handed to M13.**


**Actions** (ruled 2026-11-01; declared as `ActionSpec`s in `oaf-kernel`'s contract module, not in a fake, and checked with `M01.authorize`; operator routes use `M01.require_operator` and declare none):

| `ActionSpec.name` | Operations | `min_role` | `reads_only` | `shareable` | `run_scope` | `job_ok` |
|---|---|---|---|---|---|---|
| `provider.read` | the six routes marked `provider.read` (no key ever returned) | `viewer` | true | false | `none` | false |
| `provider.manage` | the eight routes marked `provider.manage` (6.1: admin) | `admin` | false | false | `none` | false |

Actions guard the **public routes** only (ruled 2026-11-01). The in-service calls of `get_model`, `list_models`,
`get_defaults` and `get_provider` by other modules (M6, M8, M9, M14, M15) under a `run` or `delegation`
credential are not role-checked: they admit the credential kinds in section 2's operations table and derive
the tenant from `ctx`, and return no key.


## 4. Events

Envelope per rules section 4; module prefix `provider`. Each is inserted into `m04_providers.outbox` in
the same transaction as the change it describes and read through the ADR 0015 pattern (ruling R10).

**Emitted**

| `type` | When | `payload` |
|---|---|---|
| `provider.provider.created` | `createProvider` committed | `provider_id`, `kind`, `name`, `status` |
| `provider.provider.updated` | `updateProvider` committed | `provider_id`, `changed` (field names) |
| `provider.provider.deleted` | `deleteProvider` committed | `provider_id` |
| `provider.key.replaced` | `replaceProviderKey` committed | `provider_id` (no key material) |
| `provider.key.tested` | any key test finished | `provider_id`, `ok`, `error_code`, `models_found` |
| `provider.defaults.changed` | `setModelDefaults` committed | `assistant_model`, `new_agent_model`, `fallback_order` |
| `provider.spend_limit.passed` | a `record_usage` made the tenant's total cross a soft limit (once per limit period) | `limit`, `period`, `total`, `currency` |

**Consumed**

| `type` | From | What M4 does |
|---|---|---|
| — | — | None. The tenant's M4 rows (providers, models, model_defaults, usage_records, spend_limits and the outbox) are removed at the end of the 30-day grace by `m04_providers.purge_tenant_rows(uuid)`, owned and migrated by M4's module owner (in `oaf-api` the `_PURGE_OWNER` role), executable by the maintenance role only and refusing unless `oaf.tenant_purge_claimed(uuid)` (README list A, purge paragraph) (ruled 2026-11-03 (run-ahead), review round 1), under M2's grace-end purge (ruling R16; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17). The provider keys themselves are destroyed by M3 with the tenant key at deletion (ADR 0016 point 5). |

## 5. Errors

Codes M4 raises (public API and internal), with their catalogue messages.

| Code | Status | `en` | `es` |
|---|---|---|---|
| `provider.not_found` | 404 | The provider was not found. | No se encontró el proveedor. |
| `provider.kind_unsupported` | 400 | This kind of provider is not supported. | Este tipo de proveedor no es compatible. |
| `provider.base_url_required` | 400 | This provider needs an address. | Este proveedor necesita una dirección. |
| `provider.key_required` | 400 | This provider needs a key. | Este proveedor necesita una clave. |
| `provider.key_rejected` | 400 | The provider did not accept this key. | El proveedor no aceptó esta clave. |
| `provider.conflict` | 409 | The provider refused the request because it conflicts with another one. | El proveedor rechazó la solicitud porque entra en conflicto con otra. |
| `provider.unreachable` | 502 | The provider could not be reached. Check its address and try again. | No se pudo contactar al proveedor. Revisa su dirección e inténtalo de nuevo. |
| `provider.in_use` | 409 | This provider is still in use and cannot be deleted. | Este proveedor todavía está en uso y no se puede eliminar. |
| `model.not_found` | 404 | The model was not found for this workspace. | No se encontró el modelo en este espacio de trabajo. |
| `model.capability_missing` | 400 | This model does not support what was asked of it. | Este modelo no admite lo que se le pidió. |
| `usage.run_not_found` | 404 | No usage was found for this run. | No se encontró uso para esta ejecución. |
| `llm.provider_unavailable` | 502 | The AI provider did not answer. Try again shortly. | El proveedor de IA no respondió. Inténtalo de nuevo en un momento. |
| `llm.provider_error` | 502 | The AI provider had an error. Try again shortly. | El proveedor de IA tuvo un error. Inténtalo de nuevo en un momento. |
| `llm.provider_timeout` | 504 | The AI provider took too long. Try again shortly. | El proveedor de IA tardó demasiado. Inténtalo de nuevo en un momento. |
| `llm.rate_limited` | 429 | The AI provider is limiting requests. Try again shortly. | El proveedor de IA está limitando las solicitudes. Inténtalo de nuevo en un momento. |
| `llm.structured_output_invalid` | 502 | The AI answer did not match the required format. | La respuesta de la IA no coincidió con el formato requerido. |
| `llm.capability_missing` | 400 | The model cannot do this (for example, it does not create embeddings). | El modelo no puede hacer esto (por ejemplo, no genera embeddings). |

Also raised, from the kernel catalogue: `auth.forbidden`, `auth.unauthenticated`, `request.validation`,
`request.bad_id`, `request.bad_cursor`. **`provider.in_use`** is raised when the provider is named in
the tenant's `model_defaults`; from phase 3 also when M6 reports a published version referencing it
(see Open questions).

## 6. The fake

Two fakes ship in `oaf-kernel` before the real code.

**`FakeLLMProvider`** (the "scripted fake" of ADR 0001 rule 10). Constructed with a script: a list of
responses, each either a `ChatResponse`, a list of `StreamEvent`s, a vector batch, or an error. It
returns them in order, records every request it received (for assertions on messages, tools and
schemas), and reports `answered_model` and usage exactly as scripted (including `None` usage, to test
"unknown, never estimated"). Its `structured` validates against the schema like the real layer, so a
scripted invalid answer followed by a valid one exercises the one repair turn, and two invalid ones
raise `llm.structured_output_invalid`. It can be told to raise `llm.provider_unavailable`,
`llm.provider_timeout`, `llm.provider_error`, `llm.rate_limited` (after N bounded retries it records), `llm.capability_missing`. It never falls back.

**`FakeProviders`** (the service). In-memory dicts keyed by `(tenant_id, …)`, tenant taken from the
`TenantContext`, so two contexts never see each other's rows. A key "test" succeeds unless the fake is
told otherwise per provider; models come from a fixture list. It can be told to raise, per operation:
`provider.not_found`, `provider.key_rejected`, `provider.unreachable`, `provider.in_use`,
`model.not_found`, `model.capability_missing`, `usage.run_not_found`,
`auth.forbidden`. `record_usage` is idempotent on `call_id`, totals per run exactly, and emits
`provider.spend_limit.passed` once when a configured limit is crossed (it raises no alert itself). It
stores no key: `M03.create_secret` goes to the M3 fake, which returns a fake handle;
`get_provider_route` returns no handle.

## 7. Contract tests

Run against the fakes and the real implementations (and, for `Providers`, the in-process and HTTP
implementations, ADR 0020).

`LLMProvider` (every adapter on recorded provider responses, plus the fake):

- `test_chat_returns_answered_model_as_reported`
- `test_stream_emits_text_tool_call_usage_and_stop_events_in_order`
- `test_stream_requests_usage`
- `test_tool_call_round_trips_through_neutral_messages`
- `test_opaque_part_is_replayed_to_same_model_only`
- `test_opaque_part_dropped_with_trace_note_on_other_model`
- `test_structured_output_validated_against_schema`
- `test_structured_output_one_repair_turn_then_error`
- `test_structured_output_forced_tool_call_when_no_native_mode`
- `test_embed_returns_vectors_of_catalogue_dimension`
- `test_embed_on_non_embedding_model_raises_capability_missing`
- `test_retries_same_model_only_and_is_bounded`
- `test_never_calls_a_different_model`
- `test_missing_usage_is_none_not_estimated`
- `test_base_url_override_reaches_broker_route` (per adapter; `google-genai` confirmed in phase 1)

`Providers` and the public API:

- `test_create_provider_tests_key_at_once_and_lists_models`
- `test_create_provider_with_rejected_key_is_stored_as_failing`
- `test_key_is_never_returned_by_any_operation`
- `test_key_test_uses_secret_only_for_that_operation_and_is_audited`
- `test_platform_side_key_test_records_usage_with_source_platform`
- `test_ollama_needs_base_url_and_no_key`
- `test_openai_compatible_needs_base_url`
- `test_bedrock_kind_refused_until_phase_2` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) — `provider.kind_unsupported` (400) and nothing stored; replaces `test_bedrock_takes_access_key_pair_and_region`, which returns with phase 2.
- `test_replace_key_retests`
- `test_delete_provider_named_in_defaults_is_refused`
- `test_delete_provider_deletes_its_secret`
- `test_list_models_filters_by_capability`
- `test_model_info_offers_only_supported_reasoning_modes`
- `test_set_defaults_refuses_unknown_model`
- `test_record_usage_is_idempotent_on_call_id`
- `test_record_usage_keeps_requested_and_answered_model_separately`
- `test_record_usage_labels_are_stored_but_not_used_for_totals_or_limits`
- `test_query_usage_groups_by_agent_and_workflow_through_version_ref`
- `test_record_usage_refused_for_non_run_credential`
- `test_get_run_spend_totals_recorded_calls`
- `test_estimated_cost_null_when_price_unknown`
- `test_upstream_defaults_ship_in_model_table` — the four default addresses; `base_url` refused for any other kind. (ruled 2026-11-03 (run-ahead), oaf-api#17)
- `test_base_url_scheme_and_length_validated`, `test_region_is_its_own_column_and_bedrock_only`, `test_key_required_except_ollama_and_key_to_ollama_refused`, `test_aws_access_key_only_for_bedrock` (ruled 2026-11-03 (run-ahead), oaf-api#17)
- `test_estimated_cost_subtracts_cached_tokens_and_unknown_makes_unpriced`, `test_error_call_costed_only_when_provider_returned_usage` (ruled 2026-11-03 (run-ahead), oaf-api#17)
- `test_concurrent_record_usage_emits_limit_event_once` — the limit row taken `FOR UPDATE` (ruled 2026-11-03 (run-ahead), oaf-api#17)
- `test_model_table_json_matches_schema`, `test_listed_capabilities_win_over_table`, `test_refresh_keeps_vanished_model_30_days_stale` (ruled 2026-11-03 (run-ahead), oaf-api#17)
- `test_set_defaults_validates_fallback_cap_duplicates_and_tools` (ruled 2026-11-03 (run-ahead), oaf-api#17)
- `test_soft_limit_passed_emits_event_once_per_period` (M13 raises the alert from the event; M4 raises none)
- `test_key_test_to_private_or_internal_address_answers_unreachable_and_creates_nothing` (R18; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) — loopback, private, link-local, metadata and the internal listener each answer `provider.unreachable` (502) and the provider list stays empty (no separate refused-address code, no oracle); an operator-allowlisted Ollama passes.
- `test_key_test_requests_use_proxy_fetch_with_secret_only_in_injected_headers` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) — per kind: the method, path and header of the table in section 3, `route_kind = "key_test"`, and the adapters' transport never used.
- `test_key_test_maps_401_and_403_to_key_rejected_and_other_failures_to_unreachable` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17)
- `test_update_provider_new_base_url_retests_and_failure_leaves_row_unchanged` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) — answers 502 (a rejected key answers `provider.key_rejected`, 400).
- `test_provider_key_secret_has_purpose_provider_key_and_bound_ref_and_is_unreachable_from_secret_routes` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) — listed, replaced and deleted only by M4; the public secret routes answer `vault.secret_not_found`.
- `test_create_provider_deletes_secret_when_row_insert_fails` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17)
- `test_delete_provider_marks_deleting_and_a_crash_is_finished_by_the_next_delete_or_list` (ruled 2026-11-03 (run-ahead), review round 1) — a `deleting` row is never listed or used.
- `test_create_provider_with_rejected_key_stores_failing_and_unreachable_creates_nothing`, `test_update_provider_and_replace_key_test_new_value_first_and_failure_changes_nothing` (ruled 2026-11-03 (run-ahead), review round 1) — 201 / 502, and 400 / 502 with the row and stored key unchanged; the usage row and `provider.key.tested` are still recorded.
- `test_provider_purge_tenant_rows_counts_rows_before_and_after` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) — `m04_providers.purge_tenant_rows(uuid)`, owned by the module owner (`_PURGE_OWNER`), refuses unless `oaf.tenant_purge_claimed(uuid)`, covers providers, models, model_defaults, usage_records, spend_limits and the outbox.
- `test_provider_route_carries_no_secret_handle` (R22)
- `test_provider_secret_handle_only_for_m3`
- `test_get_provider_returns_own_tenant_provider_without_key_or_handle` (M14 bindings)
- `test_usage_record_keeps_trusted_version_ref_from_broker_grant`
- `test_query_usage_groups_by_provider_model_day`
- `test_provider_error_rates_have_no_tenant_data` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) — only `(kind, error_rate)`; a kind used by fewer than 3 tenants in the hour is omitted; the rate is `count(*) FILTER (WHERE status = 'error')::double precision / count(*)`, not an integer division; `oaf_fleet` holds `SELECT (provider_id, tenant_id, status, at)` on `usage_records` and `SELECT (id, kind)` on `providers` and nothing else on `m04_providers` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_record_usage_accepts_forwarded_run_hash_from_broker` (R2)
- `test_delete_provider_refused_while_published_agent_version_pins_its_model` (phase 3, with M6's fake)
- `test_tenant_a_cannot_see_tenant_b_providers_models_or_usage`
- `test_every_change_writes_one_audit_entry_without_secrets`
- `test_operations_take_no_tenant_id` (`check_openapi` with the allowlist in `contracts/README.md`; M4 adds no entry)
- `test_every_error_code_has_en_and_es`

**The broker's prices** (amended 2026-11-19, oaf-kernel#187), suite `M04RunnerPricesSuite`, over the
internal listener as service `runner`:
`test_runner_reads_the_price_of_a_model_of_its_tenants_provider`,
`test_runner_price_of_an_unpriced_or_unlisted_model_is_none`,
`test_runner_price_of_another_tenants_provider_is_not_found`,
`test_runner_prices_admit_only_a_run_credential`.

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | Everything above: the `LLMProvider` interface, neutral messages, stream events, fake and the four adapters with contract tests on recorded responses and on-demand live smoke tests per provider; the service, public API, catalogue, defaults, key tests, `record_usage` / `get_run_spend` / `get_prices` / `get_provider_route` / `query_usage`, soft limits. First-run step 4 uses `createProvider` (6.15). Phase 1 exit check: "A provider key is added, tested, and never readable again." |
| 2 | First real caller of `record_usage` and `get_provider_route`: the broker (M10), with the diagnostic task's `llm_call` (usage recording starts here). `get_run_spend` and `get_prices` are first called in phase 3 with the running cost and max spend (amended 2026-11-03, P2-G24). Bedrock `sign (SigV4)` injection is M10's. |
| 3 | First in-box callers of the adapters: the minimal engine (M7), the meta assistant (6.7), knowledge retrieval embeddings (ADR 0005). `provider.in_use` also counts published agent versions (`M06.count_versions_using_provider`). |
| 4–5 | No contract change expected. |

## Handed to

- **M13:** the usage screen and public usage query (reads `query_usage`); raising and delivering the
  soft-limit alert, from `provider.spend_limit.passed`.
- **M10:** the broker: per-provider routes, `sign (SigV4)`, usage parsing from responses and streams,
  max-spend refusal with an `oaf-broker:` error, stripping `oaf-` label headers, reloading run totals
  (ADR 0001 rule 7–8).
- **M7:** model fallback, only when the agent allows it, as separate recorded calls (6.4, ADR 0001
  rule 6); the engine's LLM-call event (trace only).
- **M6:** the agent's own fallback list ("its own, or use the tenant's") and max spend per run (6.6);
  conversation memory stored in the neutral format with opaque parts.
- **M9/M16 run view:** showing "the provider and model that actually answered" (6.4) from M4's records.
- **M3:** the AWS access key pair secret kind (ADR 0001 Consequences).

## Open questions

3. ~~A failed key test on create~~ **Ruled 2026-10-31:** store it as `failing`, as this contract says, and
   return the test result so the screen shows why.
4. ~~Soft limit period and currency~~ **Ruled 2026-10-31:** day and/or month, UTC calendar periods,
   USD only, one event per limit per period (`SpendLimits` in section 3).
7. Embeddings on OpenRouter, `google-genai`'s base-URL override and Bedrock API keys are unverified
   (ADR 0001 *What this does not settle*).
8. **Platform-caused retries in usage** (noted 2026-11-03, P2-AG63): usage records do not yet separate a
   call the platform repeated (a lost box resumed, a reconcile, a retried step) from one the tenant's run
   asked for, so a tenant is shown, and would be billed for, both. Owner: M9 with M4 when billing is
   designed (design 10); no phase 2 task.

Owners: 7 — M4 at phase 1 start (3 and 4 ruled 2026-10-31); 8 — M9 with M4 when billing is designed.

**Resolved in fix round 1 (2026-10-29):** outbound address checks for key tests (was OQ 6) — ruling R18,
through `M10.proxy_fetch`; the provider key on the brokered path — ruling R22, the route carries no
handle and the broker calls `M03.credential_for_broker_provider`.

**Resolved in the cross-check (2026-10-29):** provider vs connection routes (was OQ 1) — ruling R3: M10
owns the route table, M4 supplies provider routes through `get_provider_route`, M5 connection routes;
the credential the broker forwards (was OQ 2) — ruling R2; `provider.in_use` from phase 3 (was OQ 5) —
refused while `M06.count_versions_using_provider` is above zero.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A31 (`oaf.provider_error_rates()`).
- **C:** C7 (provider routes, R3), C8 (forwarded run hash, R2); fix round 1: C29 (route without a secret
  handle, `get_provider_secret_handle`, trusted `version_ref`; R22), C36 (key tests through the egress
  proxy; R18).

## Amendments (2026-11-03, run-ahead)

1. **Upstream defaults and address rules.** The four default addresses ship in `model_table.json`; `base_url` only for `ollama` and `openai_compatible`, `http` or `https`, at most 2,048 characters; `providers.region` is its own nullable column, `bedrock` only (supersedes "`base_url` … the region for `bedrock`"); key rules (`provider.key_required`, no key for `ollama`, `AwsAccessKey` for `bedrock` only); ruled 2026-11-03 (run-ahead), oaf-api#17.
2. **Usage cost and spend limits.** The cost formula, unpriced calls, `numeric(20,10)`; `spend_limits` keyed `(tenant_id, period)` (supersedes "one row per tenant"); `record_usage` takes the limit row `FOR UPDATE`; error calls costed only with provider usage; ruled 2026-11-03 (run-ahead), oaf-api#17.
3. **Catalogue and defaults.** The `model_table.json` shape, listed capabilities win, vanished models kept 30 days (`stale_since`), `setModelDefaults` rules, and the internal listener not phase 1; ruled 2026-11-03 (run-ahead), oaf-api#17.
4. `provider.address_refused` is withdrawn: a key test that cannot reach its target, a refused address included, answers `provider.unreachable` (502) and creates no provider row and changes no stored value (`M10.proxy_fetch` gives one `egress.unreachable`, no oracle, Ruling 4). Removed from section 5, the routes' error columns, the fake and section 7; `updateProvider` with a new `base_url` re-runs the key test and on failure answers 502 leaving the row unchanged. Supersedes section 3's earlier "a failed test still creates the provider", which now covers a rejected key only; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17.
5. Key tests are plain HTTP requests built by M4 and sent through `M10.proxy_fetch` (`route_kind = "key_test"`), the secret only in `injected_headers`; the per-kind request is the table in section 3. `kind = bedrock` is refused with `provider.kind_unsupported` until phase 2 (SigV4); ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17.
6. Provider keys are M3 secrets of `purpose = provider_key`, `bound_ref` = the `prv_` id, name `provider:<prv_id>`, managed only by M4 (create order and the `state = deleting` delete in section 3); M03 section 1, section 2 and section 3 amended to match; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17.
7. `oaf.provider_error_rates()` returns `(kind text, error_rate double precision)`, `STABLE`, owner `oaf_fleet`, kinds used by fewer than 3 tenants omitted; `m04_providers.purge_tenant_rows(uuid)` is owned by M4's module owner like every module's purge definer and covers all six table groups, counted before and after in its test; M01 section 2 and README A31 amended; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17.
8. Review round 1 (ruled 2026-11-03 (run-ahead), review round 1): rate formula and `usage_records.status` values (`ok`, `error`); purge definer owned like every other module's; test the new key before storing (create 201 `failing` for a rejected key, 502 for unreachable; update and replace 400 / 502 with nothing changed); `<base>` and default bases per kind, `ollama` `/api/tags` without auth; model listing through `proxy_fetch`, no platform-side adapter; `providers.state` (`active|deleting`) replaces the outbox retry; fewer than 3 tenants; the orphan secret accepted; OpenAgenticFramework/oaf-api#17.

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. Section 8: usage recording starts in phase 2 (Task 2b, the diagnostic `llm_call`); the running cost
   and max spend in phase 3 (P2-G24).
2. OQ 8: usage records do not yet separate platform-caused retries from tenant runs (P2-AG63).

## Amendments (2026-11-16, oaf-api#395)

1. **`record_usage` checks the run** (section 2 declaration). `auth.forbidden` when the record's `run_id`
   is not the forwarded credential's own run, and when a record already stored under the same `call_id`
   belongs to another run; nothing is written and the stored row is not returned. The tenant was already
   the credential's. Ruling 1 on oaf-api#395.

## Amendments (2026-11-18, oaf-kernel#173)

1. **The internal declaration of `get_run_spend`** (section 2 declaration table; ADR 0020 point 2).
   `ProvidersInternalV1.get_run_spend` in `oaf_kernel.contracts.m04_providers`: `GetRunSpend(run_id)` →
   this contract's `RunSpend`. Callers `oaf-runner` (the broker reloads its running total) and
   `oaf-orchestrator` (the run view and the spend cap); kinds `run`, `session`, `api_key`, `delegation`,
   the table in full; not mutating; no secret; error `usage.run_not_found`.
2. **A run tree's total is a sum** (M09 *Amendments (2026-11-18, oaf-kernel#173 and oaf-kernel#166)*).
   M09's `Run` has no usage field. The total of a run tree is the sum of `get_run_spend` over the run and
   its children, computed by M9 through this declaration.

## Amendments (2026-11-19, oaf-kernel#187)

oaf-runner#73 (the broker's running cost and max spend) refuses every model call of a run with
`max_spend` in production: the broker reserves a call's maximum cost at M4's prices before forwarding
it, and `get_prices` had no internal declaration, so the deployed broker has no price source and fails
closed. oaf-runner#74 wires it once declared.

1. **`ProvidersInternalV1.get_prices`** (section 2 declaration table; ADR 0020 point 2):
   `GetPrices(provider_id, model_name)` answered with `PriceAnswer(price: ModelPrice | None)`. Caller
   `oaf-runner` only (the broker), kind `run` (the hash the broker resolved from the broker token, R2);
   not mutating; no secret; error `provider.not_found` for a provider that is not the forwarded
   credential's tenant's, or is deleted. `price` is `None` exactly when the in-process `get_prices`
   answers `None`: the model is not in the provider's catalogue, or none of its three prices is known.
   An unknown model is not an error. The table's `oaf-orchestrator` row is the route's: the worker
   prices nothing, so it is not a caller of this declaration.
2. **Section 6**: `FakeProvidersInternal` over `FakeProviders`, reading the bound credential as a
   mounted handler does. **Section 7** gains four names in their own suite (above).
3. **What each dependent must add with its pin bump.** `oaf-api` mounts `ProvidersInternalV1`, and
   `mount_internal` needs a method for every declared operation, so it serves `get_prices` in the same
   change: the in-process `get_prices(ctx, request.provider_id, request.model_name)` under the
   forwarded run credential, answered as `PriceAnswer(price=…)`, with a harness for
   `M04RunnerPricesSuite` calling the listener as service `runner` (every name passes, 0 skipped).
   `oaf-runner` wires `internal_client(ProvidersInternalV1, …).get_prices` as the broker's
   `PriceSource` (reading `.price`) in place of `prices=None`.


## Amendments (2026-11-25, OpenAgenticFramework#456)

1. **A tool result part may record whether it is outside content** (section 2, shared types).
   `ToolResultPart` gains `untrusted: bool | None = None`. `true` means the result may carry outside
   content (M07 rule 7), `false` means the engine that produced it knew it did not, and `None` (or the
   key absent) means **nobody recorded it**, which every reader treats exactly like `true`. Only an
   engine sets it, from the verdict it acted on when the result was made; adapters never send it to a
   provider. It is serialized only when set, so a part without it reads the same to a reader on an
   older kernel.
2. **Why it exists.** Conversation memory (M06 threads, M15 conversations) stores these parts and a
   resumed run replays them. Without a recorded verdict a replay cannot tell an assistant's
   `agents.get` result from a web page, so it had to count every replayed result as outside content,
   which turned a run untrusted on its first resume and switched off the per-tool approval settings
   for the rest of it (M07 rule 7, as amended below the same day).
3. **Rollout order.** Readers first: `oaf-api` (which validates the parts it stores and serves) takes
   the kernel with the field before `oaf-engines` writes it, or a stored turn is refused. **Roll
   forward only**: once an engine has stored a verdict, a reader on an older kernel refuses that turn,
   so oaf-api must not be rolled back below the kernel that carries the field. Engines write it only
   on assistant conversations (M07), which bounds what such a rollback would break.

## Amendments (2026-11-28, OpenAgenticFramework#653)

**Why.** The meta assistant could not answer *"switch this agent to a smaller, cheaper model from
our OpenRouter provider"*: it has no tool over this catalogue, and the route it would need refused
its credential. M15 *Amendments (2026-11-28, OpenAgenticFramework#653)* adds the tool. The comparison
is here, once, in the query, and not in a prompt.

1. **`listModels` filters** (section 3). Each is optional; a row answers when it passes every one sent:
   - `provider_id`: one provider of `ctx`'s tenant; an unknown one, another tenant's or a
     `state = deleting` row is each `provider.not_found`.
   - `model_name`: the exact, whole name, case-sensitive.
   - `q`: at most 200 characters, read with **the same word rule as `M05.listTools`** (M05 *B7. Tool
     search*; one shared kernel function). A model matches when **any** word is found in its
     `model_name` or its provider's `kind` or `name`. **`q` only filters and never ranks.**
   - `cheaper_than` (`ModelRef {provider_id, model_name}`; on the wire the two
     `cheaper_than_…` parameters, one without the other is `request.validation`): only models whose
     input and output rates are **both known, neither higher than the reference's and at least one
     lower**, on a provider whose `status` is not `failing`, and not an `embeddings` model, which
     answers nothing. A reference that is not in the tenant's catalogue, or whose rates are not both
     known, answers no rows and `empty_because: "reference_price_unknown"` (or `no_provider`, which
     point 2 puts first, when the tenant has none).
   - `order`: `listed` (the default, `(provider_id, ordinal)`, the order the route already answers, so
     the AI & Tools **model picker** does not move) or `price`, which is the total order
     `(price_per_input_token nulls last, price_per_output_token nulls last, provider_id, model_name)`.
     It is an order for reading and **not a claim about cost**: only `cheaper_than` says cheaper.
2. **The response is additive; the route stays wire-compatible.** `ModelList` keeps `ModelPage`'s two
   fields with their types: `items` and `next_cursor` (`str | null`). Each item, `ListedModel`, keeps
   `ModelInfo`'s eight: `provider_id` (`str | null`), `model_name`, `capabilities`, `context_window`,
   `embedding_dimensions`, `price_per_input_token`, `price_per_output_token` and
   `price_per_cached_token`. `listProviderModels` and `refreshProviderModels` keep `ModelPage` as it is.
   - Added to an item, **optional and nullable**: `provider_name` and `provider_status`, joined in the
     same query (`models` and `providers` are this module's, and `models`' foreign key is
     `(tenant_id, provider_id)`).
   - Added to the page, **optional and nullable, and absent or `null` unless `cheaper_than` is sent**:
     `reference` and `empty_because`. **`reference`** is the `cheaper_than` model's own `ListedModel`
     row, on every page and whatever the other filters are; `null` when it is not in the tenant's
     catalogue (the reason is in `empty_because`). `empty_because` is `null` when `items` is non-empty,
     else the first that holds of: `no_provider` (the tenant has none), `reference_price_unknown`,
     `no_models` (no row in the tenant, or in `provider_id` when sent), `no_match`; after a `cursor`
     only the first two are answered, since an empty later page is otherwise the end of the list.
3. **`provider.read` is unchanged**: `run_scope` stays `none`, so a plain run reaches neither `listModels`
   nor `listProviders`, which admits the same credential and changes in nothing else, and the
   assistant's run reaches them only through its `allowed_operations` (R12, R20), with the
   on-behalf-of user's `provider.read` as the ceiling. No `OperationReads` row is needed, and no key is
   in the answer.
4. **Section 7** gains:
   - `test_list_models_filters_by_provider_and_refuses_another_tenants_provider`
   - `test_list_models_model_name_is_exact`
   - `test_list_models_q_matches_any_word_and_never_ranks`
   - `test_list_models_cheaper_than_needs_neither_rate_higher_and_one_lower` (one lower and one higher,
     both equal, and a null in either rate are each left out; a known `0` is a rate)
   - `test_list_models_cheaper_than_leaves_out_failing_providers_and_embeddings_models`
   - `test_list_models_cheaper_than_an_unpriced_or_unlisted_reference_says_so`
   - `test_list_models_carries_the_reference_row_with_cheaper_than` (its rates and provider, on every
     page, also when a filter leaves it out; a half-priced reference is its row with
     `reference_price_unknown`; an unlisted one, another tenant's included, is `null` with it)
   - `test_list_models_price_order_pages_without_repeating_or_dropping_a_row`
   - `test_list_models_response_is_additive` (the pre-amendment fields keep their names and types in the
     OpenAPI document, every added one is optional and nullable, and without `cheaper_than`
     `reference` and `empty_because` are absent or `null`, an empty page included)
   - `test_list_models_carries_the_providers_name_and_status`
   - `test_list_models_empty_because_names_the_first_reason_that_holds`
   - `test_list_models_default_order_is_unchanged_by_this_amendment` (negative control)
   - `test_list_models_and_list_providers_admit_an_on_behalf_of_run_and_refuse_a_plain_run`
5. **Rollout:** `oaf-kernel` (the signature, the types, the fake), then `oaf-api` (the two routes). No
   broker, adapter or `model_table.json` change.
