# M01 — Identity & access

## Header

| | |
|---|---|
| **Module** | M01 Identity & access (`area:auth`) |
| **Status** | Full (phase 0, 2026-10-29) |
| **Repository** | `oaf-api` (design 8.5): the API process and the separate **authentication service** process (`oaf-auth`, database login `oaf_auth`, ADR 0014); contract in `oaf-kernel` |
| **Owning phase** | 1 (design 8.1, 9; phase 1 plan Tasks 2–4) |
| **Design sections** | 6.1; 6.2 ("which tenant a call acts in", suspension's effect on credentials); 6.10 (run identity); 6.15 step 2 (operator two-factor); 8.2 (permissions) |
| **ADRs implemented** | 0009 (sessions); 0010 points 2, 7, 7a (`oaf` schema, roles incl. `oaf_maint`); 0014 (credential rows, definer functions, roles; the authentication-service rows that rules Gap 13 corrects from M2 to M1); 0020 points 2–4 (`oaf.current_credential_kind()`, `oaf.service_identities`); 0006 A2 (the `job` kind); 0019 rule 2 and 0017 point 6 (broker token, kind `broker`, ruling R1) |
| **Database schemas** | `m01_identity`, and `oaf` (the authority schema, ADR 0010 point 2) |
| **Rulings that bind this module** | R1, R2, R4, R5, R6, R7, R10, R11, R12, R13, R16, R17, R19, R21, R22, R23, R24, R27, R31, R32, R33, R34, R36, R37, R38, R39, T9, T12, T13, T14, T15, T16 — the 32 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

- `M02.get_tenant_state` — admit or refuse each credential by its tenant's state; publisher flag for
  two-factor (ADR 0009 point 8).
- `M02.create_personal_tenant` — sign-up without an invitation (6.1), and the first admin's tenant.
- `M02.delegation_actions` — inside `authorize` for a `delegation` credential.
- `M03.store_installation_secret` — sign-in providers' client secrets entered by the operator.
- `M03.read_installation_secret` — the authentication service reading those client secrets (ruling R4:
  M1 joins design 6.3's out-of-run list). **Ruling R23:** `oaf-auth` never holds the master key and no M3
  code runs in it, so `oaf-auth` asks M3 in `oaf-api` through an ADR 0020 internal call (service identity
  `oaf-auth`, no credential); M3 answers it only for secrets of purpose `sign_in_provider`.
- `M03.seal_installation_value`, `M03.open_installation_value` — the TOTP seed in `two_factor`, sealed
  under the installation key (was OQ 5; decided in fix round 1), through the same ADR 0020 internal call
  (ruling R23; M3 answers `oaf-auth` only for purpose `totp_seed`).
  At sign-up, `oaf-auth` runs M2's `create_personal_tenant` in-process, and that code (not M1's) asks M3 in
  `oaf-api` for the new tenant's wrapped key (`M02` *Depends on*; ruling R23).
- `M13.record_audit` — every change, every successful login (in the tenant it signs into), every refusal
  of a tenant action.
- `M13.record_installation_audit` — operator actions (sign-in settings, sign-up policy), which have no
  tenant (ruling R5), and **failed logins**: a failed login has no tenant and no credential, so it is
  written to the installation stream (method, reason key, never the password or the email in clear) and
  counted in `auth_counters`.
- `M13.send_untenanted_email` — email verification, and self-service password reset through
  `/v1/auth/*`: both forward no credential (amended 2026-11-02).
- `M13.send_email` — invitations, and the admin-triggered reset link (`createPasswordResetLink`),
  which carries a `session` inside a tenant.
- `M13.email_delivery_configured` — whether to return a copyable link instead (6.1, Review Focus 4).
- `M13.undelivered_emails` — which invitations' mail failed for good, for `listInvitations`
  (amended 2026-12-09).
- `M17.get_public_origins` — the recorded UI origins and API public origin: the redirect after a
  provider callback, the refresh cookie's `SameSite` and `Secure` (ADR 0009 points 3, 5, 11). M17 owns
  them (resolved in the cross-check; was OQ 6).

**Handed to**

- **Enforcing** API-key rate limits → M12 (6.1: "M1 owns the keys and their limits; M12 enforces
  them"). M1 offers `rate_limit_for`.
- CORS, the `Origin` and `X-OAF-Auth` checks in front of `/v1/auth/*`, and the 5-second revocation
  re-check on SSE streams → M12 (ADR 0009 Consequences). M1 serves the endpoints and the revocation
  lookup they use.
- Token storage in the browser, Web Locks and `BroadcastChannel` → M16 (ADR 0009 point 7).
- The setup link, first-admin screen and the operator recovery command → M17 (design 8.1); M1 offers
  `create_first_admin` and `reset_operator_access`.
- MCP OAuth sign-in (6.11) → M12, ending in M1's `mint_session` (design 8.1 "with M1 issuing the
  sessions").
- Runner registration tokens and runner machine identities → M10 (design 8.1; ADR 0017); the runner
  CA's signing → M3.
- Webhook signing secrets: inbound ones → M11, outbound ones → M12; both are stored encrypted by M3
  (ruling R4; 6.1 table).
- Recording the UI and API origins → M17 (`get_public_origins`, `setPublicOrigins`).

## 1. Owns

### `oaf` — the authority schema (ADR 0010 point 2; ADR 0014)

M1 owns these tables' storage and **every migration of the `oaf` schema**; it runs first in the
migrate chain. No application role holds any privilege on them; every write is a definer function.
Where another module's contract defines a function's meaning, it is named as the **semantic owner**.

| Table | Contents | Notes |
|---|---|---|
| `oaf.credentials` | `hash` (sha256 of the bearer value, PK), **`credential_id`** (fix round 2, ruling R27: a random non-secret uuid, unique, distinct from the hash; what other rows such as M18's `file_links` record instead of the hash), `tenant_id`, `kind` (`session` / `api_key` / `run` / `delegation` / `job` / `approval_link` / `file_link`), `acting_tenant_id` (delegations), `revoked`, `expires_at`, `auth_time` and `auth_method` (sessions, ADR 0009 points 2, 10), **`refresh_family_id uuid NULL`** (sessions only: `CHECK (refresh_family_id IS NULL OR kind = 'session')`, a partial index on it `WHERE refresh_family_id IS NOT NULL`, **no foreign key** because `m01_identity.refresh_tokens` is in another schema; restore sessions carry it too: `oaf.mint_restore_session` takes the family of the refresh cookie it was called with, so family revocation (reuse, the second grace hit, `logout`) reaches a restore session as well (review round 1); Amendments (2026-10-31) point 1 named the column, this is its definition) (ruled 2026-11-03 (run-ahead), oaf-api#158), `subject_id` (OQ 1), `pending_action_id` (`approval_link` only, ruling R16), `bound_runner_id` (`run` only: the remote runner the run is assigned to, set once by `bind_run_credential`; M10 fix I10), `file_id` and `method` (`file_link` only, ruling R27: the one file and method a redeemed link reaches; since Ruling (2026-10-29) T9 also the link id, in `bound_source_kind = 'file_link'` / `bound_source_id`, with a **partial unique index on `bound_source_id` where the kind is `file_link` and the method `PUT`**, so two concurrent redemptions of an upload link cannot both mint; a `file_link` row is kept at least until its link's expiry, never swept earlier), `issuer_credential_id`, `issuer_kind` and `issuer_subject_id` (`file_link` only, Ruling (2026-10-29) T14: the issuing credential's id and actor, copied from M1's own row at mint), `bound_source_kind` / `bound_source_id` / `bound_scope` (fix round 3: a `job` minted by `oaf.mint_bound_job_credential`, bound to its OAuth flow or webhook firing row and to the secret handles or trigger it may reach) | the hash is a bearer value: never logged, traced or copied out (rules 6) |
| `oaf.credential_grants` | delegation hash → installation ids, or → one `support_grant_id` | written by the delegation minting definers (semantic owner M2); a delegation's `expires_at` is capped at its support grant's `expires_at` |
| `oaf.tenant_links` | `tenant_id` (PK), `parent_id`, `state`, `suspended_by`, `is_publisher`, `deleted_at`, `purge_after` | **semantic owner M2** (fix round 1, ruling R21): the parent/child and lifecycle authority the cross-tenant definers verify against. ADR 0014 measured that a definer under FORCE cannot see another tenant's `m02_tenancy.tenants` row, so this copy lives in `oaf`, outside RLS. Written only by M2's `oaf_tenancy` definers, in the same transaction as the `tenants` row they mirror |
| `oaf.support_grant_links` | `grant_id` (PK), `buyer_id`, `publisher_id`, `state`, `expires_at` | **semantic owner M2** (fix round 1): the authority copy of each support grant, written only by M2's `oaf_tenancy` definers with the grant row, so `oaf.mint_delegation_for_grant` and `oaf.revoke_delegations` can verify a grant across tenants |
| `oaf.lifecycle_ops` | `id` (PK), `target_tenant_id` (no foreign key, so the grace-end purge can delete the tenant row), `op` (`create` / `delete` / `restore`), `by` (`self` / `publisher` / `operator` / `signup` / `setup`), `owner_user_id` (`create` rows by `signup` or `setup` only, fix round 2, ruling R36: the user `oaf.create_owner_membership` makes owner), `key_state` (`create` rows by `signup` only, Rulings (2026-10-29) T12, T13: `pending_key` when written, set to `key_created` only by `m03_vault.create_signup_tenant_key` in the transaction that stores the key), `txid`, `created_at`; removed with the tenant by `oaf.purge_tenant_authority_rows` | **semantic owner M2** (fix round 1, ruling R21): the **verified lifecycle row**. Only M2's `oaf_tenancy` definers insert it, after verifying the parent link or the operator; the definers that act on another tenant's keys, purge and credentials (`m03_vault.create_tenant_key_for`, `destroy_tenant_keys_for`, `oaf.enqueue_tenant_purge_for`, `oaf.revoke_tenant_credentials_for`) read the target from it and refuse a row whose `txid` is not the current transaction's |
| `oaf.broker_tokens` | `hash` (PK), `tenant_id`, `run_id`, `bound_source` (box address, or runner id), `revoked`, `expires_at` | credential kind **`broker`** (ruling R1: M1 issues every credential; accepted only by the broker, never by a platform API). Moved here from `m01_identity` in fix round 1 (ruling R21): the broker resolves a token before it knows any tenant, so the row cannot sit under tenant RLS; read only by `oaf.resolve_broker_token(text)`. M10 stores nothing about it |
| `oaf.memberships` | `id`, `user_id`, `tenant_id`, `role` | written only by the membership definers below |
| `oaf.installations` | `installation_id`, buyer `tenant_id`, `publisher_tenant_id` | semantic owner M2 (installation-scoped access) |
| `oaf.jobs` | queued work that is not a run claim: sweeps, watcher polls, email intake, deliveries, refreshes (ruling R6), sign-up keys (T13) | semantic owners M3, M5, M9, M11, M12, M18 (enqueue paths); `create_tenant_key` jobs are taken only through M3's `m03_vault.dequeue_tenant_key_job()` (T15) |
| `oaf.service_identities` | service name, token hash (two during rotation), expiry (null for the current token; the previous one expires at most one hour after the rotation, amended 2026-11-16, oaf-api#381) | ADR 0020 point 3 |

**Database roles** (rules 15; ADR 0014 Decision 1, ADR 0010 points 7–7a), created by M17's
`oaf-migrate bootstrap` and pinned by the guard: `oaf_owner`; `oaf_app`; `oaf_worker`; `oaf_auth` (the
only role that can call `oaf.mint_session`); `oaf_fleet` (`NOLOGIN BYPASSRLS`, aggregates only); the
minting role; the approved data-migration role; the `NOLOGIN` owners of ADR 0006 A3; and
**`oaf_maint`** (`LOGIN NOSUPERUSER CREATEDB BYPASSRLS NOCREATEROLE`; member of `oaf_owner`,
`oaf_fleet` and the minting role, of no application role, and no application role is a member of it).
**`oaf_maint`'s credential is held by the operator; no M1 code, and no `oaf-…` service, can read or use
it.** It exists for M17's backup, restore, dry run and rollback only.

**Maintenance logins** (amended 2026-11-16, oaf-api#406, oaf-orchestrator#44, oaf-runner#56; ruling on
OpenAgenticFramework#71): no service logs in as `oaf_maint`. Three phase 2 logins, each `LOGIN`, member
of nothing, owning nothing, with no `CREATE` or `TEMP`, and a `0400` password file that
`oaf-migrate bootstrap` writes as it does for every other service login; each is named after the process
that uses it, as `oaf_sweeper` is. **`oaf_files_maintenance`** (`oaf-files-maintenance`: M2's grace-end
purge with M18's step, M18's tombstone purge and health, the installation sweep) is `BYPASSRLS`, bounded
to `SELECT (tenant_id)` on the tenant tables of the modules with tables and no purge yet (M5's
`connections`; M6's `agents`, `agent_versions`, `edit_locks`, `threads`, `thread_messages`) and
`SELECT (id, kind)` on `m18_files.installation_objects`, never a table-level grant; it holds `EXECUTE` on
`oaf.claim_grace_end_purge()`, `oaf.complete_grace_end_purge(uuid)`,
`oaf.purge_tenant_authority_rows(uuid)`, `oaf.count_purges_held_by_buyers()`, the `purge_tenant_rows`
of M1, M3, M4, M9, M10, M12, M13 and M18, `oaf.claim_tenant_purge()`, `oaf.complete_tenant_purge(uuid)` and
`m18_files.purge_health`. **`oaf_orchestrator_consumers`** is the apply half of
`oaf-orchestrator-consumers`: `EXECUTE` on `m09_orchestrator.on_tenant_lifecycle(uuid)` and
`SELECT, UPDATE` on `m09_orchestrator.lifecycle_cursor`; the consumer still reads M2's outbox as
`oaf_worker`. **`oaf_runner_maintenance`** runs oaf-runner's maintenance jobs: `EXECUTE` on
`m10_runner.on_tenant_lifecycle(uuid)`, `m10_runner.claim_box_sweep(int)`,
`m10_runner.complete_box_sweep(uuid)` and the live-row check `claim_box_check`, and no table grant.
Each of those M9 and M10 definers refuses any other `session_user`. `oaf_maint` keeps its existing
grants on these definers. **The trigger service's logins** (amended 2026-11-17, oaf-triggers#24), the
same shape and neither `BYPASSRLS`: **`oaf_triggers_maintenance`**, the apply half of oaf-triggers'
tenancy lifecycle consumer (`EXECUTE` on `m11_triggers.on_tenant_lifecycle(uuid)`, `SELECT, UPDATE` on
`m11_triggers.lifecycle_cursor`); and **`oaf_triggers_worker`**, its schedule loop: `EXECUTE` on
`oaf.enqueue_due_schedules()`, `oaf.dequeue_firing_job(text)`, `oaf.finish_firing_job(uuid, boolean)`,
`oaf.current_tenant()` and `oaf.current_credential_kind()`, and the M11 table grants its firing's reads
and outcome write need under the firing job's credential. The dequeue and the finish refuse any other
`session_user`, and `oaf_worker` no longer holds them. **The admission cache's login** (amended
2026-11-18, oaf-api#464): **`oaf_admission`**, `LOGIN`, not `BYPASSRLS`, member of nothing, owning
nothing, with `CONNECT` on the database, `USAGE` on `m01_identity` and `m02_tenancy`, `EXECUTE` on
`m01_identity.read_outbox(bigint, int)` and `m02_tenancy.read_outbox(bigint, int)`, and nothing else.
`oaf-migrate bootstrap` creates it and writes `oaf_admission.password`, on a fresh install and on an
existing one (its `ADDED_LOGINS`). Both api processes read M1's and M2's events on it for the
admission cache; without the file the api still serves, the cache is invalidated only by its
5-second expiry, and the api logs that once, as an error naming `OAF_ADMISSION_PASSWORD_FILE`.

**`oaf_tenancy`** (fix round 1, ruling R21): `NOLOGIN BYPASSRLS`, like `oaf_fleet`, and limited by
grants to M2's tenancy tables (`m02_tenancy.tenants`, `support_grants`, `delegations`,
`purge_schedule`, `outbox`), `oaf.tenant_links`, `oaf.support_grant_links` and `oaf.lifecycle_ops`. It owns M2's cross-tenant definers
(M02 section 2, *Cross-tenant definers*) and nothing else; no login and no application role is a member
of it. The guard's role-attribute checks list it beside `oaf_fleet`. **Its grants, per table** (fix round
2, minor m1): `SELECT, INSERT, UPDATE` on `m02_tenancy.tenants`, `support_grants`, `delegations`,
`oaf.tenant_links`, `oaf.support_grant_links`; `SELECT, INSERT, UPDATE, DELETE` on
`m02_tenancy.purge_schedule`; `INSERT` on `m02_tenancy.outbox` and `oaf.lifecycle_ops` (and `SELECT` on
the latter); `SELECT` on `oaf.memberships` (the owner and admin checks of delete, restore and grant
decisions; fix round 3, minor m-B); `SELECT` on `oaf.installations` (for `record_delegation`); `EXECUTE` on
`oaf.current_tenant()`, `oaf.current_credential_kind()`, `oaf.current_subject()`, `oaf.current_credential_is_operator()`,
`oaf.check_setup_token(text)`, `oaf.tenant_id_tombstoned(uuid)`, `oaf.create_owner_membership(uuid)`,
`oaf.enqueue_tenant_purge_for(uuid)`, `oaf.revoke_tenant_credentials_for(uuid)` and
`oaf.destroy_tenant_keys_for(uuid)`, and (ruled 2026-11-04, oaf-api#138) `oaf.current_credential_id()` and
`oaf.minted_delegation(text, uuid, uuid)` (A146, A149, A70); nothing else. **`oaf_crossmint`** (fix round 1; fix round 2,
ruling R34): `NOLOGIN BYPASSRLS`, grants `INSERT` on `oaf.credentials` and `m01_identity.api_keys`,
`SELECT` on `oaf.lifecycle_ops` and on `m01_identity.installation_auth_settings` (the buyer first-key
lifetime); it owns `oaf.mint_buyer_api_key(uuid)` only. **`oaf_setup_writer`** (ruled 2026-11-03 (run-ahead), oaf-api#16): `NOLOGIN`, **not** `BYPASSRLS`; grants `INSERT` on `m01_identity.users`, `login_methods` and `operators`, limited to the columns A131 writes (the implementing migration lists them and the guard pins them; ruled 2026-11-03 (security check), review round 1), **`INSERT (user_id, provider, state, verifier_hash, handoff_code_hash, handoff_issued_at)` on `m01_identity.login_attempts`** (`provider` and `state` are NOT NULL there; never `handoff_used_at`; ruled 2026-11-03 (security check), review round 1), `UPDATE (password_hash)` on `m01_identity.users`, `DELETE` on `m01_identity.two_factor` (table-wide because a `DELETE` grant has no column form; its one statement in either body is A132's `DELETE ... WHERE user_id = <the operator matched by email>`, so it removes that operator's row and no other user's; ruled 2026-11-03 (security check)), **`SELECT (id, email)` on `m01_identity.users`, `SELECT (user_id)` on `m01_identity.operators` and on `m01_identity.two_factor`** (exactly the columns its statements read: the any-user check, the operator lookup by email, the `WHERE` of the password update and of the `two_factor` delete, and `INSERT ... RETURNING id`; (ruled 2026-11-03 (run-ahead), review round 1)), and `EXECUTE` on `oaf.check_setup_token(text, text)`, `oaf.consume_setup_token(text, text)` and `oaf.revoke_all_sessions(uuid)`; it owns `oaf.create_first_admin_rows` and `oaf.reset_operator_rows` (A131, A132) only, and no login and no application role is a member of it. It is `NOLOGIN` and **not** `BYPASSRLS`, so the guard asserts `NOLOGIN NOBYPASSRLS` for it and does not expect it beside `oaf_fleet` (ruled 2026-11-03 (run-ahead), review round 1). **`oaf_key_revoker`** (ruled 2026-11-03 (run-ahead), review round 1): `NOLOGIN`, not `BYPASSRLS`; grants **`SELECT (credential_id, tenant_id, kind, revoked)`** and `UPDATE (revoked)` on `oaf.credentials`, **`SELECT (id, tenant_id, credential_id, role, revoked_at)`** (and `created_by`, for A170; amended 2026-11-17, oaf-orchestrator#61) and `UPDATE (revoked_at)` on `m01_identity.api_keys` (so the `api_keys` tenant policy still applies in the caller's tenant), **`SELECT (user_id, tenant_id, role)` on `oaf.memberships`** (the caller's role, for A130's own admin check), and `EXECUTE` on `oaf.current_tenant()`, `oaf.current_credential_kind()`, **`oaf.current_subject()` and `oaf.current_credential_id()`**; nothing else: no `hash`, no expiry and no other `api_keys` column (ruled 2026-11-03 (security check)); it owns A130 and A170 only (A170 amended 2026-11-17, oaf-orchestrator#61). **`oaf_auth_settings_writer`** (ruled 2026-11-03 (run-ahead), review round 1): `NOLOGIN`, not `BYPASSRLS`; **`SELECT (id, sign_in_providers)` and `UPDATE (signup_mode, signup_email_domains, sign_in_providers)` on `m01_identity.installation_auth_settings`** (the sign-up policy columns A133 writes and the provider column A134 rewrites; never `access_token_lifetime`, `operator_step_up_window`, `approval_link_lifetime` or `buyer_first_key_lifetime`), `EXECUTE` on `oaf.current_credential_is_operator()` and on **`oaf.is_sign_in_provider_secret(uuid, text)`** (A142, M3's predicate in the `oaf` schema, for A134's handle check; amended 2026-11-05, oaf-api#226, PR #270), and nothing else: **no privilege on any `m03_vault` table** (R24–R38: no definer reads another module's tables) and none on M13's: the audit is written by the operator route through `M13.record_installation_audit`, as `oaf_app` (which holds `INSERT` on `installation_audit`), in the same transaction as the definer call (ruled 2026-11-03 (security check); supersedes the `SELECT (id, purpose)` on `m03_vault.installation_secrets` and the `EXECUTE` on the audit, which is M13 code, not a database function); it owns A133 and A134 only. No new definer in this contract is owned by `oaf_owner`. **`oaf_invitation_accept`** (ruled 2026-11-03 (run-ahead), oaf-api#128): `NOLOGIN BYPASSRLS` (ruled 2026-11-03 (run-ahead), review round 1), bounded by its grants, as `oaf_tenancy` is (`invitations` and `team_members` carry RLS and a sign-up has no tenant in scope, so a role without `BYPASSRLS` would see no invitation row): **`SELECT (id, tenant_id, email, role, team_ids, token_hash, expires_at, accepted_at, revoked_at)`** and `UPDATE (accepted_at)` on `m01_identity.invitations` (never `invited_by` or `created_at`), `SELECT (id, email, email_verified_at)` on `m01_identity.users` (ruled 2026-11-03 (run-ahead), review round 1), **`INSERT (user_id, tenant_id, role)` and `SELECT (id)` (for `RETURNING id`) on `oaf.memberships`** and **`INSERT (tenant_id, team_id, membership_id)` on `m01_identity.team_members`**, the columns written and nothing else, **`SELECT (tenant_id, state)` on `oaf.tenant_links`** (ruled 2026-11-03 (security check)), `EXECUTE` on `m01_identity.write_membership_events(uuid)` (ruled 2026-11-03 (run-ahead), review round 1), and nothing else; it owns `oaf.check_signup_invitation(text, text)` and `oaf.accept_invitation_at_signup(uuid, text)` only (A137, A138), which `oaf_auth` alone may execute; no login and no application role is a member of it, and the guard's `BYPASSRLS` role-attribute list and its membership checks list it. **`oaf_factor_policy`** (accepted 2026-11-05, oaf-api#228, built in PR #265): `NOLOGIN BYPASSRLS`, because `m01_identity.tenant_auth_policy` is `FORCE ROW LEVEL SECURITY` and its tenant wall admits only the presented credential's tenant, which during a switch is the tenant being left, so an owner without `BYPASSRLS` would read no policy row and answer `require_two_factor = false`; bounded by its grants: `USAGE` on `oaf` and `m01_identity`, **`SELECT (hash, tenant_id, kind, subject_id, revoked, expires_at, auth_method)` on `oaf.credentials`**, **`SELECT (user_id, tenant_id, role)` on `oaf.memberships`**, **`SELECT (tenant_id, state, is_publisher)` on `oaf.tenant_links`** and **`SELECT (tenant_id, require_two_factor)` on `m01_identity.tenant_auth_policy`**, nothing else; it owns `oaf.tenant_two_factor_policy(uuid)` and `oaf.owns_a_publisher_tenant()` only (A152, A153), which `oaf_auth` alone may execute, and both bodies confine themselves to the presenting session's own memberships, which is what makes bypassing the wall safe; no login and no application role is a member of it, and the guard's `BYPASSRLS` role-attribute list names it. **Outbox readers** (fix round 2, ruling R38):
each module that writes an `outbox` has its own minimal `NOLOGIN BYPASSRLS` reader role
(`<schema>_outbox_reader`) with `SELECT` on that one outbox and nothing else; it owns that module's
`<schema>.read_outbox(bigint, int)` only (README *Event consumers*). No `oaf` definer reads a module's
outbox. M1's own reader returns whole finished transactions after a transaction cursor, each row
carrying `xact` (README A76, amended 2026-11-14, oaf-api#185, built in oaf-api PR #338).
**Who may call M1's event definers** (amended 2026-11-18, oaf-api#464): `m01_identity.read_outbox`
is executable by `oaf_admission` (this module's admission cache) and `oaf_worker` (the module event
worker), and by no other login; `m01_identity.enqueue_event_job(uuid, text)` by `oaf_worker` only.
Neither by `oaf_app`: the enqueue finds any tenant's event by id, so the API's login could queue a
job from another tenant's event and learn whether an event id exists.

### `m01_identity`

| Table | Key | RLS | Notes |
|---|---|---|---|
| `users` | `id` | **global** (6.2: user identity is one of the global records) | `email`, `email_verified_at`, `name`, `language` (`en` / `es`), `theme` (`light` / `dark` / `system`; ADR 0007 point 3, for M16), `password_hash` (modern slow hash, 6.1: argon2id through `argon2-cffi` `PasswordHasher()` defaults, stored as the PHC string; ruled 2026-11-03 (run-ahead), oaf-api#128), `created_at`, `disabled_at`. No tenant data. Reachable by `oaf_auth`; `oaf_app` reads member profiles only through `oaf.member_profiles()` (OQ 3); `oaf.my_profile()` (A139) is `oaf_app`'s profile read path and `oaf.update_my_profile` (A140) its profile write path (ruled 2026-11-03 (run-ahead), review round 1) |
| `login_methods` | `(user_id, provider, subject)` | global | `provider` ∈ `password`, `google`, `microsoft`, `oidc`; **`issuer text`**, NOT NULL unless `provider = 'password'`, and **unique on `(provider, issuer, subject)` with nulls not distinct**: a redirect sign-in is matched on all three, never on email (amended 2026-11-05, oaf-api#130, PR #279). The issuer is Google's canonical one, a Microsoft token's own tenant issuer, or the generic provider's discovered issuer, so a provider repointed at another issuer matches no link |
| `refresh_tokens` | `id` | `oaf_auth` only | ADR 0009 point 2 (named there `auth.refresh_tokens`): `hash`, `user_id`, `family_id`, `last_tenant_id`, `issued_at`, idle expiry 7 days, absolute expiry 30 days, `revoked`, `superseded_at`; the family's `auth_time` and `auth_method`; **`grace_hits integer NOT NULL DEFAULT 0 CHECK (grace_hits >= 0)`**, per token, counting presentations of that token while superseded and inside the grace (ruled 2026-11-03 (run-ahead), oaf-api#158); **`second_factor_at timestamptz NULL` and `second_factor_method text NULL`** with `CHECK ((second_factor_at IS NULL) = (second_factor_method IS NULL))`: the family's second-factor time and method, written by `stepUp` and `confirmTwoFactorEnrollment` on the caller's family, and by `completeSecondFactor` on the family it starts (`second_factor_at = now()`, the same transaction time as `auth_time`, method `totp`; accepted 2026-11-05, oaf-api#228, PR #265), and **copied forward unchanged on every rotation** with `INSERT ... SELECT`, like `auth_time`, so a refresh never loses or advances them; read by `oaf.current_session_second_factor_at()` from the family's newest unrevoked row (A129; (ruled 2026-11-03 (run-ahead), oaf-api#16); copy-forward (ruled 2026-11-03 (run-ahead), review round 1)) |
| `login_attempts` | `id` | `oaf_auth` only | redirect logins: `verifier_hash`, `provider`, `state`, **`nonce` and `code_verifier`** (the id token's nonce and the PKCE verifier, bound to this attempt and spent with it; amended 2026-11-05, oaf-api#130, PR #279), `handoff_code_hash` (single use, 60 s), **`handoff_used_at timestamptz NULL`** (set once, by `completeLogin`) (ruled 2026-11-03 (run-ahead), review round 1), `created_at` (ADR 0009 point 4); **`user_id uuid NULL REFERENCES m01_identity.users ON DELETE CASCADE`** (the user the provider callback resolved, read by `completeLogin`) and **`handoff_issued_at timestamptz NULL`** (when the handoff code was issued; the 60 s window is measured from it, not from `created_at`) (ruled 2026-11-03 (run-ahead), oaf-api#128); **`user_id` and `handoff_issued_at`** (added by OpenAgenticFramework#178, on which A131 and A132 depend; (ruled 2026-11-03 (run-ahead), review round 1)). The handoff code is generated by the definer, stored only as `handoff_code_hash` (sha256) with `verifier_hash` set to the caller's, and returned once |
| `email_tokens` | `id` | `oaf_auth` only | `hash`, `user_id`, `purpose` (`verify_email` / `password_reset`; supersedes the earlier `reset_password` spelling, so the value matches M13's `verify_email` and `password_reset` template names), `expires_at`, `used_at`; **`invitation_token_hash text NULL CHECK (invitation_token_hash ~ '^[0-9a-f]{64}$')`** (set only on a `verify_email` token issued by an invited `signUp`: the sha256 of the invitation token the sign-up carried, which `confirmEmailVerification` hands to A138) (ruled 2026-11-03 (run-ahead), oaf-api#128); **`pending_password_hash text NULL`, `pending_name text NULL`, `pending_language text NULL`** (set on every `verify_email` token, NULL for other purposes: the argon2 PHC string, name and language chosen by whoever caused that link to be sent; `confirmEmailVerification` applies the clicked token's values to the user) (ruled 2026-11-03 (run-ahead), review round 1). **Value and lifetime:** the value is `secrets.token_urlsafe(32)`, stored only as its hex sha256 in `hash`; 24 hours for both purposes. **Single use:** `UPDATE m01_identity.email_tokens t SET used_at = now() FROM m01_identity.users u WHERE t.hash = :h AND t.purpose = :purpose AND t.used_at IS NULL AND t.expires_at > now() AND u.id = t.user_id AND u.disabled_at IS NULL RETURNING t.user_id, t.purpose`; a token of the wrong purpose is never burned. When it updates nothing, one read (no write) by `hash` and `purpose` decides: `auth.token_expired` (410) only when that row exists, is unused, is expired and its user is not disabled; everything else (unknown, already used, wrong purpose, disabled user) is `auth.token_invalid` (400) (ruled 2026-11-03 (run-ahead), review round 1). A new token of a purpose deletes that user's unused older tokens of the same purpose. **Links:** `<first recorded UI origin>/auth/verify-email#token=<t>` and `<first recorded UI origin>/auth/reset-password#token=<t>`, the origin from `M17.get_public_origins`, the token in the fragment and never the query. A reset is sent to any existing, non-disabled account, verified or not, and does not verify it (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#128) |
| `two_factor` | `user_id` | `oaf_auth` only | TOTP seed, **sealed under the installation key** through `M03.seal_installation_value` (purpose `totp_seed`, context the user id, so a seed moved to another user's row does not open; 6.1 table), `installation_key_version`, `enrolled_at`, `last_used_step` (replay guard: a code for a step at or before it is refused); **`failed_codes integer NOT NULL DEFAULT 0`, `failures_since timestamptz`, `codes_refused_until timestamptz`** (accepted 2026-11-05, oaf-api#228, PR #265): the per-user count of wrong codes across `completeSecondFactor`, `stepUp`, `removeTwoFactor` and `confirmTwoFactorEnrollment`, kept on this row because every code check already locks it, so replicas are serialised by that lock; **five wrong codes inside 15 minutes refuse every code of that user for the next 15 minutes**, compared in SQL on the database clock; a good code clears a partial count; a refused user's code is still opened and checked and answers `auth.second_factor_invalid` exactly as a wrong one |
| `second_factor_attempts` | `id` | `oaf_auth` only (`SELECT`, `INSERT`, `DELETE` and `UPDATE (consumed_at, failed_codes)`; pinned) | **ruled 2026-11-05, oaf-api#228; built in oaf-api PR #265:** a password or redirect login waiting for its second factor (`completeSecondFactor`): `id`, `user_id`, `attempt_hash` (the hash only, unique), **`auth_method`** (`password`, `google`, `microsoft` or `oidc`: the first step's method, so the session `completeSecondFactor` mints and its `login` audit record how the user really signed in; accepted 2026-11-05, not in the ruling), `created_at`, `expires_at` (= `now() + interval '5 minutes'` on the database clock), `consumed_at`, **`failed_codes`** (wrong codes against this attempt; the fifth burns it by setting `consumed_at`; accepted 2026-11-05, security review on PR #265). Single use: a consumed, expired or unknown attempt answers `auth.token_expired`. Minting an attempt first deletes that user's consumed and expired attempts, which is the one statement the `DELETE` grant serves; `confirmPasswordReset` consumes every pending attempt of the user, so a second step started with the old password cannot finish. `login_attempts` is left untouched |
| `operators` | `user_id` | `oaf_auth` read; written by setup and recovery only | the installation operator (6.1); not a tenant role. Setup and recovery write it, and `users`, `login_methods`, `login_attempts` and `two_factor`, only through `oaf.create_first_admin_rows` and `oaf.reset_operator_rows` (A131, A132), owned by `oaf_setup_writer` (ruled 2026-11-03 (run-ahead), oaf-api#16) |
| `invitations` | `(tenant_id, id)` | yes | `email`, `role`, `team_ids`, `token_hash`, `invited_by`, `created_at`, `expires_at` (= created + 7 days), `accepted_at`, `revoked_at` (`created_at` named here as oaf-api's `0001_identity` creates it; ruled 2026-11-03 (security check), review round 1); `email_id` (the `SendResult.email_id` of its invitation mail, NULL when none was queued; amended 2026-12-09) |
| `teams` | `(tenant_id, id)` | yes | `name` |
| `team_members` | `(tenant_id, team_id, membership_id)` | yes | **`FOREIGN KEY (tenant_id, team_id) REFERENCES m01_identity.teams (tenant_id, id) ON DELETE CASCADE`**, as oaf-api's `0001_identity` creates it: a team membership can only name a team of its own tenant (ruled 2026-11-03 (security check), review round 1) |
| `resources` | `(tenant_id, kind, id)` | yes | registry of shareable things (agents, workflows, connections): `created_by` |
| `shares` | `(tenant_id, id)` | yes | `target_kind`, `target_id`, `team_id` or `user_id`, `actions` (a set of the target kind's shareable action names) |
| `api_keys` | `(tenant_id, id)` | yes | `name`, `role`, `scope` (phase 5), `rate_limit` (phase 5), `expires_at`, **`created_at timestamptz NOT NULL DEFAULT now()`** (the lifetime check and `oaf.rotate_api_key` use it; (ruled 2026-11-03 (run-ahead), review round 1)), `created_by`, `last_used_at`, `revoked_at`, `self_rotating` (fix round 2, R34: set only on a buyer's first key and inherited by its successors), `rotated_from`, **`credential_id uuid NOT NULL UNIQUE`** (the non-secret `oaf.credentials.credential_id` of the key, so no hash of a bearer value is copied into a tenant table; the link A130 uses, since no other column ties an `api_keys` row to its credential; (ruled 2026-11-03 (run-ahead), review round 1)). **The bearer value is never stored**; `expires_at` equals the credential's `expires_at`, written in the same transaction as `oaf.mint_api_key` |
| `run_scopes` | `(tenant_id, run_id)` | yes | what a run token allows (6.1): `version_ref`, `started_by`, `bound_connection_ids`, `providers` (ruling R22: the provider ids of the agent version's pinned models and fallback list), `child_refs`, `agent_id`, `thread_id`, `knowledge_set_id` (ruling R13), `on_behalf_of_user_id` and `allowed_operations` (the assistant, ruling R12); written by M9 before the run is claimable |
| `tenant_auth_policy` | `tenant_id` | yes | `require_two_factor` (the "tenant policy" of ADR 0009 point 8) |
| `installation_auth_settings` | singleton | no tenant; written by operator endpoints (sign-up policy and sign-in providers through `oaf.write_signup_policy` and `oaf.write_sign_in_provider`, A133, A134; ruled 2026-11-03 (run-ahead), oaf-api#16) | sign-in providers (Google, Microsoft, generic OIDC: client id, issuer; the client secret is an M3 installation secret id), sign-up policy (`invite_only` default self-hosted, `open`, optional email domains), **workspace creation** (`anyone`, the default: every signed-in person may create a workspace of their own; or `operator`: only the installation operator may; amended 2026-12-09), access-token lifetime (default 15 min, **1 to 15**), **operator step-up window** (how recent the second factor must be for `require_operator`, default 15 min, **1 to 15**; it governs every operator operation **except** `/v1/operator/auth-settings`, which uses a fixed 15 minutes — see *Operator two-factor*), **approval-link lifetime** (default 24 h; no public operator operation exposes it in phase 1, confirmed 2026-11-02, OpenAgenticFramework#150), **buyer first-key lifetime** (default 90 days, **1 to 365**, **at most one year**: the operator endpoint refuses a longer value; fix round 3, ruling R39). All three values `getAuthSettings` carries are **integers** (ruled 2026-11-02, OpenAgenticFramework#150). The recorded origins are M17's (`M17.get_public_origins`). **Columns**, as oaf-api's `m01_identity` `0001_identity` creates them, so the column grants of section 1 name real columns (ruled 2026-11-03 (security check)): `id` (the singleton key), `sign_in_providers` (jsonb, one entry per provider), `signup_mode`, `signup_email_domains`, `access_token_lifetime`, `operator_step_up_window`, `approval_link_lifetime`, `buyer_first_key_lifetime`, `workspace_creation` (amended 2026-12-09; `oaf_auth_settings_writer` holds `SELECT` and `UPDATE` on it) |
| `auth_counters` | singleton rows | no tenant | refresh-grace hits and other figures for platform health (ADR 0009 point 2) |
| `outbox` | `id` | tenant and installation | this module's events, written in the transaction of the change (ruling R10) |

**In memory:** a per-process credential-admission cache keyed by `(credential hash, tenant)` with a TTL,
invalidated on `tenancy.tenant.*` and `identity.*.revoked` events, which it reads on its own login
`oaf_admission` (amended 2026-11-18, oaf-api#464). Every key includes the tenant
(ADR 0014 *open bug class*).

## 2. Internal interface

```python
from typing import Literal, Protocol, Sequence
from datetime import datetime
from pydantic import BaseModel, SecretStr
from oaf_kernel import TenantContext, Actor, Page, PageParams

Role = Literal["owner", "admin", "builder", "operator", "viewer"]
ROLE_ORDER: tuple[Role, ...] = ("viewer", "operator", "builder", "admin", "owner")  # OQ 7
CredentialKind = Literal["session", "api_key", "run", "delegation", "job", "approval_link", "file_link"]
# plus "broker" (ruling R1): issued here, accepted only by the broker, never a platform-API credential.
# "file_link" (fix round 2, ruling R27): minted only by oaf.mint_file_link_credential when M18 redeems a
# signed link; reaches one file and one method for one request, never the issuing credential's scope.

class TargetRef(BaseModel):
    kind: str                       # "agent", "workflow", "connection", "run", "secret", …
    id: str                         # the boundary id (<prefix>_<hex>)

class Target(BaseModel):
    ref: TargetRef
    parents: tuple[TargetRef, ...] = ()      # e.g. a run's agent or workflow, a child run's parent run
    started_by: str | None = None            # usr_… or key_… that started a run
    installation_id: str | None = None       # set when the item belongs to an installation (6.2)

class ActionSpec(BaseModel):
    """Declared by the module that owns the action, in its contract in oaf-kernel; M1 evaluates.
    Each module's contract lists its actions in section 3 (ruled 2026-11-01; M03 is the model): one
    action per "<area>.<verb>", min_role from the route's "(admin+)"-style note, reads_only true for GETs."""
    name: str                       # "<area>.<verb>", e.g. "connection.use", "agent.edit"
    min_role: Role
    shareable: bool = False         # evaluated against creator and shares below admin
    reads_only: bool = False        # allowed in a suspended tenant (6.2)
    run_scope: Literal["none", "bound_connection", "pinned_child", "own_run",
                       "own_thread", "own_agent_knowledge"] = "none"   # last two: ruling R13
    job_ok: bool = False            # admitted for a `job` credential (ADR 0006 A2)

class OperationReads(BaseModel):
    """Ruling R12, option A (amended 2026-11-19, glue#357): the **secondary reads** one operation
    checks on things that are not the call's target -- the agent and sub-workflow versions a publish
    pins, the draft a confirmation renders. Declared by the module that owns the operation, beside its
    ActionSpec, and listed in its contract in section 3 (*Secondary reads for an on-behalf-of run*);
    M1 evaluates (step 1). It admits nothing for any credential but an **on-behalf-of run**, so a
    plain run, a session, an API key, a job and a delegation are decided exactly as before.
    Each declaration is **bound to targets** (`bound_to`, amended 2026-11-19 round 1): a named read is
    admitted on the targets its binding resolves for the request being served and on no other, even one
    the on-behalf-of user can see. The owning module resolves the binding from its own data at the time
    of the read; M1 refuses a read whose target is not in that set (`auth.forbidden`)."""
    operation_id: str               # the public operationId, or the internal operation's name
    reads: frozenset[str]           # read actions only, "<area>.read": {"workflow.read", "agent.read"}
    bound_to: Literal["target_pins", "confirmed_target", "run_workflows", "catalogue"]
    # target_pins       the versions the served operation's own target pins at the revision being
    #                   served: its child and reviewer agents, sub-workflows and error workflow. A
    #                   version the target does not pin is another target.
    # confirmed_target  the one target the pending action's `confirms` names, and only when its kind is
    #                   `assistant_change`; any other kind admits no read at all.
    # run_workflows     a workflow this run created (a `createWorkflow` change its conversation recorded,
    #                   M15 `changes`) or the conversation's own `target` (mode `change_workflow`). For
    #                   an expression read (glue#367) the target is the source's workflow: the workflow
    #                   of the run named, or the one a pinned sample belongs to. The one targetless
    #                   exception: a source-free `checkExpression` (only a supplied `scope_shape`, or no
    #                   source) has no target, reads no tenant row and is admitted, as under `catalogue`.
    #                   For `getWorkflow`, `previewExpression`, a `checkExpression` that names a source,
    #                   or any other read under this binding, a missing target, or one the owning module
    #                   cannot resolve (an unknown run or sample), is refused (`auth.forbidden`), never
    #                   admitted. `target_pins` and `confirmed_target` resolve target sets, and a read
    #                   with no target is outside them.
    # catalogue         the installed node-kind catalogue (M08 `node_kinds`), an installation table with
    #                   no tenant row, and the recipe catalogue (M08 `listRecipes`, shipped with the
    #                   kernel, OpenAgenticFramework#743); it reaches no workflow, agent or other
    #                   tenant data.

class RunScope(BaseModel):
    version_ref: str                # the published agent or workflow version; for a quick-agent child
                                    # run (M08's agent.quick node, which has no definition of its own)
                                    # its parent workflow version, which `pinned_child` admits (P4S-39)
    started_by: str                 # actor id
    bound_connection_ids: frozenset[str]
    providers: frozenset[str]       # ruling R22: prv_… ids of the pinned models and the fallback list;
                                    # M03.credential_for_broker_provider refuses any other provider
    child_refs: frozenset[str]      # pinned child agents and sub-workflows (6.1)
    agent_id: str | None = None     # ruling R13: its own agent's knowledge search
    thread_id: str | None = None    # ruling R13: its own thread's memory
    knowledge_set_id: str | None = None
    on_behalf_of_user_id: str | None = None        # ruling R12: the assistant's run only
    allowed_operations: frozenset[str] | None = None  # R12: the public operationIds its tools wrap

class BrokerBinding(BaseModel):
    box_address: str | None = None  # one machine: the box's source address on its per-run network
    runner_id: str | None = None    # remote runner: the mutual-TLS channel's runner id (ADR 0017 point 6)

class BrokerGrant(BaseModel):
    tenant_id: str
    run_id: str
    version_ref: str                # the run's published agent or workflow version (trusted; for usage grouping)
    bound_connection_ids: frozenset[str]
    providers: frozenset[str]       # ruling R22: the run's bound providers (routing only; M3 re-checks)
    run_credential_hash: SecretStr  # ruling R2: forwarded by the broker in OAF-On-Behalf-Of (ADR 0020 point 4)
    expires_at: datetime | None = None  # the token's own expiry; the broker's cache cap (ruled 2026-11-16, oaf-runner#4, oaf-runner#53)

class RateLimit(BaseModel):
    requests_per_minute: int  # 1..1200; outside that range createApiKey raises request.validation

class ApiKeyScope(BaseModel):
    """Phase 5: what a narrow API key may do, always a narrowing of its own role.

    `actions` are action names as declared by the owning module (`ActionSpec.name`); `targets`
    `None` means every target the role and the sharing rules already allow, and an empty set is
    not the same thing — it admits nothing, which is a scope worth refusing at creation rather
    than issuing a key that can do nothing.
    """

    actions: frozenset[str]
    targets: frozenset[TargetRef] | None = None

class OAuthClientTokens(BaseModel):
    """Phase 5: what the MCP OAuth token endpoint returns. The access token IS an M1 session.

    Two values and not one, which is why `issue_oauth_client_session` no longer returns a bare
    `SecretStr`: an OAuth client is given a short access token and a longer refresh token, and a
    single secret cannot carry both or say when either expires.
    """

    access_token: SecretStr  # an ordinary `session`, 15 minutes
    refresh_token: SecretStr  # 7 days idle, 30 days absolute, rotated on every refresh
    expires_in: int  # seconds until access_token expires
    token_type: Literal["Bearer"] = "Bearer"

class MemberContact(BaseModel):
    user_id: str
    name: str
    email: str
    language: Literal["en", "es"]
    role: Role

class AuthHealth(BaseModel):
    refresh_grace_hits_24h: int     # ADR 0009 point 2
    plain_http: bool                # ADR 0009 point 11: standing "not on HTTPS" warning
    cross_site_cookie: bool         # ADR 0009 point 3: recommend one site

class FirstAdmin(BaseModel):
    user_id: str
    membership_id: str
    handoff_code: SecretStr         # ADR 0009 point 4: single use, 60 s, bound to the browser's verifier
                                    # hash; the UI completes with completeLogin, so setup sets no cookie

class OperatorRecovery(BaseModel):
    user_id: str
    handoff_code: SecretStr         # as FirstAdmin: the recovered operator signs in through completeLogin

class Authorizer(Protocol):
    async def authorize(self, ctx: TenantContext, action: str, target: Target | None = None) -> None:
        """The one permission check every module uses; raises ApiError('auth.forbidden', status=403)."""

    async def filter_authorized(self, ctx: TenantContext, action: str,
                                targets: Sequence[Target]) -> list[Target]:
        """Batch form for list pages: the subset of targets the caller may act on."""

    # In oaf-api only, not in the kernel's Protocol and not served as an internal call.
    # Amended 2026-12-26, oaf-api#131.
    async def reach(self, ctx: TenantContext, action: str, kind: str) -> frozenset[str] | None:
        """The ids of `kind` the caller may take `action` on now, or None for every one of them. A list
        puts this in its query before it pages, so neither a page nor its cursor depends on a row the
        caller may not see. It only narrows: the list still asks `filter_authorized` about each row.
        For a kind whose targets have no `parents`."""

    async def register_resource(self, ctx: TenantContext, ref: TargetRef) -> None:
        """Record a new shareable thing with ctx.actor as its creator (kept to its creator by default)."""

    async def forget_resource(self, ctx: TenantContext, ref: TargetRef) -> None:
        """Drop a deleted thing and its shares."""

class Credentials(Protocol):
    async def record_run_scope(self, ctx: TenantContext, run_id: str, scope: RunScope) -> None:
        """M9, before enqueueing a run: what its run token will allow."""

    async def run_scope(self, ctx: TenantContext, run_id: str) -> RunScope:
        """Fix round 2, ruling R37: the recorded scope of ctx's **own** run (`run_id` must be the run
        credential's subject, else auth.forbidden), incl. `providers` and `bound_connection_ids`. M3 calls it
        in `credential_for_broker_provider` (in-process in oaf-api, ADR 0020 rules for internal calls), so M3
        never reads m01_identity.run_scopes."""

    async def on_behalf_of_undo_context(self, ctx: TenantContext, run_id: str, operation_id: str,
                                        target: TargetRef, *, body_digest: str | None = None,
                                        if_match: int | None | Unbound = UNBOUND) -> TenantContext:
        """Fix round 2, rulings R19, R32: M15's undo only (in-process). ctx is the session of the user on
        whose behalf the assistant run `run_id` acts. Returns a context that `authorize` evaluates exactly
        as that run's on-behalf-of scope (step 1, the user's permissions as the ceiling, audit source
        `assistant`), narrowed further to the one `operation_id` on the one `target` M15 derived; it is
        good for that one call and keeps ctx's credential hash for the transaction, so RLS is unchanged
        and nothing is widened. Refuses (auth.forbidden) when ctx's user is not the run's on-behalf-of
        user.
        Amended 2026-11-18, oaf-kernel#173: `body_digest` (`oaf_kernel.undo.body_digest` of the reversing
        call's JSON body, of `{}` when it sends none) and `if_match` (its `If-Match` revision, or None)
        bind the context to that exact request. A context is **bound** once `body_digest` is given or
        `if_match` is anything but the `UNBOUND` sentinel; a bound context admits only a served request
        (`CURRENT_REQUEST`, set through `serving_request(body_digest=, if_match=)` beside
        `serving_operation`) with the same digest and the same `If-Match`. A bound context with
        `if_match=None`, or with it left out beside a `body_digest`, admits only a request that sends
        **no** `If-Match`, never any revision. An unset `CURRENT_REQUEST` never matches a bound context,
        and a refusal does not use the context up. M15 always passes both; the unbound form keeps the
        operation-and-target binding for existing callers until the next kernel major."""

    async def revoke_run_credential(self, ctx: TenantContext) -> None:
        """M9 at run end, called with the run's own credential: revokes it (ADR 0014, runner)."""

    async def issue_broker_token(self, ctx: TenantContext, run_id: str) -> SecretStr:
        """A broker-only token for the run; unusable until bound (ADR 0019 rule 2). `run_id` must be
        ctx's own run (the run credential's subject), else auth.forbidden."""

    async def bind_broker_token(self, ctx: TenantContext, run_id: str, binding: BrokerBinding) -> None:
        """Record the box address or runner id once the box exists; binding is set once; `run_id` must be
        ctx's own run, else auth.forbidden."""

    async def bind_run_credential(self, ctx: TenantContext, run_id: str, runner_id: str) -> None:
        """M10 at remote assignment (fix I10): binds the run's own `run` credential to the assigned runner
        id, once; from then on the resolver admits it only on a request forwarded from that runner's
        channel. `run_id` must be ctx's own run, else auth.forbidden."""

    async def resolve_broker_token(self, token_hash: str, source: BrokerBinding) -> BrokerGrant:
        """The broker's lookup: live, bound, source-matching token → its run; refuses otherwise, and
        refuses a token whose tenant is suspended or deleted (tenant.suspended, tenant.deleted; 6.2)."""

    async def revoke_broker_tokens(self, ctx: TenantContext, run_id: str) -> None:
        """At run end; `run_id` must be ctx's own run; emits identity.broker_token.revoked so broker
        caches drop it."""

    async def mint_delegation_credential(self, ctx: TenantContext, token_hash: str,
                                         installation_id: str | None, support_grant_id: str | None,
                                         expires_at: datetime) -> None:
        """M2 only: writes the delegation row through oaf.mint_delegation (installation form) or
        oaf.mint_delegation_for_grant (support-grant form); buyer from the database; expiry capped at
        the grant's."""

    async def mint_install_delegation(self, ctx: TenantContext, token_hash: str, buyer_id: str,
                                      expires_at: datetime) -> str:
        """M2 only (for M14's first install into a buyer): oaf.mint_install_delegation checks the parent
        link in oaf.tenant_links, allocates a new installation id, records the publisher's access to it
        and scopes the delegation to it alone; returns the installation id (fix round 1)."""

    async def revoke_delegations(self, ctx: TenantContext, *, installation_id: str | None = None,
                                 support_grant_id: str | None = None) -> None:
        """M2 only, exactly one argument: revokes at once every delegation credential for that installation
        or grant (oaf.revoke_delegations); ctx is the buyer or the publisher of it."""

    async def revoke_tenant_credentials(self, ctx: TenantContext) -> None:
        """M2's self-deletion transaction only: removes **all** the tenant's `oaf.jobs` rows and **all** its
        `oaf.credentials` rows, whatever their state (ADR 0006 A6, Task 8A ruling). Called last."""

    async def is_credential_live(self, ctx: TenantContext) -> bool:
        """M12's 5-second re-check of an open stream (ADR 0009 point 6): not revoked, not expired."""

    async def mint_buyer_api_key(self, ctx: TenantContext, lifecycle_id: str) -> "BuyerApiKey":
        """M2's createBuyerTenant only, once per buyer (fix round 2, ruling R34): an **admin-role,
        expiring**, `self_rotating` API key of the buyer (expiry = the buyer first-key lifetime), minted
        through oaf.mint_buyer_api_key, which takes the buyer from the `create` lifecycle row written by
        m02_tenancy.create_buyer_tenant **in this transaction** and refuses any other row (rulings R16,
        R21). No later publisher operation mints a buyer key; the key rotates itself
        (rotateCurrentApiKey)."""

    async def issue_approval_link(self, ctx: TenantContext, pending_action_id: str,
                                  recipient_user_id: str, expires_at: datetime) -> SecretStr:
        """M13 for chat and email approvals: a single-use `approval_link` credential bound to the recipient
        and one pending action, accepted only by M9's approve **and** reject endpoints (ruling R16 and the
        approval-link ruling); `expires_at` is capped at the approval-link lifetime. Phase 4 (P4S-37): callable
        only on M13's own path inside `notify_pending_action`, for a recipient M13 is notifying of that
        pending action and who is a member of its tenant; never on the internal listener, never from a
        route, and the credential is never returned to any outside caller: it leaves only inside the
        message M13 sends to that recipient's verified channels and email. Amended 2026-11-19
        (oaf-kernel#231): `ctx` is the `run` credential `notify_pending_action` was called under, and the
        mint refuses (`auth.forbidden`) unless that run is the action's run; the link dies once its action
        is answered, by anyone."""

    async def issue_oauth_client_session(self, ctx: TenantContext,
                                         client_id: str) -> OAuthClientTokens:
        """Phase 5: M12 at the end of MCP OAuth sign-in; a `session` for ctx's user in the workspace
        ctx is in, bound to the OAuth client (design 8.1: "M12, with M1 issuing the sessions").
        Returns `OAuthClientTokens` and not a bare `SecretStr` (amended 2027-01-01, oaf-kernel#17):
        the client is given an access token and a refresh token, and one secret cannot carry both.
        The workspace comes from ctx, which M12 built from the authorization code's row, never from
        the client (M12 section 2b *MCP OAuth sign-in*, step 3). It is an ordinary `session`: M1's
        lifetime, M1's refresh, M1's revocation, and it dies when the user's access does. `client_id`
        is recorded on the credential so the user can see and revoke one client without the others;
        it grants nothing. There is no client-credentials path here and none is added: every session
        this issues is a person's."""

    async def refresh_oauth_client_session(self, client_id: str,
                                           refresh_token: SecretStr) -> OAuthClientTokens:
        """Phase 5: exchange a refresh token for a new pair, rotating the refresh token.

        **No `TenantContext`.** The refresh token is the authority, which is why this and
        `revoke_oauth_client_session` are the only two operations in this module that take none:
        an OAuth client refreshing at 3am holds a token and no session, and asking it for a
        context would mean asking it to authenticate twice. They are served by `oaf-auth` on its
        internal listener.

        Refused with `auth.refresh_invalid` when the token is unknown, expired past its 7-day idle
        or 30-day absolute bound, or issued to a different `client_id`; and with
        `auth.refresh_reused` when it has already been rotated away, which also revokes the whole
        chain, exactly as M1's ordinary refresh does. **A token whose chain has already been
        revoked, and which was never itself rotated away, is `auth.refresh_invalid`**, even though
        the value is known, unexpired and correctly bound: without that, the latest token of a
        revoked chain matches no listed condition, and that is exactly the token a thief still holds
        after the victim's presentation revoked the chain. A token that was **both** rotated away and
        is in a revoked chain stays `auth.refresh_reused` **while the chain is still within its
        absolute bound** — the chain is already gone, so the two codes differ only in what they tell
        the caller, and the narrower, truer one is the reuse. Past that bound nothing about the chain
        is remembered and every presentation is `auth.refresh_invalid`, as below.

        **Order matters, because one of these codes revokes a chain.** The `client_id` binding is
        checked **first**: a token issued to another client is `auth.refresh_invalid` and nothing
        is revoked, or else a client could present a rival's spent token and take that rival's
        chain down — the reuse rule would become the cross-client attack the binding exists to
        stop. Once the token is known to be this client's, **reuse wins over expiry**: a token
        rotated away *and* past its bound is `auth.refresh_reused` and takes the chain with it,
        because reading a spent token as a plain expiry would leave a stolen token's chain alive.

        **So a spent token is remembered for as long as its chain can live** — the chain's 30-day
        absolute bound, not the token's own 7-day idle window. Purging a rotated token at its own
        expiry would turn every late reuse into `auth.refresh_invalid`, which revokes nothing, and
        the precedence rule above would be unimplementable for exactly the case it was written for.
        Only the value's hash need be kept, not the value.

        **Past that bound the precedence rule no longer applies, and `auth.refresh_invalid` is the
        right answer.** The chain is dead of its own accord, so there is nothing left for
        `auth.refresh_reused` to revoke and no retention obligation either: "reuse wins" is a rule
        about which live chain to destroy, not a promise to recognise a token forever.

        A refresh by a user who has since lost the workspace is `auth.refresh_invalid`, checked
        after the binding and the reuse rule: the token is this client's and unspent, so there is
        no chain to punish, and the session simply cannot be issued. The session it returns dies when the user's
        access does, so a refresh after the user lost the workspace is refused even inside the
        30-day window.
        """

    async def revoke_oauth_client_session(self, client_id: str, token: SecretStr) -> None:
        """Phase 5: RFC 7009 revocation of one client's access or refresh token.

        **The chain belongs to the user's session estate, not beside it.** M1's "revoke
        everywhere" kills the refresh chain as well as the access session: otherwise the client
        refreshes a minute later and is back in, which is what a user pressing that button means to
        prevent. Access sessions already minted die with the chain rather than living out their
        fifteen minutes. A user removed from the workspace and re-added does **not** recover the old
        chain — it is revoked, not merely unusable while they are away — so coming back needs
        consent again.

        No context, for the reason above. **The caller must already have been authenticated as this `client_id` by the gateway**, and
        the token must have been issued to it,
        checked exactly as `refresh_oauth_client_session` checks it: without that, a client holding
        another client's token could revoke its whole chain, and revocation would be a way to cut
        off a competitor rather than to clean up after yourself. A token belonging to a different
        client is treated as unknown.

        **An expired access token is still accepted here and still revokes its chain**: its link to
        the chain is kept for the chain's life, as a spent refresh token's is. Treating it as unknown
        would make "a client that revokes its access token cannot refresh its way back in" false for
        any client that logs out more than fifteen minutes after its last refresh, which is most of
        them.

        Revokes **the chain the presented token belongs to**, not the one value, so a client that
        revokes its access token cannot refresh its way back in. If the same user has authorized the
        same client more than once, each authorization is its own chain and **only the presented
        one is revoked**: the others are separate grants, the client may well be holding them for
        separate purposes, and a token is not evidence of intent about grants it does not name. The
        per-client revocation `issue_oauth_client_session` promises — the user cutting off one
        client — is the user's own action on their credentials, not this endpoint. Unknown, already-revoked and other clients' tokens
        all return normally and say nothing: RFC 7009 requires 200, and a 404 here would tell an
        unauthenticated caller which tokens exist — including, without the rule above, whose.

        Revoking one client's chain leaves the user's other clients and their browser session
        alone. The user revoking their own access everywhere is still M1's ordinary session
        revocation, and that is what kills every chain at once.
        """

class BuyerApiKey(BaseModel):
    api_key_id: str                 # key_…
    value: SecretStr                # shown once
    role: Literal["admin"]
    expires_at: datetime

class Directory(Protocol):
    async def describe_users(self, ctx: TenantContext, user_ids: Sequence[str]) -> list[MemberContact]:
        """Names for display (audit, runs); only users who are or were members of ctx's tenant."""

    async def list_members_with_role(self, ctx: TenantContext,
                                     roles: Sequence[Role]) -> list[MemberContact]:
        """Who to notify (alerts, support-grant requests)."""

    async def rate_limit_for(self, ctx: TenantContext) -> RateLimit | None:
        """The presented API key's own limit (phase 5); None means M12's default."""

    async def permitted_actions(self, ctx: TenantContext) -> frozenset[str]:
        """Phase 5: the actions this credential may attempt at all — role ∩ scope, with the kind
        rules **and a suspended tenant** applied, and **targets and shares ignored**.

        Suspension is applied and targets are not, and the line between them is whose data the
        answer needs. A suspended tenant restricts by **action** (`reads_only` actions, owners
        only; step 3) and M1 holds that state itself, so applying it costs nothing and keeps this
        set honest about operations. Targets and shares would mean re-reading every other module's
        rows on every listing, and M1 holds none of that data (step 4).

        For MCP's `list_tools`, so that M12 keeps no list of who may see what: it asks this and
        shows the tools whose operation is in the answer.

        **Why targets are left out, against "a tool the caller may not call is not listed and is
        not callable"** (M12 section 2b; the phase 5 consequence below). That promise is about the
        **operation**: a tool whose operation this credential can never invoke is absent from this
        set, so it is neither listed nor callable, and an unlisted tool and an unknown one give one
        code. A tool whose operation the credential *can* invoke is listed, and a call is then
        refused or allowed on its target — **which is the same answer the REST route gives for the
        same request**, and M12 re-implements nothing either way. The listing therefore promises
        that the operation is reachable, **not that any target for it exists or is reachable
        today**: a scope naming a workflow that has since been deleted, or one whose shares have
        been withdrawn, still lists the tool and refuses every call. That is the REST behaviour
        too, and the alternative is a listing that re-reads every module's rows on every request. Filtering by target would mean
        answering "which workflows may you run" for every tool on every listing, would make the
        listing a permission check it is not, and would still not change what a call does.

        **It is not an authorization decision and must not be used as one.** An action in this set
        may still be refused by `authorize` on the target or the sharing rules. Anything that treats a membership of this set as permission has re-implemented the
        check M12 exists not to re-implement (*Phase 5 start amendments (2027-01-01, glue#57)*, point 2).
        """

    async def require_operator(self, ctx: TenantContext, *, recent_second_factor: bool = True) -> None:
        """Operator-only actions: the session's user is the operator, and (when asked) the family's
        second-factor time is within the operator step-up window (default 15 min) — except for
        `/v1/operator/auth-settings`, which uses a fixed 15 minutes because it writes that setting
        (ruled 2026-11-02; section 2 *Operator two-factor*)."""

    async def auth_health(self) -> "AuthHealth":
        """For M13 platform health: refresh-grace hits, 'not on HTTPS', cross-site cookie layout."""

class SetupHooks(Protocol):
    async def create_first_admin(self, email: str, password: SecretStr, name: str,
                                 language: str, verifier_hash: str, setup_token_hash: str,
                                 workspace_name: str | None = None) -> "FirstAdmin":
        """M17 only, once: refused with auth.setup_already_done once ANY user exists (not only an
        operator; ruled 2026-10-31). User (no verification), operator, owner of the first tenant; no 2FA yet;
        returns a login handoff code bound to the verifier hash (ADR 0009 point 4). Hashing is the
        caller's (PR-C's hasher and password rules); the rows are written by `oaf.create_first_admin_rows`
        (A131), which refuses `setup.token_invalid` unless `setup_token_hash` is a `first_run` token (checked, not consumed). The first
        tenant is created by `m02_tenancy.create_personal_tenant(name, language, user, setup_token_hash)` in the SAME transaction as A131, so a
        failure rolls back both and a retry is possible (ruled 2026-11-03 (run-ahead), review round 1). Its name is `name`, or `workspace_name` when M17 passes one (optional, trimmed, 1 to 200, else `request.validation`); the email is
        stored trimmed and lowercased, `language` is `en` or `es` (ruled 2026-11-03 (run-ahead), oaf-api#16)."""

    async def reset_operator_access(self, email: str, password: SecretStr,
                                    verifier_hash: str, setup_token_hash: str) -> "OperatorRecovery":
        """M17's recoverOperatorAccess, after it consumed a setup token: the operator's new password, every
        session and refresh family revoked, the two-factor enrolment removed (re-enrolment forced), and a
        login handoff code bound to the verifier hash. Written by `oaf.reset_operator_rows` (A132), which
        refuses `auth.user_not_found` unless `email` is an operator and consumes the `recovery` setup token itself
        (`setup.token_invalid` otherwise); the caller does not consume it first (ruled 2026-11-03 (run-ahead), oaf-api#16; (ruled 2026-11-03 (run-ahead), review round 1))."""

    async def register_service_identity(self, service: str, token_hash: str) -> None:
        """M17 at first boot and on rotation (two valid hashes during the overlap; ADR 0020 point 3). The overlap is
        one hour: the hash a rotation replaces expires at most one hour after it, and a second rotation inside
        the window never lengthens it (amended 2026-11-16, oaf-api#381)."""
```

`ContextResolver` (kernel protocol, rules 1) — **M1 supplies the real one.** `resolve(request)`
(amended 2026-11-01, *Bearer value format* below): take the one `Authorization: Bearer` value and
refuse it unless it matches the format exactly; read the tenant from its non-secret tenant part; hash
the **whole** presented value; open the request's `scoped_transaction` with that hash and that tenant
(`oaf.current_tenant()` then returns the tenant only when a live row with that hash has that tenant);
read `oaf.current_credential_kind()` and refuse unless it is a live credential whose kind is the one the
prefix names; read the subject (OQ 1); set the audit
`source` and `actor` in the call context by the table below (ruling R5); call `M02.get_tenant_state`;
refuse a suspended or deleted tenant for every kind except an owner's session (reads, export) and a
restore session (6.2); return the frozen `TenantContext`. A broker token presented to the platform API is
`auth.unauthenticated` (rules 1). **A runner-bound `run` credential** (`bound_runner_id` set, fix I10) is
admitted only when the request carries the forward-channel runner id that M12's gateway set from a
verified `oaf-runner` service identity (ADR 0020 point 3; M12 section 2a point 9) and that id equals
`bound_runner_id`; anywhere else it is `auth.unauthenticated`, so a token lifted from a remote box is
useless off its runner's channel. M13's `record_audit` takes `source` and `actor` from this context and
never from the entry.

**Bearer value format** (maintainer decision 2026-11-01, oaf-api#12 G1; ADR 0009 and ADR 0014 amended the
same day, README C73). Every value M1 mints for a row of `oaf.credentials` has the form

```text
<kind prefix>_ten_<tenant hex>_<secret>
regex: ^oaf[skrdjal]_ten_[0-9a-f]{32}_[0-9a-f]{64}$     (106 characters, ASCII, lowercase;
       matched against the whole string, e.g. Python re.fullmatch — a trailing newline is refused)
```

| Kind (`oaf.credentials.kind`) | Prefix | Tenant part is the row's `tenant_id` — that is | Value built by |
|---|---|---|---|
| `session` (incl. restore sessions and phase 5 OAuth-client sessions) | `oafs` | the membership's tenant the session is minted for | `oaf-auth`, before `oaf.mint_session` / `oaf.mint_restore_session` (it passes the hash) |
| `api_key` | `oafk` | the minting session's derived tenant; for a buyer's first key, the buyer | `oaf-api` before `oaf.mint_api_key` (hash in); inside `oaf.mint_buyer_api_key` and `oaf.rotate_api_key` (value returned) |
| `run` | `oafr` | the run's tenant | inside `oaf.mint_run_credential` (via `oaf.claim_run()`) |
| `delegation` | `oafd` | the **buyer** the delegation acts in (the row's `tenant_id`; the publisher is `acting_tenant_id`) | `oaf-api` before `oaf.mint_delegation`, `oaf.mint_delegation_for_grant`, `oaf.mint_install_delegation` (hash in), using the buyer its own M2 view names for that installation or grant |
| `job` | `oafj` | the job's tenant | inside `oaf.dequeue_job()` and `oaf.mint_bound_job_credential` |
| `approval_link` | `oafa` | the pending action's tenant | inside `oaf.mint_approval_link` |
| `file_link` | `oafl` | the link row's tenant | inside `oaf.mint_file_link_credential` |

- **Tenant part.** `ten_` and 32 lowercase hex: exactly the tenant's boundary id (rules 7), so the hex is
  the uuid of the row's `tenant_id`. It is **not secret and not trusted**: it is the API's half of ADR
  0014's two independent resolutions. The database's half is the hash: `oaf.current_tenant()` returns a
  tenant only when the row named by `app.credential_hash` is live and has the tenant in `app.tenant_id`.
  No definer reads the tenant part and none returns a hash's tenant; there is no hash-to-tenant lookup.
- **Secret part.** 64 lowercase hex from a cryptographic generator: 256 random bits where M1's Python
  mints it (`secrets.token_hex(32)`; ADR 0009 point 1's access token), and at least 244 where a definer
  mints it: `replace(gen_random_uuid()::text, '-', '') || replace(gen_random_uuid()::text, '-', '')`, two
  independent uuids, lowercase, hyphens removed. The secret part alone carries the credential's strength.
- **The hash covers the full presented value**: `app.credential_hash` = lowercase hex sha256 of the UTF-8
  bytes of the whole 106-character value, prefix and tenant part included, exactly as presented (nothing
  trimmed or case-folded; the format admits no variation). The stored `oaf.credentials.hash` is computed
  the same way, so editing the tenant part changes the hash and the value names no row.
- **Minting.** Where M1's code builds the value and passes only the hash, it writes the tenant it asks the
  definer for; the definer never sees the value and does not check the part. A value whose tenant part
  disagrees with its row never resolves (below), so a minting defect fails closed; each minting path has
  a test that the value it returns resolves. Where a definer builds it, the tenant part comes from the
  row it inserts, never from an argument.
- **Refusals, with no oracle.** A missing, repeated or non-`Bearer` `Authorization` header; a value that
  does not match the regex; a tenant part that names no tenant or another tenant; a hash
  that names no row, or a revoked or expired one; and a live row whose kind is not the prefix's — **all**
  answer the same 401 `auth.unauthenticated`, with the same body and no detail. A malformed value is
  refused before any database query; every well-formed value takes the same path (one scoped
  transaction), so a wrong tenant part and an unknown secret cannot be told apart. (A malformed value may answer faster
  than a well-formed one; that reveals only whether the value matches the published format, which is not
  secret.) The resolver's
  `(hash, tenant)` cache is keyed on both, never on the hash alone. Logs and traces carry neither the
  value nor its hash (rules 6).
- **Values that are not tenant-bound** never resolve as a platform credential: the refresh token (ADR
  0009 point 2, cookie only, read only by `oaf-auth`'s `/v1/auth/*` endpoints from `auth.refresh_tokens`;
  its format is unchanged and its family records the last tenant), the setup token (`Authorization: Setup`,
  read only by M17's setup routes), service tokens (ADR 0020 point 3, their own header and
  `oaf.verify_service_token`), broker tokens (ADR 0019; accepted only by the broker), and the one-time
  secrets that are never credentials (invitation, email-verification and reset tokens, login handoff codes
  and verifiers, file-link secrets, runner registration tokens). None carries a tenant part; each is
  verified by its own lookup, which this format does not change; presented as a `Bearer` value, each fails
  the regex and is `auth.unauthenticated`. Internal calls (ADR 0020 point 4) keep forwarding the
  `(hash, tenant)` pair and never parse a value.

**Audit `source` for every credential** (first matching row wins):

| Credential, and how it arrived | `source` | `actor` |
|---|---|---|
| any credential on M12's MCP endpoint (`/v1/mcp`), set by M12 before resolution | `mcp` | the user or key behind it |
| `run` with `on_behalf_of_user_id` (the assistant's run, R12) | `assistant` | the user it acts for, with the run id |
| `delegation` | `publisher` | the publisher tenant's actor |
| `job` | `system` | the job's kind and id |
| `run` (any other agent or workflow run) | `system` | the run id (`run_…`) |
| `approval_link` (an answer from a chat or email link) | `ui` | the recipient user |
| `session` (incl. a restore session) | `ui` | the user |
| `api_key` | `api_key` | the key id |

### How `authorize` decides

1. **Kind.** `job`: only actions with `job_ok`. `approval_link`: only approving or rejecting the one
   pending action it is bound to, by the recipient it was issued to, before its expiry and once (ruling
   R16), and only while that action is unanswered: **a link dies once its action is answered**, through
   any link or credential, so after the first answer every other recipient's link is refused (amended
   2026-11-19, oaf-kernel#231, as oaf-api#495 built it); **and** steps 2–4 are then evaluated for that recipient user at answer time, re-reading their
   membership role, so a recipient who lost the role or left the tenant since the link was sent is
   refused (design 6.13: "the platform checks that person may answer before accepting"). `run`: only actions whose
   `run_scope` the run's `run_scopes` row satisfies (a bound connection, a pinned child, its own run's
   events and files and the files of a child run it awaited (M18 rule 7, amended 2026-12-16,
   OpenAgenticFramework#37), its own thread's memory and its own agent's knowledge search, ruling R13), never
   anything else (6.1). **The assistant's run** (`on_behalf_of_user_id` set, ruling R12) is also
   admitted to the operations in `allowed_operations`, evaluated with steps 2–4 **for that user**, so the
   user's permissions are the ceiling; it can never answer its own pending actions (M9 refuses a `run`
   credential on every answer). **While it serves one of those operations** it is also admitted to the
   **secondary reads** that operation names (`OperationReads`, section 2; the owning module's section 3
   *Secondary reads for an on-behalf-of run*; amended 2026-11-19, glue#357), on the operation being
   served and no other — the operation is `CURRENT_OPERATION`, set by whatever serves the request, as
   for `on_behalf_of_undo_context`. Each named read is evaluated with **steps 2–4 for the on-behalf-of
   user**, and the action's `run_scope` is **not** applied to it: `pinned_child` would refuse every one
   of them, because what a publish is about to pin is not yet a pinned child of anything. Nothing else
   is widened: an action the served operation does not name, a named read on a target the user may not
   see, and a named read while another operation is being served are each `auth.forbidden`, and only a
   read (`<area>.read`) may be named at all. **A named read is bound to the served operation's target**
   (`OperationReads.bound_to`): it is admitted only on the targets that binding resolves for this
   request — the versions the target pins, the one target a pending action confirms, the workflows this
   run created or was asked to edit, or the catalogue — and a **read on another target is refused**,
   even one the on-behalf-of user can see. The same declaration admits the M15 workflow tools' own reads
   (M15 section 3, *Secondary reads for an on-behalf-of run*): `getWorkflow` bound to `run_workflows`
   and `listNodeKinds` bound to `catalogue`, and (glue#367) `previewExpression` and `checkExpression`
   bound to `run_workflows` — the run's or the pinned sample's workflow, and for a source-free
   `checkExpression` (a supplied shape, no source) no target at all; for every other read under
   `run_workflows` a missing or unresolved target is refused, never admitted — where the read checked is the operation's own and
   `pinned_child` would otherwise refuse it on the very workflow the run is building. A **plain run** (no `on_behalf_of_user_id`) is unchanged —
   its `run_scopes` row decides every read it makes, as before.
   `delegation`: only actions in `M02.delegation_actions(ctx)`; the database
   also confines the rows (ADR 0014). A **bound `job`** (`bound_source_kind` set, fix round 3): only what
   its `bound_scope` names — for `oauth_flow`, `secret.use` of the one OAuth-app client secret and
   `secret.replace` of the one connection secret (M1 revokes the credential in the same transaction as the
   `authorize` decision that admits that one replace — no other caller is needed, minor m3-4); for `webhook_firing`, the firing job's own actions on
   its one trigger — never any other `job_ok` action; for `alert_rule`, `workflow.run` on the one workflow its `bound_scope` names
   and, of `workflow.read`, only M8's `current_published` of that workflow and `get_frozen` of the
   version it answers (M08 sections 2 and 3, M09 `start_run`; amended 2026-11-20, glue#372, P4S-40) —
   never any other `job_ok` action. `file_link` (ruling R27): only `file.read_content` (method `GET`) or
   `file.write_content` (method `PUT`) on the one file id the credential row names, never anything else.
   At the database (amended 2026-11-16, oaf-api#404) every tenant wall outside M18's `files` and `outbox`
   refuses the kind by the clause `(SELECT oaf.current_credential_kind()) IS DISTINCT FROM 'file_link'`; the one
   exception is M3's key tables under a `PUT` link, a stated residual (M03 section 1, M18 section 1).
   A context from `on_behalf_of_undo_context` (R32): step 1 as the assistant's run, then only its one
   operation on its one target, and once bound only the exact request it was bound to: the same body
   digest and the same `If-Match`, or no `If-Match` when bound without a revision (amended 2026-11-18,
   oaf-kernel#173). `session` / `api_key`: steps 2–4.
2. **Role.** The membership's role, or for an API key its own role; **re-read on every call**, so a
   lowered role applies at once (Review Focus 2). A key's scope (phase 5) narrows it: allowed = role ∩
   scope, never wider (6.1).

   The scope is an `ApiKeyScope` (section 2), and it is checked **after the role and before sharing**
   (step 4): a scope can only take away what the role gives, so checking it first would mean computing
   a narrowing of something not yet known to be allowed. **The refusal is `auth.forbidden`, the code every other
     *authorization* failure of `authorize` gives — the role, the scope and the sharing rules
     alike**, so the order of those checks is not observable
     on the wire: it decides which of them does the work, not which sentence comes back. (An entry
     point may still map that refusal to its own code — MCP answers `mcp.tool_not_found` so that an
     unlisted tool and an unknown one cannot be told apart — which is a choice about what a door
     discloses, not about what `authorize` decided.) Telling a caller *"your role
     allows this but your scope does not"* would tell them what their role allows, which is more
     than a refusal should say. Two halves, both narrowings:

   - **`actions`**: the action must be in the set. A `viewer` key with `run.start` in its scope still
     cannot start a run — the role is the ceiling and the scope never raises it.
   - **`targets`**: `None` means every target the role and the sharing rules already allow. A set
     matches when the target's own `ref` is in it **or any of its `parents` is** (`Target.parents`,
     section 2), so a scope naming workflow X admits a run *of* workflow X, which is what
     "run workflow X only" means and the reason the check cannot be a plain action-set intersection.

     **`targets` constrains the actions that take a target, and only those.** `authorize` takes
     `target: Target | None`, so a workspace-level action — listing members, reading settings —
     arrives with nothing to match against, and `actions` alone governs it.

     A first version of this amendment refused such actions under a non-empty `targets`, reasoning
     that a scope naming targets cannot have meant "and everything with no target". That rule was
     withdrawn, because it made scopes that can never do anything: `{actions: {member.list},
     targets: {wf_X}}` would permit nothing, forever, while being accepted at creation, and
     `{actions: {run.start, run.list}, targets: {wf_X}}` could start a run of X and never list it.
     Both are scopes a person would reasonably write. The discriminator is not "does this call have
     a target" but "does this action take one", and that belongs to the action, not to the scope.

   An **empty** `targets` set is not the same as `None`: it admits none of the actions it governs,
   which is to say none of the targeted ones. An empty `actions` set
   admits nothing either, whatever `targets` says. **Both are refused at creation** rather than
   issued, because a key that can do nothing is a support ticket rather than a credential — and the
   two are refused with `request.validation`, not `auth.scope_invalid`, because every name in such a
   scope may be perfectly real and that code's message says an action or item does not exist.

   A narrow scope narrows **every** door, the MCP server included, because every door reaches this
   decision through `authorize` rather than re-deriving it (*Phase 5 start amendments (2027-01-01,
   glue#57)*, point 2; M12 section 2b *The MCP server*). Where a route applies a check of its own
   first — `revokeApiKey`'s `standing()` and its definer, for instance — that check narrows further
   and never widens, so it cannot admit what a scope refuses.
3. **Suspended tenant:** only `reads_only` actions, and only for owners (6.2).
4. **Sharing** (`shareable` actions, below admin): allowed if the caller created the target, or a share
   to the caller or one of their teams lists the action. **Admins and owners see everything in the
   tenant** (6.1). For a `Target` with parents (a run): allowed if admin+, or the caller started it, or
   the caller may read any parent (6.1 "who sees a run"; a child run through its parent). "May read" a
   parent means `authorize` allows the action `<parent kind>.read` on that parent (e.g. `agent.read`,
   `workflow.read`, `run.read`), checked by the same rules (ruled 2026-10-31). M1 holds no other module's
   data, so **the owning module lists the whole ancestor chain, flat, in `Target.parents`**, built from its
   own records and never from request input; M1 checks each and allows if any one is readable. It never
   looks parents up itself.
5. **Operator** is not a tenant role and gives nothing in a tenant (6.1); operator actions go through
   `require_operator`.

Using a connection (`connection.use`) and seeing its settings (`connection.read`) are separate
actions, declared by M5 (6.1).

| Operation | Callers (service identities) | Credential kinds | Idempotency key | Errors |
|---|---|---|---|---|
| `authorize`, `filter_authorized` | `oaf-api` (in-process), `oaf-orchestrator`, `oaf-triggers`, `oaf-runner` | all seven (`session`, `api_key`, `run`, `delegation`, `job`, `approval_link`, `file_link`) | no | `auth.forbidden` |
| `register_resource`, `forget_resource` | `oaf-api` (in-process: M5, M6, M8) | `session`, `api_key`, `delegation` | yes | `auth.forbidden` |
| `record_run_scope` | `oaf-orchestrator` | `session`, `api_key`, `run` (child runs), `job` (a webhook firing's bound credential only, for its own trigger; amended 2026-11-17; or an `alert_rule` bound credential, for a run of its own workflow, amended 2026-11-20, glue#372) | yes | `auth.run_scope_exists`, `auth.credential_kind_not_accepted` (any other `job`), `auth.forbidden` (a `trigger_id` other than the firing's bound trigger, none under a firing's credential, or one under any other credential; under an `alert_rule` credential, a `version_ref` other than the version `M08.current_published` answers now for the binding's workflow) |
| `run_scope` | `oaf-api` (in-process: M3's `credential_for_broker_provider`; R37) | `run` (its own run only) | no | `auth.forbidden` (another run) |
| `on_behalf_of_undo_context` | `oaf-api` (**in-process only**, M15's `undo`; R32) | `session` (the run's on-behalf-of user) | no | `auth.forbidden` |
| `revoke_run_credential` | `oaf-orchestrator` | `run` | yes | — |
| `issue_broker_token`, `bind_broker_token`, `revoke_broker_tokens` | `oaf-orchestrator`, `oaf-runner` | `run` (its own run only) | yes | `auth.forbidden` (another run), `auth.broker_token_already_bound` |
| `bind_run_credential` | `oaf-runner` (remote assignment, phase 6) | `run` (its own run only) | yes | `auth.forbidden` (another run), `auth.run_credential_already_bound` |
| `resolve_broker_token` | `oaf-runner` (broker) | **none** (the broker holds no tenant before this lookup) | no | `auth.broker_token_invalid`, `auth.broker_token_unbound`, `tenant.suspended`, `tenant.deleted` |
| `mint_delegation_credential`, `mint_install_delegation` | `oaf-api` (in-process: M2) | `session`, `api_key` (publisher) | yes | `auth.forbidden` |
| `revoke_delegations` | `oaf-api` (in-process: M2) | `session`, `api_key`, `delegation` (the buyer or the publisher) | yes | `auth.forbidden` |
| `revoke_tenant_credentials` | `oaf-api` (**in-process only**, inside M2's self-deletion transaction) | `session` (owner) | — | — |
| `describe_users` | `oaf-api`, `oaf-orchestrator` | `session`, `api_key`, `run`, `delegation`, `job` (amended 2026-10-29, phase 1 plan) | no | — |
| `list_members_with_role` | `oaf-api`, `oaf-orchestrator`, `oaf-worker` (added 2026-11-02) | `session`, `api_key`, `run`, `delegation`, `job` (amended 2026-10-29, phase 1 plan) | no | — |
| `rate_limit_for` | `oaf-api` (M12) | `api_key` | no | — |
| `is_credential_live` | `oaf-api` (M12), `oaf-orchestrator` (its SSE stream, ruling R11) | `session`, `api_key`, `run`, `delegation` | no | — |
| `mint_buyer_api_key` | `oaf-api` (**in-process only**, M2's `create_buyer_tenant`, in its transaction; R34) | `session`, `api_key` (publisher) | — | `auth.forbidden` (no `create` lifecycle row of this transaction) |
| `issue_approval_link` | `oaf-api` (M13, in process, inside `notify_pending_action` only; P4S-37) | none of the caller's: M13's module path, with the tenant of the pending action it is notifying. `run`, `session` and `api_key` callers are refused, so a member cannot mint another person's link | yes | `auth.forbidden` |
| `issue_oauth_client_session` | `oaf-api` (M12), phase 5 | `session` | yes | `auth.forbidden` |
| `require_operator` | `oaf-api` | `session` | no | `auth.operator_required`, `auth.step_up_required` |
| `auth_health` | `oaf-api` (M13) | **none** (installation scope) | no | — |
| `create_first_admin`, `reset_operator_access`, `register_service_identity` | `oaf-api` (M17, after it checked a `first_run` token; A132 consumes the `recovery` token itself), the M17 command | **none** (no tenant) | yes | `auth.setup_already_done`, `auth.user_not_found` |

**Amended 2026-10-29 (Phase 1 plan).** `describe_users` and `list_members_with_role` also admit a `job`
credential: the module event worker (phase 1 plan, Task 19b) runs notification jobs, such as M13's
`buyer_restored` email to the publisher's owners and admins, under the `job` credential `oaf.dequeue_job()`
mints, and needs both reads to address them. Both stay within the job's own tenant and return member
contacts only. Test: `test_directory_reads_admitted_for_job_credential`.

**Amended 2026-11-17 (oaf-api#420).** `record_run_scope` also admits a `job` credential, for a triggered
start only. M9's `start_triggered_run` records the run's scope under the firing's credential, as every
start records it under its caller's, and the claim then mints the run credential from that scope
(M09 *Triggered starts*). M1 admits the `job` only when it is **bound to a firing**: its
`bound_source_kind` is `webhook_firing`, `schedule_firing` or `watcher_poll`, and it is live. M1 reads that
through `oaf.current_job_binding()` in the same statement as the write, and the scope is written in that
credential's own tenant. The request names the start's trigger in **`trigger_id`**
(`RecordRunScope.trigger_id`, optional). Under a firing's credential it is required and must equal the
binding's trigger, so a firing of trigger A cannot record a scope for a run of trigger B. Under any other
credential it must be absent. Both refusals are `auth.forbidden`. It is checked and not stored, because
M9 passes the trigger of the start it is serving, which is the trigger it writes on the run row; M9's claim
therefore needs no check of its own. A plain `job` (`oaf.dequeue_job()` for sweeps, deliveries and notifications), an
`oauth_flow` job and any credential of another tenant are refused, the first two with
`auth.credential_kind_not_accepted`. How schedule and watcher firings get their bound credential, and the
firing key in the binding, are in *Amendments (2026-11-17, oaf-api#420)*. Tests:
`test_record_run_scope_admits_a_webhook_firings_job_only` (contract suite) and oaf-api's
`test_firing_job_run_scope.py`. An `alert_rule` bound `job` is also admitted, for a run of its own
workflow's current published version (*Amendments (2026-11-20, glue#372)*).

**Operator two-factor** (ADR 0009 point 10; 6.15 step 2). `require_operator(recent_second_factor=True)`
passes when the session's user is the operator **and** the refresh family's recorded second-factor time
is within the **operator step-up window** (an installation setting in `installation_auth_settings`,
default 15 minutes); otherwise it raises `auth.step_up_required` and the UI calls `stepUp`.

**One operation does not use that setting: `/v1/operator/auth-settings` uses a fixed 15 minutes**
(`getAuthSettings` / `updateAuthSettings`, section 3; ruled 2026-11-02, OpenAgenticFramework#150).
The reason, not just the rule: `operator_step_up_minutes` **is** that setting, and
`updateAuthSettings` is what writes it. If this one operation honoured the configurable window, an
operator could widen the window and then authorise later changes with a second factor far older than
15 minutes — **the operation would widen its own gate.** So the operation that changes the gate is
the one operation the gate is not configurable for. Every other operator operation keeps using the
setting.

The alternative considered and **rejected** was to authorise each change against the window in force
*before* it rather than the value being set. That is correct, and it was rejected because it closes
the hazard only while every implementer gets an ordering right, and that failure is silent; a gate
that cannot be widened is preferred to a gate that is widened in the wrong order. Ruling 12's
range for `operator_step_up_minutes` (1 to 15) closes **this** hazard a second way: a window wider
than 15 minutes is unreachable twice over.

**A ceiling, not a ratchet: a tightened policy may be put back** (ruled 2026-11-02 on
OpenAgenticFramework#150, written by OpenAgenticFramework#152; was open question 18). A tightened `operator_step_up_minutes` constrains
the **other** operator operations, **not** the operation that sets it. So an operator whose second
factor is under 15 minutes old may put `operator_step_up_minutes` and `access_token_minutes` back to
15 through `updateAuthSettings`, even on an installation that has tightened the window below that,
and an operator whose factor is older than the tightened window is refused by every other operator
operation until it does so or steps up. The ranges of section 3 stop either value **exceeding** 15
minutes; they do not stop it **rising** to 15, and nothing here may be read as saying they do. The
reason, not just the rule: the fixed 15-minute gate above is **satisfied, not bypassed** — the
operator presents a second factor that meets it — and no value can exceed the 15-minute baseline
ADR 0009 states, so the hazard this section closes stays closed. The alternatives — allowing the two
values only ever to **decrease**, or gating this operation on the **tightened** window — make an
installation **unadministrable** once its operator's factor ages past a window that nothing can
widen again, and no break-glass is designed for that state (M17's `recoverOperatorAccess` resets
the operator's credentials, not these settings). A recoverable annoyance is preferred to an
unrecoverable lock-out. Every change is an M13 audit entry (section 3), so a window put back is
visible.

**When a changed setting takes effect** (ruled 2026-11-02 on OpenAgenticFramework#150, written by
OpenAgenticFramework#152; was open question 19). **At the next evaluation, never retroactively.** `access_token_minutes` applies to
the session access tokens of ADR 0009 point 1 minted **after** the change; a token already issued keeps the `expires_at` it was minted with, and nothing revokes or shortens it
because the setting moved (ADR 0009 point 6's streams close at that same `expires_at`).
`operator_step_up_minutes` is evaluated **per authorisation check**: every `require_operator` call
compares the family's second-factor time with the value in force at that check, so a session that
passed a moment earlier is refused at its next operator operation if the window has since been
tightened past its factor's age, and is admitted again if the window is put back. **Neither value is
cached**: each issuance and each authorisation check reads the `installation_auth_settings`
singleton, and no staleness is permitted. ADR 0009 point 1's `expires_at` is therefore
issue + `access_token_minutes` (1 to 15, default 15), not a literal 15 minutes (ADR 0009
*Amendments (2026-11-05)*; contracts list C75).
**Fail closed, no switch** (ruled 2026-11-03 (run-ahead), oaf-api#16): `require_operator` and the first-admin gate are built exactly as stated here. **Every operator route calls `require_operator` with `recent_second_factor=True`** (ruled 2026-11-03 (run-ahead), review round 1): the kernel signature keeps the parameter for now, and `oaf-api` carries a test that no call site passes `False`; `auth.step_up_required` and `auth.two_factor_enrolment_required` are the only outcomes without a recent factor. The MVP therefore needs TOTP enrolment and step-up (`startTwoFactorEnrollment`, `confirmTwoFactorEnrollment`, `stepUp`; the enrolment and step-up part of oaf-api#129, not its login challenge or recovery codes) ahead of oaf-api#18; oaf-api#16 does not wait for them, and its tests seed the family's second-factor time directly. The family's time and method are `m01_identity.refresh_tokens.second_factor_at` and `second_factor_method` (section 1), written by `stepUp` and `confirmTwoFactorEnrollment` and copied forward unchanged on every rotation. `require_operator` reads the time through `oaf.current_session_second_factor_at()` (A129) and compares recency in SQL (`now() - value <= window`, the configured window or the fixed 15 minutes), consistent with the database clock rule; a NULL answer is `auth.step_up_required` for an operator session.
`confirmTwoFactorEnrollment` records the factor's time and method on the caller's family, exactly as a
successful `stepUp` does, so `require_operator` passes straight after enrolment without a separate
step-up. **The first-admin exception** (amends ADR 0009 point 10, README C26): the session that
`create_first_admin` (and `reset_operator_access`) hands off is issued **without** a second factor,
because none can exist yet. Until its user confirms enrolment, that session is admitted only to
`getCurrentUser`, `startTwoFactorEnrollment`, `confirmTwoFactorEnrollment`, `logout`,
`refreshSession`, `logoutEverywhere` and M17's `getSetupStatus`; every other call raises
`auth.two_factor_enrolment_required`. `refreshSession` only reissues a token gated the same way, and
`logoutEverywhere` only removes access; both are checked inside `oaf-auth` per operation, so a
cookie-only request with no bearer is gated too (amended 2026-11-05, oaf-api#281, PR #282).

**The `oaf-auth` process: wiring** (ruled 2026-11-03 (run-ahead), oaf-api#128). Setting `api_internal_url`, environment `OAF_API_INTERNAL_URL`, default `http://api:9000`: where `oaf-auth` reaches `oaf-api`'s internal listener for its M3 and M13 calls (ADR 0020); it presents its existing service token. Sign-up's personal tenant is named with the user's trimmed `name` cut to 200 characters and takes the user's `language`. In the sign-up transaction `oaf-auth` calls `oaf.enqueue_signup_key_job(lifecycle_id)` (A106, unchanged) and, after the commit, `M03.create_tenant_key_for_signup` with idempotency key `signup-key:<lifecycle_id>`. `confirmEmailVerification` answers `state: "active"` only when that call answers `created` or `already_created`, else `state: "setting_up"`, and is `200` either way (T11). The idempotency key of a verification or reset mail is `mail:<email_token_id>`.

**Sessions, refresh families and the database clock** (ruled 2026-11-03 (run-ahead), oaf-api#158 and oaf-api#170).

- **The family lock.** Every refresh, rotation, grace hit and family revoke runs in one transaction that first takes `pg_advisory_xact_lock(2, hashtext(<family_id>))` and then reads the presented token row `FOR UPDATE`; the `grace_hits` check and its increment are made under that lock, so two concurrent presentations of one token are serialised and at most one of them is a first hit (ruled 2026-11-03 (run-ahead), oaf-api#158).
- **First in-grace presentation** of a superseded refresh token: `grace_hits = grace_hits + 1` under the family lock; it returns an access token and sets no cookie. **A presentation with `grace_hits >= 1`** (still in grace) revokes the family's refresh tokens and, through `oaf.revoke_session_family` (A127), its session credentials, commits that, then refuses `auth.refresh_reused` (401). Outside the grace the same revoke and refusal happen at the first reuse. Pattern: the kernel fake `_Refresh.grace_hits`. This states point 1 of Amendments (2026-10-31) as columns and definers.
- **Session deadlines use the database clock only.** `issued_at`, `idle_expires_at`, `absolute_expires_at` and `auth_time` are written from SQL `now()`, and every comparison against them is made in SQL (`now() >= idle_expires_at`, selected as a boolean); **`superseded_at` and the 10-second grace use `clock_timestamp()`** (`clock_timestamp() - superseded_at <= interval '10 seconds'`, evaluated after the family lock is taken), because `now()` is frozen at transaction start and a refresh queued on the family lock past 10 seconds would otherwise still be served (amended 2026-11-04, oaf-api#170 as built); the `refresh_grace_hits` health counter's minute key in `auth_counters` is `date_trunc('minute', now())`. **At login** the first refresh row is inserted first, with `auth_time` defaulting to `now()`, and the `family_id`, `auth_time` and `auth_method` it `RETURNING`s are what `oaf.mint_session` receives: the values come from the database, never from the process clock. A rotation sets `idle_expires_at = now() + 7 days` and copies `absolute_expires_at`, `auth_time` and `auth_method` from the old row with `INSERT ... SELECT`, never from the process clock. `SessionService` takes no clock. Other modules' process-clock comparisons (M01 `service.py` minted-key cap and invitation display, M12 rate-limit window, M03 `vault_health` retention display) are outside oaf-api#170 and are follow-ups, not part of this change. This supersedes the injectable clock for session deadlines only; section 6's fake keeps its own clock.

### Definer functions in `oaf` (ADR 0014 rule 6: plpgsql, `SET search_path = pg_catalog`, `EXECUTE` revoked from `PUBLIC`, pinned by signature)

| Function | Executable by | Semantic owner | Source |
|---|---|---|---|
| `oaf.current_tenant()` | `oaf_app`, `oaf_worker`, `oaf_auth`, and the owner `oaf_key_revoker` (A130; ruled 2026-11-03 (security check), review round 1) | M1 | ADR 0014 |
| `oaf.current_installations()` | same | M1 / M2 | ADR 0014 |
| `oaf.current_credential_kind()` | `oaf_app`, `oaf_worker`, `oaf_auth`, and the owners `oaf_key_revoker` and `oaf_profile_owner` (A130, A139, A140; ruled 2026-11-03 (security check), review round 1) | M1 | ADR 0020 point 2 |
| `oaf.mint_session(p_user uuid, p_hash text, p_tenant uuid, p_family uuid, p_auth_time timestamptz, p_auth_method text)` | `oaf_auth` only | M1 | ADR 0014 (user, hash, tenant; tenant checked against `oaf.memberships`). **Replaces the 3-argument form `oaf.mint_session(uuid, text, uuid)`, which is dropped in the same migration** (ruled 2026-11-03 (run-ahead), oaf-api#158). Every argument is required and none has a DEFAULT, because a NULL default would silently opt a caller out of family revocation; a NULL argument raises 22023, and so does a `p_family` that is not the `family_id` of a `m01_identity.refresh_tokens` row of `p_user` (the minting role gains `SELECT (family_id, user_id)` on that table for this check). Writes `refresh_family_id = p_family`, `auth_time = p_auth_time` and `auth_method = p_auth_method`, copied from the family's refresh row and never reset by a refresh (ADR 0009 point 2; `test_refresh_keeps_original_auth_time`). Owner, executor and tenant check unchanged. Login generates the family id before minting the first access token; refresh, rotation and the grace hit pass the lock-held row's `family_id`, `auth_time` and `auth_method` (ruled 2026-11-03 (run-ahead), oaf-api#158) |
| `oaf.login_memberships(p_user uuid) RETURNS TABLE(membership_id uuid, tenant_id uuid, role text, state text)` (A136) | `oaf_auth` only | M1 | ruled 2026-11-03 (run-ahead), oaf-api#128: owner `oaf_minting` (M1's minting role), which already reads `oaf.memberships` and `oaf.tenant_links`; pinned. **Caller check** (ruled 2026-11-03 (run-ahead), review round 1): the executor is `oaf_auth` only; the user id is trusted from oaf-auth, as for `oaf.revoke_all_sessions`. Returns the user's memberships with each tenant's `state`, so `oaf_auth` needs no read of either table. **Login's tenant choice** (`loginWithPassword`, `completeLogin`): the tenant of the user's newest unrevoked refresh family when that membership is still there and `active`, else the lowest membership id among `active` tenants, else among `setting_up` ones (ruled 2026-11-03 (run-ahead), review round 1); a user whose only memberships are `deleted` or `suspended` gets `auth.membership_not_found` (404), and restoring a deleted workspace belongs to oaf-api#125, off the factory path. `switchTenant` reads the same definer |
| `oaf.check_signup_invitation(p_token_hash text, p_email text) RETURNS void` (A137) | `oaf_auth` only | M1 | ruled 2026-11-03 (run-ahead), oaf-api#128: runs at `signUp` for an invited sign-up; owner `oaf_invitation_accept` (section 1). **Caller check** (ruled 2026-11-03 (run-ahead), review round 1): the executor is `oaf_auth` only, and the body's first statement refuses 42501 unless `session_user = 'oaf_auth'`, so the `BYPASSRLS` body runs for no other login even if a grant drifts (ruled 2026-11-03 (security check), review round 1). Refuses unless the invitation is not accepted, not revoked, its tenant is `active` in `oaf.tenant_links`, `lower(email)` equals the sign-up's, and it is unexpired: `auth.invitation_invalid`, `auth.invitation_expired`, `auth.invitation_email_mismatch`, the same checks and errors as `oaf.add_membership`. Writes nothing |
| `oaf.accept_invitation_at_signup(p_user uuid, p_token_hash text) RETURNS uuid` (A138) | `oaf_auth` only | M1 | ruled 2026-11-03 (run-ahead), oaf-api#128: runs in the `confirmEmailVerification` transaction **after** `email_verified_at` is set, with the `invitation_token_hash` stored on the verified `email_tokens` row; owner `oaf_invitation_accept`. **Caller check** (ruled 2026-11-03 (run-ahead), review round 1): the executor is `oaf_auth` only, and the body's first statement refuses 42501 unless `session_user = 'oaf_auth'` (ruled 2026-11-03 (security check), review round 1); the user id is trusted from oaf-auth, as for `oaf.revoke_all_sessions`. **Re-checks every condition of A137, expiry included**, and reads `users.email` and `users.email_verified_at` for `p_user` inside the definer (ruled 2026-11-03 (run-ahead), review round 1): it refuses `auth.invitation_email_mismatch` unless `email_verified_at IS NOT NULL` and `lower(users.email)` equals `lower(invitations.email)`. Then in one statement sets `accepted_at` and inserts the membership and team memberships from the invitation row (tenant, role and `team_ids` are read there, never passed; every row it writes carries that invitation's `tenant_id`, and a `team_ids` entry that is not a team of that tenant fails `team_members`' `(tenant_id, team_id)` foreign key, so the acceptance rolls back, writes nothing and answers `auth.invitation_invalid` (the body maps 23503 to it; ruled 2026-11-03 (security check), review round 1); ruled 2026-11-03 (security check)), and calls `m01_identity.write_membership_events(<membership id>)` in the same transaction (ruled 2026-11-03 (run-ahead), review round 1); returns the membership id. Accepting without the token (the email matching alone) is refused: the token is the proof |
| `oaf.mint_api_key(p_hash text, p_expires_at timestamptz)` | `oaf_app` | M1 | ADR 0014 (tenant from the caller's derived tenant; `session` only). **Replaces `oaf.mint_api_key(text)`** (ruled 2026-11-03 (run-ahead), oaf-api#16): raises 22023 (the route answers `request.validation` 400) explicitly on a NULL `p_expires_at` and unless `now() < p_expires_at <= now() + interval '1 year'` (a NULL must not pass the comparison (ruled 2026-11-03 (run-ahead), review round 1)), and writes `credentials.expires_at = p_expires_at`; the route writes the same value to `api_keys.expires_at` in the same transaction; the hardcoded 90 days is gone. The one-argument form is dropped in the same migration |
| `oaf.enqueue_job()` | `oaf_app` | M9 / M11 | ADR 0014 |
| `oaf.dequeue_job()` | `oaf_worker` | M1 (mints the `job` credential) | ADR 0014; ADR 0006 A2; the generic queue for **non-run** jobs (ruling R7). Takes neither `create_tenant_key` jobs (T15) nor, amended 2026-11-14 (oaf-api#14, oaf-api PR #339), `event` jobs, which only `oaf.dequeue_event_job(text)` takes |
| `oaf.dequeue_event_job(text)` (A156) | `oaf_worker` only (owner `oaf_minting`; pinned) | M1 (mints the `job` credential) | oaf-api#14, built in oaf-api PR #339: one due `event` job of the named consumer (A92's fixed set, not a tenant), or one whose lease ran out, with its consumer, event id, attempt count and a 15-minute `job` credential whose subject is the job; records that credential on the job row (README A156) |
| `oaf.finish_event_job(uuid, boolean)` (A157) | `oaf_worker` only (owner `oaf_minting`; pinned) | M1 | oaf-api#14, built in oaf-api PR #339: only the job's own live credential finishes it; done, or back to the queue with back-off (5 s doubling, at most 1 hour), or `cancelled` after the tenth attempt (README A157) |
| `oaf.mint_delegation(text, uuid)` | `oaf_app` | M2 | ADR 0014 (installation form). Every `oaf.mint_delegation*` records the minting caller's subject (the publisher's user or key) as the delegation row's subject, so `oaf.current_subject()` returns the publisher actor for audit (ruled 2026-11-01; M01 OQ 1). The delegation it mints lives **15 minutes** (M02 OQ 7; ruled 2026-11-04, oaf-api#138 S3) |
| **proposed (fix round 1):** `oaf.mint_delegation_for_grant(text, uuid)` | `oaf_app` | M2 | support-grant form (M02 OQ 4): buyer and publisher from the grant's row in `oaf.support_grant_links`; refused unless the grant is approved, unexpired and the caller's derived tenant is its publisher; `expires_at` capped at the grant's |
| **proposed (fix round 1):** `oaf.mint_install_delegation(text, uuid)` | `oaf_app` | M2 / M14 | a publisher's first install into its own buyer (6.2: no grant needed): the argument names the **other party** (the buyer); refused unless `oaf.tenant_links.parent_id` is the caller's derived tenant; allocates a new installation id, inserts the `oaf.installations` row and scopes the delegation to that installation only; returns the installation id |
| **proposed (fix round 1):** `oaf.revoke_delegations(uuid, uuid)` | `oaf_app` | M2 | installation id or support-grant id (exactly one): revokes every delegation credential for it at once; refused unless the caller's derived tenant is that installation's or grant's buyer or publisher |
| `oaf.current_support_grants()` (A109) | the application roles that read buyer tables (owner `oaf_tenancy`) | M2 | `STABLE`; the ids of the support grants of the delegation in scope that are approved, unexpired and for its own buyer and publisher (from `oaf.support_grant_links`); empty for any other credential; used by the buyer-table policy clause (M02 OQ 4, R21 measurement 2026-10-31) |
| `oaf.buyer_health()` | `oaf_app` (owner `oaf_fleet`) | M14 | ADR 0014 |
| `oaf.verify_service_token(text)` | `oaf_app`, `oaf_worker`, `oaf_auth` | M1 | ADR 0020 point 3 (name proposed) |
| **ruled 2026-11-16 (oaf-api#381):** `oaf.revoke_service_identity(text, text)` | the maintenance role `oaf_maint` only (owner `oaf_owner`, revoked from `PUBLIC`, pinned) | M1 | README A166: drops one hash of one service at once (a rotation after a suspected leak: register the new hash, then revoke the old one), under the same lock and isolation check as the writer; answers whether a row was removed |
| **ruled 2026-11-16 (oaf-api#381):** `oaf.sweep_expired_service_identities()` | `oaf_sweeper` only (owner `oaf_owner`, revoked from `PUBLIC`, pinned) | M1 | README A167: deletes every row whose expiry has passed, so after the one-hour overlap the replaced hash is gone, not merely refused; `oaf-sweeper` runs it hourly |
| `oaf.revoke_all_sessions(uuid)` | `oaf_auth`, and `oaf_setup_writer` (called by A132 only; ruled 2026-11-03 (run-ahead), oaf-api#16) | M1 | ADR 0009 point 9 (name proposed) |
| `oaf.operator_user_directory(p_after uuid, p_limit integer, p_search text, p_ids uuid[]) RETURNS TABLE(user_id uuid, name text, email text, state text, created_at timestamptz, two_factor_enrolled boolean, last_sign_in_at timestamptz, memberships jsonb)` (A179) | `oaf_app` only (owner `oaf_operator_check`, not `BYPASSRLS`; pinned) | M1 | 2026-12-09, operator directory: every user, for `listUserDirectory`; refuses 42501 unless A46 is true; column grants on global and authority tables only, never a hash, seed or token |
| **A127:** `oaf.revoke_session_family(p_family uuid) RETURNS integer` | `oaf_auth` only (owner `oaf_owner`, revoked from `PUBLIC`, pinned) | M1 | sets `revoked = true` on every `kind = 'session'` row with that `refresh_family_id` not already revoked and returns the count; a NULL argument raises 22023. Runs in the same transaction as the `refresh_tokens` family revoke, under the family lock (*Sessions, refresh families and the database clock*, above). Used by refresh reuse outside the grace, the second grace hit and `logout` (the cookie's family); `logoutEverywhere` is unchanged (`oaf.revoke_all_sessions`). Pattern: `oaf.revoke_all_sessions(uuid)` (ruled 2026-11-03 (run-ahead), oaf-api#158) |
| **A128:** `oaf.revoke_session(p_hash text) RETURNS boolean` | `oaf_auth` only (owner `oaf_owner`, revoked from `PUBLIC`, pinned) | M1 | revokes the one `kind = 'session'` row with that hash and never any other kind; `p_hash` must match `^[0-9a-f]{64}$` else 22023; an unknown hash, or a hash whose row is not a `session`, returns false with no error and changes nothing (the definer never raises on a well-formed hash, so `logout` still refuses nothing; the route skips the call for a header that is not a well-formed bearer). `logout` hashes the presented `Authorization` bearer and calls it in the logout transaction (Amendments (2026-10-31) point 5); it does not parse or validate the tenant part, and a missing or malformed header is a no-op, never a refusal (ruled 2026-11-03 (run-ahead), oaf-api#158) |
| `oaf.read_installation_secret(uuid)` | M18 and M13 service roles (in `oaf-api`: the logins `oaf_files` and `oaf_notify`, ADR 0006 A3, used only by M18's and M13's/M3's installation-secret code paths, never by a request handler under `oaf_app`; minor m8); **not `oaf_auth`** (ruling R23: `oaf-auth` reads sign-in client secrets through M3's internal call) | M3 | ADR 0006 A3 |
| **proposed (fix round 1):** `oaf.write_installation_secret(text, text, int, bytea, bytea)` | `oaf_app` (operator session), the maintenance role (M17 commands) | M3 | ADR 0006 *What this does not settle*; M03 OQ 1 |
| `oaf.enqueue_sweep_jobs()`, `oaf.enqueue_tenant_purge()`, `oaf.claim_tenant_purge()`, `oaf.complete_tenant_purge(uuid)` | per ADR 0006 A3 | M18 / M2 | ADR 0006 A3 (`enqueue_tenant_purge()` is for a tenant deleting **itself** only) |
| **proposed (fix round 1, R21):** `oaf.enqueue_tenant_purge_for(uuid)`, `oaf.revoke_tenant_credentials_for(uuid)` | `oaf_tenancy` only (called inside M2's cross-tenant definers) | M2 / M18, M2 / M1 | the argument is an `oaf.lifecycle_ops` row id written in the **current transaction**; the target tenant is read from that row, never from ctx; refused unless the row's `op` is `delete` (minor m2) and refused if the target is the caller's derived tenant |
| **proposed (fix round 1, R21):** `oaf.purge_tenant_authority_rows(uuid)` | the maintenance role | M2 (rows of M1's `oaf` tables) | grace-end purge of the `oaf` rows: `memberships`, any `credentials` left, `credential_grants`, `jobs`, `installations` (as buyer or as publisher), `broker_tokens`, `support_grant_links` (as buyer or publisher), `lifecycle_ops` (target = the tenant; minor m3), `tenant_links`; refuses unless `oaf.tenant_purge_claimed(uuid)` |
| **proposed (fix round 1, R21):** `oaf.current_credential_is_operator()` | `oaf_app`, `oaf_auth`, `oaf_tenancy`, and the owners `oaf_auth_settings_writer` (A133, A134), `oaf_egress_writer` (M10 A143, A144) and the installation-secret reader (M3 A142) (ruled 2026-11-03 (security check), review round 1) | M1 | true only for a live `session` whose subject is in `m01_identity.operators`; owned by **`oaf_operator_check`** (`NOLOGIN`, `SELECT` on `oaf.credentials` and `m01_identity.operators` only; minor m4); M2's and M13's operator definers call it. **It does not check a recent second factor** (minor m11): recency is `M01.require_operator`'s check in the application, which every operator endpoint runs before the definer. **Amended 2026-11-03 (run-ahead, oaf-api#16):** `oaf_operator_check` also holds `SELECT (family_id, second_factor_at, revoked, superseded_at)` on `m01_identity.refresh_tokens`, for A129 below (its existing `SELECT` on `oaf.credentials` already covers `refresh_family_id`; (ruled 2026-11-03 (run-ahead), review round 1)) |
| **ruled 2026-11-04 (oaf-api#210):** `oaf.current_credential_is_restore()` | `oaf_app` only | M1 | R16: a restore session is admitted only to `restoreCurrentTenant` and reads; `authorize` and M1's write check ask this, so a restore session cannot write even after the restore (README A145) |
| **A146 (ruled 2026-11-04, oaf-api#138 S1):** `oaf.current_delegation_actions() RETURNS text[]` | `oaf_app` (owner `oaf_tenancy`, revoked from `PUBLIC`, pinned) | M2 (migrated by M2's chain) | `STABLE`; the `actions` of the live `m02_tenancy.delegations` row whose `credential_id` is the presented credential's, and `{}` for any other credential; the only read path a delegation has to that table, which keeps its no-delegation wall. Owned by `oaf_tenancy`, not `oaf_owner`, because the table is `FORCE ROW LEVEL SECURITY` and `oaf_owner` does not bypass it (M02 section 2) |
| **A149 (ruled 2026-11-04, oaf-api#138 S1):** `oaf.minted_delegation(p_hash text, p_installation uuid, p_grant uuid) RETURNS TABLE (credential_id uuid, buyer_id uuid, expires_at timestamptz)` | `oaf_tenancy` only (called inside A70; owner `oaf_minting`, revoked from `PUBLIC`, pinned) | M1 / M2 | `STABLE`; the one delegation **this transaction** minted (`created_at = now()`) from the caller's own live `session` or `api_key`, for exactly the installation or the grant named (exactly one non-NULL), unrevoked and unexpired: its `credential_id`, buyer and expiry, or no row. `oaf_minting` gains `SELECT` on `oaf.credential_grants` for it. A70's owner holds no grant on `oaf.credentials`, so this is how it records the credential and its expiry |
| **A151 (ruled 2026-11-05, oaf-api#228; built in oaf-api PR #265):** `oaf.session_of(p_hash text) RETURNS TABLE (user_id uuid, refresh_family_id uuid, tenant_id uuid, auth_time timestamptz)` | `oaf_auth` only (owner `oaf_owner`, revoked from `PUBLIC`, pinned) | M1 | `STABLE`; how `oaf-auth` resolves a presented access token: one row only for a live session (`kind = 'session'`, not revoked, not expired on the database clock, a `subject_id` present, and `auth_method` not `restore`: a restore session is admitted only to `restoreCurrentTenant` and reads, R16, and none of this definer's callers is a read); an unknown, revoked, expired, non-session or NULL hash returns no row and does not raise. `oaf-auth` hashes the presented bearer and passes the hash; the raw token is never passed or logged |
| **A152 (ruled 2026-11-05, oaf-api#228; built in oaf-api PR #265; amended oaf-api#262, PR #272):** `oaf.tenant_two_factor_policy(p_tenant uuid) RETURNS TABLE (require_two_factor boolean, is_publisher_owner boolean)` | `oaf_auth` only (owner **`oaf_factor_policy`**, not `oaf_owner`, revoked from `PUBLIC`, pinned) | M1 | `STABLE`; the switch-time step-up policy of the target tenant. Answers only when the **current session's user**, resolved inside the definer from the presented credential (`app.credential_hash` and `app.tenant_id`, a live non-`restore` `session`) and never from an argument, has a membership in `p_tenant` whose tenant is **`active`, or `suspended` with that member its `owner`** (an owner may enter their own suspended workspace; oaf-api#262); otherwise no row. `require_two_factor` is the tenant's `tenant_auth_policy` value, `false` when it has no row; `is_publisher_owner` is `is_publisher AND role = 'owner'`. Owned by `oaf_factor_policy` because `oaf_owner` is not `BYPASSRLS` and `tenant_auth_policy` is `FORCE ROW LEVEL SECURITY`, so under `oaf_owner` the target's row is invisible and every answer would read `false` (section 1; accepted 2026-11-05) |
| **A153 (accepted 2026-11-05, oaf-api#228; built in oaf-api PR #265):** `oaf.owns_a_publisher_tenant() RETURNS boolean` | `oaf_auth` only (owner `oaf_factor_policy`, revoked from `PUBLIC`, pinned) | M1 | `STABLE`; `removeTwoFactor`'s publisher half: whether the presenting session's user (resolved as in A152, never an argument) is `owner` of **any** publisher tenant in **any** state, suspended included, which A152 cannot answer because it answers only for a tenant the user may switch into; `NULL` when the presented credential is not a live non-`restore` `session`, which the caller treats as a refusal; same owner and column grants as A152, no new privilege |
| **A142 (ruled 2026-11-03 (security check); moved to `oaf` 2026-11-05, oaf-api#226, PR #270):** `oaf.is_sign_in_provider_secret(p_secret uuid, p_provider text) RETURNS boolean` | `oaf_auth_settings_writer` only (owner `oaf_installation_secret_reader`, revoked from `PUBLIC`, pinned) | M3 (migrated by M3's chain) | M3's predicate for A134's handle check, specified in M03 section 1; in `oaf` rather than `m03_vault` because A134 is created by M1's chain and may call only its own schema and `oaf` definers |
| **A154 (accepted 2026-11-05, oaf-api#219, PR #274):** `oaf.count_purges_held_by_buyers() RETURNS bigint` | the maintenance role `oaf_maint` only (owner `oaf_purge`, revoked from `PUBLIC`, pinned) | M2 (migrated by M2's chain) | `STABLE`; the count of due, still-`deleted` tenants the grace-end purge claim passes over because some `tenants` row still names them as parent, on the claim's own three conditions; a count, never a tenant id (M02 section 2, *Grace-end purge*) |
| **proposed (fix round 1):** `oaf.issue_broker_token(text, uuid)`, `oaf.bind_broker_token(uuid, text)`, `oaf.revoke_broker_tokens(uuid)` | `oaf_worker` (`oaf-orchestrator`, `oaf-runner`) | M1 | write `oaf.broker_tokens`; each refuses a run id other than the presenting `run` credential's own run |
| **proposed (fix round 1):** `oaf.read_installation_key(int)` | M3's own code in `oaf-api`, under M13's service login `oaf_notify` only (never `oaf_app`; minor m8); not `oaf_auth` (ruling R23) | M3 | the wrapped installation data key of one version (or the current one for null), for `M03.seal_installation_value` / `open_installation_value`; owned like `oaf.read_installation_secret` |
| **proposed (cross-check):** `oaf.claim_run()` | `oaf_worker` | M9 | ruling R7: leases the run row (ADR 0013), picking round-robin across tenants within each tenant's cap, and mints the `run` credential through `oaf.mint_run_credential` in the same transaction, **with the lease's expiry**; in that transaction it also revokes the run credential and broker tokens of the run's previous claim (M09 fix I4) |
| **proposed:** `oaf.mint_run_credential(uuid, timestamptz)` | no application role; called only by `oaf.claim_run()` | M1 | ruling R7: M1's minting contract for run credentials; the second argument is the lease expiry, which becomes the credential's `expires_at` (M09 *Run credentials*: lifetime = one claim) |
| **proposed (fix round 1):** `oaf.renew_run_lease(uuid, bigint)` | `oaf_worker` (`oaf-orchestrator`) | M9 | M09 fix I3: the lease heartbeat; extends the lease and, in the same statement, `expires_at` of the credential that claim minted; a stale fencing renews nothing |
| **proposed (fix round 1):** `oaf.bind_run_credential(uuid, text)` | `oaf_worker` (`oaf-runner`) | M1 / M10 | M10 fix I10: sets `bound_runner_id` on the presenting `run` credential's row, once; refuses a run id other than its own run |
| **proposed:** `oaf.enqueue_trigger_run(uuid, text)` | `oaf_app` | M11 | ruling R6: the trigger profile's test button — one firing of the trigger row with a test firing key; refused unless the trigger belongs to the caller's derived tenant (fix round 1: was `(uuid)`, M9 / M11) |
| **proposed (fix round 1):** `oaf.resolve_webhook_endpoint(text)`, `oaf.enqueue_webhook_firing(uuid, text, jsonb)` | `oaf_worker` (`oaf-triggers`) | M11 | M11 fixes I11, I12: look up a webhook endpoint by its URL token (no credential yet; returns endpoint id, settings and the signing secret's M3 handle, no tenant data), then record the firing with a pre-allocated run id, count `max_starts_per_minute`, and return the **firing id** (a random uuid, the only key `oaf.firing_outcome` takes), the run id and the firing's **bound `job` credential**, which it obtains from `oaf.mint_bound_job_credential('webhook_firing', firing_id)` (fix round 3; ruling R31: the handler starts the run itself before it answers), keyed on the endpoint row. A keyed retry reopens only an `abandoned` row or one whose credential is dead, after `oaf.firing_outcome` (below) revoked every credential of it (fix round 5; README A80) |
| **proposed (fix round 3):** `oaf.mint_bound_job_credential(text, uuid)` | only the owners of `m05_tools.consume_oauth_flow` and `oaf.enqueue_webhook_firing` (pinned `EXECUTE` list; no application role) | M1 | (source kind `oauth_flow` or `webhook_firing`, source row id). Reads **no module table**: it calls that source module's own binding definer (`oaf.oauth_flow_binding(uuid)`, `oaf.firing_binding(uuid)`), which returns the row's tenant, its scope (the OAuth app's client-secret handle and the connection's secret handle; or the trigger id) and whether the row was consumed or inserted — or, for a webhook firing whose outcome `oaf.firing_outcome` reports uncommitted, reopened (fix round 4) — **in the current transaction**; refused otherwise. Mints a `job` credential in that tenant, bound to that row and scope, expiring in at most 10 minutes; an `oauth_flow` credential is single use (revoked by M1 when the token store completes, or at the callback's end), a `webhook_firing` one is revoked when the handler answers. **When a bound `webhook_firing` credential opens a scoped transaction, M1's scope-setting function takes its `oaf.credentials` row `FOR SHARE`** for that transaction, so `oaf.revoke_firing_credentials` (below), which takes the row `FOR UPDATE`, waits for a start already committing under it (M11 *When M9 does not answer the start in time*; M09 `get_triggered_run`; Task 12, residual m3-3). Owned by M1's minting role |
| **ruled 2026-11-16 (oaf-api#26):** `oaf.renew_run_credential(uuid, timestamptz)` | only the owner of `oaf.renew_run_lease` (pinned `EXECUTE` list) | M1 / M9 | README A164: extends the run's one live `run` credential and its live broker tokens to the given expiry (at most 24 hours ahead); never revives a revoked or expired credential (wall clock, re-checked after the row lock) and never shortens; M9's `renew_run_lease` calls it with an expiry within the lease |
| **ruled 2026-11-16 (oaf-api#384):** `oaf.record_runner_check(boolean, timestamptz)` | `oaf_app` only (owner `oaf_owner`, pinned; refused unless the caller holds the installation operator's credential) | M17 | README A165, specified in M17 section 2c: setup step 6's only writer; the later-started check decides it until the finish |
| **ruled 2026-11-16 (oaf-api#27):** `oaf.oauth_flow_binding(uuid)` | only the owner of `oaf.mint_bound_job_credential` (pinned `EXECUTE` list) | M5 | README A96, moved from `m05_tools` to `oaf` (Amendments (2026-11-16)); owner as A39; the flow's tenant, client-secret and connection-secret handles; refuses a flow not consumed in the current transaction |
| **ruled 2026-11-16 (oaf-api#27):** `oaf.firing_binding(uuid)` | only the owner of `oaf.mint_bound_job_credential` (pinned `EXECUTE` list) | M11 | README A97, moved from `m11_triggers` to `oaf` (Amendments (2026-11-16)); owner as A80; the firing's tenant, trigger and **firing key** (amended 2026-11-17, oaf-api#420); refuses a firing not inserted, or reopened, in the current transaction |
| **ruled 2026-11-16 (oaf-api#27):** `oaf.current_job_binding()` | `oaf_app` and M1's authorizer | M1 | README A162: no argument; the calling credential's own bound source kind, scope and revoked flag; the authorizer denies a credential known bound whose binding is unreadable or revoked, never falling back to plain-`job` reach |
| **ruled 2026-11-16 (oaf-api#27):** `oaf.revoke_current_bound_job_credential()` | `oaf_app` and `oaf_auth` | M1 | README A163: no argument; revokes the calling credential only, and only a bound `oauth_flow` or `webhook_firing` job (the token store's completion, or the callback's end) |
| **proposed 2026-11-17 (oaf-api#420):** `oaf.enqueue_firing_job_row(uuid, text, uuid, text, uuid)` | only the owner of M11's enqueue definers (`m11_triggers_definer`; pinned `EXECUTE` list) | M1 | README A169: one `oaf.jobs` row for a schedule firing or a watcher poll. It records the trigger, the firing key and the watcher's connection secret on the job row, from the calling M11 definer, which read them from its own row. `oaf.dequeue_job()` then mints a bound `job` for that row (*Amendments (2026-11-17, oaf-api#420)*). Owned by M1's minting role |
| **ruled 2026-11-17 (oaf-orchestrator#61):** `oaf.current_credential_person()` | `oaf_app` only (pinned `EXECUTE` list) | M1 / M9 | README A170: no argument; `RETURNS uuid`, `STABLE`; the user behind the credential in scope: a `session`'s user, an `api_key`'s `api_keys.created_by` only while that user is a member of the key's tenant, NULL for every other kind, for a key with no such member (a buyer's first key and its successors) and with no live credential. Owner `oaf_key_revoker`, which gains `SELECT (created_by)` on `api_keys`; the body reads the credential only through `oaf.current_credential_kind()`, `oaf.current_subject()`, `oaf.current_tenant()` and `oaf.current_credential_id()`, so it cannot be aimed at another credential. M9 stores it as `created_by_user` and compares it on answer (*Amendments (2026-11-17, oaf-orchestrator#61)*) |
| **ruled 2026-11-18 (oaf-api#481):** `oaf.current_run_thread()` | `oaf_app` only (pinned `EXECUTE` list) | M1 / M6 | README A173: no argument; `RETURNS text`, `STABLE`; NULL unless the credential in scope is a `run`, else the thread its recorded `RunScope.thread_id` names (NULL when none), read from `run_scopes` for `oaf.current_tenant()` and `oaf.current_subject()` only, so it cannot be aimed at another run. M6's thread-message wall and read policy use it (ruling R13) |
| **ruled 2026-11-19 (oaf-orchestrator#104):** `oaf.bound_trigger_target()` | `oaf_app` only (pinned `EXECUTE` list) | M11 | README A174: no argument; owner `m11_triggers_definer`; the trigger the calling credential's live firing binding names (read through A162, never an argument), in `oaf.current_tenant()`, its row taken `FOR SHARE` to commit; answers that row's pinned target and `source_node_id`, which M9's triggered start compares with the request and starts the run at (added by oaf-kernel#216; the node id by oaf-orchestrator#104) |
| **ruled 2026-11-28 (OpenAgenticFramework#628):** `oaf.current_run_on_behalf_of()` | `oaf_app` only (pinned `EXECUTE` list) | M1 / M11 | README A175: no argument; `RETURNS text`, `STABLE`; NULL unless the credential in scope is a `run`, else the user its recorded `RunScope.on_behalf_of_user_id` names (NULL when none), read from `run_scopes` for `oaf.current_tenant()` and `oaf.current_subject()` only, so it cannot be aimed at another run. A service that resolves a forwarded run credential names the actor through it as this module's source table does (built in oaf-api#641; first caller oaf-triggers#53) |
| **ruled 2026-11-17 (oaf-triggers#24):** `oaf.dequeue_firing_job(text)` | `oaf_triggers_worker` only (pinned `EXECUTE` list; the body refuses every other `session_user`) | M1 / M11 | README A171: one due firing job of one firing kind, A169's row, with a `job` credential bound to that row (`bound_source_kind` the kind, `bound_source_id` the job, scope `{trigger_id, firing_key}` or `{trigger_id[, secret_id]}`), subject the job, 15 minutes; a job of a tenant that is no longer `active` is cancelled, not handed out; a lapsed lease is taken again and the earlier credential revoked first. Owner `oaf_minting`. Built by oaf-api#421 for `oaf_worker` and moved to the trigger service's own login by oaf-triggers#24 |
| **phase 5 start (glue#57):** `oaf.delivery_binding(uuid)` | only the owner of `oaf.mint_bound_job_credential` (pinned `EXECUTE` list) | M12 | README A186; owner as A18; the delivery's tenant and the one subscription and one signing secret its job may reach; refuses a delivery that is not `queued` or whose subscription is inactive or paused. M12's half of the bound-job shape, as `oaf.firing_binding` is M11's |
| **phase 5 start (glue#57):** `oaf.dequeue_delivery_job()` | `oaf_worker` only (pinned `EXECUTE` list; the body refuses every other `session_user`) | M1 / M12 | README A190: takes one delivery job whose `next_attempt_at` has arrived and mints the `job` credential bound to its delivery row through A95 and A186, as `oaf.dequeue_firing_job` does for a firing. Every attempt is minted here, the first and the retries alike, so there is one minting site and no credential outlives the attempt it was made for. Owner `oaf_minting` |
| **phase 5 start (glue#57):** `oaf.finish_delivery_job(uuid, integer, text)` | `oaf_worker` only (pinned `EXECUTE` list; the body refuses every other `session_user`) | M1 / M12 | README A187: only under the credential A95 minted for that delivery job; records the attempt, sets the next attempt time or the final status, and revokes that credential either way, as `oaf.finish_firing_job` does for a firing. Owner `oaf_minting` |
| **ruled 2026-11-17 (oaf-triggers#24):** `oaf.finish_firing_job(uuid, boolean)` | `oaf_triggers_worker` only (pinned `EXECUTE` list; the body refuses every other `session_user`) | M1 / M11 | README A172: only under the credential A171 minted for that job; done, back to the queue after a back-off, or cancelled after the tenth attempt; revokes that credential either way. Owner `oaf_minting` |
| **proposed (fix round 5; listed here in Task 12):** `oaf.revoke_firing_credentials(uuid)` | only the owner of `oaf.firing_outcome` (pinned `EXECUTE` list; no application role) | M1 / M11 | README A105: revokes **every** credential bound to that `webhook_firing` row (`bound_source_kind = 'webhook_firing'`, `bound_source_id` = the argument), taking each row `FOR UPDATE`, so it waits for a start holding one `FOR SHARE` (above); reads no module table and returns nothing about the tenant. Owned by M1's minting role |
| **proposed (fix round 4; listed here in Task 12):** `oaf.firing_outcome(uuid)` | `oaf_worker` (M11's handler role in `oaf-triggers`; `oaf_worker` is shared by four services, so this pins a role, not a service — the bound is the firing id, a random uuid) | **M11** (written and migrated by M11's repository; owner M11's function owner with `SELECT, UPDATE` on `m11_triggers.trigger_firings` only and `EXECUTE` on `m09_orchestrator.run_committed(uuid)` and `oaf.revoke_firing_credentials(uuid)`) | README A100: keyed on the delivery's firing row, no tenant credential; in one transaction, row `FOR UPDATE`: revokes every credential of the firing through `oaf.revoke_firing_credentials`, asks `m09_orchestrator.run_committed` for the row's pre-allocated run id, records `started` or `abandoned`; returns only `committed` / `not_committed` and the run id (M11 section 2) |
| **proposed (Task 12 fix round 2, Ruling (2026-10-29) T13; T16):** `oaf.enqueue_signup_key_job(uuid)` | `oaf_auth` (sign-up) and `oaf_tenancy` (restore) only | M1 / M3 | the argument is a lifecycle row **of the current transaction**: a `create` row by `signup` (sign-up), or a `restore` row of a tenant whose `signup` row is still `pending_key` (T16); refused otherwise; the tenant from that row, never an argument; inserts one `oaf.jobs` row of kind `create_tenant_key` keyed on the `signup` row, idempotent per row, which M3's key worker in `oaf-api` takes through `m03_vault.dequeue_tenant_key_job()` and retries until the key exists (M03 *Sign-up's key*). Owned by M1's minting role |
| **ruled 2026-11-03 (oaf-api#124):** `oaf.destroy_tenant_keys_for(uuid)` | `oaf_tenancy` only (M2's `delete_buyer_tenant`) | M3 | ruling R21; M03 section 2, *Another tenant's key*: owner `oaf_vault_lifecycle`, target from the current transaction's `delete` lifecycle row, refuses the caller's own tenant |
| **proposed (fix round 1):** `oaf.enqueue_due_schedules()` | `oaf_worker` (`oaf-triggers`) | M11 | M11 fix I12: due `schedules` rows across tenants, missed-run policy applied, one firing job per due slot, keyed on the schedule rows |
| **proposed:** `oaf.enqueue_due_waits()` | `oaf_worker` | M9 | ruling R6: timer and deadline wake-ups keyed on M9's `waits` rows |
| **proposed:** `oaf.enqueue_watcher_polls()`, `oaf.enqueue_email_intake(text)` | `oaf_worker` (`oaf-triggers`) | M11 | ruling R6: keyed on the watcher rows and on the email address row found by its local part (fix round 1: was `(uuid)`) |
| **phase 5 start (glue#57):** `oaf.enqueue_webhook_delivery(uuid, text, text)` | `oaf_worker` only (pinned `EXECUTE` list) | M12 (phase 5) | ruling R6: keyed on the delivery row. **Not `oaf_app`**, which this row carried from phase 0 while A18 said `oaf_worker` only: it runs inside an event job, never in an API request, and the API's login holding it would let a request queue deliveries for an event it only knows the id of |
| **proposed:** `oaf.enqueue_oauth_refresh(uuid)` | `oaf_worker` | M5 | ruling R6: keyed on the connection row |
| **proposed (fix round 1):** `oaf.enqueue_due_oauth_refreshes()` | `oaf_worker` (`oaf-api`'s refresh loop) | M5 | M05 fix I14: one refresh job per connection whose access token expires within 10 minutes, keyed on the connection rows |
| **withdrawn (fix round 2, rulings R33, R38):** `oaf.read_outbox(text, bigint, int)`, `oaf.enqueue_event_job(text, uuid, text)`, `oaf.tenant_lifecycle_event(uuid)` | — | — | a generic definer reading another module's table by name is what R24 forbids. Replaced by **each emitting module's own definers**: `<schema>.read_outbox(bigint, int)` (owner `<schema>_outbox_reader`, `SELECT` on that outbox only), `<schema>.enqueue_event_job(uuid, text)` (one `job` per consumer and event, tenant from that module's event row) and M2's `m02_tenancy.tenant_lifecycle_event(uuid)` (README *Event consumers*). The job they enqueue is written through `oaf.enqueue_event_job_row(uuid, text, uuid, text)` below |
| **proposed (fix round 2, R38):** `oaf.enqueue_event_job_row(uuid, text, uuid, text)` | the module event-job owners (`<schema>_event_jobs`) only | M1 | inserts one `oaf.jobs` row (tenant, consumer, event id), idempotent on (consumer, event id); reads no module table — the tenant comes from the calling module definer, which read it from its own event row. Its `EXECUTE` list is pinned by the guard, and `consumer` must be one of the fixed consumer names (`m06`, `m08`, `m13`, `m14`, `m15`, and `m12` from phase 5 start, 2027-01-01, glue#57, which is how an outbound webhook's event becomes a job), else refused (minor m-D) |
| **proposed (fix round 1):** `oaf.publish_catalogue_entry(uuid)` | `oaf_app` | M14 | M14 fix I19: keyed on the publisher's `template_versions` row; writes the installation-scope catalogue entry |
| **proposed (fix round 1; changed in fix rounds 2 and 3, rulings R27, R33; Ruling (2026-10-29) T9):** `oaf.redeem_file_link(uuid, text)` | `oaf_app` | **M18** (written and migrated by M18's repository; owner **`m18_link_lookup`**, `NOLOGIN BYPASSRLS` with `SELECT` on `m18_files.file_links` only and `EXECUTE` on `oaf.mint_file_link_credential`; no `UPDATE` anywhere) | keyed on the `file_links` row and its secret (verified inside, against the stored hash): refuses an expired or wrong-secret link, writes nothing, then calls `oaf.mint_file_link_credential` with the row's **`tenant_id`**, link id, `issuing_credential_id`, file id and method; never reads `oaf.credentials` itself and never adopts the issuing credential. Every later step runs under the minted `file_link` credential with RLS (M18) |
| **proposed (fix round 2; changed in fix round 3, R27; Rulings (2026-10-29) T9, T14):** `oaf.mint_file_link_credential(uuid, uuid, uuid, uuid, text, timestamptz)` | the owner of `oaf.redeem_file_link` only | M1 | (link row's tenant, link id, issuing `credential_id`, file id, method, link expiry): refuses unless the issuing credential is live **and its `tenant_id` equals the link row's tenant**; for a `PUT` link the partial unique index makes a second credential fail (single use, race-free); mints a `file_link` credential in that tenant bound to that link, reaching only that file and method, expiring at the end of the request (never after the link), and records on it the issuing credential's id, kind and subject **read from M1's own `oaf.credentials` row** (T14: the audit actor is never a caller argument); returns its bearer value for the request's `scoped_transaction` and its non-secret `credential_id`. Owned by M1's minting role |
| **proposed (fix round 3, R27; Rulings (2026-10-29) T9, T14):** `oaf.current_credential_id()`, `oaf.current_file_link()` | `oaf_app` (the first also by the owner `oaf_key_revoker`, A130, ruled 2026-11-03 (security check), review round 1; the first also as the column default of `m18_files.file_links.issuing_credential_id`, which no application role may insert or update directly); the second also by the owner of `m13_observability.record_link_audit` | M1 | the `credential_id` of the credential in scope; and, under a `file_link` credential, its `(link_id, file_id, method, issuer_kind, issuer_subject_id)` — what M18's `files` and `outbox` policies, `oaf.complete_link_upload`, M3's `m03_vault.file_key_for_link()` and M13's `record_link_audit` (for the actor, T14) read |
| **proposed (fix round 4; listed here in Task 12; Ruling (2026-10-29) T9):** `oaf.complete_link_upload(uuid, bigint, text)` | `oaf_app` | **M18** (written and migrated by M18's repository; owned by M18's table-owner role under `FORCE` row-level security, never `BYPASSRLS`; `EXECUTE` on `m13_observability.record_link_audit`) | README A102: (link id, size, digest); runs under the link's own `file_link` credential; refuses unless `oaf.current_credential_kind()` is `file_link` and `oaf.current_file_link()` names this link id, its file and `PUT`, and the file is `pending`; then, through the `files` and `outbox` policies that admit that credential for that file only, marks the file `stored`, writes `file.file.stored` and records the audit entry through `m13_observability.record_link_audit` (M18 *Completing an upload through a link*) |
| **proposed (fix round 2, R34):** `oaf.rotate_api_key()` | `oaf_app` | M1 | `rotateCurrentApiKey`: the presenting `api_key` (from the credential, never an argument) must be `self_rotating`; mints its successor with the same role, scope and rate limit and `expires_at = least(now() + the original lifetime, now() + 1 year)` (fix round 3, ruling R39), revokes the presenting key in the same transaction, and returns the new value once. The **original lifetime** is `api_keys.expires_at - api_keys.created_at` of the presenting key (`created_at` is in section 1) (ruled 2026-11-03 (run-ahead), oaf-api#16) |
| **proposed:** `oaf.mint_buyer_api_key(uuid)` | `oaf_app` | M1 / M2 | rulings R16, R21, R34 (fix round 2): the argument is the `create` lifecycle row that `m02_tenancy.create_buyer_tenant` wrote **in the current transaction** (`op = 'create'`, `by = 'publisher'`, `txid` current); refused for any other row, so a buyer key is minted once, at creation, and never later; mints an **admin-role**, `self_rotating` key expiring at `least(now() + the buyer first-key lifetime, now() + 1 year)` (R39; the definer clamps it too, minor m3-5) and writes its `m01_identity.api_keys` row in the buyer's tenant, so it is owned by **`oaf_crossmint`** (`NOLOGIN BYPASSRLS`; grants as in section 1; owns nothing else) |
| **A129 (ruled 2026-11-03 (run-ahead), oaf-api#16):** `oaf.current_session_second_factor_at()` | `oaf_app` only | M1 | `RETURNS timestamptz`, `STABLE`, owner `oaf_operator_check`: the `second_factor_at` of the family's newest unrevoked row (`superseded_at IS NULL`) for the `session` credential in scope (ruled 2026-11-03 (run-ahead), review round 1); NULL for any other kind, a revoked or expired credential, or a subject not in `m01_identity.operators`. `require_operator` compares its recency in SQL (see *Operator two-factor*) |
| **A130 (ruled 2026-11-03 (run-ahead), oaf-api#16):** `oaf.revoke_api_key(p_api_key uuid) RETURNS boolean` | `oaf_app` | M1 | owner **`oaf_key_revoker`** (ruled 2026-11-03 (run-ahead), review round 1) (section 1; not `BYPASSRLS`, so the `api_keys` tenant policy applies in the caller's derived tenant). The caller must be a live `session` or `api_key`, else `auth.unauthenticated`. Finds the key by `api_keys.id = p_api_key`, then sets `api_keys.revoked_at = now()` and `oaf.credentials.revoked = true` (joined by `api_keys.credential_id`) **in one statement sequence of one transaction**; returns false unless both rows matched and were unrevoked (the route answers `auth.api_key_not_found` 404, the same answer for revoked, unknown and other-tenant keys: no oracle). **The definer enforces the admin role itself** (ruled 2026-11-03 (security check); supersedes the application-only check): before it reads the target key it takes the caller's role, for a `session` from the `oaf.memberships` row with `user_id = oaf.current_subject()` and `tenant_id = oaf.current_tenant()`, for an `api_key` from the caller's own unrevoked `api_keys` row (`credential_id = oaf.current_credential_id()`), and refuses `auth.forbidden` (403) unless that role is `admin` or `owner`, so a route that skips `standing()` still revokes nothing. The statements read only section 1's columns; the `oaf.credentials` update is bounded by `kind = 'api_key'` and `tenant_id = oaf.current_tenant()` as well as the joined `credential_id`. Pattern `oaf.revoke_delegations` |
| **A131 (ruled 2026-11-03 (run-ahead), oaf-api#16):** `oaf.create_first_admin_rows(p_email text, p_password_hash text, p_name text, p_language text, p_verifier_hash text, p_setup_token_hash text) RETURNS TABLE(user_id uuid, handoff_code text)` | `oaf_app` | M1 | owner `oaf_setup_writer`; refuses `setup.token_invalid` unless `oaf.check_setup_token(p_setup_token_hash, 'first_run')` passes (purpose `first_run`; the token is **checked, not consumed**: setup continues (ruled 2026-11-03 (run-ahead), review round 1)); then takes `pg_advisory_xact_lock(3, 0)`, **before** the no-users check, so concurrent calls serialise (ruled 2026-11-03 (run-ahead), review round 1); refuses `auth.setup_already_done` (409) when any `users` row exists; email stored trimmed and lowercased; language `en` or `es`, else 22023; inserts the user (email verified), the password login method, the operator row and a `login_attempts` handoff row (`user_id`, `handoff_issued_at`, `handoff_code_hash`, `verifier_hash`; needs OpenAgenticFramework#178; the code is generated here and returned once). `p_password_hash` is a hash, which is acceptable as a definer argument; statement logging must not record `oaf_app`'s definer arguments (`log_statement` and `auto_explain` off for them). `SetupHooks.create_first_admin` calls it; M17's `createFirstAdmin` runs it and `m02_tenancy.create_personal_tenant(name, language, user, setup token)` in **one transaction** (M17 section 2c) |
| **A132 (ruled 2026-11-03 (run-ahead), oaf-api#16):** `oaf.reset_operator_rows(p_email text, p_password_hash text, p_verifier_hash text, p_setup_token_hash text) RETURNS TABLE(user_id uuid, handoff_code text)` | `oaf_app` | M1 | owner `oaf_setup_writer`; **consumes the token itself** as its first statement through `oaf.consume_setup_token(p_setup_token_hash, 'recovery')` and refuses `setup.token_invalid` when that returns false, which includes any token of another purpose, so a `first_run` token is never accepted; the recovery route no longer consumes it first (ruled 2026-11-03 (run-ahead), review round 1). Matches `p_email` (first argument, trimmed and lowercased) to a `users` row that is in `operators`, else `auth.user_not_found` (ruled 2026-11-03 (run-ahead), review round 1); replaces that operator's password hash, deletes their `two_factor` row (`WHERE user_id =` that operator's id, the only `DELETE` either body runs, so no other user's row is touched; ruled 2026-11-03 (security check)), revokes all their sessions through `oaf.revoke_all_sessions`, writes a handoff row as A131 does (same dependency on OpenAgenticFramework#178); the hash-argument and statement-logging note of A131 applies. `SetupHooks.reset_operator_access` calls it |
| **A133 (ruled 2026-11-03 (run-ahead), oaf-api#16):** `oaf.write_signup_policy(p_policy text, p_domains text[])` | `oaf_app` | M1 | owner **`oaf_auth_settings_writer`** (ruled 2026-11-03 (run-ahead), review round 1) (section 1); refuses `auth.operator_required` unless `oaf.current_credential_is_operator()`; the route runs `require_operator(recent_second_factor=True)` first. `p_domains` are lowercase bare domains, no wildcard; `open` with `[]` means every domain. Raises 22023 (route `request.validation`) on a NULL `p_policy`, a NULL `p_domains`, a `p_policy` outside `invite_only` / `open`, and an empty `p_domains` for a policy that needs domains (ruled 2026-11-03 (run-ahead), review round 1). Writes `signup_mode` and `signup_email_domains` only. Audited with `M13.record_installation_audit` by the route, in the same transaction, carrying no secret; the definer touches no M13 table (ruled 2026-11-03 (security check)) |
| **A176 (amended 2026-12-09):** `oaf.write_workspace_creation(p_mode text)` | `oaf_app` | M1 | owner `oaf_auth_settings_writer`, as A133; refuses 42501 unless `oaf.current_credential_is_operator()`, 22023 for a NULL mode or one outside `anyone` / `operator`; writes `workspace_creation` only. The route runs `require_operator(recent_second_factor=True)` first |
| **A177 (amended 2026-12-09):** `oaf.may_create_workspace() RETURNS boolean` (`STABLE`) | `oaf_app`, `oaf_tenancy` | M1 | owner `oaf_auth_settings_writer`; true when `workspace_creation = 'anyone'`, or when the credential in scope is the operator's. M2's `create_my_workspace` asks it from inside its body, so M2 reads no M1 table (R24–R38) |
| **A134 (ruled 2026-11-03 (run-ahead), oaf-api#16):** `oaf.write_sign_in_provider(p_provider text, p_client_id text, p_issuer text, p_secret_handle uuid)` | `oaf_app` | M1 | same owner (`oaf_auth_settings_writer`), grant, `auth.operator_required` refusal and audit as A133; an unknown `p_provider` raises 22023; `p_issuer` required for `oidc` and `microsoft`, refused for `google` (22023); for `microsoft` refused 22023 unless it matches `^https://login[.]microsoftonline[.]com/([0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|organizations|consumers|common)/v2[.]0$` (the tenant id, or the operator's explicit choice of `organizations`, `consumers` or `common`; amended 2026-11-05, oaf-api#130, PR #279); otherwise refused 22023 unless it is an absolute `https://` URL naming a host (the issuer rule in section 3, `configureSignInProvider`, spelled identically here; accepted 2026-11-05, oaf-api#226, PR #270); refuses 22023 unless `oaf.is_sign_in_provider_secret(p_secret_handle, p_provider)` (A142, M3's predicate) is true, so a handle stored for another provider is refused like an unknown one, so a refusal never orphans a stored secret (ruled 2026-11-03 (run-ahead), review round 1); it reads no `m03_vault` table and rewrites only the provider's entry of `sign_in_providers` (ruled 2026-11-03 (security check)); the secret is an M3 installation secret handle, never the value |
| **A135 (ruled 2026-11-03 (run-ahead), review round 1):** `oaf.check_setup_token(token_hash text, purpose text) RETURNS boolean` | `oaf_app`, `oaf_setup_writer` | M1 / M17 | `STABLE`; true while the hash matches the current, unused, unexpired token **and** its purpose is `purpose`; consumes nothing. Same owner as `oaf.check_setup_token(text)`. A131 passes `'first_run'` |
| **proposed:** `oaf.mint_approval_link(uuid, uuid, timestamptz)` | `oaf_app` | M1 / M13 | ruling R16: pending action and recipient; tenant from the caller's credential |
| **proposed:** `oaf.mint_restore_session(uuid, text, uuid, uuid)` | `oaf_auth` only | M1 / M2 | rulings R16, R21: (user, hash, membership, family; the family argument is required, NULL raises 22023, and it must be a family of that user, ruled 2026-11-03 (run-ahead), oaf-api#158); a session admitted only to restore and reads, refused unless the membership's role is `owner` and `oaf.tenant_links` shows the tenant `deleted` with `purge_after` in the future |
| **proposed:** `oaf.claim_grace_end_purge()`, `oaf.complete_grace_end_purge(uuid)`, `oaf.tenant_purge_claimed(uuid)` | the maintenance role | M2 | ruling R16 and R6: keyed on M2's `purge_schedule` rows (ADR 0006 pattern) |
| **proposed:** `oaf.record_installation_access(uuid, uuid)` | `oaf_app` | M2 | ADR 0014 *Installation writes*; M02 section 2 |
| **proposed:** `oaf.consume_setup_token(text, text)`, `oaf.check_setup_token(text)`, `oaf.record_setup_step(text, int, text)`, `oaf.write_install_settings(text, text[], text)` | `oaf_app`; `oaf.consume_setup_token(text, text)` also `oaf_setup_writer`, which A132 calls it as (ruled 2026-11-03 (security check)) | M17 | M17 section 2c. `oaf.check_setup_token(text)` ignores purpose; A131 calls the purpose-taking overload `oaf.check_setup_token(text, text)` (A135) and A132 calls `oaf.consume_setup_token(text, 'recovery')` itself (ruled 2026-11-03 (run-ahead), oaf-api#16; (ruled 2026-11-03 (run-ahead), review round 1)) |
| **proposed (fix round 1):** `oaf.read_public_origins()` | `oaf_app`, `oaf_auth` | M17 | M17 section 2c: the recorded origins, for M1's cookie endpoints and M12 |
| **proposed (fix round 1):** `oaf.read_setup_status()`, `oaf.read_install_checks()`, `oaf.list_maintenance_records(text, int, text)`, `oaf.get_maintenance_record(uuid)` | `oaf_app` | M17 | M17 section 2c; the last two refuse unless `oaf.current_credential_is_operator()` |
| **proposed:** `<schema>.purge_tenant_rows(uuid)`, one per module schema with tenant tables | the maintenance role | each module | ruling R16; M02 *Grace-end purge*; owned and migrated by each module, listed here because each checks `oaf.tenant_purge_claimed(uuid)` |
| **proposed:** `oaf.claim_is_current(uuid, bigint)` | `oaf_worker` (`oaf-runner`) | M9 | M09 `claim_is_current`: keyed on the run row, returns no tenant data (ruling R6) |
| **proposed:** `oaf.claim_expired_runs()` | the maintenance role | M9 | ruling R6: run retention as installation maintenance, keyed on M9's `runs.retain_until` |
| **proposed:** `oaf.consume_runner_registration(text)`, `oaf.assign_remote_job(uuid)` | `oaf_worker` (`oaf-runner`) | M10 (phase 6) | M10 section 3: registration takes scope and tenant from the token row; assignment `FOR UPDATE SKIP LOCKED` |
| **proposed:** `oaf.tenant_id_tombstoned(uuid)` | `oaf_app`, `oaf_auth` | M18 / M2 | ADR 0006 A6: tenant creation refuses a tombstoned id |
| **proposed:** aggregates `oaf.queue_depth()`, `oaf.provider_error_rates()` | `oaf_app` (owner `oaf_fleet`) | M9, M4 | platform health counts with no tenant data, as `oaf.buyer_health()`. `oaf.provider_error_rates() RETURNS TABLE(kind text, error_rate double precision)`, `STABLE`: per `providers.kind`, `count(*) FILTER (WHERE status = 'error')::double precision / count(*)` over the last hour of `usage_records` (`status` is `ok` or `error`); kinds used by fewer than 3 tenants in the hour are omitted (`HAVING count(DISTINCT tenant_id) >= 3`); no tenant id, provider id or count is returned. `oaf_fleet` gets `SELECT (provider_id, tenant_id, status, at)` on `usage_records` and `SELECT (id, kind)` on `providers`, nothing else for this function (`oaf_fleet` keeps its other definers) (ruled 2026-11-03 (run-ahead), review round 1) (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17) |
| **proposed:** `oaf.current_subject()`; `oaf.add_membership(token_hash text) → uuid` (ruled 2026-11-01: executable by `oaf_app`; called by `acceptInvitation` under the **invitee's** `session`; the only argument is the sha256 of the invitation token; tenant, role and `team_ids` are read from that invitation row, never passed in; the user is `oaf.current_subject()`; refused with `auth.invitation_invalid` unless the row is not accepted, not revoked and unexpired (`auth.invitation_expired`), and with `auth.invitation_email_mismatch` unless the row's email equals the caller's verified email; in one statement sets `accepted_at` and inserts the membership and team memberships; returns the membership id; refused with `auth.invitation_invalid` when the invitation's tenant is not `active` in `oaf.tenant_links` (ruled 2026-11-01); its owner can read and update `invitations` and insert `memberships` and team members across tenants and nothing else. Its events (`identity.invitation.accepted`, `identity.member.added`) are written in the same transaction by `m01_identity.write_membership_events(uuid)`, owned by M1's module owner (not an `oaf` definer owner, R38), executable by `oaf_app` and by `oaf_invitation_accept` (A138, ruled 2026-11-03 (run-ahead), review round 1), accepting only a membership created in the current transaction (ruled 2026-11-01)), **`oaf.create_owner_membership(uuid)`** (fix round 2, ruling R36: pinned; **executable by `oaf_tenancy` only**; the argument is a `create` lifecycle row of the **current transaction** with `by` ∈ `signup`, `setup`, from which it takes both the tenant and `owner_user_id`; refuses any other row and a tenant that already has an owner; no free tenant or user argument), `oaf.set_member_role(uuid, text)`, `oaf.remove_membership(uuid)`; `oaf.member_profiles()`; ~~`oaf.my_memberships()`~~ (A7; withdrawn 2026-11-03 (run-ahead): replaced by A141; oaf-api#131's migration drops it); `oaf.revoke_tenant_credentials()` (self-deletion: **all** the caller's tenant's `credentials` and `jobs` rows); `oaf.resolve_broker_token(text)` (reads `oaf.broker_tokens`; the verified row is the token's own) | as needed | M1 | ADR 0014 *Not measured* ("Membership writes … must be a definer function deriving the inviting tenant from the caller's credential"); each needs an allowlist amendment (OQ 3) |
| `oaf.my_profile()` (A139) | `oaf_app` (owner the new `NOLOGIN` role `oaf_profile_owner`, not `BYPASSRLS`; pinned) | M1 | `RETURNS TABLE(user_id uuid, name text, email text, language text, theme text, two_factor_enrolled boolean)`: one row for the subject of the `session` credential in scope (`oaf.current_credential_kind()` is checked first, then `oaf.current_subject()`), none for any other kind; `two_factor_enrolled` is `enrolled_at IS NOT NULL` on `m01_identity.two_factor`. `role` and `membership_id` come from `oaf.member_profiles()` and `is_operator` from `oaf.current_credential_is_operator()`; `getCurrentUser` joins the three; a non-`session` credential is refused `auth.credential_kind_not_accepted` before A139 is called. **Owner `oaf_profile_owner`** (shared with A140) holds `SELECT (id, name, email, language, theme)` and `UPDATE (name, language, theme)` on `m01_identity.users`, `SELECT (user_id, enrolled_at)` on `m01_identity.two_factor`, and `EXECUTE` on `oaf.current_subject()` and `oaf.current_credential_kind()`; nothing else (no `password_hash`, no seed) (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131, review round 1) |
| `oaf.update_my_profile(text, text, text)` (A140) | `oaf_app` (pinned) | M1 | `(p_name, p_language, p_theme)`, returning the same row as `oaf.my_profile()`. `session` only; the user is `oaf.current_subject()`, never an argument; NULL means unchanged. Owner is the `NOLOGIN` role **`oaf_profile_owner`** (not `BYPASSRLS`; grants as for A139; replaces `oaf_profile_writer` and the `oaf_owner` ownership of A139). A non-`session` credential is refused `auth.credential_kind_not_accepted`. Audited by the route through `record_audit` (action `identity.user.updated`, the changed field names only, never values, never the email); the update and its audit entry commit in one transaction (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131, review round 1) |

M2's cross-tenant definers (`m02_tenancy.*`, owned by `oaf_tenancy`, ruling R21) and M3's
`m03_vault.create_tenant_key_for` and `oaf.destroy_tenant_keys_for` (both migrated by M3) are migrated by their own modules and
listed in M02 section 2 and M03 section 2; so are the per-module event definers of ruling R38
(`<schema>.read_outbox(bigint, int)`, `<schema>.enqueue_event_job(uuid, text)`,
`m02_tenancy.tenant_lifecycle_event(uuid)`; README *Event consumers*), the module-schema maintenance definers of the
event-consumer rule and M10's sweeper (`m09_orchestrator.on_tenant_lifecycle(uuid)`,
`m10_runner.on_tenant_lifecycle(uuid)`, `m10_runner.claim_box_sweep(int)`,
`m10_runner.complete_box_sweep(uuid)`, `m11_triggers.on_tenant_lifecycle(uuid)`,
`m14_templates.on_tenant_lifecycle(uuid)`). `oaf` definers whose semantic owner is M9, M11 or M18 (`oaf.firing_outcome`, `oaf.redeem_file_link`,
`oaf.complete_link_upload` among them) are written and migrated by that module's repository with grants
only on its own tables (M09 *Depends on*, M11 *Depends on*, M18 *Depends on*); M1's guard pins them by
signature like every other `oaf` definer. The README's amendment list A carries all of them.

### Definer functions in `m01_identity`

Migrated by M1's own chain, same rules as the `oaf` table above.

| Function | Executable by | Notes |
|---|---|---|
| **A150 (ruled 2026-11-04, oaf-api#232; building, oaf-api PR #264):** `m01_identity.issue_member_reset_token(p_membership_id uuid, p_token_hash text) RETURNS TABLE (email_token_id uuid, user_id uuid, email text, expires_at timestamptz)` | `oaf_app` only (revoked from `PUBLIC`, pinned) | `VOLATILE`; the one definer behind `createPasswordResetLink` (section 3). In this order: the credential kind must be `session`, else 42501; the caller is `admin` or `owner` of `oaf.current_tenant()` (also checked in `authorize`); the membership must be in the caller's tenant, else `auth.membership_not_found`, one answer for unknown and foreign ids; the target's role must be strictly lower than the caller's, else `auth.role_too_high`; the target user must not be a member of any other tenant, the operator, or enrolled in two-factor, else `auth.reset_link_not_allowed`; then it deletes the target's unused `password_reset` tokens (`used_at IS NULL`), inserts the new token's **hash** only, purpose `password_reset`, `expires_at = now() + interval '24 hours'` on the database clock, and returns the new token's id (`email_token_id`), the user id, email and expiry. The service generates the raw token, passes only its hash, and never logs or stores it. **Owner `oaf_reset_link`**, a new `NOLOGIN` role, not `BYPASSRLS`, whose only grants are `SELECT (id, email)` on `m01_identity.users`, `SELECT (user_id)` on `m01_identity.operators`, `SELECT (user_id, enrolled_at)` on `m01_identity.two_factor`, `INSERT` and `DELETE` on `m01_identity.email_tokens` with `SELECT (user_id, purpose, used_at)` on it (the columns the `DELETE` reads; never `hash`), and `USAGE` on the schema; and, from the `oaf` chain, `USAGE` on `oaf`, `EXECUTE` on `oaf.current_credential_kind()`, `oaf.current_tenant()` and `oaf.current_subject()`, and `SELECT` on `oaf.memberships` |

## 3. Public API

**Authentication** (served by `oaf-auth`). **The cookie-guarded endpoints are the nine marked †**:
`loginWithPassword`, `completeSecondFactor`, `completeLogin`, `refreshSession`, `switchTenant`, `stepUp`,
`logout`, `logoutEverywhere`, `createRestoreSession`. Each requires an `Origin` equal to a recorded UI
origin **and** `X-OAF-Auth: 1` (ADR 0009 point 4: login's final step of every method, and every endpoint
that reads the cookie); refused with `auth.origin_refused` or `auth.auth_header_required`. **This list is
the one M12 enforces** (M12 section 2a point 5 reads it from here); M12 checks in front and M1 again.
Access tokens are opaque bearer values in section 2's *Bearer value format* (`oafs_ten_<tenant hex>_<256
random bits as hex>`, amended 2026-11-01); the refresh token is the `__Secure-oaf_refresh` cookie,
`HttpOnly; Secure; Path=/v1/auth` (ADR 0009 points 1–3). **Plain-HTTP fallback (ADR 0009 point 11):**
when M17's recorded API public origin is `http://` on a non-loopback host, the cookie is named
`oaf_refresh` and set **without** `Secure`; the decision reads only the recorded origin, never the
request's scheme or `X-Forwarded-Proto`, and `auth_health().plain_http` raises the standing warning.

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/auth/sign-in-options` | `getSignInOptions` | — | `{methods[], sign_up: "invite_only" \| "open"}` | — | none |
| POST | `/v1/auth/sign-up` | `signUp` | `{email, password, name, language, invitation_token?}` | 202 `{verification: "sent" \| "not_configured"}` always, for an existing verified address too (no account oracle; `auth.email_taken` is no longer returned by `signUp`) (ruled 2026-11-03 (run-ahead), review round 1) | `auth.signup_closed`, `auth.signup_domain_not_allowed`, `auth.weak_password` (under 12 code points), `request.validation` (over 256), `auth.invitation_invalid`, `auth.invitation_expired`, `auth.invitation_email_mismatch` (ruled 2026-11-03 (run-ahead), oaf-api#128) | none |
| POST | `/v1/auth/email-verification` | `confirmEmailVerification` | `{token}` | 200 `{workspace: {membership_id, state: "setting_up" \| "active"} \| null, invitation_error?: code}` (creates the personal tenant unless invited, 6.1; `setting_up` until its key exists, Ruling (2026-10-29) T13; `null` when invited) | `auth.token_invalid`, `auth.token_expired`, and for an invited sign-up `auth.invitation_invalid`, `auth.invitation_expired`, `auth.invitation_email_mismatch` (A138 re-checks at confirmation and runs in a savepoint: when it refuses, the verification still commits and the 200 carries `workspace: null` and `invitation_error` with that code, so the user is never stuck unverified) (ruled 2026-11-03 (run-ahead), review round 1) | none |
| POST | `/v1/auth/invitation-code` | `confirmInvitationCode` | `{email, password, code}` | 200 as `confirmEmailVerification` for an invited sign-up: `{invitation_error?: code}`, the email verified either way | `auth.invitation_code_invalid` (400) for every miss: unknown email, wrong password, wrong or spent code, expired, revoked or accepted invitation, and an invitation made without a code; `request.validation` (password over 256 code points). A try is counted only once a pending password matched, before the code is checked; after 5 tries the code never works (amended 2026-12-09, oaf-api#61) | none |
| POST | `/v1/auth/login/password` † | `loginWithPassword` | `{email, password}` | `{access_token, expires_at}` + cookie, or, for a user with an enrolled `two_factor` row (`enrolled_at IS NOT NULL`) once the password verifies and `auth.email_not_verified` has been checked, `{second_factor_required: true, attempt_id}` with no session and no cookie (`second_factor_attempts`; accepted 2026-11-05, oaf-api#228, PR #265, superseding the phase 1 503) | `auth.invalid_credentials` (also a disabled account or one with no password), `auth.email_not_verified`, `auth.membership_not_found` (no `active` membership), `request.validation` (password over 256 code points) (ruled 2026-11-03 (run-ahead), oaf-api#128), `platform.unavailable` (503: when a login audit write fails, in which case the revocation of the new session and its family runs before the response and the response sets no cookie and returns no `access_token`) (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#128, review round 1). A wrong password for an enrolled user is `auth.invalid_credentials` exactly as for any account and counts as a failed login. Failed logins are counted per minute window on the database clock and written to the installation audit through M13 (actor `system:oaf-auth`, action `login_failed`, target `login/password`, no email or password); a success is audited under the new session (action `login`) (ruled 2026-11-03 (run-ahead), review round 1) | none |
| POST | `/v1/auth/login/second-factor` † | `completeSecondFactor` | `{attempt_id, code}` | `{access_token, expires_at}` + cookie; the new family records `auth_method` from the attempt and `second_factor_at = now()` with method `totp`, so `require_operator` passes straight after an operator's login (accepted 2026-11-05, oaf-api#228, PR #265) | `auth.second_factor_invalid` (a wrong code leaves the attempt usable; the fifth wrong code burns it; a user inside the 15-minute refusal window gets the same answer, section 1 `two_factor`), `auth.token_expired` (an unknown, consumed or expired attempt) | none |
| POST | `/v1/auth/login/start` | `startRedirectLogin` | `{provider: "google" \| "microsoft" \| "oidc", verifier_hash}` | `{redirect_url}` | `auth.provider_not_configured` | none |
| GET | `/v1/auth/callback/{provider}` | `handleProviderCallback` | provider's query | 302 to the recorded UI origin's `/auth/callback#code=<handoff code>` (the email-link shape; amended 2026-11-05, oaf-api#130, PR #279) with a one-time handoff code **in the fragment**; sets no cookie. **Microsoft is single-tenant by default:** a token is admitted only if its `iss` is `https://login.microsoftonline.com/{tid}/v2.0` for its own `tid` and that `tid` is admitted by the configured issuer (exactly that tenant; any but the consumer tenant for `organizations`; only it for `consumers`; any for `common`); a Microsoft entry with no issuer reads as not configured, with no fallback to `common` | `auth.provider_error` | none |
| POST | `/v1/auth/login/complete` † | `completeLogin` | `{code, verifier}` | `{access_token, expires_at}` + cookie, or `{second_factor_required: true, attempt_id}` with no cookie when the handoff's user has an enrolled `two_factor` row (the attempt records the redirect provider as its `auth_method`; accepted 2026-11-05, oaf-api#228, PR #265) | `auth.handoff_invalid`, `auth.verifier_mismatch`, `auth.membership_not_found` (no `active` membership; ruled 2026-11-03 (run-ahead), oaf-api#128) (the phase 1 503 for an enrolled user is withdrawn: oaf-api#228, PR #265) | none |
| POST | `/v1/auth/refresh` † | `refreshSession` | cookie | `{access_token, expires_at}` (+ rotated cookie, none inside the 10 s grace) | `auth.refresh_invalid`, `auth.refresh_reused`, `auth.step_up_required` | cookie only |
| POST | `/v1/auth/switch` † | `switchTenant` | `{membership_id}` | `{access_token, expires_at}`; the old token stays valid for its own tenant; no refresh token and no cookie, and the family's `last_tenant_id` moves to the target | `auth.unauthenticated` (the access token is not a live session, A151), `auth.refresh_invalid` (the cookie is not that session's family), `auth.membership_not_found` (malformed, unknown or another user's membership, all one answer; A136), `tenant.deleted`, `tenant.suspended` (for every role **but the owner**: an owner may switch into their own suspended workspace, M02's "can still sign in, read and export"), `auth.step_up_required` (A152 says the target requires a second factor and the family has none recorded), in that order; the family's row is read again under the family lock before minting (accepted 2026-11-05, oaf-api#262, PR #272) | `session` + cookie |
| POST | `/v1/auth/step-up` † | `stepUp` | `{code}` | 204 (records time and method on the family) | `auth.second_factor_invalid` | `session` + cookie |
| POST | `/v1/auth/logout` † | `logout` | — | 204 | — | `session` + cookie |
| POST | `/v1/auth/logout-all` † | `logoutEverywhere` | — | 204 (every session row and refresh family of the user revoked) | — | `session` + cookie |
| POST | `/v1/auth/restore-session` † | `createRestoreSession` | `{membership_id}` (a workspace deleted within its grace; listed by `listMyMemberships` with `state: "deleted"`) | `{access_token, expires_at}` — a session admitted only to `restoreCurrentTenant` and reads, through `oaf.mint_restore_session` (ruling R16) | `auth.membership_not_found`, `auth.restore_not_allowed` (not an owner), `tenant.invalid_state` (not deleted), `tenant.grace_expired`, `auth.step_up_required` | cookie only (deletion removed every `oaf.credentials` row of the tenant, but the user's refresh family is not a tenant credential) |
| POST | `/v1/auth/password-reset` | `requestPasswordReset` | `{email}` | 202 always (no account oracle); the mail carries `<first recorded UI origin>/auth/reset-password#token=<t>` (token in the fragment) and goes to any existing, non-disabled account, verified or not, without verifying it (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#128) | — | none |
| POST | `/v1/auth/password-reset/confirm` | `confirmPasswordReset` | `{token, password}` | 204; revokes the user's sessions | `auth.token_invalid`, `auth.token_expired`, `auth.weak_password` | none |

**Sign-in options and delivery off** (ruled 2026-11-03 (run-ahead), oaf-api#128). `getSignInOptions.methods` is `"password"` plus each provider configured in `sign_in_providers`. The sign-up domain rule (`email_domains`) is an exact, case-insensitive match on the part of the address after the last `@`. With email delivery off (`M13.email_delivery_configured` false), `signUp` **never returns a link** (the requester is the unverified party) and answers `202 {verification: "not_configured"}`; the account stays unverified and `loginWithPassword` answers `auth.email_not_verified`. Only `createInvitation` and `createPasswordResetLink` return a link, and only on `not_configured`, except that `createInvitation` always returns it to the installation operator (amended 2026-12-14). `requestPasswordReset` returns nothing and sends nothing then. Accepting an invitation link does not verify an email. An invited person verifies with the one-time code `createInvitation` returns beside the link (`confirmInvitationCode`, amended 2026-12-09, oaf-api#61). This answers open question 9.

**Sign-up and password login** (ruled 2026-11-03 (run-ahead), oaf-api#128; in `Identity` in `service.py` and `routes_members.py`).

- **Passwords:** 12 to 256 code points, not trimmed. Under 12 is `auth.weak_password` (400); over 256 is `request.validation` (400). Hashed with argon2id through `argon2-cffi` `PasswordHasher()` defaults; `users.password_hash` holds the PHC string. Sign-up inserts `login_methods(user_id, 'password', subject = the usr_ id)`.
- **`loginWithPassword`:** an unknown email, or a user with no password, is verified against a fixed dummy hash, so timing does not show whether the account exists. Exactly one argon2 verify runs on every path: a disabled user's real hash is verified first and only then refused, and the dummy hash is produced at start-up by the same `PasswordHasher()` so the cost matches (ruled 2026-11-03 (run-ahead), review round 1). A user with `disabled_at` set, or with no password, is `auth.invalid_credentials`. **Check order: the password first, then `auth.email_not_verified`**, so an unverified address is not confirmed to someone without the password. The tenant is chosen as A136 states.
- **Pre-hijack:** (ruled 2026-11-03 (run-ahead), review round 1) `signUp` never changes an existing user's password, name or language and never deletes another token. Every `verify_email` token row carries the pending values (`pending_password_hash`, `pending_name`, `pending_language`, section 1). A new account's user row is created with `password_hash` NULL; a sign-up for an existing unverified account only issues one more `verify_email` token with its own pending values. `confirmEmailVerification` applies the clicked token's pending values to the user, marks the email verified and burns every other unused `verify_email` token of that user. Invitation tokens are never deleted by a sign-up. A link therefore sets only the password chosen by whoever caused it to be sent, and **an unverified account never holds a session**. `signUp` answers 202 always: for an existing verified address it creates nothing, sends nothing in phase 1 (an account-exists mail is a follow-up) and still computes a password hash so timing matches. `auth.email_taken` is no longer returned by `signUp`.
- **Invited sign-up:** the invitation token travels with the sign-up. `signUp` runs A137 and stores the token's hash in `email_tokens.invitation_token_hash`; `confirmEmailVerification` runs A138 in its transaction, in a savepoint, after `email_verified_at` is set, so an invited user lands in the inviting workspace and `workspace` is `null`; if A138 refuses (for example the invitation expired meanwhile), the verification still commits and the 200 response carries `workspace: null` and `invitation_error` with the code (ruled 2026-11-03 (run-ahead), review round 1). **An invitation bypasses the sign-up policy and the domain list.** Accepting without the token, on a matching email alone, is refused. **An invited sign-up joins the inviting workspace and no personal workspace is created for it** (amended 2026-12-09, confirming the shipped behaviour): the person came to work in that workspace, and an empty one beside it is clutter they did not ask for. If A138 refuses, the person has no workspace; they can ask for a new invitation, or create a workspace of their own with `createMyWorkspace` where the installation allows it.
- **`completeLogin`** is one statement: `UPDATE m01_identity.login_attempts SET handoff_used_at = now() WHERE handoff_code_hash = :h AND handoff_used_at IS NULL AND handoff_issued_at > now() - interval '60 seconds' RETURNING user_id, verifier_hash`. No row is `auth.handoff_invalid` (400). A NULL `user_id` or a user with `disabled_at` set is also `auth.handoff_invalid` (no oracle), and a user with `email_verified_at` NULL is `auth.email_not_verified` (ruled 2026-11-03 (run-ahead), review round 1). A verifier whose sha256 does not match `verifier_hash`, an empty one included, is `auth.verifier_mismatch` (400), compared in constant time; **the code is burned either way**. (`handoff_used_at` is the single-use mark of the 60 s code, declared in section 1.)
- **`createPasswordResetLink`:** the caller is `admin` or `owner` of the tenant; the target's role must be strictly lower than the caller's (an owner may reset an admin), else `auth.role_too_high` (403); an unknown membership is `auth.membership_not_found`. Because `users` is global, the call is refused with `auth.reset_link_not_allowed` (403) when the target user is a member of any other tenant, is the installation operator, or has enrolled two-factor (ruled 2026-11-03 (run-ahead), review round 1). It is delivered through `send_email(ctx, "password_reset", ...)`, and the link is in the response only when the send answers `not_configured`. **Audit** (accepted 2026-11-05, oaf-api#268, PR #269): a success writes one entry, action **`identity.member.password_reset_link_created`**, the caller as actor, the membership as target and the membership and user ids as `after`, on the connection that issued the token, so the entry and the token commit together; if the entry cannot be written the token's transaction rolls back and the call answers **503 `platform.unavailable`** (no link, no mail, and the member's older tokens are not retired). A definer refusal (`auth.membership_not_found`, `auth.role_too_high`, `auth.reset_link_not_allowed`) writes one entry, action **`identity.member.password_reset_link_refused`**, in the caller's stream after the token's transaction has rolled back, naming the caller, the membership id as given and the code; a failure writing it is logged and the refusal stands. Neither entry carries a token, link, hash or address, and neither is an event (section 4 declares none). The service's own refusals before the definer write nothing.

**The signed-in user**

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/me` | `getCurrentUser` | — | `{user_id, name, email, language, theme, role, membership_id, is_operator, two_factor_enrolled, may_create_workspace}` (`may_create_workspace` from `oaf.may_create_workspace()`, so the UI offers the action only when it would be accepted; amended 2026-12-09): `user_id`, `name`, `email`, `language`, `theme` and `two_factor_enrolled` from `oaf.my_profile()` (A139), `role` and `membership_id` from `oaf.member_profiles()`, `is_operator` from `oaf.current_credential_is_operator()` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131) | — | `session` |
| PATCH | `/v1/me` | `updateCurrentUser` | `{name?, language?, theme?}` (M16 stores the theme and language choice here, ADR 0007 point 3). Validation, all `request.validation`: `name` trimmed 1 to 200 characters; `language` `en` or `es`; `theme` `light`, `dark` or `system`; an empty body, an explicit `null` or an unknown member is refused. Written through `oaf.update_my_profile` (A140); audited through `record_audit` (action `identity.user.updated`, the changed field names only, never values, never the email), the update and the audit entry in one transaction | same | `request.validation`, `auth.credential_kind_not_accepted` (a non-`session` credential) (ruled 2026-11-03 (run-ahead), review round 1) | `session` |
| GET | `/v1/me/memberships` | `listMyMemberships` | `limit`, `cursor` | `Page[{membership_id, workspace_name, role, state}]` (the top-bar switcher; `state` `deleted` offers "restore" to an owner within the grace; `setting_up` while a signed-up workspace's key is pending, Ruling (2026-10-29) T13; no tenant id). Served by `m02_tenancy.my_workspaces(p_after, p_limit)` (A141, M02 section 2): ordered by membership id, the cursor the last membership id; deleted rows are listed only while `purge_after > now()` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131). `limit` 1..100 (absent means 50; out of range is `request.validation`) (ruled 2026-11-03 (run-ahead), review round 1) | `request.validation`, `auth.credential_kind_not_accepted` (a non-`session` credential) (ruled 2026-11-03 (run-ahead), review round 1) | `session` |
| POST | `/v1/me/workspaces` | `createMyWorkspace` | `{name, language?}` (`name` trimmed 1 to 200 characters; `language` `en` or `es`, the caller's own when absent; an unknown member is refused) | 201 `{membership_id, workspace_name, role: "owner", state}`, the new membership as `listMyMemberships` lists it (`setting_up` until M3's key worker has keyed it; the route runs one key-worker pass right after the commit, so it is usually `active`). Served by M2's `m02_tenancy.create_my_workspace` (M02 section 2): the caller becomes the owner; no tenant id is returned. The UI then switches to it with `switchTenant` | `auth.operator_required` (403: the installation keeps workspace creation to the operator), `request.validation`, `auth.credential_kind_not_accepted` (a non-`session` credential), `tenant.deleted` (a session in a deleted workspace), `auth.forbidden` (a restore session) | `session` (amended 2026-12-09) |
| POST | `/v1/me/two-factor` | `startTwoFactorEnrollment` | — | `{otpauth_uri, enrollment_id}` (shown once) | `auth.two_factor_already_enrolled` | `session` |
| POST | `/v1/me/two-factor/confirmation` | `confirmTwoFactorEnrollment` | `{enrollment_id, code}` | 204 | `auth.second_factor_invalid` | `session` |
| DELETE | `/v1/me/two-factor` | `removeTwoFactor` | `{code}` | 204 | `auth.two_factor_required_for_role` (always for the operator and for an owner of a publisher tenant in any state, suspended included, answered by A153; accepted 2026-11-05, oaf-api#228, PR #265), `auth.second_factor_invalid` | `session` |
| POST | `/v1/me/password` | `changePassword` | `{current_password, new_password, code?}` (`code` required when the user has an enrolled `two_factor` row) | 204; the new password, burning the user's unused `password_reset` and `verify_email` tokens, closing their pending `second_factor_attempts`, revoking every **other** refresh family of the user with its sessions (the caller's family stays) and the audit entry `identity.user.password_changed` (caller's tenant stream, no value) commit together; a failed audit write rolls it back and answers `platform.unavailable` (amended 2026-12-09) | `auth.unauthenticated` (not a live session), `auth.current_password_invalid` (400; also a user with no password; audited as `login_failed` with that reason), `auth.weak_password`, `request.validation` (over 256 code points), `auth.second_factor_invalid` (code missing or wrong; counted as every code check is) | `session` (served by `oaf-auth`, forwarded as `/v1/me/two-factor` is; not †) |

**Members, invitations, teams, sharing** (tenant from the credential)

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/members` | `listMembers` | `limit`, `cursor`, `role?`, `team_id?` | `Page[Member]` | — | `session`, `api_key` |
| PATCH | `/v1/members/{membership_id}` | `updateMemberRole` | `{role}` | `Member` | `auth.membership_not_found`, `auth.last_owner`, `auth.role_too_high` | `session`, `api_key` (admin+) |
| DELETE | `/v1/members/{membership_id}` | `removeMember` | — | 204 | `auth.membership_not_found`, `auth.last_owner` | `session`, `api_key` (admin+) |
| POST | `/v1/members/{membership_id}/password-reset-link` | `createPasswordResetLink` | — | `{link \| null, sent: bool}` — a copyable link only when email delivery is not configured (6.1) | `auth.membership_not_found`, `auth.role_too_high` (unless the target's role is strictly lower than the caller's), `auth.reset_link_not_allowed` (the target is a member of any other tenant, is the installation operator, or has enrolled two-factor) (ruled 2026-11-03 (run-ahead), review round 1), `platform.unavailable` (503: the audit entry could not be written; nothing was issued; oaf-api#268, PR #269) | `session` (admin+) |
| POST | `/v1/invitations` | `createInvitation` | `{email, role, team_ids?}` | `Invitation` (`inv_…`) with `link` and a one-time `code` (8 characters, Crockford base32, shown `XXXX-XXXX`) only when email delivery is not configured or the caller is the installation operator (A46), and `sent`, whether the link was also emailed (amended 2026-12-14); only the code's argon2id hash is stored, and `listInvitations` never carries it | `auth.role_too_high`, `auth.already_member` | `session`, `api_key` (admin+) |
| GET | `/v1/invitations` | `listInvitations` | `limit`, `cursor`, `state?` | `Page[Invitation]` (no link); a pending invitation whose mail failed for good carries `delivery_error`, the reason word from `M13.undelivered_emails` (amended 2026-12-09) | — | `session`, `api_key` (admin+) |
| DELETE | `/v1/invitations/{invitation_id}` | `revokeInvitation` | — | 204 | `auth.invitation_invalid` | `session`, `api_key` (admin+) |
| POST | `/v1/invitations/acceptance` | `acceptInvitation` | `{token}` | `{membership_id}` | `auth.invitation_invalid`, `auth.invitation_expired`, `auth.invitation_email_mismatch` | `session` |
| GET | `/v1/roles` | `listRoles` | — | the five roles and, per role, the actions it allows | — | `session`, `api_key` |
| GET / POST | `/v1/teams` | `listTeams` / `createTeam` | `{name}` | `Page[Team]` / `Team` (`team_…`) | `auth.team_name_taken` | `session`, `api_key` (list: any; create: admin+) |
| GET / PATCH / DELETE | `/v1/teams/{team_id}` | `getTeam` / `updateTeam` / `deleteTeam` | `{name}` | `Team` / 204 | `auth.team_not_found`, `auth.team_name_taken` | `session`, `api_key` (write: admin+) |
| PUT / DELETE | `/v1/teams/{team_id}/members/{membership_id}` | `addTeamMember` / `removeTeamMember` | — | 204 | `auth.team_not_found`, `auth.membership_not_found` | `session`, `api_key` (admin+) |
| GET | `/v1/access/{target_kind}/{target_id}` | `getResourceAccess` | — | `{created_by, shares[]}` | `auth.resource_not_found` | `session`, `api_key` |
| PUT | `/v1/access/{target_kind}/{target_id}` | `setResourceAccess` | `{shares: [{team_id? , user_id?, actions[]}]}` (empty = kept to its creator) | same | `auth.resource_not_found`, `auth.action_not_shareable` | `session`, `api_key` (creator or admin+) |
| GET | `/v1/tenant/auth-policy` | `getTenantAuthPolicy` | — | `{require_two_factor}` | — | `session`, `api_key` (admin+) |
| PUT | `/v1/tenant/auth-policy` | `updateTenantAuthPolicy` | `{require_two_factor}` | same | — | `session` (owner) |

**API keys**

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/api-keys` | `listApiKeys` | `limit`, `cursor` | `Page[ApiKey]` (never the value) | — | `session`, `api_key` (admin+) |
| POST | `/v1/api-keys` | `createApiKey` | `{name, role, expires_at, scope? (phase 5), rate_limit? (phase 5)}` | `ApiKey` + `value` **shown once** (`key_…` id) | `auth.role_too_high`, `auth.expiry_required`, `auth.scope_invalid` (phase 5: `scope` names an action no module declares, or a target of an unknown kind; amended 2027-01-01, oaf-kernel#17), `request.validation` (also `expires_at` not in the future or more than one year out, raised by `oaf.mint_api_key` as 22023; ruled 2026-11-03 (run-ahead), oaf-api#16; phase 5: `rate_limit` outside 1–1,200, and an empty `actions` or `targets` set, whose names may all be real) | `session` (admin+) — a run, delegation or job credential cannot mint keys (ADR 0014) |
| PATCH | `/v1/api-keys/{api_key_id}` | `updateApiKey` | `{name?, role?}` | `ApiKey` (a lowered role applies on the next call) | `auth.api_key_not_found`, `auth.role_too_high`, `request.validation` | `session` (admin+) |
| DELETE | `/v1/api-keys/{api_key_id}` | `revokeApiKey` | — | 204 | `auth.api_key_not_found` (404; one answer for an unknown, an already revoked and another tenant's key, so there is no oracle; `oaf.revoke_api_key` returned false), `auth.forbidden` (403, a caller below `admin`, from `standing()` or from A130 itself; ruled 2026-11-03 (security check), review round 1) | `session`, `api_key` (admin+; checked by the application's `standing()` and again inside A130, which refuses `auth.forbidden`; ruled 2026-11-03 (run-ahead), oaf-api#16; ruled 2026-11-03 (security check)) |
| POST | `/v1/api-keys/current/rotation` | `rotateCurrentApiKey` | — | `ApiKey` + `value` **shown once**: the successor of the presenting key (same role, scope and rate limit; expiry at most one year after issue, R39); the presenting key is revoked in the same transaction (`oaf.rotate_api_key()`) | `auth.rotation_not_allowed` (the key is not `self_rotating`) | `api_key` only (fix round 2, ruling R34: a no-human buyer's key rotates **itself**; audited in the key's own tenant — the buyer's log — with source `api_key`, or `publisher` when the key's lineage was issued to the publisher by `createBuyerTenant` (`api_keys.created_by` = the publisher's actor; minor m-G); emits `identity.api_key.created` and `identity.api_key.revoked`). A publisher has no operation that mints a buyer key after `createBuyerTenant` |

`ApiKey` (ruled 2026-11-03 (run-ahead), oaf-api#16): `{api_key_id, name, role, expires_at, created_at, created_by, last_used_at, revoked_at, self_rotating, rotated_from}`, plus `value` once, at create or rotate. `last_used_at` is null in phase 1. `listApiKeys` lists `created_at DESC, id`, revoked keys included. `name` is 1 to 200 characters and not unique. `scope` or `rate_limit` sent in phase 1 is `request.validation`, as is an empty `PATCH` body. `PATCH` or `DELETE` of a revoked key is `auth.api_key_not_found`. A successor from `rotateCurrentApiKey` inherits `created_by` and `self_rotating` and records `rotated_from`.

**Installation operator** (no tenant; `require_operator` with a recent second factor)

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/operator/sign-in` | `getSignInSettings` | — | providers (client id, issuer, configured: bool — never the secret) | `auth.operator_required` | `session` |
| PUT | `/v1/operator/sign-in/{provider}` | `configureSignInProvider` | `{client_id, issuer?, client_secret}` (secret to M3, write-only, stored as an installation secret named `sign_in_provider_<provider>`, which is what binds the handle to its provider for A142; its handle goes to `oaf.write_sign_in_provider`, A134) | provider row | `auth.operator_required`, `auth.step_up_required`, `request.validation` (`issuer` missing for `oidc` or `microsoft`, or given for `google`; a `microsoft` issuer not matching A134's Microsoft pattern; or another `issuer` that is not an absolute `https://` URL naming a host: `https://`, a host starting with a letter or digit and holding only letters, digits, hyphens and dots, an optional port, and an optional path or query of printable ASCII without `#`, so no other scheme, no userinfo, no fragment, no whitespace, no bracketed IP literal and no bare host; the same pattern is enforced in the route and in A134, accepted 2026-11-05, oaf-api#226, PR #270) | `session` (`require_operator(recent_second_factor=True)` first; audited with `M13.record_installation_audit`, no secret; ruled 2026-11-03 (run-ahead), oaf-api#16) |
| POST | `/v1/operator/sign-in/{provider}/test` | `testSignInProvider` | — | `{redirect_url}` (a test sign-in, 6.15 step 5) | `auth.provider_not_configured` | `session` (not built with oaf-api#16; it is built with oaf-api#130; ruled 2026-11-03 (run-ahead), oaf-api#16) |
| GET / PUT | `/v1/operator/sign-up-policy` | `getSignUpPolicy` / `updateSignUpPolicy` | `{mode: "invite_only" \| "open", email_domains?: []}` | same | `auth.operator_required`, `auth.step_up_required`, `request.validation` (a domain that is not a lowercase bare domain, or has a wildcard) | `session` (`PUT` writes through `oaf.write_signup_policy`, A133, after `require_operator(recent_second_factor=True)`; `open` with `[]` means every domain; audited with `M13.record_installation_audit`, no secret; ruled 2026-11-03 (run-ahead), oaf-api#16) |
| GET / PUT | `/v1/operator/workspace-creation` | `getWorkspaceCreation` / `updateWorkspaceCreation` | `{mode: "anyone" \| "operator"}` | same | `auth.operator_required`, `auth.step_up_required`, `request.validation` | `session` (`PUT` writes through `oaf.write_workspace_creation`; replaces the value; amended 2026-12-09) |
| GET | `/v1/operator/directory/users` | `listUserDirectory` | `limit`, `cursor`, `search?` (part of the name or email) | `Page[{id, name, email, state: active \| unverified \| disabled, created_at, two_factor_enrolled, last_sign_in_at \| null, workspaces: [{workspace_id, workspace_name, role}]}]` — never a hash, seed, token or credential | `auth.operator_required`, `auth.step_up_required`, `request.bad_cursor` | `session` (operator, through `require_operator(recent_second_factor=True)`; read only; see *Amendments (2026-12-09, operator directory)*) |
| GET / PUT | `/v1/operator/auth-settings` | `getAuthSettings` / `updateAuthSettings` | `{buyer_first_key_days, access_token_minutes, operator_step_up_minutes}`, three of the `installation_auth_settings` singleton's values (section 2), created as 90 days, 15 min and 15 min. All three are **integers** and all three are **writable**; ranges `buyer_first_key_days` **1–365** (R39), `access_token_minutes` **1–15** and `operator_step_up_minutes` **1–15** — both of the latter cap at their default, so neither can ever **exceed** the 15-minute baseline ADR 0009 and *Operator two-factor* state. It is a **ceiling, not a ratchet**: a value already tightened to 1 can be put back to 15 by an operator whose second factor meets this operation's fixed 15 minutes (section 2 *Operator two-factor*, with its reason; ruled 2026-11-02 on OpenAgenticFramework#150, written by OpenAgenticFramework#152). A changed value applies from the next issuance or authorisation check, never retroactively, and is never cached (section 2, *When a changed setting takes effect*). A `PUT` **merges**: an omitted field is preserved, there is no reset-to-default, and the body must carry **at least one** of the three. An explicit `null` is refused — the singleton always holds all three. **Validation is atomic: a refusal leaves all three unchanged**, so a refused `buyer_first_key_days` cannot move the access-token or step-up policy on its way out. No **cross-field** rule is stated and none may be assumed: each field is checked against its own range only. **Concurrent `PUT`s are last-write-wins in phase 1** (ruled 2026-11-02 on OpenAgenticFramework#150, written by OpenAgenticFramework#152): there is no revision, `ETag` or `If-Match` on the settings object, and two writes of the **same** field, or a read followed by a write, can lose an update with no sign to either caller. Three facts make that tolerable, and all three are part of the ruling: the merge means writes of **different** fields do not collide, since an omitted field is preserved from the row as it stands when the write applies (the server holds no other reference point) — which holds only if the merge happens **in the write itself**: the statement updates the submitted columns only, or the route merges under a row lock (`SELECT ... FOR UPDATE`) in the same transaction; a route that reads the row unlocked, merges in the application and writes all three back does **not** meet this contract, because it can silently undo another session's tightened value; the ranges mean a lost update cannot leave any value outside its range; and **every `PUT` writes an M13 installation audit entry**, so a lost update is visible in the audit log even though the API gives the caller no sign of it. | `GET` the settings object; `PUT` the **resulting** settings, not the submitted fields: **the row exactly as this write left it, taken from the write's own `RETURNING`**, never from a later read. Under a concurrent write it tells the caller what its own write did, and another session's later write may already have replaced it; a contract test asserts the response equals the post-write row of its own statement, not the row a following `GET` returns (open question 21, ruled 2026-11-05). **200** on both, never 204. | `auth.operator_required`, `auth.step_up_required` — against a **fixed 15 minutes**, never `operator_step_up_minutes` (section 2 *Operator two-factor*: this operation writes that setting, so it must not be gated by it); on `PUT` only, `request.validation` (a value outside its range, a fraction, a `null`, or an empty body; `buyer_first_key_days` over **365** is R39's own refusal and sits beside the key-issuance cap rather than replacing it) | `session` |

**Ids minted:** `usr_` (user), `mbr_` (membership), `inv_` (invitation), `team_` (team), `key_` (API
key), `shr_` (share). No tenant id appears in any request.

## 4. Events

**Emitted** (in the transaction of the change, into `m01_identity.outbox`, read through the ADR 0015
pattern, ruling R10):

| `type` | Payload |
|---|---|
| `identity.user.signed_up` | `{user_id, method, invited: bool}` (tenant: the personal or inviting tenant) |
| `identity.member.added` | `{membership_id, user_id, role, via: "invitation" \| "sign_up" \| "setup"}` |
| `identity.member.role_changed` | `{membership_id, from_role, to_role}` |
| `identity.member.removed` | `{membership_id, user_id}` |
| `identity.invitation.created` | `{invitation_id, role}` (never the email or token) |
| `identity.invitation.accepted` | `{invitation_id, membership_id}` |
| `identity.invitation.revoked` | `{invitation_id}` |
| `identity.team.created` / `identity.team.updated` / `identity.team.deleted` | `{team_id}` |
| `identity.share.changed` | `{target_kind, target_id}` |
| `identity.api_key.created` | `{api_key_id, role, expires_at}` |
| `identity.api_key.role_changed` | `{api_key_id, from_role, to_role}` |
| `identity.api_key.revoked` | `{api_key_id}` (M12 drops its limit cache) |
| `identity.session.revoked` | `{user_id, scope: "logout" \| "everywhere" \| "password_reset"}` |
| `identity.delegation.revoked` | `{acting_tenant_id}`, in the tenant the delegation reaches |
| `identity.tenant_credentials.revoked` | `{}`, in the tenant whose credentials all ended |
| `identity.broker_token.revoked` | `{run_id}` (the broker drops its cache entry, ADR 0019 point 7) |

**Consumed:**

| `type` | From | Action |
|---|---|---|
| `tenancy.tenant.suspended`, `tenancy.tenant.reactivated`, `tenancy.tenant.deleted`, `tenancy.tenant.restored` | M2 | invalidate the admission cache for that tenant |
| `tenancy.tenant.publisher_status_changed` | M2 | re-read whether the tenant's owners need two-factor (ADR 0009 point 8) |
| `tenancy.tenant.purged` | M2 | drop any cache entry. Before it, M2's grace-end purge removed the tenant's `m01_identity` rows (invitations, teams, team members, resources, shares, API-key metadata, run scopes, auth policy) with `m01_identity.purge_tenant_rows(uuid)`, and its `oaf` rows (memberships, credentials, credential grants, jobs, installations, broker tokens, tenant link) with `oaf.purge_tenant_authority_rows(uuid)` (ruling R16; M02 *Grace-end purge*) |

## 5. Errors

| Code | Status | en | es |
|---|---|---|---|
| `auth.invalid_credentials` | 401 | The email or password is wrong. | El correo o la contraseña no son correctos. |
| `auth.current_password_invalid` | 400 | Your current password is not right. | Tu contraseña actual no es correcta. |
| `auth.email_not_verified` | 403 | Confirm your email address first. We sent you a link. | Primero confirma tu dirección de correo. Te enviamos un enlace. |
| `auth.invitation_code_invalid` | 400 | That code did not work. Check the email, password and code, or ask for a new invite. | Ese código no funcionó. Revisa el correo, la contraseña y el código, o pide una nueva invitación. |
| `auth.signup_closed` | 403 | Sign-up on this server is by invitation only. | En este servidor solo te puedes registrar con una invitación. |
| `auth.signup_domain_not_allowed` | 403 | Sign-up is not open to this email domain. | El registro no está abierto para este dominio de correo. |
| `auth.email_taken` | 409 | An account with this email already exists. | Ya existe una cuenta con este correo. |
| `auth.weak_password` | 400 | Choose a longer password. | Elige una contraseña más larga. |
| `auth.second_factor_invalid` | 401 | That code is not valid. Try the current code from your app. | Ese código no es válido. Prueba con el código actual de tu aplicación. |
| `auth.step_up_required` | 401 | This workspace needs your two-factor code. | Este espacio de trabajo necesita tu código de verificación en dos pasos. |
| `auth.origin_refused` | 403 | This request did not come from an allowed address. | Esta solicitud no vino de una dirección permitida. |
| `auth.auth_header_required` | 403 | This request is missing a required header. | A esta solicitud le falta un encabezado obligatorio. |
| `auth.two_factor_enrolment_required` | 403 | Set up two-factor verification before you continue. | Configura la verificación en dos pasos antes de continuar. |
| `auth.restore_not_allowed` | 403 | Only an owner can restore this workspace. | Solo un propietario puede restaurar este espacio de trabajo. |
| `auth.refresh_invalid` | 401 | Your session has ended. Sign in again. | Tu sesión terminó. Vuelve a iniciar sesión. |
| `auth.refresh_reused` | 401 | For your security, every session of this sign-in was closed. Sign in again. | Por tu seguridad, se cerraron todas las sesiones de este inicio de sesión. Vuelve a iniciar sesión. |
| `auth.handoff_invalid` | 400 | This sign-in link has expired or was already used. Start again. | Este enlace de inicio de sesión expiró o ya se usó. Empieza de nuevo. |
| `auth.verifier_mismatch` | 400 | This sign-in was started in another browser. Start again here. | Este inicio de sesión se empezó en otro navegador. Empieza de nuevo aquí. |
| `auth.provider_not_configured` | 400 | This sign-in option is not set up on this server. | Esta opción de inicio de sesión no está configurada en este servidor. |
| `auth.provider_error` | 502 | The sign-in provider did not answer correctly. Try again. | El proveedor de inicio de sesión no respondió bien. Inténtalo de nuevo. |
| `auth.membership_not_found` | 404 | Member not found. | No se encontró el miembro. |
| `auth.already_member` | 409 | This person is already a member of the workspace. | Esta persona ya es miembro del espacio de trabajo. |
| `auth.last_owner` | 409 | A workspace needs at least one owner. | Un espacio de trabajo necesita al menos un propietario. |
| `auth.role_too_high` | 403 | You cannot give a role higher than your own. | No puedes asignar un rol más alto que el tuyo. |
| `auth.reset_link_not_allowed` | 403 | You cannot create a password reset link for this member. | No puedes crear un enlace para restablecer la contraseña de este miembro. |
| `auth.invitation_invalid` | 404 | This invitation is not valid. | Esta invitación no es válida. |
| `auth.invitation_expired` | 410 | This invitation has expired. Ask for a new one. | Esta invitación expiró. Pide una nueva. |
| `auth.invitation_email_mismatch` | 403 | This invitation was sent to a different email address. | Esta invitación se envió a otra dirección de correo. |
| `auth.token_invalid` | 400 | This link is not valid. | Este enlace no es válido. |
| `auth.token_expired` | 410 | This link has expired. | Este enlace expiró. |
| `auth.two_factor_already_enrolled` | 409 | Two-factor verification is already set up. | La verificación en dos pasos ya está configurada. |
| `auth.two_factor_required_for_role` | 409 | Your role requires two-factor verification, so it cannot be removed. | Tu rol exige la verificación en dos pasos, así que no se puede quitar. |
| `auth.team_not_found` | 404 | Team not found. | No se encontró el equipo. |
| `auth.team_name_taken` | 409 | A team with this name already exists. | Ya existe un equipo con este nombre. |
| `auth.resource_not_found` | 404 | Not found. | No se encontró. |
| `auth.action_not_shareable` | 400 | That permission cannot be shared. | Ese permiso no se puede compartir. |
| `auth.api_key_not_found` | 404 | API key not found. | No se encontró la clave de API. |
| `auth.expiry_required` | 400 | An API key needs an expiry date. | Una clave de API necesita una fecha de vencimiento. |
| `auth.operator_required` | 403 | Only the installation operator can do this. | Solo el operador de la instalación puede hacer esto. |
| `auth.setup_already_done` | 409 | This server is already set up. | Este servidor ya está configurado. |
| `auth.user_not_found` | 404 | User not found. | No se encontró el usuario. |
| `auth.credential_kind_not_accepted` | 403 | This kind of credential cannot be used here. | Este tipo de credencial no se puede usar aquí. |
| `auth.run_scope_exists` | 409 | This run already has its permissions recorded. | Los permisos de esta ejecución ya están registrados. |
| `auth.broker_token_invalid` | 401 | Broker token not accepted. | El token del intermediario no fue aceptado. |
| `auth.broker_token_unbound` | 403 | Broker token is not bound to this box yet. | El token del intermediario todavía no está vinculado a este contenedor. |
| `auth.broker_token_already_bound` | 409 | Broker token is already bound. | El token del intermediario ya está vinculado. |
| `auth.run_credential_already_bound` | 409 | This run's credential is already bound to a runner. | La credencial de esta ejecución ya está vinculada a un ejecutor. |
| `auth.scope_invalid` | 400 | This key scope names an action or item that does not exist. | El alcance de esta clave nombra una acción o un elemento que no existe. |
| `auth.rotation_not_allowed` | 403 | This API key cannot rotate itself. Ask an admin for a new key. | Esta clave de API no puede rotarse a sí misma. Pide una nueva clave a un administrador. |

Kernel codes raised as-is: `auth.unauthenticated`, `auth.forbidden`, `request.bad_id`,
`request.validation`, `request.bad_cursor`, `platform.unavailable` (the 503 of `loginWithPassword`, section 3; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#128). From M2: `tenant.suspended`, `tenant.deleted`.

## 6. The fake

`FakeIdentity` (in `oaf-kernel`) implements `Authorizer`, `Credentials`, `Directory`, `SetupHooks` and
the kernel `ContextResolver`, over dicts, with an injectable clock.

- **Seeding:** `add_user(email, name, language="en", operator=False, two_factor=False)`,
  `add_member(user, tenant, role)`, `add_team(tenant, name, members)`, `share(target, team_or_user,
  actions)`, `declare_actions([ActionSpec, …])` and
  `declare_operation_reads([OperationReads, …])` (each module's fake test registers its own actions
  and the secondary reads of its operations),
  `issue(kind, tenant, subject, expires_in)` → a bearer value in section 2's *Bearer value format* and its
  `TenantContext`.
- **Resolution:** the fake resolver maps a bearer value to its context; a value not in the format, one
  whose tenant part or kind prefix disagrees with what it was issued for, a revoked or expired one, a
  broker token, or one whose tenant the M2 fake reports suspended (other than an owner's session for
  reads) raises `auth.unauthenticated` or `tenant.suspended`.
- **`authorize`** implements section 2's five steps exactly (it is the reference the real one is tested
  against); `fake.decisions` records every call for assertions.
- **Email:** uses the M13 fake; when that fake reports email not configured, invitation and reset
  responses carry the link.
- **Told to raise:** `fake.fail_next(operation, code)` for any code in section 5;
  `fake.deny(action)` makes `authorize` refuse that action for everyone; `fake.allow_all()` for
  callers that test only their own logic.

## 7. Contract tests

Sessions and login (ADR 0009, phase 1 Task 2):
- `test_switched_session_old_token_valid_only_for_old_tenant` — Review Focus 1.
- `test_revoked_session_fails_on_next_call`
- `test_logout_everywhere_revokes_every_session_and_family`
- `test_refresh_rotates_and_reuse_outside_grace_revokes_family`
- `test_refresh_reuse_also_revokes_access_tokens_the_family_issued` (ruled 2026-10-31) — every session
  credential minted from the family is revoked at once, so its next call fails and an open stream closes
  within 5 s (M12 `StreamGuard`).
- `test_refresh_ignores_any_access_token_sent_with_it` (ruled 2026-10-31)
- `test_session_and_cookie_from_different_families` (ruled 2026-10-31) — switch and step-up refuse; logout
  revokes both, including when the two belong to different users.
- `test_refresh_grace_returns_access_token_sets_no_cookie_and_is_logged`
- `test_second_grace_hit_revokes_family`
- `test_mint_session_refuses_null_family_auth_time_or_method` (ruled 2026-11-03 (run-ahead), oaf-api#158) — 22023; the 3-argument form no longer exists.
- `test_revoke_session_family_revokes_only_that_familys_sessions` (ruled 2026-11-03 (run-ahead), oaf-api#158) — restore sessions (NULL family) untouched; `oaf_app` cannot call it.
- `test_revoke_session_ignores_non_session_kind_and_refuses_malformed_hash` (ruled 2026-11-03 (run-ahead), oaf-api#158) — unknown hash returns false; a missing or malformed `Authorization` on `logout` is a no-op.
- `test_session_deadlines_use_database_clock` (ruled 2026-11-03 (run-ahead), oaf-api#170) — a skewed process clock changes no deadline.
- `test_refresh_keeps_original_auth_time`
- `test_each_cookie_endpoint_refuses_wrong_origin` — each of the nine † endpoints.
- `test_each_cookie_endpoint_refuses_missing_auth_header` — each of the nine.
- `test_plain_http_origin_uses_oaf_refresh_without_secure` (ADR 0009 point 11)
- `test_refresh_refused_after_7_days_idle_and_30_days_absolute`
- `test_logout_revokes_its_refresh_family_and_access_token`
- `test_totp_code_for_used_step_refused` (`last_used_step` replay guard)
- `test_totp_seed_sealed_and_bound_to_its_user` — sealed and opened through M3's internal call (R23).
- `test_failed_login_counted_and_written_to_installation_stream_only`
- `test_provider_callback_sets_no_cookie`
- `test_handoff_code_refused_on_reuse_after_60s_without_and_with_wrong_verifier`
- `test_complete_login_is_one_statement_and_burns_the_code_on_verifier_mismatch` (oaf-api#128) — an empty verifier is `auth.verifier_mismatch`, and the same code then answers `auth.handoff_invalid`; a code issued 61 s ago is `auth.handoff_invalid`; a NULL `user_id` or disabled user is `auth.handoff_invalid`; an unverified user is `auth.email_not_verified`.
- `test_login_chooses_newest_family_tenant_else_lowest_active_membership` (A136) — `active` ranks before `setting_up`; a user with only `deleted` or `suspended` memberships gets `auth.membership_not_found`; `switchTenant` reads the same definer.
- `test_signup_never_overwrites_an_existing_account_and_answers_202_always` (oaf-api#128) — a second sign-up for an unverified address leaves `password_hash`, name, language and the first token untouched and adds a token with its own pending values; clicking either link applies only that token's values and burns the other; a verified address answers 202 with no row, no mail and one hash computed; no invitation token is deleted.
- `test_password_length_bounds_and_unknown_email_costs_one_hash` (oaf-api#128) — 11 code points is `auth.weak_password`, 257 is `request.validation`, 12 and 256 pass, a padded password is not trimmed; an unknown email and a user with no password are verified against the dummy hash; the password is checked before `auth.email_not_verified`; a disabled user's real hash is verified before the refusal; the dummy hash comes from the same `PasswordHasher()`.
- `test_invited_signup_accepts_only_with_the_token_and_rechecks_expiry_at_confirmation` (A137, A138) — a matching email without the token joins nothing; an invitation that expired between `signUp` and confirmation is `auth.invitation_expired`; a revoked, accepted or non-`active`-tenant invitation is `auth.invitation_invalid`; an unverified user, or one whose email differs, is `auth.invitation_email_mismatch`; when A138 refuses, the verification still commits with `workspace: null` and `invitation_error`; the membership events are written; the invitation bypasses a closed sign-up policy and the domain list.
- `test_invitation_accept_definers_executable_only_by_oaf_auth_and_owner_has_only_its_grants` (A137, A138) — `oaf_app`, `oaf_worker` and every other login are refused, by grant and, with a test-only grant added, by the body's `session_user` check (ruled 2026-11-03 (security check), review round 1); `oaf_invitation_accept` holds no privilege beyond section 1's list.
- `test_invitation_accept_leaves_another_tenants_invitation_and_rows_untouched` (A137, A138; the `BYPASSRLS` negative control ADR 0014 asks for; ruled 2026-11-03 (security check)) — two tenants A and B, each with a pending invitation, teams and members: accepting A's token writes one membership and its team rows in A only, and B's invitation (`accepted_at` still NULL), memberships and `team_members` are unchanged; an A invitation whose `team_ids` names a team of B is refused and writes nothing; B's token presented by a user whose verified email is not B's invitee is `auth.invitation_email_mismatch` and B is unchanged.
- `test_invitation_accept_owner_holds_only_column_grants` (A137, A138; ruled 2026-11-03 (security check)) — `oaf_invitation_accept` is refused on `invitations.invited_by` and `created_at`, on every `tenant_links` column but `tenant_id` and `state`, and on every `memberships` and `team_members` column it does not write (except `SELECT (id)` on `memberships`, which `RETURNING id` needs).
- `test_write_membership_events_still_refuses_a_membership_not_created_in_this_transaction` (A110, A138; ruled 2026-11-03 (security check)) — called by `oaf_invitation_accept` with an earlier transaction's membership id, it writes no event.
- `test_create_password_reset_link_refuses_a_higher_target_role` (oaf-api#128) — `auth.role_too_high` for a target not strictly below the caller (an owner may reset an admin), `auth.reset_link_not_allowed` for a target in another tenant, the operator or with two-factor enrolled, `auth.membership_not_found` for an unknown one, and the link returned only when `send_email` answers `not_configured`.
- `test_switch_into_two_factor_tenant_requires_step_up`
- `test_step_up_valid_code_succeeds_wrong_code_refused`
- `test_forwarded_proto_does_not_drop_secure_cookie`
- `test_mint_session_refuses_non_member_tenant`
- `test_app_role_cannot_call_mint_session`
- `test_broker_token_refused_by_platform_api`
Accounts and sign-up:
- `test_sign_up_invite_only_by_default_on_self_hosted`
- `test_open_sign_up_limited_to_email_domains`
- `test_sign_up_creates_personal_tenant_unless_invited`
- `test_password_login_needs_verified_email`
- `test_sign_up_without_email_delivery_returns_no_link_and_stays_unverified` (ruled 2026-11-03 (run-ahead), oaf-api#128)
- `test_sign_in_options_methods_and_domain_rule_case_insensitive_after_last_at` (ruled 2026-11-03 (run-ahead), oaf-api#128)
- `test_reset_request_without_email_delivery_returns_and_sends_nothing`, `test_invitation_acceptance_does_not_verify_email` (ruled 2026-11-03 (run-ahead), oaf-api#128)
- `test_sign_up_state_active_only_when_key_created_else_setting_up_200` (ruled 2026-11-03 (run-ahead), oaf-api#128)
- `test_sign_up_personal_tenant_name_trimmed_cut_to_200_and_user_language`, `test_mail_idempotency_key_is_mail_email_token_id` (ruled 2026-11-03 (run-ahead), oaf-api#128)
- `test_api_key_shape_listing_order_and_name_bounds`, `test_api_key_scope_rate_limit_empty_patch_refused`, `test_revoked_api_key_patch_delete_not_found`, `test_rotation_successor_inherits_created_by_and_self_rotating` (ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_invitation_refused_at_seven_days_plus_one_second`
- `test_invitation_and_reset_return_link_when_email_not_configured` — Review Focus 4 (with M13's fake).
- `test_password_reset_request_reveals_no_account`
- `test_password_reset_revokes_sessions`
- `test_email_token_stored_as_sha256_and_never_the_value` (oaf-api#128) - the row holds only the hex sha256 of a `token_urlsafe(32)` value.
- `test_email_token_single_use_under_concurrent_confirmation` (oaf-api#128) - two parallel confirmations of one token: exactly one succeeds, the other `auth.token_invalid`.
- `test_email_token_unknown_used_wrong_purpose_or_disabled_user_is_token_invalid_expired_is_token_expired` (oaf-api#128) - 400 for the first four, 410 only for an unused expired token.
- `test_new_email_token_deletes_older_unused_tokens_of_the_same_purpose` (oaf-api#128)
- `test_email_token_links_use_first_recorded_ui_origin_and_fragment` (oaf-api#128) - `/auth/verify-email#token=` and `/auth/reset-password#token=`, never a query string.
- `test_password_reset_sent_to_unverified_account_and_does_not_verify_it` (oaf-api#128)
- `test_enrolled_two_factor_user_password_login_is_unavailable_with_no_session_or_attempt` (oaf-api#128) - `platform.unavailable` 503; no session row, no refresh family, no `attempt_id`.
- `test_enrolled_two_factor_wrong_password_is_invalid_credentials` (oaf-api#128) - a wrong password for an enrolled user is `auth.invalid_credentials` (401), counted as a failed login, never `platform.unavailable` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_enrolled_two_factor_redirect_login_is_unavailable_with_no_session_or_attempt` (oaf-api#128) - `completeLogin` for an enrolled user is `platform.unavailable` 503; no session row, no refresh family, no `attempt_id` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_wrong_purpose_token_is_not_burned` (oaf-api#128) - a `verify_email` token posted to the reset confirm is `auth.token_invalid` and stays usable for verification (ruled 2026-11-03 (run-ahead), review round 1).
- `test_profile_audit_records_field_names_only_and_commits_with_update` (oaf-api#131) - `after` holds names, never values; a failed audit leaves the profile unchanged (ruled 2026-11-03 (run-ahead), review round 1).
- `test_non_session_credential_refused_on_profile_and_memberships` (oaf-api#131) - `auth.credential_kind_not_accepted` on `getCurrentUser`, `updateCurrentUser`, `listMyMemberships` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_profile_owner_has_no_password_hash_or_seed_access` (oaf-api#131) - `oaf_profile_owner` refused on `password_hash` and the sealed seed (ruled 2026-11-03 (run-ahead), review round 1).
- `test_failed_login_audit_names_no_email_or_password` (oaf-api#128) - actor `system:oaf-auth`, action `login_failed`, target `login/password`, `after` exactly `{"method": "password", "reason": "auth.invalid_credentials"}`.
- `test_login_audit_failure_revokes_new_session_and_family` (oaf-api#128) - either audit write failing answers `platform.unavailable` and leaves no live session.
- `test_my_profile_returns_one_row_for_session_and_none_for_other_kinds` (oaf-api#131)
- `test_update_my_profile_takes_user_from_subject_and_null_means_unchanged` (oaf-api#131)
- `test_update_my_profile_role_can_write_only_name_language_theme` (oaf-api#131) - `oaf_profile_owner` refused on every other column and table.
- `test_profile_definers_touch_zero_rows_for_a_non_session_kind_or_a_null_subject` (A139, A140; ruled 2026-11-03 (security check)) - under an `api_key`, `run` or `job` credential, and under a `session` whose `oaf.current_subject()` is NULL, A139 returns no row and A140 updates no row.
- `test_update_current_user_refuses_empty_body_null_and_unknown_member` (oaf-api#131) - `request.validation`; also bad `language`, `theme` and a `name` over 200 or blank after trimming.
- `test_update_current_user_audit_lists_changed_fields_and_never_the_email` (oaf-api#131)
- `test_two_factor_required_for_operator_and_publisher_owners`
- `test_remove_two_factor_refused_for_operator`
- `test_restore_session_endpoint_owner_only_within_grace`
Roles, teams, permission checks (Task 3):
- `test_role_action_table` — every role × every declared action, against 6.1.
- `test_admin_sees_everything_in_tenant`
- `test_shareable_target_kept_to_creator_by_default`
- `test_team_share_grants_listed_actions_only`
- `test_builder_can_use_connection_without_seeing_settings`
- `test_run_visible_to_parent_viewers_starter_and_admins`
- `test_child_run_visible_through_parent`
- `test_role_cannot_be_granted_above_own`
- `test_last_owner_cannot_be_removed_or_demoted`
- `test_suspended_tenant_allows_owner_reads_only`
API keys and operator (Task 4):
- `test_lowered_api_key_role_applies_at_once` — Review Focus 2.
- `test_api_key_value_never_returned_after_creation`
- `test_api_key_scope_narrows_never_widens` (phase 5)
- `test_run_delegation_and_job_credentials_cannot_mint_keys`
- `test_expired_api_key_refused`
- `test_operator_forbidden_in_tenant_without_membership`
- `test_operator_endpoints_need_recent_second_factor` — refused after the step-up window, passes after `stepUp`.
  Since 2026-11-02 "the step-up window" here means the **configured** one, and
  `/v1/operator/auth-settings` is the one exception: with the window set to 1 minute and a factor 10
  minutes old, the other operator endpoints refuse while `getAuthSettings` / `updateAuthSettings`
  still pass; past 15 minutes every one of them refuses.
- `test_enrolment_confirmation_counts_as_recent_second_factor`
- `test_first_admin_session_admitted_only_to_enrolment_until_enrolled`
- `test_first_admin_created_once`
- `test_operator_reset_requires_two_factor_reenrolment`
- `test_operator_reset_revokes_sessions_and_returns_handoff_code`
- `test_api_key_can_revoke_and_list_but_not_create_keys`
- `test_operator_gate_fails_closed_without_recent_second_factor` (ruled 2026-11-03 (run-ahead), oaf-api#16) — no setting or flag admits an operator session without a recent factor; the first-admin gate likewise; and, in `oaf-api`, no `require_operator` call site passes `recent_second_factor=False` (ruled 2026-11-03 (run-ahead), review round 1).
- `test_refresh_copies_second_factor_time_and_method_forward_unchanged` (A129; ruled 2026-11-03 (run-ahead), oaf-api#16; (ruled 2026-11-03 (run-ahead), review round 1))
- `test_current_session_second_factor_at_null_for_other_kinds_dead_credentials_and_non_operators` (A129; ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_second_factor_columns_both_null_or_both_set` (ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_revoke_api_key_same_404_for_unknown_revoked_and_other_tenant_key` (A130; ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_mint_api_key_expiry_must_be_future_and_at_most_one_year` (ruled 2026-11-03 (run-ahead), oaf-api#16) — 22023 at both ends; the route answers `request.validation`.
- `test_rotate_api_key_keeps_original_lifetime_from_expires_at_minus_created_at` (ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_setup_rows_refuse_without_valid_setup_token` (A131, A132; ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_reset_operator_rows_consumes_recovery_token_and_refuses_first_run_token_and_unknown_email` (A132; (ruled 2026-11-03 (run-ahead), review round 1))
- `test_create_first_admin_rows_concurrent_calls_create_one_admin_and_checks_first_run_token_without_consuming_it` (A131, advisory lock; (ruled 2026-11-03 (run-ahead), review round 1))
- `test_mint_api_key_null_expiry_raises_22023_and_api_keys_expires_at_matches_credential` ((ruled 2026-11-03 (run-ahead), review round 1))
- `test_revoke_api_key_revokes_credential_and_row_together_under_tenant_policy` (A130; (ruled 2026-11-03 (run-ahead), review round 1))
- `test_write_signup_policy_null_unknown_and_empty_domains_raise_22023` (A133; (ruled 2026-11-03 (run-ahead), review round 1))
- `test_write_sign_in_provider_refuses_unknown_provider_and_non_sign_in_provider_secret` (A134; (ruled 2026-11-03 (run-ahead), review round 1))
- `test_create_first_admin_rows_refused_once_any_user_exists_and_normalises_email_and_language` (A131; ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_reset_operator_rows_refused_without_operator_and_clears_password_two_factor_and_sessions` (A132; ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_setup_writer_role_is_not_bypassrls_and_owns_only_a131_and_a132` (ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_sign_in_settings_writes_refused_for_non_operator_and_stale_second_factor` (A133, A134; ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_signup_policy_domains_lowercase_bare_and_open_empty_means_all` (A133; ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_sign_in_provider_issuer_required_for_oidc_and_microsoft_refused_for_google` (A134; ruled 2026-11-03 (run-ahead), oaf-api#16; renamed 2026-11-05, oaf-api#130)
- `test_installation_settings_audit_carries_no_secret` (ruled 2026-11-03 (run-ahead), oaf-api#16)
- `test_reset_operator_rows_deletes_only_the_matched_operators_two_factor_row` (A132; ruled 2026-11-03 (security check)) — two enrolled users, one of them the operator: after the reset only the operator's `two_factor` row is gone; the other user's row, seed and `last_used_step` are unchanged.
- `test_consume_setup_token_executable_by_oaf_app_and_oaf_setup_writer_only` (A32, A132; ruled 2026-11-03 (security check))
- `test_revoke_api_key_definer_refuses_non_admin_session_and_api_key` (A130; ruled 2026-11-03 (security check)) — called directly as `oaf_app`, the route's `standing()` skipped, under a `builder` `session` and under a `viewer` `api_key`: `auth.forbidden`, and the key row and its credential are unchanged; an `admin` and an `owner` revoke.
- `test_key_revoker_holds_only_column_grants` (A130; ruled 2026-11-03 (security check)) — `oaf_key_revoker` is refused on `oaf.credentials.hash` and `expires_at` and on every `api_keys` and `memberships` column section 1 does not list.
- `test_auth_settings_writer_cannot_write_lifetimes_or_read_vault_tables` (A133, A134; ruled 2026-11-03 (security check)) — `oaf_auth_settings_writer` is refused an `UPDATE` of `access_token_lifetime`, `operator_step_up_window`, `approval_link_lifetime` and `buyer_first_key_lifetime`, and any privilege on an `m03_vault` table; A134 reaches the secret's purpose only through A142.
- `test_buyer_first_key_days_over_a_year_is_refused` (ruled 2026-11-02) — the **setting-level**
  refusal on `updateAuthSettings`. Distinct from
  `test_buyer_key_expiry_never_more_than_one_year_first_or_rotated`, which covers the key-level cap:
  a different code path in a different operation, so the key-level test does not cover this one.
- `test_refused_auth_settings_change_leaves_all_three_unchanged` (ruled 2026-11-02) — ruling 15's
  atomicity: a `PUT` carrying a valid `access_token_minutes` **and** an out-of-range
  `buyer_first_key_days` changes nothing at all. This is the part a plausible implementation gets
  wrong, by validating and writing field by field.
Credentials for runs and internal calls:
- `test_run_token_allows_only_bound_connections_pinned_children_and_own_run`
- `test_job_credential_admitted_only_for_job_ok_actions`
- `test_directory_reads_admitted_for_job_credential` (amended 2026-10-29, phase 1 plan) — `list_members_with_role` and `describe_users` under a `job` credential return its own tenant's members only.
- `test_record_run_scope_admits_a_webhook_firings_job_only` (amended 2026-11-17, oaf-api#420) — a webhook firing's bound `job` records its run's scope in its own tenant; a plain `job`, an `oauth_flow` job and the firing's credential presented for another tenant are refused.
- `test_delegation_limited_to_its_actions`
- `test_revoked_run_credential_fails`
- `test_broker_token_unusable_until_bound` (fails closed, ADR 0019 rule 2)
- `test_broker_token_refused_from_other_source`
- `test_broker_token_dies_at_run_end`
- `test_disallowed_credential_kind_refused_before_any_data_query` (ADR 0020 Consequences)
- `test_forwarded_pair_never_logged_or_kept_after_call`
- `test_concurrent_logins_in_different_tenants_never_cross` (ADR 0014 open bug class)
- `test_is_credential_live_false_after_revocation_and_expiry`
- `test_buyer_api_key_minted_only_for_own_child` (R16, R21)
- `test_buyer_api_key_minted_only_with_create_lifecycle_row_of_this_transaction` (R34) — a second call, a later transaction or another op's row is refused.
- `test_buyer_api_key_is_admin_role_and_expires` (buyer's-first-key ruling)
- `test_self_rotating_key_rotates_itself_once_and_old_is_revoked` (R34) — audited in the key's own tenant.
- `test_buyer_key_expiry_never_more_than_one_year_first_or_rotated` (R39) — a first-key lifetime above a year is refused; every successor expires within a year of issue.
- `test_bound_job_credential_reaches_only_its_scope` (fix round 3) — an `oauth_flow` credential reads only its app's client secret and replaces only its connection's secret; a `webhook_firing` one reaches only its trigger's firing actions; an `alert_rule` one (glue#372) reaches only `workflow.run` on its workflow and `current_published` / `get_frozen` of that workflow's current version; any other `job_ok` action is `auth.forbidden`.
- `test_bound_job_credential_single_use_and_expires_within_10_minutes` (fix round 3)
- `test_mint_bound_job_refuses_source_row_not_of_this_transaction` (fix round 3)
- `test_mint_bound_job_accepts_reopened_uncommitted_firing_only` (fix round 4) — a committed firing's row is refused.
- `test_mint_bound_job_executable_only_by_its_two_owner_roles` (fix round 3)
- `test_file_link_mint_refuses_issuer_of_another_tenant` (R27, fix round 3)
- `test_issuing_credential_id_cannot_be_written_by_application` (R27, fix round 3)
- `test_ordinary_api_key_cannot_rotate_itself` (R34)
- `test_run_scope_returns_own_run_only` (R37) — another run's id is `auth.forbidden`.
- `test_undo_context_allows_only_its_one_operation_and_target` (R32) — and is refused to any user but the run's on-behalf-of user.
- `test_undo_context_admits_only_its_exact_reversing_body_and_revision` (R32; amended 2026-11-18, oaf-kernel#173) — a changed value, an extra field, an empty body, another revision, no revision and no served request are each refused without using the context up; the exact call is then admitted once, whatever its key order.
- `test_undo_context_bound_without_a_revision_admits_only_no_if_match` (R32; amended 2026-11-18, oaf-kernel#173) — bound with a digest and `if_match=None`, or with it left out, a served revision is refused; a request with no `If-Match` is admitted once.
- `test_create_owner_membership_executable_only_by_oaf_tenancy` (R36) — `oaf_app` and `oaf_auth` are refused; a row of another transaction or op is refused.
- `test_oaf_definers_read_no_module_outbox` (R33, R38) — no `oaf` function has a privilege on any `<schema>.outbox`.
- `test_approval_link_answers_only_its_pending_action_for_its_recipient_once` (R16) — approve and reject.
- `test_approval_link_refused_when_recipient_lost_permission` — steps 2–4 re-read at answer time.
- `test_approval_link_expiry_capped_at_lifetime`
- `test_broker_token_issued_only_for_own_run` — issue, bind and revoke refuse another run's id.
- `test_broker_token_refused_for_suspended_or_deleted_tenant` (6.2; M10's sweeper relies on it)
- `test_run_credential_minted_with_lease_expiry_and_renewed_with_lease` (M09 fix I3)
- `test_new_claim_revokes_previous_claims_run_credential_and_broker_tokens` (M09 fix I4)
- `test_runner_bound_run_credential_refused_off_its_runner_channel` (M10 fix I10) — direct call, another runner's channel, and an unverified forward header are all refused.
- `test_bind_run_credential_only_own_run_and_once`
- `test_enqueue_event_job_row_once_per_consumer_and_event` (R38)
- `test_redeem_file_link_refused_when_issuing_credential_dead` (M18 fix I16)
- `test_file_link_credential_reaches_one_file_and_method_only` (R27) — every other action, file and method is `auth.forbidden`.
- `test_credential_id_is_not_the_hash` (R27)
- `test_mint_file_link_credential_returns_its_credential_id` (fix round 5; Task 12) — the returned `credential_id` is the minted row's, never the hash, and equals what `oaf.current_credential_id()` reads under that credential.
- `test_mint_file_link_credential_refuses_second_credential_for_put_link` (Ruling (2026-10-29) T9) — single use without any write to `file_links`, held by the partial unique index under two concurrent redemptions.
- `test_file_link_row_records_issuer_actor_from_m1_row_and_is_kept_until_link_expiry` (T14)
- `test_enqueue_signup_key_job_only_for_current_transaction_signup_or_restore_row` (T13, T16) — `oaf_app` refused; a row of another transaction, another `by`, or a restore of a tenant that has a key refused; one job per row.
- `test_email_verification_reports_setting_up_until_key_exists` (T13)
- `test_current_file_link_returns_link_file_and_method` (Ruling (2026-10-29) T9)
- `test_revoke_firing_credentials_revokes_every_credential_of_the_firing` (README A105) — two credentials bound to one firing (an expired one and a reopened one) are both revoked; a credential bound to another firing is not.
- `test_revoke_firing_credentials_waits_for_a_start_holding_the_row_for_share` (A105, m3-3) — a transaction scoped by the firing's credential holds its row `FOR SHARE`; the revocation blocks until it commits or rolls back.
- `test_revoke_firing_credentials_executable_only_by_firing_outcome_owner` (A105) — `oaf_app`, `oaf_worker` and `oaf_auth` are refused.
- `test_current_credential_person_is_the_session_user_or_the_keys_member_creator` (A170, oaf-orchestrator#61) — a session answers its user; a key minted by a member answers that member; a buyer's first key, and a key whose creator is no longer a member of its tenant, answer NULL; a `run`, `job` or `delegation` answers NULL.
- `test_current_credential_person_takes_no_argument_and_reads_only_the_credential_in_scope` (A170) — the function has no argument; a key's hash presented under another tenant answers NULL; only `oaf_app` may execute it.
- `test_guard_pins_module_owned_oaf_definers_by_signature` (A84, A100, A102) — an overload of `oaf.firing_outcome` or `oaf.complete_link_upload`, or a body differing from the owning module's reviewed migration text, fails the guard.
- `test_oaf_auth_cannot_execute_installation_secret_or_key_definers` (ruling R23)
- `test_run_scope_records_bound_providers` (R22)
- `test_source_set_for_every_credential_kind` — every row of the source table, incl. MCP precedence.
- `test_every_minted_credential_value_has_its_kind_prefix_and_row_tenant` (2026-11-01, G1) — one value per kind and per minting path; each resolves to its own tenant.
- `test_tenant_part_edited_or_malformed_is_unauthenticated_with_no_oracle` (G1) — another tenant's id, uppercase hex, a missing part and an unknown secret all give the same 401 body, and an edited value names no row.
- `test_credential_hash_covers_the_whole_presented_value` (G1) — the stored hash is sha256 of the full 106 characters; a hash of the secret part alone names no row.
- `test_kind_prefix_must_match_the_row_kind` (G1)
- `test_refresh_setup_service_and_broker_tokens_never_resolve_as_bearer` (G1)
- `test_resolver_cache_keyed_on_hash_and_tenant` (G1)
- `test_delegations_revoked_at_once_by_installation_and_by_grant`
- `test_delegation_expiry_capped_at_grant_expiry`
- `test_install_delegation_only_for_own_child_and_only_its_new_installation`
- `test_lifecycle_definers_refuse_callers_own_tenant_as_target` (R21)
- `test_assistant_run_limited_to_allowed_operations_with_user_ceiling` (R12)
- `test_assistant_run_admitted_to_the_secondary_reads_its_operation_names` (R12 option A; amended 2026-11-19, glue#357) — serving `publishWorkflow`, the run is admitted `workflow.read` on the sub-workflow and `agent.read` on the agent node's agent that publish pins, neither of them in its `child_refs`, each decided by steps 2–4 for the on-behalf-of user.
- `test_assistant_run_refused_a_read_its_operation_does_not_name` (R12 option A) — serving `publishWorkflow`, `connection.read` and `run.read` are `auth.forbidden`, and so is `workflow.edit` on the very workflow whose `workflow.read` is admitted: the table names reads, not writes.
- `test_secondary_read_refused_when_the_on_behalf_of_user_may_not_see_the_target` (R12 option A) — the pinned agent belongs to another user and is not shared: the read is refused, so the user's permissions stay the ceiling.
- `test_secondary_read_admitted_only_while_its_operation_is_served` (R12 option A) — the same `agent.read` with no `CURRENT_OPERATION`, and while `updateWorkflowDraft` is served, is refused.
- `test_secondary_read_on_another_target_is_refused` (R12 option A, target binding; amended 2026-11-19 round 1) — serving `publishWorkflow` on workflow W, `agent.read` on an agent the user can see that W's draft does not pin is `auth.forbidden`; serving `createPendingAction` for an `assistant_change` that confirms W, `workflow.read` on another workflow W2 the user can see is `auth.forbidden`.
- `test_create_pending_action_admits_reads_only_for_an_assistant_change_on_its_confirmed_target` (R12 option A) — the confirmed draft is admitted; the same read under a pending action of any other kind admits nothing.
- `test_assistant_get_workflow_admitted_only_on_a_workflow_the_run_created_or_was_asked_to_edit` (R12 option A, M15 section 3) — `getWorkflow` on a workflow the run's `createWorkflow` made, and on the conversation's `change_workflow` target, is admitted; on another workflow the user can see it is `auth.forbidden`.
- `test_assistant_list_node_kinds_admitted_on_the_catalogue_only` (R12 option A, M15 section 3) — `listNodeKinds` from the on-behalf-of run returns the installed catalogue; the `catalogue` binding admits no workflow or agent read.
- `test_assistant_expression_reads_admitted_only_on_a_run_workflow_source` (R12 option A, M15 section 3; amended 2026-11-19, glue#367) — `previewExpression` and `checkExpression` naming a run or a pinned sample of a workflow the run created, or of the conversation's `change_workflow` target, are admitted; the same calls naming a run or sample of another workflow the user can see are `auth.forbidden`.
- `test_assistant_check_expression_against_a_supplied_shape_reads_no_row` (R12 option A, M15 section 3; glue#367) — `checkExpression` with only a `scope_shape`, and with no source, is admitted to the on-behalf-of run; a plain run serving it is refused as before, and a `target_pins` or `confirmed_target` declaration admits no targetless read.
- `test_assistant_run_workflows_read_with_missing_target_refused` (R12 option A, M15 section 3; glue#367 round 1) — `workflow.read` with no target while `getWorkflow` or `previewExpression` is served is `auth.forbidden` to the on-behalf-of run; the targetless exception is keyed on a source-free `checkExpression` and on no other operation.
- `test_assistant_expression_read_with_unresolved_source_refused` (R12 option A, M15 section 3; glue#367 round 1) — `previewExpression`, and a `checkExpression` naming `{run_id, node_id}` or `{sample_id}`, whose run or sample does not resolve are refused, never re-asked or admitted as a targetless check.
- `test_plain_run_gets_no_secondary_read` (R12 option A) — a run with no `on_behalf_of_user_id` serving the same operation is refused every read outside its `run_scopes` row, and an operation absent from `allowed_operations` admits none of its reads.
- `test_run_token_reaches_own_thread_and_agent_knowledge_only` (R13)
- `test_broker_grant_carries_run_credential_hash` (R2)
- `test_restore_session_only_for_owner_within_grace` (R16)
- `test_first_admin_returns_handoff_code_and_sets_no_cookie`

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | Everything for users, sessions (ADR 0009), `rotateCurrentApiKey` for self-rotating keys (R34), sign-up policy, Google, Microsoft and generic OIDC, verification, invitations, resets, two-factor (TOTP; required for the operator and publisher owners), memberships, the five roles, teams, sharing, `authorize`, API keys with role and expiry (default rate limit by M12), the installation operator and its endpoints (step-up window, first-admin exception), `create_first_admin` and `reset_operator_access` for M17, the restore session, the `ContextResolver` with the source table, the `oaf` schema with every ADR 0014 / 0020 / 0006 A3 definer function, `oaf.tenant_links` and `oaf.support_grant_links` for M2, and the roles incl. `oaf_maint`, `oaf_tenancy`, `oaf_crossmint`, service identities. |
| 2 | `record_run_scope` (incl. `providers`, R22) and `run_scope` for M3 (R37), `file_link` credentials for M18's links (R27), run credentials through `oaf.claim_run()` (M9; lease expiry, renewed by `oaf.renew_run_lease`, previous claim's credentials revoked) and `job` credentials through `oaf.dequeue_job()` (M9, M11, M18), `revoke_run_credential`, broker tokens for one-machine boxes (bound to box address) in `oaf.broker_tokens`, `is_credential_live` on run streams. |
| 3 | The assistant's on-behalf-of run scope (R12) and `on_behalf_of_undo_context` for M15's undo (R32); thread and knowledge run scopes (R13); `connection.use` and `connection.read` exercised by M5; publishing checks by M6. |
| 4 | `approval_link` credentials for chat and email approvals (M13), approve and reject. |
| 5 | Narrow API-key scopes and per-key rate limits (6.1); sessions for MCP OAuth sign-in through `issue_oauth_client_session` (M12). A scope narrows the role on **every** door, the MCP server included: M12 re-implements no permission check, it calls `authorize` (M12 section 2b *The MCP server*; 2027-01-01, glue#57). |
| 6 | Broker tokens and run credentials bound to a remote runner's id (ADR 0017 point 6; `bind_run_credential`, M10 fix I10). |

## Open questions

1. **The subject of a credential.** `authorize` needs who a credential is (user, API key, run,
   delegation, job). ADR 0014 lists only `tenant_id`, `kind`, `acting_tenant_id`, `revoked`,
   `expires_at`, and `oaf_app` cannot read the table. Proposed: a `subject_id` column and a definer
   `oaf.current_subject()`. Needs an ADR 0014 allowlist amendment.
3. **Membership and profile definers.** ADR 0014 requires membership writes through a definer that
   derives the inviting tenant; sign-up and the first admin have no inviting tenant. The proposed
   definers in section 2 (`add_membership`, `create_owner_membership`, `set_member_role`,
   `remove_membership`, `member_profiles`, `my_memberships` (withdrawn 2026-11-03 (run-ahead), replaced by A141), `revoke_tenant_credentials`) are not on the
   allowlist yet.
7. **Role order.** This contract treats the five roles as ordered (viewer < operator < builder < admin
   < owner). 6.1 does not say whether a builder may do everything an operator may (run, answer
   approvals). Confirm.
9. **Email verification without email delivery.** A self-hosted install without email delivery cannot
   send a verification link. Does accepting a copied invitation link count as verifying the email?
   **Ruled 2026-11-03 (run-ahead), oaf-api#128:** no. `signUp` returns no link and answers `not_configured`, the
   account stays unverified, login answers `auth.email_not_verified`, and accepting an invitation link does not
   verify an email (section 3, *Sign-in options and delivery off*). **Amended 2026-12-09, oaf-api#61:** the
   invited person verifies with the one-time code the admin is shown beside the link (`confirmInvitationCode`).
11. **Two-factor check on switch.** The target tenant's publisher flag comes from M2 under a credential
    of that tenant; this contract mints the session, checks, and revokes it before answering
    `step_up_required` if the family lacks the factor. A membership-level flag in `oaf.memberships`
    would avoid the provisional row.

Owner of every open question above: M1 (phase 1 start).

**Resolved 2026-11-05:** open question 21 (which state `updateAuthSettings` returns under
last-write-wins), raised by OpenAgenticFramework#152 and ruled by the coordinator on 2026-11-05:
the row exactly as this write left it, from the write's own `RETURNING`, not a later read. It is
written into section 3 and removed from this list.

**Recorded in `rules.md` (2026-11-05):** open question 20 (an unknown or duplicated request member),
ruled 2026-11-02 on OpenAgenticFramework#150 — both refused with `request.validation` — is the same
for every operation and lives in `rules.md` *Unknown and duplicated members in a request body*,
written by OpenAgenticFramework#153; it is removed from this list and this contract does not restate
it.

**Resolved by OpenAgenticFramework#152 (2026-11-05):** three of the four questions
OpenAgenticFramework#150 raised, ruled by the coordinator on OpenAgenticFramework#150 and written into
section 2 and section 3 here. **17** (concurrent `PUT`s) — last-write-wins in phase 1, with its three
mitigations (the merge, the ranges, the M13 audit entry) stated in section 3. No revision, `ETag`
or `If-Match` is specified; #152 records `If-Match` on a revision (M06's `agent.stale_draft`
pattern) as a likely later answer, and whether a later phase adopts it is not decided here. What "omitted preserved" is measured against is the row as it stands
when the write applies; the response carries the row as that write left it (open question 21, resolved 2026-11-05). **18** (a ceiling is
not a ratchet) — a tightened policy may be put back by an operator who meets the fixed 15-minute
gate, stated with its reason, including the lock-out argument, in section 2 *Operator two-factor*.
**19** (when a change takes effect) — at the next issuance or authorisation check, never
retroactively, never cached; ADR 0009 point 1 reconciled (contracts list C75).

**Resolved by OpenAgenticFramework#150 (2026-11-02):** the five questions
OpenAgenticFramework#147 recorded against `getAuthSettings` / `updateAuthSettings`, all ruled by the
coordinator on OpenAgenticFramework#147 and written into section 2, section 3 and section 7 here.
**12** (the accepted domain) — all three values are integers, no fractions and no `null`;
`buyer_first_key_days` 1 to 365, `access_token_minutes` 1 to 15, `operator_step_up_minutes` 1 to 15,
so both security-relevant settings cap at their default and neither can ever exceed the 15-minute baseline — a ceiling, not a ratchet (open question 18, settled by OpenAgenticFramework#152).
**13** (the approval-link lifetime) — confirmed intended: no public operator operation exposes it in
phase 1 and no fourth field was added; initialisation, a migration or deployment configuration may
still reach it, which needs no row. **14** (test coverage) — section 7 gains
`test_buyer_first_key_days_over_a_year_is_refused` and
`test_refused_auth_settings_change_leaves_all_three_unchanged`. **15** (the behavioural contract) —
all three fields writable, `PUT` merges, an explicit `null` refused, at least one field required,
validation atomic, `GET` returns the settings object and `PUT` the resulting settings, `200` on both.
**16** (the step-up window) — a **fixed 15 minutes** for this one operation, never
`operator_step_up_minutes`, because the operation that writes the gate must not be gated by it; the
ordering alternative was considered and rejected (section 2 *Operator two-factor*).

**Resolved in fix round 1 (2026-10-29):** the TOTP seed key (was OQ 5) — sealed under the installation
key with `M03.seal_installation_value` (purpose `totp_seed`, context the user id), sealed and opened by M3
in `oaf-api` through an ADR 0020 internal call from `oaf-auth` (ruling R23); run tokens longer than 15
minutes (was OQ 8) — the run credential lives exactly one claim and is renewed with the lease
(`oaf.mint_run_credential(uuid, timestamptz)`, `oaf.renew_run_lease`; M09 *Run credentials*); what operator recovery resets (was OQ 10) — M17's
`recoverOperatorAccess` calls `reset_operator_access`: new password, every session revoked, two-factor
re-enrolment forced, handoff code returned.

**Resolved in the cross-check (2026-10-29):** sign-in client secrets (was OQ 2) — ruling R4; read through
M3's internal call since ruling R23; who issues the broker token (was OQ 4) — ruling R1,
M1, kind `broker`; recorded origins (was OQ 6) — M17 owns them, M1 reads `M17.get_public_origins`.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** 2026-11-03 (run-ahead): A135 (`oaf.check_setup_token(text, text)`), A129 (`oaf.current_session_second_factor_at()`), A130 (`oaf.revoke_api_key(uuid)`), A131 and A132 (`oaf.create_first_admin_rows`, `oaf.reset_operator_rows`; owner `oaf_setup_writer`), A133 and A134 (`oaf.write_signup_policy`, `oaf.write_sign_in_provider`), ruled 2026-11-03 (run-ahead), oaf-api#16. 2026-11-03 (run-ahead): A136–A138 (sign-up and password login, oaf-api#128). 2026-11-01: A110 (`m01_identity.write_membership_events(uuid)`, G3). Every `oaf.*` definer, A1–A55 and A74–A84 (M1 migrates the `oaf` schema, except the M9- and; A162, A163 (2026-11-16, oaf-api#27; the two binding definers moved to the `oaf` schema are cited by M05 and M11); A164 (2026-11-16, oaf-api#26); A166, A167 (2026-11-16, oaf-api#381)
  M11-owned definers, which their repositories migrate; semantic owners as marked there and in section
  2), A40–A55 and A74–A84 being fix round 1's (A75 `oaf.bind_run_credential` is M1's own); fix round 2:
  A3 pinned (`oaf.create_owner_membership(uuid)`, R36), A22 keyed on the `create` lifecycle row (R34),
  A76 and A77 (M1's own `m01_identity.read_outbox` and `enqueue_event_job`, replacing the generic `oaf`
  readers, R38), A92 (`oaf.enqueue_event_job_row`), A93 (`oaf.mint_file_link_credential`, R27), A94
  (`oaf.rotate_api_key()`, R34); fix round 3: A95 (`oaf.mint_bound_job_credential`), A98
  (`oaf.current_credential_id()`, `oaf.current_file_link()`), A93 now with the link row's tenant;
  Task 12 (M01 leftovers of fix rounds 4 and 5): A100 (`oaf.firing_outcome`, M11's) and A102
  (`oaf.complete_link_upload`, M18's) listed in section 2 with their grants, A105
  (`oaf.revoke_firing_credentials`, M1's own), A93 returning the `credential_id`;
  Task 12 fix round 2: A106 (`oaf.enqueue_signup_key_job`, T13; restore case T16), A93 and A98 carrying the issuer actor (T14).
  Run-ahead 2026-11-03: A127 (`oaf.revoke_session_family(uuid)`) and A128 (`oaf.revoke_session(text)`), M1's own, ruled 2026-11-03 (run-ahead), oaf-api#158.
- **A:** 2026-11-18: A76 and A77 grants for M1's own `m01_identity.read_outbox` (`oaf_admission` and `oaf_worker`) and `m01_identity.enqueue_event_job` (`oaf_worker` only), neither by `oaf_app`, and the login `oaf_admission`, oaf-api#464 (*Amendments (2026-11-18, oaf-api#464)*).
- **A:** 2026-11-14: A76 for M1's own `m01_identity.read_outbox`: the commit-safe watermark (transaction cursor, `xact` column), oaf-api#185, built in oaf-api PR #338. A156 (`oaf.dequeue_event_job(text)`) and A157 (`oaf.finish_event_job(uuid, boolean)`), owner `oaf_minting`, and `oaf.dequeue_job()` no longer taking `event` jobs, oaf-api#14, built in oaf-api PR #339.
- **B:** B2 (M1 joins design 6.3's out-of-run list; TOTP sealing; both through M3's internal calls, R23).
- **A:** 2026-11-03: A139 (`oaf.my_profile()`) and A140 (`oaf.update_my_profile(text, text, text)`, owner `oaf_profile_owner`, shared), ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131.
- **A:** 2026-11-05: A146 (`oaf.current_delegation_actions()`, owner `oaf_tenancy`, M2's) and A149 (`oaf.minted_delegation(text, uuid, uuid)`, owner `oaf_minting`) in the `oaf` table, with `oaf_tenancy`'s two new grants and `oaf.mint_delegation` at 15 minutes, coordinator rulings 2026-11-04 on OpenAgenticFramework/oaf-api#138, built in oaf-api PR #254; A150 (`m01_identity.issue_member_reset_token(uuid, text)`, owner `oaf_reset_link`), coordinator ruling 2026-11-04 on OpenAgenticFramework/oaf-api#232, building in oaf-api PR #264; A151 (`oaf.session_of(text)`, owner `oaf_owner`) and A152 (`oaf.tenant_two_factor_policy(uuid)`, owner `oaf_factor_policy`, not `oaf_owner`), and the table `m01_identity.second_factor_attempts`, coordinator ruling 2026-11-05 on OpenAgenticFramework/oaf-api#228, built in oaf-api PR #265; A153 (`oaf.owns_a_publisher_tenant()`, owner `oaf_factor_policy`), accepted 2026-11-05, oaf-api PR #265; A152 answering for an owner of a suspended workspace, oaf-api#262, PR #272; A142 (`oaf.is_sign_in_provider_secret(uuid, text)`, M3's) in the `oaf` table, moved from `m03_vault`, oaf-api#226, PR #270; A154 (`oaf.count_purges_held_by_buyers()`, M2's, owner `oaf_purge`) in the `oaf` table, oaf-api#219, PR #274. Recorded in *Amendments (2026-11-05)* items 4 to 9.
- **A:** 2026-11-04: A145 (`oaf.current_credential_is_restore()`, owner `oaf_operator_check`), oaf-api#210: a restore session is refused every write, so it stays admitted only to `restoreCurrentTenant` and reads.
- **A:** 2026-11-17: A169 (`oaf.enqueue_firing_job_row(uuid, text, uuid, text, uuid)`, owner `oaf_minting`, executable by `m11_triggers_definer` only), and the firing key in a webhook firing's binding, oaf-api#420 (*Amendments (2026-11-17, oaf-api#420)*).
- **A:** 2026-11-17: A170 (`oaf.current_credential_person()`, owner `oaf_key_revoker`, executable by `oaf_app` only), oaf-orchestrator#61 (*Amendments (2026-11-17, oaf-orchestrator#61)*).
- **A:** 2026-11-18: A173 (`oaf.current_run_thread()`, executable by `oaf_app` only), oaf-api#481 (*Phase 4 start amendments*).
- **A:** 2026-11-19: A174 (`oaf.bound_trigger_target()`, M11's, executable by `oaf_app` only), oaf-kernel#216 and oaf-orchestrator#104 (M11 *Amendments (2026-11-19, oaf-orchestrator#104)*).
- **A:** 2026-11-28: A175 (`oaf.current_run_on_behalf_of()`, executable by `oaf_app` only), oaf-api#641, listed by OpenAgenticFramework#628 (*Amendments (2026-11-28, OpenAgenticFramework#628)*).
- **A:** 2026-12-09: A176 (`oaf.write_workspace_creation(text)`) and A177 (`oaf.may_create_workspace()`), owner `oaf_auth_settings_writer`, for the workspace-creation setting (create and join workspaces).
- **A:** 2026-11-17: A171 (`oaf.dequeue_firing_job(text)`) and A172 (`oaf.finish_firing_job(uuid, boolean)`), owner `oaf_minting`, executable by `oaf_triggers_worker` only, oaf-api#421 and oaf-triggers#24 (*Amendments (2026-11-17, oaf-triggers#24)*).
- **A:** 2026-12-09: A179 (`oaf.operator_user_directory(uuid, int, text, uuid[])`, owner `oaf_operator_check`), the operator's user directory; *Amendments (2026-12-09, operator directory)*.
- **C:** 2026-11-05: C75 (ADR 0009 point 1's `expires_at` is issue + `access_token_minutes`, read per issuance, never retroactive; OpenAgenticFramework#152). 2026-11-03 (run-ahead): C74 (`oaf.mint_api_key` signature) and the new roles in C27. 2026-11-01: C73 (bearer value format; the resolver reads the tenant from it, oaf-api#12 G1). C1, C2, C3, C12, C13, C23, C25; fix round 1: C26 (first-admin exception, step-up window), C27
  and C28 (`oaf_tenancy`, `oaf_crossmint`, the authority tables), C29 (`RunScope.providers`,
  `BrokerGrant`), C35 (buyer key, `revokeApiKey` with an `api_key`), C38 (approval links, source
  table), C39 (nine cookie-guarded endpoints); after fix round 1: C9 (each module's `outbox`, M1
  migrating the shared read path), C43 (run credential = one claim), C48
  (the event-consumer definers), C49 (`oaf-auth` holds no M3 code, R23), C50 (runner-bound run
  credentials); fix round 2: C53 (per-module event readers), C56 (`file_link` credentials and
  `credential_id`, R27), C60 (self-rotating buyer key, R34), C61 (kind checks in `oaf_tenancy` definers),
  C62 (`create_owner_membership` pinned, R36), C63 (`run_scope`, R37), C64 (the undo context, R32); fix round 3: C67 (bound job credentials), C68 (`file_link` confined by
  the database), C69 (buyer key expiry at most one year, R39); phase 5 start: C109 (a narrow key
  scope narrows the MCP server too, because M12 calls `authorize` and keeps no list of its own),
  C110 (MCP OAuth: the token is a `session` this module issues, with this module's refresh and
  revocation, and there is no client-credentials grant).
- **A:** 2027-01-01: A186 (`oaf.delivery_binding(uuid)`, M12's), A187
  (`oaf.finish_delivery_job(uuid, integer, text)`) and A190 (`oaf.dequeue_delivery_job()`), the last
  two owned by `oaf_minting`, listed in section 2's `oaf` table as M11's firing trio is; glue#57.
  A92 and A156 also change: an event job records the **event type** its emitter's row carries, so a
  consumer that may not read the emitter can still know what it is consuming, and the consumer set
  gains `m12`.

## Amendments (2026-10-31)

Rulings for `oaf-kernel#50`:

1. **Refresh reuse revokes the family's access tokens too.** ADR 0009 point 2's "revokes the whole
   family" covers every `session` credential the family minted, not only its refresh tokens: a reuse
   outside the grace means the refresh token was stolen, and an access token minted from it is just as
   stolen. To make this one statement, each `session` row in `oaf.credentials` records
   `refresh_family_id`, and revoking a family sets `revoked` on every row with that id, in the same
   transaction. The same applies to `logoutEverywhere` and to the second grace hit.
2. **"May read any parent"** is `authorize(ctx, "<parent kind>.read", parent)` (section 3, point 4).
3. **`refreshSession` authenticates by the refresh cookie alone.** An `Authorization` header sent with it
   is ignored: it is neither checked against the family nor required. The cookie decides the family,
   and the minted access token belongs to that family.
4. **Ancestors are listed by the caller** (amends 2): `Target.parents` is the full, flat ancestor chain,
   built by the owning module from its own records. M1 does not recurse through a lookup.
5. **Access token and cookie from different families** on an endpoint taking `session` + cookie:
   `switchTenant` and `stepUp` refuse with `auth.refresh_invalid` (401), so a step-up can never land on
   another family; `logout` refuses nothing and revokes **both** the presented access token and the
   cookie's family. Test: `test_session_and_cookie_from_different_families`. This holds even when the
   access token and the cookie belong to **different users**: revoking is never an escalation, and a
   logout that refuses would leave both live.

## Amendments (2026-11-02)

Two changes, one day, one subject. **The first added the operations and decided nothing; the second
decided what the first had recorded as open.** They are separate because this repository requires a
security-relevant contract decision to get its own adversarial round, and #147's was reviewed as an
additive amendment.

1. **`getAuthSettings` / `updateAuthSettings` added** (section 3, *Installation operator*).
   **Ruling:** oaf-api#16 (phase 1 Task 22) *Step 0*, carried as a separately reviewed design change
   by OpenAgenticFramework#147 — #16 had the contract change inside a feature ticket, which this
   repository forbids. `GET` / `PUT /v1/operator/auth-settings` carrying three of the
   `installation_auth_settings` singleton's values (`buyer_first_key_days`, `access_token_minutes`,
   `operator_step_up_minutes`), the `request.validation` refusal of `buyer_first_key_days` over 365
   (ruling R39, which sits beside the key-issuance cap rather than replacing it), and
   `require_operator(ctx, recent_second_factor=True)`. The field list is #16's verbatim. Five things
   #16 left unsettled were recorded as open questions 12 to 16 rather than decided.

2. **Those five questions ruled and written in** (sections 2, 3 and 7).
   **Ruling:** the coordinator's, on OpenAgenticFramework#147, 2026-11-02; carried here by
   OpenAgenticFramework#150.
   - **16 — a fixed 15-minute step-up window for this one operation**, never
     `operator_step_up_minutes`, stated in section 2 *Operator two-factor* **with its reason**: this
     operation writes that setting, so gating it by the setting would let the operation widen its own
     gate. The ordering alternative (authorise against the window in force before the change) was
     considered and rejected: it closes the hazard only while every implementer gets an ordering
     right, and that failure is silent.
   - **15 — the behavioural contract:** all three fields writable; `PUT` merges, so an omitted field
     is preserved and there is no reset-to-default; an explicit `null` refused; the body must carry
     at least one of the three; **validation is atomic**, so a refusal leaves all three unchanged;
     `GET` returns the settings object and `PUT` the resulting settings; `200` on both.
   - **12 — the accepted domain:** integers only, no fractions, no `null`; `buyer_first_key_days`
     1 to 365, `access_token_minutes` 1 to 15, `operator_step_up_minutes` 1 to 15. Both
     security-relevant settings cap at their default, so neither can ever exceed the 15-minute
     baseline the architecture states — a ceiling, not a ratchet; open question 18 records what
     that leaves possible.
   - **13 — the approval-link lifetime stays out:** no public operator operation exposes it in
     phase 1, confirmed intended; no fourth field was added.
   - **14 — two phase 1 test names** in section 7: the setting-level 365 refusal, which the
     key-level test does not cover, and 15's atomicity.

## Amendments (2026-11-05)

**Ruling:** the coordinator's, on OpenAgenticFramework#150, 2026-11-02; carried here by
OpenAgenticFramework#152. Open questions 17, 18 and 19 settled and removed from the list; 20 removed
because `rules.md` already records it (OpenAgenticFramework#153); 21 raised.

1. **18 — a ceiling, not a ratchet, stated as the property** (section 2 *Operator two-factor*;
   section 3). A tightened `operator_step_up_minutes` constrains the other operator operations, not
   `updateAuthSettings`, so an operator whose second factor meets the fixed 15 minutes may put both
   values back to 15. This corrects the inference, available from the 2026-11-02 wording of
   ruling 12, that the 1-to-15 ranges mean the settings only tighten. The reason is stated with it:
   the fixed gate is satisfied, not bypassed; nothing exceeds the 15-minute baseline; and
   monotonic decrease, or gating this operation on the tightened window, would leave an installation
   unadministrable once the factor ages, with no break-glass designed.
2. **17 — last-write-wins in phase 1, with all three mitigations** (section 3): the merge (different
   fields do not collide), the ranges (a lost update cannot leave a value out of range), and the M13
   audit entry every `PUT` writes (a lost update is visible in the audit log, though not to the
   caller). No revision, `ETag` or `If-Match` is invented, and whether a later phase adds one is not
   decided here.
3. **19 — next evaluation, no retroactive revocation, no caching** (section 2, *When a changed
   setting takes effect*): `access_token_minutes` applies to tokens minted after the change and
   issued tokens keep their `expires_at`; `operator_step_up_minutes` is evaluated per authorisation
   check; both are read per operation. ADR 0009 point 1's `expires_at` becomes issue +
   `access_token_minutes` (1 to 15, default 15): ADR 0009 *Amendments (2026-11-05)*, contracts
   list C75.

**Open question 21 and the accepted oaf-api deviations** (2026-11-05). Item 4 is the coordinator's
ruling on the question #152 raised. Items 5 to 9 record what oaf-api shipped where it differs from
or adds to this contract, each already reviewed and merged there; the body text above is fixed in
place to match the merged code.

4. **21 — `updateAuthSettings` returns the row as this write left it** (section 3; open question 21
   removed). The response is the write's own `RETURNING`, not a later read, so under concurrency it
   says what this caller's write did, not what is in force after another session's write. A contract
   test asserts the response against its own statement's post-write row. Coordinator ruling,
   2026-11-05; raised by OpenAgenticFramework#152.
5. **A142 lives in `oaf` and takes the provider; the OIDC issuer is checked** (section 1
   `oaf_auth_settings_writer`; section 2 `oaf` table, A134 and A142; section 3
   `configureSignInProvider`). A142 is `oaf.is_sign_in_provider_secret(p_secret uuid, p_provider
   text)`, owned by `oaf_installation_secret_reader` and migrated by M3's chain: a module's SQL may
   call only its own schema and `oaf` definers, and A134 is created by M1's chain, so the contract's
   `m03_vault.` spelling could not be built. It is true only for a `sign_in_provider` secret named
   `sign_in_provider_<p_provider>`, so a handle stored for another provider is refused like an
   unknown one. `issuer` must be an absolute `https://` URL with a host, no userinfo and no fragment,
   enforced by the same pattern in the route and in A134. oaf-api#226, PR #270.
6. **Two-factor as built** (section 1 `second_factor_attempts`, `two_factor`, `refresh_tokens` and
   the role `oaf_factor_policy`; section 2 A151, A152, A153; section 3 the login rows,
   `completeSecondFactor` and `removeTwoFactor`). A152's owner is the new `NOLOGIN BYPASSRLS` role
   `oaf_factor_policy`, not `oaf_owner`, which cannot see another tenant's `tenant_auth_policy` row
   under `FORCE` row-level security and would answer `false` for every target.
   `second_factor_attempts` gains `auth_method` and `failed_codes`; `completeSecondFactor` writes
   `second_factor_at` and `second_factor_method` on the family it starts; `two_factor` gains
   `failed_codes`, `failures_since` and `codes_refused_until`, so five wrong codes in 15 minutes
   refuse that user's codes for 15 minutes. A153 `oaf.owns_a_publisher_tenant()` answers
   `removeTwoFactor`'s publisher refusal for a tenant in any state. A151 and A152 exclude a `restore`
   session. Login answers `{second_factor_required, attempt_id}` for an enrolled user, superseding
   the phase 1 503 of *Amendments (2026-11-03, run-ahead)* item 25. oaf-api#228, PR #265.
7. **`switchTenant` as built; an owner may enter their own suspended workspace** (section 2 A152;
   section 3 `switchTenant`). The refusal order, and A152 answering for a membership in an `active`
   tenant or in a `suspended` one whose role is `owner`; every other role still gets
   `tenant.suspended`, and the two-factor requirement applies to the suspended target as to an
   active one. oaf-api#262, PR #272.
8. **`createPasswordResetLink` is audited** (section 3). Actions
   `identity.member.password_reset_link_created`, in the token's transaction, and
   `identity.member.password_reset_link_refused`, after a definer refusal; a failed success entry
   answers 503 `platform.unavailable` with nothing issued. Neither is an event. oaf-api#268, PR #269.
9. **A154 `oaf.count_purges_held_by_buyers()` in the `oaf` table** (section 2). M2's, owner
   `oaf_purge`, executable by `oaf_maint` only; specified in M02 section 2 *Grace-end purge* with
   A63's publisher check (M02 *Amendments (2026-11-05)*). oaf-api#219, PR #274.

## Amendments (2026-11-03, run-ahead)

1. **`ApiKey` shape and phase 1 limits.** The field list, `last_used_at` null, listing order with revoked keys, `name` 1 to 200 and not unique, `scope` and `rate_limit` and an empty `PATCH` refused as `request.validation`, a revoked key `auth.api_key_not_found`, successor inherits `created_by` and `self_rotating` and records `rotated_from`; ruled 2026-11-03 (run-ahead), oaf-api#16.
2. **Open question 9 answered; `getSignInOptions`.** No link from `signUp` with delivery off, the account stays unverified, only `createInvitation` and `createPasswordResetLink` return links, `requestPasswordReset` returns nothing, an invitation link does not verify an email; `methods` and the exact case-insensitive domain rule; ruled 2026-11-03 (run-ahead), oaf-api#128.
3. **`oaf-auth` wiring.** `api_internal_url` / `OAF_API_INTERNAL_URL` (default `http://api:9000`), the personal tenant's name and language, `oaf.enqueue_signup_key_job` in the sign-up transaction and `M03.create_tenant_key_for_signup` after commit with `signup-key:<lifecycle_id>`, `active` versus `setting_up` (T11), mail key `mail:<email_token_id>`; ruled 2026-11-03 (run-ahead), oaf-api#128.
4. **`oaf.credentials.refresh_family_id`** defined: `uuid NULL`, session rows only, partial index, no foreign key; restore sessions carry their cookie's family too (section 1; `oaf.mint_restore_session` gains a required family argument, review round 1). Gives point 1 of Amendments (2026-10-31) its column; ruled 2026-11-03 (run-ahead), oaf-api#158.
5. **`oaf.mint_session` takes the family, `auth_time` and `auth_method`**: six required arguments, no DEFAULT, NULL raises 22023; the 3-argument form is dropped in the same migration (section 2 `oaf` table). Supersedes the 3-argument signature in that table; ruled 2026-11-03 (run-ahead), oaf-api#158.
6. **`oaf.revoke_session_family(uuid)` (A127)** revokes every session row of a family in the family's transaction; ruled 2026-11-03 (run-ahead), oaf-api#158.
7. **`oaf.revoke_session(text)` (A128)** revokes the one session row with a hash, used by `logout` for the presented bearer; a missing or malformed header is a no-op; ruled 2026-11-03 (run-ahead), oaf-api#158.
8. **`refresh_tokens.grace_hits`**, per token: the first in-grace presentation returns an access token and sets no cookie; a presentation with `grace_hits >= 1` revokes the family (refresh tokens and, through A127, sessions) and refuses `auth.refresh_reused`; outside the grace, the first reuse does the same (section 1 and section 2 *Sessions*); ruled 2026-11-03 (run-ahead), oaf-api#158.
9. **Session deadlines use the database clock only**; `SessionService` takes no clock; other modules' process-clock comparisons are follow-ups, now oaf-api#223 (section 2 *Sessions*); ruled 2026-11-03 (run-ahead), oaf-api#170. Amended 2026-11-04: the grace pair (`superseded_at` and its 10-second comparison) uses `clock_timestamp()`, not `now()`.
10. The `oaf` table's row for `oaf.provider_error_rates()` now gives its signature and grants: `RETURNS TABLE(kind text, error_rate double precision)`, `STABLE`, owner `oaf_fleet` with `SELECT (provider_id, tenant_id, status, at)` on `usage_records` and `SELECT (id, kind)` on `providers` only for this function; kinds used by fewer than 3 tenants in the hour omitted, no tenant id, provider id or count returned (README A31 edited in place) (ruled 2026-11-03 (run-ahead), review round 1); ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17.
11. **Operator gate fails closed; TOTP enrolment and step-up come ahead of oaf-api#18** (section 2 *Operator two-factor*). Supersedes the implication that enrolment could wait for the login challenge: `require_operator` and the first-admin gate have no off switch, so `startTwoFactorEnrollment`, `confirmTwoFactorEnrollment` and `stepUp` return to the factory path; oaf-api#16's tests seed the family's second-factor time directly. ruled 2026-11-03 (run-ahead), oaf-api#16.
12. **`second_factor_at` and `second_factor_method` on `refresh_tokens`, and A129** (sections 1 and 2): written by `stepUp` and `confirmTwoFactorEnrollment`, never by a refresh; `oaf.current_session_second_factor_at()` is owned by `oaf_operator_check`, which gains two column `SELECT`s, and recency is compared in SQL. ruled 2026-11-03 (run-ahead), oaf-api#16.
13. **A130 `oaf.revoke_api_key(uuid)`** (sections 2 and 3): `revokeApiKey` revokes through it; one 404 for unknown, revoked and other-tenant keys. ruled 2026-11-03 (run-ahead), oaf-api#16.
14. **`oaf.mint_api_key(text)` becomes `oaf.mint_api_key(p_hash text, p_expires_at timestamptz)`** (section 2): the 90-day constant is gone; the expiry is bounded in the definer; `oaf.rotate_api_key`'s original lifetime is `expires_at - created_at`. Supersedes the one-argument row. ruled 2026-11-03 (run-ahead), oaf-api#16.
15. **Setup hooks write through A131 and A132, owned by the new role `oaf_setup_writer`** (sections 1 and 2): both refuse unless `oaf.check_setup_token` passes on the setup token hash, the last argument; `SetupHooks.create_first_admin` and `reset_operator_access` gain `setup_token_hash` (and `workspace_name` for the first); `oaf.revoke_all_sessions` gains `oaf_setup_writer` as an executor. Supersedes the hooks' earlier signatures, which carried no setup token. ruled 2026-11-03 (run-ahead), oaf-api#16.
16. **Installation sign-in settings writes A133 and A134** (sections 2 and 3): operator-only definers behind `require_operator(recent_second_factor=True)`, audited without secrets; `testSignInProvider` stays out until oaf-api#130. ruled 2026-11-03 (run-ahead), oaf-api#16.
17. **Review round 1 on items 11 to 16** (ruled 2026-11-03 (run-ahead), review round 1): A131 checks a `first_run` token (A135, not consumed) under `pg_advisory_xact_lock(3, 0)`; A132 consumes the `recovery` token itself and takes the operator's email; `oaf_setup_writer` gains column `SELECT`s; A130 is owned by the new `oaf_key_revoker` and A133, A134 by the new `oaf_auth_settings_writer`, none by `oaf_owner`; `api_keys` gains `created_at` and `credential_id`; `mint_api_key` refuses NULL; every operator route passes `recent_second_factor=True`; second-factor columns copy forward on rotation; `createFirstAdmin` creates the first tenant in A131's transaction.
18. **Login's tenant choice, A136 `oaf.login_memberships(uuid)`** (section 2). Newest unrevoked refresh family's tenant if still `active`, else the lowest membership id among `active` tenants, else `auth.membership_not_found`; `switchTenant` reads the same definer. Owner is `oaf_minting`, `EXECUTE` to `oaf_auth` only; ranks `active` then `setting_up` (review round 1). Adds `auth.membership_not_found` to `loginWithPassword` and `completeLogin`. ruled 2026-11-03 (run-ahead), oaf-api#128.
19. **`login_attempts.user_id` and `handoff_issued_at`; `completeLogin` as one statement** (sections 1 and 3). The 60 s window is measured from `handoff_issued_at`; a verifier mismatch, empty included, is `auth.verifier_mismatch`, compared in constant time, and the code is burned either way. ruled 2026-11-03 (run-ahead), oaf-api#128.
20. **Invited sign-up carries the invitation token** (sections 1, 2, 3). `email_tokens.invitation_token_hash`; A137 `oaf.check_signup_invitation(text, text)` and A138 `oaf.accept_invitation_at_signup(uuid, text)`, owned by the new `NOLOGIN BYPASSRLS` role `oaf_invitation_accept`, `EXECUTE` to `oaf_auth` only; same checks and errors as `oaf.add_membership`; `auth.invitation_email_mismatch` added to `signUp`. An invitation bypasses the sign-up policy and the domain list; accepting on a matching email alone is refused. A138 reads the user's verified email, writes the membership events and runs in a savepoint (review round 1). **Supersedes** the earlier reading that a sign-up and an invitation were separate steps, in which an invited user accepted by `acceptInvitation` under a session after verifying. ruled 2026-11-03 (run-ahead), oaf-api#128.
21. **Pre-hijack** (section 3). **Supersedes** the first reading, which overwrote an unverified account. Pending password, name and language ride on each `verify_email` token; `signUp` answers 202 always and `auth.email_taken` is no longer returned by it; an unverified account never holds a session (review round 1). ruled 2026-11-03 (run-ahead), oaf-api#128.
22. **Passwords** (sections 1 and 3). 12 to 256 code points, untrimmed; argon2id through `argon2-cffi` defaults as a PHC string; a dummy-hash verification for an unknown email or a user with no password; the password is checked before `auth.email_not_verified`; sign-up inserts the `password` `login_methods` row. ruled 2026-11-03 (run-ahead), oaf-api#128.
23. **`createPasswordResetLink`** (section 3). Belongs to oaf-api#128; caller `admin` or `owner`; `auth.role_too_high` unless the target's role is strictly lower; new `auth.reset_link_not_allowed` for a member of another tenant, the operator or an enrolled two-factor user; delivered through `send_email(ctx, "password_reset", ...)`. ruled 2026-11-03 (run-ahead), oaf-api#128.
24. **Email tokens** (section 1 `email_tokens`; section 3 `confirmEmailVerification`, `requestPasswordReset`, `confirmPasswordReset`): `token_urlsafe(32)` stored as hex sha256, 24 hours, single use by a conditional `UPDATE ... RETURNING`, `auth.token_invalid` (400) or `auth.token_expired` (410), a new token of a purpose deleting older unused ones, links with the token in the fragment under the first recorded UI origin, a reset to any existing non-disabled account without verifying it. Supersedes the earlier `reset_password` purpose spelling in section 1 with `password_reset`. ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#128
25. **Password login edges** (section 3 `loginWithPassword`; section 5): a user with an enrolled `two_factor` row is refused `platform.unavailable` (503) until oaf-api#129's login challenge exists; failed logins counted per minute window on the database clock and written to the installation audit through M13 (actor `system:oaf-auth`, action `login_failed`, target `login/password`, no email or password); success audited under the new session (action `login`); a failed audit write revokes the new session and family. ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#128
26. **A139 `oaf.my_profile()`** (section 2 `oaf` table; section 3 `getCurrentUser`): one row for the `session` subject, `role` and `membership_id` from `oaf.member_profiles()`, `is_operator` from `oaf.current_credential_is_operator()`. ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131
27. **A140 `oaf.update_my_profile(text, text, text)`** (section 2 `oaf` table; section 3 `updateCurrentUser`): `session` only, user from `oaf.current_subject()`, owner the new `NOLOGIN` role `oaf_profile_owner` (shared with A139; column-level grants as in section 2); route validation and audit as in section 3. ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131
28. **`listMyMemberships` served by A141** (section 3): `m02_tenancy.my_workspaces`, specified in M02 section 2; the tenant id is never returned. ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131
29. **Review round 1 rulings** (section 1 `email_tokens`, `users`; section 2 A7, A139, A140; section 3 `loginWithPassword`, `completeLogin`, `getCurrentUser`, `updateCurrentUser`, `listMyMemberships`; section 7): purpose and disabled-user predicates inside the single-use `UPDATE` with one read to choose `auth.token_expired`; password verified before the enrolled-two-factor 503, and `completeLogin` fails closed the same way; A139 and A140 owned by the new `NOLOGIN` role `oaf_profile_owner` (replaces `oaf_profile_writer`); A7 withdrawn in favour of A141; `auth.credential_kind_not_accepted` for a non-`session` credential; no cookie and no token on an audit failure; profile audit records field names only, in the update's transaction; ruled 2026-11-03 (run-ahead), review round 1.
30. **Security check of the run-ahead owner roles** (sections 1, 2, 3 and 7; OpenAgenticFramework#149; ruled 2026-11-03 (security check)): `oaf.consume_setup_token(text, text)` gains `oaf_setup_writer` as an executor and A132's `two_factor` `DELETE` is bounded to the matched operator; `oaf_key_revoker`'s grants are column-limited and **A130 enforces the admin role itself** (`auth.forbidden`), superseding item 13's application-only check; `oaf_auth_settings_writer`'s `UPDATE` is limited to `signup_mode`, `signup_email_domains` and `sign_in_providers`, and A134 checks the handle through M3's A142 instead of reading `m03_vault.installation_secrets`; `oaf_invitation_accept`'s `SELECT`s and `INSERT`s are column-limited, with a two-tenant negative control; the audit of A133 and A134 is written by the route, not through a grant. ADR 0014 *Amendment (2026-11-03)* and rules.md 15 list the six owner roles.
31. **Redirect sign-in rulings** (section 1 `login_methods`, `login_attempts`; section 2 A134; section 3 `handleProviderCallback`, `configureSignInProvider`; section 7): login methods carry `issuer` and are matched on `(provider, issuer, subject)`; Microsoft is single-tenant by default, with the tenant carried in a required `issuer` and `organizations`, `consumers` or `common` only as an explicit operator choice; `login_attempts` holds the nonce and PKCE verifier; the callback lands on `/auth/callback#code=`. A sign-in through a provider by a user with two-factor still answers the second-factor challenge. Ruled 2026-11-05, oaf-api#130, PR #279.

## Amendments (2026-11-16, oaf-api#27)

1. **A96 and A97 live in the `oaf` schema** (section 2): `oaf.oauth_flow_binding(uuid)` and
   `oaf.firing_binding(uuid)`, were `m05_tools.…` and `m11_triggers.…`. Owners and execute lists are
   unchanged; the schema follows `oaf.firing_outcome` (A100), because `oaf.mint_bound_job_credential`
   calls them and M1 names no other module's schema.
2. **A162 `oaf.current_job_binding()` and A163 `oaf.revoke_current_bound_job_credential()`** (section 2):
   the authorizer reads a bound `job`'s binding through A162 and denies a credential it knows is bound
   when the binding is unreadable or revoked, never falling back to plain-`job` reach; A163 is how the
   single-use `oauth_flow` credential is spent (token store complete or callback end).

## Amendments (2026-11-16, oaf-api#26)

1. **A164 `oaf.renew_run_credential(uuid, timestamptz)`** (section 2): the lease heartbeat's credential
   extension as its own definer, called by M9's `renew_run_lease`; the claim's mint also revokes the run's
   previous run credentials and broker tokens, serialized per run.

## Amendments (2026-11-16, oaf-api#381)

1. **The service-token overlap is one hour** (section 1 `oaf.service_identities`; section 2
   `register_service_identity`). ADR 0020 point 3 named an overlap window and gave it no length; the
   hash a rotation replaces now expires at most one hour after the registration (`LEAST`, so a second
   rotation inside the window never lengthens it), and the new hash has no expiry. A previous hash an
   earlier install left unbounded gets the same hour from the upgrade. Ruling on oaf-api#172.
2. **A166 `oaf.revoke_service_identity(text, text)`** (`oaf_maint` only) and **A167
   `oaf.sweep_expired_service_identities()`** (`oaf_sweeper` only, hourly) (section 2): a replaced hash
   can be refused from the revoking commit rather than an hour later, and an expired one is deleted.

## Amendments (2026-11-16, oaf-runner#4 and oaf-runner#53)

Ruled 2026-11-16, raised by
[oaf-runner#4](https://github.com/OpenAgenticFramework/oaf-runner/issues/4) and
[oaf-runner#53](https://github.com/OpenAgenticFramework/oaf-runner/issues/53); the body text above is
fixed in place.

1. **`BrokerGrant` carries the token's own expiry** (section 2). New optional field
   `expires_at: datetime | None`: `resolve_broker_token` returns `oaf.broker_tokens.expires_at` of the
   token it resolved. The broker caches a grant until **min(insert + 60 s, `expires_at`)** and does
   **not** cache a grant without one, so a cached lookup never outlives the token. M10's "cached
   ≤ 60 s" (section 3 *Broker token*) is unchanged and still the upper bound. Additive: a resolver that
   does not yet fill the field answers grants the broker looks up on every request. A later renewal
   (`oaf.renew_run_credential`, A164) only extends a token, so a cache capped at the earlier expiry
   costs one more lookup and never admits a dead token.

## Amendments (2026-11-16, oaf-api#395)

1. **A9 returns the token's own expiry** (section 2; README A9). `oaf.resolve_broker_token(text)` returns
   `oaf.broker_tokens.expires_at` as one more column, which is what fills `BrokerGrant.expires_at`
   (*Amendments (2026-11-16, oaf-runner#4 and oaf-runner#53)*; the field stays optional). The result type
   changed, so `m01_identity/0030_broker_token_expiry` drops the function and creates it again with its
   one grant, to `oaf_app`; the body is otherwise 0025's.

## Amendments (2026-11-16, oaf-api#404)

1. **A `file_link` is refused at every tenant wall outside M18's `files` and `outbox`** (section 2,
   *How `authorize` decides* step 1). Each wall that admitted the kind, and each read policy that did,
   gains `(SELECT oaf.current_credential_kind()) IS DISTINCT FROM 'file_link'`, by `ALTER POLICY`, so no
   other kind gains or loses anything; `oaf.current_tenant()` is unchanged, because M18's walls and M3's
   `file_key_for_link` read the tenant through it under a link. The one exception is the residual on M3's
   key tables under a `PUT` link (M03 *Amendments (2026-11-16, oaf-api#404)*), until oaf-api#405. M9's,
   M10's and M11's tables owe the same clause from their own migrations (oaf-orchestrator#43,
   oaf-runner#55). Ruling on oaf-api#404.

## Amendments (2026-11-16, oaf-api#406)

1. **Three maintenance logins** (section 1 *Database roles*): `oaf_files_maintenance`,
   `oaf_orchestrator_consumers` and `oaf_runner_maintenance`, with their grants as listed there, and
   their M9 and M10 grants from oaf-orchestrator#44 and oaf-runner#56. No service logs in as `oaf_maint`,
   whose password is stored nowhere (ADR 0010 point 7a). Coordinator ruling on OpenAgenticFramework#71.

## Amendments (2026-11-17, oaf-api#420)

Found on oaf-orchestrator#48: a triggered start records its run's scope under the firing's `job`
credential, and only a webhook firing's credential was bound. M9 needs every triggered start to carry a
credential bound to a firing (oaf-orchestrator#50), so schedule and watcher firings get one too.

1. **`record_run_scope` admits a firing's bound `job`** (section 2, operations table and the note under it):
   `bound_source_kind` ∈ {`webhook_firing`, `schedule_firing`, `watcher_poll`}, live. Every other `job` is
   refused.
2. **The binding carries the firing key** (A95, A97). `oaf.firing_binding(uuid)` also returns the firing's
   `firing_key`. A95 writes a `webhook_firing` credential's scope as `{trigger_id, firing_key}`. Once the
   scope names a firing key, M9's `start_triggered_run` and `get_triggered_run` refuse any other key with
   `auth.forbidden`, so one firing's credential cannot start or look up another firing of its own trigger
   (M09 *Triggered starts*).
3. **Schedule and watcher firing jobs are written through M1** (new A169,
   `oaf.enqueue_firing_job_row(p_tenant uuid, p_kind text, p_trigger uuid, p_firing_key text,
   p_secret uuid)`):
   - Executable only by `m11_triggers_definer`, the owner of `oaf.enqueue_due_schedules()` and
     `oaf.enqueue_watcher_polls()`, which call it. It is shaped like A92: the tenant comes from the calling
     M11 definer's own row, and M1 reads no M11 table.
   - `p_kind` is `schedule_firing` or `watcher_poll`, and anything else is refused (22023).
   - A `schedule_firing` needs `p_firing_key`, which is the slot, and takes no `p_secret`. It is idempotent
     on (tenant, trigger, firing key), which is what keeps a slot from firing twice.
   - A `watcher_poll` takes no firing key, because one poll finds many items and each has its own key. Its
     `p_secret` is the watcher connection's secret handle, or NULL when the watcher uses no connector.
   - `oaf.jobs` gains `trigger_id uuid`, `firing_key text` and `secret_id uuid`, written only by A169.
4. **`oaf.dequeue_job()` mints the bound credential** for those rows. The `job` it mints has
   `bound_source_kind` = the job's kind, `bound_source_id` = the job id, and `bound_scope` =
   `{trigger_id, firing_key}` for a schedule firing or `{trigger_id}` plus `secret_id` when set for a watcher
   poll. Expiry stays at 15 minutes. Other job kinds keep the plain credential they have now.
5. **Reach** (section 2 *How `authorize` decides* step 1). A `schedule_firing` reaches what a
   `webhook_firing` reaches: its own trigger's firing actions and nothing else. A `watcher_poll` reaches its
   trigger's firing actions and, when its scope names a secret, `secret.use` on that one secret (M03
   `use_secret` for the connector). It reaches no other `job_ok` action.
6. **Unchanged.** The commit-check hold (`FOR SHARE` in `oaf.current_credential_kind()`) stays
   `webhook_firing`-only, because only a webhook handler races `oaf.revoke_firing_credentials`.
   **Email and test-button firings are bound the same way** (coordinator ruling, 2026-11-17). Their jobs
   are written through A169 with kinds `email_firing` and `test_firing`, the trigger id and the firing key
   (the message's key, or the test key). Their credential's scope is `{trigger_id, firing_key}` and reaches
   what a `webhook_firing`'s reaches, and both kinds join `record_run_scope`'s list. An unbound `job` stays
   refused. oaf-api#421 builds this together with the schedule and watcher binding.
7. **Build order.** oaf-api#420 builds item 1 for `webhook_firing`, the only binding that exists so far.
   oaf-api#421 builds the rest: A169 and the `oaf.jobs` columns, the `dequeue_job` binding, the reach
   in item 5, and `schedule_firing` and `watcher_poll` in `record_run_scope`'s list, all in oaf-api. The
   firing key in A97, with A95 writing it, lands together in oaf-triggers and oaf-api. M9's key check is in
   oaf-orchestrator. Until each one lands, the firings it covers stay refused, so the gap fails closed.

## Amendments (2026-11-17, oaf-orchestrator#61)

Found on oaf-ui#74 and ruled on
[oaf-orchestrator#61](https://github.com/OpenAgenticFramework/oaf-orchestrator/issues/61): M9's creator
rule compared credential subjects, and an `api_key`'s subject is the key, so one person could create a
pending action with their key and answer it from their session. M9 needs the person behind the
credential, and no M01 operation open to it named one.

1. **A170 `oaf.current_credential_person()`** (section 2; README A170). No argument; `RETURNS uuid`,
   `STABLE`, `SECURITY DEFINER`, `search_path` pinned to `pg_catalog`.
   - A live `session` answers its user (`oaf.current_subject()`).
   - A live `api_key` answers `api_keys.created_by`, the user who minted the key, read from the row
     whose `id` is `oaf.current_credential_id()` in `oaf.current_tenant()`, **only while that user is a
     member of the key's tenant** (`oaf.memberships`). A buyer's first key is created by the publisher
     and has no creator of the buyer; its successors inherit none. Both answer NULL, as does a key whose
     creator has since left the tenant.
   - Every other kind, and no live credential at all, answers NULL.
   - The credential is read only through the four context readers, so the function names no key and no
     tenant of its own and cannot be aimed at another credential: it is no lookup oracle.
   - Owner `oaf_key_revoker`, which already reads the key's tenant, id and revocation and the membership
     columns for A130 and executes the four readers. It gains `SELECT (created_by)` on
     `m01_identity.api_keys` and nothing else. It is not `BYPASSRLS`, so the `api_keys` tenant wall
     still applies to its read.
   - Executable by `oaf_app` only, the login M9's listeners use. The guard pins the `EXECUTE` list.
2. **M9 records and compares the person** (M09 *Amendments (2026-11-17, oaf-orchestrator#61)*). M9 calls
   A170 in its scoped transaction when a person creates a pending action, stores the answer as
   `created_by_user`, and calls it again when an action is answered. Two equal non-NULL answers are
   `pending_action.self_answer`. When either side is NULL, today's subject compare decides.
3. **Build order.** The definer and its pin land in oaf-api first. M9's column and check land in
   oaf-orchestrator after that, with its paired guard pin.

## Amendments (2026-11-17, oaf-triggers#24)

1. **The trigger service's two logins** (section 1 *Database roles*): `oaf_triggers_maintenance` and
   `oaf_triggers_worker`, created by `oaf-migrate bootstrap` with their password files on a fresh
   install and on an existing one (an install that lacks exactly these two, or every login added since
   oaf-api#406, is upgraded by the plain bootstrap every start runs). `oaf.dequeue_firing_job(text)`
   (A171) and `oaf.finish_firing_job(uuid, boolean)` (A172), which oaf-api#421 built for `oaf_worker`,
   move to `oaf_triggers_worker`, and their bodies admit that session user alone. Coordinator ruling on oaf-triggers#24.

## Amendments (2026-11-18, oaf-kernel#173)

1. **The undo context binds the exact reversing request** (section 2 `on_behalf_of_undo_context`; *How
   `authorize` decides* step 1). Keyword-only `body_digest` and `if_match`, both optional, so existing
   callers keep working. `UNBOUND` (type `Unbound`) is a sentinel distinct from `None`. Once bound, the
   context admits only a served request with the same body digest and `If-Match`; bound with no
   revision, only a request with no `If-Match`. This is the `(operation, target, body_digest, if_match)`
   binding M15's undo uses (M15 rule 7).
2. **The served request** (kernel `oaf_kernel.contracts.m01_identity`): `ServedRequest(body_digest,
   if_match)`, `CURRENT_REQUEST` and `serving_request(*, body_digest, if_match)`, beside
   `CURRENT_OPERATION` and `serving_operation`. Whatever sets `CURRENT_OPERATION` for a served request
   also sets `CURRENT_REQUEST`.
3. **Section 7** gains the two tests above. The unbound form goes at the next kernel major.

## Amendments (2026-11-18, oaf-api#464)

1. **Worker-only event enqueue** (README A77). Every `<schema>.enqueue_event_job(uuid, text)` is
   executable by the module event worker, `oaf_worker`, only, never by `oaf_app`. It finds any
   tenant's event by id, so the API's login could queue a job from another tenant's event and learn
   whether an event id exists.
2. **Outbox readers** (README A76). Every `<schema>.read_outbox` is executable by `oaf_worker`. M1's
   and M2's are also executable by `oaf_admission`, and by no other login. None is executable by
   `oaf_app`.
3. **The admission cache's login** (section 1 *Database roles*): `oaf_admission`, a `LOGIN` with
   `CONNECT`, `USAGE` on `m01_identity` and `m02_tenancy` and `EXECUTE` on the two readers; not
   `BYPASSRLS`, owning nothing. `oaf-migrate bootstrap` creates it and writes its password file, on an
   existing install too (`ADDED_LOGINS`). The release compose gives `api` and `api-internal`
   `OAF_ADMISSION_PASSWORD_FILE`, mounted like `oaf_notify.password` (OpenAgenticFramework#339).
   Closes oaf-api#460.

## Phase 4 start amendments (2026-11-18, glue#81)

Written before the phase 4 kernel tasks; each ruling's wording is in [`../rulings.md`](../rulings.md)
*Phase 4 start*. No new operation, definer or table.

1. **The five workflow actions** (P4S-6, P4S-32; phase 4 plan Gap G17) are declared by M08 (M08 section 3
   *Actions declared for M1*) and evaluated here like every other `ActionSpec`: `workflow.read` (viewer,
   shareable, `run_scope = "pinned_child"`, `job_ok`), `workflow.edit`, `workflow.publish` and
   `workflow.delete` (builder; delete by the creator or an admin), `workflow.lock_takeover` (admin). They
   mirror M06's agent actions (P3S-3).
2. **`pinned_child` covers sub-workflows** (P4S-9, M08 OQ 6): a workflow run's credential may call
   `M08.get_frozen` and `M08.current_published` only for the sub-workflow and error-workflow versions in
   its `RunScope.child_refs`, which M9 fills from the frozen graph's `workflow_pins` and
   `error_workflow` at `record_run_scope`. Phase 4 Task 3b tests it under a real run credential.
3. **Approval links in phase 4** (R16, P4S-37): `issue_approval_link` becomes live in `FakeIdentity`
   (oaf-kernel#33) and is called **only by M13, inside `notify_pending_action`** (section 2 table). The
   earlier caller kinds `run`, `session` and `api_key` are removed: with them, a low-privilege member could
   mint an admin's approval link for themselves and answer as the admin. The credential is never returned
   to an outside caller. The three
   approval-link tests of section 7 are its phase 4 tests; the recipient's role is re-read at answer time
   and the lifetime is the installation's approval-link lifetime (default 24 h).
4. **A173 `oaf.current_run_thread()`** (section 2; README A173; oaf-api#481): the thread a run
   credential's recorded scope names, for M6's thread-message policies. Test
   `test_current_run_thread_answers_only_the_run_in_scope` — a run with a thread answers it; a run with
   none, a session and an API key answer NULL; only `oaf_app` may execute it.

## Amendments (2026-11-19, glue#357)

Coordinator decision on [glue#357](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/357),
option A, which unblocks oaf-kernel#210. No new definer, table or error code.

1. **An operation names its secondary reads** (section 2 `OperationReads`; *How `authorize` decides*
   step 1). An on-behalf-of run serving `publishWorkflow` has to read the agent and sub-workflow
   versions the publish pins, and one serving `createPendingAction` has to read the draft the approval
   screen renders. Each is a `<area>.read` whose `run_scope` is `pinned_child`, so until now each was
   refused: a publish pins a child, it does not have one yet. The operation that checks them names
   them, in its own module's section 3, and M1 admits exactly those while that operation is served.
2. **Only reads, only an on-behalf-of run, only the named ones.** The reads are evaluated with steps
   2–4 for the on-behalf-of user, so that user's permissions are still the ceiling and a target they
   may not see is still refused; `run_scope` is not applied to a named read; a plain run, a session, an
   API key, a job and a delegation are unchanged. An operation outside `allowed_operations` admits none
   of its reads, and an approved action is still consumed exactly once per confirmed call (R14, R26).
   **What this adds is where the read happens, not what is readable:** `getWorkflow`, `listWorkflows`,
   `getAgent` and `listAgents` are already in the assistant's tool list (M15 section 3), so every target
   a named read reaches is one the assistant could already read as that user by calling them. What was
   refused, and is now admitted, is the same read **inside** a publish or a confirmation, where
   `pinned_child` applies and the thing being pinned is not yet a child.
3. **Where they are written** (M06, M08 and M09 section 3, *Secondary reads for an on-behalf-of run*):
   `publishAgent` and `startAgentTestRun` name `agent.read`; `publishWorkflow` and
   `startWorkflowTestRun` name `workflow.read` and `agent.read`; `createPendingAction` names
   `workflow.read` and `agent.read`, for an `assistant_change` only. The **served** operation names
   them, never the internal callee it reaches (`approval_view`, `current_published`), because
   `CURRENT_OPERATION` is what M1 reads.
4. **Section 7** gains the tests above: the admitted reads, the refused ones, the user ceiling,
   the served-operation bound, the target binding and the plain run. `scripts/contracts/check_contracts.py` check 10 reads
   the three tables mechanically — every named read is a read, every operation named exists and is
   admitted to a `run (on-behalf-of)` by a table row of its own.
5. **Bound to the served operation's target** (round 1). A named read is admitted on the targets the
   declaration's `bound_to` resolves for the request being served, not on any target the on-behalf-of
   user can see: `target_pins` for publish and an assistant test run (the versions that target pins),
   `confirmed_target` for `createPendingAction` (the one draft an `assistant_change` confirms, and
   nothing for another kind), `run_workflows` and `catalogue` for the M15 workflow tools. A read on
   another target is `auth.forbidden` (`test_secondary_read_on_another_target_is_refused`). Each table
   gains a *Bound to* column, and check 10 reads it against the four values of `bound_to`.
6. **The M15 workflow tools' own reads** (widened on glue#357, measured on oaf-api#503 and
   oaf-kernel#210). An on-behalf-of run was refused its own `getWorkflow`, even on a workflow it had
   just created, and `listNodeKinds`, because `workflow.read` carries `pinned_child`. M15 section 3
   names them: `getWorkflow` bound to `run_workflows`, `listNodeKinds` bound to `catalogue`, admitted
   for on-behalf-of runs only. Nothing else is widened: `listWorkflows` and a `getWorkflow` on any other
   workflow are decided as before.

## Amendments (2026-11-19, oaf-kernel#231)

1. **A link dies once its action is answered** (section 2 *How `authorize` decides* step 1;
   `issue_approval_link`'s docstring). "Once" meant the link's own single use; oaf-api#495 built the
   stronger rule, and it is the contract's now: when an action is answered, through one recipient's link
   or any other credential, every link to it is refused, because the action is no longer waiting for an
   answer. M13 section 7's `test_notification_link_bound_to_recipient` asserts it.
2. **The mint checks the run owns the action** (oaf-kernel#231; M13 section 2). `notify_pending_action`
   admits only the `run` that owns the action, and `oaf.mint_approval_link`, which already reads M9's
   `oaf.pending_action_binding` and takes the tenant from the caller's credential, refuses a `run`
   caller whose run (`oaf.current_subject()`) is not the binding's new `run_id` (M09 amendment of this
   date) with 42501, which reaches M13 as `auth.forbidden`. `session` and `api_key` notifiers are no
   longer reached (M13 removes them from the row); the definer may keep admitting them until oaf-api
   narrows it.

## Amendments (2026-11-19, glue#360)

Coordinator decision on [glue#360](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/360),
taking the proposal on oaf-kernel#230, written as ruling P4S-39. No new operation, definer, table or
error code.

1. **`pinned_child` admits a quick-agent run's own workflow version** (P4S-39; section 2
   `RunScope.version_ref`; amends *Phase 4 start amendments* point 2). A `quick_agent` run — the child
   run of an M08 `agent.quick` node — has no definition of its own: M9 starts it with
   `DefinitionRef(kind="quick_agent", id=<workflow id>, version=<workflow version>, node_id=<node>)` and
   it reads its prompt, model, settings and pinned engine version from the parent workflow's frozen
   graph. So `record_run_scope` writes that parent workflow version as the run's `version_ref`, and the
   `pinned_child` scope of `workflow.read` admits `M08.get_frozen` of **exactly that version** (for a
   test run's quick-agent child, `M08.get_test_snapshot` of exactly that snapshot). That version is the
   run's whole scope: a quick-agent run does not inherit its parent workflow run's `child_refs`, so its
   `child_refs` are empty and the parent version's sub-workflow and error-workflow pins are refused to
   it. Nothing else is widened: a workflow run's `child_refs` are still its own version's
   `workflow_pins` and error workflow, and a plain agent run is unchanged.
2. **Any other version is refused as an unknown one** (M08 section 2, beside its callers table).
   `get_frozen` of another version of the same workflow, of another workflow's version, of a
   sub-workflow or error-workflow version the parent pins, or of a version that does not exist all answer `workflow.version_not_found` with the same body, so the refusal tells
   the caller nothing about which versions exist. M08 section 7 names the tests: `test_quick_agent_run_reads_its_own_version_and_pinned_engine`,
   `test_quick_agent_run_refused_other_versions` and `test_publish_reuses_the_tested_quick_agent_engine`.

## Amendments (2026-11-19, glue#367)

Taking the proposal on [glue#367](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/367),
which unblocks the assistant's expression tools (oaf-api#525). No new definer, table, binding value or
error code.

1. **The expression tools name their reads** (M15 section 3, *Secondary reads for an on-behalf-of
   run*). `previewExpression` and `checkExpression` check `workflow.read`, which carries `pinned_child`,
   so the assistant's run was refused both, measured on oaf-api `p2/525-named-reads` as
   `auth.forbidden` for a `checkExpression` with only a `scope_shape`. Each is now a row bound to
   `run_workflows`, as `getWorkflow` is: the assistant checks expressions against the workflow it built
   or was asked to change, and against a run or pinned sample of no other workflow.
2. **What `run_workflows` resolves for them** (section 2 `OperationReads.bound_to`). The target is the
   source's workflow: the workflow of the run named, or the one a pinned sample belongs to. A read
   with **no target** is admitted **only for a source-free `checkExpression`** — a check against a
   `scope_shape` the request supplies, or with no source — which reads no tenant row, as `catalogue`
   admits `listNodeKinds`. **For `getWorkflow`, `previewExpression`, a `checkExpression` that names a
   source, or any other `run_workflows` read, a missing or unresolved target is refused
   (`auth.forbidden`), never admitted** (round 1: the first draft let any targetless read under this
   binding through). M1 keys the exception on `CURRENT_OPERATION = checkExpression` with no target; M8
   never re-asks a source it could not resolve as a targetless check. `target_pins` and
   `confirmed_target` resolve target sets and a read with no target is outside them. One row per
   operation is kept, so `checkExpression` carries one binding for both of its forms rather than a
   second declaration shape.
3. **The run read is M9's to admit** (M09 *Amendments (2026-11-19, glue#367)*). A preview by run then
   reads the run's items through `M09.get_step_items` under the same credential. That is an internal
   call with its own credential kinds, not an `authorize` check `OperationReads` could widen, so M9
   adds `run (on-behalf-of)` to it **only while `previewExpression` is served and only for a run whose
   workflow is in the `run_workflows` binding** (round 1); M9 asks `authorize` for the bound
   `workflow.read` on the run's workflow itself rather than trusting M8's earlier check, so its
   admission adds no target the binding refused.
4. **Section 7** gains `test_assistant_expression_reads_admitted_only_on_a_run_workflow_source`,
   `test_assistant_check_expression_against_a_supplied_shape_reads_no_row`, and (round 1)
   `test_assistant_run_workflows_read_with_missing_target_refused` and
   `test_assistant_expression_read_with_unresolved_source_refused`.

## Amendments (2026-11-20, glue#372)

An alert whose channel is a workflow is started by M13 under a `job` bound to that alert rule (M09 and
M08 amendments of this date, P4S-40). M1's part:

1. **The binding kind `alert_rule`.** `bound_source_kind = "alert_rule"`, `bound_source_id` = the rule
   id, `bound_scope = {alert_rule_id, workflow_id}`, read through `oaf.current_job_binding()` (A162) like
   every other binding, and denied when unreadable or revoked, never falling back to plain-`job` reach.
   How the credential is minted (a delivery job per matched workflow-channel rule, minted bound by
   `oaf.dequeue_job()` as a firing's is in *Amendments (2026-11-17, oaf-api#420)* item 4) is built in
   oaf-api with M13's delivery; until it lands no credential carries the kind and every alert start is
   refused.
2. **Reach** (section 2 *How `authorize` decides* step 1): `workflow.run` on the one workflow, and of
   `workflow.read` only `current_published` of it and `get_frozen` of the version that answers.
3. **`record_run_scope` admits it** (section 2 operations table) for a run whose `version_ref` is the
   version `M08.current_published` answers now for the binding's workflow, with no `trigger_id`; anything else is `auth.forbidden`. M9 records
   every start's scope under the caller's credential, so without this the start could not complete.
4. **Section 7:** `test_bound_job_credential_reaches_only_its_scope` also covers `alert_rule`: its job
   starts its workflow and reaches no other workflow, no other `workflow.read` operation and no other
   `job_ok` action.

## Amendments (2026-11-28, OpenAgenticFramework#628)

1. **A175 `oaf.current_run_on_behalf_of()`** (section 2; README A175; built in oaf-api#641 for
   OpenAgenticFramework#627): the user a run credential's recorded scope acts for, in the shape of A173.
   oaf-triggers named a forwarded assistant run as the actor of its audit entries while this module
   names the user it acts for, so M13 refused them `audit.context_mismatch` and the run was recorded as
   a trigger's creator. Test `test_current_run_on_behalf_of_names_the_user_a_run_acts_for` — a run with an
   on-behalf-of user answers that user, the same one M01's resolved actor names; a plain run and a
   session answer NULL; only `oaf_app` may execute it.

## Amendments (2026-12-09, oaf-api#61)

1. **Invited people verify with a code when email delivery is off** (section 3; open question 9). The
   product owner ruled that an invited person verifies by an email or a code. With delivery off,
   `createInvitation` returns a one-time `code` beside `link`; the admin passes it on, ideally by another
   channel, and the person types it at their first sign-in. `confirmInvitationCode` checks the password
   against the pending sign-up, then the code, then verifies and accepts as `confirmEmailVerification`
   does. Section 2 gains `invitations.code_hash`, `invitations.code_guesses` and the definer
   `oaf.take_invitation_code_guess`, executable by oaf-auth only (migration 0049). Tests in
   `tests/m01/test_invitation_code.py`.

## Amendments (2026-12-09, change and reset password)

1. **A signed-in user can change their password** (section 3, *The signed-in user*). Before this, a
   password changed only through an emailed reset, so an install without email had no way at all.
   `changePassword` takes the current password, the new one and, for a user with two-factor, a
   current code, the same check `removeTwoFactor` makes. It is served by `oaf-auth` because
   `users.password_hash` is `oaf_auth`'s to write; no grant changes. The other sign-ins of the user
   are signed out and the one making the change stays: it has just proven the password, and signing it
   out too would only send the person back to the sign-in screen. New reason code
   `auth.current_password_invalid` (400, not 401: the caller is signed in, and a 401 reads to a client
   as a dead session). Tests in `tests/m01/test_change_password.py`.
2. **Admin reset without email is `createPasswordResetLink`, unchanged.** A workspace `admin` or
   `owner` resets a member ranked strictly below them; the installation operator does not reset other
   people's passwords (their own recovery is `oaf-admin setup-link`), because the operator is not a
   workspace role and M01 gives the operator no reach into a workspace's members. With delivery off
   the admin is handed the one-time link to pass on, as `createInvitation` hands its link; the link is
   the whole proof (256 bits, 24 hours, single use), so no typed code is added beside it, unlike the
   invitation, whose code also proves the address. The member opens it and sets a new password with
   `confirmPasswordReset`; two-factor is kept, and the existing refusals (two-factor enrolled, another
   workspace, the operator) stand. The UI now routes the `/auth/reset-password` and
   `/auth/verify-email` paths this contract writes into links.

## Amendments (2026-12-09, create and join workspaces)

1. **A signed-in person can create a workspace** (section 3, *The signed-in user*: `createMyWorkspace`).
   Before this a workspace came only from sign-up or setup, so someone already signed in could join
   workspaces by invitation and never start one. The creator is the owner; the UI switches to it.
   Served by M2's `create_my_workspace` (M02 amendments of the same date).
2. **The operator decides who may** (section 1 `installation_auth_settings.workspace_creation`;
   section 3 `getWorkspaceCreation` / `updateWorkspaceCreation`; section 2 `oaf.write_workspace_creation`
   and `oaf.may_create_workspace`). It follows the sign-up policy's pattern: one column, an
   operator-only writer definer, an operator route with a recent second factor. The default is
   `anyone`, because every person who can sign in to an installation was let in by its sign-up policy
   or by an invitation, and a workspace of one's own touches nobody else's data. `operator` keeps it
   to the operator for installations that hand out workspaces themselves. `getCurrentUser` carries
   `may_create_workspace` so the action is offered only when it would be accepted. Migration
   `m01_identity/0050_workspace_creation`.
3. **Invited sign-up: confirmed unchanged** (section 3, *Invited sign-up*). It already joins the
   inviting workspace and creates no personal workspace. That stays: sharing a workspace means the
   person lands in it, not in an empty one of their own. Someone who wants their own workspace later
   creates it. The UI now says so on the invited sign-up form, and a signed-in person following an
   invite link is asked to **join** rather than being joined on arrival.

## Amendments (2026-12-09, operator directory)

1. **`listUserDirectory`** (section 3): every account on the installation, for the operator, read
   only, with search by name or email. Its definer is `oaf.operator_user_directory(uuid, int, text,
   uuid[])` (parameters `p_after`, `p_limit` 1–201, `p_search`, `p_ids`), executable by `oaf_app`
   and owned by `oaf_operator_check`, the owner of A46. It refuses with 42501 unless A46 says the
   presented credential is the operator's live, non-restore session, so a caller that skips the
   route still reads nothing; the route asks `require_operator` first, which also demands the recent
   second factor.
2. **Why no wall is crossed.** `users`, `two_factor`, `refresh_tokens` and `oaf.memberships` are
   global or authority tables with no row-level security, so the owner stays `NOBYPASSRLS`. It gains
   column grants only: `users` (`id`, `name`, `email`, `email_verified_at`, `created_at`,
   `disabled_at`), `two_factor` (`user_id`, `enrolled_at`), `refresh_tokens` (`user_id`,
   `auth_time`) and `oaf.memberships` (`user_id`, `tenant_id`, `role`). Never `password_hash`, a
   sealed seed or a token hash.
3. **What a row says.** `state` is `disabled` when `disabled_at` is set, `unverified` while the email
   is not verified, else `active`. `last_sign_in_at` is the newest `auth_time` a refresh token still
   records, or null; it is "if recorded", not a sign-in log. The workspace names are M2's: the route
   asks M02's `operator_workspace_directory` by id (M02 *Amendments (2026-12-09, operator
   directory)*), and a membership whose workspace is no longer listed answers `workspace_name: null`.
   README definer list A179. No write action (disable, remove, reset) is part of this change.

## Amendments (2026-12-09, invitation delivery)

1. **`invitations.email_id`** (section 1): the `M13.SendResult.email_id` of the invitation's mail,
   written after the send returns, NULL when nothing was queued (email delivery off). Nullable, and
   no other column changes.
2. **`listInvitations` says when the mail never left** (section 3): a pending invitation whose mail
   failed for good carries `delivery_error`, the reason word `M13.undelivered_emails` answers. The
   admin can then revoke it and invite again, or turn email off and share the link and code.

## Amendments (2026-12-14, the operator copies an invite)

1. **The installation operator always gets the link and the code** (section 3; OpenAgenticFramework#150).
   With email delivery on, `createInvitation` still mails the invitation, and answers `link` and
   `code` when A46 says the presented credential is the operator's live session. The link is the one
   that was mailed. Any other admin gets neither, because the code verifies an address without its
   mailbox. The answer gains `sent`, so the screen can say whether the mail went; it is null in
   `listInvitations`, which still carries no link and no code.
2. **`confirmInvitationCode` depends on the invitation, not on email delivery.** A code works while its
   invitation has one, so a code handed out before email was turned on keeps working. An invitation
   without a code gets the same refusal as a wrong code, and the five tries are unchanged.
3. **A link cannot be shown again**, since only its hash is stored. For somebody already waiting, the
   screen makes a new invitation and then revokes the old one.

## Phase 5 start amendments (2027-01-01, glue#57)

Written by [glue#57](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/57), which
writes M12's phase 5 sections. README entries C109 and C110, and list A entries A186, A187 and
A190. No new error code and no change to an operation's signature; the database changes are three
rows in section 2's `oaf` table for M12's delivery definers, and two signatures there that gained an
argument, A18 and A92.

That sentence read "no definer, no change to any table or operation signature" until the review
rounds of this issue made it untrue: the first draft of M12's delivery path needed nothing of M1's,
and the versions that could actually be implemented needed a minting definer, a finishing definer, a
dequeue definer, and an event job that carries the emitter and type its consumer may not go and
read. An amendment note that describes the first draft is worse than none, because it is the thing a
later reader checks instead of the diff.

1. **`issue_oauth_client_session` is not a new kind of credential** (section 2). It issues an
   ordinary `session`: this module's lifetime, refresh and revocation, dying when the user's access
   does. The workspace comes from the `ctx` M12 built out of the authorization code's row, never from
   the OAuth client, so the client cannot name a workspace at any point in the flow. `client_id` is
   recorded on the credential so a user can revoke one client without the others, and it grants
   nothing on its own.

   **There is no client-credentials grant and none is added.** Every session this issues is a
   person's. A machine that wants to act on its own behalf uses an API key, which an admin creates
   and can see in the list, rather than a token that is nobody's and appears in no list.

2. **A narrow key scope narrows every door** (section 8, phase 5 row). The MCP server is not a second
   permission system: `call_tool` runs the mapped public operation through the same service call the
   REST route makes, so `authorize` decides and the scope narrows the role there, once. `list_tools`
   asks the same question rather than keeping a list of who may see what, which is why a tool the
   caller may not call is neither listed nor callable. **Amended 2027-01-01 (oaf-kernel#17): read
   "may not call" as the operation, not the target.** `permitted_actions` answers about actions, so
   a tool whose operation this credential can never invoke is neither listed nor callable, as
   stated; a tool it can invoke is listed even when every target for it has been deleted or
   unshared, and those calls are refused on the target exactly as the REST route refuses them. The
   sentence was written before `permitted_actions` had a shape and read as a promise about targets,
   which no listing can keep without re-reading every module's rows on every request.

## Amendments (2027-01-01, oaf-kernel#17)

The phase 5 row and `authorize` step 2 already said a key's scope narrows its role and that the
narrowing happens in `authorize`. Neither said what a scope **is**, so `oaf-kernel` could not
declare the type: a kernel type no contract specifies is a published shape invented in the wrong
repository. These are the shapes. They were settled during the phase 5 design and are
written down here rather than decided here; this document is where they become readable by the
repositories that implement them. Two of them are exceptions and are labelled as such in place:
the acceptance of an above-role scope, and the withdrawal of the untargeted-action rule, are
**decisions taken here**, with their reasons, because the design did not reach them. Everything else
is transcription. Where something remains genuinely open it is named as open at the end rather than
given a value nobody chose.

1. **`ApiKeyScope` is actions plus optional targets** (section 2), checked after the role and
   before sharing. A target matches the target's own `ref` or any of its `parents`, which is what
   makes "run workflow X only" expressible: a run of workflow X is not workflow X, and a plain
   action-set intersection could not admit it. `targets: None` means "every target the role
   already allows"; an **empty set** admits nothing and is refused at creation.

2. **`auth.scope_invalid`, 400** — `scope` names an action no module declares, or a target of an
   unknown **kind**. Not a well-formed id of a real kind that happens to name nothing: M1 holds no
   other module's data (step 4 of *How `authorize` decides*), so it cannot tell a live `wf_…` from a
   deleted one without asking every module on every key creation. Such a scope is accepted and the
   calls it admits are refused on the target, as they would be for any other caller. The message is
   therefore true of every refusal this code is raised for, and silent about a case it does not
   judge. An
   **empty** `actions` or `targets` set is `request.validation` instead: such a scope admits
   nothing and is refused, but every name in it may be real, and a code whose message denies a
   name's existence is the wrong answer for a scope that named nothing at all. A `rate_limit`
   outside **1–1,200** is `request.validation` for the plainer reason that it is a number out of
   range.

   Where a scope earns both codes — `{actions: {"nope.x"}, targets: []}` names an action nothing
   declares *and* is empty — **`request.validation` wins**, because the request is malformed before
   its contents are worth judging. An id that is well formed for a real kind but names nothing is
   accepted, as above; an id that is **malformed** for its kind is `request.bad_id`, the code this
   document already gives for a malformed id anywhere else.

3. **`Directory.permitted_actions(ctx) -> frozenset[str]`** — role ∩ scope, with the kind rules
   **and a suspended tenant** applied, and targets and shares ignored. It exists so MCP's
   `list_tools` keeps no list of who may see what. The line between what it applies and what it
   ignores is whose data the answer needs: suspension restricts by action and M1 holds that state,
   so it is applied; targets and shares would mean re-reading every other module's rows on every
   listing, and M1 holds none of that data. It is **not** an authorization decision and the
   docstring says so: an action in the set may still be refused by `authorize` on the target or the
   shares.

   **M12 asks it on `call_tool` as well as `list_tools`**, as the gate that makes an unlisted tool
   and an unknown one give one code: without it a `viewer` naming the real tool for `run.start`
   would get `auth.forbidden` from `authorize` and learn the tool exists, where M12 promises
   `mcp.tool_not_found`. Used that way it only ever **refuses** — a tool in the set still goes
   through `authorize` for the real decision — so it is a visibility gate in front of the
   authorization check, never a substitute for it.

4. **`issue_oauth_client_session` returns `OAuthClientTokens`, not `SecretStr`.** This is a
   **signature change**, not an addition: the operation is declared in `oaf-kernel` today with the
   old return type and the fake raises `NotImplementedError("phase 5")`. An OAuth client is given
   an access token and a refresh token and a single secret can carry neither the second value nor
   an expiry.

5. **`refresh_oauth_client_session` and `revoke_oauth_client_session` take no `TenantContext`.**
   The token is the authority. They are the only two operations in this module that take no
   context, and it is deliberate: a client refreshing at 3am holds a token and no session.
   Revocation takes the whole refresh chain rather than one value, and answers normally for an
   unknown token, because RFC 7009 requires 200 and a 404 would tell an unauthenticated caller
   which tokens exist.

**What the ticket asked for and this does not add.** `oaf-kernel#17` lists eight error messages;
**seven already existed** in both `messages/en.json` and `messages/es.json` since `d5ae753`, the
initial public source. Only `auth.scope_invalid` was missing, here and in those files.

Before this change the two sides held **the same codes**, and that is the fact worth recording
rather than any total. This document's error table, **together with the codes it names as raised
as-is** (`auth.unauthenticated` and `auth.forbidden`, which have no row because their text is the
kernel's), is exactly the set of `auth.*` keys in `messages/en.json`, and `es.json` holds exactly
the same keys as `en.json`. Compared as sets, both differences are empty, in both directions.

**No count is given here on purpose.** Three successive drafts of this paragraph stated a total and
each was wrong, because the table's rows and the message file's keys are not the same population:
two codes live in a sentence rather than a row. A correct total *is* available — the rows plus those
two equals the message keys, which is what the set equality above says — but every draft that
reached for one reported the rows alone, and a reader checking the number against the table would
agree with it while the claim it was attached to was about something else. What follows
from it: a code added to one side without the other breaks a set equality that currently holds, and
is the thing to avoid.

**This change breaks it, deliberately and briefly.** `auth.scope_invalid` is added to the table
above and the message files live in `oaf-kernel`, which this repository cannot change in the same
commit. Until `oaf-kernel` adds the key to `en.json` and `es.json` — part of the same issue as this
amendment — the contract names one code the message files do not carry, and a reader comparing the
two sets will find exactly that one difference. It is named here so that difference reads as a
known, closing gap rather than as the drift this paragraph warns about.

**A scope may name an action above the key's own role, and creation succeeds. This is a decision,
not a deduction.** A first draft of this amendment left it open and a second presented it as a
consequence of the runtime intersection; neither was right. Creation-time validation and runtime
intersection are independent — an implementation could refuse such a scope at creation and still
honour every authorization rule above — so this is a rule being chosen here, and the reason is that
the role is **re-read on every call**: refusing at creation would make `createApiKey` depend on the
role at one instant, and a scope would have to be rewritten every time a role moved.

**Why this does not contradict refusing a scope that admits nothing.** An empty `actions` or
`targets` set admits nothing **under every role there is**, now and after any promotion; it cannot
become useful. A scope naming an action above the role admits nothing **today** and starts working
the moment an admin raises that role, which is a normal thing for an admin to do and the reason
`createApiKey` takes a role at all. The two are refused or accepted on that difference, not on
whether the key can currently do anything.

**The consequence to be aware of:** raising a key's role with `updateApiKey` turns on every
above-role action its scope already named, at once, and the admin raising it may not be the one who
wrote the scope. A key created as `viewer` with `workflow.delete` in its scope gains deletion the
moment someone makes it an `editor` to allow runs. That is the accepted cost of reading the role at
call time rather than at creation, and it is not hidden: the scope is stored and readable on the
`ApiKey`, and `updateApiKey` takes `{name?, role?}` only, so the scope cannot be quietly rewritten
in the same request.

Left open deliberately, because nothing in the estate turns on it yet: whether `updateApiKey` should
**say** which scope actions a role change would newly permit. That is a question about what the
response carries, not about what `authorize` decides.
