# ADR 0020: Internal service calls between `oaf-…` processes

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the credential
> kinds of point 2 (contracts C1, C5, C56; rules.md Gap 4); the run credential's minting in point 4
> (contracts C4, C43); work with no user (contracts C6, C48; rules.md Gap 15); M3 running only in
> `oaf-api` (C49); `M01.run_scope` for M3 (C63); in-process module identities (C32). Its own two
> amendments to ADR 0014 (points 2 and 4) are applied in ADR 0014. See
> [*Amendments (2026-10-29)*](#amendments-2026-10-29) at the end.

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31).** Phase 0, 2026-10-29; revised 2026-10-29 in
fix rounds 1–3. Settled without a spike; the kernel's declaration format, HTTP adapter and middleware are
built in phase 1 (rules.md Gap 2).

## Question

The API, orchestrator, triggers, runner and egress proxy are separate processes in separate
repositories (8.5). When one calls another synchronously, which transport carries the call, how does
the callee know which service is calling, how is the call typed from the `oaf-kernel` contracts, and
how does the tenant reach the callee without breaking "a module never accepts a tenant id as an
ordinary input"?

## Must satisfy (verbatim)

From design section 12, "Internal service calls":

> Between `oaf-…` processes: authenticated service identities, typed from `oaf-kernel` contracts, works on one machine and on Kubernetes

Related lines:

> **Tenant context:** every call carries the caller's tenant, taken from the credential. A module
> never accepts a tenant id as an ordinary input. (8.2)

> **Modules inside one repository still talk only through their contracts**, so a module can move to
> its own repository later without changing its callers. (8.5)

## What already does not need this

ADR 0015 puts events and worker wake-ups in Postgres, and ADR 0014 makes enqueue and dequeue definer
functions. So "start a run", "a run changed state" and "work is waiting" are database operations,
not service calls. What remains is a short list of request/response calls, for example: the runner
asking M3 for a credential for the broker; the orchestrator asking the runner to start or stop a box;
the orchestrator asking M6/M8 for a frozen definition; the run-start bundle check (ADR 0018).

## Options considered

1. **HTTP/JSON on an internal listener, with service tokens and kernel-typed clients** (chosen). The
   contracts are already Python `Protocol`s and Pydantic models in `oaf-kernel`, with fakes. One
   generic HTTP adapter implements any contract `Protocol` from its models, so the same interface has
   three implementations (fake, in-process, HTTP) and the contract tests run against each. Uses the
   stack already chosen (FastAPI, MIT; httpx, BSD-3-Clause), and plain HTTP is easy to
   trace and debug.
2. **gRPC** (grpcio, Apache-2.0). Strong typing and HTTP/2 streaming, but a second schema language
   (protobuf) next to the Pydantic contracts, generated code to keep in step, heavier native wheels,
   and HTTP/2 needs care through some load balancers. The typing it adds we already have.
3. **A message bus** (NATS, RabbitMQ). Good for fan-out, which Postgres already does for us (ADR
   0015); awkward for request/response; one more stateful service in every install. Rejected.

## Decision

**HTTP/JSON on a separate internal listener, typed by `oaf-kernel` contracts, authenticated by a
per-service token, with the end caller's credential carried for tenant derivation.**

1. **Internal listener.** Each service serves internal operations on a second port (`:9000`), never on
   the public one. On one machine it is reachable only on the compose internal network; on Kubernetes
   a NetworkPolicy admits only the listed caller services. Box networks never route to it (ADR 0019).
