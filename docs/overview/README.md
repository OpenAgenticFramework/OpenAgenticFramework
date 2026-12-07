# How OpenAgenticFramework fits together

Start here. This page explains, with pictures, what the platform is, which repository builds which
piece, how the pieces talk, how a request and a run flow through them, and how the work is split and
tracked. It links to the detailed documents; it does not replace them.

| If you want… | Read |
|---|---|
| what the platform must do, and why | the design (not published) |
| how it is built (processes, storage, ADRs) | [the architecture](../architecture/README.md) |
| the exact interface of a module | [`architecture/contracts/`](../architecture/contracts/README.md) |
| rules every module follows | [`architecture/rules.md`](../architecture/rules.md) |
| decisions taken so work could continue | [`architecture/rulings.md`](../architecture/rulings.md) |
| the order of work, task by task | the [roadmap](roadmap.md) (the phase plans are not published) |

---

## 1. What it is, in one picture

An installation runs **agents** (an LLM plus tools) and **workflows** (a graph of steps) for many
**tenants** (workspaces). Every run executes in its own throw-away **box** (a container). Secrets live
only in the **vault**; a box never holds a long-lived secret, it calls out through a **broker** that
adds the credential on the way out.

```mermaid
flowchart LR
  subgraph people[People and programs]
    builder[Builder<br/>makes agents and workflows]
    operator[Operator<br/>installs and runs the platform]
    buyer[Buyer tenant<br/>uses a publisher's app]
    outside[Outside apps and agents<br/>SDK, REST, MCP]
  end

  subgraph platform[OpenAgenticFramework installation]
    ui[Web UI]
    api[Public API /v1]
    engine[Run engine<br/>orchestrator + runner]
    box[(Boxes<br/>one per run)]
    broker[Broker and egress proxy<br/>adds the secret on the way out]
    vault[(Vault)]
  end

  subgraph world[Outside services]
    llm[LLM providers]
    tools[Tool services<br/>GitHub, Slack, HTTP APIs, MCP servers]
    smtp[Email, object store, KMS]
  end

  builder --> ui
  operator --> ui
  buyer --> ui
  outside --> api
  ui --> api
  api --> engine
  engine --> box
  box -- "the only way out" --> broker
  broker --> llm
  broker --> tools
  api --> vault
  api --> smtp
```

---

## 2. The repositories and how they depend on each other

Thirteen repositories in the `OpenAgenticFramework` organisation. **`oaf-kernel` is the hub:** it
holds every module's contract (types, fakes, contract tests) and the shared rules, so every service
depends on it and never on each other's code. **This glue repository** holds the design, the plans,
the epics and `release.yaml`, which pins one exact version of every piece.

```mermaid
flowchart TB
  glue["OpenAgenticFramework (glue)<br/>design, plans, epics,<br/>release.yaml, compose, integration suite"]
  kernel["oaf-kernel<br/>contracts, fakes, contract tests,<br/>db access, internal calls, shared rules"]

  api["oaf-api<br/>M1-M6, M8, M12-M15, M17, M18<br/>+ the oaf-auth process"]
  orch["oaf-orchestrator<br/>M9 runs, ledger, interpreter"]
  trig["oaf-triggers<br/>M11 webhooks, schedules, watchers"]
  runner["oaf-runner<br/>M10 boxes, broker, egress proxy"]
  rrunner["oaf-remote-runner<br/>M10 program for other machines"]
  boxr["oaf-box<br/>M9 step executor, M5 built-in tools"]
  engines["oaf-engines<br/>M7 minimal engine, engine A"]
  ui["oaf-ui<br/>M16 design system + every screen"]
  sdkpy["oaf-sdk-python"]
  sdkts["oaf-sdk-typescript"]
  sample["oaf-sample-app"]

  kernel --> api & orch & trig & runner & rrunner & boxr & engines
  api -- "OpenAPI document" --> ui & sdkpy & sdkts
  sdkts --> sample
  glue -. "pins versions + digests of" .-> api & orch & trig & runner & boxr & engines & ui & rrunner
```

