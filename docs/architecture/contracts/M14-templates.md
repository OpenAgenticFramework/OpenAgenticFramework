# M14 — Templates & installations (draft contract)

**Draft** (design 8 point 2): every edge to other modules is named and every operation listed; request
and response detail is finished and reviewed at the start of phase 5.

| | |
|---|---|
| Module | M14 Templates & installations (`area:templates`) |
| Repositories (design 8.5) | `oaf-kernel` (this contract; the bundle manifest schemas per `manifestVersion`, upgrade functions, golden bundles; the one verifier shared with M05, ADR 0018); `oaf-api` (catalogue, templates, installations, updates, export, Git/OCI publishing, the app-runtime starter); `oaf-ui` (Templates screens, the install permissions screen, the Buyers fleet view, on M16) |
| Owning phase | 5 |
| Design | 6.12; 6.2 (installing is the grant, for that installation only); 6.14 (Buyers fleet view; per-buyer OAuth app with M05) |
| ADRs implemented | 0018 (manifest, Ed25519/DSSE signing through M03, trust root, safe extraction, install / run-start / standalone checks, Git and OCI), 0002 rule 7 (bundles carry extension pins), 0014 (installation-scoped delegation; *Installation writes* row), 0006 (bundle files stored by M18) |
| Rulings that bind this module | R6, R10, R15, R17, R33, R38 — the 6 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

