# OpenAgenticFramework — architecture
<!-- {% raw %} -->

Phase 0's deliverable (design section 9: "The architecture document is reviewed and approved"). It
answers every question design section 12 left to phase 0, says where each piece runs and keeps its
data, maps every module to its contract, and records — in one place — every way phase 0 changed or
narrowed the approved design, every ruling taken during phase 0, and what is still open.

**How to read it.** It is an index and a summary. What it summarises is authoritative where it lives:

- the design: kept in the maintainers' private notes, not published
  ("design 6.3" below means its section 6.3);
- the decisions: the ADRs in [`adr/`](adr/) (ADR 0000 is the template);
- the module edges: the contracts in [`contracts/`](contracts/) and their index,
  [`contracts/README.md`](contracts/README.md). "C42" means item 42 of its amendment list C, "A95" item
  95 of list A, "B2" item 2 of list B;
- the cross-cutting rules: [`rules.md`](rules.md);
- every ruling made during phase 0, with its cost if wrong: [`rulings.md`](rulings.md) ("R21", "L36"
  and "T2" are IDs there);
- the spike evidence: kept in the maintainers' private notes, not published.

**Status of this document: approved 2026-10-29** (merged as #31; amended since by later merged pull requests, e.g. #40 for the R21 measurement). Every ADR marked "Accepted on approval of the architecture document" took effect on that date; ADRs marked *conditional* still depend on the gates their own text names.

---

## 1. Deployables and processes

Each deployable has its own `oaf-…` repository (design 8.5), with one exception: `oaf-auth` is a second
process built from `oaf-api` (a change from design 8.5, section 6). Every module inside a process still talks
to other modules only through its contract (rules.md 13), so a module can move to another process
without changing its callers.

| Process (image) | Repository | Modules it runs | What it does | Talks to |
|---|---|---|---|---|
| **API** (`oaf-api`) | `oaf-api` | M1 (API side), M2, M3, M4, M5, M6, M8, M12, M13, M14, M15 (platform side), M17, M18 | The public REST API `/v1/…` (M12's gateway mounts every module's router), the internal listener `:9000` (ADR 0020), M13's email and alerts, M18's file bytes and links, and the **only** place M3's vault code and the master key run (R23). | Postgres; object store; the master-key file or KMS; `oaf-orchestrator` (routes `/v1/runs…`, pending actions and the event stream there, R11); `oaf-runner`'s `proxy_fetch` for every fetch of a tenant-supplied or builder-allowed address (R18); its own installation services (SMTP, object store, KMS) directly |
| **Authentication service** (`oaf-auth`) | `oaf-api` | M1 (sign-in, sessions, refresh) | A separate process with its own database login `oaf_auth`, the only role that can mint a session (ADR 0014). Serves `/v1/auth/…` and the cookie-guarded endpoints (ADR 0009). Holds no M3 code, no master key and no database grant on any M3 function: it reaches sign-in client secrets, TOTP sealing and a sign-up's tenant key only through M3's internal calls (R23, C49, T11). The sign-up transaction enqueues a durable `create_tenant_key` job; M3's key worker in `oaf-api` creates the key, single use, under M3's own service login (T12, T13). | Postgres (`oaf_auth`); `oaf-api` internal listener |
| **Module event worker** (`oaf-worker`) | `oaf-api` | M13's consumers; it reads each emitting module's `outbox` through that module's own definers | A third entry point of the `oaf-api` image and the compose service `worker` (phase 1 plan Task 19b builds the entry point; OpenAgenticFramework#145 the compose service, which a release runs only when the `api` piece's `entry_points` field names it). The **per-module outbox readers and the event-job loop**, which until phase 1 were described as running inside the API process: `<schema>.read_outbox(bigint, int)` after a stored cursor, then `<schema>.enqueue_event_job(uuid, text)` once per matching event, then `oaf.dequeue_job()` and dispatch by `(consumer, event type)` under the `job` credential the dequeue mints (R38, C9, C53; rules.md 14). A coalesced `NOTIFY` with a 5 s backstop poll (ADR 0015). Phase 1 subscribes to `m02_tenancy` only; later emitters are added as their consumers arrive. | Postgres (`oaf_worker`), reaching an outbox **only** through that module's reader definer and jobs only through `oaf.dequeue_job()` — no `SELECT` on any outbox table; `oaf-api`'s internal listener for `M01.list_members_with_role` and `M13.send_email`, both declared `job_ok` |
| **Scheduled jobs** (`oaf-sweeper`) | `oaf-api` | no module of its own: it calls M2's purge, M3's rotation and key worker, and M12/M1's rate-limit sweep on a schedule | A fourth entry point of the `oaf-api` image and the compose service `sweeper` (phase 1 plan Task 39 and oaf-api#24 build the entry point and the `oaf_sweeper` login, which is `login=False` until then; OpenAgenticFramework#145 the compose service, which a release runs only when the `api` piece's `entry_points` field names it): the work phase 1 needs with **nobody at the keyboard** — grace-end tenant purge, scheduled master-key rotation, the sign-up key worker and the rate-limit window sweep. Each job takes a Postgres advisory lock so two sweepers never run one job at once, writes one `maintenance_records` row (start, end, count, error), and a failure raises a platform-health warning. The tasks that own each function build it and its tests; this process owns only the schedule. **Maintainer decision D1 (OpenAgenticFramework#42, decided 2026-10-31): option A** — a login of its own rather than reusing `oaf_worker`, so bulk deletion stays away from the login every run touches. | Postgres (`oaf_sweeper`): `CONNECT` and `EXECUTE` on exactly the definers of those jobs, no table grant, its own `0400` password file like the other service logins; `oaf_worker` gets **no** purge grants. The sign-up key worker is the one exception: `oaf-sweeper` holds its schedule, but its database work runs under M3's service login `oaf_vault_service`, the only role that may call `m03_vault.dequeue_tenant_key_job()` (T15) |
| **Orchestrator** (`oaf-orchestrator`) | `oaf-orchestrator` | M9 | Durable execution on Postgres (ADR 0013): claims runs (`oaf.claim_run()`, leasing the run row and minting its run credential, R7), the operation ledger, waits and timers, pending actions, the workflow interpreter. Serves M9's internal API, its public run and pending-action operations and the SSE event stream (C10). | Postgres (`oaf_worker`); `oaf-runner` (start, stop, attach a box); `oaf-api` internal calls |
| **Trigger workers** (`oaf-triggers`) | `oaf-triggers` | M11 | Webhook endpoints, schedules, watchers and inbound email; serves the public `/v1/triggers…` and `/v1/hooks/…` paths, routed by M12's gateway as R11 routes M9's (P2-G5). Enqueue only through definers keyed on their own row (R6); a webhook answers 202 only after its run is queued (R31, C55, C70, C71). Watchers fetch only through the egress proxy (R8, R18). | Postgres (`oaf_worker`); `oaf-orchestrator`; `oaf-api` (M3's signature check, by handle, R24); `oaf-runner`'s `proxy_fetch` |
| **Runner, broker and egress proxy** (`oaf-runner`) | `oaf-runner` | M10 | Box backends (Docker; Kubernetes in phase 6), one internal network per run with no host address, the **credential broker** for brokered calls from boxes and **`proxy_fetch`** for every platform-side fetch of a tenant-supplied or builder-allowed address (ADR 0019 and its amendments; not the installation's own SMTP, object store, KMS or sign-in providers), the box sweeper, and the remote-runner gateway (mutual TLS, phase 6, ADR 0017). Owns the route table (R3). `proxy_fetch` is used from phase 1 (M4 key tests). In compose the runner's egress is controlled by its address check (M10 section 2), which the operator allowlist can only lift for private ranges, not by the network: it sits on `internal` at a fixed address, to which every listener is bound, and on `edge` for outbound traffic only; its internal listener admits the callers M10 names (in phase 1 only `api`) by service token, and its database login is `oaf_worker` with `SELECT` only on the allowlist (RA1-RA3) (ruled 2026-11-03 (run-ahead), review round 1). | Postgres (`oaf_worker`); the container engine; M3 through `oaf-api` (credentials per request, cached ≤ 60 s); the outside world, through the address check |
| **Box: box agent, step executor and built-in tools** (`oaf-box` image) | `oaf-box` | M10 (the box agent; P2-AG43), M9 (executor), M5 (tools) | Runs inside a run's box. The **box agent**, owned by M10, is the in-box program every box runs: it loads the run token from a tmpfs file, sends the run's events, reads input and uploads artifacts, reaching the public API only through the broker container's API relay (M10; P2-G4). Besides it: tool, data and code nodes, extension packages verified against a runner-supplied trust root (ADR 0002, 0018). A workflow box is **two containers**: the executor holds the run and broker tokens; the code container has no tokens and no network (ADR 0004). Reaches only the platform API (run token) and the broker (broker token). | the platform API; the broker |
| **Engines** (`oaf-engines` images) | `oaf-engines` | M7 (and M15's assistant, an agent on the minimal engine) | The minimal engine and engine A (a coding CLI pointed at the broker as its API address, ADR 0019). Reports run events, including `run.input.marked_untrusted` (C65). | the platform API; the broker |
| **Remote runner** (`oaf-runner` command) | `oaf-remote-runner` | M10 | A Python program on other machines, installed with `pipx` / `uv tool` and run under systemd or launchd (ADR 0022). Registers with a one-time token, holds a machine certificate, long-polls for jobs over outbound HTTPS with mutual TLS (ADR 0017). Receives only brokered and minted credentials, never injected ones (ADR 0017 point 12). Phase 6. | the platform's runner gateway only |
| **UI** (`oaf-ui`) | `oaf-ui` | M16 and every module's screens | A static build on its own origin (ADR 0009), on Tailwind and Radix (ADR 0007), React Flow canvas (ADR 0008), client generated from the OpenAPI document (ADR 0011). Uses the public API only. | the public API (`oaf-api`, `oaf-auth`, the event stream through the gateway) |
| **Migrate step** (`oaf-migrate`, one-shot) | in each service image | every module's migrations | The only holder of the owner login; runs each module's migrations under an advisory lock, then the manifest guard (ADR 0010 points 4–6). | Postgres (`oaf_owner`) |
| **Operator commands** (M17: backup, restore, upgrade, rollback, dry run) | `oaf-api` image, the glue repository | M17 | Run by the operator with the `oaf_maint` credential, which no service can read (ADR 0010 point 7a). | Postgres (`oaf_maint`); object store; master-key volume |

SDKs (`oaf-sdk-python`, `oaf-sdk-typescript`, Apache-2.0) and `oaf-sample-app` are libraries and a
sample, not processes. The glue repository (this one) holds `release.yaml`, the generated
`compose.yaml` and Helm values, and the integration suite (ADR 0021).

### Background work

Every loop that runs with nobody at the keyboard: which process holds it, how often it wakes, and
which database login it uses (question 4 of the audit's *"How it connects"*). Intervals are the
proposed values of [`../overview/decisions.md`](../overview/decisions.md) part (c), fixed by the task
in the last column. A loop's login is the one its own module's ruling fixes, which is not always the
login of the process that holds the schedule.

| Loop | Process | Schedule | Login | Phase, task |
|---|---|---|---|---|
| **Module event consumers** — per-module outbox readers, then the event-job dispatch | `oaf-worker` | a coalesced `NOTIFY` with a **5 s** backstop poll (ADR 0015) | `oaf_worker`, through `<schema>.read_outbox(bigint, int)` and `oaf.dequeue_job()` only (R38) | 1, Task 19b |
| **Sign-up key worker** (`KeyWorker.run_once`) | `oaf-sweeper` holds the schedule | every **60 s** | **`oaf_vault_service`** — M3's service login, the only role that may call `m03_vault.dequeue_tenant_key_job()` (T15); not `oaf_sweeper` | 1, Tasks 18, 39 |
| **Grace-end tenant purge** | `oaf-sweeper` | every **15 min** | `oaf_sweeper`, plus each module's `purge_tenant_rows` and the purge owner role (ADR 0006 A3), each refusing unless `oaf.tenant_purge_claimed(uuid)` | 1, Tasks 19, 39 |
| **Master-key rotation check** (`run_scheduled_master_rotation`) | `oaf-sweeper` | every **24 h**; it acts only when a rotation is due | `oaf_sweeper` | 1, Tasks 18, 39 |
| **Rate-limit window sweep** — buckets older than 10 min | `oaf-sweeper` | every **10 min** | `oaf_sweeper` | 1, Tasks 13, 39 |
| **Box sweeper** — boxes whose run is gone | `oaf-runner` | every **10 s** | `oaf_worker`, through `m10_runner.claim_box_sweep(int)` and `m10_runner.complete_box_sweep(uuid)` | 2, P2 Task 2 |
| **Watcher polls** | `oaf-triggers` | per trigger, **≥ 60 s**; `failing` after 3 and `stopped` after 10 failed polls | `oaf_worker`, through `oaf.enqueue_watcher_polls()`; the fetch itself goes through `M10.proxy_fetch` (R8, R18) | 2, P2 Task 7 (connector watchers 4) |
| **Schedule triggers** — cron-style firings | `oaf-triggers` | per trigger | `oaf_worker`, through `oaf.enqueue_due_schedules()` and `oaf.enqueue_trigger_run(uuid, text)` (R6) | 2, P2 Task 6b |
| **Run claim, lease renewal and expired-run sweep** | `oaf-orchestrator` | lease **30 s**, renewed every **10 s** | `oaf_worker`, through `oaf.claim_run()`, `oaf.renew_run_lease(uuid, bigint)` and `oaf.claim_expired_runs()` | 2, P2 Task 3 |
| **Due waits and timers** | `oaf-orchestrator` | polled; timers survive downtime (ADR 0013 gate (d)) | `oaf_worker`, through `oaf.enqueue_due_waits()` and `oaf.enqueue_sweep_jobs()` | 2, P2 Task 3 |

No loop borrows a user's or a run's credential: each acts through a definer keyed on its own row, and
tenant-scoped work then runs as a job under the `job` credential `oaf.dequeue_job()` mints (rules.md 14,
C6, C48; R6). Installation maintenance — the purge and the rotation — runs under the maintenance role
through definers keyed on its own rows, never under `oaf_maint`, whose password is printed once to a
person and never stored (ADR 0010 point 7a).

### Where each may run

| Topology | Status | What the ADRs fix |
|---|---|---|
| **One machine, `docker compose up`** | the default; phase 0's exit check runs it | `compose.yaml` generated from `release.yaml` and drift-checked (ADR 0021). Internal listeners reachable only on the compose internal network, plain HTTP (ADR 0020 points 1, 5). Each service gets only its own service token, as a compose secret (ADR 0020 point 3). One internal Docker network per run with no host address; boxes unprivileged, `NET_RAW` dropped (ADR 0019 point 3); a host that cannot use that network mode needs a firewall rule dropping box subnets' traffic to the host. Objects on a named volume (ADR 0006 rule 11). The master-key file on its own volume, outside the database volume and the backup set (ADR 0016 point 10). |
| **Kubernetes** | phase 6 (first DigitalOcean install, ADR 0012) | A Helm chart in the glue repository, values generated from `release.yaml` (ADR 0012, 0021). NetworkPolicies admitting only the listed callers on `:9000` (ADR 0020). Box → broker hop encrypted by mutual TLS or an encrypting CNI; box egress only to the broker; no open DNS egress; `NET_RAW` dropped (ADR 0019 point 4). Code containers under the restricted Pod Security Standard with a per-pod PID limit (ADR 0004). The `oaf_maint` Secret in a separate namespace no `oaf-…` service account can read (ADR 0010 point 7a). Internal-call encryption by CNI or an internal service CA, never the runner CA; phase 6 picks (ADR 0020 point 5). |
| **Remote runners** | phase 6 | Linux and macOS hosts running Linux boxes, outbound-only, mutual TLS (ADR 0017, 0022). Same credential rules as the platform's runner except injection (design 6.3, as amended). |
| **Processes on separate hosts without Kubernetes** | supported by design (design 6.15 step 1); **not yet exercised** | Processes talk only through ADR 0020's internal calls, with a service identity per process and calls between hosts encrypted as ADR 0020 point 5 requires across nodes (TLS from the internal service CA, or an encrypting network; mutual TLS as the identity mechanism is the option ADR 0020 revisits); addresses come from the deployment (point 8); boxes run on the runner's host with its per-run networks (ADR 0019). **Phase 2 gate:** one install with the API, orchestrator, trigger workers and runner on separate hosts passes the smoke and isolation suites (Ruling (2026-10-29) T2). |

---

## 2. Storage

**Postgres — one database, the platform's only stateful service besides the object store and the
master key.**

- **Layout** (ADR 0010): SQLAlchemy 2 (Core first) over psycopg 3, Alembic; **one schema per module**
  (`m01_identity`, `m09_orchestrator`, …) plus `oaf`, the authority schema owned by M1 — with one stated exception: definers whose semantic owner is
  M9, M11 or M18 (`oaf.claim_run`, `oaf.firing_outcome`, `oaf.redeem_file_link`, `oaf.complete_link_upload`
  and others in M01 section 2) live in `oaf` but are written and migrated by that module's repository, and
  M1's guard pins them by signature. **No foreign key
  crosses a module schema**; a dependency that must block deletion lives inside the owning module (M3
  owns the wrapped file keys; M18 holds handles; Task 8C ruling). Every transaction opens through the
  kernel's `scoped_transaction(ctx)`.
- **Tenant wall** (ADR 0014): row-level security on every tenant table, `ENABLE` and `FORCE`, exactly one
  pinned fail-closed policy, keyed on a tenant **the database derives** from the presented credential
  (`oaf.current_tenant()` returns a tenant only when the credential hash and tenant agree with a live
  row in `oaf.credentials`). Credentials and jobs are created only by definer functions that take the
  tenant from database state. A manifest guard pins tables, policies, views, role attributes and every
  definer function by full signature; guard and isolation suite are required checks on `oaf-api`.
- **Credentials** (ADR 0014 *Amendments*): `session`, `api_key`, `run`, `delegation`, `job`,
  `approval_link`, `file_link`, each a row in `oaf.credentials`. A box's broker token is not a platform
  credential: it is a `broker` row in `oaf.broker_tokens`, accepted only by the broker.
**Which credential reaches which rows.** One table for question 10 of the audit's *"How it connects"*,
which the pieces in M01 section 2, ADR 0014 *Amendments* and contracts list A answer only together. Two
layers decide, and both must agree: the database's — row-level security on `oaf.current_tenant()`, which
returns a tenant only when the presented hash is live and names it — and `M01.authorize`, whose step 1
narrows by kind (M01 *How `authorize` decides*). "Its tenant" below always means the credential row's own
`tenant_id`; no kind reaches a second tenant's rows.

| Kind | Who holds it | Rows it reaches |
|---|---|---|
| `session` | a signed-in user, in one tenant at a time (`oafs…`) | every table of its tenant the membership's role allows, re-read on every call; the only kind that may mint an `api_key`. A **restore session** is admitted to restoring and reads only (C12, C19; R16) |
| `api_key` | a program acting for a tenant (`oafk…`) | as a session, bounded by the key's own role, and from phase 5 narrowed further by the key's scope (allowed = role ∩ scope, never wider). A buyer's first key is admin-role, expiring and self-rotating (R34, R39) |
| `run` | a box, engine or step executor, for one run (`oafr…`) | only what its `run_scopes` row satisfies: a bound connection, a pinned child, **its own run's** events, inputs and files, **its own thread's** memory and **its own agent's** knowledge search — nothing else (R13, C16). The assistant's run also reaches the public operations in `allowed_operations`, evaluated for the user it acts for, and can never answer its own pending actions (R12, R20) |
| `delegation` | a publisher acting inside a buyer (`oafd…`; the buyer is `tenant_id`, the publisher `acting_tenant_id`) | only the actions in `M02.delegation_actions`, and in the database only rows whose `installation_id` is in the delegation's installation list — a table with no `installation_id` admits no delegation. A **support-grant** delegation instead reaches the buyer's own definitions and runs through the A109 clause on `oaf.current_support_grants()`, reads nothing once the grant is revoked or expired, reads **no secrets**, and is **read-only in phase 1** (R21; M02 OQ 4) |
| `job` | background work with no user behind it (`oafj…`), minted by `oaf.dequeue_job()` from the job's own row | its tenant, and only actions declared `job_ok`. A **bound** job (`bound_source_kind`) is narrower still: for `oauth_flow`, `secret.use` of the one OAuth-app client secret and `secret.replace` of the one connection secret; for `webhook_firing`, that firing's own actions on its one trigger — never any other `job_ok` action (fix round 3) |
| `approval_link` | one named recipient of one chat or email approval (`oafa…`) | only approving or rejecting the **one** pending action it is bound to, once, before expiry — and the recipient's membership role is re-read at answer time, so someone who has since lost the role is refused (R16; design 6.13) |
| `file_link` | whoever holds one signed file link (`oafl…`), minted when M18 redeems it | only `file.read_content` (method `GET`) or `file.write_content` (method `PUT`) on the **one** `file_id` its row names; `files` and M18's `outbox` admit it for that one file only (R27, T9, C56, C68) |
| `broker` **(not a platform credential)** | a box, for the credential broker only | **no tenant table at all.** It is a row in `oaf.broker_tokens`, outside tenant RLS because the broker must resolve it before it knows a tenant; read only by `oaf.resolve_broker_token(text)`, accepted only by the broker and never by a platform API (R1) |

Some rows are reached with **no credential at all**, and each such path is bounded elsewhere rather than
by RLS: `oaf_maint`, operator-held for backup, restore, dry run and rollback (ADR 0010 point 7a);
`oaf_sweeper`, `oaf_vault_service` and the other service logins, which hold `EXECUTE` on named definers
and no table grant; and the `NOLOGIN` owner roles, whose `BYPASSRLS` is the open bug class section 8
lists, where the in-body row check is the only layer.

- **Roles** (the one roster rules.md Gap 12 asked for; ADR 0014 *Amendments* item 3): login roles
  `oaf_owner` (migrate step only), `oaf_app` (API), `oaf_worker` (workers), `oaf_auth` (session minting),
  `oaf_maint` (operator-held: backup, restore, dry run, rollback), and M3's service login `oaf_vault_service`
  (no `BYPASSRLS`, owns nothing, no memberships, `EXECUTE` only on the sign-up key worker's two definers;
  T12, T15); `NOLOGIN` owner roles `oaf_fleet`, the
  minting role, `oaf_tenancy`, `oaf_crossmint`, `oaf_vault_lifecycle`, `oaf_vault_webhook`,
  `oaf_vault_link`, `oaf_operator_check`, the installation-secret reader and the purge owner (ADR 0006
  A3), `m18_link_lookup` (`BYPASSRLS`, `SELECT` on the link table only; T9), M13's `record_link_audit` owner, `oaf_vault_job_owner` (the key-job dequeue
  definer; T15), the run-ahead owners `oaf_setup_writer`, `oaf_key_revoker`, `oaf_auth_settings_writer`,
  `oaf_profile_owner`, `oaf_egress_writer` (`NOLOGIN NOBYPASSRLS`) and `oaf_invitation_accept` (`NOLOGIN BYPASSRLS`;
  ruled 2026-11-03 (security check); ADR 0014 *Amendment (2026-11-03)*), and per emitting module `<schema>_outbox_reader` and
  `<schema>_event_jobs`; M13's and M18's service logins `oaf_notify` and `oaf_files`; M1's admission
  cache's login `oaf_admission` (`EXECUTE` on M1's and M2's `read_outbox` only; amended 2026-11-18,
  oaf-api#464); a normally disabled
  data-migration role. Each owner role holds only the grants its contract lists.
- **Queues and events** (ADR 0013, 0015): runs are rows claimed with `FOR UPDATE SKIP LOCKED` and a
  fencing token; non-run work is `oaf.jobs`, dequeued by `oaf.dequeue_job()`. Run events are
  `run_events` rows written in the state transaction, delivered by a per-process coalesced `NOTIFY` and
  a backstop poll, to the UI over SSE. Module events go to each module's own `outbox` the same way (R10,
  C9) and are read only through that module's reader definers (R38).
- **Knowledge** (ADR 0005): chunks are tenant rows, searched by Postgres full-text search plus pgvector
  when the tenant has an embedding model. No extra service.

**Object storage** (ADR 0006): one `ObjectStore` interface; a local-disk adapter (default, one machine)
and an S3-compatible adapter (DigitalOcean Spaces when hosted). Only M18 holds an adapter. Keys are
`tenants/<tenant_id>/<file_id>` (random ids M18 generates) or `installation/<kind>/<id>`; never built
from caller input. Every file is encrypted with its own key, wrapped by M3 under the tenant key. No
presigned bucket URLs: every link points at M18 and is redeemed as a `file_link` credential reaching one
file and one method (C56, C68). Tenant deletion makes live objects unreadable at commit and purges bytes
after the grace (rule 10).

**Vault** (ADR 0016): envelope encryption — a per-tenant, versioned AES-256-GCM data key wrapped by a
master key; the master key is a local file on its own volume (self-hosted) or a KMS key (hosted), behind
one interface. Every wrap and encryption binds its row through associated data. Rotation is online and
resumable; destroying an old master key needs zero rows on it, backup retention elapsed, the new key's
backup confirmed and the grace passed. Tenant deletion destroys the tenant's keys. Installation keys sit
under the same rotation and locks (ADR 0016 *Amendments*). A lost master key is unrecoverable and the
platform says so (design 6.3). M3 code runs only in `oaf-api` (R23).

---

## 3. Decision index

Every question design section 12 left to phase 0, its ADR, and the answer in one line. "Gate" means the
ADR is accepted on conditions measured later; the condition and who checks it are in the ADR.

| Section 12 question | ADR | Answer | Status |
|---|---|---|---|
| Workflow execution engine (durable execution) | [0013](adr/0013-durable-execution.md) | A small own engine on Postgres: a run is a row with a program counter, claimed with `SKIP LOCKED` and a fencing token. A waiting run holds no box **when its engine can resume**; an engine that cannot resume keeps its box (and claim and credential) until the run's time limit (design 6.6; M09) — engine A, whose `can_resume` was measured false (M07 OQ 1). Effects once **only through the operation ledger, which no candidate built** (gate g). Spike: all three candidates met the clauses at the one kill point measured, the tightened C2 checks were not re-run; cost decided. | **Accepted, conditional** on gates (a)–(g) by the end of the phase 2 run-engine milestone; fallback **Temporal**; ledger fallback: no automatic retry for a tool without idempotency or reconcile |
| Queue and event transport | [0015](adr/0015-queue-and-event-transport.md) | Postgres: `run_events` written in the state transaction, a coalesced `NOTIFY` with pointers, SSE to the UI, backstop poll; no extra service. Spike: p95 15 ms from write to client at 200/s with 50 clients, on one machine. | **Accepted, conditional** on gates 1–5 (5: Kubernetes, phase 6); fallback: measure Redis Streams, then NATS, if 1–4 fail in phase 2 |
| Vault scheme | [0016](adr/0016-vault-scheme.md) | Envelope encryption, per-tenant versioned data keys under a master key (file or KMS); singleton `vault_state` row for wrap/activation locks, measured with a negative control. | **Accepted** |
| Tenant isolation mechanism | [0014](adr/0014-tenant-isolation.md) | Postgres RLS keyed on a tenant the database derives from the credential; definer-only minting; a signature-pinned manifest guard. Spike: all 14 negative controls fired; about +0.09 ms per one-statement transaction. Storage by ADR 0006, runner by ADR 0019. | **Accepted**: database layer met **as measured for the round-0 set**; the amended credential kinds, ~120 definers and new `BYPASSRLS` roles are design until a **phase 1 gate** (guard and isolation suite on the full amended set); API shown in phase 1, storage and runner in phase 2; one bug class open with owners |
| LLM provider layer | [0001](adr/0001-llm-provider-layer.md) | A thin own interface in `oaf-kernel` (chat, stream, structured, embed, list models) with four adapters over the vendors' SDKs; the broker is the sole usage record; Bedrock signed by the broker (SigV4). | **Accepted, conditional** on the `google-genai` adapter working through a broker route (phase 1) |
| Tool / extension package format | [0002](adr/0002-extension-package-format.md) | One signed package (manifest + self-contained payload), identity = content digest, detached signature, runtimes `python` then `mcp-stdio`; the manifest is the tool's contract. | **Accepted** (its four conditions on ADR 0018 checked here: all met) |
| Expression language for mappings | [0003](adr/0003-expression-language.md) | CEL; text fields use `{{ … }}` holes whose contents are CEL; no `now()`. | **Accepted, conditional** on a Python CEL implementation passing the conformance and golden checks (phase 4); fallback: the next candidate, or the separate-process evaluator for the time limit |
| Code-node sandbox language | [0004](adr/0004-code-node-language.md) | Python 3.12 in a second, token-less container of the run's box: no network on Docker, only a refused route to the broker on Kubernetes. | **Accepted**; separation checked when the workflow box is built (phase 4) |
| Knowledge retrieval | [0005](adr/0005-knowledge-retrieval.md) | Small knowledge into the prompt; large knowledge chunked into Postgres, full-text plus pgvector with the tenant's embedding model. | **Accepted**; latency and thresholds measured in phase 3 |
| Object storage | [0006](adr/0006-object-storage.md) | One interface, local disk or S3-compatible; only M18 holds it; per-file encryption; links only through M18. | **Accepted** |
| UI component base | [0007](adr/0007-ui-component-base.md) | Tailwind 4 + shadcn/ui-style owned components on Radix, written in `oaf-ui`; tokens as CSS variables, light/dark. | **Accepted** |
| First DigitalOcean install timing | [0012](adr/0012-first-digitalocean-install.md) | Recommends the first real install in phase 6 (task 4), after a managed-Postgres probe in phase 1 and a one-day cluster probe late in phase 5; a Helm chart. | **Proposed — the spend is an open decision** (probes and standing cluster) |
| Egress proxy and broker | [0019](adr/0019-credential-broker.md) | A small own proxy in M10 with connection-scoped routes and a broker-only, run-scoped, source-bound token; one network per run. Spike: 0 hits for the key in box memory, environment and files; +0.37 ms p95. | **Accepted**; Kubernetes, remote runners, concurrent load and Decision 6 tested in M10's phases |
| Remote-runner protocol | [0017](adr/0017-remote-runner-protocol.md) | Outbound-only HTTPS long-poll over mutual TLS, a certificate identity from a one-time token, jobs claimed in Postgres, offline within about 50 s. | **Accepted**; built and tested in phase 6 |
| Bundle manifest | [0018](adr/0018-bundle-manifest-and-signing.md) | Own JSON manifest with an integer version and upgrade functions; Ed25519 by the publisher's vault-held key in a DSSE envelope, detached; verified on install, every run start and every standalone start. | **Accepted**; built in phase 5 |
| Internal service calls | [0020](adr/0020-internal-service-calls.md) | HTTP/JSON on a separate internal listener, typed by kernel contracts, a per-service token, the caller's credential hash and tenant forwarded so the database derives the tenant. | **Accepted** |
| Release manifest and cross-repo CI | [0021](adr/0021-release-manifest-and-cross-repo-ci.md) | `release.yaml` pins every piece by version and digest; a release is a tag on a manifest that passed the integration suite; kernel PRs fan out to dependents' contract tests through a dispatch-only GitHub App. | **Accepted, conditional** on point 10 before either App is installed |

Decisions the design asked for outside section 12:

| Question | ADR | Answer | Status |
|---|---|---|---|
| Canvas library | [0008](adr/0008-canvas-library.md) | React Flow, every node and edge drawn on ADR 0007's components; states not by colour alone. | **Accepted** |
| Session mechanism across origins | [0009](adr/0009-session-mechanism.md) | An opaque 15-minute bearer access token in memory, a rotating refresh token in an HttpOnly cookie read only by the auth endpoints; nine cookie-guarded endpoints. | **Accepted**; phase 1 gate: the cross-site test incl. Safari's partitioned cookie and `localhost` |
| Database access and migrations | [0010](adr/0010-database-access-and-migrations.md) | SQLAlchemy 2 + psycopg 3 + Alembic; schema per module; a one-shot migrate step holds the owner login; `oaf_maint` for backup and restore. | **Accepted** |
| Generated API client | [0011](adr/0011-generated-api-client.md) | One OpenAPI document generated from `oaf-api`; `openapi-typescript` + `openapi-fetch`, `openapi-python-client`; `oasdiff` gate failing closed. | **Accepted, conditional** on the `oasdiff` check against FastAPI's output (phase 1) |
| Remote-runner language and packaging | [0022](adr/0022-remote-runner-packaging.md) | Python, `oaf-remote-runner` via `pipx` / `uv tool` (pinned by sha until go-public), systemd / launchd service. Language and channel were decided in the design. | **Accepted** |
| A bundled HTTPS front door | [0023](adr/0023-bundled-https-front-door.md) | Caddy 2 as the compose service `caddy` under a new `tls` profile, pinned by digest; ACME HTTP-01 with a public name, Caddy's internal CA on `localhost`. A plain `docker compose up -d` is unchanged and the topology invariant is not amended. Reverses install.md's bring-your-own-proxy guidance. | **Accepted** |
| The remote runner's front door | [0024](adr/0024-runner-front-door-on-its-own-port.md) | The runner gateway listens on its own port and terminates its own mutual TLS; the bundled proxy never carries a runner connection. Departs from ADR 0017 point 3's TCP pass-through, and records the open question of whether that door needs 443. | **Accepted**; the 443 question belongs to the remote runner's ticket |

---

## 4. Module map

| Module | Contract | Repository | Phase | Contract kind |
|---|---|---|---|---|
| M1 Identity & access | [M01](contracts/M01-identity.md) | `oaf-api` (API and `oaf-auth`) | 1 | full |
| M2 Tenancy | [M02](contracts/M02-tenancy.md) | `oaf-api` | 1 | full |
| M3 Vault | [M03](contracts/M03-vault.md) | `oaf-api` only (R23) | 1 | full |
| M4 Providers | [M04](contracts/M04-providers.md) | `oaf-kernel` (interface, adapters, fake), `oaf-api` | 1 | full |
| M5 Tools & connections | [M05](contracts/M05-tools.md) | `oaf-kernel`, `oaf-api`, `oaf-box` | 3 (OpenAPI import 4; per-buyer OAuth app 5) | full |
| M6 Agents | [M06](contracts/M06-agents.md) | `oaf-kernel`, `oaf-api`, `oaf-ui` | 3 (`AgentTemplates` 5) | full |
| M7 Engines | [M07](contracts/M07-engines.md) | `oaf-kernel`, `oaf-engines` | 3 | full |
| M8 Workflows | [M08](contracts/M08-workflows.md) | `oaf-kernel` (incl. the expression library), `oaf-api`, `oaf-ui` | 4 | **draft** |
| M9 Orchestrator | [M09](contracts/M09-orchestrator.md) | `oaf-orchestrator`, `oaf-box` (step executor) | 2 (agents 3, interpreter 4) | full; phase 4 sections draft |
| M10 Runner | [M10](contracts/M10-runner.md) | `oaf-runner`, `oaf-remote-runner` | 2 (`proxy_fetch` from 1; remote and Kubernetes 6) | full |
| M11 Triggers | [M11](contracts/M11-triggers.md) | `oaf-triggers` | 2 (email, connector watchers 4) | full |
| M12 Outside doors | [M12](contracts/M12-outside-doors.md) | `oaf-api`, `oaf-sdk-python`, `oaf-sdk-typescript` | 1 (gateway); 5 (the rest) | full (the phase 5 sections written 2027-01-01, glue#57) |
| M13 Audit, observability & notifications | [M13](contracts/M13-observability.md) | `oaf-api` | 1 (audit, email); 2–5 | full |
| M14 Templates & installations | [M14](contracts/M14-templates.md) | `oaf-kernel`, `oaf-api`, `oaf-ui` | 5 | **draft** |
| M15 Meta assistant | [M15](contracts/M15-meta-assistant.md) | `oaf-kernel`, `oaf-api`, `oaf-box`/`oaf-engines` image, `oaf-ui` | 3 (agents); 4 (workflows) | full for phase 3; **draft** for phase 4 |
| M16 UI shell & design system | [M16](contracts/M16-ui-shell.md) | `oaf-ui` | 1 | full |
| M17 Install & setup | [M17](contracts/M17-install-setup.md) | `oaf-api`, `oaf-ui`, the glue repository | 1 (step 6: 2) | full |
| M18 Files & artifacts | [M18](contracts/M18-files.md) | `oaf-api` (`ObjectStore` interface and fake in `oaf-kernel`) | 2 | full |

Every cross-module call, event and tenant-naming operation is indexed in
[`contracts/README.md`](contracts/README.md). Draft contracts are finished and reviewed at the start of
their own phase (design 8).

**Consistency checks (2026-10-29, Task 12).** Run by script over `contracts/` on this branch, each also
run against a planted fault: no `(expected)` name; every `Mxx.op` resolves to an operation the owner
defines (README index included); every consumed event is emitted; twelve curated payload fields are in
the emitter's payload; every tenant-naming operation is on the 14-entry allowlist; the amendment lists
are numbered and cited; every definer named is in list A with an owner role; every
list A definer is defined in its semantic owner's own contract, with every `oaf.*` one in M01's `oaf`
table (Task 12); and — new in Task 43 — every operation the walkthrough's sequence diagrams name
exists in a contract, no arrow names nothing, and no line of a sequence diagram carries a `;`, which
mermaid reads as the end of the statement and which therefore stops the diagram rendering while
leaving every name in it correct
([`../overview/README.md`](../overview/README.md) sections 5 and 6); and — new in
OpenAgenticFramework#170 — the identity-refusal mapping of each contract that declares one: the single
code an operation answers for both "no such id" and "not yours", asserted against section 2's
operation table and section 3's HTTP table, with a row that names a second such code, or one that
answers one and is in neither the mapping nor its exemptions, refused. All pass; each of 28 planted
faults is caught. **The scripts are in this repository and in its CI** —
`scripts/contracts/check_contracts.py` and `scripts/contracts/plant_faults.py`, run by the `Contracts`
job of `.github/workflows/ci.yml` as *Contract consistency* and *Planted faults are caught*, the second
requiring every planted fault caught and at least 22 planted, so a check that stops checking fails the
build. That is Ruling (2026-10-29) L62 and T8, done. The check found seven gaps on `main`
(A100, A102, A105 missing from M01's table; A20 and A30 named only bare in M09; A37 and A38 named in
M10 only in its amendment note), all fixed here.

## 5. Shared rules

[`rules.md`](rules.md): tenant context, permissions (`M01.authorize`), audit, events, errors, secrets,
IDs, time, pagination, definition versions, translations, contract tests, module data edges, internal
calls, database roles, repositories and release, API versioning — each with what backs it, and the gaps
that nothing backs yet.

---

## 6. What changed from the design and why

Every place an ADR, a contract or a ruling changed or narrowed the design approved on 2026-10-28.
Each is marked "amended 2026-10-29" in the design itself; the "Design" column names the section, and
every such mark in the design maps to a row here (checked line by line in review fix round 1).

| # | Design | Change | Why |
|---|---|---|---|
| 1 | 6.3, who may use a secret outside a run | The list gains **M1** (sign-in client secrets; TOTP sealing), **M12** (signing outbound webhooks, phase 5) and **M18** (the object-storage credential), and **M11** a second use (checking inbound webhook signatures, by an M3 call that returns only true or false) (B1–B3, ADR 0006 A5, C51, C52). | Each of these needs a secret with no run behind it; the table had omitted them. Each goes through M3 by handle, so no module reads another's secret table (R4, R23, R24). |
| 2 | 6.1, credentials table ("Kept by") | Webhook signing secrets — inbound (M11) and outbound (M12) — are **stored encrypted by M3**, not kept by M1 or M11 (C20). | 6.3 says only the vault holds secrets; a signing secret is one. |
| 3 | 6.3, remote runners | "Follow exactly the same three rules" becomes **the same rules except injection, which remote runners never get** (ADR 0017; L28). | 6.3 and 6.10 promise a runner never holds a long-lived tenant secret; an injected SSH key or password would sit on a machine outside the platform. Cost: SSH-key-only connections cannot run on remote runners. |
| 4 | 6.3 broker ("checks the run token") | The box carries a **broker-only token**, separate from the run token, bound to the box's address (or the runner's certificate) and dead at run end; the proxy checks it, not the run token (ADR 0019; L19). | The run token can call the platform API; a model that reads its environment must not be able to carry that through a bound connection. |
| 5 | 6.1, credential kinds | Four kinds become seven: plus `job` (background work with no user), `approval_link` (one pending action, one recipient, once) and `file_link` (one file, one method). A broker token is not a platform credential (C1, C5, C56). | Each case needs a narrower credential than the four; borrowing a user's or a run's would over-grant. |
| 6 | 6.1, run token scope | A run token also reaches its own thread's memory and its own agent's knowledge search (C16; R13). | Agents with memory and knowledge could not otherwise read them from the box. |
| 7 | 6.1 / 6.7 / 8.1, the meta assistant | The assistant runs as a run whose credential carries an **on-behalf-of** user scope, limited to the public operations its tools wrap and capped by the user's permissions; it never approves its own pending actions (C17; R12, R20). M15 may call `M09.start_run` with `kind="assistant"`, the one exception to "the public API only" (C21). | The assistant lives in a box (6.7) but acts for a person; without a bounded on-behalf-of scope it would hold either too little to work or the user's whole session. |
| 8 | 6.7, undo | Undo is derived server-side from the audit trail and runs under the assistant's scope narrowed to the one call; it reverses only configuration writes the assistant made, and **a created agent or workflow is not undoable once it has a published version** (C46, C64; R19, R32). | A box-supplied reversal could undo anything; a published version may already be running or installed. |
| 9 | 6.7 / 6.8, approvals | **A timeout is never a yes**; an approval binds the exact draft revision and content hash, the approver sees a platform-rendered diff, and publishing a draft changed since is refused (C54; R25, R26). The assistant's publish and test runs need a used-once approved action (C45). An approved action is performed by the resumed run with its own credential (C18; R14). | Otherwise a deadline could approve, or an assistant could change what was approved after the person said yes. |
| 10 | 6.7, who may answer | A pending action records its creator; a run-created action may be answered by the run's starter or on-behalf-of user, **never by the run**; the one approval gate is M9's `begin_operation`, and a run cannot create tool-approval or unknown-outcome actions (C44). | A run that could answer or create its own approvals would bypass them. |
| 11 | 6.2, publisher status | Publisher status is an M2 tenant attribute **set by the installation operator** (C19; R16). | The design did not say who grants it; a tenant that could grant itself publisher rights could create and manage child tenants. |
| 12 | 6.2, buyer keys | `createBuyerTenant` returns the buyer's first API key **once**: admin-role, expiring (**default 90 days**, never more than one year), and **self-rotating**, audited in the buyer's log. No later publisher operation mints a buyer key (C35, C60, C69; R16, R34, R39; L43). | A publisher able to mint buyer admin keys at will would hold standing access to the buyer's data, against 6.2's "buyer data stays private unless the buyer grants access". |
| 13 | 6.2, suspension and restore | A publisher **cannot reactivate a suspension the operator made**; a **restore switches no trigger or delivery back on**; a buyer's owner may undo a deletion its publisher made, within the grace (C35, C69; L52, R39). | The operator's suspension must outrank the publisher's; switching triggers back on silently after a restore could fire work nobody expects; the buyer owns its data. |
| 14 | 6.2, the 30-day undo | The undo is an owner action through a **restore session** (sign-in admitted only to restore and reads); after the grace, deletion and purge run as installation maintenance (C12, C19; R16). | A deleted tenant has no live session to undo from. |
| 15 | 6.3 / 6.4, provider keys | The broker reaches a provider key only for the providers recorded in the run's scope (the version's model and fallback list); M4 never hands out a secret handle (C29; R22). The broker is the sole source of usage records (ADR 0001 rule 7; L23). | A provider route alone would let a run use any of the tenant's keys; the box is untrusted, so its usage reports cannot be the record. |
| 16 | 6.3, connection secrets and OAuth | A connection's secret is sent only to the hosts in its `secret_hosts`; the OAuth code exchange is an installation-scoped fetch bound to its single-use flow row (C57, C58; R28, R29). | Otherwise a builder could send another person's secret to a host of their choosing. |
| 17 | 6.3, "each with its own service identity" | Modules in the one `oaf-api` process are told apart by an audited module identity, **not** a security boundary; the boundary is the process's ADR 0020 identity (C32). | Modules sharing a process share its memory; claiming a boundary there would be false. |
| 18 | 6.9 / 6.10, outbound fetches | Every fetch of a tenant-supplied or builder-allowed address goes through M10's egress proxy with an address check (no private, loopback, link-local, metadata, CGNAT or internal ranges; no DNS rebinding; IPv4-in-IPv6 treated as IPv4). The operator **egress allowlist is per tenant** and per route kind (C15, C42, C59, C66; R8, R18, R30). M4's key tests and M12's deliveries use it too (C36). | Watchers, MCP imports, OAuth endpoints and webhooks take URLs from tenants; without the check any of them reaches the platform's own network (SSRF). |
| 19 | 8.1 / 9, phase of the egress proxy | M10's `proxy_fetch` ships in **phase 1** (for M4's key tests), though design 8.1 puts M10 in phase 2. Phase 1 therefore builds part of `oaf-runner` (C36; R18). | A key test is an outbound call to a tenant-supplied address and needs the address check from the first phase. |
| 20 | 6.8, code node | Python, and a code node **cannot reach other services**: no tokens, no network on Docker, only a refused route on Kubernetes (ADR 0004; L26, L31). | A code node runs builder-written code beside the executor's tokens; a network path would make it an exfiltration channel. Tool and HTTP request nodes are how a workflow calls a service. |
| 21 | 6.6, untrusted input and trust policy | Every engine must report `run.input.marked_untrusted` for outside content it reads, and M9 also marks the run from any completed call of a tool with a connection or hosts (C65). The extension trust policy is M5's from phase 3 (C14; R15). | The design gave M9 the record and engines the report (8.1) without saying which content must be marked; M9's own marking from tool calls covers an engine that misses it. The trust policy had no owner before M14. |
| 22 | 6.9, webhooks | A webhook answers 202 only after its run is queued; a per-trigger limit refusal is 429 at once; 503 only when no run committed, and the same delivery key retries the same firing exactly once (C55, C70, C71; R31). | A 202 for a firing later refused would tell the sender its event was accepted when it was dropped. Residual, accepted (L57): a sender without delivery keys may duplicate runs on its own retries. |
| 23 | 6.11, operator endpoints | Operator endpoints live under `/v1/operator/…`; operations naming a tenant pass `check_openapi` only by an explicit list of `operationId`s (C22, C24; R9). | A tenant id in a request must be the exception the review can see, not something a parameter name can slip past. |
| 24 | 6.11, rate limits | Rate-limit counters are kept in Postgres in one-minute windows, defaults **300 per API key and 1,200 per tenant per minute** (C37). | The design asked for a default limit without a store or numbers; Postgres adds no service. |
| 25 | 6.10 / 8.5, serving runs | `oaf-orchestrator` serves the public run and pending-action operations and the event stream, routed by M12's gateway (C10; R11). | The run state and its events live with M9; routing through the API would add a hop and a second copy. |
| 26 | 6.13, OpenTelemetry | The platform holds no telemetry header secret; a backend needing one is reached through an operator-run Collector (C33). | It would be one more secret outside a run, outside 6.3's list. |
| 27 | 6.13, approval links | An approval-link answer **re-evaluates the recipient's role at answer time**, and its lifetime is capped by an installation setting, **default 24 hours** (C38). WhatsApp: **no change** — the design already puts it later; M13's contract keeps it after phase 5. | A forwarded or stale link must not outlive the person's right to answer. |
| 28 | 6.10 / 6.3, signed file links | A link is redeemed by a narrow lookup role (`BYPASSRLS`, read-only on the link table) that mints a `file_link` credential bound to the link; every later step runs under that credential with RLS, `files` and M18's `outbox` admitting it for that one file only; an upload link is redeemed once (T1, T9). | A link carries no credential, so something must find it across tenants; keeping that role read-only and doing every write under the link's own confined credential means no role holds a table-wide write. |
| 29 | 6.13, audit | Operator actions and setup are audited in an **installation-scope stream with no tenant**, readable by the operator only; the audit source is set by the entry point (C11; R5). A file-link upload's entry has source `file_link` and the issuing credential's actor (T1). | The design's audit log is per tenant, and operator actions belong to no tenant. |
| 30 | 6.15, setup link | The setup link **expires after 24 hours**; after setup it serves only operator access recovery (C40). | The design's one-time link had no lifetime; an unused link that never expires is a standing way to become the operator. |
| 31 | 6.15 step 1, separate instances | **No narrowing**: still supported by design through ADR 0020, marked **not yet exercised**, with a phase 2 gate (T2). | Declaring it unsupported would have changed 6.15 silently. |
| 32 | 9, phase 1 and 2 exit checks | Phase 1's isolation check covers **rows and secrets**; **file isolation moves to phase 2's exit check**, where M18 is built (T10). | No phase 1 module stores files, so the phase 1 check could not show it. |
| 33 | 6.1, sign-up | A signed-up workspace is reported **`setting_up`** until its tenant key exists, and secret writes answer `vault.tenant_key_pending` meanwhile (T11, T13). **API change:** `confirmEmailVerification` answers **200** with `{workspace: {membership_id, state}}` instead of 204, and `listMyMemberships`' `state` gains `setting_up`; M16 shows both. | `oaf-auth` holds no grant on M3, so the key is created after the sign-up commits, by a durable job. |
| 34 | 8.5, deployables | A new process, **`oaf-auth`**, built from `oaf-api`: sign-in, sessions and refresh, with its own database login, the only one that can mint a session (ADR 0009, 0014; R23; T3). | Session and credential issuing is isolated from the API: a bug in the API cannot mint a session, and `oaf-auth` holds no master key. |
| 35 | 6.15, the pre-upgrade check and rollback | Design 6.15 says "the UI tells the admin what would break" and makes rollback **one action**. Phase 1 ships **commands only** — `oaf-admin upgrade-check`, `upgrade`, `rollback` — and no screen (M17 OQ 8's accepted default). | `oaf_maint`, the credential these commands need, is printed once to a person and held by them (ADR 0010 point 7a); no service can read it, so no screen can run the check or the rollback on the admin's behalf. Recorded here because it narrows a headline promise (design 10, *Upgrades*). **Still open: decision D2** — option A adds a **read-only** "last upgrade check" screen in phase 2 (P2-9d, P2-9e), fed by `maintenance_records`, with the actions staying commands; option B is commands only. Either way the actions stay commands, so this row stands; D2 decides only whether the result is also readable without a terminal. |
| 36 | 6.9 and 6.11, webhook limits | Phase 1 ruling 9 limits unauthenticated endpoints to 60/min per client address; **`/v1/hooks/*` is exempt** and gets **1,200/min per client address** at the gateway, behind which M11's per-trigger limits are the designed control (M12 section 2 point 6; P2-G6). | At 60/min a legitimate burst from one sender would be refused before the per-trigger limits the design describes apply. |
| 37 | 6.10, how a box reaches the platform | The per-run network holds only the box and the broker, so the broker container serves a second listener, the **API relay** (`:8081`), forwarding only `/v1/…` to the public API with no credential added and the broker token refused; the run token reaches the box as a tmpfs file, never an environment variable (M10 section 3; P2-G4). | Keeps "the box talks to the platform only through the public API" without a route from any run network to a platform network. |
| 38 | 6.3 / 6.14, OAuth apps | `oauth_app = platform \| tenant` becomes **tenant only for phase 3**: every provider, Google and GitHub included, uses the tenant's own app, and `platform` answers `oauth_app.not_found` (M05; P3S-2, C77, audit G14). | No table or setting holds a platform app's client secret, and phase 3 does not invent an installation-wide OAuth store. The cost is that each tenant registers its own Google and GitHub app; the 15-minute path needs no connection, so the exit line does not move. The platform-hosted app's future is **the maintainer decision D3**. |
| 39 | 6.8, approval and form deadlines | 6.8 lets a deadline "approve, reject or fail the run"; a workflow node's deadline outcome is **only reject or fail the run**, and publish refuses `approve` (`graph.deadline_outcome_not_allowed`) (M08 section 2; M09 section 9; P4S-11, R25). | A timeout is never a yes (row 9): an approval that passes by itself is not a person's approval. A builder who wants auto-approval routes the `rejected` port onward. |
| 40 | 6.8, output nodes | "Send to outbound webhook" and "send message" are built in phase 4 as **tool-backed** node kinds: `output.webhook` is a JSON POST to a path under an HTTP connection, through the pinned `http.request` tool and the broker (M08 *Amendments (2026-12-25, oaf-api#17)*), `output.message` sends through the pinned email or Gmail tool. M12's signed, logged subscriptions arrive in phase 5 as version 2 of both kinds (M08 section 2; P4S-12; closes audit G21). | 6.8 lists both in phase 4's node set, while M12, which owns outbound webhooks, is built in phase 5. |

Rows 36 and 37 (2026-11-03, phase 2 start, [`rulings.md`](rulings.md) *Phase 2 start*) refine the design
without changing its words, so the design text carries no mark for them.

Row 38 (2026-11-13, phase 3 start, [`rulings.md`](rulings.md) *Phase 3 start*) **narrows phase 3 only**:
the design's words stand for later phases, and whether a platform-hosted OAuth app is ever built is
the maintainer decision D3. The design text therefore carries no mark for it either.

Rows 39 and 40 (2026-11-18, phase 4 start, [`rulings.md`](rulings.md) *Phase 4 start*) are recorded here
without a mark in the design text, as row 38 is.

---

## 7. Rulings made during phase 0

Every ruling made during phase 0 so work could continue, grouped by theme. The full wording of each, with
its source, is in [`rulings.md`](rulings.md): **L** = the phase 0 ledger (L18 is a maintainer approval, listed
because the ledger files it with the rulings), **R** = the contract round, **T** = this document's review
fix round. Every one of the 120 IDs appears below exactly once (checked by script). "Cost if wrong" is the
ledger's where it recorded one; costs marked **estimate** were written for this document.

| Theme | Rulings | What | Cost if wrong |
|---|---|---|---|
| Process, repositories and CI | L1, L2, L3, L4, L5, L6, L7, L10, L11, L12, L13, L14, L18, L21, L30, L35, L39, L62 | parallel lanes; branches and pins; machines; Task 0 deferral; kernel wiring and hardening minors; private kernel access (deploy key; L18 is a maintainer approval); fan-out deferred; status pass; GitHub Apps and settings; check scripts into CI in phase 1 | L1: none beyond a rebase; L2: larger PRs to read; L3: one repin commit; L4: none; spike numbers note the host; L5: none; L6: unprotected main until the Team plan; L7: one extra small step; issue oaf-kernel#1; L10: one repin commit; L11: none; L12: switch to a vendored wheel; L13: switch to a fine-grained token; L14: kernel changes not auto-tested downstream until then; L18: — (a maintainer decision, recorded here because the ledger files it with the rulings); L21: one status-edit pass in Task 12; L30: none; L35: one more App to manage; L39: more GitHub settings to maintain; L62: drift caught later |
| Kernel shape and shared rules | L8, L9, L40, L41 | redaction beyond the key set; async resolver and UTC times; credential-kind names; uuid7 ids | L8: over-redaction of a harmless key; L9: slightly larger fix; L40: one kernel rename; L41: none |
| Spikes | L15, L16, L17, L19, L20, L22 | tenant clause met by a derived tenant; own engine with gates; mock provider; broker-only token and per-run network; events in the state transaction; vault singleton lock | L15: extra per-query cost, measured in the fix round; L16: switching engines in Phase 2; L17: real-provider behaviour (streaming, auth headers) unmeasured, listed under Not measured; L19: one more token type to mint; L20: re-measure in Phase 2; L22: re-measure in Phase 1 |
| Paper ADRs: providers, code node, canvas | L23, L24, L25, L26, L27, L31 | broker as usage source; adapters in the kernel; bucket credential and M18 in 6.3; code node in two containers, no network on Docker; edit-lock polling | L23: step labels unreliable; L24: move a package; L25: one table row; L26: one more container per box; L27: 2-3 s staleness for viewers; L31: none |
| Paper ADRs: storage, purge, runners | L28, L29, L32, L33, L34, L36, L37, L38 | no injection on remote runners; M3 owns file keys; purge and job credentials; runner identity; purge owner role; job policy literal; deletion removes all jobs and credentials | L28: some SSH-key-only connections unusable on remote runners; L29: an extra M3 call per file open; L32: two more 0014 amendments to review in Task 12; L33: one more App permission; L34: re-review in Task 12; L36: one more BYPASSRLS role to audit; L37: pinned-expression churn; L38: none |
| Contracts: identity, credentials and scope | L42, R1, R2, R12, R13, R20, L45, L56 | M1 issues every credential; usage via the broker's hash; the assistant's on-behalf-of scope; run-token scope; approval links on approve and reject; consumer loops as service identities | L42: contract edits at phase start; R1: contract edits at phase start (ledger, for R1–R17 together); R2: contract edits at phase start (ledger, for R1–R17 together); R12: contract edits at phase start (ledger, for R1–R17 together); R13: contract edits at phase start (ledger, for R1–R17 together); R20: none (ledger); L45: none; L56: none |
| Contracts: secrets and vault | R4, R22, R23, R24, L50, L51, L53, R37 | webhook and sign-in secrets in M3; provider keys within the run scope; `oaf-auth` never holds the master key, R23 applied widely; no cross-module table reads; run scope through M1 | R4: contract edits at phase start (ledger, for R1–R17 together); R22: estimate: one M3 call per brokered provider request (cached ≤ 60 s); a run reaches a newly added provider only through a new agent version; R23: one internal call per sign-up (ledger); R24: estimate: one internal call per webhook signature check or signing; L50: one internal call per sign-up; L51: extra internal calls; L53: see R24; R37: estimate: one internal call per run-scope read by M3 |
| Contracts: background work, events, runs | R5, R6, R7, R10, R11, R33, R38, L44 | installation audit stream; work as jobs or maintenance; the run claim; per-module outboxes and readers; `oaf-orchestrator` serves runs; job credentials per module | R5: contract edits at phase start (ledger, for R1–R17 together); R6: contract edits at phase start (ledger, for R1–R17 together); R7: contract edits at phase start (ledger, for R1–R17 together); R10: contract edits at phase start (ledger, for R1–R17 together); R11: contract edits at phase start (ledger, for R1–R17 together); R33: estimate: one reader definer and minimal role per module to write and audit; R38: estimate: one minimal `BYPASSRLS` reader role per emitting module to audit; L44: more pinned-expression churn |
| Contracts: outbound fetches and SSRF | R8, R18, L46, R28, R29, R30 | egress proxy for watchers and every tenant-supplied address; OAuth exchange mode; secret hosts; per-tenant allowlist | R8: contract edits at phase start (ledger, for R1–R17 together); R18: some on-premises targets need an explicit operator allowlist entry (ledger); L46: some on-prem targets need an explicit operator allowlist; R28: estimate: one more proxy mode and a flow-bound job credential to maintain; R29: estimate: a builder must ask the connection's creator or an admin to add a host before the secret reaches it; R30: estimate: operators maintain allowlist entries per tenant and route kind |
| Contracts: tenancy, buyers, publishers | R9, R15, R16, R21, R34, R35, R36, R39, L43, L52, L54 | tenant-naming allowlist; trust policy owner; deletion lifecycle and buyer's first key; `oaf_tenancy` definers with kind checks; self-rotating buyer key; restore switches nothing on; buyer may undo its publisher's deletion | R9: contract edits at phase start (ledger, for R1–R17 together); R15: contract edits at phase start (ledger, for R1–R17 together); R16: contract edits at phase start (ledger, for R1–R17 together); R21: estimate: if the `oaf_tenancy` pattern fails its phase 1 measurement, M2's cross-tenant operations need another mechanism (ADR 0014 and M02 edits at phase 1 start); R34: estimate: a publisher that loses the buyer's first key needs a support grant or the buyer's own action; R35: estimate: a publisher acting through a delegation cannot run lifecycle, membership or grant operations; it uses its own session or API key; R36: estimate: sign-up and setup must write the lifecycle row before the owner membership; R39: estimate: a publisher's deletion can be reversed by the buyer's owner within the grace; buyer keys rotate at least yearly; L43: key scope narrowed later; L52: owners re-enable triggers by hand; L54: see R39 |
| Contracts: approvals and the assistant | R14, R19, R25, R26, R32, L47, L48 | approved actions performed by the resumed run; undo derived server-side; a timeout is never a yes; approval bound to the revision | R14: contract edits at phase start (ledger, for R1–R17 together); R19: fewer things undoable (ledger); R25: estimate: an approval that should default to yes needs an explicit person; R26: estimate: any change to a draft voids its approval and the person approves again; R32: as R19; L47: fewer things undoable; L48: none |
| Contracts: webhooks and file links | R27, R31, L55, L57, L58, L59 | file links reach one file and method; webhook 202 after the run is queued; bound job mint; keyless-sender duplicates accepted; outcome lookup and link completion definers; reopen rules | R27: one more definer (ledger); R31: estimate: senders wait for the queued run before the 202; a slow start answers 503 and the sender retries; L55: one more definer; L57: rare duplicate runs for keyless senders; L58: two more definers; L59: none |
| Contracts: review bookkeeping | L49, L60 | R18–R22 recorded; M01 leftovers carried into Task 12 (applied) | L49: — (pointer to R18–R22 below); L60: M01 incomplete until Task 12 |
| Ruled for the architecture document | R3, R17, L61, L63, L64, T1, T2, T3, T4, T5, T6, T7, T8, T9, T10, T11, T12, T13, T14, T15, T16, T17 | R3 route ownership; R17 amendments listed for consolidation; m4-6 (file-link audit actor, completion under RLS); separate-host topology kept with a phase 2 gate; ledger gate, 0015 fallback and 0014 status split; `oaf-auth` listed; engine A wait exception; gate rows; scripts to CI; the link lookup role; file isolation in phase 2; no M3 grant to `oaf-auth`; the sign-up key single-use, durable and pending-aware; the link-audit actor derived; the key worker's own dequeue and minimal service login; fix round 3 minors; the key job's tenant derived in the definer and its kind pinned | R3: contract edits at phase start (ledger, for R1–R17 together); R17: contract edits at phase start (ledger, for R1–R17 together); L61: audit attribution detail; L63: extra Phase 2 test; L64: estimate: an extra phase 2 test for the ledger gate; a Redis Streams / NATS measurement only if 0015's gates fail; one more phase 1 guard run; T1: audit attribution detail (ledger); T2: an extra phase 2 test (ledger); T3: estimate: none beyond one more process to deploy and monitor; T4: estimate: some tools cannot be retried automatically and wait for a person instead; T5: none (documentation); T6: estimate: a second transport measurement in phase 2 only if 0015's gates fail; T7: estimate: one more guard and isolation-suite run in phase 1; T8: drift caught later (ledger); T9: one more narrow role (ledger); T10: none (ledger); estimate: file isolation is shown one phase later; T11: none (ledger); estimate: sign-up becomes two transactions and a tenant exists without a key until it is created — a crash between the two could leave it keyless for good, which T13 closes with a durable job; T12: one more job type (ledger, for T12–T14 together); T13: one more job type (ledger, for T12–T14 together); T14: one more job type (ledger, for T12–T14 together); estimate: two more columns on `oaf.credentials`; T15: none (ledger); estimate: one more definer and one more owner role; T16: estimate: none beyond the edits (the ledger records these with I-1's ruling, cost none); T17: none (ledger) |

---

## 8. Open items and gates

### Gates on accepted ADRs

| ADR | Gate | Phase, who | Fallback if it fails |
|---|---|---|---|
| 0013 | (a) racing workers, (b) lease heartbeat, (c) fencing reaches box and ledger, (d) timers across downtime, (e) chaos suite incl. Postgres restart mid-step, (f) mutation controls fail the suite | phase 2, M9; **closed 2026-11-18**: the gate workflow is green on oaf-orchestrator `main` at 7cf5de9, the merge of the harness fix [oaf-orchestrator#77](https://github.com/OpenAgenticFramework/oaf-orchestrator/issues/77) as [oaf-orchestrator#78](https://github.com/OpenAgenticFramework/oaf-orchestrator/pull/78) ([run 44342397494](https://github.com/OpenAgenticFramework/oaf-orchestrator/actions/runs/44342397494), `12 passed, 1 skipped`), and fails with the reaper switched off ([run 44342406084](https://github.com/OpenAgenticFramework/oaf-orchestrator/actions/runs/44342406084)); `git diff 2cea42e 7cf5de9 -- src` is empty, so it holds for the pinned 2cea42e. **Go/no-go: go (2026-11-18)** (ADR 0013 *Status*) | **Temporal**, if (a)–(e) are not green by the end of the run-engine milestone or a double execution cannot be fixed inside the engine |
| 0013 (g) | The **operation ledger**: an outcome-unknown test per write/act tool class, and the reconcile-or-wait-for-a-person path (T4) | phase 2, M9 (contract tests in M09); **closed 2026-11-18**, as the row above (`test_gate_g_outcome_unknown_per_tool_class` passed); E6 holds at the pin | a tool whose class lacks idempotency or reconcile support is **disabled for automatic retry**: an unknown outcome waits for a person |
| 0015 | 1 listener loss on a quiet host at `synchronous_commit=off`; 2 writer contract in 0013 (**met**); 3 failover handling before any promotable replica; 4 200/s with 2–4 writers, ≥ 190/s on the target disk | phase 2, M9's event module; gate 3 before any replica. **Gates 1 and 4 closed 2026-11-18**: both PASSED at the pinned orchestrator; gate 1 on a quiet host (CI runners idle, load 0.8) at 2cea42e, p95 32.1 ms with both listeners killed, `over_1s=0`; gate 4 ≥ 190/s through rule 4's batching (oaf-orchestrator#53, #70). Gate 3 stays deferred | measure **Redis Streams**, then **NATS JetStream**, against the same clauses (T6) |
| 0015 (5) | "Works on Kubernetes": listener direct to the primary, SSE through the ingress, many API pods | phase 6, first cluster | as above |
| 0014 | Guard and isolation suite on the **full amended definer and role set**, a negative control per `BYPASSRLS` definer; M2's first task measures the `oaf_tenancy` and support-grant paths (R21; T7) | phase 1, M1 / M2 | M2's cross-tenant operations need another mechanism (ADR 0014 and M02 edits); the database layer's round-0 measurement stands |
| 0001 | `google-genai` adapter passes its contract tests through a broker route | phase 1, M4 | not in ADR 0001; proposed here: Gemini is not offered until an adapter that takes a base URL passes |
| 0003 | A Python CEL implementation passes the conformance and golden checks | phase 4, M8; **measured 2026-11-18** ([RESULTS.md](https://github.com/OpenAgenticFramework/oaf-kernel/blob/main/measurements/cel_candidates/RESULTS.md), oaf-kernel#34): `cel-expr-python==0.1.4` chosen, killable worker pool taken for the wall clock | the next candidate in order; the separate-process evaluator if the cost limit does not bound time |
| 0004 | The two-container separation holds as built | phase 4, M9 / M10 | (a) Docker only: a root start dropping to two users; (b) one user with `PR_SET_DUMPABLE=0` and tokens only in executor memory (ADR 0004) |
| 0009 | The cross-site test, incl. Safari's partitioned cookie and `http://localhost` | phase 1, M1 | point 3's fallback holds either way; for localhost the Vite proxy or local HTTPS |
| 0011 | `oasdiff` against FastAPI's OpenAPI 3.1 output catches each planted breaking change | phase 1, M12 | down-convert to 3.0 for the check (last resort); a missed kind covered by point 6 |
| 0021 | Point 10 before either App: CODEOWNERS on `dependents.yaml` and workflows, the tag ruleset, no App on a bypass list (Team plan and `main` protection in place since 2026-10-29); the Apps created by an organization owner | before App install; an organization owner | the nightly fallback of point 7, **built by phase 1 Tasks 34–38**: Task 34 the kernel's `dependents.yaml`, CODEOWNERS and the tag gate; Tasks 35 and 36 the nightly and on-dispatch kernel-contract run in `oaf-api` and `oaf-runner`; Task 37 the glue check that the dependents equal the release; Task 38 the fan-out and pin-bump workflows, which replace Task 34's tag gate once point 10 is met and the Apps are installed (audit G3) |
| Topology | One install with API, orchestrator, trigger workers and runner on **separate hosts** passes the smoke and isolation suites (T2) | phase 2; **run 2026-11-18** (`tests/topology/run.sh`, glue#73): four hosts over a WireGuard mesh, 10 of 10 lines PASS (smoke, setup, a diagnostic run and two webhook runs across hosts, box isolation from the database, the internal listeners and another box, the egress allowlist, encryption); the plain-bridge control printed `FAIL encryption` and each planted isolation fault failed its line; shown again on the final phase 2 pins by exit lines E9 and E2-live | — (a failure is a defect to fix; design 6.15 keeps the topology) |

### Conflicts raised in review, now ruled

1. **The m4-6 ruling's two gaps** (link redemption with no credential in scope; the completion's outbox
   row): settled by T9 — a read-only lookup role owns redemption, and every later step runs under the
   link's `file_link` credential with RLS, `files` and `outbox` admitting it for that file only.
2. **Design 9's phase 1 "files"**: settled by T10 — file isolation is in phase 2's exit check.
3. **R23's wording against A71's grant to `oaf_auth`**: settled by T11 — the grant is removed; a
   sign-up's key is created in `oaf-api` after the sign-up transaction commits. The re-review found that
   path could re-key a deleted tenant and could leave a tenant keyless after a crash; T12 makes it single
   use on a `pending_key` row for live tenants only, by M3's service login only, and T13 makes it durable
   (a job enqueued in the sign-up transaction, a health warning after 5 minutes, `vault.tenant_key_pending`
   meanwhile). The link-audit actor is now read from the credential, not passed (T14).

### Measured later (design until then)

- **ADR 0014 beyond the round-0 set**: the phase 1 gate above; API in phase 1's exit check; RLS
  overhead re-measured on a quiet host in phase 1; PgBouncer, asyncpg and ORM scope-setting (ADR 0014
  *Not measured*). **Storage layer closed 2026-11-18 for the local-disk store** (E3 at oaf-api 34d357d;
  M18's cross-tenant refusals, oaf-api#388, #398, #425); open for S3, whose adapter is not built.
  **Runner layer closed 2026-11-18** (E2, suite and live).
- **Managed-Postgres probe** (ADR 0012): phase 1, if the spend is approved; otherwise a phase 6 risk.
- **ADR 0016**: the vault's locking **re-measured in phase 1** (L22's cost); P, R and G chosen as an
  operations decision in phase 1; the product orders wraps by a sequence taken inside the locked region.
- **ADR 0019's product requirements**: **Decision 6's refusals and header handling closed 2026-11-18**
  (oaf-runner's broker tests and the kernel's broker suite at the pin; oaf-runner#31, #45). The
  **sequential budget is open, partly measured**: 1,000 sequential calls added p95 0.409 ms on a hit
  and 0.376 ms on a miss (oaf-runner#53), but with M01, M03 and M04 as in-process stand-ins, so the
  internal calls a deployment adds are not in it. **Concurrent load (phase 3): over budget, not yet
  attributable.** oaf-runner `load/broker_load.py` at the release's pin 51a2f95, 50 boxes × 2 streams
  for 300 s, was first run on 2026-11-18 on an oversubscribed host (load 28–38) and set aside
  ([broker-load-2026-11-18.txt](https://github.com/OpenAgenticFramework/oaf-runner/blob/main/load/results/broker-load-2026-11-18.txt)). Re-run 2026-12-04 on a quiet the runner host (load 1.4 at start,
  2.9 at end, no CI job on the box; glue#79): 0 failed calls, 0 usage writes lost, direct first byte
  median 17.8 ms, but **added p95 290 ms on a cache hit and 297 ms on a miss** against 10 ms and 40 ms:
  OVER BUDGET. The negative control (60 ms injected in the broker) reported OVER BUDGET as it must,
  yet added only about 32 ms over the plain run, so queueing dominates the figure: the broker and the
  hundred box clients share one process and one event loop in this script, and the run cannot say
  how much is the broker. The verdict waits on a load test that puts the boxes in their own
  processes. Still to measure: IPv6, a real provider, Kubernetes and remote runners (M10, phases 3
  and 6).
- **ADR 0015**: listener loss and few-writer throughput (gates 1, 4) **closed 2026-11-18** (above).
- **ADR 0013**: the tightened C2 checks of the spike were never re-run; gates (a)–(g) replace them, and
  **closed 2026-11-18** (above).
- **ADR 0005**: retrieval latency and the size thresholds (phase 3): **measured** (ADR 0005 *Status*,
  recorded 2026-12-04, glue#79): exact search to 10,000 chunks, an HNSW partial expression index above
  (oaf-api m06 migration 0014), hybrid p95 62.7 ms and recall@10 0.990 at 100,000 chunks against
  200 ms and 0.95, on a shared host. Rule 1's prompt threshold stays a design figure. **ADR 0006**: **retention detail
  closed 2026-11-18** (built and tested: [oaf-api#398](https://github.com/OpenAgenticFramework/oaf-api/pull/398),
  [oaf-orchestrator#72](https://github.com/OpenAgenticFramework/oaf-orchestrator/pull/72); tests named in the exit record). **Open, not measured in
  phase 2:** segment size and file-key cache cost (64 KiB is a plan value; no throughput measurement
  and no key cache on `main`), whether Spaces keys can be limited to one bucket, and the async S3
  client (no S3 adapter on `main`).
- **ADR 0017**: the 30 s hold, 10 s heartbeat and 45 s threshold, with many idle runners (phase 6).
- **ADR 0008**: performance on large graphs during a run (*What this does not settle*) **measured
  2026-11-19** ([canvas-large-graph.md](https://github.com/OpenAgenticFramework/oaf-ui/blob/main/measurements/canvas-large-graph.md),
  oaf-ui#26): a 300-node graph fed 50 run events a second for 60 s holds frame time p95 at 16.8 ms
  against a 50 ms target (Chromium, production build). Firefox and WebKit not measured.
- **Engine A's `can_resume`** (M07 OQ 1), which decides whether its waits hold a box (below):
  **measured false 2026-11-18** ([oaf-engines results](https://github.com/OpenAgenticFramework/oaf-engines/blob/main/measurements/results/2026-11-18.txt), oaf-engines#4). The CLI keeps its session
  under HOME, outside the snapshotted workspace, and resumes a truncated or edited transcript without
  complaint, so a resumable engine A is a new engine version (M07 OQ 1).

### Residual risks the ADRs and contracts state

- **A waiting run on an engine that cannot resume keeps its box, claim and run credential** until the
  run's time limit (design 6.6; M09; T5). Engine A's `can_resume` is measured false (above), so every
  engine A wait for an approval or a question holds a box and a live credential across a human wait.
- **ADR 0014's open bug class**: multi-tenant in-process state (the API request context, workers over
  their life, application caches, event fan-out, the authentication service, internal callees, the
  broker holding many runs' hashes) and, since this round, **every `BYPASSRLS` owner role**, where the
  in-body row check is the only layer. Each has an owner and a required test.
- **A credential hash is a bearer value at the database layer**: never logged, traced or stored (ADR
  0014, 0020).
- **`oaf_maint` is a full data compromise short of superuser**; its credential is operator-held and, on
  Kubernetes, in a separate namespace (ADR 0010 point 7a).
- **A lost master key loses every secret** — by design, and the platform says so (design 6.3).
- **Tenant deletion is bounded for backups** by P + R (self-hosted, if retired sealed backups are
  destroyed) or P + R + W (hosted) (ADR 0016 point 6).
- **An upstream that echoes the injected credential** would put it in the box; the broker should redact
  the exact value from responses (ADR 0019 *Consequences*).
- **Webhooks**: a sender without delivery keys may duplicate runs on its own retries (L57); any
  `oaf_worker` holder that knows a firing id can call `oaf.firing_outcome`, bounded by the random id —
  the effect is a 503 and a retry, never a wrong outcome.
- **A signed-up workspace has no tenant key for a short time** after sign-up (T11–T13): it is reported
  `setting_up`, secret writes answer `vault.tenant_key_pending`, the durable job retries, and platform health
  warns if any stays pending over 5 minutes.
- **Every upload and download passes through M18**, which carries the full bandwidth and encryption work;
  not measured (ADR 0006).

### Not yet decided or not yet built

- **ADR 0012's spend** (probes and the phase 6 standing cluster): open.
- ~~**Kernel 0.2.0**~~ **Released 2026-10-30** as `oaf-kernel` `v0.2.0` (commit `515fdb7`): contracts
  C23 and C24 and rules.md Gaps 2, 4, 7–9 and 11 are closed there — the credential literal (`run`, `job`,
  `approval_link`, `file_link`), the audit `source` (incl. `file_link`) and installation-scope entries,
  `check_openapi`'s tenant-name list, the fourteen-entry allowlist and the schema-name rule,
  `scoped_transaction`, `oaf-migrate`, the lint, the contract declaration format and HTTP adapter with the
  deadline, trace and idempotency middleware, the log-masking filter, and the contract-suite harness.
  **Still open after it:** Gap 3 is closed instead by `oaf-api` (commit `b735129`, its `OpenAPI` workflow);
  Gap 5 only in part (`to_uuid` and `from_uuid` exist, but `Event.id`, `Event.tenant_id` and
  `AuditEntry.tenant_id` are still plain `str`, unchecked by `parse_id`); Gaps 6 and 10, and the one
  shared lock rule, have no task yet (audit G30). See rules.md *Gaps*.
- **CI mechanisms decided but not built** (rules.md Gap 14). The contract-consistency scripts are no
  longer among them: they are in this repository's CI (L62, T8; section 3).
- **Contract open questions**: each contract's *Open questions* names an owner and a phase.

---

## Amendments: applied and open

Every amendment pending before this document, and where it went. "Applied" means edited in the target
with a dated note; for ADRs 0001, 0005, 0015 and 0018 the application is a **dated pointer note at the
top** (plus, for 0015, the new gate and fallback) — their decision text is unchanged and the note says
what now holds. Design sections edited: 6.1, 6.2, 6.3, 6.4, 6.5, 6.7, 6.8, 6.9, 6.10, 6.11, 6.13, 6.15,
8.1, 8.5, 9.

| Source | Count | Applied | Open |
|---|---|---|---|
| ADR → ADR / design (rules.md table, incl. ADR 0004 point 3 and ADR 0017 point 6) | 15 | 15 — ADRs 0014, 0016, 0019; design 6.3 | 0 |
| Naming errors (rules.md Gap 13: ADR 0014 "M2" for M1; ADR 0019 "M8" for M10) | 2 sets | 2 | 0 |
| Phase 0 plan line on the Team plan | 1 | 1 | 0 |
| Contracts list A (144 definers — A106, A107 added in review fix round 2, A108 in fix round 3, A109 after the R21 measurement on 2026-10-31, A110 on 2026-11-01, A111–A122 (installation-scope vault writes) and A123–A124 (OQ 7) on 2026-11-01, A125–A126 (vault reads) on 2026-11-02, A127–A128 (refresh families), A129–A135 (operator gate, API keys, setup hooks) and A136–A138 (sign-up and password login) and A139–A141 (the signed-in user; A7 withdrawn) on 2026-11-03 (run-ahead), A142–A144 (M3's sign-in secret predicate, the egress allowlist definers) on 2026-11-03 (security check) — 14 purge definers, 1 grant change) | 158 | 158 — adopted as ADR 0014's allowlist (*Amendments* item 4) | 0 |
| Contracts list B (design 6.3) | 3 | 3 — design 6.3 table | 0 |
| Contracts list C (ADRs, design, kernel) | 73 | 71 — ADRs 0001, 0002, 0005, 0006, 0009, 0013–0020 (C73 in ADRs 0009 and 0014 on 2026-11-01); the design sections above; rules.md 2, 3, 14 | 2 — C23, C24 (kernel 0.2.0 code, not a document) |
| M01 leftovers (A100, A102, A105 in M01; link mint returns the credential id; m3-3, m4-3, m4-4, m4-5) | 8 | 8 (m4-4's grants since withdrawn by T1; the redeemed-credential column by T9) | 0 |
| Minor m4-6 | 1 | 1 — by Rulings (2026-10-29) T1 and T9 (contracts M01, M13, M18, README A84, A93, A98, A102, A104; rules.md 1, 3; ADR 0014) | 0 |

<!-- {% endraw %} -->