| Repository | Modules | Ships as | Built in phase |
|---|---|---|---|
| `OpenAgenticFramework` | — (glue) | the install (`compose.yaml`, Helm values, `release.yaml`) | 0 onwards |
| `oaf-kernel` | every contract; M4 adapters; M8 expression library | Python package | 1 onwards |
| `oaf-api` | M1, M2, M3, M4, M5, M6, M8, M12, M13, M14, M15 (platform side), M17, M18; `oaf-auth` | package + image | 1 onwards |
| `oaf-orchestrator` | M9 | package + image | 2 |
| `oaf-triggers` | M11 | package + image | 2 |
| `oaf-runner` | M10 (`proxy_fetch` from phase 1) | package + image | 1 (proxy), 2 |
| `oaf-box` | M9 step executor, M5 built-in tools | image | 2–4 |
| `oaf-engines` | M7 | images | 3 |
| `oaf-ui` | M16 + every module's screens | static build + image | 1 onwards |
| `oaf-remote-runner` | M10 remote runner | Python program | 6 |
| `oaf-sdk-python`, `oaf-sdk-typescript` | M12 SDKs | packages (private until go-public) | 5 |
| `oaf-sample-app` | — | source | 5 |

**Rule:** a repository never defines another module's interface. If you need something from another
module, it is in that module's contract in `oaf-kernel`; if it is not there, that is a contract change
(a design change, reviewed in the glue repository), never a local workaround.

---

## 3. The modules and who needs whom

Eighteen modules (design 8.1). Each owns its own data in its own Postgres schema; no module reads
another's tables. They call each other only through contracts (in-process calls inside one service,
internal HTTP between services, ADR 0020).

```mermaid
flowchart TB
  subgraph foundation[Phase 1 - foundation]
    M1[M1 Identity and access]
    M2[M2 Tenancy]
    M3[M3 Vault]
    M4[M4 LLM providers]
    M12a[M12 Gateway]
    M13[M13 Audit, observability, email]
    M16[M16 UI shell]
    M17[M17 Install and setup]
  end
  subgraph engine[Phase 2 - run engine]
    M9[M9 Orchestrator]
    M10[M10 Runner]
    M11[M11 Triggers]
    M18[M18 Files]
  end
  subgraph agents[Phase 3 - agents]
    M5[M5 Tools and connections]
    M6[M6 Agents]
    M7[M7 Engines]
    M15[M15 Meta assistant]
  end
  subgraph wf[Phase 4 - workflows]
    M8[M8 Workflows]
  end
  subgraph doors[Phase 5 - outside doors]
    M12b[M12 Webhooks, MCP, SDKs]
    M14[M14 Templates and installations]
  end

  M2 --> M1
  M1 --> M2
  M2 --> M3
  M3 --> M13
  M4 --> M3
  M13 --> M3
  M17 --> M1 & M3 & M4 & M10
  M5 --> M3
  M6 --> M4 & M5 & M9
  M7 --> M4 & M5
  M8 --> M5 & M6
  M9 --> M10 & M7 & M6 & M8
  M10 --> M3
  M11 --> M9 & M5
  M18 --> M1 & M9
  M14 --> M6 & M8 & M2 & M5
  M15 --> M12a & M4 & M9
  M12b --> M1
```