| Operation | Why |
|---|---|
| `M01.authorize` | permissions |
| `M02.may_publisher` | "may publisher P do X in buyer B" — install, update, remove, publisher-managed settings (6.2) |
| `M02.issue_install_delegation` | a publisher's **first** install into its own buyer (6.2: no grant needed): a delegation scoped to a new installation id that M02 allocates and records; it returns `(token, installation_id)` and M14 creates the installation under **that** id, never one of its own |
| `M02.record_installation_access` / `M02.end_installation_access` | writes to `oaf.installations` through M02's definer path, which checks the parent/child link (ADR 0014 *Installation writes*); uninstall ends the publisher's access at once (6.2) |
| `M03.ensure_publisher_key`, `M03.sign` (scope `publisher`) | the publisher's vault-held Ed25519 key, signing the identity digest (ADR 0018) |
| `M03.sign` (scope `installation_root`), `M03.installation_root_public_key` | the root-signed publisher certificate; the root's public key (ADR 0018) |
| `M05.get_trust_policy` | pinned roots, revocation lists and approved publishers for bundle checks and the curated catalogue — owned by M05 from phase 3 (ruling R15) |
| `M05.check_usable`, `M05.get_connection`, `M05.pin_tools`, `M05.newer_versions` | bindings to connections; extension pins (ADR 0002 rule 7) |
| `M06.import_definition`, `M06.replace_template_owned`, `M06.template_owned_digest`, `M06.export_definition`, `M06.add_references`, `M06.release_references` | template-owned agents |
| `M08.import_definition`, `M08.replace_template_owned`, `M08.template_owned_digest`, `M08.export_definition`, `M08.add_references`, `M08.release_references` | template-owned workflows |
| `M07.list_engines` | `requires.engines` check |
| `M04.get_provider` | an installation binding that names a provider: it exists in the buyer's tenant and is usable (6.12 "bindings") |
| `M10.check_runner_labels` | an installation binding that names a runner label: some runner the buyer may use carries it |
| `oaf.publish_catalogue_entry(uuid)` | writing the installation-scope `catalogue_entries` row from a publisher's tenant, keyed on the publisher's own template-version row (ruling R6 pattern; fix I19) |
| `m05_tools.enqueue_event_job(uuid, text)`, `m09_orchestrator.enqueue_event_job(uuid, text)` (the emitters' own definers, R38), `m14_templates.on_tenant_lifecycle(uuid)` (which reads tenant and type through `m02_tenancy.tenant_lifecycle_event(uuid)`) | event consumers' credentials (event-consumer rule; rulings R33, R38) |
| `M11.list_triggers` (filtered by target) | the webhooks and API entry points a template exposes (6.12), shown to the app's website |
| `M18.store_file`, `M18.get_file`, `M18.open_file`, `M18.delete_owner_files` | bundle archives, signatures and certificates (owner kinds `template`, `installation`) |
| `M13.record_audit` | every change; publisher actions marked `publisher` in the buyer's log (6.12) |

Called by others (owner side written here): M09 (`verify_for_run`, every run start), M02 (`is_installation_item`), M12 (template events for outbound webhooks), M17 (`check_upgrade_compatibility`). The trust policy is M05's (ruling R15).

---

## 1. Owns

Schema `m14_templates`.

| Table | Scope | Holds |
|---|---|---|
| `templates` | tenant (publisher) | a template being built: name, visibility (`public`, `private`), the agents and workflows it packages, settings form, README, changelog |
| `template_versions` | tenant (publisher) | each version the publisher published: bundle id and version, identity digest, M18 handles; the row `oaf.publish_catalogue_entry` is keyed on |
| `catalogue_entries` | installation (global, 6.2: "published template versions"; written **only** by `oaf.publish_catalogue_entry(template_version_id)`, which reads the caller's own `template_versions` row under RLS, checks the publisher's status through M2, and copies the listed fields — never a free argument) | each published template version: bundle id and version, identity digest, manifest, M18 handles of archive, signatures and certificate, visibility, publisher id; **only an export, never secrets, connections, runs, files or settings values** |
| `installations` (+`installation_id` = own id) | tenant (buyer) | template and bundle version installed, state (`active`, `update_pending`, `rolling_back`), auto-update policy received |
| `installation_settings` | tenant (+`installation_id`) | values, each `buyer_managed` or `publisher_managed`; secret-free |
| `installation_items` | tenant (+`installation_id`) | template item → tenant agent/workflow id, template-owned digest at install/update |
| `installation_bindings` | tenant (+`installation_id`) | declared binding → connection id, provider, runner label chosen by the installer |
| `installation_updates` | tenant (+`installation_id`) | offered or automatic update to version V: state (`pending`, `applied`, `blocked`), blockers (conflicting items, missing settings, missing connections) |
| `installation_history` | tenant (+`installation_id`) | the previous version's template-owned parts and settings as they were before each update, for one-action rollback |
| `publish_targets` | tenant (publisher) | Git repository or OCI registry destinations, each through an M05 connection |
| `outbox` | tenant | this module's events (ruling R10) |

Approved publishers, pinned roots and revocation lists are **M05's** (ruling R15); this module reads
them through `M05.get_trust_policy`.

**Tables whose pinned policy admits the `job` credential** (ruling of 2026-10-29; for Task 12):
`installations` (the event job updates the Buyers view's health counters: failing runs, connections
needing attention) and `outbox`. No other M14 table admits `job`.

**Ids at the boundary** (rules.md 7): `tpl_…` (template), `inst_…` (installation), `iupd_…` (installation update), `ptgt_…` (publish target). Bundles are named `<publisher>/<name>@<version>` and identified by their identity digest (ADR 0018).

## 2. Internal interface (operations listed)

```python
class RunStartCheck(Protocol):
    async def verify_for_run(self, ctx, installation_id: str, items: list[ItemDigest]) -> None: ...
        # M09 at every run start: stored manifest signature + digests of the template-owned definitions this run uses (ADR 0018)

class Installations(Protocol):
    async def is_installation_item(self, ctx, target_kind: str, target_id: str) -> str | None: ...  # M02: which installation owns this item
    async def list_for_publisher(self, ctx, params: PageParams) -> Page[InstallationHealth]: ...      # Buyers view, through M02's fleet path

class UpgradeCheck(Protocol):
    async def check_upgrade_compatibility(self, target: PlatformRelease) -> list[CompatibilityProblem]: ...
        # M17's pre-upgrade check (6.15): every installation's bundle `requires` against the new release;
        # maintenance role in the dry-run database, no credential (ruling R6)
```

| Operation | Callers | Kinds |
|---|---|---|
| `verify_for_run` | `oaf-orchestrator` | run |
| `is_installation_item` | `oaf-api` (M02) | session, api_key, delegation |
| `list_for_publisher` | `oaf-api` | session, api_key |
| `check_upgrade_compatibility` | M17's `upgrade-check` command | none (maintenance role) |

## 3. Public API (operations listed; detail at phase 5 start)

| Method, path | operationId | Kinds |
|---|---|---|
| GET `/v1/catalogue` | `listCatalogue` (public templates from approved publishers; private ones to their publisher and its buyers) | session, api_key, delegation |
| GET `/v1/catalogue/{bundle_id}/versions/{version}` | `getCatalogueEntry` (manifest, README, changelog, permissions) | session, api_key, delegation |
| GET/POST `/v1/templates`, GET/PATCH/DELETE `/v1/templates/{template_id}` | `listTemplates`, `createTemplate`, `getTemplate`, `updateTemplate`, `deleteTemplate` | session, api_key |
| POST `/v1/templates/{template_id}/versions` | `publishTemplateVersion` (export definitions, secret scan, sign through M03, store, list in catalogue) | session, api_key |
| GET `/v1/templates/{template_id}/versions/{version}/bundle` | `downloadTemplateBundle` (the signed, secret-free bundle; same file for install and export) | session, api_key |
| POST `/v1/templates/{template_id}/versions/{version}/publish-targets/{target_id}` | `pushTemplateBundle` (Git as plain files, or OCI artifact by digest) | session, api_key |
| GET/POST/DELETE `/v1/publish-targets` | `listPublishTargets`, `createPublishTarget`, `deletePublishTarget` | session, api_key |
| POST `/v1/exports/git` | `exportDefinitionsToGit` (Git-native definitions of the tenant's agents, workflows and settings, 6.12) | session, api_key |
| POST `/v1/installations/preview` | `previewInstallation` (the permissions screen from the bundle's declarations, before anything is created) | session, api_key, delegation |
| POST `/v1/installations` | `createInstallation` (bundle from catalogue or uploaded file; settings; bindings) | session, api_key, delegation |
| GET `/v1/installations`, GET `/v1/installations/{installation_id}` | `listInstallations`, `getInstallation` | session, api_key, delegation |
| PATCH `/v1/installations/{installation_id}/settings` | `updateInstallationSettings` (buyer-managed by the buyer; publisher-managed by the publisher) | session, api_key, delegation |
| PUT `/v1/installations/{installation_id}/bindings` | `setInstallationBindings` | session, api_key |
| GET `/v1/installations/{installation_id}/updates` | `listInstallationUpdates` (pending updates and their blockers) | session, api_key, delegation |
| POST `/v1/installations/{installation_id}/updates/{update_id}/apply` | `applyInstallationUpdate` (all-or-nothing) | session, api_key, delegation |
| POST `/v1/installations/{installation_id}/rollback` | `rollbackInstallation` (one action; response states what buyer changes are lost) | session, api_key, delegation |
| DELETE `/v1/installations/{installation_id}` | `uninstallInstallation` | session, api_key, delegation |
| POST `/v1/templates/{template_id}/versions/{version}/rollout` | `rollOutTemplateVersion` (per release: `automatic` or `offer`; to all or a group of installations, 6.14 bulk actions) | session, api_key |
| GET `/v1/buyers/installations` | `listBuyerInstallations` (Buyers fleet view: version per installation, behind, failing runs, connections needing attention, pending updates and blockers — health only, 6.14) | session, api_key |

The **app-runtime starter** is not an endpoint: it runs the full install check on every standalone start, with exactly one pinned root fingerprint from its deploy configuration (ADR 0018), and starts the platform's own images for one tenant without the builder, catalogue or assistant (6.12).

### Rules this contract owns (6.12, 6.2)

- **Install** creates an installation: copies of the template's agents and workflows linked to the template version (template-owned), the filled settings, and the connections the installer picked or created. Before anything is created: safe extraction, signature, chain to a pinned root, unrevoked key, approved publisher, every digest, `requires` against this platform, then the permissions screen (ADR 0018).
- **Installing is the grant** to the publisher for that installation only — its runs, inputs/outputs, logs, files, template-owned logic, auto-updates — never other items, never secrets; accepted at install time (for a buyer with no users, by the publisher's sign-up terms); **uninstall ends it at once** (6.2).
- **Settings stay separate**; an update replaces template-owned parts and keeps settings and connections; new settings take the version's declared defaults; removed settings are dropped.
- **Updates are all-or-nothing per installation**: any conflicting buyer edit, or a needed setting or connection the installation lacks, leaves the update `pending` with its blockers, and the installation keeps running its version.
- **Per release the publisher chooses** automatic (no buyer approval) or offered; every update is in the buyer's audit log marked `publisher`.
- **Rollback** restores the previous version's template-owned parts and the settings as they were; buyer changes made after the update are lost, and the screen says so before confirming.
- **Curated catalogue**: until the marketplace phase, public templates only from approved publishers; private templates seen only by the publisher and its buyers.
- **Secret-free bundles**: export refuses any value marked secret and scans for known secret values before signing; deployers bind declared needs to their own credentials.
- **A buyer-edited item** is no longer template-owned and runs as the tenant's own definition, marked as such (ADR 0018).

## 4. Events

Events are written to `m14_templates.outbox` and read through the ADR 0015 pattern (ruling R10).

**Emitted:** `templates.version.published` (`template_id`, `bundle_id`, `version`, `identity_digest`); `templates.installation.created` (`installation_id`, `bundle_id`, `version`); `templates.installation.updated` (`installation_id`, `from_version`, `to_version`, `automatic`); `templates.update.blocked` (`installation_id`, `update_id`, `blockers`); `templates.update.offered` (`installation_id`, `update_id`, `version`); `templates.installation.rolled_back` (`installation_id`, `to_version`); `templates.installation.removed` (`installation_id`). M12 delivers "template updated" outbound webhooks from these (6.11).

**Consumed:** `tools.connection.needs_attention` (M05) and `run.run.succeeded`, `run.run.failed`, `run.run.cancelled`, `run.run.timed_out` (M09) — health columns of the Buyers view, for installation items only, through one job per event (the emitter's own `enqueue_event_job`, `job` credential; R38); `tenancy.tenant.deleted` (M02) — mark the tenant's installations removed; `tenancy.tenant.restored` (M02) — mark them active again; both as installation maintenance through `m14_templates.on_tenant_lifecycle(event_id)`, keyed on M2's outbox row (event-consumer rule).

## 5. Errors

| code | status | en | es |
|---|---|---|---|
| `template.not_found` | 404 | Template not found. | No se encontró la plantilla. |
| `template.version_exists` | 409 | That template version already exists. | Esa versión de la plantilla ya existe. |
| `template.contains_secret` | 422 | The template contains a secret and cannot be exported. | La plantilla contiene un secreto y no se puede exportar. |
| `bundle.signature_invalid` | 400 | The bundle signature is not valid. | La firma del paquete no es válida. |
| `bundle.untrusted_root` | 403 | The bundle's signer is not trusted by this installation. | Esta instalación no confía en quien firmó el paquete. |
| `bundle.publisher_not_approved` | 403 | This publisher is not approved on this installation. | Este editor no está aprobado en esta instalación. |
| `bundle.key_revoked` | 403 | The key that signed this bundle has been revoked. | Se revocó la clave que firmó este paquete. |
| `bundle.binding_mismatch` | 400 | The bundle's signature does not match its name, version or publisher. | La firma del paquete no coincide con su nombre, versión o editor. |
| `bundle.entry_refused` | 400 | The bundle contains a file that is not allowed. | El paquete contiene un archivo no permitido. |
| `bundle.digest_mismatch` | 400 | A file in the bundle does not match its manifest. | Un archivo del paquete no coincide con su manifiesto. |
| `bundle.platform_too_old` | 409 | This bundle needs a newer platform version. | Este paquete necesita una versión más nueva de la plataforma. |
| `bundle.requirement_missing` | 409 | This platform lacks a tool, node kind or engine the bundle needs. | A esta plataforma le falta una herramienta, tipo de nodo o motor que el paquete necesita. |
| `installation.not_found` | 404 | Installation not found. | No se encontró la instalación. |
| `installation.setting_missing` | 400 | A required setting has no value. | Un ajuste obligatorio no tiene valor. |
| `installation.binding_missing` | 400 | A required connection or provider is not bound. | No se vinculó una conexión o proveedor obligatorio. |
| `installation.setting_not_yours` | 403 | This setting is managed by the other party. | Este ajuste lo administra la otra parte. |
| `installation.update_blocked` | 409 | The update is waiting: some items block it. | La actualización está en espera: algunos elementos la bloquean. |
| `installation.no_previous_version` | 409 | There is no earlier version to roll back to. | No hay una versión anterior a la que volver. |
| `installation.verification_failed` | 409 | This installation's definitions failed their signature check and will not run. | Las definiciones de esta instalación no pasaron la verificación de firma y no se ejecutarán. |

## 6. The fake

`FakeTemplates`: in-memory catalogue, installations and updates using the real kernel verifier and manifest schemas with a test root key, and trust from a supplied `FakeTools` (M05's `set_trust`); `make_item_conflict(installation_id, item)` to exercise blocked updates; `verify_for_run` fails with `installation.verification_failed` for digests marked tampered; `fail_next(operation, code)` for any code above or `auth.forbidden`.

## 7. Contract tests (listed; detail at phase 5 start)

`test_install_shows_permissions_before_creating_anything`, `test_install_refuses_each_unsafe_entry_kind`, `test_install_refuses_unapproved_publisher`, `test_install_refuses_revoked_key`, `test_install_refuses_each_binding_mismatch`, `test_install_refuses_unmet_requires`, `test_update_keeps_settings_and_connections`, `test_update_with_buyer_edit_stays_pending_with_blockers`, `test_update_needing_missing_setting_stays_pending`, `test_automatic_update_is_audited_as_publisher`, `test_rollback_restores_previous_parts_and_settings`, `test_uninstall_ends_publisher_access_at_once`, `test_publisher_cannot_set_buyer_managed_setting`, `test_publisher_sees_only_its_installations`, `test_export_refuses_secret_values`, `test_exported_bundle_verifies_on_clean_host`, `test_verify_for_run_refuses_changed_byte`, `test_buyer_edited_item_runs_as_tenant_own`, `test_private_template_hidden_from_other_tenants`, `test_catalogue_lists_only_approved_publishers`, `test_upgrade_check_reports_unmet_requires`, `test_trust_policy_read_from_m05`, `test_catalogue_entry_written_only_from_publishers_own_version_row`, `test_first_install_into_buyer_uses_installation_id_from_m02`, `test_binding_refused_for_unknown_provider_or_unserved_runner_label`, `test_restored_tenant_installations_active_again`, `test_job_credential_admitted_only_on_listed_tables`, `test_template_errors_have_en_and_es`.

## 8. Phase

| Phase | Delivers |
|---|---|
| 0 (now) | This draft. |
| 5 | Full contract, then everything above: templates, bundles, signing, catalogue (curated), installations, updates, rollback, export, Git/OCI, Buyers view, app-runtime mode. Exit checks: a template update reaches an installation without losing its settings; the same app, exported as a signed bundle, runs on a clean host in app-runtime mode with no connection to the builder. |

## Handed to other contracts

- **Creating buyer tenants, the parent/child link, support grants, delegation tokens**: M02.
- **The publisher's signing key and `sign`**: M03 (ADR 0018: the key never leaves the vault).
- **Verifying extension packages**: M05, with the same kernel verifier.
- **Entry points (webhooks, API) of installed workflows**: M11; this module only lists them.
- **Health counts for the Buyers view across buyers**: M02's/M01's `oaf_fleet` path (ADR 0014 *fleet view*), which this module reads.
- **The per-buyer OAuth app**: M05 (`oauth_apps.installation_id`).
- **The trust policy** (approved publishers, pinned roots, revocation lists, their operator endpoints): M05 (ruling R15).

## Open questions

3. **Migrations** in a bundle (ADR 0018 `migrations`): their language and who runs them are not specified.
4. **JSON Schema of `manifestVersion` 1** — phase 5 task 7b with M06 and M08's definition formats (ADR 0018).
5. **Git-native export of settings**: which settings are exported and how bindings are expressed in the checkout (6.12) for the phase 6 rebuild check.
6. **Revocation reach to standalone installs** is a stated limit (ADR 0018), not closed here.

Owners: 3, 4, 5, 6 — M14 at phase 5 start.

**Resolved in the cross-check (2026-10-29):** trust policy in phases 3–4 (was OQ 1) and who approves
publishers and pins roots (was OQ 2) — ruling R15: M05 owns them from phase 3, behind operator sessions
checked by `M01.require_operator`.

**Resolved in fix round 1 (2026-10-29):** the provider and runner-label edges of installation bindings
(`M04.get_provider`, `M10.check_runner_labels`); the catalogue write definer
(`oaf.publish_catalogue_entry`); event consumers' credentials; `tenancy.tenant.restored`.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A41 (`oaf.mint_install_delegation`, through `M02.issue_install_delegation`), A76 and A77
  (M14's own `read_outbox` and `enqueue_event_job`; it consumes M05's and M09's, R38), A83 (`oaf.publish_catalogue_entry(uuid)`), A90
  (`m14_templates.on_tenant_lifecycle(uuid)`).
- **C:** C5 (tables admitting `job`), C14 (the trust policy is M05's, R15), C35 (a publisher's first
  install uses a parent-link install delegation), C48 (the event-consumer rule); fix round 2: C53
  (per-module event definers).