2. **Typing.** Each contract in `oaf-kernel` declares its operations (a `Protocol`), request and
   response models, error codes (8.2's error shape), **which service identities may call each
   operation**, and **which credential kinds it accepts on whose behalf** (`session`, `api_key`, `run`,
   `delegation`, or none for the no-tenant operations of point 4; **amended 2026-10-29**: also `job`,
   `approval_link` and `file_link` where the owning contract admits them, and `run (on-behalf-of)` for the
   assistant's tools; a `broker` token is never accepted by any operation).
   - **How the callee learns the kind.** It holds only the forwarded hash, and `oaf_app` cannot read
     `oaf.credentials` (ADR 0014). So the kind is obtained **inside the scoped transaction**, as the
     statement right after the scope is set, from a definer lookup **`oaf.current_credential_kind()`**:
     plpgsql, `STABLE`, `SET search_path = pg_catalog`, no arguments, returning the kind of the
     credential named by `app.credential_hash` only when `oaf.current_tenant()` is not NULL for that
     transaction, and NULL otherwise. For every operation that declares at least one credential kind,
     the adapter refuses when the kind is NULL or not in the operation's list, **before any data
     query** of the operation runs; nothing else in the transaction has touched tenant data by then.
     Operations declared with **no** credential kind (the no-tenant operations of point 4) take no
     forwarded credential, skip this lookup and are exempt; they are refused if a credential is
     forwarded to them.
   - **Amendment to ADR 0014** (applied 2026-10-29, ADR 0014 *Amendments* item 4): add
     `oaf.current_credential_kind()` to the definer-function allowlist, executable by `oaf_app`,
     `oaf_worker` and `oaf_auth`, pinned by signature like every other definer function.

   The kernel's HTTP adapter turns a `Protocol` into a client and mounts a server router
   from the same declaration, so path, method and models cannot drift. Paths carry the contract's major
   version (`/internal/m03/v1/…`).
3. **Service identity.** Each service has a token generated at first boot (256 random bits) and
   registered as a hash in `oaf.service_identities`. **Each service receives only its own token**: a
   per-service secret file on compose (compose `secrets:` granted to that one service) and one
   Kubernetes Secret per service on the cluster; there is no shared secrets volume holding every
   token. A callee verifies a caller by hash through a definer lookup and never holds another
   service's token. A call sends `Authorization: Service <token>`; the callee resolves the identity and
   checks the contract's allow-list for that operation. **Caller names** (ruled 2026-10-31): a
   declaration's allow-list uses the bare service identity name — the compose service name and the
   `service` stored in `oaf.service_identities` (`api`, `orchestrator`, `runner`, `triggers`, …).
   Contract prose that says `oaf-orchestrator` means service `orchestrator`. Rotation: two valid tokens per service for an
   overlap window. These tokens act on **no** tenant data by themselves.
4. **Tenant.** A call made on behalf of a request or run carries, in `OAF-On-Behalf-Of`, the caller's
   **credential hash** and the tenant the caller resolved, as one pair. **The bearer value itself is
   never forwarded.** The callee uses the pair only to set `app.credential_hash` and `app.tenant_id`
   in its `scoped_transaction` (ADR 0010), exactly as the API does (ADR 0014), so the **database
   derives the tenant** and a wrong pair yields zero rows; no internal operation takes a tenant id as
   an input. The hash is a bearer value at the database layer (ADR 0014), so it is **treated as a
   secret**: never logged, never put in a trace attribute, never stored, held only in request-scoped
   state.
   - **Calls for a user** forward the hash of that user's session or API key.
   - **Calls for a run** forward the hash of the run credential that `oaf.dequeue_job()` minted for
     that job (ADR 0014), held with the job in one per-job object. **Amended 2026-10-29 (contracts C4,
     C43):** the run credential is minted by the claim, `oaf.claim_run()`, and lives one claim; a non-run
     job's calls forward the `job` credential `oaf.dequeue_job()` minted.
   - **Work with neither a user nor a run** — schedules, webhooks and other triggers, sweepers, key
     rotation, retention — does not borrow a credential. It acts through a **definer function keyed on
     its own row** (the trigger, schedule or retention row), which takes the tenant from that row, as
     ADR 0014 requires for enqueue paths ("each needs a definer path keyed on the trigger's own row").
     **Amended 2026-10-29 (contracts C6, C48; ruling R6):** such a definer only **enqueues**; the work
     itself is a job and runs under the `job` credential `oaf.dequeue_job()` mints (or a `run`
     credential when it is a run). Installation-scoped maintenance (purge, installation sweeps, the box
     sweeper across tenants, retention, scheduled master-key rotation) runs under the maintenance role
     through definers keyed on its own rows, and a consumer of another module's events reads them only
     through that module's own reader definers.
   - **Operations with no tenant** (health, installation settings for the operator) are separate
     operations, declared with no accepted credential kind, and say so in the contract.
   - **Amendment to ADR 0014's open bug class** (applied 2026-10-29 in ADR 0014): add the row *"Internal callee holding many callers' credentials — a forwarded
     credential hash or resolved tenant kept beyond its call, or crossed between concurrent calls —
     enforced by holding the pair only in a request-scoped `contextvar` set per call, the same rule as
     the API request context; a concurrent multi-tenant test per internal service; owner: every service
     with an internal listener."*
5. **Encryption in transit.** On one machine, plain HTTP on the internal network. Across nodes on
   Kubernetes, the same rule as ADR 0019 item 4: an encrypting CNI on the node pools, or TLS on the
   internal listener from an **internal service CA**. That CA is a trust root of its own, **separate
   from ADR 0017's runner CA**: a runner certificate is never accepted on an internal listener, and a
   service certificate never on the runner endpoint. Phase 6 picks CNI or TLS.
6. **Behaviour on every call.** A deadline header (`OAF-Deadline`) propagated and enforced; W3C
   `traceparent` so one trace spans services (6.13); an idempotency key on every mutating operation,
   so a retried call is safe; retries only on idempotent or keyed operations, with back-off.
7. **Compatibility.** Within a contract major version, changes are additive, as for the public API
   (6.11), so during a rolling deploy an N-1 caller works against an N callee. A major change keeps the
   old path for one release.
8. **Placement.** Addresses come from the deployment (compose service names; Kubernetes Service DNS),
   written by the generated `compose.yaml` and Helm values, with no hand-edited file.

## How the decision meets each clause

| Clause | How |
|---|---|
| Between `oaf-…` processes: authenticated service identities | Per-service tokens checked on every call, plus a per-operation allow-list in the contract (point 3) |
| typed from `oaf-kernel` contracts | Client and server both generated from the kernel `Protocol` and models (point 2) |
| works on one machine | Compose internal network, service names (points 1, 8) |
| and on Kubernetes | Service DNS, NetworkPolicy on the internal port, encryption across nodes (points 1, 5, 8) |
| Tenant from the credential, never an input (8.2) | The caller's credential hash (never the bearer) is forwarded with its resolved tenant only to set ADR 0014's two values, and the database derives the tenant; run work forwards its dequeue-minted run credential; work without a user or run uses definer paths keyed on its own row (point 4) |
| Modules talk only through contracts (8.5) | In-process and HTTP implementations share one `Protocol`, so moving a module changes no caller (point 2) |

## What this does not settle

- Mutual TLS as the identity mechanism (it would combine points 3 and 5); revisit in phase 6 with
  the internal service CA of point 5 (never ADR 0017's runner CA).
- Streaming internal calls (for example log tails between services); none is needed yet, and events go
  through Postgres.
- Whether a service token leaking from one container should be detected (unusual caller address);
  logged as a phase 2 hardening item.

## Consequences

- **`oaf-kernel`:** the contract declaration format with per-operation caller lists, the HTTP adapter
  (client and router), deadline, trace and idempotency middleware, and contract tests that run against
  fake, in-process and HTTP implementations.
- **Every service repository:** an internal listener; its own service token from its own secret; the
  request-scoped `contextvar` for the forwarded pair and a concurrent multi-tenant test.
- **M1:** `oaf.service_identities` and its definer lookup, and `oaf.current_credential_kind()`, both
  under ADR 0014's guard; a test that a forwarded hash of a disallowed kind is refused with no data
  query issued.
- **M17:** generates service tokens at first boot, one secret per service; the chart creates one
  Secret per service.
- **Glue repository:** NetworkPolicies for the internal port in the chart.

## Amendments (2026-10-29)

Applied by the architecture document ([`../README.md`](../README.md)).

1. **Credential kinds** (point 2; contracts C1, C5, C56; ruling R20): as amended in point 2. The kernel literal
   follows in `oaf-kernel` 0.2.0 (contracts C23; not part of this document).
2. **M3 runs only in `oaf-api`** (contracts C49; ruling R23). `oaf-auth` never holds the master key or
   M3 code: it reads sign-in client secrets, seals and opens TOTP seeds, and gets a new tenant's wrapped
   key (`M03.create_tenant_key_for_signup`, after the sign-up transaction commits) through M3's internal calls
   over this ADR, and holds no database grant on any M3 function (Ruling (2026-10-29) T11).
3. **Run scope for M3** (contracts C63; ruling R37). `M01.run_scope(run_id)` returns a run's recorded
   scope (providers, connections) to M3 over this ADR's internal call, so M3 never reads M1's tables.
4. **In-process modules** (contracts C32). Modules that share `oaf-api` (M4, M5, M12, M13) are told
   apart by an audited module identity bound at startup. That identity is **not** a security boundary;
   the boundary is the process's service identity of point 3.
5. **No-user work** (point 4; contracts C6, C48): as amended in point 4.
6. **Separate hosts without Kubernetes** (design 6.15 step 1; Ruling (2026-10-29) T2 in
   [`../rulings.md`](../rulings.md)). Supported by this ADR as written: every address comes from the
   deployment (point 8), every call carries a service identity (point 3), and calls between hosts are
   encrypted as point 5 requires across nodes (TLS from the internal service CA, or an encrypting
   network; mutual TLS as the identity mechanism stays the option *What this does not settle* revisits).
   Not yet exercised: a phase 2 gate installs the API, orchestrator, trigger workers and runner on
   separate hosts and runs the smoke and isolation suites against it.

## Amendments (2026-10-31)

7. **Idempotency on the callee** (point 6; `OpenAgenticFramework#106`, `oaf-kernel#43`). The key alone
   is not enough: the callee must remember it.
   - **Caller:** a mutating call needs a key bound by the caller, derived from the logical operation so
     a retry after a restart sends the same key. The client never mints one.
   - **Callee:** the kernel ships the middleware and a migration helper (SQL text and the pinned
     guard expressions); **each callee runs that helper in its own migration, so the tables live in the
     callee's own schema** and belong to the callee. The kernel still owns no runtime data.
   - **Two tables, so a key never crosses a tenant** (corrected 2026-10-31, `oaf-kernel#43`; a key alone
     is caller-chosen and not unique across tenants):
     - `oaf_internal_idempotency` for operations that take a credential: `tenant_id` NOT NULL, primary
       key `(tenant_id, service, operation, key)`, `actor_id`, `request_hash`, `response_json`,
       `created_at`. FORCE row-level security with the standard pinned tenant policy (ADR 0014), so a
       lookup sees only the call's derived tenant. The stored `actor_id` must equal the call's actor;
       a different actor with the same key is `request.idempotency_mismatch`, so a response is never
       replayed to someone else in the same tenant.
     - `oaf_internal_idempotency_installation` for no-tenant operations (ADR 0020 point 4,
       `no_tenant_transaction`): primary key `(service, operation, key)`, no tenant column, on the
       guard's installation-table allowlist.
   - **Grants:** on both tables, the callee's own service login (in `oaf-api`, `oaf_app`) gets `SELECT`
     and `INSERT` only, and no other login gets anything. No `UPDATE` or `DELETE` for anyone: rows leave
     only through the sweeper definer below.
   - **Where it is tested:** deduplication is a property of the HTTP adapter, because only a call over
     the network can lose its response. Fakes and in-process calls do not deduplicate and say so. The
     kernel's adapter tests cover it, and each callee's real-database suite proves its tables (cross-
     tenant, cross-actor, lost response). No module's contract suite repeats it.
   - **Sweeping:** each callee defines one allowlisted definer, `<schema>.sweep_internal_idempotency()`,
     which deletes rows older than 24 hours from both tables; `oaf_sweeper` gets `EXECUTE` on it and
     nothing else (decision `OpenAgenticFramework#42`).
   - **Guard entries** live in each callee's own guard manifest (in `oaf-api`,
     `src/oaf_api/db/guard/manifest.py`), not in the kernel.
   - The row is inserted **in the handler's transaction**, so the mutation and its record commit together.
     Same key, same `request_hash` (and, for a tenant call, the same tenant and actor): the stored
     response is replayed and the handler does not run.
     Same key, different `request_hash`: `request.idempotency_mismatch` (422).
   - **A concurrent duplicate waits, and never runs its handler** (revised 2026-10-31, `oaf-kernel#52`).
     Before the handler, the middleware takes `pg_advisory_xact_lock` on a hash of
     `(tenant or none, service, operation, key)`, bounded by the call's deadline
     (`platform.deadline_exceeded`, 504, if it runs out). Holding the lock, it looks the key up: found
     means replay; absent means run the handler, then insert the row in the same transaction. The lock
     ends with the transaction. So a duplicate never runs its handler, and side effects outside the
     database happen once. A hash collision only serialises two unrelated calls.
   - **Operations that return a secret are not deduplicated.** An operation whose contract declares
     `returns_secret=True` (today `M01.issue_broker_token` and `M03.use_secret`) never stores its
     response; a retry mints a new token or reads again, both harmless. Only these operations send a
     `SecretStr` value over the internal call; for every other operation the adapter keeps masking it.
     Neither the request nor the response of a `returns_secret` call is ever logged.
8. **Listener order and limits** (`OpenAgenticFramework#106`, `oaf-kernel#44`). The deadline is parsed
   and checked **before** the service-token lookup; the lookup runs inside
   `min(time left, 2 s)` and a timeout answers `platform.unavailable` (503), never a pass. The body is
   read as a stream with a byte cap (default 1 MiB, settable per operation in the contract);
   over the cap answers `request.too_large` (413), whatever `Content-Length` says.
9. **Kernel catalogue codes** added for points 7 and 8:

   | Code | Status | `en` | `es` |
   |---|---|---|---|
   | `request.too_large` | 413 | The request body is too large. | El cuerpo de la solicitud es demasiado grande. |
   | `platform.unavailable` | 503 | The service is not available right now. Try again shortly. | El servicio no está disponible en este momento. Inténtalo de nuevo en un momento. |
   | `request.idempotency_mismatch` | 422 | This idempotency key was already used with a different request. | Esta clave de idempotencia ya se usó con otra solicitud. |

## Amendments (2026-11-03, phase 2 start)

10. **Point 5 for the separate-hosts gate** (P2-G23, [`../rulings.md`](../rulings.md) *Phase 2 start*;
    ruling T2). Phase 2's separate-hosts gate puts services on different machines before phase 6 picks
    CNI or TLS. It runs on an **encrypting network** — a WireGuard mesh the gate script sets up between
    the hosts — which point 5 already accepts as the encrypting-network option. Internal TLS from the
    internal service CA stays phase 6, so phase 2 builds no product code for a choice phase 6 makes.
    Until then an operator who places services on separate hosts without an encrypting network has
    plain HTTP between them; the install guide says so.
