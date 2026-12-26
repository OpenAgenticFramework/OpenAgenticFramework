# ADR 0001 — LLM provider layer (M4)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): rule 8's `sign (SigV4)` kind is applied to ADR 0019 rule 1; providers' broker routes come from
> `M04.get_provider_route`, which returns the route and provider id, never a secret handle, and the
> broker gets the key through `M03.credential_for_broker_provider` within the run's recorded providers
> (contracts C7, C29).

## Status

**Accepted** on approval of the architecture document (approved 2026-10-29, merged as #31). **The
`google-genai` base-URL condition was met in phase 1:** measured on `google-genai` 2.34.0,
`HttpOptions(base_url=...)` is honoured and requests are composed under the broker route
(oaf-kernel#13). The proposed fallback — not offering Gemini — is withdrawn and is not needed
(amended 2026-11-04, OpenAgenticFramework#174). Paper ADR, 2026-10-29, revised in fix round 1. No
spike. **Amends ADR 0019 rule 1** (a SigV4 signing injection kind, rule 8; applied 2026-10-29).

## Question

Does the platform call LLM providers through an existing provider library or through a thin layer of
its own, and where does that layer run?

Context from the design and earlier ADRs:

- Tenants bring their own keys, so many providers are essential (6.4, section 10).
- Every LLM call records the provider and model that **actually** answered; a published agent falls
  back to another model only if the agent itself allows it (6.4, "no silent model switch").
- Usage is counted per run, per agent, per day (6.4), and enough is recorded to price per run later
  (section 13).
- Conversation memory stores tool calls and their results (6.6), so the message format must
  round-trip tool work.
- The minimal engine, workflow agent nodes and tools run **inside boxes** (6.6, 6.10). A box reaches a
  provider only through the broker, with a broker-only token, never the key (ADR 0019). Platform-side
  use of a provider key is limited to the services in the 6.3 table; M4's entry is "testing a provider
  key when it is added".

## Must satisfy

From design section 12, verbatim:

> One internal interface for chat, tools, streaming, structured output across every provider in 6.4

Design constraints from 6.4, verbatim:

> **Providers at launch of phase 1:** Anthropic, OpenAI, OpenRouter, AWS Bedrock, Google (Gemini),
> Ollama and any OpenAI-compatible endpoint (which covers most local and hosted alternatives).

> the requirement is one internal interface for chat, tool calls, streaming, structured output **and
> embeddings** (used by knowledge retrieval, 6.6), with the provider's differences hidden behind it.

> Every LLM call records the provider and model that actually answered, and the run view shows it.

## Options considered

The seven providers speak **four wire protocols**: OpenAI Chat Completions (OpenAI, OpenRouter,
Ollama's OpenAI-compatible endpoint, any OpenAI-compatible endpoint), Anthropic Messages, AWS Bedrock
(Converse and InvokeModel) and Google Gemini (`generateContent`). Every option has to cover these four.

1. **LiteLLM.** One `completion()` / `embedding()` call over a very wide provider list, OpenAI-shaped
   in and out, with streaming, tool calls, `response_format` and a model price and context-window
   table. Licence: MIT for the core; the repository also holds an `enterprise/` directory under a
   separate commercial licence — whether anything under it ships in the PyPI package was not checked
   here. Maintenance: very active, releases several times a week. Trade-offs: it covers everything on
   day one, but it is a large dependency with a fast-moving surface; normalising every provider to the
   OpenAI shape loses provider-specific parts we must keep (for example Anthropic's signed thinking
   blocks, which must be sent back unchanged to continue a tool-using conversation); it has its own
   retry, fallback and routing features, each of which must be proven off to keep "no silent model
   switch"; and its usage figures are its own interpretation of each provider's response.
   *Whether LiteLLM preserves Anthropic's signed thinking blocks across a tool-using conversation was
   not verified; the concern is the general one that a normalised format must carry such parts.*
2. **A thin own layer over the vendor SDKs.** The interface is ours (in `oaf-kernel`); four adapters,
   one per wire protocol, use the official SDKs: `openai` (Apache-2.0), `anthropic` (MIT),
   `google-genai` (Apache-2.0, licence believed correct, not re-checked) and `boto3`/`botocore`
   (Apache-2.0). All four are maintained by the vendors themselves. Trade-offs: four adapters to write
   and keep current as providers add features; in exchange every behaviour that matters to us — which
   model answered, usage, retries, fallback, the message format we store — is code we own and test.
3. **Pydantic AI's model layer.** Model classes for OpenAI, Anthropic, Gemini, Bedrock and others,
   with OpenAI-compatible providers (Ollama, OpenRouter) through the OpenAI model; streaming, tools and
   structured output. Licence: MIT. Maintenance: the Pydantic team, active, 1.x since 2025 (the exact
   release was not re-checked). Trade-offs: a clean typed design, but the model layer is shaped for its
   own agent loop and message types, which would become our stored conversation format; and **whether
   it offers an embeddings interface at the time of writing was not verified** — if not, embeddings
   need a second layer anyway.

The earlier product's provider handling was not reviewed here.

## Decision

**A thin own layer: one provider interface defined in `oaf-kernel`, implemented by four protocol
adapters over the vendors' official SDKs, used in the same form on the platform side (with the key)
and inside boxes (through the broker, with a broker token).**

1. **The interface** has five operations: `chat` (non-streaming), `stream_chat` (an async stream of
   typed events: text delta, reasoning delta, tool-call start / argument delta / end, usage, stop),
   `structured` (chat whose answer must match a JSON Schema), `embed` (a batch of texts → vectors) and
   `list_models` (with capabilities). Tool calls and structured output are arguments of `chat` and
   `stream_chat`, not separate code paths.
2. **One neutral message format** — system, user, assistant, tool call, tool result, file/image parts —
   is what M6 stores as conversation memory. A provider-specific part that must be sent back verbatim
   (signed reasoning blocks, provider tool-call ids) is kept as an **opaque part tagged with the
   provider and model that produced it**. It is replayed only to that same model and dropped, with a
   trace note, if the conversation continues on another.
3. **Adapters:** `openai_chat` (OpenAI, OpenRouter, Ollama, any OpenAI-compatible endpoint, each a
   configuration of base URL and auth), `anthropic_messages`, `bedrock_converse` (embeddings through
   `InvokeModel`), `gemini`. A new provider that speaks one of these protocols is configuration, not
   code.
4. **Structured output** uses the provider's native JSON-Schema mode where the catalogue says the
   model has one, and a forced single tool call whose input schema is the output schema where it does
   not. **The layer always validates the answer against the schema** and allows at most one repair
   turn; a second failure is an error the engine sees, never an unvalidated answer.
5. **Embeddings are a capability, not a promise.** The catalogue marks which models embed and with how
   many dimensions. Anthropic has no embeddings endpoint of its own; whether OpenRouter offers one was
   not verified. A tenant whose providers cannot embed still gets knowledge retrieval (ADR 0005).
6. **No fallback, no retry across models, inside the layer.** The adapter retries only the same call
   to the same model on transport errors and provider 408/429/5xx, with a bounded count. Falling back to
   another model is done only by the engine, only when the agent's own settings allow it (6.4), and is
   a separate, recorded LLM call.
7. **Usage has one source of record: the broker** (Ruling, fix round 1). For every call from a box,
   the broker's record is the only source for usage, for "the model that answered", and for max-spend
   enforcement. The engine's LLM-call event is trace only.
   - **Derived by the broker itself:** tenant, run and connection (from the broker token and its
     bindings), provider (from the connection), requested model (from the request body), **the model
     that answered** (from the response body or stream; OpenRouter and alias names can differ from the
     request), input / output / cached tokens as the provider reports them, latency and status.
   - **Taken from the box only as untrusted labels:** step id and agent version, sent in an `oaf-`
     request header that the broker strips before forwarding. They group records in the run view;
     nothing is billed, limited or enforced on them.
   - **Written through M4's contract** (a `record_usage` operation over the internal service call of
     ADR 0020), never into M4's tables. The broker keeps a per-run running cost (catalogue prices from
     M4) and **refuses the next call** with an `oaf-broker:` error once the run's max spend is reached,
     so a limit overshoots by at most the calls in flight when it is reached (a streamed call's cost
     is known only when it ends, and a run may have several calls open at once). The running total is reloaded from M4 after
     a broker restart.
   - **On disagreement** with the engine's event (different model, different tokens), the broker's
     record wins and the mismatch is logged against the run.
   - Missing usage is recorded as unknown, never estimated as if reported. The adapters always ask for
     usage in streams (for example OpenAI's `stream_options.include_usage`).
   - Platform-side calls (key tests) are recorded by M4 itself with the same fields.
8. **Where it runs.**
   - *Platform side* (M4 in `oaf-api`): testing a key and listing its models (6.3 table), using the
     key from the vault for that one operation.
   - *Inside boxes* (the minimal engine in `oaf-engines`, tools in `oaf-box`): the same adapters, with
     the base URL set to the broker route of the run's provider connection (`/c/<connection>`) and the
     credential set to the run's broker token (ADR 0019). The SDKs used must accept a base-URL
     override, and all four do — measured 2026-11-03 (oaf-kernel#13) on `google-genai` 2.34.0
     (`HttpOptions(base_url=...)`), `openai` 3.42.1, `anthropic` 2.4.0 and `boto3`/`botocore`
     1.43.123 (`endpoint_url`, unsigned mode), each composing the API path under the route. On those
     versions each sends its credential in a header (`x-goog-api-key` for `google-genai`,
     `authorization` for `openai` and `anthropic`; `botocore` unsigned sends none, the broker signs),
     never in the path or query string. That is a property of these versions, not a guarantee, and
     is what lets an adapter record the URL a request went to. **The meta assistant** is an agent on the minimal engine in a box (6.7, Ruling), so its
     model calls take this path too.
   - *In the broker* (`oaf-runner`): the adapters' response and stream parsing, for rule 7.
   - **Bedrock — a new injection kind, `sign (SigV4)`, amending ADR 0019 rule 1** (which names only
     header injection). In the box the adapter sends unsigned requests (botocore's unsigned mode) to
     the broker. The broker strips `/c/<connection>`, sets the upstream regional host, and signs the
     request — method, upstream path, query, headers and body hash — with SigV4 for `bedrock`, using
     botocore's signer. Request bodies are small JSON and are read whole before signing; responses
     stream through unchanged.
   - **The Bedrock credential is a static access key pair** (an IAM user limited to Bedrock invoke
     calls), stored as a tenant vault secret under ADR 0016. Chosen over role assumption because a
     tenant can create and paste it on any install, while assuming a tenant's role needs an AWS
     identity of the installation itself, which a self-hosted install does not have; and because the
     key never leaves the broker, a short session would buy little. Role assumption can be added as a
     second kind on the hosted version. AWS has also introduced bearer-style Bedrock API keys, which
     would be plain header injection; not verified here.
9. **The catalogue** (M4) holds per-model capabilities (tools, images, long context, reasoning modes,
   native structured output, embeddings and dimensions) and prices per token where known, filled from
   `list_models` plus a maintained table. Seeding that table from LiteLLM's MIT-licensed model table,
   with attribution, is allowed and not required.
10. **Tests.** `oaf-kernel` ships a scripted fake of the interface. Each adapter has contract tests on
    recorded provider responses (including streams with tool calls) and a live smoke test per provider
    run on demand with test keys.

LiteLLM is rejected because the properties this platform must guarantee — which model answered, no
hidden fallback, a stored message format that round-trips provider-specific parts, usage parsed the
same way in the broker — would be guarantees about a large third-party library's internals, re-checked
on every upgrade. Pydantic AI is rejected because its message types would become our stored format and
its embeddings support is unverified.

## How the decision meets each clause

| Clause | How | Evidence |
|---|---|---|
| One internal interface | Five operations in `oaf-kernel` (rule 1); every caller, platform side or in a box, uses it | design — not measured |
| Chat, tools, streaming | `chat` / `stream_chat` with tool definitions and typed stream events (rule 1) | design |
| Structured output | Native mode or forced tool call, always validated (rule 4) | design |
| Embeddings (6.4) | `embed` on every adapter whose provider has an embedding endpoint; capability in the catalogue (rule 5) | design |
| Across every provider in 6.4 | Four protocol adapters cover the seven providers (rule 3) | design; each adapter's contract tests in phase 1 |
| Records the model that actually answered (6.4) | The broker derives it from the response and is the only source of record (rule 7); no fallback inside the layer (rule 6) | design |
| Usage counted (6.4) and max spend per run (6.6) | Broker records through M4's contract and refuses calls past the run's limit (rule 7) | design |
| Fits ADR 0019 (no key in the box) | In-box adapters use broker routes and the broker token; Bedrock signed by the broker, amending 0019 rule 1 (rule 8) | design; Bedrock signing not measured |

## What this does not settle

- **Placement (settled by Ruling, fix round 1):** the adapters live in `oaf-kernel`, as the expression
  library does, and are used by `oaf-api` (key tests through M4), `oaf-engines` and `oaf-box`, and the
  broker in `oaf-runner`. Recorded here so ADR 0021 pins one version for all four.
- **Broker usage parsing for every protocol**, including Bedrock's binary event-stream encoding, and
  SigV4 signing in the broker: requirements on M10, not measured. The broker's added time for parsing
  and signing counts against ADR 0019's per-call budget (its Decision 7).
- Pydantic AI embeddings, OpenRouter embeddings and Bedrock API keys were not verified.
  (`google-genai`'s base-URL override was verified in phase 1; rule 8.)
- Prompt caching hints and image/file input limits per provider: adapter details for phase 1.

## Consequences

- **`oaf-kernel` (M4's contract):** the interface, the neutral message format, the event types, the
  fake, **the four adapters** and the `record_usage` operation. Four vendor SDKs become pinned
  dependencies of `oaf-kernel`, upgraded deliberately.
- **M4 / `oaf-api`:** the catalogue, key testing, the usage store behind `record_usage`, and the usage
  views' data.
- **M6:** stores conversation memory in the neutral format, including opaque parts and their tags.
- **M7 / `oaf-engines`:** the minimal engine owns model fallback, as separate recorded calls, and only
  when the agent allows it.
- **M10 / `oaf-runner`:** broker routes for each provider protocol; the `sign (SigV4)` injection kind
  (ADR 0019 rule 1 amended); usage parsing from responses, including streams; `record_usage` calls to
  M4; max-spend refusal; stripping of the `oaf-` label headers.
- **M3:** a vault secret kind for an AWS access key pair (ADR 0016).
- **M13:** usage and cost views read M4's records; per-run totals support per-run pricing later.