An arrow means "calls". Only the main edges are drawn: every module also writes audit entries to M13
and asks M1 "may this caller do X" (`M01.authorize`), and there are many smaller calls (for example
every outbound fetch goes through M10's `proxy_fetch`). The full list of cross-module calls is the index
in [`contracts/README.md`](../architecture/contracts/README.md).

---

## 4. What runs where

```mermaid
flowchart LR
  browser([Browser]) -->|HTTPS| uiimg[oaf-ui<br/>static site]
  browser -->|"/v1 + SSE"| gw

  subgraph apiproc[oaf-api process]
    gw[M12 gateway]
    mods[M1 M2 M3 M4 M5 M6 M8<br/>M13 M14 M15 M17 M18]
    int9000[internal listener :9000]
  end
  subgraph authproc[oaf-auth process]
    auth[sign-in, sessions, refresh]
  end
  subgraph orchproc[oaf-orchestrator]
    m9[M9 runs, ledger,<br/>pending actions, event stream]
  end
  subgraph trigproc[oaf-triggers]
    m11[M11 webhooks, schedules,<br/>watchers, inbound email]
  end
  subgraph runproc[oaf-runner]
    m10[M10 box backends]
    broker[credential broker]
    proxy[egress proxy / proxy_fetch]
  end
  subgraph boxes[One network per run]
    box1[box: engine or step executor]
  end

  gw --> mods
  gw -->|"/v1/auth"| auth
  gw -->|"/v1/runs, pending actions, events"| m9
  m9 -->|start, stop, attach| m10
  m10 --> box1
  box1 -->|run token| gw
  box1 -->|broker token| broker
  broker --> outside([LLMs and tool services])
  proxy --> outside
  m11 --> m9
  auth -->|internal call| int9000
  m9 -->|internal call| int9000
  m11 -->|internal call| int9000

  pg[(Postgres<br/>one schema per module<br/>+ oaf authority schema)]
  obj[(Object store)]
  mk[(Master key<br/>file or KMS)]
  mods --- pg
  auth --- pg
  m9 --- pg
  m11 --- pg
  m10 --- pg
  mods --- obj
  mods --- mk
```

- **Database logins** keep processes apart: `oaf_app` (API), `oaf_auth` (the only one that can mint a
  session), `oaf_worker` (orchestrator, triggers, runner), `oaf_owner` (migrations only), `oaf_maint`
  (held by the operator, never by a service). Details: [architecture section 2](../architecture/README.md#2-storage).
- **Vault code and the master key run only in `oaf-api`** (ruling R23). Everyone else asks M3 by an
  internal call.
- **A box never reaches the database or the internal network.** It talks to the public API with its
  run token, and to the outside only through the broker.
- **One machine (`docker compose up`)** is the default. Kubernetes on DigitalOcean is proposed for phase 6 (ADR 0012; the spend is an open decision). Remote
  runners (other machines pulling jobs) are phase 6.

---

## 5. How one API request flows

Every request follows the same path, whichever module serves it. This is what makes the tenant wall
hold even when a module has a bug.

**Every arrow in sections 5 and 6 names the contract operation its source calls** (or, once, the
contract table its source reads), so each step can be read in the file that specifies it. `Mxx.name`
is a name defined in that module's contract in
[`../architecture/contracts/`](../architecture/contracts/); `schema.name()` is a definer function,
listed in [list A of `contracts/README.md`](../architecture/contracts/README.md) and specified in the
contract of the module that owns it. The `contracts` CI job (`scripts/contracts/check_contracts.py`,
the walkthrough check) checks two things only: that every name resolves to a name some contract
defines, and that every arrow carries at least one such name. It does not check that the arrow's
source is the caller, or that the step is drawn in the right place; that rests on review. It also
refuses a `;` in a sequence diagram: mermaid reads one as the end of the statement, so the diagram
stops rendering while every name in it stays correct. Write such a semicolon as `#59;`, or reword.

```mermaid
sequenceDiagram
  autonumber
  participant C as Client (UI, SDK, box)
  participant G as M12 gateway and M01 resolver
  participant T as M02 tenancy
  participant M as Module router (any module)
  participant DB as Postgres (RLS)
  participant AU as M13 audit and outbox

  C->>G: M12.Gateway — /v1/... with one Authorization Bearer value
  G->>G: M01.ContextResolver — refuse the value unless it matches the bearer format exactly
  G->>DB: oaf.current_tenant() — the tenant comes from the credential row, never from the request
  G->>DB: oaf.current_credential_kind() — refuse unless the kind is the one the prefix names
  G->>T: M02.get_tenant_state — refuse a suspended or deleted tenant (bar an owner read and a restore session)
  G->>G: M12.install — CORS for the recorded UI origins, then the Origin and X-OAF-Auth check on the nine cookie-guarded /v1/auth endpoints only
  G->>G: M12.check — then the rate limits: 300 a minute per key and 1,200 per tenant, or per client address on an unauthenticated endpoint (60 a minute, 1,200 on /v1/hooks/*)
  G->>M: M12.install — the frozen TenantContext, the version headers and the one error shape
  M->>M: M01.authorize — may this actor do this action on this target? 403 with a stable code
  M->>DB: oaf.current_tenant() — inside scoped_transaction(engine, ctx), where RLS FORCE returns this tenant's rows only
  M->>AU: M13.record_audit — the audit entry and the module event, in the same transaction
  M-->>C: M12.install — JSON, or the one error shape (code, message, translation key)
```

The tenant id is **never** an input. The database derives it from the credential (ADR 0014). A
module that forgets a filter still sees only its tenant's rows.

### 5.1 Sequence 1: a browser signs in (ADR 0009)

The UI is on its own origin. It keeps a short access token in memory only; the long-lived refresh
token sits in an `HttpOnly` cookie scoped to `/v1/auth`, which only `oaf-auth` reads. `oaf-auth` is a
second process built from the `oaf-api` image with its own database login, the only one that may mint
a session (ADR 0014); it holds no vault code and reaches a sign-in provider's client secret only
through an internal call to M3 (ruling R23).

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser (oaf-ui)
  participant G as M12 gateway (oaf-api)
  participant A as oaf-auth (M01 sign-in side)
  participant I as oaf-api (M01 API side, and the internal listener)
  participant DB as Postgres

  B->>G: M01.getSignInOptions — GET /v1/auth/sign-in-options, no credential yet
  G->>A: M12.install — CORS in front of /v1/auth/*, no Origin or X-OAF-Auth check (not one of the nine cookie-guarded endpoints), no credential forwarded
  A-->>B: M01.getSignInOptions — the methods offered, and whether sign-up is open or invite-only
  B->>G: M01.loginWithPassword — POST /v1/auth/login/password with the email and the password
  G->>A: M12.install — a cookie-guarded endpoint: CORS, then the Origin and X-OAF-Auth check, then forwarded to oaf-auth, which owns every /v1/auth/* endpoint
  A->>A: M01.PasswordHasher — exactly one argon2id verify on every path, so timing shows nothing
  A->>DB: oaf.mint_session(...) — the session credential, which only the oaf_auth login may mint
  A->>I: M13.record_audit — action login under the new session, through oaf-api's internal listener with oaf-auth's service token
  alt the audit write fails
    A-->>B: M01.loginWithPassword — 503 platform.unavailable, after the new session and its family are revoked, with no cookie and no access token
  else the audit is written
    A-->>B: M01.loginWithPassword — a 15-minute access token in the body, a rotating refresh token in the cookie
  end
  Note over B: the access token is kept in memory only, never in storage (ADR 0009)
  B->>G: M01.getCurrentUser — GET /v1/me with the access token as Authorization Bearer
  G->>I: M12.install — the gateway resolves the context and mounts M1's router
  I->>DB: oaf.my_profile() — one row for the subject of the session credential in scope
  I-->>B: M01.getCurrentUser — the user, role, language, and whether this is the installation operator
  B->>G: M01.refreshSession — POST /v1/auth/refresh on the cookie, once the access token expires
  G->>A: M12.install — a cookie-guarded endpoint: the Origin and X-OAF-Auth check, then forwarded with no bearer value
  alt the current refresh token, the normal case
    A->>DB: oaf.mint_session(...) — rotation under the family lock: a new refresh row in the same family, and a new session credential with the family's auth_time
    A-->>B: M01.refreshSession — a new access token and a rotated refresh cookie
  else a superseded token, first presented inside the 10 s grace
    A->>DB: oaf.mint_session(...) — an access token on the same family, the grace hit counted
    A-->>B: M01.refreshSession — a new access token and no cookie
  else reused outside the grace, or presented again inside it
    A->>DB: oaf.revoke_session_family(...) — the family's refresh tokens and session credentials are revoked
    A-->>B: M01.refreshSession — 401 auth.refresh_reused
  end
```

---

## 6. How a run flows

### 6.1 The states

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> starting: orchestrator claims it
  queued --> cancelled
  starting --> running: box is up
  running --> waiting: needs a human, a timer or an event
  waiting --> running: answered / fired
  running --> succeeded
  running --> failed: with the step and the reason
  running --> cancelled: by a person or an API call
  running --> timed_out: hit a limit, says which
  waiting --> cancelled
  waiting --> timed_out
  succeeded --> [*]
  failed --> [*]
  cancelled --> [*]
  timed_out --> [*]
```

A waiting run **does not hold a box** when its engine can resume (ADR 0013). A box is always destroyed
when its run ends, and a sweeper removes any box whose run is not active.

### 6.2 Sequence 2: a webhook starts a run, until the UI shows "succeeded"

```mermaid
sequenceDiagram
  autonumber
  participant W as The outside caller (one webhook delivery)
  participant TR as oaf-triggers (M11)
  participant API as oaf-api (M03 vault, M04 providers, M01)
  participant O as oaf-orchestrator (M09)
  participant DB as Postgres
  participant RN as oaf-runner (M10)
  participant BR as Broker (M10, on the run's own network)
  participant BX as Box (an engine, M07)
  participant X as A provider or tool service
  participant UI as Browser (oaf-ui)

  W->>TR: M11.receiveWebhook — POST /v1/hooks/{hook_token}, with no platform credential yet
  TR->>DB: oaf.resolve_webhook_endpoint(text) — the endpoint, its auth mode and whether it is live, else 404
  TR->>API: M03.verify_webhook_signature — by the secret's handle, before the body is parsed (ruling R24)
  TR->>DB: oaf.enqueue_webhook_firing(uuid, text, jsonb) — the firing row, a pre-allocated run id, and the firing's bound job credential
  TR->>O: M09.start_triggered_run — called inside the request, under that job credential (ruling R31)
  O->>DB: M09.start_triggered_run — that call's own write: the run row, queued, on the pre-allocated id, idempotent on the firing key
  TR->>DB: oaf.firing_outcome(uuid) — record started or abandoned, and revoke every credential of the firing
  TR-->>W: M11.receiveWebhook — 202 with run_id and status_url, only once the run is queued
  UI->>O: M09.streamRunEvents — GET /v1/runs/{run_id}/events/stream, opened while the run is live, routed to the orchestrator by the gateway (ruling R11)
  O->>DB: oaf.claim_run() — the lease, the fencing token and the run credential (ruling R7)
  O->>RN: M10.start_box — the box spec: image, limits, routes and the run token
  RN->>API: M01.issue_broker_token — then M01.bind_broker_token once the box address exists, so the token dies with the box (ruling R1)
  RN->>BX: M10.start_box — run token and fencing on tmpfs files, never an environment variable (P2-G4)
  Note over BX,BR: the engine calls the broker's /c/ route, with the broker token in one header
  BR->>API: M01.resolve_broker_token — the broker looks the token up by hash (cached 60 s), bound to the box's address, else 401
  BR->>API: M04.get_provider_route — the upstream and the injection kind, never a secret handle (ruling R22)
  BR->>API: M03.credential_for_broker_provider — the key for this run's provider, refused outside the run's scope
  BR->>DB: M10.egress_allowlist — the address check (rulings R8, R18, R30): a private, loopback, link-local, metadata or platform address is refused unless an entry admits it for this tenant and route kind, read through oaf_worker's SELECT on target, port, tenants and route_kinds only
  Note over BR,X: the plain upstream request, sent only to the address just checked, with the secret added by the broker and no redirect followed
  Note over BR,X: the answer streams back chunk by chunk, and on to the box, and the secret stayed in the broker (ADR 0019)
  BR->>API: M04.record_usage — the broker records what the call cost, with the run's credential hash (ADR 0001 rule 7)
  BX->>O: M09.appendRunEvents — batched events with the run token and the claim's fencing, through the broker's API relay
  O->>DB: M09.append_events — run_events written in the state transaction, with no NOTIFY inside it (ADR 0015)
  O->>DB: M09.read_events — a coalesced NOTIFY wakes the hub, which reads after the cursor in one snapshot
  O-->>UI: M12.guard — the new events, in order, on the stream the UI already holds open
  O->>O: M09.beginOperation — a write or act tool call records its intent with an idempotency key
  O->>O: M09.completeOperation — and then its result, so a crash leaves "outcome unknown", never a repeat
  Note over BX: the engine finishes and the box exits
  RN->>O: M09.report_box_state — oaf-runner reports the box's exit, and a stale fencing is refused
  O->>DB: M09.append_events — the terminal state and its event in one transaction: succeeded
  O->>RN: M10.stop_box — drain the broker, destroy the box and its network, revoke its broker token
  O->>API: M01.revoke_run_credential — only after the box is gone (M09's run-end order)
  O-->>UI: M12.guard — the succeeded event, and the stream closes at the token's expiry and within 5 s of its revocation
  UI->>O: M09.getRun — the run now reads succeeded
```

A webhook answers 202 only after the run is queued. An API caller that starts a run itself uses a
separate operation, `M09.start_run` (`startRun`, `POST /v1/runs`), under its own credential: there is
no firing row and no bound job credential, and the run it queues then follows the same path from
`oaf.claim_run()` on (ruling R31).

**Side effects happen once.** Before a write/act tool call, M9's ledger records the intent with an
idempotency key; after it, the result. A crash in between leaves "outcome unknown", and the tool's
reconcile check runs before any retry (design 6.10).

### 6.3 The newcomer's other questions, by link

Sequences 1 and 2 above answer questions 1 and 2 of the audit's
*"How it connects"* list (the audit itself is not published).
Question 8 — how a publisher's website drives a buyer tenant end to end — becomes **sequence 3**,
added here by phase 5's Task 0. The rest are answered where the answer belongs, not restated here:

| Question | Where the answer is |
|---|---|
| **3.** How does the box get its run token, and how does it reach the API? | [M10](../architecture/contracts/M10-runner.md) section 2, *Run token delivery* (tmpfs files `/run/oaf/run_token` and `/run/oaf/fencing`, mode `0400`, never an environment variable) and section 3, *The box agent* and *The broker* (the broker container's API relay on `:8081`, which forwards `/v1/…` and adds no credential). The audit recorded M10 OQ 2 as open; it was closed on 2026-11-03 (P2-G4). |
| **4.** Which process runs which background loop, on which schedule, under which login? | [Architecture section 1, *Background work*](../architecture/README.md#background-work) — one row per loop, with the login, which is not always the login of the process holding the schedule. |
| **5.** What is the in-box program every box runs, and who owns it? | The **box agent**: [architecture section 1](../architecture/README.md#1-deployables-and-processes), the `oaf-box` row, and [M10](../architecture/contracts/M10-runner.md) section 3, *The box agent*. Owned by M10, code in `oaf-box`, and it calls only the box-facing public operations listed there. |
| **6.** How does a kernel contract change reach `oaf-api` and the UI? | [Developer guide, *How a contract change lands*](../development.md#how-a-contract-change-lands). Section 9 below says what is live today and what waits on the two Apps of owner action #43. |
| **7.** How is a platform release made and installed? | [Developer guide, *How a platform release is made*](../development.md#how-a-platform-release-is-made) for the pins, the gate and the tag. The operator's half — `oaf-admin upgrade-check`, `upgrade` and `rollback` — is written into `docs/operations/` by phase 1 Task 42; that folder does not exist yet. |

---

## 7. Tenants, publishers and buyers

```mermaid
flowchart TB
  inst[Installation<br/>one operator]
  inst --> t1[Tenant A<br/>ordinary workspace]
  inst --> p[Tenant P<br/>publisher, set by the operator]
  p -->|createBuyerTenant| b1[Buyer B1]
  p -->|createBuyerTenant| b2[Buyer B2]
  p -. "support grant, approved by the buyer,<br/>read-only in phase 1" .-> b1
```

- A **tenant** is a workspace. Everything (agents, runs, secrets, files) belongs to exactly one.
- A **publisher** builds apps and templates; a **buyer** is a child tenant that uses them. Buyer data
  stays private unless the buyer grants access (a support grant).
- **Credentials** come in seven kinds: `session`, `api_key`, `run`, `delegation`, `job`,
  `approval_link`, `file_link` (ADR 0014). Each is a row the database checks on every query.

---

## 8. How the work is split and tracked

```mermaid
flowchart LR
  design[Design<br/>what and why] --> arch[Architecture, ADRs,<br/>contracts]
  arch --> plan[Phase plan<br/>tasks with tests]
  plan --> epic[Epic issue per phase<br/>in this repository]
  epic --> issue[One issue per task<br/>in the repository that builds it]
  issue --> agent[Agent claims the issue,<br/>one worktree, TDD]
  agent --> pr[Pull request<br/>reviewed, max 2 rounds, green]
  pr --> merge[Coordinator verifies<br/>and merges]
  merge --> release[release.yaml pin bump<br/>integration suite]
```

- **Epics** live in this repository (label `epic`), one per phase. Each lists every task issue, in
  every repository, as a sub-issue. See the [roadmap](roadmap.md).
- **Each task issue is a complete guide**: the task text, the tests, what exists already, the rulings
  and the global constraints. An agent needs nothing else to start.
- **Read the issue's comments before acting on an epic row.** An epic's run-order table shows each
  task's title, repository and state; it cannot show a ruling posted as a comment on the task issue.
  A row can therefore be accurate and already overtaken — on 2026-11-01 three pieces of work were
  briefed from a row whose issue carried a later comment narrowing it. The comment wins over the body
  and over the epic; where the two cannot be reconciled, stop and ask rather than choosing one.
- **Each repository has** `docs/SPEC.md`, its slice of the design and contracts. Its tasks
  are its own issues.
- **Maintainer actions** (things only a maintainer can do) are issues labelled `needs:human` in this repository.
- **Fakes first.** Every module's first deliverable is an in-memory fake of its contract in
  `oaf-kernel`, so dependants can build before the real thing exists. The contract tests run against
  the fake and the real one, so they cannot drift.

---

## 9. How code reaches a release

```mermaid
flowchart LR
  pr[PR in a service repo] --> ci[CI: lint, types, tests,<br/>guard + db-tests on oaf-api]
  ci --> m[merge to main]
  m --> img[image to private GHCR<br/>by digest]
  kpr[PR in oaf-kernel] --> fan[every dependent's contract tests<br/>run against that kernel commit]
  fan --> kci[kernel check fails closed<br/>if any dependent fails]
  img --> bump[propose-release workflow opens a PR<br/>bumping release.yaml]
  bump --> gate[release gate: compose up from the<br/>exact digests, integration suite,<br/>restore drill, upgrade test]
  gate --> tag[merge + tag = a platform release]
```

**Today, the kernel fan-out is not live.** Until the two GitHub Apps of ADR 0021 exist (maintainer action
#43, Phase 1), each dependent runs the kernel's contract tests **nightly** against `oaf-kernel`'s `main`,
and a kernel tag waits for a green nightly run of every dependent (ADR 0021 point 7; tasks P1-34 to
P1-38). With the Apps, the fan-out runs on every kernel pull request, and the pin-bump App opens the
kernel-pin bump pull requests in each dependent (ADR 0021 point 8). The `release.yaml` bump is a
separate workflow in this repository (point 4).

Nothing is published to PyPI or npm until the code goes public. Images go to the private GitHub
registry only.

---

## 10. Glossary, short

| Word | Meaning |
|---|---|
| **Box** | The container one run executes in. Thrown away when the run ends. |
| **Broker** | The runner's proxy that adds a credential to a box's outgoing call, so the box never holds the secret. |
| **Contract** | A module's exact interface: operations, events, errors, tables. Lives in `oaf-kernel`. |
| **Definer** | A `SECURITY DEFINER` Postgres function, the only way to do a privileged step (mint a credential, cross a tenant). Each is pinned by the guard. |
| **Guard** | The check that the database matches its manifest exactly: tables, policies, definers, roles. A required CI check on `oaf-api`. |
| **Engine** | The program inside a box that runs an agent: the minimal engine, or engine A (a coding CLI). |
| **Fake** | An in-memory implementation of a contract, for tests. |
| **Ledger** | M9's record of every side effect, so a retry never repeats one. |
| **RLS** | Row-level security: Postgres hides other tenants' rows on every query. |
| **Pending action** | Something a run waits for a person to answer (an approval, an unknown outcome). |
| **Tenant** | A workspace. Publisher and buyer tenants are a parent and its children. |

The full word list is design section 5.
