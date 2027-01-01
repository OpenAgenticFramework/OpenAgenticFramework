# M03 — Vault

## Header

| | |
|---|---|
| **Module** | M03 Vault (`area:vault`) |
| **Status** | Full (phase 0, 2026-10-29) |
| **Repository** | `oaf-api` (design 8.5). **M3 code runs only in `oaf-api`** (ruling R23): the reader library of ADR 0006 rule 7 ("M3 code in the caller unwraps it") runs for M13 and M18, which are in-process modules of `oaf-api`; every other process — `oaf-auth` (sign-in client secrets, R4; TOTP seeds; a sign-up's tenant key), `oaf-triggers`, `oaf-runner`, `oaf-orchestrator` — reaches M3 through ADR 0020 internal calls, so **the master key is never in `oaf-auth`** or any process but `oaf-api`. Contract in `oaf-kernel` |
| **Owning phase** | 1 (design 8.1, 9; phase 1 plan Task 6) |
| **Design sections** | 6.3; 6.2 (secrets in the installation scope; deletion destroys the key); 6.15 steps 3 and backup |
| **ADRs implemented** | rulings R21 (cross-tenant key lifecycle) and R22 (brokered provider keys); 0016 (the whole scheme); 0006 rules 5, 7, 9, 10 and A3, A4, A5 (file keys, installation keys and secrets); 0010 point 2 (`file_keys` inside M3, `ON DELETE RESTRICT`); 0019 (credential lookup for the broker; minted and injected ways); 0017 point 2 (runner CA, `sign_runner_certificate`); 0018 (publisher signing keys, installation root key, `sign`); 0001 rule 8 (AWS access-key-pair kind) |
| **Database schema** | `m03_vault` |
| **Rulings that bind this module** | R1, R4, R5, R6, R10, R15, R17, R21, R22, R23, R24, R27, R37, R38, T11, T12, T13, T15, T16, T17 — the 20 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

- `M01.authorize` — every endpoint; for a run credential, that the connection is bound to the run
  (`connection.use`, 6.1).
- `M01.require_operator` — master-key, backup and installation-secret endpoints.
- `M13.record_audit` — every change and **every secret read** (6.3, 6.13), with the service identity
  and the reason.
- `M05.get_connection` — for a run's request by connection: which secret handle, and whether a tenant
  admin marked it "enters the box" (`enters_box`).
- `M05.mint_spec` — the mint recipe (OAuth token endpoint, GitHub App, cloud role) for way 2.
- `M04.get_provider_secret_handle` — for the broker's provider-key lookup (ruling R22): which secret
  holds a provider's key. M3 checks the run's `providers` scope before calling it.
- `M01.run_scope` — the run's recorded scope (`providers`, `bound_connection_ids`) for
  `credential_for_broker_provider` (fix round 2, ruling R37): an internal call under the run's own
  credential (in-process in `oaf-api`), so **M3 never reads `m01_identity.run_scopes`**.
- `M13.record_installation_audit` — master-key, backup and installation-secret actions, which have no
  tenant (ruling R5).

Design 8.1's "needs M2 tenants" is met the other way round: M2 calls `M03.create_tenant_key_for`,
`M03.destroy_tenant_keys_for` (another tenant, ruling R21), `M03.create_tenant_key` and
`M03.destroy_tenant_keys` (a tenant acting on itself) inside its own transactions; M3 makes no call to
M2. The `…_for` definers read the target tenant from M2's `oaf.lifecycle_ops` row (M01 section 1).

**Handed to**

- **Brokering itself** (the egress proxy, routes, header strip-then-inject, the per-run cache) → M10
  (ADR 0019). M3 only answers the broker's lookup.
- **The broker token** → M1 (ruling R1).
- **Refreshing OAuth tokens and testing connections** → M5 (6.3 table); **testing provider keys** → M4;
  **watchers** and **inbound webhook signing** → M11; **outbound webhook signing** → M12 (ruling R4);
  **email delivery** → M13; **the bucket credential** → M18; **sign-in client secrets** → M1 (ruling
  R4). Each uses a secret through this contract's `use_secret` or the installation reader.
- **The master-key backup warning on screen** → M13 platform health (design 8.1: "M3 and M13"); M3
  computes it (`vault_health`).
- **The setup screen's master-key step and the backup/restore commands** → M17; M3 offers the
  operations they call.
- **"Connection needs attention"** as an alert → M13 (consumes `vault.secret.mint_failed`).
- **The log masking filter's package** is not decided (rules Gap 9); M3 supplies the filter's design
  (ADR 0016 point 9) and its tests.

## 1. Owns

All in `m03_vault`. **Nothing else in the platform holds a key or a wrapped key** (ADR 0016
Consequences); M18 holds file-key handles only.

| Table / storage | Key | RLS | Notes |
|---|---|---|---|
| `master_keys` | `key_id` (`mk-` + 12 lowercase hex) | installation; no tenant role privilege | `state` (`pending` / `active` / `retired` / `destroyed`), `activated_at`, `retired_at`, `backup_confirmed_at`, `destroyed_at`, `rotation_due_at` (= `activated_at` + P, ADR 0016 point 6), `key_check` (`bytea`, NULL or exactly 32 bytes: HMAC-SHA256 under the master key over the label `oaf master key check v1\0` (the 23 bytes `oaf master key check v1` and a NUL) and the key id, recorded at creation by A111 and A112; a commitment to the key, never key material; NULL for a hosted KMS key and for a key created before this revision) (amended 2026-11-05, oaf-api#118, PR #280) (ADR 0016 point 1) |
| `vault_state` | `id = 1` (singleton) | installation | `active_key_id`, `active_installation_key_version`, `kms` (`boolean NOT NULL`: hosted KMS or local file; set once by `m03_vault.create_initial_master_key`, never updated — amended 2026-11-01); the row the wrap and activation locks are taken on (ADR 0016 point 3b; ADR 0006 A4) |
| `tenant_keys` | `(tenant_id, key_version)` | yes; admits `job` (below) | `master_key_id`, `wrapped_dek`, `encryptions` (block-allocated counter, rotated well before 2^32) |
| `tenant_key_state` | `tenant_id` | yes; admits `job` (below) | `current_key_version` (ADR 0016 point 4) |
| `secrets` | `(tenant_id, id)` | yes; admits `job` (below) | `key_version` → `tenant_keys` **`ON DELETE RESTRICT`**, `nonce`, `ciphertext` (AAD `oaf/secret/v1 \0 tenant \0 secret \0 version`); metadata: `name`, `kind`, `description`, `created_by`, `created_at`, `last_used_at`, `last_rotated_at`, `purpose` (`general` / `webhook_signing` / `provider_key`, fix round 2, ruling R24; `provider_key` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17)) and `bound_ref` (for `webhook_signing`: the M11 webhook endpoint id it was created for; for `provider_key`: the `prv_` id of the M4 provider, with name `provider:<prv_id>`) |
| `file_keys` | `(tenant_id, file_id)` | yes; **admits `job` credentials** (ADR 0006 A2) | `key_version` → `tenant_keys` **`ON DELETE RESTRICT`**, `wrapped_key` (AAD `oaf/file-key/v1 \0 tenant \0 file \0 version`), `created_at` |
| `minted_tokens` | `(tenant_id, id)` | yes; admits `job` (below) | per run: `run_id`, `secret_id`, `kind`, `expires_at` (≤ 1 hour), `revoked_at`, the token **encrypted under the tenant key** so it can be revoked at run end |
| `secret_access_log` | `(tenant_id, id)` | yes; insert and select only; admits `job` (below) | design 8.1: who used which secret, when, why (`service_identity`, `run_id`, `reason`); feeds `last_used_at`; each entry is also an M13 audit entry |
| `installation_keys` | `key_version` | **no `tenant_id`, outside tenant RLS**; no tenant role privilege | `master_key_id`, `wrapped_dek` (AAD `{"purpose":"oaf/installation-key/v1","key_version"}`), `encryptions` (ADR 0006 rule 7) |
| `installation_key_holders` | `(owner, key_version)` | same | `owner` (`m01`, `m13`), `count`, `reported_at`; written only by `report_sealed_values` (OQ 7). `installation_keys` gains `state` (`active`, `retired`) and `retired_at` |
| `installation_secrets` | `id` | same | `key_version` → `installation_keys` **`ON DELETE RESTRICT`**, `nonce`, `ciphertext` (AAD `oaf/installation-secret/v1 \0 secret \0 version`), `name`, `purpose` (`email_delivery`, `object_storage`, `sign_in_provider`, `runner_ca`, `installation_root_key`, …) |
| `outbox` | `id` | tenant and installation | this module's events (ruling R10) |
| `publisher_keys` | `(tenant_id, key_id, version)` | yes; admits `job` (below) | Ed25519 signing keys per publisher tenant (ADR 0018): private half stored like a secret, `public_key`, `created_at`, `revoked_at`. Destroyed with the tenant key |
| **Master-key file** | — | — | self-hosted: its own volume, outside the database volume and the backup set, owner the service user, mode `0600`, directory `0700` (ADR 0016 point 10). Hosted: a KMS key; key material never leaves the KMS (point 8) |
| **Sealed backup files** | `<key_id>.sealed` | — | self-hosted (fix round 1): the sealed backup the operator uploaded at `confirmMasterKeyBackup`, once it unsealed and matched, kept on the **master-key volume** beside the key file (mode `0600`), never in the database; `sealed_backups_for_backup_command` reads them; deleted when the key is destroyed. Hosted: none (the KMS holds the key) |
| **In memory** | — | — | the data-key cache (short TTL; bounds KMS calls; delays rotation and deletion by at most the TTL, point 8); the masking filter's keyed-hash index (no plaintext, entries expire, point 9) |

**Tables that admit `job` credentials** (ADR 0006 A2 as extended by the job-credential ruling: each
module lists the tables its jobs need, each by a pinned policy change, never by widening
`current_scope_all()`): `file_keys` (M18 sweeps, already ruled); `secrets`, `secret_access_log`,
`tenant_keys`, `tenant_key_state` (`secrets`' job policy also requires, for a bound `job` credential, that the
row is one of its `bound_scope` handles — the database, not only `authorize`, confines the OAuth
callback's credential; minor m3-2) (`use_secret` for watcher polls, OAuth refreshes, webhook deliveries and
signature checks, R6); `minted_tokens`, `publisher_keys` (scheduled `rotate_tenant_key`, which
re-encrypts them). README C30 carries the amendment.

**Database functions:** `oaf.read_installation_secret(uuid)` (semantic owner M3, migrated in M1's
`oaf` schema; owned by a minimal `NOLOGIN` role, **`oaf_installation_secret_reader`**, with `SELECT` on `installation_keys` and
`installation_secrets` only (and `EXECUTE` on `oaf.current_credential_is_operator()`, for A142, which it also owns, with the `USAGE` on the `oaf` schema that makes that `EXECUTE` callable; ruled 2026-11-03 (security check); the `USAGE` accepted 2026-11-05, oaf-api#226, PR #270); executable by the M18 and M13 service roles (ADR 0006 A3), **not by
`oaf_auth`** (ruling R23: `oaf-auth` asks M3 through an internal call)); `oaf.read_installation_key(int)`
(fix round 1: the wrapped installation data key of one version, for `seal_installation_value` /
`open_installation_value`; same owner; executable only by M13's service login `oaf_notify` (ADR 0006 A3),
under which M3's installation-secret code in `oaf-api` also runs — never by `oaf_app`, so no request
handler can execute it (minor m8); not by `oaf_auth`); `oaf.write_installation_secret(text, text, int, bytea, bytea)` (the write
counterpart, fix round 1: name, purpose, key version, nonce, ciphertext; executable by `oaf_app`;
refused unless `oaf.current_credential_is_operator()`, or the caller is the maintenance role for the M17
commands); `m03_vault.create_tenant_key_for(uuid, bytea, text)` and
`oaf.destroy_tenant_keys_for(uuid)` (ruling R21, section 2, *Another tenant's key*);
`m03_vault.read_webhook_signing_secret(uuid, uuid)` (fix round 2, ruling R24: reads M3's own tables
only; section 2, *Webhook signing secrets*); and **`oaf.is_sign_in_provider_secret(p_secret uuid, p_provider text) RETURNS boolean`** (A142, ruled 2026-11-03 (security check); moved from `m03_vault` to `oaf` and given the provider, accepted 2026-11-05, oaf-api#226, PR #270): `STABLE`, in the `oaf` schema, semantic owner M3 and migrated by M3's chain, owned by `oaf_installation_secret_reader` (the owner of `oaf.read_installation_secret(uuid)`), whose `SELECT` on `installation_secrets` covers it; `EXECUTE` to M1's `oaf_auth_settings_writer` only, pinned; its body refuses 42501 unless `session_user = 'oaf_app'` and `oaf.current_credential_is_operator()` (the operator route that reaches it through M1's `oaf.write_sign_in_provider`; a NULL from that check is a refusal); true exactly when a row with that id has purpose `sign_in_provider` **and the name `sign_in_provider_<p_provider>`** (the name `configureSignInProvider` stores each client secret under), false for any other purpose, a row stored for another provider, an unknown id, a NULL handle and a NULL provider, all alike; it returns no other column and never a value. It exists so that M1's A134 checks a handle without reading this module's table (R24–R38). It is in `oaf` rather than `m03_vault` because A134 is created by M1's chain and a module's SQL may call only its own schema and `oaf` definers (rules 4; ADR 0010 point 2), the shape `oaf.read_installation_secret` already has; the provider is an argument, not something A142 reports back, so the answer never tells a caller anything about a secret it did not already name. The installation-scope writes — first master key, activation, re-wraps,
installation-key rotation, backup confirmation, destruction and NULL-tenant events — go only through
the twelve `m03_vault` definers of section 2, *Installation-scope writes* (A111–A122, 2026-11-01).

## 2. Internal interface

```python
from typing import Literal, Protocol, Sequence
from datetime import datetime, timedelta
from pydantic import BaseModel, SecretStr, SecretBytes
from oaf_kernel import TenantContext, Page, PageParams

SecretKind = Literal["api_key", "username_password", "oauth_token_set", "ssh_key",
                     "certificate", "key_value", "aws_access_key"]   # 6.3; the last from ADR 0001 rule 8

class SecretValue(BaseModel):
    """One shape per kind; every field is a SecretStr; values are trimmed of surrounding
    whitespace and trailing newlines before storage (phase 1 Review Focus 3)."""
    kind: SecretKind
    fields: dict[str, SecretStr]       # e.g. {"api_key"}, {"username","password"},
                                       # {"refresh_token","access_token"}, {"private_key","passphrase"},
                                       # {"access_key_id","secret_access_key"}, free keys for key_value

class SecretMeta(BaseModel):
    id: str                            # sec_…
    name: str
    kind: SecretKind
    description: str | None
    created_by: str
    created_at: datetime
    last_used_at: datetime | None
    last_rotated_at: datetime | None

class MintedCredential(BaseModel):
    value: SecretStr
    expires_at: datetime               # at most one hour from issue (6.3 rule 2)

class FileKey(BaseModel):
    file_id: str                       # fil_… (M18's id)
    key: SecretBytes                   # plaintext data key for one object; never stored by the caller

class FileKeyHandle(BaseModel):
    file_id: str
    created_at: datetime               # never key material (ADR 0006 rule 5)

class MasterKeyInfo(BaseModel):
    key_id: str                        # mk-…
    state: Literal["pending", "active", "retired", "destroyed"]
    backup_confirmed_at: datetime | None
    retired_at: datetime | None

class RotationProgress(BaseModel):
    kind: Literal["master", "tenant", "installation"]
    rows_left: int                     # rows still on the old key; skipped rows are reported, never dropped
    damaged_rows: int
    started_at: datetime

class VaultHealth(BaseModel):
    key_file_ok: bool                  # false: the vault failed closed at boot (ADR 0016 point 10)
    missing_key_id: str | None
    backup_confirmed: bool             # false: the standing warning (6.3)
    rotation: RotationProgress | None
    retired_backups_to_destroy: list[str]   # retired keys past R (ADR 0016 point 6a)
    deletion_bound_days: int           # P + R self-hosted, P + R + W hosted, for the deletion screen
    pending_signup_keys_over_5_min: int  # T13: sign-up rows still `pending_key` after 5 minutes; deleted tenants and cancelled jobs excluded (T16, T17)

class Secrets(Protocol):
    async def create_secret(self, ctx: TenantContext, name: str, value: SecretValue,
                            description: str | None = None,
                            purpose: Literal["general", "webhook_signing", "provider_key"] = "general",
                            bound_ref: str | None = None) -> SecretMeta:
        """Encrypt under the tenant's current key; never returns the value. `purpose="webhook_signing"`
        with `bound_ref` = the webhook endpoint id is how M11 stores a signing secret (ruling R24).
        `purpose="provider_key"` with `bound_ref` = the `prv_` id and name `provider:<prv_id>` is how M4 stores a
        provider key (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17), but **not through this method**: `create_secret` refuses `purpose="provider_key"` with `request.validation`, and M4 creates, replaces and deletes these only through `ProviderKeySecrets` below. Every other method of this Protocol (`replace_secret_value`, `delete_secret`, `get_secret_meta`, `update_secret_meta`, `list_secrets`) treats a `provider_key` secret as absent, `vault.secret_not_found` and never listed, for every caller including M4, enforced in M3's service layer, not only in its routes (ruled 2026-11-03 (run-ahead), kernel review, OpenAgenticFramework/oaf-kernel#74)."""

    async def replace_secret_value(self, ctx: TenantContext, secret_id: str,
                                   value: SecretValue) -> SecretMeta:
        """Rotate a secret's value; recorded as 'secret X changed' (6.3)."""

    async def update_secret_meta(self, ctx: TenantContext, secret_id: str, *, name: str | None = None,
                                 description: str | None = None) -> SecretMeta:
        """Rename or describe; the value is untouched."""

    async def delete_secret(self, ctx: TenantContext, secret_id: str) -> None:
        """Delete the ciphertext row."""

    async def get_secret_meta(self, ctx: TenantContext, secret_id: str) -> SecretMeta:
        """Name, kind, creator, last used, last rotated; never the value."""

    async def list_secrets(self, ctx: TenantContext, params: PageParams) -> Page[SecretMeta]:
        """Metadata only."""

class ProviderKeySecrets(Protocol):
    """M4's in-process door to its own `provider_key` secrets (ruled 2026-11-03 (run-ahead),
    OpenAgenticFramework/oaf-kernel#74), bound to a module identity like `SecretUse`. Admitted only for caller
    module M4; any other module answers `vault.service_not_allowed`. It reaches `provider_key` secrets and no
    others (`vault.secret_not_found` on any other purpose). Audited and evented like the public operations it
    stands in for. In process only (`oaf-api`, M4); kinds `session` and `api_key` (the provider routes' own);
    mutating, idempotent through the calling route's key; errors `vault.service_not_allowed`, `vault.secret_not_found`,
    `vault.unavailable`, and `vault.secret_name_taken` for a second key on one provider. `FakeVault` implements it in
    phase 1. Inside `oaf-api` the module identity is a code-path label (this contract calls module identity an audit label, not a security boundary), so "M4 only"
    holds structurally against other processes and by review of `oaf-api`'s own call sites."""
    async def create_provider_key_secret(self, ctx: TenantContext, provider_id: str,
                                         value: SecretValue) -> SecretMeta:
        """Stores `value` as purpose `provider_key`, `bound_ref` = `provider_id` (a `prv_` id, else `request.validation`), named `provider:<provider_id>`."""
    async def replace_provider_key_secret(self, ctx: TenantContext, secret_id: str,
                                          value: SecretValue) -> SecretMeta: ...
    async def delete_provider_key_secret(self, ctx: TenantContext, secret_id: str) -> None: ...

class ChatAdapterSecrets(Protocol):
    """M13's in-process door to its own `chat_adapter` secrets (phase 4, P4S-31; oaf-kernel#199), the shape of
    `ProviderKeySecrets`: bound to a module identity, admitted only for caller module M13 (any other module
    answers `vault.service_not_allowed`), reaching `chat_adapter` secrets and no others
    (`vault.secret_not_found` on any other purpose). Audited and evented like the public operations it stands
    in for. In process only (`oaf-api`, M13); kinds `session` and `api_key` (`configureMattermostAdapter`'s
    own); errors `vault.service_not_allowed`, `vault.secret_not_found`, `vault.unavailable`,
    `vault.secret_name_taken`. M13 reads the value per delivery with `use_secret(…, reason="chat_delivery")`,
    which admits `chat_adapter` for M13 only."""
    async def create_chat_adapter_secret(self, ctx: TenantContext, adapter: Literal["mattermost"],
                                         value: SecretValue) -> SecretMeta:
        """Stores `value` as purpose `chat_adapter`, `bound_ref` = `adapter`, named `chat_adapter:<adapter>`
        (the prefix reserved, so no other operation can create that name)."""
    async def delete_chat_adapter_secret(self, ctx: TenantContext, secret_id: str) -> None:
        """Deletes it; a server URL change deletes the old token in the same change (M13)."""

class SecretUse(Protocol):
    async def use_secret(self, ctx: TenantContext, secret_id: str, reason: str) -> SecretValue:
        """Outside a run, for the named modules only (M4, M5, M11, M12, M13; 6.3 and ruling R4); audited
        with the module identity and reason (e.g. `connection_test`, `oauth_refresh`, `mcp_import`,
        `watcher_poll`, `webhook_delivery`, `key_test`, `email_delivery`, `oauth_exchange`); the plaintext lives only in the
        caller's memory for one operation. The module identity is bound when the module's client is built
        (see below)."""

class RunCredentials(Protocol):
    async def credential_for_broker(self, ctx: TenantContext, connection_id: str) -> SecretValue:
        """Way 1: the broker (M10) adds it on the way out; ctx is the run's credential; audited per run."""

    async def credential_for_broker_provider(self, ctx: TenantContext, run_id: str,
                                             provider_id: str) -> SecretValue:
        """Ruling R22: an LLM provider's key for the broker. ctx is the run's credential and `run_id` must
        be its own run; reads the run's scope with M01.run_scope (ruling R37) and refuses a provider not
        in RunScope.providers (vault.provider_not_bound_to_run); finds the secret through
        M04.get_provider_secret_handle;
        audited per run with the provider id. Called per request (cache per ADR 0019)."""

    async def mint_for_run(self, ctx: TenantContext, connection_id: str) -> MintedCredential:
        """Way 2: a short-lived token scoped to the least the run needs, ≤ 1 hour (6.3)."""

    async def injection_for_run(self, ctx: TenantContext, connection_id: str, *,
                                on_remote_runner: bool) -> SecretValue:
        """Way 3: only for a connection marked 'enters the box'; never for a remote runner (ADR 0017)."""

    async def revoke_minted_for_run(self, ctx: TenantContext, run_id: str) -> None:
        """At run end: revoke every token minted for the run where the service allows it."""

class TenantKeys(Protocol):
    async def create_tenant_key(self, ctx: TenantContext) -> None:
        """A tenant acting on itself (M2's restore_current_tenant): a new current version wrapped under the
        active master key. Never for another tenant (ruling R21)."""

    async def destroy_tenant_keys(self, ctx: TenantContext) -> None:
        """A tenant deleting itself (M2's delete_current_tenant, in-process, joins it): secrets, file keys,
        minted tokens, publisher keys and every key version, in that transaction (ADR 0016 point 5)."""

    async def create_tenant_key_for(self, ctx: TenantContext | None, lifecycle_id: str) -> None:
        """Ruling R21: M2 in oaf-api, in a tenant-creation transaction (first admin, a buyer): wraps a new
        data key and stores version 1 through m03_vault.create_tenant_key_for, which reads the target
        tenant from the oaf.lifecycle_ops row (op `create`, this transaction), never from ctx or an
        argument, and refuses a target that already has any key version (minor m6). Sign-up (oaf-auth)
        uses create_tenant_key_for_signup instead (rulings R23, T11)."""

    async def create_tenant_key_for_signup(self, lifecycle_id: str) -> Literal["created", "already_created"]:
        """Rulings R23, T11, T12, T13. Creates a signed-up tenant's first key, keyed on its `create`
        lifecycle row (by `signup`), never on a tenant id. Reached two ways, both under M3's own service
        login `oaf_vault_service` in oaf-api: (1) **durably**, by M3's key worker, which consumes the
        `create_tenant_key` job the sign-up transaction enqueued (oaf.enqueue_signup_key_job) and retries
        with back-off; (2) as a fast path, by an ADR 0020 internal call from oaf-auth right after the
        sign-up commits. Either way it generates and wraps the key under the active master key with the
        tenant-key AAD and stores it through m03_vault.create_signup_tenant_key, which locks the lifecycle
        row FOR UPDATE, accepts only a row in key state `pending_key`, marks it `key_created` in the same
        transaction (single use), and refuses a tenant whose state is `deleted`. A row already
        `key_created`, or a tenant that already has a key version, returns `already_created` — never an
        error and never a raw unique-key violation — so the job and the fast path racing each other both
        end cleanly (T16). Audited in the installation
        stream; the internal listener refuses this operation to every service identity but oaf-auth."""

    async def destroy_tenant_keys_for(self, ctx: TenantContext, lifecycle_id: str) -> None:
        """Ruling R21: as destroy_tenant_keys, for the tenant named by the oaf.lifecycle_ops row (op
        `delete`, this transaction); refuses a target equal to the caller's derived tenant, so a publisher
        can never destroy its own keys through a buyer operation. Called inside M2's
        m02_tenancy.delete_buyer_tenant."""

    async def rotate_tenant_key(self, ctx: TenantContext) -> RotationProgress:
        """New version, then re-encrypt secrets, minted tokens and publisher keys and re-wrap file keys,
        one row per transaction; delete the old version when nothing references it."""

class WrappedTenantKey(BaseModel):
    master_key_id: str                 # mk-…, the active key at wrap time
    wrapped_dek: bytes                 # opaque to the caller; AAD binds tenant id and version 1

class WebhookSigning(Protocol):
    async def verify_webhook_signature(self, secret_id: str, endpoint_id: str,
                                       algorithm: Literal["hmac-sha256"], message: bytes,
                                       signature: bytes) -> bool:
        """Fix round 2 (ruling R24; replaces fix round 1's webhook_signing_secret): ADR 0020 internal call
        from oaf-triggers only, with no credential (the webhook has none yet). `secret_id` is the M3
        handle M11 keeps on its endpoint row and `endpoint_id` that row's id, both as
        oaf.resolve_webhook_endpoint returned them. M3 reads the secret by handle through
        m03_vault.read_webhook_signing_secret(secret_id, endpoint_id), which reads **M3's own tables
        only** and returns nothing unless the secret's purpose is `webhook_signing` and its `bound_ref`
        is that endpoint id. M3 computes and compares the MAC in constant time and returns only
        true/false: **the secret never leaves M3**, so a forged handle yields at most a yes/no for
        another endpoint's secret. Audited with reason `webhook_signature`."""

class FileKeys(Protocol):
    async def create_file_key(self, ctx: TenantContext, file_id: str) -> FileKey:
        """M18, before writing bytes: a new random data key for one object, wrapped and stored."""

    async def unwrap_file_key(self, ctx: TenantContext, file_id: str) -> FileKey:
        """M18, to read: refuses another tenant's file (the row is invisible under RLS)."""

    async def delete_file_key(self, ctx: TenantContext, file_id: str) -> None:
        """M18's sweeper, after the grace."""

    async def list_file_keys(self, ctx: TenantContext, created_before: datetime,
                             params: PageParams) -> Page[FileKeyHandle]:
        """M18's reconciliation: ids and creation times only."""

class InstallationSecrets(Protocol):
    async def store_installation_secret(self, ctx: TenantContext | None, name: str, purpose: str,
                                        value: SecretValue) -> str:
        """Operator settings (ctx: the operator's session) and the M17 commands (no ctx): encrypt under the
        installation key; written through oaf.write_installation_secret."""

    async def read_installation_secret(self, secret_id: str) -> SecretValue:
        """In oaf-api only (ruling R23): calls oaf.read_installation_secret, unwraps, audits. M13 and M18
        call it in-process; oaf-auth calls it through an ADR 0020 internal call, answered only for a
        secret of purpose `sign_in_provider`."""

    async def seal_installation_value(self, purpose: Literal["totp_seed", "email_link"], context: str,
                                      value: SecretBytes) -> bytes:
        """Fix round 1: seal a small value under the current installation key (AES-GCM, AAD
        `oaf/installation-value/v1 \0 purpose \0 context \0 version`); the blob names its key version.
        For M1's TOTP seeds (context: user id) and M13's queued email link tokens (context: email id).
        In oaf-api only (ruling R23): oaf-auth seals and opens through an ADR 0020 internal call, answered
        only for purpose `totp_seed`."""

    async def open_installation_value(self, purpose: Literal["totp_seed", "email_link"], context: str,
                                      sealed: bytes) -> SecretBytes:
        """Open a sealed value; a blob moved to another purpose or context does not open."""

    async def rotate_installation_key(self, ctx: TenantContext | None) -> RotationProgress:
        """Fix round 1: a new installation-key version (vault_state FOR UPDATE), then re-encrypt every
        installation secret one row per transaction; the old version becomes `retired` and is destroyed
        only by destroy_retired_installation_key (OQ 7). Operator, or the master-rotation job under M3's
        service login `oaf_vault_service` (amended 2026-11-01; *Installation-scope writes*). The version move
        is `m03_vault.begin_installation_key_rotation`; the re-encryption runs under `oaf_vault_service` only."""

    async def report_sealed_values(self, owner: Literal["m01", "m13"],
                                   counts: dict[int, int]) -> None:
        """OQ 7: an owner of sealed installation values reports how many it still holds per key version
        (`{key_version: count}`; a version it holds none of may be omitted, which means 0). Replaces that
        owner's previous report. M1 calls it after re-sealing TOTP seeds, M13 after its link sweep; both
        from their scheduled job. M3 never reads the owners' tables."""

    async def destroy_retired_installation_key(self, ctx: TenantContext | None,
                                               key_version: int) -> None:
        """OQ 7: destroy a retired installation-key version. Refused with vault.destroy_condition_not_met
        unless (a) no installation secret references it, and (b) **both** owners have reported after the
        rotation that retired it, with a count of 0 for it; the details name each owner still pending
        and its count. The active version is refused the same way. Operator, or the maintenance job."""

class MasterKeys(Protocol):
    async def create_initial_master_key(self, ctx: TenantContext | None = None, *,
                                        setup_token_hash: SecretStr | None = None) -> MasterKeyInfo:
        """M17 first run, only on an install with no master key and no secrets; also creates
        installation key version 1 (ADR 0006 rule 7). Never called automatically at boot. Called by
        M17's createFirstAdmin with `setup_token_hash`, before two-factor enrolment needs the
        installation key to seal the TOTP seed (amended 2026-11-05, oaf-api#242). Amended
        2026-11-01: exactly one of `ctx` (the operator's session, as M17's createMasterKey sends it) or
        `setup_token_hash` (sha256 of a valid setup token) is given, and is checked again inside
        `m03_vault.create_initial_master_key`; neither is `auth.operator_required`."""

    async def export_sealed_backup(self, ctx: TenantContext, key_id: str,
                                   passphrase: SecretStr) -> bytes:
        """The master key sealed under the operator's passphrase (scrypt, AES-256-GCM)."""

    async def confirm_backup(self, ctx: TenantContext, sealed: bytes,
                             passphrase: SecretStr) -> MasterKeyInfo:
        """Confirmed only when the uploaded backup unseals and matches; key id validated first."""

    async def restore_from_backup(self, sealed: bytes, passphrase: SecretStr) -> MasterKeyInfo:
        """M17's restore command: import a sealed key; key id validated before any path use. Amended 2026-11-05,
        oaf-api#118, PR #280: the unsealed bytes are authenticated against the key's recorded `key_check`
        (A155) and refused `vault.backup_invalid` on a mismatch, before anything is written. A key with no
        check is restored only over an identical key file already on the volume, never into a gap. A key file
        already on the volume is never replaced; one that is not a readable 32-byte key, or that holds a
        different key than a backup which passes the check, raises `KeyFileDamaged` naming `<key_id>.key`.
        The backup command raises `SealedBackupUnreadable` naming the file when a confirmed key's sealed
        file is missing, unopenable, a symlink, not regular, oversized or without the sealed prefix, and
        returns no set. Both are exceptions on M17-command paths with no route: no new section 5 code."""

    async def start_master_rotation(self, ctx: TenantContext | None) -> RotationProgress:
        """Create, distribute, activate, then re-wrap tenant and installation keys (point 3). ctx is the
        operator's session, or None for the scheduled rotation below. Amended 2026-11-01: registration and
        activation run under ctx (operator) or `oaf_vault_service` (scheduled); the re-wrap pass always runs
        under `oaf_vault_service`, started at once in the background and resumed by every scheduled run
        while rows remain on a non-active key (*Installation-scope writes*)."""

    async def run_scheduled_master_rotation(self) -> RotationProgress | None:
        """Fix round 1 (ADR 0016 point 6: rotate every P days): installation maintenance, run daily
        (amended 2026-11-01: under M3's service login `oaf_vault_service` in oaf-api, not the maintenance
        role, whose credential only the operator holds — *Installation-scope writes*); starts a rotation when the active key's rotation_due_at
        has passed and none is running; the new key's backup is then unconfirmed, so platform health warns
        until the operator confirms it (point 7). Returns None when nothing was due."""

    async def rotation_progress(self) -> RotationProgress | None:
        """Rows left on the old key, damaged rows."""

    async def destroy_retired_master_key(self, ctx: TenantContext, key_id: str) -> MasterKeyInfo:
        """Only when the full condition of ADR 0016 point 3a holds; otherwise says which part fails."""

    async def sealed_backups_for_backup_command(self) -> list[bytes]:
        """M17's backup command: the sealed backup files on the master-key volume (stored at confirmation)
        of every key still within retention, never one past R."""

    async def vault_health(self) -> VaultHealth:
        """For M13 platform health and the deletion screen."""

class Signing(Protocol):
    async def ensure_publisher_key(self, ctx: TenantContext) -> tuple[str, bytes]:
        """M14, at a tenant's first publish: (key_id, public key); the private half never leaves M3."""

    async def sign(self, ctx: TenantContext, scope: Literal["publisher", "installation_root"],
                   key_id: str, digest: bytes) -> bytes:
        """ADR 0018 `sign(scope, keyId, digest)`; only for a user allowed to publish; audited."""

    async def installation_root_public_key(self) -> tuple[str, bytes]:
        """ADR 0018: (key_id, public key) of the installation root, for pinning and the trust policy;
        the private half never leaves M3. Certificates and revocation lists are signed with
        `sign(scope="installation_root", …)`."""

    async def sign_runner_certificate(self, csr: bytes, runner_id: str) -> bytes:
        """ADR 0017 point 2: a 7-day client certificate `oaf-runner/<runner_id>` from the runner CA."""

    async def runner_ca_certificate(self) -> tuple[bytes, datetime]:
        """ADR 0017 point 2: the runner CA's own certificate and its `not_after`, for the gateway's
        chain check and for a runner to pin. Public by nature; the private half never leaves M3."""
```

| Operation | Callers (service identities) | Credential kinds | Idempotency key | Errors |
|---|---|---|---|---|
| `Secrets.*` | `oaf-api` (in-process: M3 endpoints, M4, M5, M12), `oaf-triggers` (M11 inbound webhook signing secrets, ruling R4) | `session`, `api_key` (never `delegation`: 6.2 "never secrets") | yes (mutating) | `vault.secret_not_found`, `vault.secret_name_taken`, `vault.invalid_secret_value`, `vault.unavailable`, `vault.tenant_key_pending` (T13) |
| `use_secret` | `oaf-api` (M4, M5, M12), `oaf-triggers` (M11), M13's process | `session`, `api_key`, `job` (watcher polls, OAuth refreshes, webhook deliveries and signature checks run as jobs, ruling R6) | no | `vault.service_not_allowed`, `vault.secret_not_found`, `vault.unavailable` |
| `credential_for_broker` | `oaf-runner` (broker) | `run` | no | `vault.not_bound_to_run`, `vault.unavailable` |
| `ProviderKeySecrets` (`create_provider_key_secret`, `replace_provider_key_secret`, `delete_provider_key_secret`; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-kernel#74) | `oaf-api` (M4 only, in process) | `session`, `api_key` | yes (the calling route's key) | `vault.service_not_allowed`, `vault.secret_not_found`, `vault.secret_name_taken`, `request.validation`, `vault.unavailable` |
| `credential_for_broker_provider` | `oaf-runner` (broker) | `run` (its own run only, R22) | no | `vault.provider_not_bound_to_run`, `auth.forbidden` (another run), `vault.secret_not_found`, `vault.unavailable` |
| `mint_for_run` | `oaf-api` (the endpoint below), `oaf-runner` (internal `VaultInternalV1.mint_for_run`, amended 2026-11-19, oaf-kernel#185: returns a secret, so no idempotency key over the listener) | `run` | yes (in process); no (internal) | `vault.not_bound_to_run`, `vault.mint_not_supported`, `vault.connection_needs_attention` |
| `revoke_minted` (amended 2026-11-19, oaf-kernel#168, #185) | `oaf-runner` (internal `VaultInternalV1.revoke_minted`: `start_box` revoking what a failed start minted) | `run` (its own run only) | yes | `auth.forbidden` (a record of another run or tenant; nothing is revoked) |
| `injection_for_run` | `oaf-runner` | `run` | no | `vault.not_injectable`, `vault.no_injection_on_remote_runner` |
| `revoke_minted_for_run` | `oaf-orchestrator` (M9, at run end) | `run` | yes | — |
| `create_tenant_key`, `destroy_tenant_keys` | `oaf-api` (**in-process only**, inside M2's restore / self-deletion transaction) | `session` (owner; a restore session for create) | — | `vault.unavailable` |
| `create_tenant_key_for` | `oaf-api`, in-process inside M2's transaction (first admin, buyers) | none (first admin) or `session`, `api_key` (publisher); the authority is the lifecycle row | — | `vault.lifecycle_row_invalid`, `vault.unavailable` |
| `create_tenant_key_for_signup` | M3's key worker in `oaf-api` (the durable `create_tenant_key` job, T13) and `oaf-auth` (ADR 0020 internal call, fast path); both under M3's service login `oaf_vault_service` (T12) | **none** (the `pending_key` sign-up lifecycle row is the authority) | yes (single use per row; `already_created` when done, T16) | `vault.lifecycle_row_invalid` (not a `create` row by `signup`), `vault.tenant_deleted`, `vault.rotation_in_progress`, `vault.unavailable` |
| `verify_webhook_signature` | `oaf-triggers` only (ADR 0020 internal call, before any job exists; M11 I12, R24) | **none** (the secret's own `purpose` and `bound_ref` are the authority) | no | `vault.secret_not_found`, `vault.unavailable` |
| `destroy_tenant_keys_for` | called by M2's `m02_tenancy.delete_buyer_tenant` definer, in its transaction | `session`, `api_key` (publisher) | — | `vault.lifecycle_row_invalid` |
| `rotate_tenant_key` | `oaf-api`; a scheduled rotation runs as a job (ruling R6) | `session`, `api_key` (admin+), `job` | yes | `vault.rotation_in_progress` |
| `FileKeys.*` | `oaf-api` (M18, in-process) | `session`, `api_key`, `run`, `delegation`, **`job`** (sweeps, ADR 0006 A2); `file_link` for `unwrap_file_key` of its one file only (ruling R27), through `m03_vault.file_key_for_link()` (fix round 3): `file_keys`' policy does **not** admit `file_link`; this M3 definer (owner `oaf_vault_link`, `NOLOGIN BYPASSRLS`, `SELECT` on `file_keys` and `tenant_keys` only) reads the one row named by `oaf.current_file_link()` in the credential's tenant; and `create_file_key` under a `PUT` `file_link` through `m03_vault.create_file_key_for_link(integer, bytea, bytea)` (fix round 4: same owner, plus `INSERT` on `file_keys`; creates the key of that one file, refused if it already has one; takes the tenant-key version, nonce and wrapped key M3's code produced, the file still from the credential, and refuses a version that is not the tenant's newest with `vault.rotation_in_progress`, amended 2026-11-16, oaf-api#382; M3 cannot see M18's `files.status` (R24), so M18 checks its own row is `pending` before it calls, minor m4-5, Task 12; the tenant's current key is read, locked `FOR SHARE` and counted for that call through `m03_vault.current_key_for_link(integer)` (README A168, 2026-11-16, oaf-api#405), the same owner, so neither `tenant_keys` nor `tenant_key_state` admits a link) | yes (create, delete) | `vault.file_key_not_found`, `vault.file_key_exists`, `vault.unavailable`, `vault.tenant_key_pending` (T13), `vault.rotation_in_progress` (create under a link, 2026-11-16, oaf-api#382) |
| `store_installation_secret` | `oaf-api` (M1, M13, M17, M18) | `session` (operator) or none (M17 commands) | yes | `auth.operator_required`, `vault.unavailable` |
| `read_installation_secret` | `oaf-api` in-process (M13, M18); `oaf-auth` through an ADR 0020 internal call, purpose `sign_in_provider` only (rulings R4, R23) | **none** (installation scope; authority is the database role in `oaf-api`, and the service identity for `oaf-auth`) | no | `vault.secret_not_found`, `vault.service_not_allowed`, `vault.unavailable` |
| `seal_installation_value`, `open_installation_value` | `oaf-api` in-process (M13, queued email links); `oaf-auth` through an ADR 0020 internal call, purpose `totp_seed` only (M1, ruling R23) | **none** (authority is the database role executing `oaf.read_installation_key` in `oaf-api`) | no | `vault.sealed_value_invalid`, `vault.service_not_allowed`, `vault.unavailable` |
| `rotate_installation_key` | `oaf-api` (operator endpoint), the master-rotation job under `oaf_vault_service` (amended 2026-11-01) | `session` (operator) or none (`oaf_vault_service`) | yes | `vault.rotation_in_progress` |
| `report_sealed_values` | `oaf-api` in-process (M13's sweep); `oaf-auth` through an ADR 0020 internal call, owner `m01` only | none (no-tenant operation) | yes | `request.validation` |
| `destroy_retired_installation_key` | `oaf-api` (operator endpoint), the maintenance job | `session` (operator) or none (maintenance) | yes | `vault.destroy_condition_not_met`, `vault.key_not_found` |
| `run_scheduled_master_rotation` | the scheduled job in `oaf-api`, under M3's service login `oaf_vault_service` (amended 2026-11-01; was the maintenance role, R6) | none | yes | `vault.rotation_in_progress` |
| `MasterKeys.*` | `oaf-api` (operator endpoints, M13 health), the M17 commands | `session` (operator) or none (M17 commands, health) | yes (mutating) | `vault.master_key_exists`, `vault.backup_invalid`, `vault.rotation_in_progress`, `vault.destroy_condition_not_met`, `vault.key_not_found` |
| `ensure_publisher_key`, `sign` | `oaf-api` (M14; M5 for root-signed revocation lists, ruling R15) | `session`, `api_key` | yes | `vault.signing_key_not_found`, `auth.forbidden` |
| `installation_root_public_key` | `oaf-api` (M5, M14) | none (installation scope) | no | `vault.signing_key_not_found` |
| `sign_runner_certificate` | `oaf-runner` | none (scope and tenant come from the runner row M10 created, ADR 0017 point 2) | yes | `vault.signing_key_not_found`, `vault.unavailable` |
| `runner_ca_certificate` | `oaf-runner` (the gateway, at start and when the CA rotates) | none (installation scope; the certificate is public) | no | `vault.signing_key_not_found`, `vault.unavailable` |

**Module identity for `use_secret`** (design 6.3, fix round 1). M4, M5, M12 and M13 run in-process in
`oaf-api` behind **one** service identity, so the database and ADR 0020 cannot tell them apart. Each
in-process module gets its own vault client, built at startup with a declared module identity
(`vault.for_module("M4")`); `use_secret` records that identity in `secret_access_log` and the audit
entry, and refuses a module outside `{M4, M5, M11, M12, M13}`. **This is an audit label, not a security
boundary**: code in `oaf-api` could build a client with another module's name. The boundary between
processes is the ADR 0020 service identity (`oaf-triggers` for M11); 6.3's "each with its own service
identity" holds per process, not per in-process module (README C32).

**Another tenant's key** (ruling R21). `create_tenant_key_for` and `destroy_tenant_keys_for` are backed
by the definers `m03_vault.create_tenant_key_for(uuid, bytea, text)` (lifecycle id, wrapped data key,
master key id) and `oaf.destroy_tenant_keys_for(uuid)`, owned by **`oaf_vault_lifecycle`**
(`NOLOGIN BYPASSRLS`, limited by grants to `tenant_keys`, `tenant_key_state`, `secrets`, `file_keys`,
`minted_tokens`, `publisher_keys` and `SELECT` on `oaf.lifecycle_ops`; it owns these two functions and, since T12, `m03_vault.create_signup_tenant_key` only).
It also owns `m03_vault.create_signup_tenant_key(uuid, bytea, text)` (T12), executable only by M3's service
login `oaf_vault_service`. **Per table** (fix round 2, minor m1): `SELECT, INSERT, DELETE` on `tenant_keys` and `tenant_key_state`;
`DELETE` on `secrets`, `file_keys`, `minted_tokens`, `publisher_keys`; `SELECT, UPDATE` on `vault_state`
(a `FOR SHARE` row lock needs `UPDATE` as well as `SELECT` in Postgres); `SELECT` on `oaf.lifecycle_ops`, and
`UPDATE` of its `key_state` column only (T12); `SELECT` on `oaf.tenant_links` (T12);
`EXECUTE` on `oaf.current_tenant()`; nothing else.
Each reads the target tenant from the `oaf.lifecycle_ops` row, refuses a row whose `txid` is not the
current transaction's or whose `op` does not match, and `destroy_tenant_keys_for` refuses a target
equal to `oaf.current_tenant()`. The data key is generated and wrapped by M3's code (only M3 holds the
master key), so in `oaf-api` creation is a Python call inside M2's transaction; destruction is plain SQL,
so M2's definer calls `oaf.destroy_tenant_keys_for` directly. **Ruled 2026-11-03 (oaf-api#124): the
destruction definer lives in the `oaf` schema, not `m03_vault`.** A module's migration text may not name
another module's schema (ADR 0010 point 2; `oaf-lint`, and the guard's module-edge check), and calling
an `oaf` definer is the one cross-module edge both allow. So M3's own chain creates
`oaf.destroy_tenant_keys_for(uuid)` with the same owner (`oaf_vault_lifecycle`), body, checks and
`EXECUTE` grant (`oaf_tenancy` only), drops the copy in schema `m03_vault` that v0.1.0
shipped, and revokes `oaf_tenancy`'s `USAGE` on schema `m03_vault`, which only that call needed. This
is the shape `oaf.write_installation_secret` and `oaf.enqueue_signup_key_job` already have: an `oaf`
definer whose semantic owner is M3, migrated by M3. Nothing else about R21 changes: the target is still
read from the verified lifecycle row of the current transaction, and a target equal to
`oaf.current_tenant()` is still refused. The ctx-based `create_tenant_key` and
`destroy_tenant_keys` are only for a tenant acting on itself.

**Where another tenant's key change is audited** (ruled 2026-11-04, oaf-api#211's open question). The
same rule as M02's buyer deletion (section 2, *The deletion transaction*, step 3): the entry goes where
the actor holds a credential, never into the target tenant's log.

The stream follows **who the `create` lifecycle row says created the tenant** (`by`, M02 section 2),
not whether a credential happens to be present:

- **`by = 'publisher'`** (a buyer's first key, in `createBuyerTenant`): `M13.record_audit` under the
  **publisher's** credential, in the **publisher's** log, `target_kind = 'tenant'`, `target_id` = the
  buyer. The buyer's log gets no entry: the publisher holds no credential there. A `by = 'publisher'`
  row with no publisher credential in hand is refused (`vault.lifecycle_row_invalid`), never filed
  elsewhere.
- **`by = 'setup'`** (the first admin's tenant, M17): `M13.record_installation_audit` with
  `scope = 'installation'`, `target_kind = 'tenant'`, `target_id` = the new tenant, and no `tenant_id`
  (a tenant-scoped shape is refused there with `audit.scope_mismatch`).
- **`destroy_tenant_keys_for`** runs inside M2's definer (A61), so M2's "buyer deleted" entry in the
  publisher's log is its record; M3 writes no second entry.

The sign-up key's entry (`create_tenant_key_for_signup`, "audited in the installation stream" above)
is not ruled here.

In every case the entry is written on M2's transaction and commits with it or not at all.

**Sign-up's key** (ruling R23; Rulings (2026-10-29) T11, T12, T13). `oaf-auth` never holds the master key
and has **no database grant on any M3 function**; it reaches M3 only through ADR 0020 internal calls.

- **Durable.** The sign-up transaction in `oaf-auth` commits the tenant, its owner membership and its
  `create` lifecycle row (by `signup`, key state `pending_key`), and in the same transaction enqueues a
  `create_tenant_key` job through `oaf.enqueue_signup_key_job(uuid)` — keyed on that lifecycle row, no
  tenant argument. M3's key worker in `oaf-api` consumes the job and retries it with
  back-off until the key exists — it takes jobs only through its own definer
  `m03_vault.dequeue_tenant_key_job()` (`FOR UPDATE SKIP LOCKED`; returns only `create_tenant_key` jobs, as
  the lifecycle row id **and the tenant id that the definer reads from that row** — never supplied by the
  caller; mints no credential; Rulings (2026-10-29) T15, T17). The worker builds the tenant-key AAD from
  that tenant id and passes **only the row id** (with the wrapped key) to `create_signup_tenant_key`, which
  re-derives the tenant from the same row and stores the key under it; a key wrapped for any other tenant
  would never open. **`vault.tenant_deleted` is terminal**: the worker stops retrying, the next dequeue marks
  that job `cancelled`, and the health warning ignores it (T17). Never `oaf.dequeue_job()`, which
  `oaf_vault_service` is not granted; `oaf-auth` may also call `create_tenant_key_for_signup` at once as a fast
  path. A crash of `oaf-auth` or an outage of `oaf-api` after the commit delays the key; it never loses it.
- **Single use, live tenants only.** Both paths store the key through
  `m03_vault.create_signup_tenant_key(uuid, bytea, text)` (lifecycle id, wrapped data key, master key id),
  owned by `oaf_vault_lifecycle` and **executable only by M3's own service login `oaf_vault_service`** (not
  by `oaf_app` in general). It locks the lifecycle row `FOR UPDATE`, accepts only a `create` row by `signup`
  in key state `pending_key`, and marks it `key_created` in the same transaction; a row already
  `key_created` (or a tenant that already has a key) returns `already_created`, idempotently (T16); refuses a tenant whose `oaf.tenant_links.state` is `deleted` (a
  self-deletion within the grace keeps its lifecycle rows, so without this check a late retry would re-key a
  deleted tenant); and keeps the refusal of a `master_key_id` that is not `vault_state.active_key_id` read
  `FOR SHARE` (`vault.rotation_in_progress`; the job retries). `m03_vault.create_tenant_key_for` (A71)
  stays limited to a lifecycle row **of the current transaction** and has no `signup` exception.
- **Until the key exists**, every secret, file-key or minted-token write for that tenant returns the
  distinct error `vault.tenant_key_pending` (409), never `vault.unavailable`; `confirmEmailVerification`
  and `listMyMemberships` report the workspace as `setting_up` (M01). `vault_health` counts lifecycle rows
  in `pending_key` for more than 5 minutes **of tenants that are not deleted**, and platform health raises an
  operator warning on any (M13).
- **Restore before the key existed** (T16). A tenant deleted and restored before its sign-up key was
  created gets a **fresh `create_tenant_key` job** on restore (M2's `restore_current_tenant`, through
  `oaf.enqueue_signup_key_job`), keyed on the same `pending_key` row; restore does not call
  `create_tenant_key` for it, so the row and the key never disagree.
- **`oaf_vault_service`** (T15): `LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE`, owns nothing, is a
  member of no role and no role is a member of it; its only privileges are `EXECUTE` on
  `m03_vault.dequeue_tenant_key_job()` and `m03_vault.create_signup_tenant_key(uuid, bytea, text)`
  (`CONNECT` on the database aside). **Amended 2026-11-01** (*Installation-scope writes*): it also holds
  `EXECUTE` on the installation-scope definers listed there for it (A112–A119, A122) and, amended
  2026-11-02, on the vault reads A125 and A126, and, amended 2026-11-05, oaf-api#118, PR #280, on A155, and on nothing else. Its password is a per-service secret of `oaf-api` (ADR 0020 point 3
  pattern). The guard's role-attribute and membership checks list it. `m03_vault.dequeue_tenant_key_job()`
  is owned by `oaf_vault_job_owner` (`NOLOGIN`, not `BYPASSRLS`; `SELECT, DELETE` on `oaf.jobs`, `UPDATE`
  of its lease and state columns only, `SELECT` on `oaf.lifecycle_ops` and `oaf.tenant_links`; owns that one
  function, and since 2026-11-02 also A126 `m03_vault.pending_signup_key_count(interval)`, which reads
  no `oaf.jobs` row, with `EXECUTE` on A46 for its operator check). **Why those table-wide privileges are safe** (T17; the same justification as the purge owner
  role of ADR 0006 A3): `oaf.jobs` has no row-level security and no grant to any application role — it is
  reached only through definers (ADR 0014) — and this role has no login, so its privileges are reachable only
  through the body of `m03_vault.dequeue_tenant_key_job()`, which the guard pins by signature, owner and
  body, and **every statement in that body names `kind = 'create_tenant_key'`**: it leases one such job with
  `FOR UPDATE SKIP LOCKED` (a lapsed lease is retaken); marks `cancelled` any such job whose tenant is
  `deleted`; deletes (`DELETE … WHERE kind = 'create_tenant_key'`) any such job whose lifecycle row is
  already `key_created`; and returns `(lifecycle_id, tenant_id)`, the tenant read from the lifecycle row.

**Installation-scope writes** (decided by the owner 2026-11-01; oaf-api#11). The installation tables
(`master_keys`, `vault_state`, `installation_keys`, `installation_secrets`) grant no privilege to any
application role, `tenant_keys` is behind the `FORCE` tenant wall, and `outbox`'s policy admits no row
whose `tenant_id` is NULL. So every write the master key's life needs — the first master key, rotation,
re-wrapping every tenant's key, installation-key rotation, backup confirmation, destruction and the
installation-scope events — goes through the twelve `SECURITY DEFINER` functions below, and through
nothing else.

- **Owner: `oaf_vault_installation`**, a new `NOLOGIN BYPASSRLS` role that owns these twelve functions
  and nothing else. Not `oaf_vault_lifecycle`: that role's grants are fixed by fix round 2 (minor m1) to
  the tenant-key lifecycle ("nothing else"), and its A71 is reached by `oaf_app` on every tenant
  creation, so widening it to master keys and installation secrets would put both behind every lifecycle
  body. `BYPASSRLS` is needed for exactly two things: re-wrapping `tenant_keys` rows of every tenant, and
  inserting NULL-tenant `outbox` rows. **Grants, and nothing else:** `SELECT, INSERT, UPDATE` on
  `master_keys` and `vault_state`; `SELECT, INSERT, UPDATE (master_key_id, wrapped_dek, encryptions,
  state, retired_at)` on `installation_keys`; `SELECT, UPDATE (key_version, nonce, ciphertext)` on
  `installation_secrets`; `SELECT, UPDATE (master_key_id, wrapped_dek)` on `tenant_keys`; `INSERT` on
  `outbox`; `EXECUTE` on `oaf.current_credential_is_operator()` (A46) and `oaf.check_setup_token(text)`
  (A33). No `DELETE` anywhere; no privilege on `secrets`, `file_keys`, `minted_tokens`, `publisher_keys`,
  `tenant_key_state`, `secret_access_log`, `installation_key_holders`, any `oaf.*` table or any other
  schema. Migrated by M3 in `oaf-api`, handed over with the momentary grant like the other owner roles.
- **Caller classes, checked inside every body before any read** (the `EXECUTE` grants below are the
  first wall; this is the second). A body admits only the classes its row names, evaluated in this order:
  - **V** — `session_user = 'oaf_vault_service'`: M3's own service login (the scheduled rotation, the
    re-wrap and re-encryption passes, health counts). No credential is set on its connections.
  - **O** — `session_user = 'oaf_app'` **and** `oaf.current_credential_is_operator()`: an operator route,
    inside the operator's `scoped_transaction`. `M01.require_operator(recent_second_factor=True)` has
    already run in the application (A46 does not check recency, minor m11).
  - **S** — `session_user = 'oaf_app'` **and** `oaf.check_setup_token(<argument>)` is true: first run,
    with the sha256 of a valid, unused, unexpired setup token. Only A111 admits it.

  Any other caller — another login, `oaf_app` under a non-operator credential, a setup token that is not
  valid — is refused with SQLSTATE `42501` and no other effect. Domain refusals raise SQLSTATE `P0001`
  with the message set to the error code named below (M3 maps it to section 5's code); malformed
  arguments (a key id not matching `^mk-[0-9a-f]{12}$`, an empty or over-4096-byte wrapped key, an
  interval not greater than zero, a batch size outside 1–1000) are `request.validation`. **No message,
  detail or hint ever carries a wrapped key, a ciphertext, a nonce or a token hash**; a refusal names
  only key ids, versions, row counts and which condition failed. Arguments are always bound parameters;
the database keeps ADR 0014's logging rule (no `log_statement` with parameters, no parameter logging on
error) and M3 maps any unexpected database error to `platform.internal` without its detail. **Fail closed:** a missing `vault_state`
  row (no master key yet) is `vault.key_not_found` for every function but A111.
- **Locks** (ADR 0016 point 3b; ADR 0006 rule 7): every function that changes which key is active, or
  destroys one, takes `SELECT … FROM vault_state WHERE id = 1 FOR UPDATE` first; every function that
  stores a new wrap or ciphertext under the active key takes it `FOR SHARE` and refuses a target key or
  version that is no longer the active one (`vault.rotation_in_progress`), so a re-wrap can never land
  on a key that activation has just replaced.
- **Events.** The installation-scope events of section 4 are written by these bodies only, each in the
  transaction of its change, as one `outbox` row with `tenant_id` NULL and a fixed type and payload. No
  function takes an event type or payload argument.

| # | Definer (arguments) → result | `EXECUTE` | Admits | Does, in one transaction | Refuses |
|---|---|---|---|---|---|
| A111 | `m03_vault.create_initial_master_key(text, text, bytea, interval, boolean, bytea)` (setup token hash or NULL, master key id, installation key v1 wrapped under that master key, rotation period P, hosted KMS, key check (amended 2026-11-05, oaf-api#118, PR #280)) → void | `oaf_app` | O, S | in this order: `LOCK TABLE m03_vault.vault_state IN SHARE ROW EXCLUSIVE MODE` (serialises initialisers; the owner's `UPDATE` grant suffices); the emptiness check; inserts `master_keys` (`active`, `activated_at` now, `rotation_due_at` now + P, backup unconfirmed, `key_check` = the sixth argument); inserts the `vault_state` row (`id = 1`, that key, version 1, `kms` = the last argument, `NOT NULL` — a NULL argument is `request.validation` — **set once here and never updated by any function**) with `ON CONFLICT (id) DO NOTHING` as a backstop; inserts `installation_keys` version 1 (`active`, `encryptions` 0); writes `vault.master_key.activated` | `request.validation` unless the key check is exactly 32 bytes when `kms` is false and NULL when it is true (amended 2026-11-05, oaf-api#118, PR #280); `vault.master_key_exists` if any row exists in `master_keys`, `installation_keys`, `installation_secrets` or `tenant_keys` (a secret cannot exist without a tenant key), **or** if its `vault_state` insert inserted nothing — under the lock, of two concurrent calls exactly one commits and the other gets this code, never a unique-key error |
| A112 | `m03_vault.register_master_key(text, bytea)` (new key id, key check (amended 2026-11-05, oaf-api#118, PR #280)) → void | `oaf_app`, `oaf_vault_service` | O, V | `vault_state` `FOR UPDATE`; marks any earlier `pending` key `destroyed` (a pending key wraps nothing: every wrap reads `active_key_id`); inserts the new key `pending` with `key_check` = the second argument | `request.validation` unless the key check is exactly 32 bytes when `vault_state.kms` is false and NULL when it is true (amended 2026-11-05, oaf-api#118, PR #280); `vault.rotation_in_progress` while any `tenant_keys` or `installation_keys` row is on a key other than the active one; the key id already used; for V, `42501` unless the active key's `rotation_due_at` has passed |
| A113 | `m03_vault.activate_master_key(text, interval)` (the pending key id, P) → text (the retired key id) | `oaf_app`, `oaf_vault_service` | O, V | `vault_state` `FOR UPDATE`; the active key → `retired` (`retired_at` now); the pending key → `active` (`activated_at` now, `rotation_due_at` now + P); `vault_state.active_key_id` moved; writes `vault.master_key.activated` and `vault.master_key.retired`. M3 calls it only after the new key is loadable by every process (ADR 0016 point 3) | `vault.key_not_found` unless that key is `pending`; `vault.rotation_in_progress` as A112; for V, as A112 |
| A114 | `m03_vault.master_rewrap_batch(text, uuid, integer, integer)` (cursor scope, cursor tenant, cursor version, batch size) → setof `(scope, tenant_id, key_version, master_key_id, wrapped_dek)`; `STABLE` | `oaf_vault_service` | V | the next rows of `installation_keys` (scope `installation`, tenant NULL) then `tenant_keys` (scope `tenant`) whose `master_key_id` is not `vault_state.active_key_id`, ordered by the tuple `(rank, coalesce(tenant_id, nil uuid), key_version)` with rank 0 for `installation` and 1 for `tenant`, returning only rows whose tuple is strictly greater than the cursor's; the cursor is either all three NULL (from the start) or all three set (`request.validation` otherwise, and for a scope other than those two); so a skipped damaged row is passed, not re-read forever | — |
| A115 | `m03_vault.rewrap_tenant_key(uuid, integer, text, text, bytea)` (tenant, key version, old master key id, new master key id, new wrapped key) → boolean | `oaf_vault_service` | V | `vault_state` `FOR SHARE`; one `UPDATE` of `master_key_id` and `wrapped_dek` together on that row **only where `master_key_id` is still the old id**; true if a row changed, false if it had already moved or gone (not an error) | `vault.rotation_in_progress` unless the new id is `active_key_id` and differs from the old |
| A116 | `m03_vault.rewrap_installation_key(integer, text, text, bytea)` (version, old master key id, new master key id, new wrapped key) → boolean | `oaf_vault_service` | V | as A115, on `installation_keys` (ADR 0006 A4) | as A115 |
| A117 | `m03_vault.begin_installation_key_rotation(integer, bytea, text)` (new version, its wrapped key, the master key id it is wrapped under) → void | `oaf_app`, `oaf_vault_service` | O, V | `vault_state` `FOR UPDATE`; inserts the version (`active`, `encryptions` 0); the previous version → `retired` (`retired_at` now); moves `active_installation_key_version`; writes `vault.installation_key.rotated` | `request.validation` unless the version is the active one + 1 (the caller always passes it explicitly: of two concurrent rotations the loser is refused here, re-reads the version through A122 and retries; confirmed 2026-11-14, oaf-api#119, PR #355, withdrawing the earlier ruling that let a NULL version be derived); `vault.rotation_in_progress` unless the master key id is `active_key_id`, and while any `installation_secrets` row is on a version other than the active one |
| A118 | `m03_vault.installation_reencrypt_batch(uuid, integer)` (cursor secret id, batch size) → setof `(secret_id, key_version, nonce, ciphertext, row_master_key_id, row_wrapped_dek, active_version, active_master_key_id, active_wrapped_dek)`; `STABLE` | `oaf_vault_service` | V | the next `installation_secrets` rows (by id, after the cursor) not on the active version, each with its own key's wrap and the active version's wrap, so M3 can open and re-seal it | — |
| A119 | `m03_vault.reencrypt_installation_secret(uuid, integer, bytea, integer, bytea, bytea)` (secret id, old version, old nonce, new version, new nonce, new ciphertext) → boolean | `oaf_vault_service` | V | `vault_state` `FOR SHARE`; updates the row's `key_version`, `nonce` and `ciphertext` **only where its version and nonce are still the old ones** (every encryption uses a fresh nonce, so a value written since the batch read is never overwritten with the stale one), and adds 1 to the new version's `encryptions`; true if a row changed | `vault.rotation_in_progress` unless the new version is `active_installation_key_version` |
| A120 | `m03_vault.confirm_master_key_backup(text)` (key id) → timestamptz | `oaf_app` | O | sets `backup_confirmed_at` once on a `pending` or `active` key, after M3 has unsealed the uploaded backup and matched it (point 7); writes `vault.master_key_backup.confirmed` only when it set it; returns the time | `vault.key_not_found` for an unknown, `retired` or `destroyed` key |
| A121 | `m03_vault.destroy_retired_master_key(text, interval, interval)` (key id, retention R, grace G — the installation's settings, which only the operator sets) → void | `oaf_app` | O | `vault_state` `FOR UPDATE`; re-counts rows on the key under that lock; when all of ADR 0016 point 3a holds, sets it `destroyed` (`destroyed_at` now) and writes `vault.master_key.destroyed`. M3 deletes the key file and its sealed backup only after commit; on KMS it schedules the key's deletion after checking the new KMS key unwraps for every service identity (point 3a's hosted part, which the database cannot see) | `vault.key_not_found` unless the key is `retired`; `vault.destroy_condition_not_met` with a detail naming each failing part — `rows` (any `tenant_keys` or `installation_keys` row on it), `retention` (`retired_at` + R in the future), `grace` (`retired_at` + G in the future), `backup` (`vault_state.kms` is not `true` and the active key's `backup_confirmed_at` is NULL; the deployment mode is never an argument) |
| A122 | `m03_vault.rotation_counts()` → `(active_key_id, tenant_keys_off_active, installation_keys_off_active, installation_secrets_off_active, active_installation_key_version)`; `STABLE` (the last column amended 2026-11-14, oaf-api#119, PR #355, migration `0014_installation_version_read`: V has no grant on `vault_state` and must bind version + 1 into the new wrap's AAD before A117; no table grant to anyone) | `oaf_app`, `oaf_vault_service` | O, V | counts only, for `rotation_progress`, `vault_health` and `getMasterKeyRotation` (`vault_health` and `rotation_progress`, which take no ctx, run it under V) | — |

**Who calls which.** `createMasterKey` (M17, operator session) → A111 under O; a setup-token caller passes
the token's hash under S. `startMasterKeyRotation` → A112, A113 under O, then the re-wrap pass (A114–A116)
under V in the background; `run_scheduled_master_rotation` → A112, A113 and the pass, all under V.
`rotateInstallationKey` → A122 for the active version, A117 under O (or V from the master-rotation job),
then the re-encryption pass (A118, A119) under V; when secrets are still on an older version, an
interrupted pass is resumed instead of calling A117 (amended 2026-11-14, oaf-api#119, PR #355). `confirmMasterKeyBackup` → A120; `destroyRetiredMasterKey` → A121; both O only.
The re-wrap and re-encryption passes run **one row per transaction**: a row that will not unwrap is
skipped, counted in `damaged_rows`, keeps the old key alive and is passed by the cursor (ADR 0016 point 3).
`oaf_app` never executes A114–A116, A118 or A119, so no request handler reads a wrapped key or an
installation ciphertext (the reason A50 is `oaf_notify` only, minor m8).

**The one tenant argument** (ADR 0014 *Amendments* item 4): A115 takes `tenant_id`, and A114 takes one as
a paging cursor. Both are executable only by `oaf_vault_service`; A114 returns only rows off the active
key; A115 changes only `master_key_id` and `wrapped_dek` of a row that already exists and is still on the
old key — it cannot create, delete or move a row between tenants — and the tenant-key wrap's AAD binds
the tenant id and version (ADR 0016 point 2), so a key wrapped for another tenant never unwraps. Before
calling A115 or A116, M3 unwraps the new wrap and checks, in constant time, that it yields **the same
data key** the old wrap yielded; a mismatch is never stored, so a bad wrap never replaces a good one.

**Tenant key rotation** (amended 2026-11-14, oaf-api#348, built in oaf-api PR #354, migration
`m03_vault/0015_tenant_key_rotation`). Three definers owned by `oaf_owner`, which does not bypass
row-level security, so every statement in them is held to the same `FORCE`d tenant wall as `oaf_app`'s own
and none of them crosses it (precedent A4, A5, A8). Each is executable by `oaf_app` only, refuses any
other `session_user` with `42501`, and **takes no tenant argument**: the tenant is
`oaf.current_tenant()`, `42501` when there is none, and `vault.tenant_key_pending` when it has no key.
They are therefore not class V definers, and *The one tenant argument* above is still A115's alone.

| # | Definer (arguments) → result | Does | Refuses |
|---|---|---|---|
| A158 | `m03_vault.tenant_reencrypt_batch(uuid, integer)` (cursor secret id, batch size) → setof `(secret_id, key_version, nonce, ciphertext, row_master_key_id, row_wrapped_dek, current_version, current_master_key_id, current_wrapped_dek)`; `STABLE` | the next secrets of the caller's tenant, of every purpose, not on its current key version, by id after the cursor, each with its own key's wrap and the current version's | `request.validation` unless the batch size is 1–1000 |
| A159 | `m03_vault.reencrypt_tenant_secret(uuid, integer, bytea, integer, bytea, bytea)` (secret id, old version, old nonce, new version, new nonce, new ciphertext) → boolean | `tenant_key_state` `FOR SHARE`; updates the row's `key_version`, `nonce` and `ciphertext` **only where its version and nonce are still the old ones**, and adds 1 to the new version's `encryptions`; true if a row changed | `request.validation` for a NULL argument, equal versions, a nonce other than 12 bytes or an empty ciphertext; `vault.rotation_in_progress` unless the new version is the current one |
| A160 | `m03_vault.delete_tenant_key_version(integer)` (version) → void | `tenant_key_state` `FOR UPDATE`, so it waits for every write holding it `FOR SHARE`; deletes that `tenant_keys` row | `vault.key_not_found` for a version that does not exist; `vault.destroy_condition_not_met` with detail `current` for the current version and detail `secrets` while any secret is on it (A121's detail format) |

`rotate_tenant_key` runs in three steps under the caller's own credential. The version move is plain SQL
in one transaction, as `create_tenant_key` does it (active master key `FOR SHARE`, `tenant_key_state`
`FOR UPDATE`, the next version inserted and made current, `vault.tenant_key.rotated` written), so it
needs no definer. Then the re-encryption pass through A158 and A159, one row per transaction: each new
ciphertext is opened again under the new key and compared in constant time with the original plaintext
before it is stored, and a row that will not open is skipped, counted in `damaged_rows` and keeps its
version alive. Then A160 for every old version. A call that finds an older version still present resumes
that rotation instead of minting another, so at most two versions are ever in use.

**OQ 7 writes** (ruled 2026-11-01), same owner `oaf_vault_installation`, which additionally gets `SELECT, INSERT,
UPDATE` on `installation_key_holders` and `DELETE` on `installation_keys`, nothing else:

- A123 `m03_vault.report_sealed_values(text, jsonb)`: executable by `oaf_app` only. The owner argument must be
  `m01` or `m13`; the counts are `{key_version: count}` with versions that exist. It upserts one row per version
  with `reported_at = now()`. Whether `m01` may report is checked before the call, by the internal listener
  admitting only `oaf-auth`'s service identity for owner `m01` (section 2 operations table). The definer
  trusts nothing else.
- A124 `m03_vault.destroy_retired_installation_key(int)`: executable by `oaf_app` (operator credential,
  `oaf.current_credential_is_operator()`) and `oaf_vault_service` (the maintenance job). It takes `vault_state`
  `FOR UPDATE` and refuses (`vault.destroy_condition_not_met`, with details naming the owner and the pending
  count) unless the version is `retired`, is not the active one, no installation secret uses it, and every
  owner's latest report for it is 0. An unknown version is `vault.key_not_found`.

**Vault reads** (ruled 2026-11-02, oaf-api#118). `vault_health`, `confirm_backup`'s `MasterKeyInfo` and
`getVaultStatus` need each master key's state, and `vault_health` needs the count of sign-up keys still
pending; no login can read `master_keys`, `oaf.lifecycle_ops` or `oaf.tenant_links`, so two `STABLE`
definers answer them, each checking its caller first as above:

- A125 `m03_vault.master_key_status(text)` (setup token hash or NULL) → setof `(key_id, state,
  created_at, backup_confirmed_at, retired_at)`: owner `oaf_vault_installation`, whose `SELECT` on
  `master_keys` already covers it (nothing is added to its grants); executable by `oaf_app` and
  `oaf_vault_service`. Admits V, O and S, with S checked exactly as A111 checks it (only when the
  argument is non-NULL; M17's setup step reads the first key's backup state under its token). It returns
  those five columns of every key and nothing else: never a wrapped key, a key file or a token hash.
  The argument exists only for the S check; the ruling's shape `master_key_status()` has no other way to
  present a token.
- A126 `m03_vault.pending_signup_key_count(interval)` → integer: owner `oaf_vault_job_owner`, whose
  `SELECT` on `oaf.lifecycle_ops` and `oaf.tenant_links` (A108) already covers the columns it reads; it
  additionally gets `EXECUTE` on `oaf.current_credential_is_operator()` (A46). Executable by `oaf_app`
  and `oaf_vault_service`; admits V and O. The count of `create` lifecycle rows by `signup` still in key
  state `pending_key` whose `created_at` is older than now minus the interval, excluding tenants whose
  `oaf.tenant_links.state` is `deleted` (T16, T17: a deleted tenant's job is cancelled and not counted).
  An interval not greater than zero is `request.validation`. It returns one integer, never a tenant or
  lifecycle id, and reads no `oaf.jobs` row.

`vault_health` runs both under V; `getVaultStatus` runs A125 under O.

A155 `m03_vault.master_key_check(text)` (key id) → bytea (amended 2026-11-05, oaf-api#118, PR #280): owner `oaf_vault_installation`, whose
`SELECT` on `master_keys` covers it; `STABLE`; executable by `oaf_vault_service` only (class V, no operator or
setup-token path). It returns the `key_check` recorded for that key, or NULL when the key has none (hosted, or
created before this revision) and `vault.key_not_found` for an unknown key id. It returns the check only,
never a wrapped key or key material. Restore compares it with the check recomputed from the uploaded bytes.

`restore_from_backup` (M17's restore command) writes the key file only; it reads the stored key check through A155 (amended 2026-11-05, oaf-api#118, PR #280) and changes no row.

**Webhook signing secrets** (fix round 1; M11 I12; ruling R4; **changed in fix round 2, ruling R24**). An
inbound webhook's signature is checked before any job or credential exists. M11 keeps only the secret's
M3 handle on its endpoint row; `oaf.resolve_webhook_endpoint` (M11's definer) has already refused an
unknown or disabled endpoint and a suspended or deleted tenant, and returns the handle. `oaf-triggers`
then calls `verify_webhook_signature(secret_id, endpoint_id, …)` over the internal listener with its
service identity and no credential. M3 reads the secret through
`m03_vault.read_webhook_signing_secret(uuid, uuid)`, a definer executable only by `oaf-api`'s role and
owned by `oaf_vault_webhook` (`NOLOGIN BYPASSRLS`, `SELECT` on `m03_vault.secrets` and `tenant_keys`
only; **no grant on any other module's table**): it returns that one ciphertext with its wrapped key only
when the secret's `purpose` is `webhook_signing` and its `bound_ref` equals the endpoint id, else nothing
(`vault.secret_not_found`). M3 unwraps, checks the MAC, audits (reason `webhook_signature`, service
`oaf-triggers`) and answers true or false; the plaintext never leaves M3.

**The runner CA** (ADR 0017 point 2; glue#42). The CA that signs remote runners' client certificates
is M3's, not M10's, and it is **a trust root of its own** — separate from ADR 0020's internal service CA
and from ADR 0018's installation root key, so a compromise of one does not admit a runner or a service
under another.

- **Where it lives.** One installation secret, `purpose = 'runner_ca'` (section 1), holding the CA's
  private key encrypted under the installation key (ADR 0016; the "in the vault under the installation"
  row of 6.2). It is read only inside M3, by `sign_runner_certificate`, and is never returned by any
  operation, public or internal. `runner_ca_certificate` returns the **certificate**, which is public.
- **When it is created.** Lazily, on the first `sign_runner_certificate` or `runner_ca_certificate` of
  an installation, in one transaction that takes `vault_state` `FOR SHARE` like every other wrap; there
  is no setup step to forget. Never automatically re-created: a missing secret where one was recorded is
  `vault.signing_key_not_found`, not a new CA, for the reason point 10 gives for the master key — a CA
  that regenerates itself on a bad read revokes every runner in the installation and calls it recovery.
- **What it signs.** A 7-day client certificate, subject `oaf-runner/<runner_id>`, from the CSR M10
  passes and **the runner id M10 passes** — never a subject, a lifetime or an extension read out of the
  CSR. The CSR supplies a public key and nothing else that reaches the certificate. No other
  certificate is ever signed by this CA: it issues client certificates for runner ids and refuses
  anything else, so it cannot be turned into a second service CA by a caller that asks nicely.
- **Rotation.** The CA key rotates on the installation-key rotation path, as the other installation
  secrets do, and a new CA **key** does not mean a new CA **certificate**: the certificate outlives a
  re-wrap, because the wrap is about storage and the trust root is about identity. Rotating the trust
  root itself is an operator action that re-issues every live runner's certificate within the 7-day
  overlap those certificates already have, and is ADR 0017's business, not this contract's.
- **What a stolen CA key is worth**, restated here because it is the reason this section is short:
  on its own, neither a new runner nor an existing one. M10 checks a presented certificate's
  fingerprint against the runner row, and fingerprints are recorded only at registration (which
  consumes a one-time token) and at renewal (which needs the current key over its own channel). The
  key still matters and is still rotated if it leaks; it is not sufficient.

**Behaviour every implementation keeps** (ADR 0016):

- **Fail closed.** If the active key file is missing or unreadable at boot, every operation raises
  `vault.unavailable` and `vault_health` names the missing key id; **no master key is ever generated
  automatically** (point 10).
- **One-statement reads.** A secret is read by one statement joining it to its key row (point 1).
- **Locks.** Every wrap (tenant key, installation key, installation secret) reads `vault_state` `FOR
  SHARE`; activation and installation-key rotation update it `FOR UPDATE`, in one transaction (point
  3b; ADR 0006 rule 7).
- **KMS blob key-id check** (point 3). On the KMS adapter, the key id inside each ciphertext blob is
  checked against the row's `master_key_id` before unwrapping; a mismatch is reported as a damaged row
  (counted in `RotationProgress.damaged_rows`), never unwrapped.
- **Same-tenant writes during tenant-key rotation** (ADR 0016 *Not measured*). Every write that encrypts
  under a tenant key reads `tenant_key_state` `FOR SHARE`; the rotation's version move and the old
  version's delete take it `FOR UPDATE`. So a write either commits under the old version before the
  move (and is then re-encrypted) or waits and uses the new one; no `ForeignKeyViolation`, no secret
  left on a deleted version.
- **Tenant-key rotation covers every row on the key**: secrets, minted tokens and publisher keys are
  re-encrypted and file keys re-wrapped before the old version is deleted (the `ON DELETE RESTRICT`
  foreign keys refuse an earlier delete).
- **Scheduled master rotation** (point 6): every P days, as installation maintenance
  (`run_scheduled_master_rotation`); with the destroy gate, this is what bounds a deleted tenant's
  exposure in backups to the `deletion_bound_days` reported.
- **Destroy gate.** `destroy_retired_master_key` checks all of point 3a (self-hosted: zero rows after G,
  R elapsed, the new key's backup confirmed, G elapsed; hosted: the third replaced by "new KMS key
  enabled and unwrapping for every service identity"). Zero rows counts `installation_keys` too (A4).
- **No plaintext in any log, exception, audit record or error detail** (point 9); a change is recorded
  as "secret X changed" with id and metadata (6.3).

## 3. Public API

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/secrets` | `listSecrets` | `limit`, `cursor`, `kind?` | `Page[SecretMeta]` | — | `session`, `api_key` (admin+) |
| POST | `/v1/secrets` | `createSecret` | `{name, kind, fields: {…}, description?}` | `SecretMeta` (`sec_…`) — **never the value** | `vault.secret_name_taken`, `vault.invalid_secret_value`, `vault.unavailable` | `session`, `api_key` (admin+) |
| GET | `/v1/secrets/{secret_id}` | `getSecret` | — | `SecretMeta` | `vault.secret_not_found` | `session`, `api_key` (admin+) |
| PATCH | `/v1/secrets/{secret_id}` | `updateSecret` | `{name?, description?}` | `SecretMeta` | `vault.secret_not_found`, `vault.secret_name_taken` | `session`, `api_key` (admin+) |
| PUT | `/v1/secrets/{secret_id}/value` | `replaceSecretValue` | `{fields: {…}}` | `SecretMeta` | `vault.secret_not_found`, `vault.invalid_secret_value` | `session`, `api_key` (admin+) |
| DELETE | `/v1/secrets/{secret_id}` | `deleteSecret` | — | 204 | `vault.secret_not_found` | `session`, `api_key` (admin+) |
| POST | `/v1/vault/key-rotations` | `rotateTenantKey` | — | `RotationProgress` | `vault.rotation_in_progress` | `session` (admin+) |
| POST | `/v1/run-credentials` | `mintRunCredential` | `{connection_id}` | `{value, expires_at}` (≤ 1 hour) | `vault.not_bound_to_run`, `vault.mint_not_supported`, `vault.connection_needs_attention` | `run` only (6.3: "it asks the platform API (with its run token)") |
| GET | `/v1/operator/vault` | `getVaultStatus` | — | `VaultHealth` + `MasterKeyInfo[]` | `auth.operator_required` | `session` (operator) |
| POST | `/v1/operator/vault/master-keys/{key_id}/sealed-backup` | `downloadSealedMasterKeyBackup` | `{passphrase}` | the sealed file (`application/octet-stream`) | `vault.key_not_found` | `session` (operator) |
| POST | `/v1/operator/vault/backup-confirmation` | `confirmMasterKeyBackup` | multipart: sealed file + `passphrase` | `MasterKeyInfo` | `vault.backup_invalid` | `session` (operator) |
| POST | `/v1/operator/vault/master-key-rotations` | `startMasterKeyRotation` | — | `RotationProgress` | `vault.rotation_in_progress` | `session` (operator) |
| POST | `/v1/operator/vault/installation-key-rotations` | `rotateInstallationKey` | — | `RotationProgress` | `vault.rotation_in_progress` | `session` (operator) |
| GET | `/v1/operator/vault/master-key-rotations/current` | `getMasterKeyRotation` | — | `RotationProgress \| null` | — | `session` (operator) |
| POST | `/v1/operator/vault/master-keys/{key_id}/destruction` | `destroyRetiredMasterKey` | — | `MasterKeyInfo` | `vault.destroy_condition_not_met` (details name the failing parts), `vault.key_not_found` | `session` (operator) |

**Actions** (ruled 2026-11-01; declared as `ActionSpec`s in `oaf-kernel`'s M03 contract and checked
with `M01.authorize`; operator routes use `M01.require_operator` instead and declare none):

| `ActionSpec.name` | Operations | `min_role` | `reads_only` | `shareable` | `run_scope` | `job_ok` |
|---|---|---|---|---|---|---|
| `secret.read` | `listSecrets`, `getSecret` (metadata only) | `admin` | true | false | `none` | false |
| `secret.create` | `createSecret` | `admin` | false | false | `none` | false |
| `secret.update` | `updateSecret`, `replaceSecretValue` | `admin` | false | false | `none` | false |
| `secret.delete` | `deleteSecret` | `admin` | false | false | `none` | false |
| `vault.rotate` | `rotateTenantKey` | `admin` | false | false | `none` | false |

`mintRunCredential` (phase 3) is admitted by its `run` credential's scope, not by an action.

The six secret routes show and change only secrets with `purpose='general'` (ruled 2026-11-01). A secret with any
other purpose (e.g. `webhook_signing`, owned by M11, or `provider_key`, owned by M4 (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17)) is managed only through its owning module's routes (for `provider_key`, M4's `/v1/providers` routes and M3's in-process interface); to these
routes it does not exist (`vault.secret_not_found`, and absent from `listSecrets`; `getSecret` and `updateSecret` included, ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-kernel#74). `use_secret` on a `provider_key` secret is admitted only for caller module M4 (its key tests); any other module answers `vault.secret_not_found`, the same as an unknown id, so the answer reveals nothing. The broker never uses `use_secret`: it reads a provider key through `credential_for_broker_provider` (R22, phase 2), which checks that the run is pinned to that provider (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-kernel#74). Secret names beginning `provider:` are **reserved**: a public create or rename using that prefix is `request.validation`, so name uniqueness cannot reveal a hidden secret (ruled 2026-11-03 (run-ahead), review round 1).

**Ids minted:** `sec_` (secret), `mnt_` (minted token record). Master keys keep ADR 0016's own
`mk-<12 hex>` format; installation secret ids are UUIDs inside the installation scope and never cross
the public API.

There is **no endpoint that returns a secret value to a person** (6.3; design 8.1 "never 'read secret'
to a person"). `mintRunCredential` returns a short-lived token to a run, not a stored secret.

## 4. Events

Module events are written to `m03_vault.outbox` in the transaction of the change and read through the
ADR 0015 pattern (ruling R10). **The reader** (amended 2026-11-16, oaf-api#395, closing oaf-api#393):
`m03_vault.read_outbox(bigint, int)` takes README A76's commit-safe shape (whole finished transactions;
`p_after` is the transaction cursor, `xact`) and returns `(seq, event_id, event_type, secret_id, xact)`:
`secret_id` (`text`, as the payload holds it) for the four `vault.secret.*` types and NULL for every
other type or a non-string id, which is how M10's broker names the cache entry to drop. No other payload
field leaves. Out-of-range arguments are clamped, as M18's reader does.

**Emitted** (never a value; `tenant_id` the secret's tenant, or the installation stream for
installation-scope events, see M13 OQ 2):

| `type` | Payload |
|---|---|
| `vault.secret.created` | `{secret_id, name, kind}` |
| `vault.secret.changed` | `{secret_id, name, kind, what: "value" \| "metadata"}` — M10's broker drops its cached credential on `what = "value"` (ADR 0019 rule 7) |
| `vault.secret.deleted` | `{secret_id}` — M10's broker drops any cached credential for it, as on `changed` |
| `vault.secret.mint_failed` | `{secret_id, connection_id, run_id, reason_key}` — the "connection needs attention" case (6.3) |
| `vault.tenant_key.rotated` | `{key_version}` |
| `vault.master_key.activated` | `{key_id}` (installation) |
| `vault.master_key.retired` | `{key_id}` (installation) |
| `vault.master_key.destroyed` | `{key_id}` (installation) |
| `vault.master_key.destroy_pending` | `{key_id}` (installation) (amended 2026-11-05, oaf-api#118, PR #280): the destruction committed but removing the key file and sealed backup (or scheduling the KMS deletion) failed; the state is durable and derived, not stored: the row says `destroyed` and the store still holds the key |
| `vault.master_key.destroy_completed` | `{key_id}` (installation) (amended 2026-11-05, oaf-api#118, PR #280): a later pass finished a pending destruction (`complete_pending_destructions`, at process start, on every `vault_health` pass and after every destruction) |
| `vault.master_key_backup.confirmed` | `{key_id}` (installation) |
| `vault.installation_key.rotated` | `{key_version}` (installation) |

**Consumed:** none. M2 calls `create_tenant_key` / `destroy_tenant_keys` in its own transactions, and
M9 calls `revoke_minted_for_run` at run end.

## 5. Errors

| Code | Status | en | es |
|---|---|---|---|
| `vault.secret_not_found` | 404 | Secret not found. | No se encontró el secreto. |
| `vault.secret_name_taken` | 409 | A secret with this name already exists. | Ya existe un secreto con este nombre. |
| `vault.invalid_secret_value` | 400 | This value does not match the kind of secret. | Este valor no corresponde al tipo de secreto. |
| `vault.tenant_key_pending` | 409 | This workspace is still being set up. Try again in a moment. | Este espacio de trabajo aún se está preparando. Inténtalo de nuevo en un momento. |
| `vault.unavailable` | 503 | The vault is locked because its master key is missing. The server operator must restore it. | La bóveda está bloqueada porque falta su clave maestra. El operador del servidor debe restaurarla. |
| `vault.service_not_allowed` | 403 | This service may not use secrets. | Este servicio no puede usar secretos. |
| `vault.not_bound_to_run` | 403 | This run is not allowed to use that connection. | Esta ejecución no tiene permiso para usar esa conexión. |
| `vault.mint_not_supported` | 400 | A short-lived token cannot be made for this connection. | No se puede crear un token de corta duración para esta conexión. |
| `vault.mint_scope_not_allowed` | 403 | This connection cannot issue a token for that repository. | Esta conexión no puede emitir un token para ese repositorio. |
| `vault.connection_needs_attention` | 409 | This connection needs attention: reconnect it or check its account. | Esta conexión necesita atención: vuelve a conectarla o revisa su cuenta. |
| `vault.not_injectable` | 403 | This connection is not allowed to enter the box. | Esta conexión no tiene permiso para entrar en el contenedor. |
| `vault.no_injection_on_remote_runner` | 403 | Secrets are never placed inside a box on a remote runner. | Los secretos nunca se colocan dentro de un contenedor en un ejecutor remoto. |
| `vault.file_key_not_found` | 404 | File key not found. | No se encontró la clave del archivo. |
| `vault.file_key_exists` | 409 | This file already has a key. | Este archivo ya tiene una clave. |
| `vault.rotation_in_progress` | 409 | A key rotation is already running. | Ya hay una rotación de claves en curso. |
| `vault.master_key_exists` | 409 | A master key already exists on this server. | Ya existe una clave maestra en este servidor. |
| `vault.key_not_found` | 404 | Master key not found. | No se encontró la clave maestra. |
| `vault.backup_invalid` | 400 | This backup could not be opened with that passphrase, or it is for another key. | No se pudo abrir esta copia de seguridad con esa frase de contraseña, o es de otra clave. |
| `vault.destroy_condition_not_met` | 409 | This old key cannot be destroyed yet. The details say what is still pending. | Todavía no se puede destruir esta clave antigua. Los detalles indican qué falta. |
| `vault.signing_key_not_found` | 404 | Signing key not found. | No se encontró la clave de firma. |
| `vault.provider_not_bound_to_run` | 403 | This run is not allowed to use that AI provider. | Esta ejecución no tiene permiso para usar ese proveedor de IA. |
| `vault.tenant_deleted` | 409 | This workspace has been deleted. | Este espacio de trabajo fue eliminado. |
| `vault.lifecycle_row_invalid` | 409 | This workspace change could not be verified. Nothing was changed. | No se pudo verificar este cambio del espacio de trabajo. No se cambió nada. |
| `vault.sealed_value_invalid` | 400 | This protected value could not be opened. | No se pudo abrir este valor protegido. |

Kernel codes raised as-is: `auth.unauthenticated`, `auth.forbidden`, `request.bad_id`,
`request.validation`, `request.bad_cursor`, `auth.credential_kind_not_accepted` (a credential kind the
operation does not admit; ADR 0020 point 2). From M1: `auth.operator_required`.

**A stored row that will not decrypt** (wrong AAD, a damaged ciphertext, a missing key version) is a
data-integrity fault, not a caller error: there is no `vault.*` code. It surfaces as `platform.internal`
(500), and the message and log name only the row id, never a value or a key. Sealed values passed in by
a caller keep `vault.sealed_value_invalid`. (Ruled 2026-10-31.)

## 6. The fake

`FakeVault` (in `oaf-kernel`) implements the protocols above in memory, **with real AES-GCM** (so a
caller's encryption tests are meaningful) and a fake master key. Each protocol's fake lands in the phase
that delivers it (section 8); until then the protocol is a type only (ruled 2026-10-31):

| Phase | Fake behaviour for | Kernel task |
|---|---|---|
| 1 | `Secrets`, `SecretUse` (M4, M13), `TenantKeys`, `InstallationSecrets`, `MasterKeys` | phase 1 Task 9 |
| 2 | `FileKeys`, `RunCredentials` (broker and injection), `WebhookSigning`, `use_secret` for M11 | phase 2 Task 0f |
| 3 | `RunCredentials` minting, `use_secret` for M5 | phase 3 Task 0f |
| 5 | `Signing` (publisher keys, root key) | phase 5 kernel tasks |
| 6 | runner CA, `sign_runner_certificate` | phase 6 Task 0b |

- **Tenant derivation** from `ctx`; another tenant's secret or file key is `vault.secret_not_found` /
  `vault.file_key_not_found`, never a different error (no existence oracle).
- **Write-only:** no method returns a stored value except `use_secret`, the run methods and the
  installation reader; each of those appends to `fake.reads` (`tenant`, `secret`, `service`, `run`,
  `reason`), which tests assert on.
- **Module identity:** `fake.for_module(module)` returns a client bound to that module identity, as the
  real `vault.for_module` does; `use_secret` refuses a module outside `{"M4", "M5", "M11", "M12", "M13"}`
  with `vault.service_not_allowed` and records the module in `fake.reads`.
- **Runs:** `fake.bind(run_id, connection_id, secret_id, enters_box=False, mintable=True)` and
  `fake.bind_provider(run_id, provider_id, secret_id)`; the run methods refuse anything unbound (and a
  `run_id` other than ctx's run); minted values expire after one hour of fake time.
- **Deletion:** `destroy_tenant_keys` and `destroy_tenant_keys_for(lifecycle_id)` make every secret and
  file key of the target tenant unreadable at once; the fake's lifecycle ids map to a target tenant and
  are refused when the target is `ctx.tenant_id` (`vault.lifecycle_row_invalid`).
- **Sealing:** `seal_installation_value` / `open_installation_value` use real AES-GCM with the fake
  installation key, so a blob moved to another context fails.
- **Internal callers** (ruling R23): `fake.as_service("oaf-auth")` returns a client that admits only
  `read_installation_secret` (purpose `sign_in_provider`), seal/open (`totp_seed`) and
  `create_tenant_key_for_signup`; `fake.as_service("oaf-triggers")` admits `verify_webhook_signature` for
  secrets created with `purpose="webhook_signing"` and a `bound_ref`.
- **Master key:** `fake.lose_key_file()` puts the fake in the fail-closed state; `vault_health` reports
  it; `confirm_backup` succeeds only with the exported bytes and passphrase.
- **Told to raise:** `fake.fail_next(operation, code)` for any code in section 5;
  `fake.fail_mint(connection_id)` makes `mint_for_run` raise `vault.connection_needs_attention` and
  emit `vault.secret.mint_failed`.

## 7. Contract tests

- `test_no_response_returns_a_secret_value` — every response in the suite is scanned for the planted value.
- `test_secret_stored_trimmed` — Review Focus 3.
- `test_secret_change_audited_without_value` — "secret X changed", id and metadata only.
- `test_every_secret_read_is_audited_with_service_and_reason`
- `test_use_secret_refused_for_unlisted_service`
- `test_delegation_credential_cannot_touch_secrets` (6.2: never secrets, even with a grant)
- `test_tenant_cannot_read_other_tenants_secret`
- `test_ciphertext_moved_to_another_row_does_not_decrypt` (AAD)
- `test_master_rotation_with_concurrent_reads_has_zero_failed_reads`
- `test_master_rotation_rewraps_installation_keys` (A4)
- `test_installation_key_version_in_use_cannot_be_destroyed` (OQ 7) — refused while either owner has not
  reported since the rotation or reports a count above 0; destroyed once both report 0.
- `test_unwrappable_row_is_skipped_reported_and_keeps_old_key`
- `test_destroy_refused_until_full_condition` — each of the 3a parts alone is not enough.
- `test_tenant_key_rotation_rewraps_file_keys_without_touching_bytes`
- `test_tenant_deletion_destroys_every_key_and_secret_at_once`
- `test_deleted_tenant_file_keys_do_not_unwrap`
- `test_missing_key_file_fails_closed_and_never_generates_a_key`
- `test_initial_master_key_refused_when_secrets_exist`
- `test_backup_confirmed_only_by_unsealing_upload`
- `test_crafted_backup_key_id_refused_before_path_use`
- `test_backup_command_never_includes_retired_key_past_retention`
- `test_health_warns_until_backup_confirmed`
- `test_file_key_create_unwrap_delete_list` — list returns ids and times only.
- `test_file_keys_admit_job_credential` (A2; other tables' `job` admission is each module's, ruling R6)
- `test_installation_secret_unreadable_by_tenant_roles`
- `test_installation_secret_read_audited`
- `test_broker_lookup_only_for_bound_connection`
- `test_provider_key_door_admits_only_m4_and_only_its_own_secrets` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-kernel#74) — M5 is `vault.service_not_allowed`; a `general` secret through the door is `vault.secret_not_found`.
- `test_provider_key_secret_meta_hidden_from_get_and_update` and `test_public_create_refuses_provider_key_purpose_and_reserved_name` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-kernel#74) — `getSecret`, `updateSecret` answer `vault.secret_not_found`; `create_secret` with `purpose="provider_key"` is `request.validation`.
- `test_use_secret_on_a_provider_key_is_admitted_only_for_m4` (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-kernel#74) — M5 asking for a provider key's id gets `vault.secret_not_found`, the same answer as for an unknown id.
- `test_provider_key_secret_hidden_from_list`, `test_provider_key_secret_replace_refused`, `test_provider_key_secret_delete_refused` (ruled 2026-11-03 (run-ahead), review round 1) — `replace_secret_value`, `delete_secret`, `get_secret_meta`, `update_secret_meta` answer `vault.secret_not_found` and `list_secrets` omits it, for M4 too.
- `test_broker_reads_provider_key_only_for_runs_pinned_to_it` (R22) — a provider outside `RunScope.providers`, or another run's id, is refused.
- `test_destroy_tenant_keys_for_refuses_callers_own_tenant` (R21)
- `test_tenant_key_for_refuses_lifecycle_row_from_other_transaction` (R21)
- `test_create_tenant_key_for_keys_the_new_tenant_not_the_caller` (R21)
- `test_use_secret_records_module_identity`
- `test_job_credential_reaches_secrets_only_through_listed_tables` (job-credential ruling)
- `test_tenant_key_rotation_with_concurrent_same_tenant_writes_loses_nothing`
- `test_tenant_key_rotation_reencrypts_minted_tokens_and_publisher_keys`
- `test_kms_blob_with_other_key_id_reported_damaged`
- `test_scheduled_master_rotation_starts_when_due`
- `test_installation_key_rotation_reencrypts_installation_secrets`
- `test_sealed_backup_stored_at_confirmation_on_key_volume_and_removed_on_destroy`
- `test_sealed_installation_value_does_not_open_in_another_context`
- `test_minted_credential_expires_within_one_hour`
- `test_minted_tokens_revoked_at_run_end`

**The runner's mint and revoke** (amended 2026-11-19, oaf-kernel#185), suite `M03RunnerMintSuite`,
through the internal listener as service `runner` under a run credential:

- `test_runner_mints_a_token_for_a_connection_bound_to_its_run`
- `test_runner_mint_for_another_runs_connection_is_not_bound`
- `test_runner_mint_for_another_tenants_connection_is_not_bound`
- `test_runner_mint_of_an_oauth_connection_is_not_supported_in_phase_3`
- `test_runner_revokes_exactly_what_it_minted`
- `test_runner_revoke_of_another_runs_record_is_forbidden_and_revokes_nothing`
- `test_runner_revoke_of_another_tenants_record_is_forbidden_and_revokes_nothing`
- `test_runner_mint_and_revoke_admit_only_a_run_credential`
- `test_injection_only_for_enters_the_box_connection`
- `test_injection_refused_for_remote_runner`
- `test_mint_failure_emits_needs_attention`
- `test_log_scan_finds_no_planted_value_including_log_exception` (ADR 0016 Consequences)
- `test_sign_never_returns_a_key` (phase 3 for scope `installation_root`, phase 5 for `publisher`; amended 2026-11-13, P3S-1)
- `test_runner_certificate_has_runner_subject_and_seven_day_life` (phase 6)
- `test_use_secret_allowed_for_m12_and_job_credentials` (R4, R6)
- `test_oaf_auth_has_no_grant_on_any_m03_function` (Task 12, Ruling (2026-10-29) T11) — `oaf_auth` is refused `m03_vault.create_tenant_key_for` and every other M3 definer.
- `test_signup_key_created_once_after_commit_and_retry_is_idempotent` (T11)
- `test_is_sign_in_provider_secret_executable_only_by_auth_settings_writer_and_returns_only_a_boolean` (A142; ruled 2026-11-03 (security check); amended 2026-11-05, oaf-api#226) — `oaf_app`, `oaf_auth`, `oaf_worker` and the service logins are refused; under a non-operator credential it raises 42501; it answers true for a `sign_in_provider` row stored for the provider named and false for a row of any other purpose, a `sign_in_provider` row stored for another provider, an unknown id and NULL, and returns no other column.
- `test_auth_service_reads_sign_in_secret_only_through_internal_call` (R4, R23) — `oaf_auth` cannot execute `oaf.read_installation_secret` or `oaf.read_installation_key`; the internal call answers `oaf-auth` for purpose `sign_in_provider` only, and seal/open for `totp_seed` only.
- `test_signup_key_stored_only_via_its_pending_lifecycle_row` (R23, T12; replaces the wrap-and-pass test) — the key is bound to the row's tenant by the AAD; a retired master key id is refused.
- `test_signup_key_refused_for_deleted_tenant_and_non_signup_or_earlier_transaction_rows` (T12) — negative controls: a `signup` row of a deleted tenant, and a `setup` or `publisher` row of an earlier transaction, are each refused.
- `test_signup_key_second_use_and_concurrent_race_return_already_created` (T16) — a `key_created` row, and the job racing the fast path, end in `already_created`, never a unique-key error.
- `test_key_worker_dequeues_only_create_tenant_key_jobs_and_mints_nothing` (T15)
- `test_dequeue_returns_tenant_from_row_and_create_rederives_it` (T17) — a wrapped key built for another tenant is stored under the row's tenant and never opens.
- `test_tenant_deleted_is_terminal_job_cancelled_and_not_counted` (T17)
- `test_job_owner_statements_touch_only_create_tenant_key_rows` (T17) — a planted job of another kind is neither leased, updated nor deleted.
- `test_vault_service_login_has_only_its_two_executes` (T15) — the guard checks attributes, memberships, ownership and grants; `oaf.dequeue_job()` is refused. Amended 2026-11-01 (name kept): its `EXECUTE` list is A107, A108, A112–A119, A122, A125 and A126 (amended 2026-11-02), and A155 (amended 2026-11-05, oaf-api#118, PR #280), and nothing else.
- `test_restore_before_key_enqueues_fresh_key_job` (T16)
- `test_create_signup_tenant_key_executable_only_by_vault_service_login` (T12) — `oaf_app`, `oaf_auth` and `oaf_worker` are refused.
- `test_signup_key_created_by_job_when_oaf_auth_dies_after_commit` (T13) — kill `oaf-auth` between the sign-up commit and its call; the job creates the key.
- `test_secret_write_before_key_returns_tenant_key_pending` (T13) — never `vault.unavailable`.
- `test_vault_health_counts_pending_signup_keys_over_five_minutes` (T13)
- `test_verify_webhook_signature_only_for_secret_bound_to_that_endpoint` (M11 I12, R24) — `oaf-triggers` only, audited with reason `webhook_signature`; a secret of another purpose, endpoint or tenant, a deleted secret and an unknown handle all answer `valid: false`, the same as a wrong signature (amended 2026-11-18, oaf-kernel#161).
- `test_verify_webhook_signature_never_returns_the_secret` (R24)
- `test_webhook_definer_has_no_grant_outside_m03_vault` (R24) — `oaf_vault_webhook` holds no privilege on any `m11_triggers` or `oaf` table.
- `test_webhook_secret_rotation_verifies_old_and_new_until_the_old_is_deleted` (R24; amended 2026-11-18, oaf-kernel#161) — between the replace commit and the delete of the old secret, both values verify for that endpoint; after the delete only the new one does.
- `test_replaced_webhook_secret_verifies_with_the_new_value_only` (R24; amended 2026-11-18, oaf-kernel#161)
- `test_webhook_secret_ops_reach_only_the_callers_own_webhook_secrets` (R24; amended 2026-11-18, oaf-kernel#161) — create, replace and delete reach only `webhook_signing` secrets of the caller's tenant bound to the named endpoint; any other handle is refused like a missing one.
- `test_provider_scope_read_through_m01_run_scope_only` (R37) — M3's roles hold no privilege on `m01_identity.run_scopes`.
- `test_create_tenant_key_for_refuses_tenant_that_already_has_a_key` (minor m6)
- `test_file_link_credential_unwraps_only_its_file` (R27)
- `test_file_keys_policy_refuses_file_link_credential` (fix round 3) — only `m03_vault.file_key_for_link()` serves it.
- `test_create_file_key_for_link_only_for_its_pending_file` (fix round 4)
- `test_root_public_key_returned_and_private_half_never` (phase 3; amended 2026-11-13, P3S-1)
- `test_create_initial_master_key_admits_only_operator_or_valid_setup_token` (A111) — `oaf_app` without an operator credential and with an invalid, used or expired setup token hash, and every other login, are refused `42501`.
- `test_create_initial_master_key_refused_unless_vault_empty_and_concurrent_calls_create_one` (A111) — any master key, installation key, installation secret or tenant key present is `vault.master_key_exists`; two concurrent calls commit exactly one key.
- `test_register_master_key_refused_mid_rotation_and_for_vault_service_before_due` (A112) — also: an earlier `pending` key ends `destroyed`, never deleted.
- `test_activate_master_key_moves_vault_state_for_update_and_writes_both_events` (A113) — a wrap holding `FOR SHARE` makes activation wait; `activated` and `retired` land with `tenant_id` NULL.
- `test_master_rewrap_batch_only_for_vault_service_and_only_rows_off_the_active_key` (A114) — the cursor passes a damaged row instead of returning it again.
- `test_rewrap_tenant_key_crosses_the_wall_only_for_rows_still_on_the_old_key` (A115) — returns false for a moved row; refused when the new key is not active; `oaf_app` is refused.
- `test_rewrap_installation_key_only_for_rows_still_on_the_old_key` (A116) — and M3 stores no new wrap that opens to a different data key than the old one.
- `test_begin_installation_key_rotation_refused_while_secrets_remain_on_an_older_version` (A117) — also refused for a version other than active + 1 or a non-active master key.
- `test_installation_reencrypt_batch_only_for_vault_service` (A118) — `oaf_app`, `oaf_notify` and `oaf_files` are refused.
- `test_reencrypt_installation_secret_refused_unless_new_version_is_active` (A119) — a value written after the batch read is not overwritten (returns false); the encryption is counted on the new version.
- `test_confirm_master_key_backup_operator_only_event_written_once` (A120)
- `test_destroy_retired_master_key_definer_rechecks_every_part_under_lock` (A121) — each of `rows`, `retention`, `grace`, `backup` alone refuses and is named in the detail; only `vault_state.kms`, set at A111, skips `backup`.
- `test_rotation_counts_return_counts_only` (A122) — no key id other than the active one, no wrapped key.
- `test_installation_definer_owner_has_only_its_listed_grants` — `oaf_vault_installation` owns A111–A125 only and holds no privilege on `secrets`, `file_keys`, `minted_tokens`, `publisher_keys`, any `oaf.*` table or any other schema, and no `DELETE`.
- `test_installation_events_written_only_by_the_definers_with_null_tenant` — no application role can insert a NULL-tenant `outbox` row directly.
- `test_master_key_status_returns_no_key_material_and_refuses_unlisted_callers` (A125) — the five columns only; `oaf_app` without an operator credential or a valid setup token, and every other login, are refused `42501`.
- `test_pending_signup_key_count_returns_a_count_only` (A126) — an integer, deleted tenants excluded; `oaf_app` without an operator credential, and every other login, are refused `42501`.
- `test_installation_definer_refusals_carry_no_key_material` — planted wrapped keys, ciphertexts and token hashes appear in no message, detail, hint or log line.

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | Secrets (all kinds, write-only, trimmed), tenant keys incl. `create_tenant_key_for` / `destroy_tenant_keys_for` with M2 (R21) and `create_tenant_key_for_signup` on the internal listener for `oaf-auth` (R23, T11), master key (local file; KMS adapter behind the same interface), sealed backup, its confirmation and its stored file, master rotation (operator and scheduled), tenant and installation-key rotation, the destroy gate, fail-closed boot, `vault_health` with the standing warning, deletion with M2, `use_secret` for M4 and M13 with module identity, installation keys and secrets with `oaf.read_installation_secret` (M13 email credential; M1 sign-in secrets through the internal call, R23) and `oaf.write_installation_secret`, `seal_installation_value` / `open_installation_value` (M1 TOTP seeds, M13 email links), the masking filter design and its log scan. |
| 2 | File keys for M18 (incl. `job` credentials for sweeps); `credential_for_broker` and `credential_for_broker_provider` for M10's brokered calls (phase 2 exit check; R22); `injection_for_run`; `use_secret` for M11; `verify_webhook_signature` for M11's inbound webhooks (R24); `M01.run_scope` for the provider check (R37); the installation's object-storage credential for M18. |
| 3 | `mint_for_run` and `mintRunCredential` for OAuth access tokens; `use_secret` for M5 (connection tests, OAuth refresh); "connection needs attention". **Amended 2026-11-13, P3S-1:** the installation root key, `installation_root_public_key` and `sign` for scope `installation_root` only, so M5's phase 3 trust policy and its root-signed revocation lists have a root to chain to. |
| 5 | Publisher signing keys and `sign` for scope `publisher` (ADR 0018). **Amended 2026-11-13, P3S-1:** the installation root key and the `installation_root` scope of `sign` moved to phase 3; publisher keys stay here and must chain to that same root. |
| 6 | The runner CA and `sign_runner_certificate` (ADR 0017); minted GitHub App installation tokens for git in boxes. |

## Open questions

1. **Installation-secret write path** (now specified). ADR 0006 left the definer "to be specified with
   M17"; this contract names it `oaf.write_installation_secret(text, text, int, bytea, bytea)`, executable
   by `oaf_app` for an operator session and by the maintenance role for M17's commands. It still needs
   its ADR 0014 allowlist entry (README A36).
2. **Readers of installation secrets.** M18 and M13 may execute `oaf.read_installation_secret`; M1's
   `oaf-auth` reads through M3's internal call (rulings R4, R23). The runner CA and installation root key are installation secrets
   used **inside M3** — through the same function, or by M3's own role?
4. **Data-key cache TTL, P, R and G** (ADR 0016 Consequences: an operations decision for phase 1).
   `deletion_bound_days` depends on them.
5. **Minted-token revocation storage.** Revoking a minted token at run end may need the token itself,
   so this contract keeps it encrypted under the tenant key until the run ends. Confirm that, or drop
   revocation for services that expire tokens anyway.
7. **Retiring an installation-key version while sealed values use it.** `rotate_installation_key`
   re-encrypts installation secrets, but sealed values (M1's TOTP seeds, M13's queued links) are held in
   their owners' tables. **Ruled 2026-10-31, as proposed:** M1 re-seals a seed under the current version
   on each successful check; M13's links live hours; an old installation-key version is destroyed only
   when its owners report **no** sealed value on it. Until then, destroying it is refused with
   `vault.destroy_condition_not_met`, and the details name the owner and the count still pending. Test:
   `test_installation_key_version_in_use_cannot_be_destroyed`.
6. **Who checks "enters the box"** — this contract asks M5 (`connection_credential_ref`), and also
   refuses remote runners by the caller's flag; ADR 0017 point 12 puts the refusal in M6/M8 publish and
   M10's claim. Both layers are kept; confirm the flag source (M10).

Owners: 1 — M3 with M17 (Task 12 amendment); 2, 4, 5 — M3 at phase 1 start; 6 — M3 with M10 (phase 2);
7 — M3 with M1 and M13 (phase 1).

**Resolved in the cross-check (2026-10-29):** secret use without a credential (was OQ 3) — ruling R6:
watcher polls, refreshes and scheduled rotations are jobs with a `job` credential. M1 as a reader of
installation secrets (part of OQ 2) — ruling R4, through M3's internal call since ruling R23. M12 joins
the out-of-run users (ruling R4).

**Resolved after fix round 1 (2026-10-29):** where M3 code runs — only in `oaf-api` (ruling R23); the
sign-up key is wrapped there and stored in `oaf-auth`'s transaction; the webhook signature check before a
job exists — `webhook_signing_secret` keyed on M11's endpoint row (**replaced in fix round 2**, ruling R24,
by `verify_webhook_signature` by handle; M3 reads no M11 table).

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A142 (`oaf.is_sign_in_provider_secret(uuid, text)`, ruled 2026-11-03 (security check); in `oaf` with the provider argument since 2026-11-05, oaf-api#226, PR #270); A111–A122 (installation-scope writes, owner `oaf_vault_installation`; decided 2026-11-01, oaf-api#11); A123–A124 (OQ 7 writes, same owner, ruled 2026-11-01, oaf-api#137); A125–A126 (vault reads, ruled 2026-11-02, oaf-api#118); A155 (`m03_vault.master_key_check`, 2026-11-05, oaf-api#118, PR #280); A158–A160 (tenant key rotation, owner `oaf_owner`, executable by `oaf_app` only, 2026-11-14, oaf-api#348, PR #354); A107 (`m03_vault.create_signup_tenant_key`, Task 12 fix round 2, T12); A108 (`m03_vault.dequeue_tenant_key_job`, fix rounds 3–4, T15, T17); A36 (`oaf.write_installation_secret`), A50 (`oaf.read_installation_key`, `oaf_notify` only), A71–A72
  (`m03_vault.*_for`, ruling R21; A71 executable by `oaf_app` only — `oaf_auth`'s grant removed by Ruling (2026-10-29) T11), A91
  (`m03_vault.read_webhook_signing_secret(uuid, uuid)`, M3's own tables only since fix round 2, R24), A76
  and A77 (M3's own `read_outbox` and `enqueue_event_job`, R38), A99 (`m03_vault.file_key_for_link()`, fix round 3), A103
  (`m03_vault.create_file_key_for_link()`, fix round 4), A168 (`m03_vault.current_key_for_link(integer)`,
  2026-11-16, oaf-api#405).
- **B:** B1–B3 (who uses secrets outside a run).
- **C:** C20; fix round 1: C27 (`oaf_vault_lifecycle`), C29 (`credential_for_broker_provider`, R22),
  C30 (tables admitting `job`), C31 (scheduled rotation, sealed backups, installation-key rotation),
  C32 (module identity), C34 (sealing under the installation key); C49 (M3 code only in `oaf-api`,
  ruling R23); fix round 2: C52 (webhook signatures by handle, R24), C53 (per-module event readers), C56
  (`unwrap_file_key` for a `file_link` credential, R27), C63 (`M01.run_scope`, R37); fix round 3: C68;
  phase 3 start: C76 (the installation root key and the `installation_root` scope of `sign` pulled into
  phase 3, with the platform root fingerprint in `release.yaml`; P3S-1); phase 6: C88 (`mint_for_run`
  takes a `MintScope`, and the App token exchange goes through `M10.proxy_fetch`; G3 and G4); remote
  runners: C106 (the runner CA as an installation secret, what it signs, and `runner_ca_certificate`).

## Amendments (2026-11-03, run-ahead)

1. `purpose` gains `provider_key` beside `webhook_signing`: `bound_ref` is the M4 provider's `prv_` id and the name is `provider:<prv_id>`. M3's public secret routes do not list, replace or delete such a secret (to them it does not exist: `vault.secret_not_found`, absent from `listSecrets`); only M4 does, through `create_secret`, `replace_secret_value` and `delete_secret` in-process. Section 1's `secrets` row, the `create_secret` signature and the six-routes paragraph in section 3 amended; ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#17.
2. Review round 1 (ruled 2026-11-03 (run-ahead), review round 1): `replace_secret_value` and `delete_secret` of a `provider_key` secret admit caller module M4 only (otherwise `vault.service_not_allowed`); the `provider:` name prefix is reserved (`request.validation` on a public create or rename); an orphan `provider_key` secret from a crash between `create_secret` and the provider row insert is accepted (unreachable, no tenant-visible data, removed at tenant purge); OpenAgenticFramework/oaf-api#17.
3. **`provider_key` secrets reach M4 only** (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-kernel#74; carries the kernel review's findings into this contract). M4 creates, replaces and deletes them through a new in-process Protocol `ProviderKeySecrets` (section 2), never through `create_secret`, `replace_secret_value` or `delete_secret`; `create_secret` refuses `purpose="provider_key"`; every other `Secrets` method, in process and over the routes, treats such a secret as absent (`vault.secret_not_found`, never listed); `use_secret` on them is M4-only and answers any other module `vault.secret_not_found`; the broker reads them only through `credential_for_broker_provider` (R22). Supersedes item 2's admission of M4 through `replace_secret_value` and `delete_secret`, and item 1's "through M3's in-process interface" now means `ProviderKeySecrets`. Review round 1 on #186 answered: the in-process methods were open, `use_secret` was an oracle, and the broker was misdescribed.
4. **`m03_vault.is_sign_in_provider_secret(uuid)` (A142)** (section 1, *Database functions*; section 7): M1's `oaf.write_sign_in_provider` (A134) checks that a handle is a `sign_in_provider` installation secret through this predicate, owned by the installation-secret reader role, instead of holding `SELECT` on `installation_secrets`; ruled 2026-11-03 (security check), OpenAgenticFramework#149.

## Amendments (2026-11-05)

Records a deviation oaf-api shipped, reviewed and merged there; the body text above is fixed in place
to match the merged code.

1. **A142 is `oaf.is_sign_in_provider_secret(p_secret uuid, p_provider text)`** (section 1,
   *Database functions*; section 7). In the `oaf` schema, not `m03_vault`: A134 is created by M1's
   chain and may call only its own schema and `oaf` definers, so the `m03_vault.` spelling of
   *Amendments (2026-11-03, run-ahead)* item 4 could not be built. Owned by
   `oaf_installation_secret_reader`, which gains `USAGE` on `oaf`. It takes the provider and is true
   only for a `sign_in_provider` secret named `sign_in_provider_<p_provider>`, so a handle stored for
   another provider is refused, which purpose alone would have let A134 record as this provider's
   client secret. Supersedes item 4's signature. oaf-api#226, PR #270.
2. **`master_keys.key_check`, A155, and a durable destroy** (section 1 `master_keys`; section 2 *Database
   functions* A111, A112, the new A155 and `restore_from_backup`; section 4; T15's `EXECUTE` list). Each
   local master key records a key check at creation: HMAC-SHA256 under the key over the label `oaf master key check v1\0` (the 23 bytes `oaf master key check v1` and a NUL) and the key
   id, 32 bytes, stored in `master_keys.key_check` by A111 (new sixth argument) and A112 (new second
   argument); NULL exactly when the key is hosted. Restore authenticates the uploaded bytes against it
   through A155 (class V only; `oaf_vault_service` gains `EXECUTE`). A destroy whose file removal or KMS
   scheduling fails after its commit is audited `vault.master_key.destroy_pending`, answers the destroyed
   key, and is finished by a later pass, audited `vault.master_key.destroy_completed`; "pending" is derived
   from the row and the store, so no new state exists. A damaged key file on the volume and an unreadable
   sealed backup are exceptions naming the file (`KeyFileDamaged`, `SealedBackupUnreadable`): no new section
   5 code. `VaultHealth` gains no field for pending destructions. oaf-api#118, PR #280.

## Amendments (2026-11-13, phase 3 start)

Written by [glue#75](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/75) from the
phase 3 plan's Gaps section; the ruling is [`../rulings.md`](../rulings.md) *Phase 3 start* P3S-1
(plan Gap 5), and the README entry is C76.

1. **The trust root arrives in phase 3, not phase 5** (section 7; section 8 rows 3 and 5). M05's phase 3
   trust policy needs `installation_root_public_key` and root-signed revocation lists, so the
   installation root key and `sign` restricted to scope `installation_root` are delivered in phase 3.
   Publisher signing keys and `sign` for scope `publisher` stay in phase 5 and chain to the same root,
   so no rework is expected. Section 2's signatures are unchanged: only the phase they land in moves.
2. **Where the root that signs the built-ins comes from.** Built-in packages are signed in the release
   workflow by a platform root. Its fingerprint, in ADR 0018's key encoding, ships in `release.yaml` and
   is pinned by default, so an installation trusts the platform publisher without an operator step. A
   third party runs `oaf-ext root-init` and the operator pins that root explicitly.
3. **This contract states the requirement only.** The `release.yaml` field itself, and the gate that
   checks it, land with the release work in
   [glue#77](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/77). Nothing here adds a
   field to this contract.

## Amendments (2026-11-16, oaf-api#382)

Records a deviation oaf-api shipped, reviewed and merged there; the body text above is fixed in place
to match the merged code.

1. **`m03_vault.create_file_key_for_link(integer, bytea, bytea)`** (section 2 `FileKeys.*`; README
   entry 103). The contract wrote it with no argument, which cannot work: the file's data key is
   generated and wrapped in M3's code, which alone holds the master key, so the wrapped key has to reach
   the definer. It takes the tenant-key version the key was wrapped under, the 12-byte nonce and the
   48-byte wrapped key, and still takes the file from `oaf.current_file_link()`, never from the caller.
   The version must be the tenant's newest (its current one), else `vault.rotation_in_progress`; none
   yet is `vault.tenant_key_pending`.

## Phase 6 amendments (2026-11-13, P6)

Written by [glue#91](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/91) from the
phase 6 plan's Gaps section, for the build-now subset. Rulings G3 and G4; README entry C88. The runner
CA (`runner_ca_certificate`, the `runner_ca` installation secret) is **not** here: it belongs to the
remote-runner amendments, which moved out of this task and are still owed.

1. **`mint_for_run` takes a scope** (section 2; G4, C88). The signature becomes

   ```python
   async def mint_for_run(self, ctx: TenantContext, connection_id: str,
                          scope: MintScope | None = None) -> MintedCredential: ...
   ```

   with `MintScope(repository: str)`. `None` is every caller that exists today, so this is additive and
   OAuth minting is unchanged. For a `github_app` connection the scope is required in practice: the
   token is made for **one** repository, and a repository that is not in the connection's `repositories`
   list is refused with **`vault.mint_scope_not_allowed`** (403, section 5). That is a different refusal
   from `vault.not_bound_to_run` — the run may use the connection, and may not have that repository —
   and both are checked, the binding first.

   `mintRunCredential` (section 3) gains an optional **`repository`** in its request body, carried
   straight into `MintScope`. Additive: a body without it keeps today's meaning.

2. **The App token exchange is a brokered fetch, not a direct one** (sections 2, 8; G3, C88). The
   installation token is obtained with `POST {token_url}`, body
   `{"repositories": [<name>], "permissions": {…}}`, **through `M10.proxy_fetch` under the run's
   credential**. M3 runs in `oaf-api`, and R18 says every platform-side fetch of a tenant-supplied
   address goes through `proxy_fetch`; `token_url` comes from the connection, so it is tenant-supplied.
   Sending it directly would be the first exception to R18, which is why the amendment goes the other
   way and widens `proxy_fetch` instead (M10 *Phase 6 amendments*, route kind `mint`).

   The **App's JWT never leaves M3**: RS256, signed in memory from the `private_key` field of the
   connection's `key_value` secret, lifetime **≤ 10 minutes** (GitHub's maximum), `iat` backdated
   **60 s**. The private key is a vault secret and is never written to a log, a file or an image. What
   leaves M3 is the installation token, and only to the broker.

3. **`revoke_minted_for_run` revokes at the source** (section 2; G1, C88). At run end it additionally
   calls **`DELETE /installation/token`** with the stored token, so the credential is dead at GitHub and
   not merely forgotten here. Minted tokens stay encrypted at rest until run end, which is M03 OQ 5's
   answer confirmed rather than reopened: they have to be held to be revocable, and an installation
   token lives at most an hour.

## Amendments (2026-11-16, oaf-api#395)

1. **M3's outbox reader is commit-safe and returns the secret id** (section 4; README A76). Closes
   oaf-api#393: the broker could not name the cache entry to drop. Migration
   `m03_vault/0018_outbox_secret_ids` gives `outbox` the `xact` column and stamping trigger of M1's and
   M2's readers and replaces the reader by its owner, with the same grants (`oaf_app`, `oaf_worker`).

## Amendments (2026-11-16, oaf-api#404)

1. **`tenant_keys` and `tenant_key_state` under a `file_link`** (section 1). Their walls refuse every
   link, as every tenant wall does. Two further policies admit a **`PUT`** link only, for its own tenant:
   `tenant_read` (`FOR SELECT`) and `link_update` (`FOR UPDATE`; on `tenant_key_state` its `WITH CHECK` is
   `false`, so the `FOR SHARE` lock is taken and every update refused). With `oaf_app`'s grants, a `PUT`
   link may read every key row of its tenant and the key-state row, update `tenant_keys.encryptions` only,
   and lock `tenant_key_state`; it can insert and delete nothing. This is a stated residual: the upload
   makes its file key under the link (M18 section 3), and oaf-api#405 replaces it with an M3 definer for
   that read and count. Ruling on oaf-api#404.

## Amendments (2026-11-16, oaf-api#405)

1. **The residual of oaf-api#404 is removed** (sections 1 and 2 `FileKeys.*`; README A168). The
   upload's key read and count under a `PUT` link go through `m03_vault.current_key_for_link(integer)`,
   owned by `oaf_vault_link`, executable by `oaf_app` only, refusing anything but a live `PUT` link and a
   link whose file already has its key. Count 0 is the read in the upload's own transaction
   (`tenant_key_state` `FOR SHARE`, then the current version's row); a count of one reservation block is
   the counter, in a transaction of its own, without the key-state lock, so a failed write over-counts
   and never under-counts. `tenant_keys` and `tenant_key_state` lose their `tenant_read` and
   `link_update` policies (migration `m03_vault/0021_link_key_definer`): their walls, which refuse every
   link, are all that is left, and a link reads no row of either directly.

## Amendments (2026-11-19, oaf-kernel#185)

M10's `start_box` mints the connections a box must hold and revokes exactly what a failed start
minted (oaf-kernel#168), but `oaf-runner` is a separate process and `VaultInternalV1` declared
neither call, so production refused every spec with a minted connection (`box.start_failed`).

1. **`VaultInternalV1.mint_for_run`** (section 2 table): `MintForRun(connection_id)` answered with
   `RunMintedCredential`, a `MintedCredential` whose `id` (`mnt_` and 32 hex) is required, so the runner
   can revoke what it minted. Caller `runner`, kind `run`, the caller's own run only (the run is the
   forwarded credential's). It returns the token, so it is never deduplicated, is sent unmasked and is
   never logged; it is **not mutating** over the listener, for `M10.proxy_fetch`'s reason. A repeat mints
   a second token, at most an hour long and revoked at run end. Errors as the in-process row, plus
   `vault.secret_not_found` and `vault.unavailable`.
2. **OAuth minting stays refused in phase 3** (oaf-api#40): every OAuth connection answers
   `vault.mint_not_supported`, which M10 passes back unchanged.
3. **`VaultInternalV1.revoke_minted`**: `RevokeMinted(minted_ids)`, 1 to 64 ids, each once. Caller
   `runner`, kind `run`, mutating and deduplicated. A record of another run or tenant, or one that does
   not exist, is `auth.forbidden` and nothing is revoked; one already revoked stays so.
4. **Section 6**: the fake serves both (`FakeVaultInternal` over `FakeVault`), reading the bound
   credential as a mounted handler does. **Section 7** gains eight names in their own suite.

## Phase 4 start amendments (2026-11-18, glue#81)

1. **Two secret purposes for chat adapters** (P4S-31, phase 4 plan Gap G15; README C100). Tenant
   purpose **`chat_adapter`** (`bound_ref` `mattermost`, name `chat_adapter:mattermost`): the tenant's
   Mattermost bot token, created, replaced and deleted only by M13's `configureMattermostAdapter`, and
   treated by every other method of `Secrets` as `provider_key` is (absent, `vault.secret_not_found`,
   never listed); M13 reads it per delivery with `use_secret(…, reason="chat_delivery")`. Installation
   purpose **`telegram_bot`**: the installation's one Telegram bot token, stored by
   `store_installation_secret` from the operator's `configureTelegramAdapter` and read by M13 with
   `read_installation_secret`, as `email_delivery` is. No new definer.
2. **The `ChatAdapterSecrets` door** (section 2; oaf-kernel#199): M13 creates and deletes the Mattermost
   token through it, as M4 does provider keys through `ProviderKeySecrets`; there is no replace, because a
   new token is a new secret (a URL change discards the old one).

## Amendments (2026-11-19, oaf-kernel#192)

1. **`credential_for_broker` for route kind `mcp`.** `BrokerCredential` names exactly one of
   `connection_id` (a connection route, unchanged) or `mcp_server_id` (`mcps_<32 hex>`, a pinned MCP
   server's route, M05 *Amendments (2026-11-19, oaf-kernel#192)*). With `mcp_server_id` it is
   `RunCredentials.credential_for_broker_mcp(ctx, server_id)`: the secret of the server's connection,
   which M3 finds itself (the broker never names it). Refused with `vault.not_bound_to_run` unless the
   server is the run's tenant's, not deleted, pinned by the run's own version, and has a connection whose
   `secret_hosts` holds the server's host (R29). Every condition is checked against the current state on
   every call, never a stored answer: a server deleted, or a host removed from `secret_hosts`, after an
   admitted call is refused on the next. Audited per run with reason `broker` and the server id.
   The operation's callers, kinds and errors are unchanged.

   **The release is bound to the destination host** (oaf-api#499, review round 1). M5 answers the
   connection and the host the server's route sends to (M05 *Amendments (2026-11-19,
   oaf-kernel#192)* point 7). Before the read, that host must be in the connection's current
   `secret_hosts`, whatever M5 answered. After the read, M3 asks again and releases the value only for
   the same host, the same connection and the same secret, still admitted, and the run still live;
   otherwise `vault.not_bound_to_run` and the value is dropped. The broker's request names no host, so
   the host the route was answered with is the server's current host because the endpoint never
   changes under one server id (M05 point 6).
2. **Section 6**: `FakeVault.bind_mcp(tenant_id, run_id, server_id, secret_id, host_allowed=True)`,
   `delete_mcp_server`, `set_mcp_host_allowed`, `credential_for_broker_mcp` (which reads that state per
   call), and `FakeVaultInternal.credential_for_broker` for both forms. **Section 7** gains
   `test_broker_reads_mcp_secret_only_for_servers_its_run_pins` (harness steps
   `pin_mcp_server(run, server_id, secret_id, host_allowed=True)`, `withdraw_mcp_server(server_id)` and
   `remove_mcp_host(server_id)`).
3. **What `oaf-api` must add with its pin bump**: the `mcp_server_id` form in its `credential_for_broker`
   handler, `credential_for_broker_mcp` in process, and the harness step, with the new name on.

## Amendments (2026-11-29, OpenAgenticFramework#671)

1. `credential_for_broker` and `credential_for_broker_mcp` pass M05's `connection.not_assigned` through
   unchanged (M05 *Amendments (2026-11-29, OpenAgenticFramework#671)* item 4). It comes after the
   run-scope check, so an unbound connection still answers `vault.not_bound_to_run`.
2. **After the value is read**, each asks M05 again (`get_connection`, or the MCP read it already
   repeats) beside M1's scope, and drops the value on any refusal. It answers the `assignment_id`
   the next point confirms (null for an unrestricted connection).
3. **Last, for a restricted connection, each calls `M05.record_first_use` with the `assignment_id` of
   point 2's check**, so the use is recorded on the instance that was checked and on no later one. A
   pair removed, or removed and assigned again, in between is `connection.not_assigned` and the value
   is dropped; any other failure is `vault.unavailable` and nothing is released. **This call is the point
   a removal is ordered against:** a removal that committed before it begins is refused; a later one
   lets that one request finish. No lock is held while a value is sent. For an unrestricted connection
   point 2 is the last check, as today.

## Remote-runner amendments (2027-01-01, glue#42)

Written by [glue#42](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/42): the
runner CA, which *Phase 6 amendments (2026-11-13, P6)* above left owed. README entry C106. No definer
and no new error code: the CA is an installation secret like the others, and a missing one answers
`vault.signing_key_not_found`, which section 5 already has.

1. **The runner CA** (section 2 *The runner CA*; sections 1 and 3). The `runner_ca` installation
   secret, when it is created and when it is deliberately not, what `sign_runner_certificate` takes
   from the CSR and what it refuses to, and the rotation rule that separates re-wrapping the key from
   rotating the trust root.
2. **`runner_ca_certificate`** (section 2 `Signing`, and its row in the operation table). The CA's own
   certificate and expiry, for `oaf-runner`'s chain check and for a runner to pin at registration.
   Caller `oaf-runner`, no credential, installation scope: the certificate is public, and handing it
   back over the same call that registers a runner is what keeps it out of the installer's payload.
