# ADR 0005 — Knowledge retrieval (M6)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): a run token reaches its own agent's knowledge search (contracts C16; ruling R13); URL knowledge is
> fetched only through M10's `proxy_fetch` with the address check (C42; ruling R18).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31).** Paper ADR, 2026-10-29, revised in fix
round 1. No spike; the retrieval latency and the size thresholds below are design figures, to be
measured in phase 3.

**Measured in phase 3 (recorded 2026-12-04, glue#79).** Retrieval latency per knowledge-set size,
oaf-api `measurements/knowledge_latency.py` on Postgres 16 with pgvector 0.8.0, 30 queries each,
`top_k` 8: with exact search only, hybrid p95 was 54–68 ms at 10,000 chunks and **353–383 ms at
100,000**, over the 200 ms target ([knowledge-2026-11-19.txt](https://github.com/OpenAgenticFramework/oaf-api/blob/main/measurements/results/knowledge-2026-11-19.txt)), so rule 5's
HNSW partial expression index was added; with it, exact below 10,000 chunks and HNSW above, hybrid
p95 is **62.7 ms with recall@10 0.990 at 100,000 chunks** (768 dimensions; 38.5 ms and 0.997 at
1,536), **PASS** ([knowledge-hnsw-2026-11-20.txt](https://github.com/OpenAgenticFramework/oaf-api/blob/main/measurements/results/knowledge-hnsw-2026-11-20.txt)). Both runs were on a shared host
(1-minute load 20–70), so the figures are upper bounds. Uniform random vectors, the reported worst
case, keep the latency but not the recall (0.09–0.12); text embeddings are not uniform, and the gate
is the low-rank set. Rule 1's prompt threshold (min(20,000 tokens, 25 % of the window)) is a policy
value, not a latency: no measurement moved it, and it stays as written.

## Question

How does an agent use its **knowledge** — typed text, uploaded files and URLs on its profile (6.6) —
when that knowledge is larger than fits comfortably in the prompt?

Context from the design and earlier ADRs:

- "Large knowledge is indexed for retrieval; small knowledge goes straight into the prompt" (6.6).
- Embeddings come through the provider layer, from the **tenant's own** provider (6.4, ADR 0001).
  Some providers have no embeddings at all (Anthropic), so a tenant may have none.
- The tenant is the hard data wall; tenant tables use row-level security with a database-derived
  tenant (ADR 0014).
- Uploaded files are stored by M18 (6.10, ADR 0006). Files from outside are untrusted (6.5).
- A box holds no provider key; it reaches providers through the broker (ADR 0019). Platform services
  may use a tenant's secret outside a run only as listed in 6.3.
- Publishing freezes an agent version (6.6).

## Must satisfy

From design section 12, verbatim:

> Works with the tenant's own provider; small knowledge needs no extra service

## Options considered

1. **Postgres + pgvector, with the tenant's embedding provider.** Chunks and vectors live in the
   platform's own Postgres. pgvector: PostgreSQL Licence, maintained by its author with regular
   releases (0.8.x current to my knowledge; HNSW and IVFFlat indexes; iterative index scans for
   filtered queries since 0.8.0). No extra service, but the Postgres image must carry the extension
   (`pgvector/pgvector:pg16` exists; DigitalOcean's managed Postgres is believed to offer pgvector — not
   re-checked). Limits: an index on the `vector` type takes at most 2,000 dimensions, `halfvec` at most
   4,000. Needs an embedding-capable provider.
2. **Prompt-stuffing under a size limit.** Put all knowledge in the prompt, refuse beyond a limit.
   No dependency, works with every provider, exact; cost and latency grow with every call, and large
   knowledge is simply not supported.
3. **Postgres full-text search** (built in: `tsvector`, GIN index). No extension, no embeddings, works
   for every tenant; weaker on paraphrase and cross-language questions.
4. **A separate vector database** (Qdrant, Apache-2.0; Weaviate, BSD-3-Clause; Chroma, Apache-2.0).
   Strong features, but an extra service in `docker compose up`, a second place to enforce the tenant
   wall, and a second thing to back up.
5. **A local embedding model in the platform** (for example fastembed, Apache-2.0, or
   sentence-transformers, Apache-2.0). Works without a provider, but puts model weights and CPU load in
   platform images and is not "the tenant's own provider". An operator who wants local embeddings can
   already run Ollama, which is a provider (ADR 0001).

The earlier product's knowledge handling and parsers were not reviewed here; 6.6 says its parsers cover PDF,
Word and spreadsheets, and whether they are carried in is for M6 to decide after review.

## Decision

**Small knowledge goes into the prompt. Large knowledge is chunked into Postgres and searched by
hybrid retrieval: full-text search always, plus pgvector similarity when the tenant has chosen an
embedding model. No extra service.**

1. **Small or large is decided at publish**, against **the smallest context window among the pinned
   model and every model the agent may fall back to** (its own fallback list, or the tenant's when the
   agent says "use the tenant's"), from the catalogue: knowledge up to **min(20,000 tokens, 25 % of
   that window)** goes into the prompt (both figures tenant-adjustable, with an installation
   maximum). Above that it is indexed. Below it, no index is used and nothing but the prompt is
   involved. The token count comes from ingestion (rule 7), which runs when knowledge is saved to the
   draft, so it is known before publish. The builder sees which mode applies.
2. **Chunks are tenant rows.** `knowledge_chunks(tenant_id, knowledge_set_id, source_id, chunk_no,
   text, tsv, embedding, embedding_model)` with RLS as in ADR 0014. **A knowledge set is immutable and
   shared across versions:** any change to an agent's knowledge creates a new set; each agent version
   references exactly one set, and consecutive versions with unchanged knowledge reference the same
   one. Publishing pins the set, so a published agent's retrieval never changes under it.
3. **Full-text is always built** (`tsvector` with the language configuration of the source, GIN
   index). So every tenant, including one with no embedding-capable provider, gets retrieval.
4. **Embeddings are optional and exact about their model.** If the tenant picks an embedding model
   (from its own providers' catalogue entries), every chunk is embedded with it and the set records the
   model and dimension. Queries **must** be embedded with the same model: there is no fallback to
   another embedding model, because vectors from different models are not comparable. If that model is
   unavailable, retrieval runs full-text only, and **the run view shows it** ("knowledge searched by
   text only: embedding model X unavailable"), not only the trace.
5. **Storage of vectors.** One `halfvec` column without a fixed dimension; search is exact (no
   approximate index) filtered by knowledge set, which is enough for the sizes expected per agent.
   When phase 3 measurement shows a need, add an HNSW **partial expression index** per embedding model
   and dimension, with iterative scans so the tenant filter does not starve results. Models above
   4,000 dimensions are used with a reduced output dimension where the provider allows it, or refused.
6. **Ranking** combines the two lists by reciprocal rank fusion; the top chunks (count and token
   budget set on the agent) go into the prompt with their source names, so answers can cite them.
7. **Ingestion runs in a box when knowledge is saved to the draft** (before any publish), as a system
   run of the owning agent: fetch URLs (under the egress
   policy), parse files (untrusted input, parsed outside the platform processes), chunk, embed through
   the broker, count tokens, and write chunks through the API with the run token. No platform
   process parses
   uploaded files or uses the tenant's key for this. Source files stay in M18.
8. **Queries come from the engine in the box**: it embeds the query through the broker (if the set
   has embeddings) and calls M6's search endpoint with the query text and vector; the API runs both
   searches under RLS and returns chunks.
9. **Re-embedding** (a new embedding model, a changed source) builds a new set; a set's rows are
   deleted when no agent version that can still run, nor the current draft, references it.

## How the decision meets each clause

| Clause | How | Evidence |
|---|---|---|
| Works with the tenant's own provider | Embeddings only from the tenant's own chosen model, through the broker (rules 4, 7, 8); a tenant with no embedding provider still gets full-text retrieval (rule 3) | design — not measured |
| Small knowledge needs no extra service | Small knowledge is prompt-only, no index (rule 1); large knowledge uses only the platform's Postgres (rules 2, 3, 5) | design |
| Tenant wall (ADR 0014) | Chunks are RLS rows; search runs in the API under the request's tenant | design, on 0014's measured mechanism |
| Untrusted outside text (6.5) | Parsing in a box; retrieved chunks from files and URLs mark the run as having read untrusted input | design |

## What this does not settle

- **The thresholds** in rule 1 and the exact-search ceiling in rule 5 were design figures. Rule 5's
  is now measured (*Status*): exact search up to 10,000 chunks, the HNSW partial expression index
  above. Rule 1's stays a design figure (*Status*).
- **Which chunks count as untrusted.** Typed text from a builder is the tenant's own; files and URLs
  are outside text. The marking rule is M9's and M7's (8.1); this ADR assumes files and URLs are
  untrusted.
- **The Postgres image**: pgvector must be in the compose image and available on the hosted Postgres.
  To confirm for DigitalOcean's managed Postgres before ADR 0012's install.
- **Parsers**: which libraries parse PDF, Word and spreadsheets in the box, and their licences.
- **Language configuration** for full-text search in mixed-language knowledge (English and Spanish at
  least).
- Re-ranking with a model, and retrieval over memory notes: later.

## Consequences

- **M6:** owns knowledge sets, chunks, the search endpoint and the small/large decision at publish.
- **M7:** the minimal engine embeds queries through the broker and calls search; engine A agents get
  search as a platform-provided tool.
- **M4:** the catalogue marks embedding models and dimensions (ADR 0001, rule 5).
- **M18:** stores source files; ingestion reads them through links.
- **M9 / M10:** ingestion is a system run in a box with the agent's provider connection bound.
- **`compose.yaml`:** the Postgres service uses an image with pgvector; no other service is added.
- **Backups** need nothing extra: knowledge is Postgres rows plus M18 files.
