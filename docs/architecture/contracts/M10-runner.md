# M10 — Runner (contract)

| | |
|---|---|
| Module | M10 Runner |
| Repository | `oaf-runner` (box backends, egress proxy and credential broker, remote-runner registration and gateway); `oaf-remote-runner` (the program installed on other machines) (design 8.5) |
| Owning phase | 1 (the address check and `proxy_fetch` only, for M04's key tests); 2 (Docker backend, broker, fake backend); 6 (remote runners, Kubernetes backend) |
| Kind | **Full contract** |
| ADRs implemented | 0019 (broker, broker-only token, per-run networks, refusals, budget), 0017 (remote-runner protocol), 0022 (remote-runner packaging), 0004 (two-container workflow box), 0002 rules 5 and 11 (package mounts, trust root, credential-free route kind — proposed), 0001 rules 7–8 (usage of record, SigV4 injection), 0006 (boxes reach files only through the API; extension archives through M18), 0014 (*Runner*), 0020 (internal listener; boxes never route to it), 0012 (phase 5 cluster probe), 0010 (schema `m10_runner`) |
| Design | 6.10 (the box, remote runners), 6.3 (the credential broker), 6.15 step 6, 8.1 |
| Rulings that bind this module | R1, R2, R3, R5, R6, R8, R9, R10, R15, R17, R18, R22, R24, R28, R30 — the 15 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

## Depends on

| Call | Why |
|---|---|
| `M01.authorize`, `M01.require_operator` | permission checks on runner administration (rules 2); installation-scope runner administration |
| `M01.issue_broker_token`, `M01.bind_broker_token`, `M01.revoke_broker_tokens` | ruling R1: M1 issues the broker-only token (kind `broker`); M10 requests it at box start, binds it to the box address or runner id, passes it into the box and stores nothing |
| `M01.resolve_broker_token` | the broker's lookup of a presented token: run, tenant, bound connections, bound providers (`RunScope.providers`, ruling R22) and the run's credential hash (ruling R2) |
| `M01.bind_run_credential` | a remote run's run credential is bound to the assigned runner id at assignment, as its broker token is (fix I10) |
| `M03.credential_for_broker` | the current credential for a brokered **connection** route, through a ≤ 60 s cache (ADR 0019 rule 7) |
| `M03.credential_for_broker_provider(run_id, provider_id)` | the current key for a **provider** route, per request (≤ 60 s cache, ADR 0019 rule 7); M3 refuses a provider not in the run's `RunScope.providers` (ruling R22) |
| `M03.mint_for_run`, `M03.revoke_minted` (M3's `VaultInternalV1`, amended 2026-11-19, oaf-kernel#185) | minted, short-lived credentials (≤ 1 h) a box must hold (6.3 way 2), and the revocation of exactly what a failed start minted (oaf-kernel#168) |
| `M03.sign_runner_certificate`, `M03.runner_ca_certificate` (phase 6, glue#42) | the 7-day client certificate a runner registers and renews with, and the CA certificate it pins the chain from on its first call |
| `M03.injection_for_run` | "enters the box" secrets, local backends only (6.3 way 3; ADR 0017 point 12) |
| `M03.sign_runner_certificate` | sign a runner's CSR with the runner CA, which never leaves M3 (ADR 0017 point 2) |
| `M04.record_usage` | usage of record for every LLM call from a box (ADR 0001 rule 7), forwarding the run's credential hash (ruling R2) and the trusted `version_ref` from the `BrokerGrant` as `UsageRecordIn.version_ref` |
| `M04.get_prices`, `M04.get_run_spend` | the broker's per-run running cost for max spend, reloaded after a restart (ADR 0001 rule 7) |
| `M04.get_provider_route` | provider routes for the route table M10 owns (ruling R3): upstream, injection kind and provider id only — never a secret handle (ruling R22) |
| `M05.route_specs` | connection routes: a bound connection's upstream base URL, injection rule, `auth` (amended 2026-11-20, oaf-runner#5), method and path limits (ADR 0019 rule 1; ruling R3) |
| `M05.package_mounts`, `M05.get_trust_policy` (M5's `ToolsInternalV1`, amended 2026-11-19, oaf-kernel#185) | the mounts of the run's own pinned packages, with certificates, and the trust root a box is given read-only for extension mounts (ADR 0002 rule 5; ruling R15) |
| `M05.request_token_refresh`, `M05.report_connection_needs_attention` (M5's `ToolsInternalV1`, amended 2026-11-20, oaf-runner#5) | a 401 on an `oauth` connection route: one refresh per connection per run, then the `revoked` mark M13 raises the one alert on (design 6.3) |
| `M09.report_box_state`, `M09.claim_is_current`, `M09.get_run_pins` | box lifecycle reports, the lease-keyed sweeper (through `oaf.claim_is_current`, no credential), package pins |
| `m10_runner.replace_egress_allowlist(jsonb)`, `m10_runner.egress_allowlist_entries()` (M10's own definers, A143, A144) | the operator egress allowlist's only write and only whole read, under the operator credential the api forwards (RA1; ruled 2026-11-03 (security check)) |
| `m10_runner.claim_box_sweep(int)`, `m10_runner.complete_box_sweep(uuid)`, `m10_runner.on_tenant_lifecycle(uuid)` (M10's own definers) | box teardown with no run credential: the sweeper, tenant suspension and deletion (installation maintenance, ruling R6; fix I9) |
| `M18.get_installation_object_for_run` (M18's `FilesInternalV1`, in chunks, amended 2026-11-19, oaf-kernel#185) | extension archives, signatures and certificates for box start (ADR 0006 rule 8) |
| `M18.create_run_file`, `M18.get_file`, `M18.issue_download_link` (M18's `FilesInternalV1`, amended 2026-11-18, oaf-kernel#181), and M18's content routes through the links they answer | a paused long-lived run's workspace snapshot, stored as a file of the run and read back at resume, under the run's credential (amended 2026-11-18, oaf-kernel#175) |
| `M13.record_audit` | audit of runner administration and of each secret use by the broker (written asynchronously, ADR 0019 rule 7) |
| `M13.record_installation_audit` | installation-scope runner administration (ruling R5) |

## 1. Owns

Schema `m10_runner` (ADR 0010). Tenant tables carry `tenant_id` with RLS enabled and forced;
installation-scope tables carry no `tenant_id`, sit outside tenant RLS, and are written only through
operator-authorised paths (the pattern of ADR 0006 rule 8).

| Table / storage | Holds |
|---|---|
| `boxes` (tenant) | id, run id, **fencing generation** of the claim that started it, backend (`docker`, `kubernetes`, `remote`, `fake`), runner id (remote), image digest, limits, status (`creating`, `running`, `stopping`, `gone`), per-run network id, box address, exit reason, times |
| `box_routes` (tenant) | per box: route name, connection id, kind (`header`, `sign_sigv4`, `credential_free` — proposed, `mail` — amended 2026-11-20, OpenAgenticFramework#382), upstream base URL, injection rule, **`auth`** (`oauth` \| `api_key`, from the route spec; amended 2026-11-20, oaf-runner#5), method and path limits |
| `runners` (tenant) and `installation_runners` (installation) | id, group, **server-side labels**, reported automatic labels and mismatch flag, ephemeral, capacity, version, **current and previous certificate fingerprints**, status (`idle`, `busy`, `offline`), `last_seen` (server receive time), revoked |
| `runner_registration_tokens` (tenant) and `installation_runner_registration_tokens` | hash, group, custom labels, ephemeral, expires (1 h), used (ADR 0017 point 1) |
| `runner_groups` (tenant) and `installation_runner_groups` | id, name, which agents and workflows may use it; installation groups also list admitted tenants (6.10) |
| `remote_jobs` (tenant) | queued remote work: run id, required labels, runner group, the release version floor, assigned runner, lease generation, lease expiry, status (`waiting_for_runner`, `assigned`, `running`, `ended`), queued at, assigned at, attempts. Two columns exist so that A38 can decide without reading another module's tables: `definition` (the run's agent or workflow, kind and id), which the group rule tests, and `binds_injected_connection` (boolean), which M9 writes when it queues the job, from the route kinds it has already resolved for that run. `waiting_for_runner` is the state a job sits in while no live runner matches it: section 3, *A run waiting for a runner* |
| `outbox` | runner facts as module events, written in the transaction of the change (ruling R10) |
| Platform images | digest-pinned per release (ADR 0021): minimal engine, one per engine A CLI, the workflow image, the diagnostic image. Tenants cannot bring images (6.10) |
| `oaf-remote-runner` local state | the runner's private key (`0600` in a `0700` directory), certificate, install method — on the runner machine only (ADR 0022 point 3) |

| `egress_allowlist` (installation) | operator-approved on-premises targets that the address check would otherwise refuse (ruling R18): host or CIDR, port, **`tenants`** (a list of tenant ids, or `all` — an installation-wide entry), **`route_kinds`** (any of `provider`, `connection`, `credential_free`, `mail`, and the `proxy_fetch` callers `key_test`, `watcher`, `mcp`, `oauth`, `webhook_delivery`, `chat_delivery`), reason, by, at (fix round 2, ruling R30; `chat_delivery` amended 2026-11-19, oaf-kernel#231; `mail` amended 2026-11-20, OpenAgenticFramework#382, so an operator can admit an on-premises mail server). **Columns**, as oaf-runner's `0001_egress_allowlist` creates them (ruled 2026-11-03 (security check)): `position`, `target`, `port`, `all_tenants` (true exactly when `tenants` is empty, enforced by the table's `CHECK (all_tenants = (cardinality(tenants) = 0))`), `tenants uuid[] NOT NULL`, `route_kinds text[]`, `reason`, `created_by`, `created_at`. **Grants:** `oaf_worker` holds **`SELECT (target, port, tenants, route_kinds)` only** (the address check's columns; an empty `tenants` is `all`): no write, and never `reason`, `created_by` or `created_at`; `oaf_app` holds nothing (RA1). Written only through `m10_runner.replace_egress_allowlist(jsonb)` (A143) and read whole only through `m10_runner.egress_allowlist_entries()` (A144), both owned by `oaf_egress_writer` |
| `egress_platform_networks` (installation) | `cidr` (primary key): the platform-internal ranges of ruling RA2 (`OAF_EGRESS_PLATFORM_NETWORKS`), so A143 can refuse an overlapping entry inside the database. Written only by M10's migrate step (`migrate-runner`, as the owner), which replaces the rows with the value the compose generator gives the runner, at every migrate; no application role writes it. `oaf_worker` holds `SELECT (cidr)`, and `oaf-runner` refuses to start (exit non-zero, logged reason) unless its own `OAF_EGRESS_PLATFORM_NETWORKS` equals the table's set, so the write-time and fetch-time checks read one list (ruled 2026-11-03 (security check)) |

**`oaf_egress_writer`** (RA1; ruled 2026-11-03 (security check)): `NOLOGIN`, **not** `BYPASSRLS` (both egress tables are installation-scope with no RLS, so nothing needs it). Grants, and nothing else: `SELECT (position, target, port, tenants, route_kinds, reason)`, `INSERT` and `DELETE` on `m10_runner.egress_allowlist` (table-wide `INSERT` because A143 writes every column of each new row, and `DELETE` is table-wide by design: A143 replaces the whole list); `SELECT (cidr)` on `m10_runner.egress_platform_networks`; `EXECUTE` on `oaf.current_credential_is_operator()` (A46) and `oaf.current_subject()`. It owns A143 and A144 only; no login and no application role is a member of it, and the guard asserts `NOLOGIN NOBYPASSRLS` for it. **The audit is not a definer call:** `M13.record_installation_audit` is M13 code that inserts as the caller's login (`oaf_worker` holds `INSERT` only on M13's `installation_audit`), so `oaf-runner` writes the entry in the same transaction as A143 and a failed audit rolls the replacement back; the owner holds no M13 privilege, which keeps A143 off another module's tables (R24–R38).

**`oaf_runner_gateway`** (glue#42): the owner of A38 and of the five gateway definers of section 3
(A181–A185).
`NOLOGIN`, **`BYPASSRLS`** — a remote runner presents a certificate, not a credential, so there is no
`oaf.current_tenant()` for the tenant wall to compare against and the wall cannot do this work. The
definers are the wall instead: each is keyed on the runner row the channel's certificate names, and
none of them takes a tenant, a scope or a job from its caller. Grants, and nothing else: `SELECT`,
`INSERT`, `UPDATE` on `m10_runner.runners`, `m10_runner.installation_runners` and
`m10_runner.remote_jobs`; `SELECT` on `m10_runner.runner_groups`, `m10_runner.installation_runner_groups`
and `m10_runner.boxes`; `INSERT` on `m10_runner.outbox`; `EXECUTE` on `oaf.assign_remote_job(uuid)`
(A38). It holds nothing on any other module's tables (R24–R38), owns A38 and A181–A185 and nothing else, and no
login and no application role is a member of it. The six are executable by **`oaf_worker` only**
(RA1: the runner's login is `oaf_worker`, never `oaf_app`), pinned by full signature.

**`job` credential:** no M10 table admits it (ruling of 2026-10-29): `proxy_fetch` under a job reads and
writes no M10 row, and box teardown without a run credential is maintenance (section 2, *Box sweeper*).

The runner CA key is **not** M10's: it is an installation-scope vault secret held by M3. **Broker tokens are
not M10's either** (ruling R1): M1 issues them and keeps their hashes in `oaf.broker_tokens` (outside
tenant RLS, read only by `oaf.resolve_broker_token`; M01 section 1);
M10 holds a token only in transit to the box and caches lookups for at most 60 s.

## 2. Internal interface

`oaf_kernel.contracts.m10_runner`; the fake is `oaf_kernel.fakes.m10_runner` (the contract's earlier `fakes.m10` is corrected, ruled 2026-11-03 (run-ahead), oaf-kernel#21); internal paths `/internal/m10/v1/…`. Boxes never route to the internal
listener (ADR 0020 point 1).

### Models (summary)

- `BoxSpec(run_id, fencing: int, kind: Literal["agent","engine_a","workflow","diagnostic","system"],
  image: str, limits: Limits, routes: list[RouteBinding], minted: list[ConnectionRef],
  injected: list[ConnectionRef], packages: list[PackagePin], runner_labels: list[str],
  runner_group_id: str | None, run_token: SecretStr, max_spend: Decimal | None, idle_pause_s: int | None,
  engine_spec: dict | None = None, workspace_snapshot: WorkspaceSnapshot | None = None,
  model_calls_used: int | None = None, credential_free_hosts: list[str] = [],
  input_seq: int | None = None)`. `engine_spec`
  (amended 2026-11-08, S0-1) is the engine's run spec without its secrets, built by M9; see *Engine spec
  delivery* below. `workspace_snapshot` (amended 2026-11-18, oaf-kernel#175) resumes a paused long-lived
  run; see *Workspace* below. `model_calls_used` (amended 2026-11-18, oaf-kernel#179) is how many model
  calls the run has already made: M9's count of the run's `run.llm_call.started` events at this box's
  start, every earlier box and claim included, `0` for a run's first box. Strict, never negative. M9 sets
  it on every box that has an `engine_spec`; it is `None` only for a box that runs no engine. The broker
  starts the run's step count from it (section 3 *Model limits*). **For a long-lived run that has
  started an input** (amended 2026-11-26, oaf-runner#94) it counts only the calls since that input
  began, and `input_seq` names the input: see *A long-lived run's steps are per input* below. `credential_free_hosts` (amended
  2026-11-20, OpenAgenticFramework#379) is a system box's credential-free hosts; see *A system box's
  credential-free hosts* below.
- `WorkspaceSnapshot(file_id: str, digest: str)` (amended 2026-11-18, oaf-kernel#175): the M18 file a
  workspace was saved as, owned by the run (`OwnerRef(kind="run", id=<run id>)`), and `digest`, the
  SHA-256 of the stored bytes as `sha256:<64 lower-case hex>`. The archive format is M10's own; nobody
  else reads the bytes. **Its expiry is the run's** (oaf-kernel#178 review round 2): M10 sets none; M18
  derives a run-owned file's `expires_at` from the owning run (null while the run is live, then its
  `retain_until`, which M9 pushes with `set_owner_expiry`), never a fixed period.
  `SnapshotWorkspaceRequest(box_id: str, fencing: int >= 1)`.
  `Limits(cpu, memory_mb, disk_mb, run_time_s, workspace_mb: int | None = None)` — tenant defaults, per-agent overrides (6.10).
  `workspace_mb` (amended 2026-11-11, S10-3) is the size of the box's `/w` workspace tmpfs; `None` means
  no `/w` (see *Workspace (slice 2)* below).
- `Box(id, run_id, fencing, backend: BoxBackend, runner_id | None, status: BoxStatus, created_at)`.
- **Field rules** (ruled 2026-11-03 (run-ahead), oaf-kernel#21): `ConnectionRef(connection_id: str, route: str | None)`;
  `RunnerProblem(code: RunnerProblemCode, message: str)`; `NetworkHandle(network_id: str)`; `BackendBox(ref: str,
  run_id: str, fencing: int, address: str | None)`; `ResolvedBoxSpec` = `BoxSpec` with `limits` clamped to the
  installation maximum; `RunnerCapacity(boxes_running: int, capacity: int, failing_boxes: int,
  installation_wide_egress_entries: int)`, counts only. `Limits(cpu: float > 0, memory_mb: int > 0, disk_mb: int > 0,
  run_time_s: int > 0, workspace_mb: int > 0 | None)`; `fencing >= 1`; `idle_pause_s >= 1`; `max_spend: Decimal >= 0 | None`; `run_token: SecretStr`.
  Models are frozen, `extra="forbid"`, `hide_input_in_errors=True`. Defaults and maximums (1 / 1,024 / 2,048 / 3,600
  and 4 / 8,192 / 20,480 / 7 days) are the fake's constructor arguments, not constants. `workspace_mb`
  (S10-3) defaults to 512 when M9 asks for a workspace and is clamped to the installation maximum, also a
  constructor argument (2,048 in the fake).
- **Connection route names** (amended 2026-11-11, S10-3): a `RouteBinding` for a connection names its
  route `<connection_id>.<template>` (for example `conn_….github_git`), one binding per route template
  the run uses; the box calls it at `/c/<connection_id>.<template>/…`.
- `BoxStatus = Literal["creating","running","stopping","gone"]` (the table's status);
  `BoxBackend = Literal["docker","kubernetes","remote","fake"]`.
- `BoxState = Literal["started","exited","lost"]` — a report to M9, not a status; defined in M09's kernel module
  (`oaf_kernel.contracts.m09_orchestrator`) and imported here, never redefined. `PackagePin` is imported the same
  way. M10's `BoxStateReporter` and `ClaimCheck` are local callable aliases until oaf-kernel#20 lands (ruled
  2026-11-03 (run-ahead), oaf-kernel#20, oaf-kernel#21).
- `RunnerCheck(ok: bool, problems: list[RunnerProblem])` — each problem a code and a plain message
  ("Docker socket not reachable"). **The codes** (amended 2026-11-03, P2-G21) are exactly the eleven below
  (`isolation_not_checked` added 2026-12-26: the runner could not run a check, which is not a breach),
  `RunnerProblemCode` in the kernel, with message keys `runner.problem.<code>` in both catalogues:

  | Code | `en` | `es` |
  |---|---|---|
  | `docker_unreachable` | Docker socket not reachable. | No se puede acceder al socket de Docker. |
  | `isolated_network_unavailable` | This host cannot create isolated box networks; add the firewall rule from the install guide. | Este equipo no puede crear redes aisladas para los contenedores; agrega la regla de cortafuegos de la guía de instalación. |
  | `box_image_missing` | The test box image is missing. | Falta la imagen del contenedor de prueba. |
  | `box_start_failed` | The test box could not start. | No se pudo iniciar el contenedor de prueba. |
  | `box_reached_database` | A test box reached the platform database. | Un contenedor de prueba alcanzó la base de datos de la plataforma. |
  | `box_reached_internal_listener` | A test box reached an internal platform service. | Un contenedor de prueba alcanzó un servicio interno de la plataforma. |
  | `box_reached_host` | A test box reached this host. | Un contenedor de prueba alcanzó este equipo. |
  | `box_reached_other_box` | A test box reached another box. | Un contenedor de prueba alcanzó otro contenedor. |
  | `broker_unreachable` | A test box could not reach the credential broker. | Un contenedor de prueba no pudo contactar al intermediario de credenciales. |
  | `box_privileged` | A test box ran with more privileges than allowed. | Un contenedor de prueba se ejecutó con más privilegios de los permitidos. |
  | `isolation_not_checked` | The runner could not check whether test boxes are isolated from a platform address. Set OAF_RUNNER_CHECK_HOST_PORTS to a port that listens on this host, or check the platform addresses in the runner's settings. | El runner no pudo comprobar si los contenedores de prueba están aislados de una dirección de la plataforma. Indica en OAF_RUNNER_CHECK_HOST_PORTS un puerto que escuche en este equipo, o revisa las direcciones de la plataforma en la configuración del runner. |

### Boxes

```python
class Boxes(Protocol):
    async def start_box(self, ctx: TenantContext, spec: BoxSpec) -> Box:
        """Create the per-run network and routes, get the broker token from M01 (issue, then bind to the box
        address once it exists, ruling R1), then the box (two containers for a workflow box)."""
        # Kinds: run. Callers: oaf-orchestrator.
    async def stop_box(self, ctx: TenantContext, box_id: str, reason: str) -> None:
        """Drain the broker's in-flight calls of the run (≤ 10 s, then cut, writing their usage either way),
        destroy the box and its network, revoke its broker token through M01; idempotent. Called by M9 with
        the claim's run credential **before** M9 revokes it (M09 *Run end*)."""
        # Kinds: run. Callers: oaf-orchestrator.
    async def attach_box(self, ctx: TenantContext, run_id: str, fencing: int) -> Box | None:
        """Return the run's live box for a resumed worker at the current fencing generation, or None.
        Amended 2026-11-03 (P2-G17): the box is returned only when its row's fencing equals the current
        claim's and the backend reports it running; otherwise None, and the worker starts a fresh box
        after marking the old one `stopping`. A resumed worker never adopts a superseded box."""
        # Kinds: run. Callers: oaf-orchestrator.
    async def get_box(self, ctx: TenantContext, box_id: str) -> Box:
        """One box's state."""
    async def snapshot_workspace(self, ctx: TenantContext, box_id: str, fencing: int) -> WorkspaceSnapshot:
        """Amended 2026-11-18 (oaf-kernel#175). Save a running box's workspace to M18 as one file owned by
        the box's run, so M9 can pause a long-lived run idle beyond `idle_pause_s`. **Quiesced before
        capture** (oaf-kernel#178 review round 1): M10 first stops every process of the box (Docker:
        `pause`), so the workspace takes no more writes, then captures and stores it. The box stays
        quiesced: its row stays `running` until M9 calls `stop_box` once it has recorded the snapshot,
        `attach_box` never returns it, and a repeated call captures the same bytes (same digest). A write
        attempted after the quiesce fails in the box; it is never accepted and then lost. **A failed
        store resumes the box** (review round 2): before answering `box.snapshot_failed`, the call that
        quiesced the box resumes its processes, so the run is not left stuck and M9 may try again; a box
        an earlier successful snapshot quiesced stays quiesced. `box.not_found` for a box that is not the
        caller's or not `running`; `box.stale_fencing` when `fencing` is not the box's own generation or
        that claim is no longer current; `box.snapshot_failed` when the workspace could not be stored. A box
        with no workspace is saved as an empty archive, so every pause has a file."""
        # Kinds: run. Callers: oaf-orchestrator.
    async def begin_input(
        self, ctx: TenantContext, box_id: str, fencing: int, input_seq: int, model_calls_used: int
    ) -> None:
        """Amended 2026-11-26 (oaf-runner#94). A long-lived run's box started its next input: M9 calls this
        once it has recorded that input as the run's current one (M09 section 2 *A long-lived run's
        current input*), with `model_calls_used`, M9's count of that input's calls so far (`0` when the
        append that started it is the one being answered). The broker applies it exactly as a reopen
        (section 3 *Steps*): a **greater** input than the one it holds (none counts as 0) takes
        `model_calls_used` as its count; the **same** input keeps the larger of the held count and
        `model_calls_used`; a **smaller** one changes nothing. So a repeated, late or retried call never
        gives an input a second budget, never discards calls already counted for it, and never takes a
        newer input's count away. M10 answers only once the broker holds the result, so the box's next
        model call is counted against the new input. `box.not_found` for a box that is not the caller's run's or not `running`;
        `box.stale_fencing` when `fencing` is not the box's own generation or that claim is no longer
        current. Never callable from a box: it is an internal operation (boxes never route to the internal
        listener, ADR 0020 point 1), and the adapter admits it only from the service `orchestrator`, proven
        by that service's own token beside the forwarded credential (ADR 0020 point 3). A run token alone,
        which is all a box holds, is refused before the handler runs."""
        # Kinds: run. Callers: oaf-orchestrator.
    async def check_runner_labels(self, ctx: TenantContext, labels: list[str]) -> list[str]:
        """The labels no runner visible to the caller carries (tenant or admitted installation runners);
        empty when every label can be served. For M14's installation bindings and M06/M08's profiles."""
        # Kinds: session, api_key, delegation. Callers: oaf-api (M6, M8, M14).
```

`start_box` rules:
- **Credential order** (6.3): every bound connection that can be brokered is a route; only those that
  cannot are minted (≤ 1 h) through M3; only connections a tenant admin marked "enters the box" are
  injected, at start, and gone with the box. **Only M10 injects** (8.2).
- **Injected secret delivery** (amended 2026-11-16, oaf-runner#54): for each connection `injected`
  names, M10 asks `M03.injection_for_run` under the run's credential **before anything exists**, and
  writes the answer only to the tmpfs file `/run/oaf/injected.<connection_id>.json` (mode `0400`, owned
  by the box user; `{"kind", "fields"}`), the same way as the run token and before `spec.json`;
  never an environment variable, a label, a log line or a `boxes` row. A connection id must match
  `<prefix>_<32 hex>` or the spec is refused. M3's refusals `vault.not_injectable`,
  `vault.not_bound_to_run` and `vault.no_injection_on_remote_runner` are answered unchanged and leave no
  network, container or token; any other failure is `box.start_failed`.
- **No host access:** no host mounts, no privileged mode, unprivileged user, `NET_RAW` dropped, no
  route to the platform database or internal network (6.10; ADR 0019 rule 3).
- **One internal network per run with no host address** (isolated gateway mode), holding the box and
  the broker; a host that cannot use that mode gets a host firewall rule dropping box subnets' traffic
  to the host (ADR 0019 Consequences). Subnets come from `OAF_BOX_SUBNET_POOL` (default
  `172.30.0.0/16` in `/28`s, 4,096 networks); phase 2 Task 2 measures the creation cost with the
  broker's attach limit, and `capacity()` reports the measured bound (amended 2026-11-03, P2-G16).
- **Run token delivery** (amended 2026-11-03, P2-G4): the run token and the claim's fencing are written
  to tmpfs files in the box, `/run/oaf/run_token` and `/run/oaf/fencing` (mode `0400`, owned by the box
  user), **never** an environment variable, which leaks to child processes and to `docker inspect`.
  `BoxSpec.run_token` is the one channel allowed to carry that bearer value between services (ADR 0020
  forbids bearer values in `OAF-On-Behalf-Of`; a box spec is not that header): masked, never logged,
  never stored in a `boxes` row.
- **Engine spec delivery** (amended 2026-11-08, S0-1): when `BoxSpec.engine_spec` is set, M10 writes
  it as JSON to the tmpfs file `/run/oaf/spec.json` (mode `0400`, owned by the box user) beside the
  run token and fencing files, the same way, and **never** as an environment variable. M9 builds it from
  M6's `FrozenAgent` and the run: every field of M7's `EngineRunSpec` except the run token, the broker
  token and the fencing, which reach the box only through their own channels, so it holds no secret.
  M10 never changes it; it is not logged and not stored in a `boxes` row (it holds the run's
  input). It is `None`, and no file is written, for a box that runs no engine (`diagnostic`, `system`).
- **The workflow box's channel secret** (amended 2026-11-18, phase 4 start; oaf-box#33, P4S-36). For a
  `kind="workflow"` box M10 generates a random secret of at least 32 bytes per box and writes it, after
  start and like the run token, to `/run/oaf/channel_secret` (mode `0400`) in **each** of the two
  containers' own tmpfs, owned by that container's user (10001 in the executor, 10002 in the code
  container), **never** on the shared scratch volume, never in an environment variable, a log or a
  `boxes` row. The code runner reads it, deletes the file and makes itself non-dumpable before any user
  code runs; the executor and the code runner then prove it to each other on every connection
  (HMAC-SHA256 over a role label and both sides' nonces, compared in constant time). Without the file both
  ends refuse to talk (fail closed). It is the separation inside the code container, where user code runs
  as the runner's own user; the token separation stays the two containers (ADR 0004 point 3).
- **The workflow box's packages and routes** (P4S-35): as an agent box's, from the frozen workflow
  version's tool pins and the connections those tools bind (M09 section 9).
  **M10 reads exactly three values from it** (amended 2026-11-18, OpenAgenticFramework#340; the third
  amended 2026-11-19, oaf-kernel#185), for the broker and nothing else: the run's step limit (the run's
  `limits.max_steps`, else the definition's, else M07's default of 20), the definition's pinned models
  (M06 `pinned_models`: its model and its fallback list, as `(provider_id, model_name)` pairs), and the
  definition's `allowed_hosts`, each of which becomes a credential-free route `free.<host>` (ADR 0002
  rule 11; oaf-box#26): the broker opens `https://<host>` and injects nothing, under its address check
  with route kind `credential_free`. A host that is not a plain lowercase DNS name is `box.start_failed`
  at start, and no binding may use the `free.` prefix. M9 writes all three from the frozen definition;
  nothing the box sends sets them.
- **A system box's credential-free hosts** (amended 2026-11-20, OpenAgenticFramework#379). A system
  run has no agent definition, so no `allowed_hosts` reaches its box; M9 names the hosts a
  `kind="system"` box may fetch from in `BoxSpec.credential_free_hosts`, and **only M9 sets it** (the
  knowledge ingestion of a URL source is the first such run). Each entry is a plain lowercase DNS name,
  exactly the rule for `allowed_hosts` above (no scheme, port, path, user information, IP literal or
  trailing dot), and each becomes a credential-free route `free.<host>`: the broker opens
  `https://<host>` and injects nothing, under its address check with route kind `credential_free`, with
  the caps of section 3 *A system box's free routes*. A non-empty list on any other box kind, an entry
  that is not a plain lowercase DNS name, or the same host twice is `box.start_failed` at start, before
  anything is created. This supersedes the 2026-11-19 reading (oaf-kernel#185 point 2) for system runs
  only: an agent, engine or workflow box still reads its hosts from the engine spec's `allowed_hosts`,
  and its free routes keep the section 3 rules without these caps. The empty list (the default) adds no
  route.
- **A long-lived run's steps are per input** (amended 2026-11-26, oaf-runner#94). `max_steps` of a
  long-lived run is a limit **per input** (design 6.6; M15's assistant: 200 per input), not per run.
  `BoxSpec.input_seq` (strict, at least 1) is the `seq` of the run's **current input**, as M9 decides it
  (M09 section 2 *A long-lived run's current input*), and `model_calls_used` is then M9's count of the
  run's `run.llm_call.started` events stored **after** the event that started that input. `None`
  (the default) for a run that has no current input: a one-shot run, a long-lived run before its first
  input, and every box with no `engine_spec`; `model_calls_used` then keeps its run-wide meaning. Only
  M9 sets either field, and **nothing the box sends changes the broker's count except through M9**: a
  long-lived box that takes its next input while it runs gets a fresh count only when M9 calls
  `begin_input` (*Boxes* below). A spec with an `input_seq` and no `engine_spec` is `box.start_failed`.
- **An engine box needs its count** (amended 2026-11-18, oaf-kernel#179): a spec with an `engine_spec`
  and no `model_calls_used` is refused `box.start_failed` before anything is created. Without M9's count
  the broker would start a restarted run's steps at zero.
- **Workflow box = two containers** from the one workflow image sharing a scratch volume: the executor
  container gets the run token and broker token; the code container gets neither and, on Docker,
  `--network none`; both non-root with different UIDs, `no_new_privs`, no capabilities, read-only root,
  default seccomp; separate cgroup limits including a PID limit where the backend has one; torn down
  together (ADR 0004 points 2–3, 5; Consequences).
- **Extension packages** are fetched from M18 by identity digest, mounted read-only, with a trust root
  the runner supplies read-only (ADR 0002 rule 5; ADR 0018). Environments may be cached by identity.
- The box's provider base-URL and API-key settings are set from its routes and broker token (ADR 0019
  Consequences; ADR 0001 rule 7).
- **Workspace (slice 2)** (amended 2026-11-11, S10-3): when `Limits.workspace_mb` is set, the box gets
  one tmpfs at `/w` of that size, owned by the box user, with `exec` allowed (git hooks are turned off by
  the engine instead, `core.hooksPath=/dev/null`), and `HOME=/w/home`. The root stays read-only. On
  Docker the tmpfs is charged to the box's memory, so a clone larger than the workspace fails the
  checkout (`git.checkout_failed`, M07) rather than the host.
- **Workspace:** a scratch disk that exists for the run's life; files a run keeps are saved as
  artifacts through M18 with the run token (6.10). A long-lived run idle beyond `idle_pause_s` is
  paused by M9 (snapshot to M18, box destroyed) and resumed in a fresh box (6.6, 6.10).
  **The snapshot** (amended 2026-11-18, oaf-kernel#175): M9 calls `snapshot_workspace(box_id, fencing)`
  with the claim's run credential, records the answer, then calls `stop_box`. M10 archives the workspace
  and stores it under the same credential as a file owned by the run, so the file expires with the
  run's retention: `M18.create_run_file` with the archive's exact size, then a `PUT` of the upload link
  it answers (amended 2026-11-18, oaf-kernel#181; M18 section 2 *Internal operations*). **The restore**: `start_box` with `BoxSpec.workspace_snapshot` reads the file from M18
  **every time**, under the new claim's run credential, never from a copy of its own (oaf-kernel#178
  review round 1): `M18.get_file` must answer a `stored` file owned by this run, in this tenant, not past
  its `expires_at`; then `issue_download_link` and a `GET` of that link from the runner's own process
  (never from a box, never through the broker), the bytes checked against `digest`, restored as the
  workspace before the engine starts. Any failure (another tenant's or run's file, deleted, expired, a
  digest mismatch) is `box.start_failed` and leaves no network, container or token. A restarted runner
  restores the same way.
- **Remote runners** get only brokered and minted credentials, never injected ones; caches (images,
  repository mirrors) are allowed on a runner, credentials are not (6.10; ADR 0017 point 12).

### The box sweeper and lost boxes (installation maintenance; fix I9)

- A box is destroyed when its run ends, always (6.10): normally by `stop_box` under the claim's run
  credential, before it is revoked (M09 *Run end*).
- **Teardown without a run credential** — a crashed worker, a stale claim, a suspended or deleted tenant
  — is installation maintenance (ruling R6), run by `oaf-runner`'s sweeper under M10's maintenance role
  (the login `oaf_runner_maintenance`, amended 2026-11-16, oaf-api#406 and oaf-runner#56)
  with **no credential**, through M10's own definers keyed on `boxes` rows:
  `m10_runner.claim_box_sweep(max int)` leases up to `max` rows whose claim is no longer current
  (`oaf.claim_is_current(run_id, fencing)` false), whose tenant is suspended or deleted, or that are
  marked `stopping`, and returns only `(box_id, backend_ref, reason)` — no tenant data;
  `m10_runner.complete_box_sweep(box_id)` marks the row `gone` once the backend object is destroyed. The
  broker refuses the box's token meanwhile, because M01 refuses a token of an ended run or of a
  suspended or deleted tenant.
- The sweeper also removes any backend object with no `boxes` row (ADR 0013 Consequences). A worker that
  loses its lease stops its box.
- **Tenant suspension and deletion** reach M10 as installation maintenance too:
  `m10_runner.on_tenant_lifecycle(event_id)`, keyed on M2's outbox row (tenant id from that row), marks
  the tenant's boxes `stopping`; the sweeper destroys them.
- A box that exits or crashes is reported with `M09.report_box_state(…, "exited" | "lost", reason)`;
  M9 decides resume or fail.

### Health (no tenant)

```python
class RunnerHealth(Protocol):
    async def runner_check(self) -> RunnerCheck:
        """Start a test box and report that isolation works, or exactly what is missing (first-run step 6)."""
        # Kinds: none. Callers: oaf-api (M17).
    async def capacity(self) -> RunnerCapacity:
        """Boxes running, capacity and failing boxes, and the number of installation-wide egress
        allowlist entries (R30), as counts with no tenant data (platform health)."""
        # Kinds: none. Callers: oaf-api (M13).
```

`runner_check` proves, from inside the test box, that the platform database, the internal listener,
the host and another box are unreachable and that the broker is the only route (ADR 0019 clause 3).

### The address check (rulings R8, R18)

One component, used by **both** the egress proxy and the broker, for every outbound connection to an
address a tenant supplied or a builder allowed:

1. Resolve the host name once; refuse if **any** resolved address is private (RFC 1918, RFC 4193),
   loopback, link-local (incl. `169.254.169.254` and every cloud-metadata address), unspecified,
   multicast, carrier-grade NAT, or platform-internal (the installation's own networks: the database,
   the internal listener, the per-run networks, the broker's and proxy's own addresses — read from the
   install configuration), unless an `egress_allowlist` entry admits that address and port **for this
   tenant and this route kind** (ruling R30: an entry for tenant A never admits tenant B, and an entry for
   provider routes never admits a builder's `credential_free` host or a watcher). **An address that embeds
   an IPv4 address is checked as that IPv4 address** (minor m-3): IPv4-mapped (`::ffff:0:0/96`), NAT64
   (`64:ff9b::/96`, `64:ff9b:1::/48`), 6to4 (`2002::/16`) and Teredo (`2001::/32`); deprecated site-local
   (`fec0::/10`) and unique-local (`fc00::/7`) are refused.
2. **Connect only to the address it checked** (the socket is opened to the IP, with the original host
   kept for TLS SNI and certificate checks), so a second DNS answer cannot rebind it.
3. Redirects: the **broker never follows one**, except on a system box's free routes (section 3 *A system box's free routes*), which follow at most 5 and run steps 1–2 on
   each hop (the response goes back to the box, and any next request must itself be to a bound route,
   checked again); `proxy_fetch` follows at most 5, running steps 1–2
   on each hop. **On a hop to another origin it drops `Authorization`, cookies and every injected secret
   header**, and it never follows a 307 or 308 that would resend a body to another origin (that response
   goes back to the caller); 301, 302 and 303 continue as a `GET` with no body (minor m-4). Mode
   `oauth_exchange` follows no redirect at all.
4. A refusal is logged with the route or request kind and the refused range, never with a body.

### Platform-side fetches (rulings R8, R18)

```python
class EgressFetch(Protocol):
    async def proxy_fetch(self, ctx: TenantContext, request: OutboundRequest) -> OutboundResponse:
        """A platform-side request (GET, HEAD, POST, PUT, PATCH, DELETE; body and response size- and
        time-capped) through the egress proxy, with the address check above on the first hop and every
        redirect. Refusals and unreachable targets give the caller one generic `egress.unreachable`, so
        the call is no oracle for internal reachability."""
        # Kinds: job (watcher polls, OAuth refresh, outbound webhook deliveries), session and api_key
        # (M04's provider key tests and model listings from phase 1; MCP registration and refresh,
        # connection tests); **none, in mode `oauth_exchange` only** (fix round 2, ruling R28: M05's OAuth
        # code exchange, an installation-scoped fetch bound to the consumed `oauth_flows` row — flow id and
        # its recorded token endpoint —, POST only, no redirect, from oaf-api's service identity only,
        # audited with the flow id; the binding is the caller's — M10 cannot read M5's flow row (R24), so it
        # records the flow id for audit only; only `tenants: all` allowlist entries with route kind `oauth`
        # apply, since the mode has no tenant; minor m-F); run (phase 4, route kind chat_delivery only:
        # M13's chat delivery of a pending action, under the run that owns the action; amended
        # 2026-11-19, oaf-kernel#231). Callers: oaf-api (M04 from phase 1, methods incl. POST; M05 from
        # phase 3; M13 from phase 4; never M06 — URL knowledge is fetched in a box through the broker),
        # oaf-triggers (M11), M12's delivery worker in oaf-api (phase 5, job, POST).
```

**Every** platform-side outbound call to a tenant-supplied or builder-allowed address goes through
`proxy_fetch` (ruling R18): provider key tests and model listings (M04, **from phase 1**), watcher polls
(M11), MCP registration and refresh, connection tests, OAuth code exchange and refresh, OpenAPI
documents named by URL (M05), outbound webhooks (M12), chat deliveries of a pending action to a
tenant's Mattermost server (M13, phase 4). No other process opens such a socket.

### `proxy_fetch` in phase 1: the request, the response and the limits (ruled 2026-11-02)

The models above were named and not defined (oaf-runner#1). Every answer in this subsection is
**ruled 2026-11-02** and covers phase 1 only: M04's key tests and model listings, from `oaf-api`, under
`session` or `api_key`. Later phases widen it **additively** (ADR 0020 point 7): a new `route_kind`
value, a new caller, a new credential kind. Where the spec did not decide, the most restrictive option
was taken. The types live in `oaf_kernel.contracts.m10_runner` (Phase 2 Task 0c extends that module).

```python
FetchMethod = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]
FetchRouteKind = Literal["key_test", "watcher", "oauth", "chat_delivery"]   # phase 1 key_test; phase 2 watcher (amended 2026-11-16, oaf-runner#4); phase 3 oauth (amended 2026-11-19, oaf-kernel#187); phase 4 chat_delivery (amended 2026-11-19, oaf-kernel#231); later: "mcp", "webhook_delivery"
RouteKind = Literal["provider", "connection", "credential_free", "mail",
                    "key_test", "watcher", "mcp", "oauth", "webhook_delivery",
                    "chat_delivery"]   # section 1, for allowlist entries; "mail" is a broker route
                                       # only (amended 2026-11-20, OpenAgenticFramework#382)

class OutboundRequest(BaseModel):              # extra fields refused (422 request.validation)
    method: FetchMethod
    url: str                                   # absolute http:// or https:// URL, at most 2,048 characters
    route_kind: FetchRouteKind
    headers: dict[str, str] = {}               # plain headers; never a credential
    injected_headers: dict[str, SecretStr] = {}  # the caller's secret headers, e.g. Authorization, x-api-key
    body: Base64Bytes | None = None            # base64 on the wire; POST, PUT and PATCH only

class OutboundResponse(BaseModel):
    status: int                                # the upstream's status, 100-599, whatever it is
    headers: dict[str, str]                    # allow-listed response headers only, names lower-case
    body: Base64Bytes                          # empty for HEAD and for a body-less answer
```

**Request rules** (each refused at validation, 422 `request.validation`, before any lookup or socket):

1. **URL:** printable ASCII with no space, control character or backslash (an IDNA host in its
   A-label form), so two parsers cannot disagree about the host; scheme `http` or `https` only; a host
   is required; **no user information** (`user:pass@`) and **no fragment**. The same rule applies to
   every redirect's resolved `Location`. The address check applies to the **resolved** address, so the host's spelling
   (an IP literal in any notation, an IDNA name, a trailing dot) changes nothing about what is refused.
   A URL that is valid but names a refused address is **not** a validation error: it answers
   `egress.unreachable`, like any other refusal.
2. **Credentials are marked by field, not by name.** Every header that carries a secret goes in
   `injected_headers`; `headers` carries only what may cross to any origin. `Authorization`, `Cookie`
   and `Proxy-Authorization` are refused in `headers` and accepted only in `injected_headers`,
   and so is any name containing `auth`, `key`, `token`, `secret`, `password`, `session` or `cookie`
   (case-insensitively: `x-api-key`, `api-key`, `x-goog-api-key`), so a credential put in the wrong
   field is refused rather than sent across origins. A name
   present in both fields is refused. Names compare case-insensitively, and a name repeated within one
   field (differing only in case) is refused.
3. **Headers the proxy owns are refused in both fields:** `Host`, `Content-Length`,
   `Transfer-Encoding`, `Connection`, `Keep-Alive`, `Upgrade`, `TE`, `Trailer`, `Expect`,
   `Accept-Encoding`, and every
   `Proxy-*` other than `Proxy-Authorization` (which is accepted only as injected and dropped as below).
4. **Header syntax:** a name is an RFC 9110 token of at most 64 characters; a value is visible ASCII,
   space and tab only (so no CR, LF or NUL) and at most 8,192 bytes; at most 32 headers across both fields and at most 16,384 bytes of
   names and values together.
5. **Body:** only on `POST`, `PUT` and `PATCH`; at most **262,144 bytes** after base64 decoding.

**Fetch rules** (the address check of section 2, steps 1-4, on the first hop and on every redirect):

6. **Redirects:** at most **5** followed. A redirect **to another origin** — scheme, lower-case host
   and effective port, so `https` to `http` on the same host is another origin — drops
   `injected_headers` entirely before the next hop, and a 307 or 308 to another origin is **not**
   followed: that 3xx response is returned to the caller as the `OutboundResponse`. On any hop, 301,
   302 and 303 continue with no body, as `GET` (as `HEAD` when the request was `HEAD`); 307 and 308
   to the same origin keep method and body. A 307 or 308 to another origin is returned **without
   resolving** its `Location`, so whether that name is refused is never observable. Once dropped, injected headers stay dropped for every later
   hop, including a hop back to the first origin. A `Location` that is not an absolute or relative
   `http`/`https` URL, a sixth redirect, or a redirect to a refused address answers `egress.unreachable`.
7. **Nothing else follows the request:** the proxy keeps no cookie jar (a `Set-Cookie` is never sent
   on a later hop), ignores every environment proxy setting (`HTTP_PROXY` and the like: a proxy would
   undo the connect-to-the-checked-address rule), and always verifies TLS certificates against the
   host name in the URL, with no per-request switch.
8. **Time:** each hop's connect, TLS handshake included, within **5 s**; the whole fetch, every hop
   and the response body included, within **20 s**, or within the time left on the call's
   `OAF-Deadline` if that is less. Running out answers `egress.unreachable`.
9. **Response size:** at most **4,194,304 bytes** of body, counted **after** content decoding; the
   proxy stops reading at the cap and answers `egress.unreachable`. The proxy sends
   `Accept-Encoding: identity`. A response with **one** `gzip` or `deflate` coding is decoded with
   each decompression call's output bounded by what is left of the cap, so no single read can expand
   past it; a response with any other coding, or with more than one, answers `egress.unreachable`.
   Response headers above 16,384 bytes answer the same.
10. **Route kind and caller:** the callee admits a `route_kind` only from its owning caller — in phase 1
    `key_test` from service `api`, which is the only caller; from phase 2 also `watcher` from service
    `triggers` under `job` only (amended 2026-11-16, oaf-runner#4); from phase 3 also `oauth`, M05's
    token refresh, from service `api` under `job` only, one POST that follows no redirect (amended
    2026-11-19, oaf-kernel#187); from phase 4 also `chat_delivery`, M13's chat delivery of a pending
    action, from service `api` under `run` only (amended 2026-11-19, oaf-kernel#231) — and checks allowlist entries for the
    request's route kind and the tenant derived from the forwarded credential (ruling R30). A caller
    cannot pick a route kind to reach another module's allowlist entries. `key_test` covers M04's key
    tests **and** its model listings.

    **`chat_delivery`** (amended 2026-11-19, oaf-kernel#231). Owner **M13**, service **`api`**,
    credential kind **`run`**. The forwarded credential is the run that owns the pending action being
    delivered: M13 forwards the credential `notify_pending_action` was called under, which M13 has
    already checked owns the action (M13 section 2), so R30 takes the allowlist tenant from that run and
    a tenant's private Mattermost server is reached only by that tenant's `chat_delivery` entries or a
    `tenants: all` one. "M13 only" is enforced **in process by `oaf-api`'s module boundary**, exactly as
    M04's `key_test` and M05's `oauth` are: M10 admits by service and credential kind, every one of
    those modules runs inside service `api`, and no other module of `oaf-api` calls `proxy_fetch` with
    a route kind it does not own. No marker or credential kind singles M13 out on the wire. The bot
    token travels in `injected_headers` (`authorization`), read per delivery through M13's own
    in-process M3 door (purpose `chat_adapter`), never in `headers`. The default methods and redirect
    rules apply: a redirect to another origin drops the token, and a 307 or 308 to another origin is
    returned, not followed.

**What the response carries:** the upstream's `status` (a provider's 401 or 404 is an answer, returned
as such, not an error); the response headers on the allow-list **`content-type`, `retry-after`**, and
**`location`** on a returned 3xx only, names lower-cased, repeated values joined with `, `; never
`set-cookie`, never any other header; and the body. **Not returned:** the final URL, the redirect count,
the address connected to, timings. The caller learns where the response came from only through what it
asked for.

**Errors:** a validation error names the field, the header name and the rule broken, **never a
value**, so a key pasted with a trailing newline does not reach the caller's log through a 422.
`egress.unreachable` (502) is the **only** error the operation itself raises, and it carries
**no `details`**: a refused address (first hop or redirect), a name that does not resolve, a refused
connection, a TLS failure, a timeout, a cap reached and a malformed redirect all answer the same code,
status and message, so the call is no oracle for internal reachability (ruling R18; Phase 1 plan Ruling
4). The log line of a refusal holds the route kind and the refused range only (section 2 step 4), never
the URL's path or query, a header, or a body. Response timing is **not** equalised in phase 1. The
adapter's own codes (`auth.*`, `request.validation`, `request.too_large`, `platform.deadline_exceeded`,
`platform.unavailable`) are the kernel's and are not declared. M04 maps `egress.unreachable` to
`provider.unreachable` (Phase 1 plan Task 24).

**`mode`** is **not** a request field. Phase 1 has one mode, the default, and an `OutboundRequest`
carrying a `mode` is refused as an extra field. M05's `oauth_exchange` (ruling R28, phase 3) takes **no**
credential, so under ADR 0020 point 2 it cannot share an operation with a mode that requires one (the
reason M13 split `send_untenanted_email` from `send_email`, 2026-11-02): it is its own operation,
`RunnerInternalV1.oauth_exchange`, declared with no credential kind (amended 2026-11-19, oaf-kernel#185;
see *Amendments (2026-11-19, oaf-kernel#185)*).

**The internal-operation declaration** (`oaf_kernel.contracts.m10_runner`), mounted by `oaf-runner`
and called by `oaf-api` from the same declaration:

```python
class EgressFetch(Protocol):                   # in-process shape, as above
    async def proxy_fetch(self, ctx: TenantContext, request: OutboundRequest) -> OutboundResponse: ...

@contract(module="m10", major=1)               # /internal/m10/v1/proxy_fetch
class RunnerInternalV1(Protocol):
    @operation(
        callers=frozenset({"api", "triggers"}),  # the bare service name (ADR 0020 point 3, ruled 2026-10-31); triggers from phase 2
        kinds=frozenset({"session", "api_key", "job", "run"}),  # job: triggers' watcher polls, api's token refresh; run: M13's chat_delivery (rule 10)
        mutating=False,                        # no idempotency key: see below
        errors=("egress.unreachable",),
        max_body_bytes=524_288,                # 256 KiB of body as base64, plus headers and JSON
        returns_secret=True,                   # the request carries injected secrets
    )
    async def proxy_fetch(self, request: OutboundRequest) -> OutboundResponse: ...
```

| Operation | Callers (service identities) | Credential kinds | Idempotency key | Errors |
|---|---|---|---|---|
| `proxy_fetch` (phase 1) | `api` (M04: key tests and model listings) | `session`, `api_key` | no | `egress.unreachable` |
| `proxy_fetch` (phase 2, route kind `watcher`; amended 2026-11-16, oaf-runner#4) | `triggers` (M11: watcher polls) | `job` | no | `egress.unreachable` |
| `proxy_fetch` (phase 3, route kind `oauth`: the token refresh; amended 2026-11-19, oaf-kernel#187) | `api` (M05: the refresh job worker) | `job` | no | `egress.unreachable` |
| `proxy_fetch` (phase 4, route kind `chat_delivery`: a pending action sent to a chat channel; amended 2026-11-19, oaf-kernel#231) | `api` (M13 only, enforced in process by `oaf-api`'s module boundary) | `run` (the run that owns the pending action; R30's tenant) | no | `egress.unreachable` |
| `snapshot_workspace` (phase 3; amended 2026-11-18, oaf-kernel#175) | `orchestrator` (M9: pausing a long-lived run) | `run` | required (mutating), **not deduplicated** | `box.not_found`, `box.stale_fencing`, `box.snapshot_failed` |
| `begin_input` (phase 3; amended 2026-11-26, oaf-runner#94) | `orchestrator` (M9: a long-lived run's box started its next input) | `run` | required (mutating), **not deduplicated**: a repeat changes nothing by its own rule (the larger-of rule) | `box.not_found`, `box.stale_fencing` |

- **`snapshot_workspace` is not deduplicated** (amended 2026-11-18, oaf-kernel#175), like `stop_box`:
  `oaf-runner` keeps no idempotency tables, and a repeated call only stores a second snapshot of the same
  box. M9 records the file id of the answer it got; any other is a file of the run that nothing names and
  that expires with the run. Request `SnapshotWorkspaceRequest`, response `WorkspaceSnapshot`, the default
  body cap, no secret either way.

- **`returns_secret=True`** because the **request** carries `injected_headers` (the precedent is
  `M03.seal_installation_value`): without it the adapter would mask the `SecretStr` and send
  `**********` upstream. It also means the request and response are never logged and never stored.
- **Not mutating:** an operation that carries a secret is never deduplicated (ADR 0020 amendment 7), so
  an idempotency key would buy nothing. A repeated call repeats the outbound request; M04's key tests
  and listings are safe to repeat, and the caller does not retry them automatically. Phase 5's webhook
  deliveries, which are not safe to repeat, decide their own rule when they are added.
- **Not declared in the kernel:** `getEgressAllowlist` and `updateEgressAllowlist` reach `oaf-runner`
  through the gateway's forward (Phase 1 plan Task 13, Ruling N2), not through a contract operation.
  Their entry type is, because `oaf-runner` validates it:

```python
class EgressAllowlistEntry(BaseModel):         # extra fields refused
    target: str                                # a host name (exact, no wildcard), an IP address, or a CIDR range
    port: int                                  # 1-65535; one port per entry
    tenants: list[str] | Literal["all"]        # ten_… ids, at least one; or "all" (ruling R30)
    route_kinds: list[RouteKind]               # at least one, no repeats
    reason: str                                # 1-200 characters

class EgressAllowlist(BaseModel):
    entries: list[EgressAllowlistEntry]
```

**What an entry can lift, at fetch time.** An entry lifts **only** the refusal of a private address
(RFC 1918, `fc00::/7`, carrier-grade NAT `100.64.0.0/10`). Every other refusal of section 2 step 1 is
applied **before** the allowlist is consulted and no entry lifts it: loopback, link-local,
unspecified, multicast, `fec0::/10`, the platform-internal networks, and the cloud-metadata addresses,
which are listed explicitly because not all of them are link-local (at least `169.254.169.254`,
`100.100.100.200` and `fd00:ec2::254`). This holds for every address a host-name entry's name
resolves to, on every fetch: a tenant who controls that name's DNS reaches nothing an IP entry could
not. An address that embeds IPv4 is checked, and matched against entries, as that IPv4 address.

**What an entry can be, at write time.** An IP or range target must lie wholly inside one private
range above, must not **overlap** a cloud-metadata address or a platform-internal network, and is
written in its own form: an IPv6 form that embeds IPv4 (mapped, NAT64, 6to4, Teredo) is refused, so
the IPv4 form is the only spelling. A host-name target is lower-case, in A-label form, with no
trailing dot and no wildcard, and matches the URL host compared the same way (lower-cased, trailing
dot removed). Anything else is `egress.allowlist_entry_invalid`, as is a malformed host, range or
port. An entry admits its target on that port, for those tenants and route kinds, and nothing else.

**Messages** (section 5, confirmed 2026-11-02 and added to the kernel catalogue with these types):

| Code | HTTP | en | es |
|---|---|---|---|
| `egress.unreachable` | 502 | The outside address could not be reached or is not allowed. | No se pudo contactar la dirección externa o no está permitida. |
| `egress.allowlist_entry_invalid` | 400 | This allowlist entry is not a valid host, address range or port. | Esta entrada de la lista permitida no es un host, rango de direcciones o puerto válido. |

### Egress allowlist (operator)

`getEgressAllowlist` / `updateEgressAllowlist` (section 3) let the operator admit specific on-premises
targets the address check would refuse, **each for named tenants (or `all`) and named route kinds**
(ruling R30); every change is audited in the installation stream (`M13.record_installation_audit`,
ruling R5). Every entry is operator-made; an **installation-wide** entry (`tenants: all`) is counted in
`capacity().installation_wide_egress_entries`, and M13's platform-health screen states it as a standing
note ("these addresses are reachable from every workspace"). `updateEgressAllowlist` names tenants in its
body, so it is on the `check_openapi` allowlist (ruling R9, `contracts/README.md`).

**The definers** (RA1, RA2; ruled 2026-11-03 (security check); owner `oaf_egress_writer`, section 1; plpgsql, `SET search_path = pg_catalog`, `EXECUTE` revoked from `PUBLIC`, pinned by full signature):

| Definer | Executable by | Does |
|---|---|---|
| `m10_runner.replace_egress_allowlist(p_entries jsonb) RETURNS void` (A143) | `oaf_worker` only | **Caller check first, in the body:** refuses 42501 unless `session_user = 'oaf_worker'` and `oaf.current_credential_is_operator()`, a live operator `session` in the scoped transaction `oaf-runner` opens under the credential the api forwards (ADR 0020); a `job`, `run`, `api_key` or non-operator `session` credential, or none, is refused. The second-factor recency is the api's `require_operator(recent_second_factor=True)`, run before the forward. Then `pg_advisory_xact_lock(4, 0)`, so concurrent replacements serialise. Then it validates **every** entry before writing any, raising 22023 (`oaf-runner` answers `egress.allowlist_entry_invalid`) on: a value that is not an array of objects with exactly the keys `target`, `port`, `tenants`, `route_kinds`, `reason`; a port outside 1–65535; `tenants` neither `"all"` nor a non-empty array of distinct tenant uuids; `route_kinds` empty, repeated or outside the eight kinds of section 1; `reason` outside 1–200 characters; an IP or range target not wholly inside one private range of *What an entry can be* (RFC 1918, `fc00::/7`, `100.64.0.0/10`) or written in an IPv4-embedding IPv6 form; **an IP or range target overlapping a cloud-metadata address (at least `169.254.169.254`, `100.100.100.200`, `fd00:ec2::254`) or any row of `m10_runner.egress_platform_networks`**; a host-name target that is not lower-case A-label form without a trailing dot or a wildcard. Only then does it `DELETE` every row and insert the entries in order, with `position` from the array index, `all_tenants` from `"all"`, `created_by` from `oaf.current_subject()` and `created_at` from `now()`, never from the JSON. `oaf-runner` checks the same rules first for its error message; the definer is the wall, so a worker that skips them still writes nothing the address check would refuse |
| `m10_runner.egress_allowlist_entries() RETURNS TABLE(position int, target text, port int, tenants uuid[], route_kinds text[], reason text)` (A144) | `oaf_worker` only | `STABLE`; the same caller check as A143; the whole list in `position` order, for `getEgressAllowlist` and the `updateEgressAllowlist` response. The only read of `reason`, which `oaf_worker` cannot select |

### Remote runners (administration) — phase 6, out of the factory path

Remote runners are out of the factory path: oaf-kernel#21 drops `FakeRemoteBackend`, the `RemoteRunners`
Protocol and its models, and the `runner.*` and `runner_group.*` codes. `RunnerBackend` stays as the seam.
The types below return with phase 6 (oaf-kernel#39's trimmed part). Ruled 2026-11-03 (run-ahead), oaf-kernel#21;
this supersedes the earlier plan to ship an in-memory fake remote backend in phase 2.

```python
class RemoteRunners(Protocol):
    async def create_registration_token(self, ctx: TenantContext, req: RegistrationTokenCreate) -> RegistrationTokenIssued:
        """A one-time, one-hour registration token, shown once (tenant scope; installation scope for the operator)."""
    async def list_runners(self, ctx: TenantContext, page: PageParams) -> Page[RunnerView]:
        """Runners visible to the caller: idle, busy or offline, labels, version, current run."""
    async def update_runner(self, ctx: TenantContext, runner_id: str, update: RunnerUpdate) -> RunnerView:
        """Set custom labels or group; automatic labels are never adopted from the runner."""
    async def remove_runner(self, ctx: TenantContext, runner_id: str) -> None:
        """Revoke a runner; its next call fails, its leases expire, its broker tokens die."""
    async def create_runner_group(self, ctx: TenantContext, req: RunnerGroupCreate) -> RunnerGroup:
        """A group limiting which agents and workflows (and, for installation groups, tenants) may use its runners."""
    async def update_runner_group(self, ctx: TenantContext, group_id: str, update: RunnerGroupUpdate) -> RunnerGroup:
        """Change a group's members or admissions."""
    async def delete_runner_group(self, ctx: TenantContext, group_id: str) -> None:
        """Delete an empty group."""
```

Kinds: session, api_key (tenant admin, tenant scope); session (installation operator, installation
scope, through `M01.authorize`).

### The runner gateway messages — phase 6

`oaf_kernel.contracts.m10_runner`: the wire models of `/runner/v1` (section 3; ADR 0017). They are the
whole vocabulary between a runner and the platform — `oaf-remote-runner` sends and receives these and
nothing else — and every field a runner sends is a **claim**, never an authority. Scope, tenant,
labels and a job's contents come from rows the platform already holds; what arrives on the wire only
decides which of them is answered. Frozen, `extra="forbid"`, `hide_input_in_errors=True`, as M10's
other models are.

- `RunnerRegistration(token: SecretStr, csr: bytes, reported_labels: list[str], version: str,
  install_method: Literal["archive","package","container"])` → `RunnerRegistered(runner_id: str,
  certificate: bytes, ca_certificate: bytes, not_after: datetime, labels: list[str],
  poll_interval_s: int, heartbeat_interval_s: int)`. `reported_labels` are the automatic labels the
  machine detected: recorded and compared, never adopted (ADR 0017 point 5), so `labels` in the answer
  is the server's list and a runner cannot label itself into another queue. `ca_certificate` comes from
  `M03.runner_ca_certificate`, so a runner pins the chain from its first call and never from a file it
  was shipped with.
- `RunnerRenewal(csr: bytes, version: str)` → `RunnerRenewed(certificate: bytes, ca_certificate: bytes,
  not_after: datetime)`.
- `RunnerPoll(free_capacity: int >= 0, version: str, reported_labels: list[str])` →
  `RunnerPollResult(assignment: RunnerAssignment | None, required_version: str, poll_after_s: int)`.
  A bare `RunnerAssignment | None` was the phase 0 sketch and it has nowhere to put the release floor,
  which the poll needs in the one case where there is no assignment: a runner below the floor is
  answered 426 with the version it must reach, and "no job" and "you are too old for any job" are not
  the same answer. `assignment` `None` with the runner at or above the floor is section 3's 204.
  `poll_after_s` lets the platform slow a runner down without a release.
- `RunnerAssignment(run_id: str, lease: Lease, spec: ResolvedBoxSpec, run_token: SecretStr,
  broker_token: SecretStr, required_version: str)`. `spec` is the one M9 resolved, with no secret in
  it. Both tokens are **already bound to this runner id** when the assignment is answered
  (`M01.bind_broker_token`, `M01.bind_run_credential`); an assignment whose binding did not complete is
  released rather than sent, so a token never exists unbound on a runner's machine.
- `Lease(run_id: str, fencing: int >= 1, generation: int >= 1, expires_at: datetime)` — ADR 0013's
  fencing generation, and the lease's own generation, which the heartbeat names.
- `RunnerHeartbeat(leases: list[Lease], free_capacity: int >= 0, version: str)` →
  `RunnerHeartbeatAck(stale: list[str], revoked: bool, required_version: str)`. `stale` is the run ids
  whose lease is no longer this runner's: it destroys those boxes at once (ADR 0017 point 9).
- `RunnerProblemReport(run_id: str, lease: Lease, code: RunnerProblemCode, message: str)` — what a
  runner sends when a box cannot be started or destroyed. It carries **the lease, not just the run id**:
  a report can arrive after the lease expired and the run was assigned to another runner, and a run id
  on its own would attribute the first machine's failure to the second machine's attempt. M10 checks the
  fencing and lease generation against the job row and **records but does not apply** a report whose
  generation is not current, exactly as ADR 0013 has every other late writer treated. A report that
  passes becomes `M09.report_box_state`, so a remote failure reaches the run's stream by the path a
  local one already takes and the run view does not need to know which machine ran the box.

**No message carries a tenant id**, in either direction. A tenant-scoped runner is already one tenant's,
and an installation-scoped runner learns only the run ids it is assigned — the same rule the operator's
runner list follows (section 3: status, never the tenant or its run).

### Backend contract (internal to M10, one suite for every backend)

```python
class RunnerBackend(Protocol):
    async def create_network(self, run_id: str) -> NetworkHandle: """Per-run network with no host address."""
    async def create_box(self, spec: ResolvedBoxSpec, network: NetworkHandle) -> BackendBox: """Start the container(s)."""
    async def destroy_box(self, box: BackendBox) -> None: """Destroy the container(s) and the network; idempotent."""
    async def list_boxes(self) -> list[BackendBox]: """Every box the backend holds, for the sweeper."""
    async def probe_isolation(self, box: BackendBox) -> list[RunnerProblem]: """Isolation checks from inside a box."""
```

Implementations: Docker (phase 2), an in-memory fake backend (`oaf_kernel.fakes.m10_runner`) that passes the same
suite, remote (phase 6; no fake remote backend before then, ruled 2026-11-03 (run-ahead), oaf-kernel#21), Kubernetes
(phase 6: pods, NetworkPolicy egress only to the broker, DNS denied or limited to a resolver that
answers only the broker's name, encrypted box → broker hop, one namespace or policy per run).

## 3. Public API and other surfaces

### Public API (`/v1`)

| Method | Path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|---|
| POST | `/v1/runner-registration-tokens` | `createRunnerRegistrationToken` | `{group_id?, labels[], ephemeral}` | 201 `{token, expires_at, install_commands}` (token shown once) | `runner_group.not_found`, `auth.forbidden` | session, api_key |
| GET | `/v1/runners` | `listRunners` | `limit`, `cursor` | `Page[RunnerView]` | `request.bad_cursor` | session, api_key |
| GET | `/v1/runners/{runner_id}` | `getRunner` | — | `RunnerView` | `runner.not_found` | session, api_key |
| PATCH | `/v1/runners/{runner_id}` | `updateRunner` | `{labels?, group_id?}` | `RunnerView` | `runner.not_found`, `runner.label_reserved` | session, api_key |
| DELETE | `/v1/runners/{runner_id}` | `removeRunner` | — | 204 | `runner.not_found` | session, api_key |
| POST | `/v1/runner-groups` | `createRunnerGroup` | `{name, agents[], workflows[]}` | 201 `RunnerGroup` | `runner_group.name_taken` | session, api_key |
| GET | `/v1/runner-groups` | `listRunnerGroups` | `limit`, `cursor` | `Page[RunnerGroup]` | — | session, api_key |
| PATCH | `/v1/runner-groups/{group_id}` | `updateRunnerGroup` | `{name?, agents?, workflows?}` | `RunnerGroup` | `runner_group.not_found` | session, api_key |
| DELETE | `/v1/runner-groups/{group_id}` | `deleteRunnerGroup` | — | 204 | `runner_group.not_found`, `runner_group.in_use` | session, api_key |
| POST | `/v1/operator/runner-registration-tokens` | `createInstallationRunnerRegistrationToken` | as tenant | as tenant | as tenant | session (operator) |
| GET | `/v1/operator/runners` | `listInstallationRunners` | `limit`, `cursor` | `Page[RunnerView]` (status `busy` / `idle` / `offline`, **never the tenant's run id or tenant**) | — | session (operator) |
| PATCH | `/v1/operator/runners/{runner_id}` | `updateInstallationRunner` | `{labels?, group_id?}` | `RunnerView` | `runner.not_found` | session (operator) |
| DELETE | `/v1/operator/runners/{runner_id}` | `removeInstallationRunner` | — | 204 | `runner.not_found` | session (operator) |
| POST | `/v1/operator/runner-groups` | `createInstallationRunnerGroup` | `{name, admitted_tenants[], agents[], workflows[]}` | 201 | — | session (operator) |
| PATCH / DELETE | `/v1/operator/runner-groups/{group_id}` | `updateInstallationRunnerGroup` / `deleteInstallationRunnerGroup` | as tenant | as tenant | as tenant | session (operator) |
| GET | `/v1/operator/egress-allowlist` | `getEgressAllowlist` | — | `{entries:[{target, port, tenants, route_kinds, reason}]}` | — | session (operator) |
| PUT | `/v1/operator/egress-allowlist` | `updateEgressAllowlist` (allow-listed, R9, R30: `tenants[]` names tenants) | `{entries:[{target, port, tenants: [ten_…] \| "all", route_kinds[], reason}]}` | as GET | `egress.allowlist_entry_invalid` | session (operator) |

`admitted_tenants` names tenants **in a body field of an installation-scope operation**:
`createInstallationRunnerGroup` and `updateInstallationRunnerGroup` are on the explicit `check_openapi`
allowlist (ruling R9, `contracts/README.md`).

### The box agent (amended 2026-11-03, P2-AG43)

Every box runs one in-box program, the **box agent**: it loads the run token and fencing from
`/run/oaf/` (P2-G4), sends the run's events in order and in batches with back-off while the API is
unreachable, reads the run's input, uploads artifacts through M18, and stops at once on
`run_operation.stale_fencing` or an expired run token. **Owned by M10**, code in the `oaf-box`
repository beside M9's step executor (phase 4), which it hosts. It reaches the platform only through the
public API by the broker container's API relay, with the run token, and outside services only through
the broker with the broker token. It calls only box-facing public operations (`getRun`,
`listRunEvents`, `appendRunEvents`, `listRunInputs`, `beginOperation`, `completeOperation`,
`getOperation`, `createPendingAction`, `getPendingAction`, `startRun` for pinned children, `createFile`
and `uploadFileContent`).

### The broker (per-run network; not under `/v1`)

ADR 0019 Decision 1–7. The box reaches it at a fixed address on its own network, plain HTTP on one
machine; mutual TLS or an encrypting CNI where the hop leaves a machine.

- **The API relay** (amended 2026-11-03, P2-G4): the broker container serves a second listener on
  `:8081`, on the run's network only. It forwards **only** `/v1/…` requests to the public API address
  (the gateway), adds **no** credential, refuses a request carrying the broker token (in any header, any
  case), and applies the same request-form rules as `/c/` (no CONNECT, no absolute-form, no `..` or
  encoded traversal; 403 `broker.request_form_refused`). Its one upstream is the configured public API
  address, **never derived from the request** (`Host`, path or any header), and it **never follows a
  redirect**: a `Location` goes back to the box, whose next request meets the same rules. It **strips** every
  header only a platform service may set: `OAF-On-Behalf-Of`, `OAF-Service-Token`, the forward-channel
  runner-id header M12 C50 sets only for a verified `oaf-runner`, and any other `OAF-*` header. So the
  gateway sees relay traffic as an ordinary public client carrying the box's own run token. The box sets its API base URL to the relay
  (`OAF_API_URL`). The relay gives a box the platform's public API without a route to any platform
  network: the per-run network still holds only the box and the broker.

- **Routes:** `/c/<route>/…` → one upstream base URL and one injection rule (header from a vault
  secret; `sign (SigV4)` for Bedrock, ADR 0001 rule 8; `credential_free`, proposed by ADR 0002 rule 11
  and used for builder-allowed hosts, which become routes, not network holes). Streaming passes chunk
  by chunk. **Provider routes** come from `M04.get_provider_route` (route and provider id only); the key
  is fetched per request with `M03.credential_for_broker_provider(run_id, provider_id)`, which refuses a
  provider outside the run's scope (ruling R22). **Connection routes** come from `M05.route_specs`.
- **Every upstream passes the address check** (section 2; ruling R18) on every connection the broker
  opens — provider, connection and `credential_free` routes alike, since a connection kind's base URL,
  a tenant's own provider endpoint and a builder's allowed host are all tenant-influenced. The broker
  never follows a redirect, except on a system box's free routes (the next bullet), where it checks
  every hop the same way. So an allowed host of `postgres`, `10.0.0.5`, `169.254.169.254` or the
  internal listener is refused (`broker.upstream_refused`), and the broker is never the route to the
  platform's network that `test_box_cannot_reach_platform_database` says does not exist.
- **A system box's free routes** (amended 2026-11-20, OpenAgenticFramework#379). A route built from
  `BoxSpec.credential_free_hosts` (section 2 *A system box's credential-free hosts*) holds these caps,
  and no other route does:
  - **`GET` only.** Any other method is refused 403 `broker.path_refused` before anything is sent.
  - **Response size: at most 25 MiB** (26,214,400 bytes), counted as the body bytes received from the
    upstream with any `content-encoding` left as it is. A larger declared `content-length` is refused
    before the body is read; otherwise the broker holds the body until it ends and, past the cap, stops
    reading, closes the upstream connection and answers 502 `broker.response_too_large`. The box never
    receives part of an oversize body.
  - **Time: 30 s** for the whole exchange, from the first connection to the last body byte, every
    redirect included. Past it the broker closes the upstream connection and answers 504
    `broker.upstream_timeout`, with no part of the body.
  - **Redirects: at most 5 followed**, by the broker, for a `301`, `302`, `303`, `307` or `308`. Each hop
    stays a `GET` with the same stripped headers and no injected credential. Its `Location`, resolved
    against the URL of the hop that returned it, must be `https` on the default port, with a host that is
    **in the box's `credential_free_hosts`** (compared lowercase), and must pass the address check under
    route kind `credential_free` on the resolved address, exactly as the first hop does. A `Location`
    that fails any of these, one that does not parse or is missing, and a sixth redirect are each
    answered 502 `broker.redirect_refused`, and the refused hop is never contacted. A refusal logs the
    code and the hop count, never the URL.
  - The response the box gets is the final hop's, with the section 3 header allowlist; a refused first
    hop is `broker.upstream_refused` as on any route, and a `free.<host>` route whose host is not in the
  list is not bound: 403 `broker.destination_not_bound`. These caps are the broker's own: a box cannot
    raise them, and an installation sets no other value.
- **Broker token** (issued by M1, kind `broker`, ruling R1): accepted only here; looked up by hash through
  `M01.resolve_broker_token` (cached ≤ 60 s); dies at run end and with its claim (a new claim revokes the
  previous one's tokens); when the run credential hash it resolves to is dead, every route answers
  `broker.run_ended` and the cache entry is dropped; bound to
  the box's source address (and on a remote runner to the runner's mutual-TLS identity); **refused
  until its binding is recorded** (fail closed).
- **Refusal order** (ruled 2026-11-03 (run-ahead), review round 1): token (401: missing, forged, unbound or revoked) -> run ended (401) -> source (403) -> request form (403) -> destination binding (403) -> path and method (403) -> on a connection route only, a connection this run has already marked needs attention (409; amended 2026-11-20, oaf-runner#5) -> on a `mail` route only, the mailbox against the route's list (403 `broker.path_refused`), then the request's values and, on a send, its body (403 `broker.mail_request_invalid`), then the size caps (413 `broker.mail_cap_exceeded`) (amended 2026-11-20, OpenAgenticFramework#382) -> on `git-receive-pack` only, the push ref check (403; amended 2026-11-11, S10-3) -> on an `mcp` route only, the method set and the `tools/call` tool name (403; amended 2026-11-19, oaf-runner#86) -> on a provider route, max spend, then the model limits: the pinned model, then the step (403; amended 2026-11-18, OpenAgenticFramework#340). A token with **no recorded binding** answers `broker.token_invalid` (401), the same as a forged one, so a fresh token is indistinguishable from a forged one and the source check never confirms a token.
- **Refusals with its own status and an `oaf-broker:` message**, each made **before a body is read or any
  upstream is contacted** (ruled 2026-11-03 (run-ahead), oaf-kernel#21): missing or forged token 401 `broker.token_invalid`; run
  ended 401 `broker.run_ended`; unbound destination 403 `broker.destination_not_bound`; refused upstream
  address 403 `broker.upstream_refused`; a request from another source 403 `broker.source_mismatch`; a token with **no recorded
  binding** answers 401 `broker.token_invalid` (fail closed; ruled 2026-11-03 (run-ahead), review round 1); CONNECT, absolute-form, anything outside
  `/c/`, `..` and percent-encoded traversal 403 `broker.request_form_refused`; a method or path outside the
  route 403 `broker.path_refused`; max spend reached 403 `broker.max_spend_reached` (ADR 0001 rule 7).
  The two model limits below need the model the request names, so, like the push ref check and the
  MCP method check (*MCP routes* below), they may read the request first; they still inject no key
  and forward nothing. A **mail send**'s body check (*Mail routes* below, amended 2026-11-20,
  OpenAgenticFramework#382) is the third such exception, and the only one that reads a body it then
  re-encodes rather than forwards.
  **One refusal on an HTTP route is the exception to "before any upstream is contacted", and it is
  the only one there** (amended 2026-11-20, oaf-runner#5): `broker.connection_needs_attention` 409 has two origins — the
  refusal-order step above, which refuses a connection this run has already marked before anything
  is forwarded, and the **401 rule** of *A 401 on a connection route* below, which can only be
  reached **after an upstream answer**, because what it answers is what the upstream said. It
  carries no upstream body and no upstream header.
  On a `mail` route the fetched-message cap is the other one (OpenAgenticFramework#382 review round
  1): the size is the mail server's answer, so a fetch's 413 `broker.mail_cap_exceeded` is decided
  after the upstream has answered, and before any byte of the message reaches the box (*Mail routes*
  below).
- **Model limits** (amended 2026-11-18, oaf-kernel#179, OpenAgenticFramework#340). On a provider route
  the broker holds two limits per run, from `BoxSpec.engine_spec` (section 2 *Engine spec delivery*), and
  applies them to every model call, whatever in the box sent it; an engine's own step count stays the
  first line.
  - **Pinned models.** A model call naming a model the run does not pin **on this route's provider**, or
    naming none the broker can read (no model, the field twice, a batch), is refused 403
    `broker.model_not_pinned`. How the model is read is per protocol (the body's `model`, or the path for
    Gemini) and is M10's own.
  - **Steps.** The run's step count **starts at `BoxSpec.model_calls_used`**, for the input
    `BoxSpec.input_seq` names when it names one (amended 2026-11-26, oaf-runner#94). Each generating call takes
    one step before it is forwarded, with no wait between the check and the count, so two calls in flight
    cannot share the last step; a step is not given back if the call later fails. A token-count call is
    checked for its model but takes no step. A call when the count has reached the run's `max_steps` is
    refused 403 `broker.max_steps_reached`, so a run that used every step gets no provider call in a new
    box. A new box of a run in the same broker keeps the larger of the count the broker holds and
    `model_calls_used`: calls a box made without reporting `run.llm_call.started` are in the broker's
    count and not in M9's. **Per input** (amended 2026-11-26, oaf-runner#94): the broker holds the run's
    input with its count (none counts as 0). The larger-of rule applies when the new box's `input_seq`
    is the one the broker holds; a greater `input_seq` replaces the held count with `model_calls_used`
    (that input's own count); a smaller one changes nothing (the broker already counts a newer input).
    `begin_input` applies the same three cases with M9's count for the input. No request a box
    sends, to a provider route or through the API relay (a `run.input.accepted` it appends included),
    changes the count or the held input: the broker reads M9's decision, never the box's report.
  - Connection and `credential_free` routes are not model calls. A box with no `engine_spec` has no
    engine limits; M10 bounds M9's diagnostic box itself (oaf-runner#64).
  - Refusals log the code, the route kind and which limit, never the model name or the body.
  **The broker token travels in exactly one header** (ruled 2026-11-04, oaf-kernel#84): a request carrying
  the broker token anywhere in its query string is refused 403 `broker.request_form_refused` before
  anything is forwarded, so the token never reaches an upstream in a URL; a request whose token headers
  carry **two different values** is refused 401 `broker.token_invalid` (one of them is forged; fail
  closed). Nothing the broker records keeps a query value: a recorded target is the path and the
  parameter names only.
  Header size is capped (an oversize request is refused 403 `broker.request_form_refused`), and refusals are
  rate-limited per source and logged (ADR 0004 point 3); a source over its refusal rate gets 429
  `broker.rate_limited` (ruled 2026-11-03 (run-ahead), review round 1).
- **Stripping:** every incoming credential header (broker token, `Authorization`, `x-api-key`,
  `Proxy-Authorization`, `Cookie`), case-insensitively and with duplicates, before the route's secret is injected;
  the route's own injection header name is also stripped, case-insensitively, and injection **replaces**, never
  appends (ruled 2026-11-03 (run-ahead), review round 1); redirects are returned to the caller, never followed, except on a system box's free routes (section 3 *A system box's free routes*); response
  headers pass by allow-list (ruled 2026-11-03 (run-ahead), oaf-kernel#21): **`content-type`, `content-length`,
  `content-encoding`, `cache-control`, `etag`, `last-modified`, `location`, `retry-after`, `x-request-id`**, and
  rate-limit headers matching `x-ratelimit-*` or `anthropic-ratelimit-*`; `set-cookie` and every other header
  are dropped, and a box that follows a returned `Location` through the broker meets the request-form rule
  (ruled 2026-11-03 (run-ahead), review round 1); responses are scanned for the exact injected value and redacted (ADR 0019
  Consequences).
- **Connection routes in slice 2** (amended 2026-11-11, S10-3). The broker's port for connection
  routes takes the route template:

  ```python
  class ConnectionRoutes(Protocol):  # the broker's port onto M05.route_specs
      async def connection_route(self, ctx: TenantContext, connection_id: str, route: str) -> UpstreamRoute:
          """The route template `route` (`github_api`, `github_git`) of a connection bound to the run;
          `RouteBinding.route` is `<connection_id>.<route>`."""

  UpstreamRoute(kind, base_url, inject_header: str | None, inject_scheme: str | None, secret_field: str,
                auth: Literal["oauth", "api_key"],          # required, no default; amended 2026-11-20, oaf-runner#5
                inject_encoding: Literal["raw", "basic_x_access_token", "query"] = "raw",  # query: amended 2026-12-13
                allowed: tuple[AllowedRequest, ...] | None)
  AllowedRequest(method: str, path: str, query_keys: frozenset[str] = frozenset(),
                 query_fixed: tuple[tuple[str, str], ...] = ())
  ```

  - **Exact allowlists replace path prefixes for connection routes.** A request is admitted only when
    its method and path equal one `allowed` entry exactly, every query key it carries is in that entry's
    `query_keys` or `query_fixed`, and every `query_fixed` pair is present with exactly that value, once.
    Anything else is 403 `broker.path_refused`. Provider routes keep their method and path-prefix limits.
  - **The `{number}` placeholder** (amended 2026-11-12, S30-6). An `allowed` path may contain the
    segment `{number}` (M05 *Slices 3 and 4 additions*). It matches exactly one path segment of 1 to 10
    ASCII digits with no leading zero (`[1-9][0-9]{0,9}`), compared against the raw request path before
    any percent-decoding; every other segment must still be equal. The broker and its tests use the one
    kernel matcher for this, and no other placeholder is matched per request (`{repository}` is filled
    in when the route is built). So `0`, `01`, an 11-digit number, `1/2` and `%31` are
    `broker.path_refused`.
  - **The `{id}` placeholder** (amended 2026-11-19, oaf-kernel#187). An `allowed` path may also
    contain the segment `{id}`, for the OAuth kinds' resource ids (a Gmail message or thread id, a
    calendar id such as `primary` or an address, an event id). It matches exactly one raw path segment
    of 1 to 255 characters of `A-Z a-z 0-9 - _ . @`, and never `.`, `..` or a segment containing `..`.
    `/`, `%`, `?`, `#`, `;`, `:`, `+`, space and control characters are outside the set, so nothing
    percent-encoded matches and a placeholder never spans two segments. Like `{number}`, it is always a
    whole segment (inside a longer segment it is literal text), compared before any percent-decoding
    through the one kernel matcher
    (`allowed_path_matches`, which holds the rule as `id_segment_valid`). So `a%2Fb`, `%2e%2e`, `a..b`,
    `a/b`, an empty segment and 256 characters are `broker.path_refused` (or, for an encoded dot
    segment, the request-form refusal that comes first).
  - **`inject_encoding`**: `raw` sets `"<scheme> <secret>"` as today; `basic_x_access_token` sets
    `Basic base64("x-access-token:<secret>")`. Either way the incoming header is stripped first and
    injection replaces it. `query` (amended 2026-12-13, oaf-kernel#42) is for a service that takes its
    key only in the address: `inject_header` then names the query key, and the broker adds
    `<key>=<secret>` to the request it forwards. The box never sees the key. A request that already
    carries that query key is refused, and the percent-encoded secret is redacted like the raw one.
  - **Push limits (`git-receive-pack`).** A `POST …/git-receive-pack` carrying any `Content-Encoding`
    is refused 403 `broker.request_form_refused` (compressed commands cannot be inspected; git does not
    compress push requests). Otherwise the broker reads the pkt-line command list at the head of the
    body, and only that, before anything is forwarded: every command must update
    `refs/heads/` + `M07.run_branch(grant.run_id)` (the kernel helper M9 uses to name the checkout's branch,
    from the `run_id` in the grant the broker token resolves to, never from the request), and none may
    delete a ref (an all-zero new object id). Any other ref (the default branch, a tag, another run's
    branch), any deletion, or a command list that cannot be parsed is refused 403
    `broker.git_ref_refused` and nothing is forwarded. This is the one broker refusal that reads a body;
    it comes after the path and method check in the refusal order. Fast-forwardness is not checked:
    the only ref a box can move is its own run branch.
  - **Git smart HTTP passes through** (on `github_git`). Request and response bodies are **streamed**
    in both directions, never buffered whole (a pack can be large): on `git-receive-pack` the broker
    holds only the pkt-line command list for the ref check, then streams the rest of the body as it
    arrives. The request headers `Git-Protocol`, `Content-Type` (`application/x-git-upload-pack-request`,
    `application/x-git-receive-pack-request`) and `Accept` are forwarded, and the response's
    `content-type` (`application/x-git-*-advertisement`, `application/x-git-*-result`) comes back
    through the allow-list above. `Content-Encoding: gzip` is **allowed** on `git-upload-pack` requests
    (git compresses fetch negotiation, and upload-pack writes nothing) and passed through unchanged;
    only `git-receive-pack` refuses a `Content-Encoding`, as above. The broker never inflates a body.
  - **Echoed secrets on connection routes.** The response scan above covers, on every connection
    route, the raw secret **and** every form the broker injects or encodes from it: the raw `token`,
    `base64("x-access-token:<token>")`, `Basic <that base64>` and `Bearer <token>`. It runs over the
    streamed body including across chunk boundaries (the broker keeps a tail of the longest form's
    length minus one byte between chunks) and over every content type, pack data
    (`application/x-git-*`) included. A match is redacted as the existing rule says; a redacted pack is
    corrupt, so the box's git fails, which is the safe outcome.
- **MCP routes** (amended 2026-11-19, oaf-runner#86; the route itself in M05 *Amendments
  (2026-11-19, oaf-kernel#192)* points 1–3). One route per MCP server the run pins, named by the
  server id (`mcps_<32 hex>`, read by the box as `OAF_ROUTE_MCPS_<ID>`), answered by M05's
  `mcp_server_route` (declared in that amendment's point 1, not yet in M05's section 2 operation
  table): only `POST` to `base_url`, sent as registered, under the address check with
  route kind `mcp`, the secret injected at the broker and never in the box. Two rules that amendment
  did not carry — which JSON-RPC methods a run may send, and how a `tools/call` is matched to a pin —
  are the broker's, and are these.
  - **The method set.** The broker parses the body of every `POST` to a pinned MCP server: one
    JSON-RPC 2.0 request object, strict UTF-8 JSON, no duplicate keys, no `NaN` and no `Infinity`. A
    notification carries no `id` and is still one request object, which is what admits
    `notifications/initialized` below.
    - **Admitted without a pinned tool:** `initialize`, `notifications/initialized`, `tools/list` and
      `ping`. These are protocol and listing methods with no tool side effect.
    - **Admitted with a pin:** `tools/call` naming a pinned tool (*The tool name* below).
    - **Refused 403 `broker.request_form_refused`:** a batch (a JSON array of requests), an encoded
      body (any `Content-Encoding`, which cannot be inspected), or anything that does not parse under
      the rules above — which includes a body that is JSON but not one request object: no `method`, a
      `method` that is not a string, or `method` twice.
    - **Refused 403 `broker.path_refused`:** every other method, named or not — `resources/*`,
      `prompts/*`, `completion/*`, `logging/*`, and any method the broker does not know. The body
      parsed and named a method; that method is not on the route.
    This is the second broker refusal that reads a body (the `git-receive-pack` ref check is the
    first): it comes **after the path and method check** in the refusal order, nothing is forwarded
    and no secret is injected when it refuses, and the refusal logs the code and the route kind,
    never the method's `params` and never the body. A refusal is still an `oaf-broker:` message with
    its own status, as every other is.
  - **The tool name.** A `tools/call` is admitted only when `params.name` is, byte for byte, the id
    segment of a tool the run pins on that server: `<mcps id>.<segment>` among the frozen
    definition's pins (the same pins `mcp_server_route` reads to answer the route at all).
    Anything else is 403 `broker.path_refused`: another server's segment, a segment this run does not
    pin, a `params.name` that is absent or not a string, and a name that differs from the segment in
    case, in separator, in surrounding space or in Unicode form. The broker normalises nothing and
    compares bytes, so a tool admitted here is a tool the run's published version pinned.
  - **A pin carries the oaf-api segment, not the snapshot's published MCP name** (`ToolPin`, M09's
    kernel module). So a tool whose published name differs from its segment — published as
    `Get-Issue`, pinned as `get_issue` — is refused by the rule above, and no `tools/call` for it can
    be made from a box, until a contract carries the published name. **Follow-up** (named here, not
    part of this amendment): an M05 amendment that carries each pinned tool's **published name**,
    either on `ToolPin` or on `McpServerRoute`, taken from the `mcp_snapshots` row the tool version
    came from; after it lands this rule matches `params.name` against that published name and the
    segment only names the pin. Until then the refusal stands and the broker derives no name of its
    own: a slugged, lower-cased or otherwise re-derived published name would admit a call no pin
    names, which is the one thing this check exists to stop.
- **A 401 on a connection route** (amended 2026-11-20, oaf-runner#5). What a 401 from the upstream
  means is the route's **`auth`** value, which the broker reads from the route it holds and **never
  from the connection**: it makes no connection read on the request path, so this costs it nothing
  and cannot see a connection the run is not bound to. There are two behaviours and the field has
  one value for each.
  - **`auth` `api_key`:** the 401 is an **ordinary answer**, returned to the box with its status and
    its body through the response-header allowlist and the secret scan, exactly as a 200 is.
    Nothing is marked, nothing is asked, and no platform call is made. A pasted key the owner
    revoked is the connection test's and the watcher's business, not the broker's: the broker cannot
    tell that 401 from an upstream refusing one path of a key that works, and guessing would mark a
    working connection on one bad request.
  - **`auth` `oauth`, the run's first 401 for this connection:** the broker calls
    `M05.request_token_refresh(connection_id)` under the run's forwarded credential — **once per
    connection per run**, counted per (run, connection) in the broker so it does not ask twice, and
    bounded durably by M05, which answers from `last_refresh_run` if a previous box of the same run
    already asked. The budget is spent whatever the answer is. Then the broker acts on that one
    answer, and on nothing else:
  - **`refreshed`:** the broker drops its `M03.credential_for_broker` cache entry for the connection
    (rather than waiting out the ≤ 60 s TTL) and **retries the one request once** with the new
    credential. The retry's answer is the box's answer, whatever it is, with one exception: a second
    401 goes to the revoked case below. A 401 means the upstream did not act, so a replay duplicates
    no write; what bounds it is *What can be retried* below.
  - **`failed`:** the refresh itself was refused, which M05 has already recorded — the connection is
    marked `refresh_failed` and the event is emitted there. The broker answers 409
    `broker.connection_needs_attention`, does not return the upstream's 401, and **reports nothing
    itself**: one reporter per reason, so M13 raises one alert.
  - **`already_asked`, or any 401 once this run's refresh for the connection is spent** — the
    retry answered 401 again, an earlier request in the run already spent it, or M05 answered
    `already_asked`: the connection is revoked as far as this run can tell, because the credential
    it holds has been refreshed, or had a refresh attempted for it, and the provider still refuses
    it. The broker calls `M05.report_connection_needs_attention(connection_id, "revoked")` once —
    reason code `revoked`, the only one it reports — and answers 409
    `broker.connection_needs_attention`. The budget is what makes this case reachable at all, so a
    401 is never asked about twice and never refused without having been asked about once.
  - **What can be retried.** The broker streams bodies and keeps none, so on an `oauth` route it
    reads the request body into a bounded buffer of at most **64 KiB** before forwarding, which is
    what makes the one retry possible. A body over that cap is streamed as every other route's is
    and is **not retried**: its 401 is returned to the box as its answer and the connection is
    **not marked**, because a refusal the broker cannot re-test with a fresh credential proves
    nothing about the connection. The refresh is still asked, so the next call in the run carries
    the new token. This exception covers only the run's first 401 for the connection when the refresh
    succeeds: a refused refresh, M05's already-asked answer, and any 401 once the run's refresh is
    spent are handled exactly as above whatever the body's size (409, and the revoked report where
    that case says so), because none of them needs a retry to decide. No request is retried more than once, and nothing is retried on a provider,
    `credential_free` or `mcp` route.
  - **After the mark.** Both refusing paths above mark the connection: a refresh the provider
    refused, which M05 marks `refresh_failed`, and the `revoked` report. In each the broker records
    the connection as marked for the run, so every later request
    on any of that connection's routes answers 409 `broker.connection_needs_attention` **before
    anything is forwarded** — the step the refusal order gains. A box that loops therefore costs at
    most one refresh and one report per connection per run and **no further platform call**, which
    is the whole point of the budget.
  - **What a refusal logs:** the code, the route and the connection id. Never the upstream's body,
    never an upstream header, never the token, and never the request body the retry buffer held.

- **Mail routes** (amended 2026-11-20, OpenAgenticFramework#382; ruling P4S-42). The box's email
  built-ins reach IMAP and SMTP through the broker, which speaks those protocols **upstream only**: on
  the run's network a mail route is an ordinary `/c/<route>/…` HTTP route with exact allowlists, and the
  broker is the only process that opens a mail connection or that ever sees the mailbox password. A TCP
  tunnel the box drives was the other way and was not taken; the reasons are in *Amendments
  (2026-11-20, OpenAgenticFramework#382)*.
  - **Two templates per connection.** `mail_read` (IMAP) and `mail_send` (SMTP), named
    `<connection_id>.mail_read` and `<connection_id>.mail_send` as every connection route is. They come
    from `M05.route_specs` like every connection route (M05 *Amendments (2026-11-20,
    OpenAgenticFramework#382)*), and the broker's own port `ConnectionRoutes.connection_route`
    (*Connection routes in slice 2* above) answers these two as a `MailRoute` instead of an
    `UpstreamRoute`, because a mail endpoint has no base URL, no injection header and no scheme:

    ```python
    MailRoute(kind: Literal["mail"], protocol: Literal["imap", "smtp"], host: str, port: int,
              tls: Literal["implicit", "starttls"], username: str, sender: str | None,
              secret_field: str, mailboxes: tuple[str, ...], allowed: tuple[AllowedRequest, ...])
    ```

    `sender` is the connection's own `sender` setting (M05), already validated there as one address;
    it is set on `mail_send` and `None` on `mail_read`. `MAIL FROM` and the message's `From` header are
    built from it and from nothing else — not from `username`, which M05 lets differ from the sender,
    and not from the request body. M05 always sets it on `mail_send`: the setting defaults to
    `username` when that is an address and is required when it is not.

  - **The address and the endpoint.** `host` must be one of the connection's `secret_hosts` (ruling
    R29), and it passes the address check (section 2) with route kind `mail` on every connection the
    broker opens, so a mail host that resolves to a private, loopback, link-local, metadata or
    platform-internal address needs an `egress_allowlist` entry for this tenant and this route kind
    (ruling R30) and is 403 `broker.upstream_refused` without it. A host the connection does not list
    is the same refusal, before any name is resolved. The admitted `(port, tls)` pairs are exactly
    three: IMAP `993` `implicit`, SMTP `465` `implicit`, SMTP `587` `starttls`. Any other port, or
    `starttls` on `993` or `465`, or `implicit` on `587`, is 403 `broker.upstream_refused`: a pair the
    route cannot name is refused, not downgraded.
  - **TLS is never optional.** The broker sends no credential before the TLS handshake completes, and
    verifies the certificate against the runner's own trust root for `host` — the name the connection
    lists, never a name from the request, and never the resolved address (section 2 step 2 keeps the
    host for SNI). On `587` it refuses the session unless the upstream advertises `STARTTLS` and answers
    it `220`, and it never continues in plaintext; after `STARTTLS` it reads the capabilities again from
    the encrypted channel and uses nothing it read before. A handshake, verification or `STARTTLS`
    failure is 502 `broker.upstream_unreachable` and is never retried without TLS.
  - **The credential** comes per request from `M03.credential_for_broker` for the connection (≤ 60 s
    cache, ADR 0019 rule 7) and is used as the password of the route's `username`, in the IMAP `LOGIN`
    or the SMTP `AUTH PLAIN` on the encrypted channel, then dropped with the connection. In `LOGIN` the
    password (and the username) is sent as a length-prefixed IMAP literal, never a quoted string, so
    the bytes on the wire are the raw secret and no escaped form of it exists. It is never
    written to the route table, a log line, a `boxes` row, an environment variable or a response, and
    the response scan of *Echoed secrets on connection routes* covers it: every form the broker puts
    on the wire, which is exactly two — the raw secret (the `LOGIN` literal) and the `base64` form
    `AUTH PLAIN` encodes from it. A wire form the broker adds later joins the scan in the same change. A connection in `needs_attention` is 409
    `broker.connection_needs_attention`, as on any other route.
  - **The four requests** are the whole route. Nothing else is on it, and the third column is every
    command the broker issues upstream for that request:

    | Route | Allowed, exactly (method, path under `/c/<route>`, query) | Upstream |
    |---|---|---|
    | `mail_read` | `GET /mailboxes/{id}/messages` with query keys `query`, `since` and `limit` only | `LOGIN`, `EXAMINE` the mailbox (read-only, so a list sets no flag and clears no `\Recent`), `UID SEARCH`, `UID FETCH` of the newest `limit` uids for `(UID INTERNALDATE RFC822.SIZE ENVELOPE FLAGS)`, `LOGOUT` |
    | `mail_read` | `GET /mailboxes/{id}/messages/{number}` with no query | `LOGIN`, `EXAMINE`, `UID FETCH <uid> (RFC822.SIZE)` — over the cap below, the request is refused here and no body is fetched — then `UID FETCH <uid> (BODY.PEEK[])`, `PEEK` so reading a message does not set `\Seen`, then `LOGOUT`. The cap holds on the bytes **received**, not on the size reported: a literal whose announced length is over the cap is refused before its first byte is read, and the broker stops reading at the cap and drops the session whatever was announced, so a server that reports a small `RFC822.SIZE` cannot stream more |
    | `mail_read` | `POST /mailboxes/{id}/messages/{number}/seen` with no query and no body | `LOGIN`, `SELECT` the mailbox, `UID STORE <uid> +FLAGS (\Seen)`, `LOGOUT`. `+FLAGS` only and `\Seen` only: no other flag, and never `-FLAGS`, so this request cannot unflag or delete anything |
    | `mail_send` | `POST /messages` with no query, body `application/json` as below | `EHLO`, `STARTTLS` on `587`, `AUTH PLAIN`, `MAIL FROM`, `RCPT TO` once per recipient, `DATA`, `QUIT` |

  - **The paths use the two placeholders that already exist** — `{id}` for the mailbox segment and
    `{number}` for the UID (*The `{number}` placeholder* and *The `{id}` placeholder* above) — so this
    route adds no third placeholder and no kernel matcher changes. A mailbox name that character set
    cannot spell is not reachable through the route at all; that is the route's limit, not something
    the broker works around by widening a matcher. Because that set is ASCII, no mailbox name the
    route admits needs IMAP's modified UTF-7 encoding, which is the second encoder this route does not
    have to own.
  - **The mailbox is checked against the route's `mailboxes`**, compared byte for byte after the `{id}`
    match: a mailbox the route does not list is 403 `broker.path_refused`, which is the same answer as
    any other path outside the allowlist. The list is the connection's own (M05), so a run reaches the
    mailboxes its connection names and no others.
  - **No command allowlist, because there is no command channel.** `APPEND`, `COPY`, `MOVE`,
    `EXPUNGE`, `DELETE`, `CREATE`, `RENAME`, `IDLE`, a second `LOGIN`, `AUTHENTICATE`, `VRFY`, `EXPN`,
    `BDAT` and every other IMAP or SMTP command are unreachable from a box, not refused by a rule: the
    box sends HTTP, and the broker issues only the commands the four requests name. **A command the
    broker does not issue cannot be issued**, so there is no parser of a box-driven command stream to
    keep in step with an allowlist, which is the whole reason this route is HTTP on the box's side.
  - **The list request's values.** `query` is a subject-or-sender substring of 1 to 200 bytes, not an
    IMAP search string: the broker builds `UID SEARCH` itself from a fixed grammar and sends the text
    as a length-prefixed IMAP literal (with `CHARSET UTF-8` when it is not ASCII), so it is never the
    box's text passed through and cannot close a quote or start a second command. `since` is a date,
    `limit` an integer in the bounds below. A value outside its grammar — an over-long `query`, one
    holding `NUL`, `CR` or `LF`, an unparsable `since`, a `limit` out of bounds — is 403
    `broker.mail_request_invalid`; the allowlist refuses an unknown query **key**, and this refuses a
    known key's value.
  - **The send request's body** is JSON: `to` (at least one), `cc?`, `subject`, `text`, `html?`,
    `headers?` and `attachments?` (`filename`, `content_type`, `content_base64`). A `Message-ID` is set
    through `headers` and nowhere else, so there is one way to set it. The
    broker **builds the message** from these fields — MIME structure, headers, transfer encodings and
    the SMTP dot-stuffing — and the box never supplies raw RFC 5322 bytes, so it cannot smuggle a
    second header block, a second message or a premature end-of-data sequence. The rules, each 403
    `broker.mail_request_invalid`:
    - `MAIL FROM` is always the connection's own `sender`, never a value from the body; a body naming
      any other `from` is refused rather than silently rewritten.
    - at most 20 recipients across `to` and `cc`, each one address with no `CR`, `LF` or comma. There
      is no `bcc` field: a box that wants a silent copy puts the address in `to`.
    - `subject` is one line: 0 to 998 bytes of UTF-8 holding no `NUL`, `CR` or `LF`, written as RFC
      2047 encoded-words when it is not ASCII. An attachment's `filename` follows the same rule and is
      written with RFC 2231 encoding; its `content_type` is one `type/subtype` pair of RFC 2045 tokens
      with no parameters. A `CR` or `LF` in any of them is refused, never stripped and never kept as a
      line break, so no field of the body can start a second header.
    - `text` and `html` are canonicalised before anything else: every bare `LF` and bare `CR` becomes
      `CRLF`. The broker then writes each part with a transfer encoding it chooses (`quoted-printable`
      or `base64`), and dot-stuffs the whole encoded message, so the `DATA` stream holds no line that is
      a lone `.` before the broker's own end-of-data, under any server's line-ending reading.
    - `headers` admits `In-Reply-To`, `References` and `Message-ID` only, each one line of printable
      ASCII; every other header is refused, so a box cannot set `Bcc`, `Return-Path`, `Received` or a
      second `From`. `Message-ID` is admitted because `email.send`'s idempotency key derives one
      (M05's reconcile `email.find_sent` finds the message by it).
  - **Caps.** Each is the route's, checked before anything is sent upstream except where the size is
    only known from the answer:

    | Cap | Value |
    |---|---|
    | one fetched message | 10 MiB of bytes received from the server (never only the size it reports), then 413 `broker.mail_cap_exceeded` and nothing of the message is returned; an attachment larger than that is the mailbox owner's to handle, not a run's prompt |
    | one sent message, after encoding | 10 MiB, then 413 `broker.mail_cap_exceeded` |
    | the send request's JSON body | 15 MiB, then 413 `broker.mail_cap_exceeded`: the base64 room a 10 MiB message needs, so the body cap cannot be used to smuggle a larger one |
    | `limit` on a list | 1 to 100, default 20 |
    | recipients per message | 20 |
    | upstream session | 60 s, and never beyond the run's remaining `run_time_s` |
    | mail requests in flight per run | 2 |
    | mail requests per run per minute | 60, then 429 `broker.rate_limited` |

  - **A session per request, never held open.** The broker opens the connection, authenticates, issues
    that one request's commands and closes: no connection pool keyed by run or connection, no `IDLE`,
    and nothing left authenticated after the run ends. So `broker.run_ended` cannot be outrun by a
    socket a box opened earlier, and the session cap above bounds one request rather than a
    conversation. The cost is a handshake and a `LOGIN` per request, which is why the broker's p95
    budget below is its own work and does not cover the upstream mail session.
  - **A mail request is not a model call**: no `M04.record_usage`, no step and no max-spend check (the
    model limits above read a provider route). Each use of the credential is written through
    `M13.record_audit` asynchronously, as every brokered route's is, and a refusal logs the code and the
    route kind only — never a mailbox name, a subject, an address or a body.
  - **Brokered, so remote runners work.** A mail route needs nothing in the box, so it reaches a remote
    runner through the gateway as the HTTP routes do, and `box.injection_refused_remote` no longer
    applies to this connection kind. That is the point of the amendment: the one kind a remote runner
    refused now is not refused.
  - **This is no platform-side mail fetch.** A mail route is reachable only with a broker token on a
    run's own network. M11's `imap.new_message` watcher polls from `oaf-triggers` with no box and no
    broker token, through `proxy_fetch`, which carries HTTP (`FetchRouteKind` does not gain `mail`), so
    ruling P4S-30 stands unchanged and `watcher.kind_unavailable` is still its answer. A platform-side
    mail fetch is a separate ruling, named as a follow-up in the amendment and not designed here.
- **Usage of record** (phases amended 2026-11-03, P2-G24: recording starts in **phase 2** with the
  diagnostic task's `llm_call` and is drained at `stop_box`; the running cost and the max-spend refusal
  start in **phase 3**): for every LLM call the broker derives tenant, run, connection, provider,
  requested model, **the model that answered**, tokens, latency and status, takes step id and agent
  version only as untrusted `oaf-` labels (stripped before forwarding), writes through
  `M04.record_usage` with the run's credential hash and the trusted `version_ref` from the broker-token
  lookup (`BrokerGrant`; ruling R2, R22). A call that reached the provider and got no answer (a reset,
  a read timeout, a cut before the head) is recorded with `status` `error` and `answered_model` and
  every token count null (amended 2026-11-16, oaf-runner#54); a call whose upstream was never reached
  is not recorded. The broker keeps a
  per-run running cost and refuses the next call at max spend; the running total is reloaded from
  `M04.get_run_spend` after a restart (ADR 0001 rule 7).
- **Budget:** p95 ≤ 10 ms added on a cache hit, ≤ 40 ms on a miss; cache TTL ≤ 60 s, invalidated on run
  end, token revocation and secret rotation; audit written asynchronously (ADR 0019 rule 7).

### The remote-runner endpoint (`/runner/v1`, its own hostname, mutual TLS) — phase 6, out of the factory path

This whole section is phase 6 and is not built on the factory path (ruled 2026-11-03 (run-ahead), oaf-kernel#21).

ADR 0017. TLS terminated by `oaf-runner`'s gateway; TCP pass-through at any load balancer. Every
request: the client certificate chains to the runner CA, the runner id comes from its subject, and the
row is live, not revoked, and records that fingerprint (current, or previous during a renewal
overlap). Revocation is a row update.

| Method | Path | Purpose |
|---|---|---|
| POST | `/runner/v1/register` | consume a registration token atomically through `oaf.consume_runner_registration(text)` (README A37; Task 12 names it here); CSR with automatic labels and version; the definer takes scope and tenant from the token row; returns a 7-day certificate signed by M3 |
| POST | `/runner/v1/renew` | renew under half-life, only on a channel authenticated with the **current** fingerprint |
| POST | `/runner/v1/poll` | long-poll up to 30 s (woken by ADR 0015's coalescer, 2 s backstop); 204 or one assignment: run id, lease with fencing generation, digest-pinned image, limits, routes, **run and broker tokens bound to this runner id** — the broker token through `M01.bind_broker_token`, the run credential through `M01.bind_run_credential` at assignment (fix I10) |
| POST | `/runner/v1/heartbeat` | every 10 s with current leases; a stale lease gets 409 and the box must be destroyed at once |
| ANY | `/runner/v1/forward/…` | the box's traffic to the platform API and broker, sent on the run's behalf over this channel; a token is accepted only when its bound runner id equals the channel's runner id and the run is assigned to it under a current lease. **A runner-bound run credential is refused on every other path**: M01's resolver admits it only on a request the gateway forwarded from this channel with the same runner id (an `oaf-runner` service-identity header, ADR 0020 point 3; M01 section 2, M12 section 2a point 9), so a lifted token is useless anywhere else |

Assignment (definer `oaf.assign_remote_job(uuid)`, README A38, `FOR UPDATE SKIP LOCKED`): required labels ⊆ runner labels; and either a
tenant-scoped runner of **the same tenant**, or an installation runner whose group admits the job's
tenant and definition. **A job whose run binds an "enters the box" connection is never assigned to a
remote runner** (ADR 0017 point 12). Offline: last seen over 45 s, sweeper every 5 s; its leases expire
and M9 resumes or fails the run. Each response carries the release-pinned version; an older runner
finishes, updates (ADR 0022 point 6) and restarts; too old a runner gets no new jobs. An ephemeral
runner's identity is revoked when its one job ends.

**The assignment rule, in order** (A38's body; glue#42). Every test but one reads rows: a runner that
lies about its labels or its tenant changes nothing but its own mismatch flag. The exception is named
in test 2 and is deliberate.

**A38 takes the runner row `FOR UPDATE` as the first thing its own body does.** A183 has taken the
same lock before calling it (section 3, *The gateway's definers*), and taking it twice in one
transaction costs nothing; it is written in both places because `oaf_worker` may call A38 directly, and
a definer that is only correct when its caller remembered to lock something is a definer with a second
signature nobody wrote down.

The lock is not decoration: test 6 counts the runner's own leases, and two concurrent calls that both
read "zero unfinished" would both be right, and the runner would hold two jobs on a capacity of one.
`SKIP LOCKED` on the job row prevents two runners taking one job; only the runner-row lock prevents one
runner taking two.

1. The runner row is **not revoked**, re-read under that lock. It deliberately does **not** test
   `last_seen` against the offline threshold: A181 set `last_seen = now()` three statements earlier,
   on this very poll, so the test could never fail and a test that cannot fail is worse than no test.
   A runner that is polling is live by the fact of the poll. The offline threshold is the **sweeper's**
   instrument, for a runner that has stopped polling, and it is the sweeper that expires the leases.
2. The runner's reported version is at or above the release floor. Below it, the poll answers no job
   and the floor, and `oaf-runner` returns `runner.version_too_old` (426).

   **The version is the one claim the platform takes from the runner**, because nothing else knows it:
   the binary reports which binary it is. Understating it costs the runner its own work, which is the
   runner's business. Overstating it gets the runner a job its code may mishandle, and what bounds that
   is not this test but the lease: the job fails or the lease expires, the run returns to
   `waiting_for_runner`, and ADR 0013's fencing stops the stale box. Recording the reported version on
   the row (A181, A183) is what makes the lie visible in the operator's runner list afterwards, which
   is the honest thing a row can do about a self-report. This is written down because a later reader
   will otherwise assume the version came from somewhere trustworthy.
3. The job is in `waiting_for_runner` and its required labels are a **subset** of the runner's
   **server-side** labels.
4. Either the runner is tenant-scoped and its tenant equals the job's, or it is installation-scoped and
   its group admits the job's tenant **and** the job's `definition` (section 1). Both sides come from
   rows this definer's owner may read.
5. The job's `binds_injected_connection` is false (ADR 0017 point 12). The **column**, not a join: this
   definer's grants reach M10's own tables and no other module's (section 1), which is what makes the
   grant list worth enumerating, so the test it performs has to be answerable from a column M9 wrote
   when it queued the job. M9 has already resolved the run's routes by then, so it knows the answer and
   A38 does not have to go looking for it. This is the second of two independent checks; the first is
   M6's and M8's at publish, and neither is allowed to be the only one.
6. The runner has free capacity, counted from its own unfinished leases and not from the number it
   reported, under the row lock the preamble names.

The first job that passes all six, oldest first, is taken `FOR UPDATE SKIP LOCKED` and moved to
`assigned` with a new lease generation and expiry. Nothing passes partially: a job that fails any test
stays `waiting_for_runner` and is offered to the next poll.

#### The forward paths (`/runner/v1/forward/…`)

A remote box reaches the platform only through its runner, and the runner only through this channel.
`/runner/v1/forward/api/…` carries what a local box sends to the gateway's `/v1/…`;
`/runner/v1/forward/broker/…` carries what it sends to the broker's `/c/<route>/…` and
`/p/<provider>/…`. Nothing else is forwarded — the ADR 0020 internal listener is no more reachable from
here than it is from a local box.

`oaf-runner` **rebuilds** each forwarded request rather than relaying it, and the rebuild is where the
rules live:

1. **The channel decides the runner id.** It comes from the client certificate's subject (above), never
   from a header, a body or a path the runner controls.
2. **The run must be this runner's.** The presented token is resolved exactly as for a local box
   (`M01.resolve_broker_token` on the broker half), and the request is refused **`runner.not_assigned`**
   (403) unless the token's bound runner id equals the channel's **and**
   `m10_runner.forward_grant(uuid, uuid)` (A185) says that run is assigned to that runner under a lease
   that has not expired. Both halves are needed: a binding outlives a lease that has expired, and a
   lease says nothing about which token arrived.
3. **The platform-only headers are ours.** Every `OAF-*` header the runner sent is stripped, then
   `oaf-runner` sets its own ADR 0020 service identity and the runner id it read from the channel. That
   header is what M01's resolver requires before it admits a runner-bound run credential at all (M01
   section 2; M12 section 2a point 9), so a token lifted off the machine resolves to nothing anywhere
   else.
4. **The box-address rule still holds, on the runner.** The runner's local endpoint accepts a run's
   tokens only from that run's box address on that run's per-run network (ADR 0017 point 6), so a second
   box on the same machine cannot enter another run's channel.
5. **Refusals are the broker's own.** A forwarded request the broker refuses comes back with the
   `broker.*` code and status section 5 gives it, unchanged. A remote run and a local run are refused
   identically, which is what lets one set of broker tests cover both.

A forward grants no permission. Everything reachable through it, a local box holding the same tokens
could reach; the channel only says which machine is holding them.

#### The gateway's definers

A runner holds no platform credential — its identity is a certificate, not a session — so every gateway
request reaches the database through a definer keyed on its runner row, which is the rule for work with
no user (ruling R6, README C6). Owner `oaf_runner_gateway` (section 1); plpgsql,
`SET search_path = pg_catalog`, `EXECUTE` revoked from `PUBLIC`, pinned by full signature; executable by
`oaf_worker` only, and each refuses 42501 unless `session_user = 'oaf_worker'`.

| Definer | Does |
|---|---|
| `m10_runner.authenticate_runner(uuid, text)` (A181) | Runner id from the certificate subject, and the certificate's fingerprint. `VOLATILE`. Answers one row — scope, tenant, group, **server-side** labels, ephemeral, capacity, recorded version, status, whether the fingerprint is the row's current one or the previous one in a renewal overlap, and whether the row is revoked. It **raises 22023 for exactly one case**, an unrecognised certificate: no row carries that id, or the fingerprint is neither the current nor the previous one. `oaf-runner` answers that `runner.certificate_invalid` (401). A **revoked** runner whose certificate is recognised gets a row with `revoked` true instead, answered `runner.revoked` (401) on a poll and carried as `RunnerHeartbeatAck.revoked` on a heartbeat. Two refusals with one SQLSTATE would leave the gateway unable to tell them apart, and they are not the same event: one is a stranger, the other is a machine the operator turned off and which has boxes to destroy. For a live row it sets `last_seen = now()`, the time the platform **received** the request (ADR 0017 point 8; the runner's clock is never read), and writes `runner.runner.came_online` to `m10_runner.outbox` when the row was `offline`. **For a revoked row it does neither.** A revoked runner that kept refreshing its own `last_seen` would read as live in the operator's list and in the sweeper's window, and would announce itself coming online from a machine whose certificate an operator has already withdrawn; the answer it gets is `revoked`, and the row it is about does not move. Every other definer here takes the runner id this one answered, never one from the request |
| `m10_runner.renew_runner_certificate(uuid, text, text, timestamptz)` (A182) | Runner id, the fingerprint the channel authenticated with, the new certificate's fingerprint, its `not_after`. Raises 22023 (`runner.renewal_refused`, 403) unless the channel's fingerprint is the row's **current** one, so a certificate served during an overlap can never mint a successor (ADR 0017 point 3). Moves current to previous, records the new one as current, and drops the previous one at the runner's first request with the new certificate or after 24 hours, whichever comes first. The runner id does not change |
| `m10_runner.take_remote_job(uuid, int, text, text[])` (A183) | The poll: runner id, free capacity, reported version, reported automatic labels. `VOLATILE`. It takes the runner row `FOR UPDATE` first, so two concurrent polls from one runner serialise and cannot both see the same free capacity. It records the reported labels, and raises the mismatch flag and writes `runner.label.mismatch_flagged` when they differ from the recorded ones — never adopting them (ADR 0017 point 5). Then it applies *The assignment rule, in order* above, calling `oaf.assign_remote_job(uuid)` (A38) for the match, and answers at most one assignment: run id, fencing generation, lease generation and lease expiry. It answers no assignment — not an error — when no job matches, which is the 204. It answers the release floor either way, because the 426 case has no assignment to carry it |
| `m10_runner.renew_runner_leases(uuid, jsonb)` (A184) | The heartbeat: runner id, and the leases the runner claims to hold, each `{run_id, generation}`. It renews every one whose generation is still current on the job row **and whose expiry is still in the future**, pushing that expiry. Everything else comes back `stale`: a later generation, another runner, no job at all, **or a lease that has already expired**. An expired lease is not renewable, and this is the rule that makes fencing mean anything: the sweeper expires the leases of a runner that stopped answering, M9 returns the run to `waiting_for_runner` and another runner may already have it, so a heartbeat arriving late from the first machine must not be able to take its lease back. It **never creates a lease**: a run id a runner invented comes back stale, not assigned. The runner destroys each stale box at once (ADR 0017 point 9) |
| `m10_runner.forward_grant(uuid, uuid)` (A185) | Runner id, run id. `STABLE`. True only when that run's remote job is assigned to that runner and its lease has not expired; the second half of the forward rule above. It answers a boolean and nothing about the run, so a refusal tells the runner it was refused and nothing more |

Registration does not appear here: it consumes its token and writes the runner row through
`oaf.consume_runner_registration(text)` (A37), which is in the `oaf` schema because it is the one call
made before any runner row exists.

#### A run waiting for a runner

A queued remote job that no live runner matches is not a failure and not a queue fault: the run is
**waiting**, the state it is already in for an approval or a timer, and its job row reads
`waiting_for_runner` (section 1). M9 puts the run in `waiting` with `status_reason` `waiting_for_runner`
and a `runner` wait when it queues the job, and resumes it when a poll takes it (M09 *Remote-runner
amendments*). Three things follow, and they are written here because the first implementation would
otherwise have to guess at each:

- **A waiting run holds no box and no credential.** It has not been claimed, so there is nothing to
  revoke and nothing for the sweeper to find; its run credential is minted by the claim that starts it,
  as for every other run.
- **It waits until a runner takes the job, and the run's own `max_run_time` is the only *limit* on
  that wait.** The ordinary ending is a poll: a runner matches, takes the job, and M9 resumes the run.
  `max_run_time` is what ends the wait when no runner ever comes, and there is no separate "no runner"
  timeout. A tenant whose only runner is off overnight finds the run still waiting in the
  morning — which is what a self-hosted runner implies — and a run that cannot wait that long says so
  with its own limit rather than with a platform default nobody set.
- **A runner that goes offline holding the job puts the run back here.** Its leases expire (ADR 0017
  point 8), M9 hears through `M09.report_box_state`, and the job returns to `waiting_for_runner` for the
  next poll. Whether the run is resumed or failed is the **run's** attempt count under ADR 0013's lease
  rules, not the job's: a job that has bounced between runners has not used an attempt the run did not.
  A box that machine is still holding is destroyed by its own fencing check when it comes back (point 9).

`oaf-runner` commands (ADR 0022 point 2): `register`, `run`, `service install | uninstall | status`,
`remove`, `doctor`.

## 4. Events

### Emitted

Box facts reach the run's stream through `M09.report_box_state`; M10 writes no run events itself.
Runner facts are module events in `m10_runner.outbox`, read through the ADR 0015 pattern (ruling R10):

| Type | Payload |
|---|---|
| `runner.runner.registered` | `runner_id`, `scope`, `labels`, `version` |
| `runner.runner.went_offline` | `runner_id`, `last_seen`, `leases_expired` |
| `runner.runner.came_online` | `runner_id` |
| `runner.runner.revoked` | `runner_id`, `by` |
| `runner.label.mismatch_flagged` | `runner_id`, `reported`, `recorded` |
| `runner.box.swept` | `box_id`, `run_id`, `reason` |
| `runner.broker.refused` | `run_id`, `route?`, `code` (no secret, no body) |

### Consumed

| Type | From | Effect |
|---|---|---|
| `tenancy.tenant.suspended` / `tenancy.tenant.deleted` | M2 | mark the tenant's boxes `stopping` through `m10_runner.on_tenant_lifecycle(event_id)` (installation maintenance keyed on M2's outbox row); the sweeper destroys them at once; their broker tokens are refused because M01 refuses a suspended or deleted tenant's tokens (6.2) |
| `vault.secret.changed` (`what = "value"`) | M3 | invalidate the broker's credential cache for that secret (ADR 0019 rule 7) |
| `vault.secret.deleted` | M3 | drop the broker's cache entry for that secret, as on `changed` (ADR 0019 rule 7) |
| `identity.broker_token.revoked` | M1 | drop the token's cache entry (ADR 0019 rule 7) |

**Credential (event-consumer rule).** The broker's cache consumers change no rows: they read only the
id fields the outbox read returns (secret id, token id) and need no credential. The tenancy consumer is
installation maintenance, as above.

## 5. Errors

| Code | HTTP | en | es |
|---|---|---|---|
| `box.not_found` | 404 | Box not found. | No se encontró el contenedor de la ejecución. |
| `box.snapshot_failed` | 503 | The run's workspace could not be saved. | No se pudo guardar el espacio de trabajo de la ejecución. |
| `box.start_failed` | 503 | The run's box could not be started. | No se pudo iniciar el contenedor de la ejecución. |
| `box.image_not_allowed` | 400 | Only platform images can run in a box. | Solo las imágenes de la plataforma pueden correr en un contenedor de ejecución. |
| `box.limit_above_maximum` | 400 | A resource limit is above what this installation allows. | Un límite de recursos supera lo que permite esta instalación. |
| `box.stale_fencing` | 409 | This box belongs to an earlier claim of the run. | Este contenedor pertenece a una toma anterior de la ejecución. |
| `box.injection_refused_remote` | 409 | A connection that enters the box cannot be used on a remote runner. | Una conexión que entra al contenedor no se puede usar en un ejecutor remoto. |
| `box.package_unavailable` | 409 | An extension package this run needs could not be fetched or verified. | No se pudo obtener o verificar un paquete de extensión que esta ejecución necesita. |
| `runner.not_found` | 404 | Runner not found. | No se encontró el ejecutor. |
| `runner.registration_token_invalid` | 401 | This registration token is invalid, used or expired. | Este token de registro no es válido, ya se usó o venció. |
| `runner.revoked` | 401 | This runner has been removed. | Este ejecutor fue eliminado. |
| `runner.certificate_invalid` | 401 | This runner's certificate is not recognised. | No se reconoce el certificado de este ejecutor. |
| `runner.renewal_refused` | 403 | Only the current certificate can renew itself. | Solo el certificado vigente puede renovarse. |
| `runner.stale_lease` | 409 | This lease is no longer current; destroy the box now. | Este arriendo ya no está vigente; destruye el contenedor ahora. |
| `runner.not_assigned` | 403 | This run is not assigned to this runner. | Esta ejecución no está asignada a este ejecutor. |
| `runner.version_too_old` | 426 | This runner is too old to take jobs; it must update. | Este ejecutor es demasiado antiguo para recibir trabajos; debe actualizarse. |
| `runner.label_reserved` | 400 | Automatic labels are set by the platform, not by hand. | Las etiquetas automáticas las asigna la plataforma, no se ponen a mano. |
| `runner_group.not_found` | 404 | Runner group not found. | No se encontró el grupo de ejecutores. |
| `runner_group.name_taken` | 409 | A runner group with this name already exists. | Ya existe un grupo de ejecutores con este nombre. |
| `runner_group.in_use` | 409 | This group still has runners or users. | Este grupo todavía tiene ejecutores o usuarios. |
| `broker.token_invalid` | 401 | oaf-broker: broker token missing or invalid. | oaf-broker: falta el token del intermediario o no es válido. |
| `broker.run_ended` | 401 | oaf-broker: the run has ended. | oaf-broker: la ejecución terminó. |
| `broker.connection_not_assigned` | 403 | oaf-broker: this secret is not assigned to this agent or workflow. | oaf-broker: este secreto no está asignado a este agente o flujo de trabajo. |
| `broker.destination_not_bound` | 403 | oaf-broker: this destination is not bound to the run. | oaf-broker: este destino no está vinculado a la ejecución. |
| `broker.source_mismatch` | 403 | oaf-broker: this token is bound to another source. | oaf-broker: este token está vinculado a otro origen. |
| `broker.request_form_refused` | 403 | oaf-broker: only brokered calls to /c/<route>/ are allowed. | oaf-broker: solo se permiten llamadas intermediadas a /c/<ruta>/. |
| `broker.path_refused` | 403 | oaf-broker: this path or method is not allowed for the route. | oaf-broker: esta ruta o método no está permitido para el destino. |
| `broker.git_ref_refused` | 403 | oaf-broker: a run may push only its own branch, and may not delete it. | oaf-broker: una ejecución solo puede enviar su propia rama, y no puede borrarla. |
| `broker.rate_limited` | 429 | oaf-broker: too many requests through the broker. Try again shortly. | oaf-broker: demasiadas solicitudes a través del intermediario. Inténtalo de nuevo en breve. |
| `broker.max_spend_reached` | 403 | oaf-broker: the run reached its spending limit. | oaf-broker: la ejecución alcanzó su límite de gasto. |
| `broker.max_steps_reached` | 403 | oaf-broker: the run reached its maximum number of steps. | oaf-broker: la ejecución alcanzó su número máximo de pasos. |
| `broker.model_not_pinned` | 403 | oaf-broker: this run's agent does not allow that model. | oaf-broker: el agente de esta ejecución no permite ese modelo. |
| `broker.connection_needs_attention` | 409 | oaf-broker: the connection needs attention (revoked or its refresh failed). | oaf-broker: la conexión necesita atención (fue revocada o falló su renovación). |
| `broker.upstream_refused` | 403 | oaf-broker: this destination address is not allowed. | oaf-broker: esta dirección de destino no está permitida. |
| `broker.mail_request_invalid` | 403 | oaf-broker: this mail request is not allowed for the route. | oaf-broker: esta solicitud de correo no está permitida para el destino. |
| `broker.mail_cap_exceeded` | 413 | oaf-broker: this message is larger than a run may read or send. | oaf-broker: este mensaje es más grande de lo que una ejecución puede leer o enviar. |
| `egress.unreachable` | 502 | The outside address could not be reached or is not allowed. | No se pudo contactar la dirección externa o no está permitida. |
| `egress.allowlist_entry_invalid` | 400 | This allowlist entry is not a valid host, address range or port. | Esta entrada de la lista permitida no es un host, rango de direcciones o puerto válido. |
| `broker.upstream_unreachable` | 502 | oaf-broker: the service could not be reached. | oaf-broker: no se pudo contactar el servicio. |
| `broker.response_too_large` | 502 | oaf-broker: the response is larger than this route allows. | oaf-broker: la respuesta supera el tamaño que permite este destino. |
| `broker.upstream_timeout` | 504 | oaf-broker: the service took too long to answer. | oaf-broker: el servicio tardó demasiado en responder. |
| `broker.redirect_refused` | 502 | oaf-broker: the service redirected to a destination this route does not allow. | oaf-broker: el servicio redirigió a una dirección no permitida para este destino. |

The `runner.*` and `runner_group.*` codes above are phase 6: oaf-kernel#21 does not add them (ruled 2026-11-03 (run-ahead), oaf-kernel#21). `box.injection_refused_remote` stays.

Kernel codes also returned: `auth.unauthenticated`, `auth.forbidden`, `request.validation`,
`request.bad_id`, `request.bad_cursor`.

## 6. The fake

`FakeRunner` in `oaf_kernel.fakes.m10_runner` (the contract's earlier `fakes.m10` is corrected, ruled 2026-11-03 (run-ahead), oaf-kernel#21):

- `start_box` records the spec and returns a `Box` in `running`; no container, no network. It enforces
  the spec rules it can check without a backend: injection refused for a remote target (`box.injection_refused_remote` is raised when `runner_group_id` or `runner_labels` is set; ruled 2026-11-03 (run-ahead), oaf-kernel#21), image must be in
  the platform list, limits within the maximum, tokens never echoed in any returned value.
- `fake.crash(box_id, reason)` and `fake.runner_offline(runner_id)` call the configured
  `M09.report_box_state`; `fake.sweep()` applies the sweeper rule against a configured
  `claim_is_current`.
- A **fake broker** (`FakeBroker`) applies every refusal in section 3 to recorded requests and records
  what it would inject, so callers can assert a secret never reaches the box side.
  It refuses **before reading a body or calling upstream**, in the section 3 refusal order, each with its section 5
  status and `oaf-broker:` message, and a token with no recorded binding answers `broker.token_invalid` 401; it
  strips the credential headers (`Authorization`, `x-api-key`, `Proxy-Authorization`, `Cookie`, the broker
  token and the route's own injection header) case-insensitively, duplicates included, and injection replaces,
  never appends; it returns a redirect and never follows it, except on a system box's free routes (the
  bullet *A system box's free routes* below); response headers pass the section 3 allowlist; and
  it **redacts the exact injected value from the response headers and body it returns** (ruled 2026-11-03 (run-ahead), review round 1). Max spend and `broker.upstream_unreachable`
  are reachable **only through `fail_next`** until phase 3 (ruled 2026-11-03 (run-ahead), oaf-kernel#21).
- **The 401 rule** (amended 2026-11-20, oaf-runner#5). `FakeBroker` holds section 3's rule whole:
  `fake.script_upstream_status(route, status)` scripts what an upstream answers, every seeded route
  carries an `auth` value, and on an `oauth` route the fake calls a configured
  `M05.request_token_refresh`, drops its cached credential and retries once on `refreshed`, and
  calls `M05.report_connection_needs_attention` once on `already_asked` or a second 401, then
  refuses every later request on the connection. So `broker.connection_needs_attention` is now
  reachable **through the rule** and not only through `fail_next`, and a scripted 401 on an
  `api_key` route comes back to the caller untouched.
- There is no fake remote backend on the factory path: oaf-kernel#21 drops `FakeRemoteBackend`; it returns with
  phase 6 (ruled 2026-11-03 (run-ahead), oaf-kernel#21).
- **Workspace snapshots** (amended 2026-11-18, oaf-kernel#175): the fake's workspace is a mapping of
  path to bytes (`fake.write_workspace(box_id, files)`, `fake.workspace(box_id)`); `snapshot_workspace`
  quiesces the box (later writes refused, `attach_box` skips it) and stores the workspace through a
  configured M18 `store_file` (without one, `box.snapshot_failed`); `start_box` restores only through
  that M18's `get_file`, `issue_download_link` and a fetch of the link, keeping no copy, and refuses a file
  of another run or tenant, a deleted or expired file, or a digest mismatch (`box.start_failed`, before
  any mint).
- **Model limits** (amended 2026-11-18, oaf-kernel#179): `FakeBroker.open_run` takes the run's
  `max_steps` and `model_calls_used` and counts from the latter; it reads no body, so **every** call on a
  provider route is a step (stricter than section 3, never looser), and `broker.model_not_pinned` is
  reachable only through `fail_next`. `FakeRunner.start_box` refuses an engine box with no
  `model_calls_used` (`box.start_failed`). **Per input** (amended 2026-11-26, oaf-runner#94):
  `FakeBroker.open_run` also takes `input_seq` and applies section 3's per-input rule for a reopen, and
  `FakeBroker.begin_input(run_id, input_seq, model_calls_used)` applies the reopen rule;
  `FakeRunner.begin_input` checks the box and its fencing as section 2 says and then calls it.
  `FakeRunner.start_box` refuses an `input_seq` with no `engine_spec` (`box.start_failed`).
- **A system box's free routes** (amended 2026-11-20, OpenAgenticFramework#379): `FakeRunner.start_box`
  applies the `credential_free_hosts` rules of section 2 (`box.start_failed`); `FakeBroker` takes
  scripted upstream responses per URL (status, headers, body size, delay) and applies every cap of
  section 3 *A system box's free routes* to them, with the cap values as constructor arguments that
  default to the contract's (25 MiB, 30 s, 5 redirects), so a test need not send 25 MiB or wait 30 s.
- **Mail routes** (amended 2026-11-20, OpenAgenticFramework#382): `FakeBroker.add_mail_route(route,
  protocol, host, port, tls, username, sender, mailboxes)` and an in-memory **stub** mail server
  (`fake.mail_stub`) holding messages per mailbox, which is what the four requests read and write;
  no socket and no TLS. It applies the route's refusals — a host outside `secret_hosts` or refused
  by the configured address check, a `(port, tls)` pair outside the three, a mailbox the route does
  not list, a value or send body outside the grammar, and each cap — and it **records what it would
  send** upstream, including the credential it would place, so a caller can assert the mailbox
  password reaches neither the box side nor any response it returns. The stub never returns the
  password, and `broker.upstream_unreachable` on a mail route is reachable only through
  `fail_next`.
- **Error injection:** `fake.fail_next(operation_name, code)` for any code in section 5;
  `fake.runner_check_problems([...])` sets what `runner_check` reports (e.g. `docker_unreachable`).

## 7. Contract tests

Backend suite (fake, Docker; later remote and Kubernetes):
`test_box_cannot_reach_platform_database`, `test_box_cannot_reach_internal_listener`,
`test_box_cannot_reach_another_tenants_box`, `test_box_cannot_reach_host`,
`test_box_has_no_route_except_broker`, `test_box_runs_unprivileged_without_net_raw`,
`test_box_has_no_host_mounts_or_privileged_mode`, `test_box_destroyed_when_run_ends`,
`test_sweeper_removes_box_with_stale_claim`, `test_no_orphan_box_after_platform_restart`,
`test_workflow_box_code_container_has_no_tokens_and_no_network`,
`test_limits_applied_and_capped_at_installation_maximum`.

Broker suite: `test_brokered_call_reaches_service_with_secret_absent_from_box`,
`test_unbound_destination_refused_403`, `test_missing_or_forged_token_refused_401`,
`test_token_refused_after_run_end`, `test_token_refused_from_other_source`,
`test_token_refused_until_binding_recorded`, `test_connect_and_absolute_form_refused_by_broker_403`,
`test_path_traversal_refused`, `test_credential_headers_stripped_case_insensitive_with_duplicates`,
`test_response_headers_filtered_by_allowlist`, `test_injected_value_echo_redacted`,
`test_streaming_passes_without_buffering`, `test_usage_recorded_with_model_that_answered`,
`test_max_spend_refuses_next_call`,
`test_max_steps_counts_from_the_model_calls_the_run_already_used` (amended 2026-11-18, oaf-kernel#179),
`test_max_steps_restarts_per_input_only_through_begin_input`,
`test_box_cannot_reset_its_own_step_count`,
`test_a_reopen_mid_input_keeps_that_inputs_count` (amended 2026-11-26, oaf-runner#94),
`test_unauthenticated_request_refused_before_body`,
`test_added_latency_within_budget_cache_hit_and_miss`,
`test_broker_refuses_internal_upstream_after_dns_and_redirect` (R18: private, loopback, link-local,
metadata and platform-internal targets, a name that resolves to one, a second DNS answer that
rebinds, and a redirect to one), `test_broker_never_follows_redirects`,
`test_operator_allowlist_admits_only_the_listed_target`,
`test_allowlist_entry_for_tenant_a_refuses_tenant_b` (R30, N-I5),
`test_allowlist_entry_for_one_route_kind_refuses_another` (R30),
`test_ipv4_embedded_in_ipv6_checked_as_ipv4` (minor m-3),
`test_provider_key_fetched_per_request_and_refused_outside_run_scope` (R22),
`test_dead_run_hash_refused_with_run_ended`, `test_stop_box_drains_in_flight_calls_and_records_usage`,
`test_system_box_credential_free_host_admitted`, `test_system_box_unlisted_host_refused`,
`test_system_box_free_route_refuses_any_method_but_get`,
`test_system_box_free_route_response_over_25_mib_refused`,
`test_system_box_free_route_times_out_after_30_s`,
`test_system_box_free_route_follows_five_redirects_each_rechecked`,
`test_system_box_free_route_refuses_a_redirect_to_an_unlisted_or_private_host`,
`test_system_box_free_route_refuses_a_sixth_redirect`,
`test_credential_free_hosts_refused_on_another_box_kind_or_as_a_bad_name` (amended 2026-11-20,
OpenAgenticFramework#379),
`test_broker_cache_dropped_on_secret_deleted`, `test_usage_recorded_with_trusted_version_ref_from_grant`.
`test_fake_broker_refuses_each_case_with_its_status_and_code_before_body_or_upstream` (ruled 2026-11-03 (run-ahead), oaf-kernel#21),
`test_fake_broker_refuses_in_the_section_3_order` (ruled 2026-11-03 (run-ahead), review round 1),
`test_fake_broker_redacts_echoed_secret` (ruled 2026-11-03 (run-ahead), review round 1),
`test_fake_broker_refuses_token_with_no_recorded_binding` (ruled 2026-11-03 (run-ahead), oaf-kernel#21),
`test_fake_broker_strips_credential_headers_before_injecting` (ruled 2026-11-03 (run-ahead), oaf-kernel#21),
`test_fake_broker_returns_redirects_unfollowed` (ruled 2026-11-03 (run-ahead), oaf-kernel#21),
`test_fake_broker_unreachable_and_max_spend_only_via_fail_next` (ruled 2026-11-03 (run-ahead),
oaf-kernel#21; renamed 2026-11-20, oaf-runner#5, which takes `broker.connection_needs_attention` off
that list — the fake reaches it through the 401 rule from phase 3).

The 401 rule on a connection route (amended 2026-11-20, oaf-runner#5), in the Broker suite:
`test_oauth_route_401_asks_one_refresh_and_retries_once`,
`test_api_key_route_401_is_an_ordinary_answer` (the negative control of the whole rule: the same
scripted 401 on the other value of `auth` changes nothing and marks nothing),
`test_oauth_route_401_after_a_refresh_marks_needs_attention_and_refuses_409`,
`test_oauth_route_refresh_failure_refuses_409_and_reports_nothing`,
`test_marked_connection_refuses_every_later_call_in_the_run_before_upstream`,
`test_one_refresh_and_one_report_per_connection_per_run_however_many_401s`,
`test_oversize_body_on_an_oauth_route_is_not_retried_and_marks_nothing`.

Platform-side fetches: `test_proxy_fetch_serves_key_test_post_under_session_and_api_key` (M04, phase 1),
`test_proxy_fetch_serves_webhook_delivery_post_under_job` (M12, phase 5),
`test_proxy_fetch_oauth_exchange_mode_without_credential_only_from_oaf_api_post_no_redirect` (R28),
`test_proxy_fetch_drops_credentials_on_cross_origin_redirect` (minor m-4).

Credential order: `test_injection_requires_enters_the_box_marking`,
`test_injected_secret_absent_from_every_log`, `test_minted_credential_expires_within_one_hour`.

Remote runners: `test_registration_token_single_use_and_expires`,
`test_runner_and_tenant_taken_from_token_row`, `test_revoked_runner_refused_on_next_request`,
`test_unrecorded_fingerprint_refused`, `test_renewal_only_with_current_certificate`,
`test_tenant_runner_never_gets_other_tenant_job`, `test_installation_group_admits_tenant_and_definition`,
`test_labels_subset_match_and_reported_labels_not_adopted`, `test_job_with_injected_connection_never_assigned_remote`,
`test_silent_runner_offline_within_a_minute`, `test_stale_lease_gets_409`,
`test_token_accepted_only_on_its_runner_channel`, `test_ephemeral_runner_revoked_after_one_job`,
`test_old_runner_refused_new_jobs`, `test_runner_bound_run_credential_refused_off_its_channel` (fix I10),
`test_operator_runner_list_has_no_tenant_run_ids`.

Health: `test_runner_check_reports_docker_unreachable`, `test_capacity_has_no_tenant_data`.

Workspace snapshots (phase 3; amended 2026-11-18, oaf-kernel#175):
`test_workspace_snapshot_is_a_file_of_the_run_restored_in_a_fresh_box`,
`test_workspace_snapshot_refused_for_another_tenant_a_stopped_box_or_a_stale_claim`,
`test_workspace_snapshot_of_another_run_or_digest_is_not_restored`,
`test_workspace_snapshot_quiesces_the_box_so_no_later_write_is_lost`,
`test_workspace_restore_reads_m18_every_time` (the last two amended 2026-11-18, oaf-kernel#178 review round 1),
`test_failed_snapshot_store_resumes_the_box`, `test_workspace_snapshot_expires_with_its_run` (review
round 2).

Teardown without a run credential: `test_sweeper_claims_rows_without_tenant_data`,
`test_suspended_tenant_boxes_destroyed_by_sweeper`, `test_lifecycle_definer_takes_tenant_from_event_row`.
Labels: `test_check_runner_labels_reports_unserved_labels`.

Rulings: `test_broker_token_issued_by_m1_and_not_stored_by_m10` (R1),
`test_usage_recorded_with_forwarded_run_hash` (R2), `test_route_table_built_from_m4_and_m5_routes` (R3),
`test_proxy_fetch_refuses_private_loopback_link_local_and_internal_ranges_and_redirects_to_them` (R8, R18),
`test_proxy_fetch_connects_only_to_the_checked_address` (R18: no rebinding),
`test_proxy_fetch_refused_and_unreachable_answer_the_same_error` (R18).

Egress allowlist definers (A143, A144; ruled 2026-11-03 (security check)): `test_replace_egress_allowlist_refused_for_non_operator_session_job_run_and_no_credential` (negative control: each refused 42501, the list unchanged), `test_replace_egress_allowlist_refuses_entry_overlapping_platform_network_or_metadata_address_and_writes_nothing` (negative control: a CIDR overlapping a row of `egress_platform_networks`, one containing `169.254.169.254`, each in a list with valid entries, leaves the old list in place), `test_replace_egress_allowlist_refuses_bad_shape_port_public_range_and_embedded_ipv4_and_writes_nothing`, `test_egress_allowlist_entries_refused_for_non_operator`, `test_worker_selects_only_target_port_tenants_route_kinds_and_writes_nothing` (`oaf_worker` refused on `reason`, `created_by`, `created_at` and every `INSERT`, `UPDATE` and `DELETE`), `test_egress_writer_is_nologin_nobypassrls_owns_only_a143_a144_and_holds_only_its_grants`, `test_runner_refuses_to_start_when_platform_networks_differ_from_the_table`, `test_egress_allowlist_change_and_its_installation_audit_commit_together`.

**`oauth_exchange`** (amended 2026-11-19, oaf-kernel#185), suite `M10OAuthExchangeSuite`; it carries
`test_proxy_fetch_oauth_exchange_mode_without_credential_only_from_oaf_api_post_no_redirect`, split by
rule: `test_oauth_exchange_posts_once_to_the_token_endpoint_with_no_credential`,
`test_oauth_exchange_refuses_any_caller_but_api`, `test_oauth_exchange_follows_no_redirect`,
`test_oauth_exchange_is_audited_before_anything_is_sent`,
`test_oauth_exchange_admits_a_private_endpoint_only_by_an_installation_wide_oauth_entry`,
`test_oauth_exchange_request_is_post_https_and_two_headers_only`. The adapter's refusal of a forwarded
credential is the kernel's own, measured on the wire in the kernel's listener tests.

**The token refresh** (amended 2026-11-19, oaf-kernel#187), suite `M10OAuthRefreshFetchSuite`:
`test_oauth_refresh_fetch_posts_once_under_the_refresh_jobs_credential`,
`test_oauth_refresh_fetch_only_from_api_under_a_job_credential`,
`test_oauth_refresh_fetch_follows_no_redirect`,
`test_oauth_refresh_fetch_admits_a_private_endpoint_only_by_its_tenants_or_an_installation_wide_oauth_entry`,
`test_oauth_refresh_fetch_is_a_post_and_never_shows_its_form`. **Broker suite**, the `{id}`
placeholder: `test_connection_route_id_placeholder_admits_one_bounded_segment_only`.

**Chat delivery** (amended 2026-11-19, oaf-kernel#231), suite `M10ChatDeliveryFetchSuite`:
`test_chat_delivery_fetch_served_from_api_under_a_run_credential`,
`test_chat_delivery_fetch_refused_from_any_other_service_or_credential_kind` (`triggers` under `run`;
`api` under `session`, `api_key` and `job`: each `egress.unreachable`, nothing sent),
`test_chat_delivery_fetch_admits_a_private_server_only_by_the_runs_tenant_or_an_installation_wide_chat_delivery_entry`,
`test_chat_delivery_fetch_drops_the_token_on_a_cross_origin_redirect`.

**MCP routes** (amended 2026-11-19, oaf-runner#86), **Broker suite**:
`test_mcp_route_admits_only_post_to_the_registered_endpoint`,
`test_mcp_route_admits_initialize_initialized_tools_list_and_ping_without_a_pin`,
`test_mcp_route_admits_tools_call_only_for_a_pinned_tool_segment` (negative control: the same call
under the published name `Get-Issue` of a tool pinned as `get_issue`, and under another server's
segment, each `broker.path_refused`),
`test_mcp_route_refuses_a_batch_an_encoded_body_and_an_unparsable_body_as_request_form`,
`test_mcp_route_refuses_every_other_method_as_path_refused`,
`test_mcp_route_refusal_forwards_nothing_injects_no_secret_and_logs_no_params`.

**Mail routes** (amended 2026-11-20, OpenAgenticFramework#382), **Broker suite**:
`test_mail_route_reads_and_sends_through_the_broker_against_a_stub` (the issue's done-when: a list,
a fetch, a `seen` and a send, each against the stub mail server),
`test_mail_route_password_never_reaches_the_box_or_a_response` (the box side's requests and every
returned header and body scanned for the raw secret and its `AUTH PLAIN` `base64` form, with a
password holding a quote and a backslash),
`test_mail_route_refuses_a_host_outside_secret_hosts_or_the_address_check` (negative control: a
host the connection does not list, and a listed host resolving to a platform-internal address with
no allowlist entry, each `broker.upstream_refused` with nothing sent),
`test_mail_route_refuses_a_port_or_tls_pair_it_does_not_admit_and_never_falls_back_to_plaintext`
(negative control: `143`, `25`, `starttls` on `993`, and `587` whose upstream omits `STARTTLS`),
`test_mail_route_refuses_a_mailbox_the_route_does_not_list`,
`test_mail_route_refuses_a_value_or_send_body_outside_the_grammar_and_a_message_over_the_cap`
(negative control: a `from` the connection does not own, a `Bcc` header, 21 recipients, an
over-long `query`, a `subject` holding `CRLF`, a message over 10 MiB in each direction, and a stub
that reports a small `RFC822.SIZE` and streams past the cap),
`test_mail_route_read_uses_peek_and_only_the_seen_request_sets_a_flag`,
`test_mail_route_takes_no_step_no_spend_and_logs_no_mailbox_or_subject`.

**Box start across M05 and M18** (amended 2026-11-19, oaf-kernel#185 review round 1), suite
`RunnerBoxStartSuite`: `test_box_start_mounts_fetches_and_verifies_each_pinned_package` — under the
run's credential, `M05.package_mounts` for the run's pins, every object each mount names fetched from
`M18.get_installation_object_for_run` in chunks and checked against its digest and handle, then the
archive verified by the kernel verifier against `M05.get_trust_policy`. Run against the fakes and, in
`oaf-api`, both listeners as service `runner`.

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | The address check and `proxy_fetch` (session and api_key, methods incl. POST) for M04's provider key tests and model listings (R18; M04 phase 1), with the egress allowlist so an operator can admit an on-premises Ollama. Runs in `oaf-runner` from the start; nothing else of M10 is needed in phase 1 |
| 2 | Fake and fake broker first. Backend-neutral interface; Docker backend; `proxy_fetch` under `job` credentials for the sample watcher (R8, R18), the egress allowlist; the maintenance sweeper; per-run networks; the box sweeper; platform images built in CI; the box agent (`oaf-box`, P2-AG43); the broker with header injection, refusals, stripping and the budget, its API relay (P2-G4), and usage of record through `M04.record_usage` (P2-G24); injected secrets ("enters the box"); `runner_check` for first-run step 6; `capacity` for M13; the in-memory fake backend passing the backend suite (the fake remote backend is dropped, phase 6; ruled 2026-11-03 (run-ahead), oaf-kernel#21) |
| 2 (slice 2) | Amended 2026-11-11, S10-3: connection routes in the broker through `ConnectionRoutes.connection_route` with route templates, exact `(method, path, query)` allowlists, `inject_encoding`, the `git-receive-pack` ref check and the `Content-Encoding` refusal; `Limits.workspace_mb` and the `/w` tmpfs. Brokered delivery only; minted and injected connections stay phase 3 |
| 2 (slices 3 and 4) | Amended 2026-11-12, S30-6: connection-route allowlist paths may carry the `{number}` placeholder, matched per request through the kernel matcher; the push ref check follows the new `run_branch` (M07, S30-4). Everything else stays phase 3 |
| 3 | Mail routes in the broker (`mail_read` and `mail_send`, the three endpoint pairs, the caps and the stub-backed suite; amended 2026-11-20, OpenAgenticFramework#382); Engine A and minimal-engine images; minted credentials in boxes; the running cost and max spend (usage recording starts in phase 2, P2-G24); SigV4 injection for Bedrock; extension package mounts and the trust root; the broker load test with many concurrent streaming boxes (ADR 0019 Consequences) |
| 4 | The two-container workflow box (ADR 0004); the fork-bomb test on the Docker backend and the fake remote backend now, on the Kubernetes backend in phase 6, where that backend is built (P4S-28, phase 4 plan Gap G10; carried by P6-4) |
| 5 | The disposable cluster probe runs the phase 2 isolation and broker tests on plain pods (ADR 0012), including `test_broker_refuses_internal_upstream_after_dns_and_redirect` against the cluster's own service and metadata addresses |
| 6 | Remote runners: registration, gateway, poll, heartbeat, renewal, fencing, labels, groups, ephemeral, self-update (ADRs 0017, 0022); the runners screens; the Kubernetes backend and its NetworkPolicy, DNS rule and encrypted hop |

## Handed to

- **The runner CA key and certificate signing**: M3 (ADR 0017 point 2).
- **Refusing "enters the box" connections for remote targets at publish**: M6 and M8 (ADR 0017 point
  12); the claim-time refusal stays here.
- **Platform health screens** (runner capacity, failing boxes): M13, reading `capacity`.
- **First-run step 6 screen**: M17, calling `runner_check`.
- **"Connection needs attention" alerts**: M13 (6.3); the broker only refuses the call.
- **Minting a fresh token mid-run for a box** (6.3 "secrets that expire during a run"): M3's endpoint,
  called with the run token.

## Open questions

2. ~~**Run token delivery to the box.**~~ **Resolved 2026-11-03 (P2-G4):** a tmpfs file
   `/run/oaf/run_token` (`0400`), never an environment variable; `BoxSpec.run_token` is the one channel
   allowed to carry the bearer value between services, masked and never logged; the box reaches the API
   through the broker container's API relay (`:8081`). Section 2 *Boxes* and section 3 *The broker*.
5. ~~**`attach_box` semantics**~~ **Resolved 2026-11-03 (P2-G17):** the live box only at the current
   claim's fencing and running; otherwise `None` and a fresh box (section 2 *Boxes*).
6. ~~**Network-per-run cost**~~ **Resolved 2026-11-03 (P2-G16):** subnets from `OAF_BOX_SUBNET_POOL`
   (default `172.30.0.0/16` in `/28`s), measured in phase 2 Task 2; `capacity()` reports the measured
   bound.
7. **Native macOS jobs** and **TLS-intercepting proxies** on runner networks are open (ADRs 0017, 0022).

Owners: 7 — M10 at phase 6 start (2, 5 and 6 resolved at phase 2 start).

**Resolved in the cross-check (2026-10-29):** who issues the broker token (was OQ 1) — ruling R1, M1;
`admitted_tenants` (was OQ 4) — ruling R9, explicit allowlist; non-run event transport (was OQ 8) —
ruling R10.

**Resolved in fix round 1 (2026-10-29):** the credential-free route kind (was OQ 3) — accepted: a
builder's allowed hosts (6.10, per agent or workflow) become `credential_free` routes, checked at publish
by M06/M08 and on the resolved address by the broker on every connection, with an operator allowlist for
on-premises targets (ruling R18); provider keys per request through
`M03.credential_for_broker_provider` (ruling R22); teardown without a run credential is maintenance
through M10's own definers; remote run credentials bound to the runner id; the operator runner list
shows no tenant run.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A37 (`oaf.consume_runner_registration(text)`), A38 (`oaf.assign_remote_job(uuid)`), A75
  (`oaf.bind_run_credential(uuid, text)`, with M1), A86–A88 (`m10_runner.on_tenant_lifecycle(uuid)`,
  `claim_box_sweep(int)`, `complete_box_sweep(uuid)`); A143–A144 (`m10_runner.replace_egress_allowlist(jsonb)`,
  `m10_runner.egress_allowlist_entries()`, owner `oaf_egress_writer`; RA1; ruled 2026-11-03 (security check), oaf-runner#18);
  A181–A185 (`m10_runner.authenticate_runner(uuid, text)`, `renew_runner_certificate(uuid, text, text, timestamptz)`,
  `take_remote_job(uuid, int, text, text[])`, `renew_runner_leases(uuid, jsonb)`, `forward_grant(uuid, uuid)`,
  owner `oaf_runner_gateway`; glue#42).
- **C:** C2 (the broker token, R1), C7 (the route table, R3), C22 (operator endpoints under
  `/v1/operator/…`), C8 (the forwarded run hash, R2), C29
  (provider keys per request, R22), C41 (`credential_free` routes), C42 (the address check and the
  operator egress allowlist, R18), C50 (run credentials bound to a remote runner's channel); fix round 2:
  C57 (`proxy_fetch` mode `oauth_exchange`, R28), C59 (allowlist entries per tenant and route kind, R30),
  C66 (embedded IPv4 and cross-origin redirects); phase 6: C89 (box-route kind `minted`, the git ref
  check, and `proxy_fetch`'s `run` credential and `mint` route kind; G1, G3 and G5); C102 (the MCP
  route's method set and `tools/call` tool-name rule, oaf-runner#86); C103 (the broker's OAuth 401
  rule, `UpstreamRoute.auth` and the two M05 calls it makes, oaf-runner#5); C104 (the `mail` route kind,
  OpenAgenticFramework#382); remote runners: C105 (the gateway messages, the forward paths, the five
  `m10_runner` definers and the assignment rule in order) and C107 (a run waiting for a runner, with
  M09). M10 admits no `job`
  credential (C5).

## Amendments (2026-11-03, run-ahead)

1. Remote runners are out of the factory path: oaf-kernel#21 drops `FakeRemoteBackend`, the `RemoteRunners` Protocol and its models, and the `runner.*` and `runner_group.*` codes; `RunnerBackend` stays as the seam; `box.injection_refused_remote` stays and the fake raises it when `runner_group_id` or `runner_labels` is set; remote-runner types return with phase 6 (oaf-kernel#39's trimmed part). Supersedes the phase 2 fake remote backend; ruled 2026-11-03 (run-ahead), oaf-kernel#21.
2. Field rules for `ConnectionRef`, `RunnerProblem`, `NetworkHandle`, `BackendBox`, `ResolvedBoxSpec`, `RunnerCapacity` and `Limits`, the frozen and `extra="forbid"` model settings, the fake's constructor-argument defaults, and the `BoxStatus`, `BoxState` and `BoxBackend` literals are fixed in section 2; the fake module is `oaf_kernel.fakes.m10_runner`, superseding `fakes.m10`; ruled 2026-11-03 (run-ahead), oaf-kernel#21.
3. `BoxState`, `PackagePin` and `ToolPin` live in M09's kernel module and are imported by M10, never redefined; `BoxStateReporter` and `ClaimCheck` are local callable aliases until oaf-kernel#20 lands; ruled 2026-11-03 (run-ahead), oaf-kernel#20.
4. Section 3, the broker: every refusal is made before a body is read or an upstream contacted, each with its
   section 5 status and `oaf-broker:` message; a token with no recorded binding is refused 403; ruled 2026-11-03
   (run-ahead), oaf-kernel#21.
5. Sections 3 and 6: credential headers (including `Cookie`) are stripped case-insensitively, duplicates included,
   before the route's secret is injected; redirects are returned, never followed; response headers pass an
   allowlist; ruled 2026-11-03 (run-ahead), oaf-kernel#21.
6. Section 6: in `FakeBroker`, max spend, `broker.connection_needs_attention` and `broker.upstream_unreachable`
   are reachable through `fail_next` only until phase 3; ruled 2026-11-03 (run-ahead), oaf-kernel#21.
7. Review round 1: broker refusal order (token, run ended, source, request form, destination, path and method); an unbound token answers `broker.token_invalid` (401); the response-header allowlist is fixed; the route's injection header is stripped and injection replaces; `FakeBroker` redacts an echoed secret; header size folds into `broker.request_form_refused` and `broker.rate_limited` (429) is added to section 5; ruled 2026-11-03 (run-ahead), review round 1.
8. **The egress allowlist's owner role and definers** (sections 1, 2 and 7; OpenAgenticFramework#149): RA1's `oaf_egress_writer` and `m10_runner.replace_egress_allowlist(jsonb)` get their contract row and list A number (A143), with the full grant list; the platform-network and metadata overlap refusal (RA2) moves inside the definer, which reads the new installation table `egress_platform_networks`; `getEgressAllowlist` reads through A144; `oaf_worker`'s `SELECT` is limited to `(target, port, tenants, route_kinds)`; the audit is written by `oaf-runner` in the definer's transaction. Supersedes RA1's table-wide `SELECT` for `oaf_worker` and its note that the row is owed by oaf-runner#18; ruled 2026-11-03 (security check).

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. Section 3: the broker container's **API relay** (`:8081`, `/v1/…` only, no credential added, the
   broker token refused, every platform-only `OAF-*` header stripped, with a test that a box-set
   `OAF-On-Behalf-Of` never reaches the gateway); section 2: the run token on a tmpfs file; OQ 2 closed (P2-G4).
2. Section 3 *The box agent*: owned by M10, code in `oaf-box` (P2-AG43; architecture section 1).
3. Section 2: `attach_box` semantics, OQ 5 closed (P2-G17); per-run subnet pool, OQ 6 closed (P2-G16);
   the ten runner-check problem codes and their texts (P2-G21).
4. Sections 3 and 8: usage recording in phase 2, the running cost and max spend in phase 3 (P2-G24).
5. Audit from `oaf-runner` is written over the internal listener after commit, keyed and retried
   (M13 OQ 1, P2-G10).

## Slice amendments (2026-11-08, S0)

Written by OpenAgenticFramework#245 for the thin slice, ahead of phase 3 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Thin slice*.

1. Section 2: `BoxSpec.engine_spec` and its delivery to `/run/oaf/spec.json` (S0-1).

## Slice 2 amendments (2026-11-11, S10)

Written by OpenAgenticFramework#253 for slice 2, ahead of phase 3 Task 0 and phase 6 Task 0; each
ruling's wording is in [`../rulings.md`](../rulings.md) *Slice 2*.

1. Section 2: `Limits.workspace_mb`, the `/w` tmpfs, and connection route names
   `<connection_id>.<template>` (S10-3).
2. Section 3 *The broker*: `ConnectionRoutes.connection_route` with a route template,
   `UpstreamRoute.inject_encoding`, exact allowlists, the `git-receive-pack` ref check and the
   `Content-Encoding` refusal (S10-3).
3. Section 5: `broker.git_ref_refused` (S10-7).
4. Section 8: the slice 2 subset.

## Slices 3 and 4 amendments (2026-11-12, S30)

Written by OpenAgenticFramework#267 for slices 3 and 4, ahead of phase 6 Task 0; each ruling's wording
is in [`../rulings.md`](../rulings.md) *Slices 3 and 4*.

1. Section 3 *Connection routes in slice 2*: the `{number}` placeholder in an exact allowlist entry,
   matched per request on the raw path through the kernel matcher (S30-6).
2. Section 8: the slices 3 and 4 subset.

## Phase 6 amendments (2026-11-13, P6)

Written by [glue#91](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/91) from the
phase 6 plan's Gaps section, for the build-now subset. Rulings G1, G3 and G5; README entry C89. The
remote-runner protocol models, the five `m10_runner` gateway definers, the runner CA and the Kubernetes
backend's `runner_check` codes are **not** here: they belong to the remote-runner and Kubernetes
amendments, which moved out of this task and are still owed. No error code is added — the one this work
needs, `broker.git_ref_refused`, is already in section 5.

1. **Box-route kind `minted`** (sections 1, 2; G1, C89). `box_routes.kind` gains **`minted`** beside
   `header`, `sign_sigv4` and `credential_free`. On a `minted` route the broker holds no stored
   credential at all: it calls
   `M03.mint_for_run(ctx, connection_id, MintScope(repository))` — the repository being the run's
   binding (M09 `git_binding`) — and injects the token it gets back:

   - `Authorization: Bearer <token>` on a `github_api` route;
   - `Authorization: Basic base64("x-access-token:<token>")` on a `github_git` route, which is the
     `basic_x_access_token` encoding `github_token` already uses.

   **It caches the token until 5 minutes before the token's own expiry, and never past it.** An
   installation token lives at most an hour, so the margin is what keeps a long step from presenting one
   that expires mid-request; the rule is stated as a floor on freshness, not as a fixed TTL, because the
   expiry comes from GitHub and not from us. The existing stripping rule is unchanged: the box's own
   `Authorization` never reaches an upstream, and injection replaces rather than appends.

2. **The push check, at the broker** (section 2 *Routes*; G5, C89). On
   `POST /{repository}.git/git-receive-pack` the broker reads the ref update lines and admits a request
   only when **every** ref it updates is under `RouteSpec.scope.branch_prefix` (default `oaf/`) and
   **none** is a deletion. Anything else is **`broker.git_ref_refused`** (403, already in section 5).

   This is the third of the three no-force-push layers and the only one inside the platform: the token's
   permissions are the first, the target repository's ruleset is the second. It is here because it is the
   only one the factory cannot be talked out of — a box that asks for a deletion is refused by the thing
   carrying its credential, not by the remote's configuration.

3. **`proxy_fetch` admits the mint exchange** (section 2; G3, C89). Two additive widenings, both named
   so the allowlist can talk about them:

   - the **`run`** credential kind is admitted on `proxy_fetch`, **from `oaf-api` only**, so M3 can make
     the App token exchange under the run's credential;
   - route kind **`mint`**, **`POST` only, and no redirect is followed** — not even the five
     `proxy_fetch` otherwise allows, because a redirect on a token exchange would send the App JWT
     somewhere the allowlist never approved.

   `egress_allowlist.route_kinds` therefore gains `mint` to its vocabulary beside `provider`,
   `connection`, `credential_free` and the caller kinds. That is the cost the ruling names: one more
   route kind to carry, in exchange for R18 staying whole — every platform-side fetch of a
   tenant-supplied address still goes through this one door.

## Phase 2 amendments (2026-11-16, oaf-runner#4)

Records what the phase 2 broker task needs on the wire, from decisions already taken; the body text
above is fixed in place to match. Raised by
[oaf-runner#4](https://github.com/OpenAgenticFramework/oaf-runner/issues/4).

1. **`proxy_fetch` admits M11's watcher polls** (section 2, *Platform-side fetches* and *`proxy_fetch`
   in phase 1*: `FetchRouteKind`, rule 10, the declaration and its table). Already decided: section 2
   names `oaf-triggers` (M11) as a caller under `job` for watcher polls, section 8's phase 2 row
   delivers "`proxy_fetch` under `job` credentials for the sample watcher (R8, R18)", section 1's
   allowlist vocabulary already holds `watcher`, and the phase 2 plan's Task 2b produces "`proxy_fetch`
   under `job` for `oaf-triggers` (route kind `watcher`)". The phase 1 declaration had not been widened
   to say so. Additive, as that subsection foresaw (ADR 0020 point 7): `FetchRouteKind` gains
   `watcher`; the operation's callers gain `triggers` and its kinds gain `job`; rule 10 pairs each
   route kind with its owning caller and that caller's kinds, so `key_test` stays `api` under
   `session` or `api_key`, and `watcher` is `triggers` under `job` only. Nothing else changes: the
   methods, request and fetch rules, limits, the single `egress.unreachable` error and the allowlist
   check by route kind and tenant (R30) are phase 1's. No M10 table admits `job` (C5): a watcher's
   fetch reads and writes no M10 row.

## Amendments (2026-11-16, oaf-runner#54)

Records what oaf-runner#54 built and ruled; the body text above is fixed in place.

1. **Way 3 delivery** (section 2 `start_box` rules). The injected secret's path is
   `/run/oaf/injected.<connection_id>.json`, mode `0400`, owned by the box user, written before
   `spec.json`; M3 is asked before anything exists, and M3's three injection refusals are `start_box`'s
   answer unchanged (rulings 1 to 3).
2. **A call that reached the provider without an answer is recorded** (section 3 *Usage of record*):
   `status` `error`, `answered_model` and every token count null, since M4 types an unknown count as null
   and `UsageRecordIn` has no outcome field beyond `status` (review round 1, ruling 1).

## Amendments (2026-11-16, oaf-api#406)

1. **The sweeper and the tenancy consumer run as `oaf_runner_maintenance`** (section 2 *The box sweeper
   and lost boxes*; README A86 to A88). Migration `0004_maintenance_login` (oaf-runner#56) grants it
   `EXECUTE` on those three definers and the live-row check, and each body refuses any other
   `session_user`. Coordinator ruling on OpenAgenticFramework#71.

## Amendments (2026-11-18, oaf-kernel#175)

Phase 3 Task 5c (oaf-orchestrator#7) pauses a long-lived run to a workspace snapshot, which section 2
named ("snapshot to M18, box destroyed") without an operation to take it.

1. **`snapshot_workspace`** (section 2 `Boxes`, *Workspace*, the internal declaration): one operation
   M9 calls with the claim's run credential before `stop_box`, answering `WorkspaceSnapshot(file_id,
   digest)` for an M18 file owned by the run. Not deduplicated, for `stop_box`'s reason.
2. **`BoxSpec.workspace_snapshot`** (section 2 *Models*, *Workspace*): `start_box` restores a snapshot of
   the same run, digest checked, before the engine starts. Without it the snapshot could not be used.
3. **`box.snapshot_failed`** (section 5, 503): the store failed. No existing code meant that.
4. **Depends on** gains `M18.store_file` and `M18.issue_download_link`, under the run's credential.
5. **Section 6** states the fake's behaviour, and **section 7** gains three names.
6. **Quiesced before capture; restored from M18 every time** (oaf-kernel#178 review round 1, section 2
   *Workspace*). `snapshot_workspace` stops the box's processes before it captures, and the box is then
   only snapshotted again or stopped. A restore asks M18 each time (`get_file`: stored, owned by the run,
   not expired), so a deleted or expired file is refused and a restarted runner restores. *Depends on*
   gains `M18.get_file`. Section 7 gains two names.
7. **A failed store resumes the box; the snapshot expires with its run** (oaf-kernel#178 review round 2).
   The call that quiesced a box un-quiesces it when the store fails. The file's expiry is the run's
   `retain_until`, derived by M18 from the owning run. Section 7 gains two names.

## Amendments (2026-11-18, oaf-kernel#179 and OpenAgenticFramework#340)

oaf-runner#64 makes the broker enforce `max_steps` and the pinned models per run, server-side, so a
process in the box that bypasses the engine's own step count cannot exceed the run's limit. Two things
were missing: a count that survives a box restart, and refusal codes an engine can tell apart.

1. **`BoxSpec.model_calls_used`** (section 2 *Models*; oaf-kernel#179): M9's count of the run's
   `run.llm_call.started` events at box start. Optional at the type, so every earlier spec still
   validates; required in practice: an engine box without it is `box.start_failed`.
2. **The broker reads two values from `engine_spec`** (section 2 *Engine spec delivery*): the step limit
   and the pinned models. The earlier sentence "M10 does not read or change it" is amended to "never
   changes it". No second carrier is added: M9 already writes both values there, and copying them into
   `BoxSpec` would give one value two places that could disagree.
3. **Model limits** (section 3): the pinned-model and step checks, their place in the refusal order, the
   count's start and its rule for a new box in the same broker.
4. **Two codes** (section 5, 403 each): `broker.max_steps_reached` and `broker.model_not_pinned`. An
   unpinned model gets its own code rather than `broker.destination_not_bound`: an engine must be able to
   tell "this model is not allowed" (a definition or engine defect, never a reason to fall back) from
   "this route is not bound". A step refusal had only `broker.run_ended` as a stand-in, which an engine
   cannot tell from a run that really ended. The engine mapping is M07's (`BROKER_LIMIT_CODES`).
5. **Section 6** states the fake's behaviour and **section 7** gains one name.
6. **What is still not covered.** M9's count holds only the calls an engine reported. Calls a bypassing
   process made without reporting them are counted by the broker that saw them and are lost when the
   run moves to another broker process. Closing that needs a count M10 keeps outside the broker process,
   which is not added here.

## Amendments (2026-11-18, oaf-kernel#181)

1. **The snapshot's M18 calls are M18's `FilesInternalV1`** (*Depends on*, section 2 *Workspace*):
   the store is `create_run_file` with the archive's exact size and a `PUT` of the upload link, and the
   restore reads `get_file`, then `issue_download_link` and a `GET` of the link. The runner sends both
   links from its own process to M18's origin. Every operation reaches only the caller's own run's
   files, so a claim's credential cannot store or read another run's snapshot.

## Amendments (2026-11-19, oaf-kernel#185)

oaf-runner#71 builds minted credentials, package mounts, credential-free routes and the core of
`oauth_exchange`, but the kernel declared no internal operation for the calls it needs, so production
refused minted connections (`box.start_failed`) and packages (`box.package_unavailable`), and
`oauth_exchange` could not be mounted.

1. **What `start_box` calls** (*Depends on*): `M03.mint_for_run` and `M03.revoke_minted`,
   `M05.package_mounts` and `M05.get_trust_policy`, and `M18.get_installation_object_for_run` in chunks,
   each through the callee's internal declaration under the claim's run credential (the trust policy with
   none). Each contract's own *Amendments (2026-11-19, oaf-kernel#185)* states its operation.
2. **The engine spec's third value** (section 2 *Engine spec delivery*): `allowed_hosts`, for
   credential-free routes `free.<host>`. The 2026-11-18 sentence "exactly two values" becomes three.
   `RouteBinding` cannot carry a route with neither a provider nor a connection, and M9 builds this field
   from the frozen definition, so it is read from the spec rather than added to `BoxSpec`. M07's
   `BoxRoute` gains no `free.` form here: the box gets no `OAF_ROUTE_FREE_*` setting from this amendment.
3. **`RunnerInternalV1.oauth_exchange`**: `OAuthExchangeRequest(flow_id, method="POST", token_url,
   headers, injected_headers, body)` answered with `OutboundResponse`. Caller `api` only; **no
   credential** (kinds none), so the adapter refuses a call that forwards one before the handler runs.
   `token_url` is an absolute `https` URL with no user information or fragment; `headers` carries only
   `content-type` and `accept`, `injected_headers` only `authorization` (`client_secret_basic`); the body
   is at most 64 KiB, and the listener's cap is 128 KiB. Not mutating, returns a secret (never logged,
   sent unmasked). Audited with `flow_id` before anything is sent; an audit that cannot be written sends
   nothing. One POST, the address check under route kind `oauth` with only `tenants: all` entries, no
   redirect (a 3xx is `egress.unreachable`, its `Location` neither followed nor returned). Every refusal
   and failure is `egress.unreachable`, with no details.
4. **Section 6**: `FakeOAuthExchange` holds every rule above, with scripted token endpoints.
   **Section 7** gains its suite (above).
5. **Box start end to end** (review round 1): `RunnerBoxStartSuite` holds M05 and M18 to each other, so a
   mount whose handles M18 cannot fetch, or whose objects do not verify, fails one test rather than
   passing both modules' own suites.

## Amendments (2026-11-19, oaf-kernel#187)

oaf-api#474 (OAuth connections and refresh) stopped at two M10 gaps: the OAuth kinds' routes need a
resource id in the path, which no per-request placeholder matched, and no `proxy_fetch` route kind
admitted the token refresh, so production answers 503 for it.

1. **The `{id}` placeholder** (section 3 *Connection routes in slice 2*, beside `{number}`): one raw
   path segment of 1 to 255 of `A-Z a-z 0-9 - _ . @`, never `.`, `..` or a segment holding `..`, never
   `/` or `%`. The broker matches it per request through `allowed_path_matches`, and a tool that fills
   an `{id}` from its input checks the value with the same `id_segment_valid` and answers
   `tool.input_invalid` before calling. A calendar id that needs percent-encoding (one holding `#` or
   `+`) is not reachable through `{id}`; it is refused, never decoded. An `allowed` path may hold
   `{id}` more than once. `{id}` is a placeholder only as a whole segment: inside a longer one
   (`/items/prefix{id}`) it is literal text, as it was before, so no existing entry changes meaning
   or is refused (review round 1).
2. **Route kind `oauth` for `proxy_fetch`** (rule 10): M05's token refresh, from service `api` under
   `job` only (`FETCH_ROUTE_OWNERS`); the refresh job's credential is bound to its row and its
   connection (oaf-api#474 ruling 2). The operation's callers and kinds, the union of the rows, do not
   change. `OutboundRequest` refuses any method but `POST` for this route kind at validation, and the
   callee sends it once and follows **no** redirect (`NO_REDIRECT_ROUTE_KINDS`): a 3xx is
   `egress.unreachable`, its `Location` neither followed nor returned, so the refresh token in the form
   reaches only the endpoint the caller named. Allowlist entries apply for route kind `oauth` and the
   credential's tenant (R30): that tenant's `oauth` entries and `tenants: all` ones. The client secret
   travels in `injected_headers` (`authorization`) or in the form, never in `headers`.
3. **`OutboundRequest.body` is not in the request's `repr`**, for every route kind. **No validation
   error of `OutboundRequest` or `OAuthExchangeRequest` carries input** (review round 1): hiding input
   from the error's text was not enough, since its `errors()` and `json()` still carried each error's
   input, which for a whole-request rule is the base64 body and the injected headers. Each error keeps
   its type, location and message; its input is `null`.
4. **Section 6**: `FakeOAuthExchange.proxy_fetch` serves the refresh over the same scripted endpoints
   and allowlist. **Section 7** gains the five refresh names and the broker's `{id}` name (above).
5. **What `oaf-runner` must add** with its pin bump: route a `proxy_fetch` whose route kind is in
   `NO_REDIRECT_ROUTE_KINDS` through its one-hop send (as `oauth_exchange` is) instead of the redirect
   loop, and a harness for `M10OAuthRefreshFetchSuite`. The owner check reads `FETCH_ROUTE_OWNERS`
   already, and the broker's path step already calls the kernel's `UpstreamRoute.admits` on the raw
   path, so `{id}` needs no broker change beyond running the new broker suite name.

## Amendments (2026-11-19, oaf-kernel#231)

oaf-kernel#231 (the Phase 4 exit check "approved from a chat message") stopped because M13's chat
delivery had no `proxy_fetch` route kind: oaf-api#509 has the Mattermost adapter and channels, and the
orchestrator could not ask M13 to notify across processes.

1. **Route kind `chat_delivery`** (section 2 *`proxy_fetch` in phase 1*: `FetchRouteKind`,
   `RouteKind`, rule 10, the declaration and its table; section 1's `egress_allowlist.route_kinds`).
   Owner M13, service `api`, credential kind `run` (`FETCH_ROUTE_OWNERS`). The forwarded credential is
   the run that owns the pending action, and R30 takes the allowlist tenant from it. "M13 only" is
   enforced in process by `oaf-api`'s module boundary, exactly as M04's `key_test` and M05's `oauth`
   are. The operation's kinds gain `run`; its callers do not change. This supersedes the issue's
   earlier wording "no run credential reaches `proxy_fetch`": the run credential is the one thing that
   names the tenant and is already checked against the action, and a separate credential only M13
   holds would be a new kind for one route.
2. **`FetchRouteKind` lists `oauth`**, which rule 10 and the table already admitted since oaf-kernel#187
   and the type line had not been updated to say.
3. **Section 7** gains `M10ChatDeliveryFetchSuite`'s four names.
4. **What `oaf-runner` must add** with its pin bump: `chat_delivery` in A143's route-kind check (the
   definer refuses an unknown kind with 22023) and a harness for `M10ChatDeliveryFetchSuite`. The owner
   check reads `FETCH_ROUTE_OWNERS` already.

## Phase 4 start amendments (2026-11-18, glue#81)

1. Section 8 phase 4: the fork-bomb test runs on the Docker backend and the fake remote backend in phase 4,
   and on the Kubernetes backend in phase 6, where that backend is built (P4S-28, phase 4 plan Gap G10;
   the phase 6 plan carries it as P6-4). The code container's PID limit is 128 (M09 section 9, P4S-20).
2. Section 2: the workflow box's per-box channel secret in each container's tmpfs, and its packages and
   routes from the frozen workflow version (P4S-35, P4S-36; oaf-box#31, oaf-box#33). The tests
   `test_workflow_box_channel_secret_in_each_container_tmpfs_only` and
   `test_workflow_box_without_channel_secret_runs_no_code` join the backend suite (oaf-runner#7).

## Amendments (2026-11-19, oaf-runner#86)

oaf-runner#86 builds the broker's per-tool check on an MCP route. M05 *Amendments (2026-11-19,
oaf-kernel#192)* point 3 gave the route's shape (`POST` to `base_url`, route kind `mcp`, the secret
injected at the broker) and said nothing about which JSON-RPC methods a run may send or how a
`tools/call` is matched to a pin, so the next change to the broker, `oaf-box` or M05 had nothing to
check against.

1. **Section 3, the broker, *MCP routes***: the method set — the body parsed as one JSON-RPC 2.0
   request object (strict UTF-8, no duplicate keys, no `NaN` or `Infinity`); `initialize`,
   `notifications/initialized`, `tools/list` and `ping` admitted with no pinned tool; `tools/call`
   admitted only for a pinned tool; a batch, an encoded body and anything that does not parse refused
   403 `broker.request_form_refused`; every other method refused 403 `broker.path_refused`.
2. **Section 3, the broker, *MCP routes***: `params.name` is matched **byte for byte** against the id
   segment of a tool the run pins on that server (`<mcps id>.<segment>` among the frozen definition's
   pins); anything else is 403 `broker.path_refused`, and the broker normalises nothing.
3. **Section 3, *Refusal order*** gains the step, on an `mcp` route only, after the path and method
   check: the MCP method check reads the body, as the push ref check and the model limits do, and
   forwards nothing and injects nothing when it refuses. No new error code: both refusals are codes
   section 5 already carries.
4. **A pin carries the oaf-api segment, not the published MCP name** (`ToolPin`), so a tool published
   under a name that differs from its segment cannot be called at all. The **follow-up** named in
   section 3 and in M05 *Amendments (2026-11-19, oaf-runner#86)* is the M05 amendment that carries the
   published name, on `ToolPin` or on `McpServerRoute`. It is not part of this amendment, and the
   broker deriving a name instead is refused by rule 2.
5. **Section 7, Broker suite** gains the six `test_mcp_route_…` names: the two refusal names are
   the negative controls of the method set, and the published-name call inside the tool-name name
   is the negative control of rule 2.
   **What `oaf-runner` must add** with its pin bump: the body parse and method check on an `mcp`
   route at that place in the refusal order, and a harness for the new broker names. No kernel
   operation, model or error code changes.

## Amendments (2026-11-20, oaf-runner#5)

oaf-runner#5 part 2 is an OAuth connection the provider **revokes** mid-run. Every refusal the
broker had was about the request; nothing was about the credential, so a revoked Gmail token was
indistinguishable from a tool that answers 401, the box retried for as long as the run lasted, the
provider was asked each time, and the connection's owner was never told. The route could not even
say whether a 401 was worth a refresh. The rules are section 3's, and these are the changes.

1. **Section 3 *Connection routes in slice 2*, `UpstreamRoute.auth`**: `Literal["oauth",
   "api_key"]`, **required, with no
   default**, carrying the value of `RouteSpec.auth` (M05 *Amendments (2026-11-20, oaf-runner#5)*
   point 3). It names what a 401 on the route means. `box_routes` holds it with the rest of the
   route's rule (section 1), and the broker reads it **from the route it holds, never from the
   connection** — there is no connection read on the request path. An additive default was refused
   where M05 refuses it: `api_key` would silently opt every OAuth connection out of the refresh,
   which is the defect being fixed.
2. **Section 3, *A 401 on a connection route***: the whole rule. `api_key` keeps a 401 an ordinary
   answer. On `oauth` the broker asks `M05.request_token_refresh` once per connection per run and
   acts on the one answer — `refreshed` drops its `M03.credential_for_broker` cache entry and
   retries the one request once; `failed` answers 409 `broker.connection_needs_attention` and
   reports nothing, because M05 has already marked `refresh_failed`; `already_asked` or a second 401
   calls `M05.report_connection_needs_attention` with `revoked` and answers 409. After the mark,
   every later request on that connection's routes answers 409 before anything is forwarded.
3. **Section 3, the retry's bound**: on an `oauth` route the broker reads the request body into a
   bounded buffer of at most **64 KiB** before forwarding, which is what a one-shot retry needs; a
   body over the cap is streamed as before and is **not retried**, and its 401 marks nothing when
   the refresh succeeds; a refused refresh, M05's already-asked answer and a spent budget are
   decided as in point 2 whatever the body's size. The streaming rule for everything else, git smart HTTP included, is unchanged.
4. **Section 3, *Refusal order*** gains one step, on a connection route only, after the path and
   method check: a connection this run has already marked answers 409. And the
   before-any-upstream paragraph now names the **one** exception to itself: the 401 rule is reached
   only after an upstream answer, because what it answers is what the upstream said. It carries no
   upstream body and no upstream header.
5. **No new error code.** `broker.connection_needs_attention` (409) is already section 5's, with
   both texts. A second code for the same refusal would be one meaning under two names in a flat
   catalogue, which is the collision glue#280 records.
6. **Section 6** gives `FakeBroker` the rule and `fake.script_upstream_status(route, status)`, and
   takes `broker.connection_needs_attention` off the `fail_next`-only list from phase 3.
   **Section 7** gains the seven broker names above, one of which —
   `test_api_key_route_401_is_an_ordinary_answer` — is the negative control of the rule, and
   `test_fake_broker_needs_attention_unreachable_and_max_spend_only_via_fail_next` is renamed
   `test_fake_broker_unreachable_and_max_spend_only_via_fail_next`.
7. **What `oaf-runner` must add** with its pin bump: `auth` on each route it builds and on
   `box_routes`, the per-run marked-connection state and its place in the refusal order, the
   bounded `oauth` request buffer and the one retry, and the two M05 internal calls under the run's
   forwarded credential. No change to `proxy_fetch`, to a provider route or to the address check.
8. **What this does not decide.** A 401 on a **minted** `github_app` route: re-minting
   (`M03.mint_for_run`) is a different repair with a different budget, it is phase 6, and those
   routes carry `auth` `api_key` so the refresh path never fires for them. A third value is what
   would carry it, not this one standing in. The **compose-level test** of the whole path — a
   provider stub that revokes mid-run, the box's 409, one alert — is glue's, in the phase 3 exit
   run.

## Amendments (2026-11-20, OpenAgenticFramework#379)

oaf-kernel#239 (knowledge ingestion from a URL source, oaf-orchestrator#6 item 5) stopped because a
system run has no agent definition, so no `allowed_hosts` reached its box and it had no route to fetch
through. Decided by the coordinator on the issue (ruling P4S-41).

1. **`BoxSpec.credential_free_hosts: list[str] = []`** (section 2 *Models*, *A system box's
   credential-free hosts*): plain lowercase DNS names, set only by M9, only on a `kind="system"` box;
   each becomes a credential-free route `free.<host>`. Anything else is `box.start_failed`. This
   supersedes oaf-kernel#185 point 2 for system runs; agent runs keep reading `allowed_hosts` from the
   engine spec.
2. **The caps on those routes** (section 3 *A system box's free routes*): `GET` only; at most 25 MiB
   of response, `broker.response_too_large`; 30 s for the whole exchange, `broker.upstream_timeout`
   (no such code existed, so it is new); at most 5 redirects followed, each hop's host re-checked
   against the list and the address check, otherwise `broker.redirect_refused`. An agent box's free
   routes are unchanged: the broker still follows no redirect for them.
3. **Section 5** gains the three codes with `en` and `es` text; **section 6** states the fake's
   behaviour; **section 7** gains the nine broker names.
   **What `oaf-runner` must add** with its pin bump: the field's validation at start, the routes, and
   the broker's redirect loop, size and time caps for those routes only, with harnesses for the new
   names.

## Amendments (2026-11-20, OpenAgenticFramework#382)

The email built-ins merged in `oaf-box#40` (`email.read`, `email.send`, `email.find_sent`, connection
kind `imap_smtp`) answer `platform.unavailable` in a real box. Ruling P3S-4 made the kind
injection-only because "the broker carries HTTP only", so the mailbox password entered the box — but
the box's only route off its own network is the broker (ADR 0019 rule 3, clause 3), and the broker had
no route kind for IMAP or SMTP. The password was in the box and the mail server was not reachable from
it, so the tools could not work either way. This amendment gives M10 the route; ruling P4S-42.

1. **Route kind `mail`** (section 1's `box_routes.kind` and `egress_allowlist.route_kinds`; section 2's
   `RouteKind`; section 3 *Mail routes*). A broker route kind only: `FetchRouteKind` does **not** gain
   it, so no platform-side `proxy_fetch` caller can open a mail session, and M11's `imap.new_message`
   watcher (ruling P4S-30) is unchanged. An operator may admit an on-premises mail server with an
   `egress_allowlist` entry for route kind `mail`, per tenant as ruling R30 requires.
2. **Two route templates per connection**, `mail_read` (IMAP) and `mail_send` (SMTP), answered by
   `M05.route_specs` as a `MailRoute` (M05 *Amendments (2026-11-20, OpenAgenticFramework#382)*). The
   `(port, tls)` pairs are exactly `993`/`implicit`, `465`/`implicit` and `587`/`starttls`; the host
   must be one of the connection's `secret_hosts` (ruling R29) and pass the address check; a pair or a
   host outside those is `broker.upstream_refused` and is never downgraded to plaintext.
3. **An HTTP face, a mail back — not a tunnel.** The issue offered a TCP tunnel or a protocol-aware
   route. The tunnel was **not taken**, for three reasons that are each a defect it would have to
   avoid rather than a preference:
   - **Injection.** In a tunnel the box drives the protocol, so hiding the password means answering
     the box's own `LOGIN` or `AUTH` while having run a different exchange upstream, and keeping two
     protocol state machines in step. Here the broker originates every upstream command, so there is
     no stream to intercept.
   - **The command set.** A tunnel needs a server-side IMAP parser (literals, continuations, modified
     UTF-7 mailbox names, pipelining) before it can refuse `APPEND` or `EXPUNGE`, and that parser would
     hold the secret. With four HTTP requests the refused commands are never issued at all.
   - **The message.** The broker builds the sent message and does its own dot-stuffing, so a body
     cannot smuggle a header block or an early end-of-data sequence; a tunnel would have to inspect
     bytes the box composed.
   The cost of the choice is real and is named here: `oaf-box`'s email built-ins call these four
   requests instead of `imaplib` and `smtplib`, which is a change in that repository, and a mailbox
   whose name the `{id}` character set cannot spell is unreachable.
4. **Two new error codes** (section 5): `broker.mail_request_invalid` (403) for a known key's value or
   a send body outside the route's grammar, and `broker.mail_cap_exceeded` (413) for a message over the
   10 MiB read or send cap. Every other refusal is a code section 5 already carries. Section 3's
   refusal order gains the mail steps after the path and method check, and the "before a body is read"
   paragraph names the mail send as its third exception.
5. **Section 6** gains the fake's `add_mail_route`, its stub mail server and the recording of what it
   would send; **section 7** gains eight `test_mail_route_…` names, four of them negative controls;
   **section 8** puts the route in phase 3.
6. **Follow-ups**, named here and not part of this amendment: a **platform-side mail fetch**, which is
   what ruling P4S-30's `imap.new_message` waits for and which this route does not provide; and
   `oaf-box`'s rewrite of the three email built-ins onto the four requests.
   **What `oaf-runner` must add** with its pin bump: the two mail templates in the broker with their
   upstream command sets, the TLS rules, the search-literal builder, the message builder, the caps, the
   two refusals at their place in the order, `mail` in A143's route-kind check (the definer refuses an
   unknown kind with 22023), and a harness for the eight broker names against the stub.
7. **Review round 1** (2026-11-20) closed four gaps in section 3 *Mail routes*: `MailRoute` carries
   the connection's validated `sender`, since `route_specs` carried only `username` and `MAIL FROM`
   could not be built; the `LOGIN` password goes as a literal so the echoed-secret scan sees every
   wire form; the fetched-message cap holds on the bytes received, not the reported size; and
   `subject`, `filename` and `content_type` refuse `CR` and `LF`, with `text` and `html` made `CRLF`
   before encoding and dot-stuffing. The fake's recording of the credential it would place stays:
   it is section 6's long-standing `FakeBroker` rule ("records what it would inject"), held in the
   test process only, and it is how the suite asserts the password reaches neither the box side nor
   a response.

## Amendments (2026-11-26, oaf-runner#94)

A long-lived run's `max_steps` is a limit **per input** (design 6.6; M15 gives the assistant 200 per
input), but the broker counted it per run from M9's run-wide count, so one assistant conversation got
200 model calls across every message the person sent and then stopped (measured on
OpenAgenticFramework#76). The broker could not count per input: nothing told it where an input begins,
and a reset the box sends is not a limit. This design change, reviewed on its own before any component
changes, gives the broker the boundary from M9 only.

1. **`BoxSpec.input_seq`** (section 2 *Models*, *A long-lived run's steps are per input*): the run's
   current input as M9 decides it, with `model_calls_used` then counting only that input's calls.
   Optional and `None` by default, so every earlier spec validates and keeps its run-wide meaning. An
   `input_seq` with no `engine_spec` is `box.start_failed`.
2. **`begin_input(box_id, fencing, input_seq, model_calls_used)`** (section 2 *Boxes* and the operation
   table): M9's call when a running long-lived box starts its next input, with M9's count for that input.
   The broker applies it as a reopen (greater input: that count; same input: the larger; smaller:
   nothing), so a retry or a repeat is safe and never discards calls already counted, and it answers
   only once the broker holds the result. Errors are the two the
   box operations already have; no section 5 code is added. Caller `orchestrator`, kind `run`, like
   `snapshot_workspace`. **Why the orchestrator and not the box:** the box holds the run token, so any
   route the box could call would be the box resetting its own limit. The box's only input to this is
   the `run.input.accepted` it appends to M9, and M9 turns that into a new input only for an input
   queued by someone other than the run (a `send_input` caller, or an approved assistant change) that
   no box of the run has started before (M09 section 2 *A long-lived run's current input*). So the
   most a box gets is `max_steps` per such input **of the calls the broker or M9 saw**; the calls a
   box makes without reporting them are bounded only by the broker that saw them (item 6).
3. **Model limits** (section 3 *Steps*): the broker holds the input with its count; a reopen with the
   same input keeps the larger-of rule, a greater one takes the spec's count, a smaller one changes
   nothing; and nothing a box sends, through a provider route or the API relay, moves either.
4. **Resume and re-claim mid-input.** A new box for the same input (an approval resume, a pause resume,
   a new attempt after a lost box) gets that input's count from M9 and the same `input_seq`, so it
   continues the input's budget, never a fresh one: re-accepting the input it is finishing is not a new
   input at M9. If `begin_input` fails or is never made (M9 died after recording the input), the broker
   keeps counting the earlier input, which is fewer steps, never more: the run may end early with
   `limit_reached(max_steps)`, and it never gets more. M9 retries the call once inside its bound for
   that reason, and a later box start carries the right count. A zombie box of a superseded claim cannot start an input at all, because its append is
   refused for its stale fencing.
5. **Sections 6 and 7**: the fake's `begin_input` and per-input reopen, and three broker names:
   `test_max_steps_restarts_per_input_only_through_begin_input`,
   `test_box_cannot_reset_its_own_step_count` and `test_a_reopen_mid_input_keeps_that_inputs_count`.
6. **What is unchanged.** A one-shot run, and a long-lived run before its first input, count per run
   exactly as before. M9's count still holds only the calls the engine reported (the gap named in
   *Amendments (2026-11-18, oaf-kernel#179 and OpenAgenticFramework#340)* item 6): a box that does not
   report its calls and then moves to a new box (an approval resume, a lost box) is counted afresh from
   what it reported, exactly as across boxes of a one-shot run today. Per input that gap is no wider
   than per run; closing it is the same follow-up. **Rollout:** oaf-kernel (types, fakes, this suite), then oaf-orchestrator (the input record,
   `input_seq`, the per-input count and the call), then oaf-runner (the broker), then oaf-engines (the
   engine's own count, M07). `input_seq` is written only when set (as `credential_free_hosts`), so a
   runner on an older kernel still reads every spec of a run with no current input; one that names an
   input is refused there, and `begin_input` is unknown to it, while an older orchestrator with a newer
   runner is safe (it sends neither). So oaf-runner is deployed **no later than** oaf-orchestrator:
   release.yaml moves both in one change, and an installation that upgrades services one at a time
   upgrades the runner first.

## Amendments (2026-11-28, OpenAgenticFramework#612)

`proxy_fetch` admits **`run` (on-behalf-of)** for route kind `watcher` only, when M11's
`sample_watcher` serves the assistant's `startWorkflowTestRun` (M08 *Amendments (2026-11-28,
OpenAgenticFramework#612)*): the same request a poll makes, the same address check and allowlist
(entries with route kind `watcher`), audited with the run id. A person's sample fetch is already a
`session` / `api_key` call. No other route kind is opened to a run.

### Erratum (2026-11-28, OpenAgenticFramework#612, oaf-kernel#300)

The amendment above says a person's sample fetch "is already a `session` / `api_key` call" and needs
no M10 change. That was wrong: rule 10's table (`FETCH_ROUTE_OWNERS`) admitted route kind `watcher`
from service `triggers` under **`job` only**, and the callee refuses any other kind
(`auth.credential_kind_not_accepted`), so a person's test run and "Run now" could not fetch at all.

**Route kind `watcher` is admitted from service `triggers` only, under `job` (a poll) or `session`,
`api_key` or `run` (a sample fetch)**:

| Route kind | Caller | Credential kinds | What it serves |
|---|---|---|---|
| `watcher` | `triggers` | `job` | a poll, under the poll's bound job |
| `watcher` | `triggers` | `session`, `api_key` | M11's `sample_watcher` / `fire_test` without input: a person's workflow test run (M08) or "Run now" (M11 point 2), under the person who asked |
| `watcher` | `triggers` | `run` | the same sample for the assistant's `startWorkflowTestRun`, on-behalf-of |

Nothing else is opened. No other service may use route kind `watcher` under any kind, and no other
route kind is opened to these kinds. **What is fetched is unchanged:** M11 sends only the trigger's
configured URL (a trigger row's or a draft node's `trigger.watcher` settings, checked by
`check_watcher_url` before the request), as one `GET`, through the same address check on every hop
and the same operator allowlist (entries with route kind `watcher`, by the credential's tenant,
R30); a refusal is `egress.unreachable` as for a poll, and no secret is injected into a sample
fetch. Shipped in oaf-kernel#300 (the table) and oaf-runner#99 (its test).

## Amendments (2026-11-29, OpenAgenticFramework#671)

1. **The broker asks on every request, as now** (`M05.route_specs`, then `M03.credential_for_broker` or
   `credential_for_broker_mcp`), and answers `connection.not_assigned` from either as 403
   **`broker.connection_not_assigned`** (section 5). Every other refusal maps as today; an unreachable
   M05 or M03 is 502 `broker.upstream_unreachable`. From `route_specs` it is refused at the
   *destination binding* step, after an unbound destination; from M03 after the body is read and before
   anything is sent upstream. The box reads the code only.
2. **No cache of a route or a secret between requests** may be added without a revocation rule: M05's
   removal depends on there being none.
3. A workflow box takes the packages and routes M9 now names (M09 amendment of this date, item 1), by
   the agent box's own rules and refusals. No change is expected here; a live workflow box reaching a
   brokered service proves it.
4. **Section 7** gains `test_broker_refuses_a_connection_not_assigned_and_contacts_nothing` and
   `test_unassigning_is_refused_on_the_next_request_of_a_running_box`.

## Amendments (2026-12-02, OpenAgenticFramework#668)

Building section 3 *Mail routes* (#668, the fix for #713) found one place where the text and the
shipped connection kind disagree, and one setting set the kind does not store yet. Both are settled
here so the kernel can copy the type verbatim.

1. **`MailRoute.username` is `str | None`.** M05's amendment of 2026-11-20 puts `username` in the
   kind's settings and the secret as `password` alone; `oaf-api` and `oaf-ui` ship `imap_smtp` with
   M3 secret kind `username_password` (both fields write-only), and every stored connection has that
   shape. Moving the user name out of the secret changes the form, the stored rows and the kind's
   secret kind for no security gain: the user name is not what this route protects. So:
   - `username` set: the broker uses it, as section 3 says.
   - `username` `None`: the broker reads the `username` field of the same `M03.credential_for_broker`
     value it reads `secret_field` from, per request. A value with no non-empty `username` is 403
     `broker.destination_not_bound`, nothing sent upstream.
   - `sender` `None` on `mail_send` means the user name the broker used, which must then be one
     address by M05's `sender` rule (printable ASCII, one `@`, no `CR`, `LF`, comma, `<` or `>`), or the
     send is 403 `broker.mail_request_invalid` with nothing sent upstream.
   - The user name joins nothing in the echoed-secret scan: it is not a secret. The scan's two forms
     are unchanged, and `AUTH PLAIN`'s `base64` is built from whichever user name was used.
   - **Order.** With `sender` `None`, a send body's `from` can only be compared once the user name is
     read, so that one refusal (403 `broker.mail_request_invalid`) comes after the run's mail limits,
     the address check and `M03.credential_for_broker`, and still before any connection is opened.
     Every other value and body refusal keeps its place in section 3's order.
2. **Defaults until M05 stores the settings.** `route_specs` fills `port` and `tls` from IMAP `993`
   `implicit` and SMTP `465` `implicit`, and `mailboxes` from `["INBOX", "Sent"]`, until the kind gains
   `imap_port`, `smtp_port`, `sender` and `mailboxes` (M05 amendment of this date). Every rule of
   section 3 holds as written; only where the values come from is deferred.
3. **Two more list keys** (review round 1 of #668), so the email built-ins keep their old meaning
   without paging: `unseen`, whose only value is `true`, adds `UNSEEN` to the `UID SEARCH`; and
   `message_id`, one `Message-ID` value of 1 to 998 bytes of printable ASCII in angle brackets,
   adds `HEADER Message-ID <literal>`. The first is `email.read`'s `unseen_only` (the newest unread
   across the mailbox, not among the newest listed); the second is `email.find_sent`'s reconcile,
   which must find a keyed send however many messages came after it. Any other value of either is
   403 `broker.mail_request_invalid`. The `mail_read` list entry's `query_keys` are therefore
   `query`, `since`, `limit`, `unseen` and `message_id`. Both are built by the broker as every
   search term is; the box's text is never the search.
4. **An attachment** is one leaf part: a `content_type` whose type is `message` or `multipart` is
   403 `broker.mail_request_invalid` (the box never supplies a nested message or MIME structure).
5. **Section 6's `FakeBroker.add_mail_route` and stub** are not built with #668: no consumer
   needs them, and the runner's broker suite runs against a real IMAP and SMTP server over TLS in
   its own tests instead. They stay specified and are a named follow-up.

## Amendments (2026-12-09, OpenAgenticFramework#33)

1. **Images kept for older generations are keyed by generation and digest.** When
   OpenAgenticFramework#34 has the runner admit the images of generations other than the current one,
   its store keys each row on `(generation, image digest)`: one image digest can belong to several
   generations, and a row keyed by the digest alone can record only one of them (M05 *Amendments
   (2026-12-09, OpenAgenticFramework#33)* point 4). Until then the admitted set is unchanged:
   `OAF_ALLOWED_BOX_IMAGES` from the release. Nothing else in this contract changes on this date.

## Amendments (2026-12-09, OpenAgenticFramework#34)

**Who is affected, and why now.** Every customer who upgrades an install with published agents. M09
*Amendments (2026-12-09, OpenAgenticFramework#34)* keeps a run on the generation it was created with,
so after an upgrade a run can ask for an engine image the new release does not list in
`OAF_ALLOWED_BOX_IMAGES`, and `start_box` refuses it with `box.image_not_allowed`. Ruling **U6-11**.

1. **An engine box is admitted by the run's own generation** (section 2, the image rule; section 6).
   For an engine box of a run with a `release_generation` (read with `M09.get_run_pins`), the image is
   admitted exactly when that generation is stored and its descriptors (`M05.get_release_generation`)
   name that digest for the box's engine. The release's `OAF_ALLOWED_BOX_IMAGES` does not admit it on
   its own. The release list still decides the workflow and diagnostic images, which are in no
   generation, and an engine box of a run with no generation yet. Nothing else admits an image.
   - **Why this is safe.** A generation row is written only by the release step and never changed (M05
     *Amendments (2026-12-09, OpenAgenticFramework#33)* point 1), so a digest it names was a platform
     image of some release. The run names the generation, never the image's source, and a tenant can
     bring neither.
   - **The run's own, not any stored one.** An engine image another generation or the current release
     list names, and the run's generation does not, is `box.image_not_allowed`. That keeps a run from starting an image its pins were not
     resolved against.
   - **No store or cache is added.** The check reads the generation each time, so it always applies the
     engine as well as the digest.
2. **The image must still be present.** Nothing in an upgrade removes an older image, and nothing in
   this amendment pulls one. An admitted image the host does not hold fails as a missing image does
   today. When an old generation's images may be removed is OpenAgenticFramework#35.
3. **Section 7 gains two names**, the second a negative control:
   - `test_start_box_admits_an_image_the_runs_generation_names_when_the_release_list_does_not`;
   - `test_start_box_refuses_an_engine_image_the_runs_generation_does_not_name`, with that image in both
     another stored generation and the release list.
4. **What must be added.** `oaf-runner`: the check, the two calls, the fake's rule (section 6) and the
   section 7 names with 0 skipped. No change in `oaf-box`, `oaf-engines` or the broker's routes.

## Amendments (2026-12-10, OpenAgenticFramework#35)

1. **The runner removes no image on its own.** An engine image named by any stored generation stays
   admitted for runs of that generation (*Amendments (2026-12-09, OpenAgenticFramework#34)*) and stays
   on disk. When an operator collects generations (M17, same date), the images no remaining generation
   names are listed for the operator to remove; nothing here deletes them. Ruling **U6-12**. Nothing
   else in this contract changes on this date.

## Amendments (2026-12-11, oaf-api#83)

**Who is affected, and why now.** Every operator, and the beta tester first: Platform health >
Versions shows *Not reported* for every piece but the api, so it cannot say whether an upgrade or a
hand-swapped image is what runs (M17 *Amendments (2026-12-11, oaf-api#83)*).

1. **`RunnerHealth` gains `running_images`** (section 2, *Health (no tenant)*), read-only, served on
   the internal listener beside `runner_check` and `capacity` at `/internal/m10/v1/running_images`.
   Kinds: none (no credential). Callers: `oaf-api` (M13) only. Errors: `platform.unavailable`.
   ```python
   async def running_images(self, query: RunningImagesQuery) -> RunningImages: ...
   ```
   - `RunningImagesQuery(images: list[str])`: image digests (`sha256:<64 hex>`), at most 64, to look
     for on the host.
   - `RunningImages(services: list[RunningService], images: list[HostImage])`.
     `RunningService(service, digests)` is one per **running** container of the runner's own compose
     project: the compose service name, and every digest its image is known by (the registry digests
     it was pulled by and its image id; an image built by hand has only its id). A container whose
     image the engine names by no digest is still listed, with an empty list: the answer is never
     silently incomplete.
     `HostImage(digest, present)` is one per asked digest, in the order asked: whether the host holds
     an image known by it.
2. **The project is the runner's own.** It is the `com.docker.compose.project` label of the runner's
   own container, found by the container id the engine mounts into it, then by its hostname when that
   is a container id. Never a name pattern: a host can run several installs.
3. **Only service names and digests leave.** No container name or id, repository, project or label is
   in the answer.
4. **A runner that cannot tell answers 503 `platform.unavailable`**, never an empty list: no own
   container, no project label on it, or an engine that does not answer.
5. **Models** are the kernel's (`oaf_kernel.contracts.m10_runner`): `RunningImagesQuery`,
   `RunningService`, `HostImage`, `RunningImages`, `MAX_IMAGE_QUERIES = 64`.
6. **Section 7 gains**, the last a negative control:
   - `test_each_running_service_of_the_own_project_is_reported_by_digest`;
   - `test_only_running_containers_of_the_runners_own_project_count`;
   - `test_the_answer_carries_service_names_and_digests_only`;
   - `test_a_runner_that_cannot_tell_answers_unavailable_not_an_empty_list`.
7. **What must be added.** `oaf-kernel`: the models and the protocol method. `oaf-runner`: the
   operation and the section 7 names with 0 skipped. Nothing else in this contract changes on this
   date.

## Amendments (2026-12-19, OpenAgenticFramework#55)

**Who is affected, and why now.** Anyone whose agent opens sites it finds on a page (M09, same date).
The broker, not the box, notices a site the run may not reach yet, because the box is untrusted.

1. **`BoxSpec.web_access`**: the run's `WebAccessMode`, set only on `agent`, `engine_a` and `workflow`
   boxes. Absent means `listed_only`, today's behaviour. Left out of a dump when absent.
2. **The route `free.*`** (`FREE_WILDCARD_ROUTE`). Under `any_public` and `ask` the box gets it, and
   every request through it is checked by the broker: the address check on the resolved address and on
   every redirect hop, exactly as for `free.<host>`. Under `any_public` any public host is sent. Under
   `ask` a host the run already has is sent; a new one is asked about.
3. **Asking.** For a new host under `ask` the broker calls M09 `ask_host` and answers the box at once:
   `409 broker.host_access_pending` while the card is open, then sends the request on `allowed`, or
   answers `403 broker.host_denied` on `denied`. The box resends; the broker asks M09 at its own pace
   (at most every few seconds per host) and answers in between from what it knows. On `allowed` the
   host is bound for the rest of the run. Pending answers do not count against the refusal limiter.
   One ask per (run, host) at a time.
   The broker asks with the host in its normal form: lowercase, without a trailing dot, an
   international name in its ASCII (IDNA) form. M09 refuses any other spelling.
4. **A cap on asking.** A run asks about no more hosts than it could still bind (64 `free` routes,
   counting those bound), checked before anyone is asked. Past it the answer is
   `broker.destination_not_bound`, reported with M09 `report_host_refused`.
5. **A restart forgets.** A broker that restarts keeps no bound host. It asks again and M09 answers from
   the card (M09 point 3).
6. **What must be added.** `oaf-kernel`: the field, the constant, the two codes. `oaf-runner`: the
   route, the ask, the cap, the limiter exemption. Nothing else in this contract changes on this date.

## Remote-runner amendments (2027-01-01, glue#42)

Written by [glue#42](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/42): the
remote-runner half of what *Phase 6 amendments (2026-11-13, P6)* above left owed. README entries
A181–A185, C105 and C107. The Kubernetes backend's `runner_check` codes are the other half of that
note and are **not** here; they are still owed.

1. **The gateway messages** (section 2 *The runner gateway messages*). The wire models of `/runner/v1`,
   with the rule that holds them together: a runner's fields are claims, the rows are the authority, and
   no message in either direction carries a tenant id.
2. **The forward paths** (section 3 *The forward paths*). What `/runner/v1/forward/api/…` and
   `/runner/v1/forward/broker/…` carry, the rebuild rather than a relay, and the two independent tests a
   forwarded token passes. One error code: `runner.not_assigned` (403, section 5).
3. **The five gateway definers** (sections 1 and 3; A181–A185, owner `oaf_runner_gateway`, which owns
   A38 as well). A runner holds no credential, so each gateway request reaches the database through a
   definer keyed on its runner row. Registration stays `oaf.consume_runner_registration(text)` (A37):
   it runs before a runner row exists.
4. **The assignment rule, in order** (section 3; A38's body). The six tests and the statement that a
   job failing any of them stays queued rather than failing. Five read rows this definer's owner is
   granted; the sixth, the release floor, reads the runner's own reported version, which is said out
   loud there because nothing else knows which binary is running. Two tests are answered from columns
   of `remote_jobs` (`definition`, `binds_injected_connection`) rather than from another module's
   tables, so the exhaustive grant list of section 1 stays exhaustive and stays true.
5. **A run waiting for a runner** (sections 1 and 3; C107). `remote_jobs.status` gains
   `waiting_for_runner`; a waiting run holds no box and no credential, ends its wait when a runner
   takes the job and is limited only by its own `max_run_time`, and returns here when its runner goes
   offline. M09 carries the matching half.
