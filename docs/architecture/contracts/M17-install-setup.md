# M17 — Install & setup

## Header

| | |
|---|---|
| **Module** | M17 Install & setup: first run, first admin, install checks, upgrade, backup, restore, operator recovery (`area:setup`) |
| **Status** | Full (phase 0, 2026-10-29) |
| **Repository** | `oaf-api` (setup service, operator commands, `m17_setup` schema); `oaf-ui` (the setup screens, on M16's components); `OpenAgenticFramework` glue repository (generated `compose.yaml`, the Helm chart, the `probes/` script, the restore drill in the release gate) — design 8.5, ADRs 0012, 0021 |
| **Owning phase** | 1 (first-run steps 1–5, backup, restore, restore drill, first pre-upgrade check); 2 (step 6, runner check) |
| **Design sections** | 6.15; 6 (*UI and backend deployed separately*: setup records the UI's address); 6.1 (first admin, operator two-factor, operator recovery command); 6.3 (master key on install, backup warning); 8.1 row M17 and *owners* ("Pre-upgrade check, backup, restore and the restore drill: M17"); 9 (phase 1 and 2 rows) |
| **ADRs implemented** | 0010 (points 4, 7, 7a, 8, 9: bootstrap, `oaf_maint`, dry run, upgrade, rollback); 0016 (point 7 and 10, the setup side of the master-key backup); 0006 A4 (first installation key with the first master key) and *What this does not settle* (the installation-secret write path is specified with M17); 0009 (M17's consequence: record the UI origin, warn on cross-site or plain HTTP); 0020 (service tokens at first boot); 0012 (Helm chart, probes); 0021 (compose generated from `release.yaml`; the restore drill and upgrade test in the release gate) |
| **Database schema** | `m17_setup` |
| **Rulings that bind this module** | R5, R17 — the 2 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on** (operations M17 calls on other modules):

- `M01.create_first_admin` — create the first user (email + password), make them installation operator and owner of the first tenant (6.1); refused with `auth.setup_already_done` once **any** user exists, not only an operator (ruled 2026-10-31). It takes the browser's verifier hash and returns a one-time handoff code (ADR 0009 point 4), so the refresh cookie is set only by `POST /v1/auth/login/complete`. Its rows (and `reset_operator_access`'s) are written by M01's `oaf.create_first_admin_rows` and `oaf.reset_operator_rows` under the setup token hash M17 passes, and M17 may pass `workspace_name` (M01 section 2, A131, A132; ruled 2026-11-03 (run-ahead), oaf-api#16). `createFirstAdmin` runs A131 and `m02_tenancy.create_personal_tenant(name, language, user, setup token)` in **one transaction**; a failure rolls back both, so a retry is possible (ruled 2026-11-03 (run-ahead), review round 1).
- `M01.require_operator` (with `recent_second_factor=True`) — every operator-only operation of this contract (M1 routes operator checks through `require_operator`, not `authorize`); step 2 is complete when it passes for the operator's session, i.e. TOTP enrollment is done: `confirmTwoFactorEnrollment` records the factor's time on the family, so it passes at once (M01 *Operator two-factor*). Until then the first admin's session is admitted only to enrolment and `getSetupStatus` (M01's first-admin exception). Enrollment itself is M1's public API (`startTwoFactorEnrollment`, `confirmTwoFactorEnrollment`).
- `M01.reset_operator_access` — `recoverOperatorAccess`: new password, sessions revoked, two-factor re-enrolment forced, a login handoff code returned (6.1 operator recovery; fix round 1).
- `M01.register_service_identity` — register a service token's hash in `oaf.service_identities` (ADR 0020 point 3) at first boot.
- `M03.create_initial_master_key` — generate the master key and the first installation key together (ADR 0016 point 7; ADR 0006 A4); refused if a master key exists. **Called by `createFirstAdmin` in step 2, with the setup token hash, before the admin rows are written** (amended 2026-11-05, oaf-api#242): step 2's two-factor enrolment seals the TOTP seed with `M03.seal_installation_value`, which needs the installation key, and step 3 needs a recent second factor, so creating the key in step 3 left step 2 impossible to finish. A failure to create the key fails `createFirstAdmin` and writes nothing.
- `M03.vault_health` — whether the active key's sealed backup is confirmed (`backup_confirmed`; step 3 done; health warning otherwise).
- `M03.sealed_backups_for_backup_command` — the sealed backups of every master key still within retention, **never** a retired key past R, for the backup command (ADR 0016 point 7).
- `M03.restore_from_backup` — restore: import a sealed file with its passphrase (ADR 0016 point 7).
- `M03.store_installation_secret` — the write path for installation secrets entered at setup or in operator settings (ADR 0006 *What this does not settle*).
- `M04.createProvider` — step 4, called by the setup screen through the public API.
- `M01.configureSignInProvider`, `M01.testSignInProvider` — step 5, Google and Microsoft sign-in, through the public API.
- `M10.runner_check` — step 6 (phase 2): start a test box and report that isolation works or exactly what is missing.
- `M18.backup_objects`, `M18.restore_objects`, `M18.purge_grace` — phase 2: object backups with the backup command, and the grace the backup window must stay under (ADR 0006 rule 9).
- `M06.check_upgrade_compatibility` (phase 3), `M08.check_upgrade_compatibility` (phase 4), `M14.check_upgrade_compatibility` (phase 5) — every published agent, workflow and installation checked against the new version (6.15).
- `M13.record_installation_audit` — operator changes, setup steps and maintenance commands go to the installation-scope audit stream (ruling R5).

**Called by:** M12 (`get_public_origins`, for CORS and the auth-origin check); M1 (`get_public_origins`,
for the refresh cookie's `SameSite` and `Secure` and the provider-callback redirect, ADR 0009 points 3,
5, 11 — M17 is the one owner of the recorded origins); M13 (`get_install_checks`, for platform health).

---

## 1. Owns

Schema **`m17_setup`**. These are **installation tables**: no `tenant_id`, outside tenant RLS, and no
tenant role (`oaf_app`, `oaf_worker`, `oaf_auth`) has a privilege on them. They are read and written
only through definer functions specified here (see section 2c and Open questions), pinned by ADR 0014's
guard.

| Table | Holds |
|---|---|
| `setup_state` | singleton: `setup_token_hash` (sha256 of the one-time setup link's token; null once used), `token_created_at`, `token_expires_at` (= created + **24 hours**, fix round 1; `oaf-admin setup-link` prints a fresh one), `token_purpose` (`first_run` before `finishSetup`, `recovery` after), `steps` (each of 1–7: `pending`, `done`, `skipped`, with time), `completed_at` |
| `install_settings` | singleton: `api_public_origin`, `ui_origins` (list), recorded at setup and editable by the operator (6; ADR 0009 points 3, 5, 11) |
| `maintenance_records` | one row per operator command run: `id` (`mnt_…`), `kind` (`backup`, `restore`, `upgrade_check`, `upgrade`, `rollback`, `restore_drill`), `from_version`, `to_version`, `started_at`, `finished_at`, `result`, `report` (the pre-check's list of what would change or break, migration durations, the offline SQL reference, the backup window) — written by the commands as `oaf_maint` |

Outside the database (M17 writes them at first boot; ADR 0010 point 7, ADR 0020 point 3):

- the **install's secrets volume**: one database login per service, each readable only by the service
  that uses it; **no** superuser password and **no** `oaf_maint` credential;
- **one service-token file per service** (compose `secrets:` granted to that one service; one
  Kubernetes Secret per service on the cluster).

M17 stores **no secret value** in its tables: the setup token and service tokens are kept as hashes.
The master key is M3's (its own volume, ADR 0016 point 10).

## 2. Internal interface

### 2a. `Setup` (in `oaf-api`, `/internal/m17/v1/…`)

```python
class Setup(Protocol):
    async def get_public_origins(self) -> PublicOrigins:
        """The API's public origin and the recorded UI origins; no tenant, no credential."""
    async def get_install_checks(self) -> list[InstallCheck]:
        """Standing warnings for platform health: setup unfinished, not on HTTPS, cross-site layout, last backup result."""

class PublicOrigins(BaseModel):
    api_public_origin: str                # e.g. "https://api.example.com"
    ui_origins: list[str]                 # exact origins, never "*"
    warnings: list[Literal["cross_site", "not_https"]]

class InstallCheck(BaseModel):
    code: Literal["setup_unfinished", "not_https", "cross_site", "last_backup_failed"]
    message_key: str                      # catalogue key for the UI, e.g. "install_check.not_https"
```

An empty `list[InstallCheck]` means no standing warning.

| Operation | Callers | Credential kinds | Mutating |
|---|---|---|---|
| `get_public_origins` | `oaf-api` (M12, in-process), `oaf-auth` (M1's cookie endpoints; M17's code as a library there) | none (no-tenant operation, ADR 0020 point 4); reads through `oaf.read_public_origins()` | no |
| `get_install_checks` | `oaf-api` (M13, in-process) | none; reads through `oaf.read_install_checks()` | no |

### 2b. Operator commands (run on the server; not reachable over the API)

The operator command's name is fixed in phase 1; `oaf-admin` is a placeholder here. Every command
that touches the database as a whole takes the **`oaf_maint` credential from the operator at run time**
(prompt, or an environment variable of that one command), never from the secrets volume (ADR 0010
point 7a). A scheduled backup keeps it in the operator's own scheduler.

| Command | Does | Backed by |
|---|---|---|
| `oaf-admin first-boot` | Runs `oaf-migrate bootstrap` with the Postgres superuser once (roles, generated passwords to the secrets volume, superuser credential then discarded), generates one service token per service and registers each hash (`M01.register_service_identity`), creates the setup token and **prints the one-time setup link** to the log. The log is the chosen channel (decided 2026-12-25): the link works once, for 24 hours, and the install guide tells the operator to remove the container after setup, as for the `oaf_maint` password (ADR 0010 point 7). Does nothing if bootstrap has already run. | 6.15 step 1; ADR 0010 point 7; ADR 0020 point 3 |
| `oaf-admin setup-link` | **Operator recovery**: prints a new one-time setup link (expires in 24 hours), replacing any unused one. Before setup is finished it continues first run; after, its holder can only call `recoverOperatorAccess`, which resets the operator's password and forces two-factor re-enrolment. | 6.1 ("Lost operator access is recovered by a command run on the server, which prints a new one-time setup link") |
| `oaf-admin backup` | Backs up Postgres **first**, then object storage (phase 2, `M18.backup_objects`), together with the sealed master-key backups (`M03.sealed_backups_for_backup_command`). Records its window in `maintenance_records` and **fails loudly if the window exceeds M18's purge grace**. | 6.15 *backup*; ADR 0006 rule 9; ADR 0016 point 7 |
| `oaf-admin restore` | The matching restore onto a fresh install: Postgres, objects, then the master key from its sealed backup with the passphrase (`M03.restore_from_backup`), objects with `M18.restore_objects`; reapplies the database-level state a dump does not carry; runs the guard. | 6.15 *restores are tested*; ADR 0010 point 7a |
| `oaf-admin upgrade-check --to <version>` | The **pre-upgrade check**: verifies free space on the database volume (database size plus a margin) and refuses if short; takes the automatic pre-upgrade backup; restores it into `oaf_dryrun_<timestamp>` and reapplies database-level state; runs the new release's `oaf-migrate` there for real; runs the guard and `test_module_edges`; records durations, failures and Alembic's offline SQL; checks every published agent, workflow and installation for compatibility (phase 3+); **always drops the scratch database** (success, failure, interruption). | 6.15; ADR 0010 point 8 |
| `oaf-admin upgrade --to <version>` | On one machine: stop → backup → migrate (the migrate step runs on start) → start the new image tag. Nothing updates itself without the operator choosing to. | 6.15; ADR 0010 points 4, 9 |
| `oaf-admin rollback` | One action: stop services; restore the pre-upgrade backup into `oaf_restore_<timestamp>`; reapply `CONNECT` grants, `PUBLIC` revocations, `ALTER DATABASE … SET` and `ALTER ROLE … IN DATABASE … SET`; run the guard; swap database names; start the previous image. The replaced database is kept until the operator drops it. No down-migrations. | 6.15; ADR 0010 point 7a |
| `oaf-admin restore-drill` | CI, every release: back up an install with data in every module, restore onto a fresh install, check that every row, file and secret is there and every published workflow runs. Run by ADR 0021's release gate. | 6.15; ADR 0021 point 5 |

Every migrate step drops any leftover `oaf_dryrun_*` database it finds (ADR 0010 point 8).

### 2c. Definer functions M17 specifies (amendment proposal for ADR 0014's allowlist)

Setup runs before any credential exists, and the installation tables are outside RLS and grant no
privilege to any tenant role, so **every read and every write** goes through a narrow definer (keyed by
full signature, pinned by the guard, `EXECUTE` revoked from `PUBLIC`):

| Definer | Executable by | Does |
|---|---|---|
| `oaf.consume_setup_token(token_hash text, purpose text) → boolean` | `oaf_app`, and `oaf_setup_writer` (M01 A132 consumes the `recovery` token itself; ruled 2026-11-03 (security check)) | true once for the current, unexpired hash of that purpose, then clears it |
| `oaf.check_setup_token(token_hash text) → boolean` | `oaf_app` | true while the hash matches, is unused and unexpired; ignores purpose. The overload `oaf.check_setup_token(token_hash text, purpose text)` (M01 A135) also checks the purpose (ruled 2026-11-03 (run-ahead), review round 1) |
| `oaf.record_setup_step(token_hash text, step int, state text)` | `oaf_app` | steps 1–2 under the setup token; later steps under an operator session (`oaf.current_credential_is_operator()`). Refuses to record step 6 (`setup.step_incomplete`): only `oaf.record_runner_check` writes it. Step 7, the finish, needs steps 1–6 (amended 2026-11-16, oaf-api#384) |
| `oaf.record_runner_check(ok boolean, started_at timestamptz) → jsonb` | `oaf_app` | step 6's only writer, under an operator session only (42501 otherwise); called by `runRunnerCheck` with each check's outcome (false for a failing report or a check that could not be made) and the time the check started. Under the setup row's lock: `setup.already_completed` after the finish (nothing changes), `setup.step_out_of_order` while any of steps 1–5 is pending, a result whose check started no later than the recorded one is ignored (the later-started check decides), else step 6 is set `done` or back to `pending`; returns the setup status (added 2026-11-16, oaf-api#384) |
| `oaf.write_install_settings(api_public_origin text, ui_origins text[], token_hash text)` | `oaf_app` | an operator session, **or** a valid setup token (null otherwise) for `createFirstAdmin`'s `ui_origin` (fix round 1) |
| `oaf.read_public_origins() → (text, text[])` | `oaf_app`, `oaf_auth` | the recorded origins; no tenant, no secret (fix round 1) |
| `oaf.read_setup_status() → jsonb` | `oaf_app` | whether setup is open and each step's state; nothing else (fix round 1) |
| `oaf.read_install_checks() → jsonb` | `oaf_app` | the standing warnings for platform health (fix round 1) |
| `oaf.list_maintenance_records(kind text, lim int, cursor text)`, `oaf.get_maintenance_record(id uuid)` | `oaf_app` | refused unless `oaf.current_credential_is_operator()` (fix round 1) |

`maintenance_records` rows are written by the commands as `oaf_maint` (no definer needed). The set and
grants go to ADR 0014's allowlist in the Task 12 consolidation (README A).

## 3. Public API

**First run** (6.15). The setup screens (M17's screens in `oaf-ui`) call these and the other modules'
public operations named in *Depends on*. Steps 1–2 present the setup token as
`Authorization: Setup <token>` (it is not a platform credential and is accepted only here); from step 3
on, the operator's own `session`.

| Method and path | `operationId` | Request | Response | Errors | Credential |
|---|---|---|---|---|---|
| `GET /v1/setup` | `getSetupStatus` | — | `SetupStatus` {`open`, `steps`: [{`step`, `state`}], `origins`} | — | none (reveals only whether setup is open and its step states) |
| `POST /v1/setup/admin` | `createFirstAdmin` | `email`, `password`, `name`, `language` (`en` / `es`), `verifier_hash`, `ui_origin`, `workspace_name?` (optional, trimmed, 1..200, default the admin's name; else `request.validation`) — the same fields `M01.create_first_admin` takes (ruled 2026-11-03 (run-ahead), review round 1) | `201` {`handoff_code`} — the UI then calls M1's `POST /v1/auth/login/complete` with the code and its verifier | `setup.token_invalid`, `setup.already_completed`, `auth.setup_already_done` (a user already exists while the first-run token is still valid, e.g. a double submit), `setup.origin_invalid`, `request.validation` | setup token (purpose `first_run`) |
| `POST /v1/setup/recovery` | `recoverOperatorAccess` | `email`, `password`, `verifier_hash` | `200` {`handoff_code`} — the recovered operator signs in through `completeLogin`, then must re-enrol two-factor | `setup.token_invalid`, `auth.user_not_found`, `auth.weak_password`, `request.validation` | setup token (purpose `recovery`, printed by `oaf-admin setup-link`); consumed inside `oaf.reset_operator_rows` (A132) through `oaf.consume_setup_token(hash, 'recovery')`, not by the route; calls `M01.reset_operator_access` (fix round 1; (ruled 2026-11-03 (run-ahead), review round 1)) |
| `POST /v1/setup/steps/{step}` | `completeSetupStep` | `state`: `done` or `skipped` (skippable: step 5 only) | `SetupStatus` | `setup.step_out_of_order`, `setup.step_not_skippable`, `setup.step_incomplete` | `session` (operator) |
| `POST /v1/setup/master-key` | `createMasterKey` | — | `MasterKeyStatus` {`key_id`, `backup_confirmed`} — download and confirm are M3's operations. While step 3 is not `done` it answers the key `createFirstAdmin` made, creating one only if none exists; once step 3 is `done` it refuses `setup.master_key_exists` (amended 2026-11-05, oaf-api#242) | `setup.master_key_exists`, `setup.step_out_of_order` | `session` (operator) |
| `POST /v1/setup/runner-check` | `runRunnerCheck` | — | `RunnerCheckReport` {`ok`, `problems`: [{`code`, `message_key`}]} (e.g. "Docker socket not reachable"). During setup the latest check decides step 6 until the finish: a pass sets it `done`, a failure or a check that could not be made sets it back to `pending`, and of overlapping checks the later-started one wins (`oaf.record_runner_check`); after the finish it still answers and records no step (amended 2026-11-16, oaf-api#384) | `setup.step_out_of_order` (answered before M10 is asked) | `session` (operator); phase 2 |
| `POST /v1/setup/finish` | `finishSetup` | — | `SetupStatus` with `completed_at`; the setup token is now invalid. Requires steps 1–4 `done`, step 5 `done` or `skipped`, and, from phase 2, step 6 `done` (ruled 2026-10-31; built 2026-11-16, oaf-api#384) | `setup.step_incomplete` | `session` (operator) |

Step order and what completes each:

1. `docker compose up` starts the UI and every backend service on one machine with no edits; the
   log prints the setup link. (A larger install places them separately; the UI is told the API's
   address at deploy time.) Completed by `first-boot`.
2. **First admin** (`createFirstAdmin`) then **two-factor**, required for the operator; completed when
   `M01.require_operator(recent_second_factor=True)` passes for the operator's session. The first admin needs no email
   verification: holding the setup link proves control of the server (6.1).
3. **Master key**: already created by `createFirstAdmin` in step 2, with the first installation key
   (amended 2026-11-05, oaf-api#242); `createMasterKey` returns it. The screen shows how to back it up, says in plain words that a lost master
   key and a lost backup mean every stored secret is gone, and asks the operator to confirm by
   uploading the sealed backup back with its passphrase (M3's `confirmMasterKeyBackup`). Completed when
   `M03.vault_health` reports `backup_confirmed`.
4. **Your AI**: pick a provider and paste a key, or point at a local Ollama; tested live
   (`M04.createProvider`). Completed when a provider's test is `ok`.
5. **Sign-in options** (optional): Google and/or Microsoft, each with a step-by-step guide and a
   "test sign-in" button (M1). Skippable.
6. **Runner check** (phase 2): `runRunnerCheck` → `M10.runner_check`. Completed when the latest check
   passed; `completeSetupStep` for step 6 is `setup.step_incomplete` while it is pending and records
   nothing (amended 2026-11-16, oaf-api#384).
7. **Land on Home**, where the meta assistant starts the onboarding wizard (M15, phase 3).

**Operator settings and upgrade information** (credential `session`, checked with
`M01.require_operator(recent_second_factor=True)`; the installation operator only — the operator cannot
read tenant data, 6.1):

| Method and path | `operationId` | Request | Response | Errors |
|---|---|---|---|---|
| `GET /v1/operator/origins` | `getPublicOrigins` | — | `PublicOrigins` with warnings (`cross_site`, `not_https`) | — |
| `PUT /v1/operator/origins` | `setPublicOrigins` | `api_public_origin`, `ui_origins` | `PublicOrigins` | `setup.origin_invalid` |
| `GET /v1/operator/version` | `getInstallationVersion` | — | {`current`, `latest`, `changelog`} — "the UI tells the admin when a new version exists, with its changelog" | `installation.version_source_unreachable` |
| `GET /v1/operator/maintenance` | `listMaintenanceRecords` | `kind?`, `limit`, `cursor` | `Page[MaintenanceRecord]` — backups, checks, upgrades, rollbacks, with reports | `request.validation`, `request.bad_cursor` |
| `GET /v1/operator/maintenance/{record_id}` | `getMaintenanceRecord` | — | `MaintenanceRecord` (the pre-check's list of what would change or break) | `maintenance.not_found` |
| `GET /v1/operator/upgrade-check` | `getLastUpgradeCheck` | — | `LastUpgradeCheck` {`target_version` (or null), `ran_at`, `passed`, `problems`: [{`code`, `message_key` (`upgrade_check.<code>`), `params`}], `durations`} — the newest `upgrade_check` record, read only; a check that did not pass names at least one problem; the upgrade and the rollback stay commands (decision D2, 2026-11-04; served since oaf-api#374) | `maintenance.not_found` (no check has ever run) |

None of these names a tenant; none is a tenant operation.

## 4. Events

**Emitted:** none. M17's actions are installation-level and are audited in the installation stream
(ruling R5); its history is `maintenance_records`.

**Consumed:** none.

## 5. Errors

Public API and command errors (commands print the same message keys).

| Code | Status | `en` | `es` |
|---|---|---|---|
| `setup.token_invalid` | 401 | This setup link is not valid or was already used. Run the setup-link command on the server for a new one. | Este enlace de configuración no es válido o ya se usó. Ejecuta el comando de enlace de configuración en el servidor para obtener uno nuevo. |
| `setup.already_completed` | 409 | Setup is already complete. | La configuración ya está completa. |
| `setup.step_out_of_order` | 409 | Finish the earlier setup steps first. | Primero termina los pasos de configuración anteriores. |
| `setup.step_not_skippable` | 409 | This setup step cannot be skipped. | Este paso de configuración no se puede omitir. |
| `setup.step_incomplete` | 409 | This setup step is not finished yet. | Este paso de configuración aún no está terminado. |
| `setup.master_key_exists` | 409 | A master key already exists on this install. | Ya existe una clave maestra en esta instalación. |
| `setup.origin_invalid` | 400 | This address is not valid. Use a full address such as https://ui.example.com. | Esta dirección no es válida. Usa una dirección completa como https://ui.example.com. |
| `installation.version_source_unreachable` | 502 | Could not check for a new version right now. | No se pudo buscar una nueva versión en este momento. |
| `maintenance.not_found` | 404 | The maintenance record was not found. | No se encontró el registro de mantenimiento. |
| `maintenance.credential_required` | — (command) | This command needs the maintenance credential. | Este comando necesita la credencial de mantenimiento. |
| `backup.window_exceeds_grace` | — (command) | The backup took longer than the file deletion grace period. Raise the grace or speed up the backup. | La copia de seguridad tardó más que el período de gracia de borrado de archivos. Aumenta el período o acelera la copia. |
| `upgrade.insufficient_space` | — (command) | There is not enough free space on the database volume to check this upgrade. | No hay suficiente espacio libre en el volumen de la base de datos para verificar esta actualización. |
| `upgrade.dry_run_failed` | — (command) | The upgrade check failed. Nothing was changed. See the report. | La verificación de la actualización falló. No se cambió nada. Revisa el informe. |
| `upgrade.guard_failed` | — (command) | The database safety check failed after migrating. See the report. | La verificación de seguridad de la base de datos falló después de migrar. Revisa el informe. |
| `rollback.no_backup` | — (command) | There is no pre-upgrade backup to roll back to. | No hay una copia de seguridad previa a la actualización a la cual volver. |
| `restore.passphrase_wrong` | — (command) | The backup passphrase is wrong or the backup was altered. | La frase de contraseña de la copia es incorrecta o la copia fue alterada. |

Also: `auth.unauthenticated`, `auth.forbidden`, `request.validation` from the kernel.

## 6. The fake

**`FakeSetup`**: in-memory singleton state. `get_public_origins` returns configured origins (default
`http://localhost:5173` and `http://localhost:8000`, the same-site local layout of ADR 0009 point 11),
so M1 and M12 can be built and tested before M17. `get_install_checks` returns a configurable list.
The fake setup flow accepts a fixed test setup token once, records steps in order, and drives the
other modules' fakes (`FakeProviders`, fake M1 and M3). It can be told to raise:
`setup.token_invalid`, `setup.already_completed`, `setup.step_out_of_order`,
`setup.step_not_skippable`, `setup.step_incomplete`, `setup.master_key_exists`, `setup.origin_invalid`,
and to return a failing runner-check report. It accepts a fixed recovery token once after
`finishSetup` and calls the M1 fake's `reset_operator_access`.

The operator commands have no fake; they are tested end to end on a disposable install (section 7).

## 7. Contract tests

Setup API (fake and real):

- `test_setup_link_works_once`
- `test_setup_link_expires_after_24_hours`
- `test_recover_operator_access_resets_password_and_forces_two_factor_reenrolment`
- `test_recovery_token_cannot_create_first_admin_and_first_run_token_cannot_recover`
- `test_first_admin_ui_origin_written_under_setup_token`
- `test_installation_tables_read_only_through_definers`
- `test_maintenance_records_listed_only_for_operator`
- `test_setup_status_reveals_no_tenant_or_user_data`
- `test_first_admin_needs_no_email_verification`
- `test_first_admin_becomes_operator_and_owner_of_first_tenant`
- `test_first_admin_refused_once_any_user_exists`
- `test_first_admin_login_ends_through_handoff_code_not_a_cookie_from_setup`
- `test_steps_complete_in_order`
- `test_two_factor_required_before_master_key_step`
- `test_master_key_and_first_installation_key_created_together`
- `test_master_key_step_done_only_after_backup_confirmed_by_upload`
- `test_provider_step_done_only_after_live_test_ok`
- `test_sign_in_step_is_skippable_and_others_are_not`
- `test_runner_check_reports_exact_missing_piece` (phase 2)
- `test_finish_invalidates_setup_token`
- `test_setup_link_command_prints_new_link_and_revokes_old`
- `test_ui_origin_recorded_and_used_for_cors`
- `test_cross_site_or_plain_http_layout_warns`
- `test_operator_settings_refused_to_tenant_admin`
- `test_no_operation_takes_tenant_id`
- `test_every_error_code_has_en_and_es`

Commands (end to end, on a disposable install):

- `test_compose_up_starts_everything_with_no_edits_and_prints_link`
- `test_first_boot_writes_one_login_per_service_and_no_superuser_password`
- `test_each_service_reads_only_its_own_service_token`
- `test_first_boot_never_creates_a_master_key`
- `test_backup_includes_postgres_and_sealed_master_key_backups`
- `test_backup_excludes_retired_master_key_past_retention`
- `test_backup_fails_when_window_exceeds_grace` (phase 2)
- `test_commands_refuse_without_maint_credential`
- `test_maint_credential_not_on_secrets_volume`
- `test_upgrade_check_refuses_when_disk_short`
- `test_upgrade_check_never_touches_live_database`
- `test_upgrade_check_always_drops_scratch_database`
- `test_upgrade_check_reports_what_would_break`
- `test_upgrade_takes_backup_before_migrating`
- `test_rollback_restores_backup_and_previous_image`
- `test_rollback_reapplies_database_level_state_and_runs_guard`
- `test_restore_onto_fresh_install_brings_back_rows_files_and_secrets`
- `test_restore_drill_published_workflows_run` (phase 4 onward; earlier phases check what exists)

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | Steps 1–5 and 7's landing (Home), `first-boot`, `setup-link`, origins, `backup` (Postgres and sealed master-key backups), `restore`, the restore drill, the **first version of the pre-upgrade check** (migration dry run, guard, `test_module_edges`), `upgrade`, `rollback`, version notice. Exit: "A clean install reaches Home through the setup screens with no hand edits." Also the phase 1 managed-Postgres probe in `probes/`, if its cost is approved (ADR 0012). |
| 2 | Step 6 (`runRunnerCheck`, M10), which the finish then requires; the read of the last upgrade check (`getLastUpgradeCheck`, decision D2); object storage in backup and restore (M18), with the backup-window check against the grace. |
| 3 | Pre-upgrade check covers published agents (`M06.check_upgrade_compatibility`); step 7 hands to the onboarding wizard (M15). |
| 4 | Covers published workflows (M8); the drill checks every published workflow runs. |
| 5 | Covers installations (M14); the one-day cluster probe (ADR 0012), if approved. |
| 6 | The Helm chart (pre-install/pre-upgrade hook Job runs the migrate step; expand-only migrations under replicas), the first DigitalOcean install (ADR 0012). |

## Handed to

- **M1:** creating the first admin and their tenant membership, TOTP enrollment, sign-in provider
  configuration and test sign-in, sign-up policy, sessions and the refresh cookie (6.1, ADR 0009).
- **M3:** the master key, its sealed backup download, confirm-by-upload and import, the installation
  key and installation secrets (ADR 0016 point 7, ADR 0006 A4); the standing "no confirmed backup"
  warning (8.1 owners: M3 and M13).
- **M10:** the test box and isolation report behind step 6.
- **M13:** platform health shows M17's install checks.
- **M15:** the onboarding wizard after step 7.
- **Glue repository / ADR 0021:** generating `compose.yaml` and the Helm values from `release.yaml`,
  the release gate that runs the drill and the upgrade test (`area:infra`). M17 provides the commands
  they run.
- **M6, M8, M14:** the compatibility check of their own published things against a new version, and
  "published versions keep their behaviour" (pinning to tool and node versions, rules section 10).

## Open questions

1. **Definer functions for the installation tables** (2c) and how installation secrets are written
   (ADR 0006: "a definer function under the same allowlist as A3, specified with M17") — the exact set,
   owners and grants go to the Task 12 consolidation.
3. **Where "latest version" and its changelog come from** (6.15: "The UI tells the admin when a new
   version exists"). A public release feed implies the install calls out; no ADR names the source.
4. **Can the master-key step be deferred?** 6.15 says the screen "asks the admin to confirm they
   have"; ADR 0016 has platform health warn until confirmed, which suggests setup can continue
   without it. This contract requires the confirm.
6. **Bootstrapping the UI origin.** CORS needs the UI origin before step 2's `POST`; the compose
   default layout is same-site, but for other layouts the initial origin must come from deployment
   configuration without `.env` editing.
7. **`upgrade` vs `upgrade-check` ordering.** 6.15 runs the check "before upgrading" and ADR 0010 runs
   the dry run on "the automatic pre-upgrade backup just taken"; whether `upgrade` refuses without a
   passing check for that target version is not decided.
8. **Triggering commands from the UI.** `oaf_maint` is operator-held and no service can read it, so
   backup, upgrade and rollback are commands; the UI only shows their records and reports.

Owners: 1 — M17 with M1 and M3 (Task 12 allowlist amendment); 3, 4, 6–8 — M17 at phase 1 start.

**Resolved in fix round 1 (2026-10-29):** setup link lifetime (was OQ 5) — 24 hours, reprinted by
`oaf-admin setup-link`; operator recovery — `recoverOperatorAccess` calling `M01.reset_operator_access`;
read paths for the installation tables — the definers of 2c.

**Resolved in the cross-check (2026-10-29):** installation-level audit (was OQ 2) — ruling R5, the
installation-scope stream through `M13.record_installation_audit`. The login handoff and the operator's
two-factor status need no extra M1 operations: `create_first_admin` returns the handoff code, and
`require_operator` answers step 2.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A32–A35, A51–A55 (installation-table definers, read and write); A165 (step 6's writer, 2026-11-16, oaf-api#384).
- **C:** C13 (origins are M17's), C22 (operator endpoints under `/v1/operator/…`); fix round 1: C26 (first-admin exception), C40 (setup link lifetime,
  `recoverOperatorAccess`).

## Amendments (2026-11-16, oaf-api#374 and oaf-api#384)

Records what oaf-api built and merged; the body text above is fixed in place to match.

1. **`getLastUpgradeCheck`** (section 3, operator table): `GET /v1/operator/upgrade-check`, the newest
   `oaf-admin upgrade-check` result with each problem named for the catalogue, read only and behind
   the same operator wall as `listMaintenanceRecords`; no definer of its own. Decision D2 (answered
   2026-11-04) made the read part of phase 2; oaf-api#374 serves it.
2. **The finish needs step 6** (sections 2c and 3): step 7 needs steps 1–6. Step 6 is written only by
   `oaf.record_runner_check(boolean, timestamptz)` (README A165), called by `runRunnerCheck`; the latest
   check decides it until the finish, the later-started of two overlapping checks winning, and
   `oaf.record_setup_step` refuses to record step 6 itself. After the finish the operator may still run
   the check (phase 2 plan ruling G22); it is audited and records no step. oaf-api#384.

## Amendments (2026-12-09, OpenAgenticFramework#33)

1. **A check that starts a box resolves it as a run.** Any step of `oaf-admin upgrade` or of setup that
   starts a box to prove the install works, such as a self-check after an upgrade, is a new run, first
   claimed after the release steps, so it gets its image and its `oaf` package from the current release
   generation, like any other run (M09 *Amendments (2026-12-09, OpenAgenticFramework#33)* point 3). It never takes the engine
   from the orchestrator's loaded descriptor file, from `release.yaml` or from the compose file. No such
   check is added here; how one is admitted is designed with it. Nothing else in this contract changes on this date.

## Amendments (2026-12-10, image versions on Platform health)

**Who is affected, and why now.** Every operator, and the beta tester first: after an upgrade or an
image swap there is no screen that says which version of each piece is running, so "is the fix on
the install" is answered by shell access or not at all.

1. **`getInstallationVersion` says what the release pins and what is running** (section 3, the
   `GET /v1/operator/version` row). The response gains two fields, both additive:
   - `release: str | None`, the release number of the manifest the install was generated from;
   - `pieces: list[VersionPiece]`, one per piece of that manifest, in its order.

   `VersionPiece(name, pinned_version, pinned_image, reported_version, reported_commit, status)`:
   `pinned_version` and `pinned_image` (`<image>@sha256:<64 hex>`) are what the release names;
   `reported_version` and `reported_commit` are what the running piece says about itself, or `None`
   when it cannot say; `status` is `matches`, `differs` or `not_reported`.
2. **The pins come from the release, never from the running images.** The compose generator gives the
   `api` service `OAF_RELEASE_PIECES`, a JSON object `{"release": ..., "pieces": [{"name",
   "version", "image"}]}` written from `release.yaml`. Absent or unreadable, `release` is `None` and
   `pieces` is empty, and the operation still answers: a missing list is never an error and never a
   guess.
3. **Only a piece that reports itself has a running version.** In this amendment that is the `api`
   piece: its own package version and the commit baked into its image (`OAF_BUILD_COMMIT`). Every
   other piece answers `not_reported`; its pin is never shown as if it were running. A piece gains a
   report when it already exposes one to `oaf-api`; adding such an endpoint is a change to that
   piece's contract, not to this one. The UI adds its own row for the `ui` piece, from the commit
   baked into its bundle, compared the same way on the client.
4. **When a report differs.** `matches` when the pin's commit (the part after `+` in
   `X.Y.Z+<commit>`) is a prefix of the reported commit, or, for a pin with no commit, when the
   reported version equals the pinned version; otherwise `differs`. A screen shows `differs` as a
   visible mark ("differs from the release"), because that is the case an image swapped by hand
   creates and the one the operator needs to see.
5. **Who may read it is unchanged:** an operator with a recent second factor, as today.
6. **Section 7 gains three names**, the last a negative control:
   - `test_version_lists_the_release_pins_and_the_apis_own_report`;
   - `test_version_marks_the_api_as_differing_when_its_commit_is_not_the_pinned_one`;
   - `test_version_without_the_release_list_answers_no_pieces_not_an_error`.
7. **What must be added.** `oaf-api`: the two fields, reading the env and its own commit, and the
   section 7 names with 0 skipped. Glue: the compose generator writes `OAF_RELEASE_PIECES` on `api`.
   `oaf-ui`: the commit baked into the bundle at build time, and a *Versions* section on Platform
   health with the pins under the heading *Release pins*, the running report beside each, and the
   mark. No change in `oaf-box`, `oaf-engines`, the runner or the orchestrator.

## Amendments (2026-12-10, OpenAgenticFramework#35)

1. **`oaf-admin collect-generations`** (section 3, the admin tool). An operator command, never run by
   `oaf-admin upgrade` or any release step, under the maintenance credential. It calls `M05.collect_release_generations` with
   `dry_run=True` and prints each generation it would collect and each it keeps with its reasons;
   with `--yes` it collects them. Then it prints the image digests no remaining generation names and
   the `docker image rm` line for each, for the operator to run: removing an image is the operator's
   act, because one still used outside this install cannot be seen from here. Exit status 0 when it
   ran, non-zero when a module could not answer and nothing was collected. Ruling **U6-12**.
2. **Section 7 gains** `test_collect_generations_with_yes_collects_an_unused_generation_and_lists_its_images`
   and the negative control `test_collect_generations_without_yes_collects_nothing`.
3. **What must be added.** `oaf-api`: the command in `oaf-admin`. Glue: a paragraph in
   `docs/operations/upgrade-rollback.md`, *Disk after several upgrades*. Nothing else in this
   contract changes on this date.

## Amendments (2026-12-11, oaf-api#83)

**Who is affected, and why now.** Every operator, and the beta tester first. Under *Amendments
(2026-12-10, image versions on Platform health)* only the api reports itself, so every other row of
Platform health > Versions reads *Not reported*, and "is the fix on the install" still needs shell
access.

1. **Every piece but the api is compared by image digest** (replacing point 3 of that amendment for
   those pieces). `getInstallationVersion` asks M10's `running_images` (M10 *Amendments (2026-12-11,
   oaf-api#83)*) with the pin digest of every piece but `api`:
   - a piece with a running service of the same name is `matches` when every container of that
     service runs the pin's digest, else `differs`; a container whose image has no digest differs,
     and the digest shown for a differing service is never the pin's;
   - a piece with no running service (a box or engine image, which runs only during a run, and
     `runner-check`) is `on_host` when the host holds the pin's digest, else `missing`;
   - `not_reported` only when the runner cannot answer (no service token, unreachable, a refusal, no
     answer within 5 s, an answer that does not validate) or the pin names no digest. The operation
     still answers: a stopped runner never fails the page.
2. **The api's own row is unchanged**: its package version and baked commit, compared as point 4 of
   that amendment says.
3. **`VersionPiece` gains `reported_digest: str | None`**, the digest the service runs (`matches`,
   `differs`) or the pin's digest found on the host (`on_host`); `None` otherwise. `status` gains
   `on_host` and `missing`. Both additive for this response; the UI is the only client.
4. **Section 7 gains**, the last a negative control:
   - `test_version_compares_what_the_runner_sees_running_with_each_pin`;
   - `test_a_running_service_matches_by_digest_and_a_box_says_whether_it_is_on_the_host`;
   - `test_a_runner_that_cannot_answer_leaves_the_page_up_with_rows_not_reported`.
5. **What must be added.** `oaf-api`: the call, the comparison and the section 7 names with 0 skipped.
   `oaf-runner`: `running_images`. `oaf-ui`: the two new statuses, and the running digest in the
   *Running* column. Glue: nothing in the compose file.
6. **Done when**, on a real install: every row shows *Matches* (services) or *On host* (boxes and
   engines) on a fresh install, and a service whose image is swapped by hand shows *Differs*.

## Amendments (2026-12-26, OpenAgenticFramework#108)

1. **`oaf-admin set-origins --api <origin> --ui <origin>…`** (section 2b). An operator command under
   the maintenance credential. It replaces the recorded origins in `install_settings`, for an install
   restored onto another address, whose operator cannot reach the old one to call `setPublicOrigins`.
   Same checks as `setPublicOrigins` (`setup.origin_invalid`, `request.validation`; exit status 2) and
   the same audit action, `setup.origins_recorded`, with both pairs, in the same transaction. It
   refuses (exit status 1) while no origins are recorded.
2. **The recorded origins still win over the environment.** No restart changes them; only
   `setPublicOrigins` and this command do.
