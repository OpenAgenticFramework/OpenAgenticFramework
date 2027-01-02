# M02 — Tenancy

## Header

| | |
|---|---|
| **Module** | M02 Tenancy (`area:tenancy`) |
| **Status** | Full (phase 0, 2026-10-29) |
| **Repository** | `oaf-api` (design 8.5); contract in `oaf-kernel` |
| **Owning phase** | 1 (design 8.1, 9; phase 1 plan Task 1) |
| **Design sections** | 6.2; 6.1 ("which tenant a call acts in", delegation tokens); 5 ("workspace" on screen) |
| **ADRs implemented** | 0014 (delegation lifecycle, installation writes, tenant derivation; *Not measured* rows corrected to M2 by rules Gap 13); 0006 A6 and rule 10 (tenant deletion, tombstone hand-off); 0016 point 5 (deletion destroys the key, via M3); rulings R16, R21 (cross-tenant lifecycle definers owned by `oaf_tenancy`) |
| **Database schema** | `m02_tenancy` |
| **Rulings that bind this module** | R5, R6, R9, R10, R16, R17, R21, R23, R33, R34, R35, R36, R38, R39, T11, T12, T13, T16 — the 18 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

- `M01.authorize` — every permission check on M2's endpoints.
- `M01.require_operator` — operator-only endpoints (suspend, reactivate, list all workspaces).
- `M01.mint_delegation_credential` — writes the delegation token's row through `oaf.mint_delegation` or
  `oaf.mint_delegation_for_grant`.
- `M01.mint_install_delegation` — a publisher's first install into its own buyer (for M14; fix round 1).
- `M01.revoke_delegations` — `end_installation_access` and support-grant revocation stop outstanding
  delegations at once.
- `M01.revoke_tenant_credentials` — last step of a tenant deleting **itself** (ADR 0006 A6). A buyer
  deleted by its publisher has its credentials removed inside `m02_tenancy.delete_buyer_tenant` through
  `oaf.revoke_tenant_credentials_for` (ruling R21).
- `M01.list_members_with_role` — owners and admins of a buyer, to notify them of a support-grant request.
- `M03.create_tenant_key_for` — when a tenant is created in `oaf-api` (the first admin's personal tenant,
  a buyer), in the same transaction, keyed on the `oaf.lifecycle_ops` row the creating definer wrote
  (ruling R21).
- `M01` definer `oaf.enqueue_signup_key_job(uuid)` and `M03.create_tenant_key_for_signup` — sign-up runs in `oaf-auth`, where no M3 code runs and the master key
  never is (ruling R23), and which holds no database grant on any M3 function (Ruling (2026-10-29) T11):
  the sign-up transaction commits the tenant and its `create` lifecycle row (key state `pending_key`) and,
  in the same transaction, enqueues a durable `create_tenant_key` job through M1's
  `oaf.enqueue_signup_key_job(lifecycle_id)` (Rulings (2026-10-29) T12, T13). M3's key worker in `oaf-api`
  creates the key from that job with retries; M2's sign-up code may also call
  `M03.create_tenant_key_for_signup` at once as a fast path. Until the key exists the workspace is
  reported as `setting_up` and M3 answers secret writes with `vault.tenant_key_pending`.
- `M03.destroy_tenant_keys_for` — called inside `m02_tenancy.delete_buyer_tenant` (a publisher deleting
  its buyer), keyed on the lifecycle row (ruling R21; design 6.2; ADR 0016 point 5).
- `M03.destroy_tenant_keys` — a tenant deleting **itself** only (ctx-based).
- `M03.create_tenant_key` — `restore_current_tenant` (the tenant acting on itself): deletion destroyed
  every key version, so an undone tenant needs a new key before it can store a secret. **Except** a
  signed-up tenant whose sign-up key was never created (its `signup` lifecycle row still `pending_key`):
  restore then enqueues a fresh `create_tenant_key` job through `oaf.enqueue_signup_key_job` instead, so
  the row and the key never disagree (Ruling (2026-10-29) T16).
- `M13.record_audit` — every change, every refused publisher access (phase 1 Review Focus 5).
- `M13.send_email` — support-grant request to the buyer's admins.
- `M18.is_tenant_id_tombstoned` — tenant creation refuses an id with a tombstone (ADR 0006 rule 10, A6).
- `M18.store_file` — the tenant export archive, owner kind `tenant_export` (phase 2 onward).
- `M06.export_for_tenant`, `M08.export_for_tenant`, `M09.export_runs_for_tenant` — the owner's export
  (design 6.2), as each module arrives (phases 3, 4, 2).
- `M01.mint_buyer_api_key` — the no-human buyer's first credential, inside `create_buyer_tenant`, keyed on
  the `create` lifecycle row of that transaction (rulings R16, R34). It is the only time a publisher
  receives a buyer key; the key then rotates itself (`M01.rotateCurrentApiKey`).
- `M13.record_installation_audit` — operator suspensions, reactivations and publisher-status changes
  (ruling R5). These appear **only** in the installation stream, by design: the workspace's owners see
  the suspension as the tenant's state (`getCurrentTenant`: `suspended`, by `operator`) and the
  `tenancy.tenant.suspended` event, not as an entry in their own audit log.
- Each module's `purge_tenant_rows(uuid)` maintenance definer — the grace-end purge (ruling R16; see
  *Grace-end purge*).

**Handed to**

- The **fleet view's health figures** (run counts, failures, last run time; ADR 0014 *Not measured*,
  `oaf.buyer_health()`) → M14 (Buyers screen, phase 5). M2 lists buyer tenants and their lifecycle
  state only.
- **Stopping work on suspend and delete**: triggers (M11), queued, running and waiting runs and their
  boxes (M9, M10), outbound webhook deliveries (M12). M2 emits the events; each owner acts (section 4).
- **The byte purge of a deleted tenant** (`tenant_tombstones`, `oaf.claim_tenant_purge()`,
  `purge_prefix`) → M18 (ADR 0006 rule 10). M2 only calls `oaf.enqueue_tenant_purge()` (self-deletion)
  or `oaf.enqueue_tenant_purge_for(uuid)` (a buyer deleted by its publisher, ruling R21).
- **Installations themselves** (catalogue, versions, settings) → M14. M2 owns only the authority record
  that gives a publisher installation-scoped access (decided 2026-10-28).
- **Two-factor for owners of publisher tenants** is enforced by M1 at login, refresh and switch
  (ADR 0009 point 8); M2 answers "is this tenant a publisher".

## 1. Owns

| Table / storage | Key | RLS | Notes |
|---|---|---|---|
| `m02_tenancy.tenants` | `id` | yes: a tenant sees only its own row (ADR 0014 measured `tenants rows visible=1`); every insert and every lifecycle change goes through a `oaf_tenancy` definer (section 2, *Cross-tenant definers*), which also keeps `oaf.tenant_links` in step | `name`, `kind` (`standard` / `buyer`), `parent_id` (publisher, for buyers; one level only), `is_publisher` (set by the operator, ruling R16), `state` (`active` / `suspended` / `deleted`), `suspended_at`, `suspended_by` (`operator` / `publisher`), `deleted_at`, `purge_after` (= `deleted_at` + 30 days), `created_at`, `default_language` |
| `m02_tenancy.support_grants` | `(tenant_id, id)`; `tenant_id` = the buyer | yes | `publisher_tenant_id`, `actions` (subset of section 2's `SupportAction`), `reason`, `requested_by`, `state` (`requested` / `approved` / `rejected` / `revoked` / `expired`), `duration`, `approved_by`, `approved_at`, `expires_at`, `revoked_by`, `revoked_at`; index `support_grants_publisher_idx` on `publisher_tenant_id` (accepted 2026-11-05, oaf-api#219, PR #274: the purge's authority step deletes by that column in every buyer's tenant) |
| `m02_tenancy.delegations` | `(tenant_id, id)`; `tenant_id` = the buyer | yes | metadata of each issued delegation token: `publisher_tenant_id`, `installation_id` or `support_grant_id`, `actions`, `issued_to` (publisher actor), `expires_at`, **`credential_id uuid UNIQUE`** (ruled 2026-11-04, oaf-api#138 S1: the `oaf.credentials.credential_id` of the delegation the row describes, written by `record_delegation`; nullable only because rows written before it have none, and such a row is never read, since the only read path matches on this column; the row's `expires_at` is that credential's own). **No hash and no token value**: the credential row is `oaf.credentials` (M1). Read by a delegation only through `oaf.current_delegation_actions()` (section 2); the table keeps its no-delegation wall; index `delegations_publisher_idx` on `publisher_tenant_id` (accepted 2026-11-05, oaf-api#219, PR #274, for the same purge step) |
| `m02_tenancy.exports` | `(tenant_id, id)` | yes | owner's export jobs: `state`, `requested_by`, `file_id` (an M18 handle), `created_at`, `finished_at`, `error` |
| `m02_tenancy.outbox` | — | tenant and installation | this module's events (ruling R10) |
| `m02_tenancy.purge_schedule` | `tenant_id` | no tenant role privilege | one row per deleted tenant awaiting the end of its 30-day grace; written only by the deletion and restore definers, read only by the definers of section 2 (*Grace-end purge*) |

**Authority rows M2 writes but does not store** (they live in M1's `oaf` schema, ADR 0010 point 2,
and are written only through definer functions whose callers are M2):

- `oaf.installations` (`installation_id`, buyer tenant, publisher tenant) — the record that gives a
  publisher installation-scoped access; written by `oaf.record_installation_access` (proposed, see
  Open questions 3).
- `oaf.credential_grants` — the installation list (or support grant) of each delegation credential
  (ADR 0014, *Publisher and buyer access*); written by the delegation minting definers.
- **`oaf.tenant_links`** (fix round 1, ruling R21) — the parent/child and lifecycle authority copy of
  each `tenants` row (`parent_id`, `state`, `suspended_by`, `is_publisher`, `deleted_at`,
  `purge_after`), outside RLS, which M1's minting definers verify against; written only by M2's
  `oaf_tenancy` definers in the transaction that changes the `tenants` row.
- **`oaf.support_grant_links`** (fix round 1) — the authority copy of each support grant (buyer,
  publisher, state, expiry), written with the grant row by the same definers.
- **`oaf.lifecycle_ops`** (fix round 1, ruling R21) — one row per cross-tenant lifecycle step, the
  **verified row** from which M3's and M1's `…_for` definers read the target tenant.

M2 holds **no secret**: tenant keys are M3's, credential rows M1's.

## 2. Internal interface

```python
from typing import Literal, Protocol, Sequence
from datetime import datetime, timedelta
from pydantic import BaseModel, SecretStr
from oaf_kernel import TenantContext, Page, PageParams

TenantStateName = Literal["active", "suspended", "deleted"]
SupportAction = Literal[
    "runs.read_outside_installations",      # 6.2: see runs, inputs/outputs, logs outside its installations
    "definitions.read",                     # 6.2: see the buyer's own agents and workflows
    "definitions.write",                    # 6.2: change the buyer's own agents and workflows
]
PublisherAction = Literal[
    "buyer.create", "buyer.suspend", "buyer.reactivate", "buyer.delete",
    "installation.manage",                  # install, update, remove its own templates
    "installation.settings.publisher_managed",
    "buyer.health.read",
    "installation.data.read",               # runs, inputs/outputs, logs, files of its own installations
] | SupportAction

class TenantState(BaseModel):
    id: str                                 # ten_…
    name: str
    state: TenantStateName
    kind: Literal["standard", "buyer"]
    is_publisher: bool
    has_parent: bool                        # a buyer; never the parent's id to a buyer caller
    purge_after: datetime | None

class WorkspaceSummary(BaseModel):
    """The operator's view of a workspace: lifecycle only, no tenant data (ruled 2026-10-31)."""
    id: str                                 # ten_…
    name: str
    kind: Literal["standard", "buyer"]
    state: TenantStateName
    created_at: datetime

class TenantRef(BaseModel):
    id: str                                 # ten_…; only ever returned, never accepted as "where to act"

class PublisherDecision(BaseModel):
    allowed: bool
    basis: Literal["parent_link", "installation", "support_grant", "none"]
    grant_id: str | None = None

class DelegationToken(BaseModel):
    token: SecretStr                        # shown once; its sha256 is the oaf.credentials row
    delegation_id: str                      # dlg_…
    buyer_id: str                           # ten_… of the buyer, for the publisher's own bookkeeping
    actions: frozenset[str]
    expires_at: datetime

class SupportGrant(BaseModel):
    id: str                                 # sgr_…
    publisher_name: str                     # shown to the buyer; the buyer sees no publisher id
    buyer_id: str | None                    # ten_…; set only in the publisher's own listing
    actions: frozenset[SupportAction]
    reason: str
    state: Literal["requested", "approved", "rejected", "revoked", "expired"]
    requested_at: datetime
    duration_hours: int
    expires_at: datetime | None             # set on approval

class BuyerApiKey(BaseModel):
    api_key_id: str                         # key_…
    value: SecretStr                        # shown once
    role: Literal["admin"]                  # buyer's-first-key ruling: an admin-role key of the buyer
    expires_at: datetime                    # created + the buyer first-key lifetime (M01, default 90 days)

class BuyerCreated(BaseModel):
    tenant: TenantState                     # the new buyer, incl. its id
    api_key: BuyerApiKey                    # ruling R16: the buyer's first credential, shown once

class TenantExport(BaseModel):
    id: str                                 # exp_…
    state: Literal["queued", "running", "done", "failed"]
    download_url: str | None                # an M18 short-lived link once done
    error_key: str | None

class Tenants(Protocol):
    async def get_tenant_state(self, ctx: TenantContext) -> TenantState:
        """State of the caller's derived tenant (M1 uses it to admit or refuse every credential)."""

    async def create_personal_tenant(self, name: str, language: str, owner_user_id: str,
                                     setup_token_hash: str | None = None) -> TenantRef:
        """Sign-up (oaf-auth, after the email is verified) or the first admin (M17's setup token): a standard
        tenant, its owner membership and (in oaf-api) its key, in one transaction; no credential exists yet. In oaf-auth
        this transaction enqueues the durable `create_tenant_key` job (oaf.enqueue_signup_key_job) and the
        key is created after it commits, by M03.create_tenant_key_for_signup (M3's key worker, or an
        internal call from oaf-auth as a fast path; rulings R23, T11, T13); in oaf-api,
        M03.create_tenant_key_for runs in-process."""

    async def create_buyer_tenant(self, ctx: TenantContext, name: str, language: str) -> BuyerCreated:
        """Create a buyer under the caller's publisher tenant, with its key and its first API key
        (M01.mint_buyer_api_key with the `create` lifecycle row of this transaction, rulings R16, R34);
        refuses a caller that is a buyer or not a publisher. The publisher receives a buyer key only here,
        once; rotation is the key's own (M01 rotateCurrentApiKey, audited in the buyer's log), and any
        later publisher access goes through installation-scoped access or a buyer-approved support grant."""

    async def list_buyer_tenants(self, ctx: TenantContext, params: PageParams) -> Page[TenantState]:
        """The caller's children, lifecycle state only."""

    async def get_buyer_tenant(self, ctx: TenantContext, buyer_id: str) -> TenantState:
        """One of the caller's own children (getBuyerTenant), lifecycle state only; any other id is
        tenant.not_found (ruled 2026-11-01)."""

    async def suspend_buyer(self, ctx: TenantContext, buyer_id: str, reason: str | None) -> TenantState:
        """The publisher (ctx) suspends one of its buyers."""

    async def reactivate_buyer(self, ctx: TenantContext, buyer_id: str) -> TenantState:
        """The publisher (ctx) reactivates one of its buyers (6.2); refused with
        tenant.suspended_by_operator unless the publisher suspended it (suspended_by = 'publisher')."""

    async def suspend_as_operator(self, ctx: TenantContext, workspace_id: str,
                                  reason: str | None) -> TenantState:
        """The installation operator suspends any workspace; no tenant scope (ADR 0020 point 4)."""

    async def reactivate_as_operator(self, ctx: TenantContext, workspace_id: str) -> TenantState:
        """The installation operator reactivates any workspace."""

    async def set_publisher_status_as_operator(self, ctx: TenantContext, workspace_id: str,
                                               is_publisher: bool) -> TenantState:
        """The installation operator makes a workspace a publisher, or not (ruling R16)."""

    async def list_workspaces_for_operator(self, ctx: TenantContext, params: PageParams,
                                           state: TenantStateName | None = None) -> Page[WorkspaceSummary]:
        """The installation operator lists every workspace (listWorkspacesForOperator), through the
        list_workspaces_for_operator definer; returns only WorkspaceSummary's fields; no tenant scope."""

    async def delete_current_tenant(self, ctx: TenantContext, confirm_name: str) -> TenantState:
        """Owner deletes; runs the deletion transaction below; 30-day grace starts."""

    async def delete_buyer_tenant(self, ctx: TenantContext, buyer_id: str) -> TenantState:
        """Publisher deletes its buyer, under the **publisher's** credential, through
        m02_tenancy.delete_buyer_tenant (ruling R21): every step acts on the buyer read from the verified
        link row; nothing ctx-keyed runs, so the publisher's own keys and credentials are never touched."""

    async def restore_current_tenant(self, ctx: TenantContext) -> TenantState:
        """Owner undoes a deletion inside the grace, signed in through createRestoreSession
        (oaf.mint_restore_session, ruling R16); creates a new tenant key (M03.create_tenant_key), or, when
        the tenant's signup row is still `pending_key`, enqueues a fresh create_tenant_key job instead
        (oaf.enqueue_signup_key_job; T16); secrets and files stay destroyed."""

class PublisherAccess(Protocol):
    async def may_publisher(self, ctx: TenantContext, action: PublisherAction,
                            item_installation_id: str | None = None) -> PublisherDecision:
        """'May publisher P do X in buyer B': ctx is the publisher's credential in the buyer
        (delegation) or the publisher's own credential for buyer.* actions; audits a refusal."""

    async def delegation_actions(self, ctx: TenantContext) -> frozenset[str]:
        """Actions the presented delegation credential allows (M1 calls this inside authorize)."""

    async def issue_delegation_token(self, ctx: TenantContext, *, installation_id: str | None = None,
                                     support_grant_id: str | None = None,
                                     actions: Sequence[str]) -> DelegationToken:
        """Publisher asks to act in one buyer; checks link, installation or grant, and actions; a grant's
        delegation never outlives the grant."""

    async def issue_install_delegation(self, ctx: TenantContext,
                                       buyer_id: str) -> tuple[DelegationToken, str]:
        """M14 in-process, and `createInstallDelegation` from outside (2027-01-01, glue#57): the
        publisher's first install into its own buyer (6.2: no grant needed).
        A delegation with action `installation.manage`, scoped to a **new** installation id that
        oaf.mint_install_delegation allocates and records; returns (token, installation_id). M14 uses that
        id for the installation it creates."""

    async def record_installation_access(self, ctx: TenantContext, installation_id: str,
                                         publisher: TenantRef) -> None:
        """M14, at install: the buyer (ctx) gives `publisher` standing access to this installation only."""

    async def end_installation_access(self, ctx: TenantContext, installation_id: str) -> None:
        """M14, at uninstall: access ends at once; outstanding delegations for it are revoked through
        M01.revoke_delegations(installation_id=…) in the same transaction."""

class SupportGrants(Protocol):
    async def request(self, ctx: TenantContext, buyer_id: str, actions: Sequence[SupportAction],
                      duration: timedelta, reason: str) -> "SupportGrant":
        """Publisher requests time-boxed access beyond its installations."""

    async def decide(self, ctx: TenantContext, grant_id: str, approve: bool) -> "SupportGrant":
        """A buyer admin approves or rejects; approval starts the clock."""

    async def revoke(self, ctx: TenantContext, grant_id: str) -> "SupportGrant":
        """Buyer admin (or the requesting publisher) ends the grant; its delegations are revoked at once
        through M01.revoke_delegations(support_grant_id=…) in the same transaction."""

    async def list_for_buyer(self, ctx: TenantContext, params: PageParams) -> Page["SupportGrant"]:
        """Grants in the caller's tenant, all states."""

    async def list_for_publisher(self, ctx: TenantContext, params: PageParams) -> Page["SupportGrant"]:
        """Grants the caller's tenant requested."""

class TenantExports(Protocol):
    async def start_export(self, ctx: TenantContext) -> "TenantExport":
        """Owner starts an export of agents, workflows and run history."""

    async def get_export(self, ctx: TenantContext, export_id: str) -> "TenantExport":
        """State of one export, with a download link (M18) once done."""
```

The `Errors` column is a list of codes, not a mapping from inputs to codes. **Which single code each
operation answers for both "no such id" and "not yours" is section 3's *Identity refusals* table**, and
it governs this column as well as the HTTP table; a row here that named two of those codes would be an
enumeration oracle, and `check_contracts.py` check 9 refuses it.

| Operation | Callers (service identities) | Credential kinds | Idempotency key | Errors |
|---|---|---|---|---|
| `get_tenant_state` | `oaf-api` (in-process: M1 resolver), `oaf-auth`, `oaf-orchestrator`, `oaf-triggers`, `oaf-runner` | `session`, `api_key`, `run`, `delegation`, `job` | no (read) | `tenant.not_found` |
| `create_personal_tenant` | in-process in `oaf-auth` (sign-up, after the email is verified; database role `oaf_auth`; the key afterwards through the `create_tenant_key` job it enqueues and `M03.create_tenant_key_for_signup`, rulings R23, T11, T13) and in `oaf-api` (M17 first admin, with the setup token) | **none** (no tenant exists yet; ADR 0020 point 4) | yes | `tenant.id_tombstoned`, `vault.unavailable` (in `oaf-api` the whole creation rolls back; in sign-up the key is created by the durable job, T13) |
| `create_buyer_tenant` | `oaf-api` | `session`, `api_key` | yes | `tenant.buyer_cannot_have_children`, `tenant.not_publisher`, `tenant.suspended` |
| `issue_install_delegation` | `oaf-api` (in-process: M14) | `session`, `api_key` (publisher) | yes | `tenant.not_parent`, `tenant.suspended` |
| `list_buyer_tenants` | `oaf-api` | `session`, `api_key` | no | — |
| `get_buyer_tenant` | `oaf-api` (the `getBuyerTenant` route, served by `m02_tenancy.get_buyer_tenant(uuid)` and not by filtering `list_buyer_tenants`) | `session`, `api_key` | no (read) | `tenant.not_found` |
| `suspend_buyer`, `reactivate_buyer` | `oaf-api` | `session`, `api_key` (publisher) | yes | `tenant.not_parent`, `tenant.invalid_state`, `tenant.suspended_by_operator` (reactivate) |
| `suspend_as_operator`, `reactivate_as_operator`, `set_publisher_status_as_operator` | `oaf-api` | `session` of the operator, checked by `M01.require_operator`; acts on no tenant's data | yes | `tenant.not_found`, `tenant.invalid_state`, `auth.operator_required` |
| `list_workspaces_for_operator` | `oaf-api` | `session` of the operator, checked by `M01.require_operator`; reads no tenant's data | no | `auth.operator_required`, `request.bad_cursor` |
| `delete_current_tenant`, `restore_current_tenant` | `oaf-api` | `session` (owner) | yes | `tenant.confirmation_mismatch`, `tenant.invalid_state`, `tenant.grace_expired`, `tenant.has_buyers` |
| `delete_buyer_tenant` | `oaf-api` | `session`, `api_key` (publisher) | yes | `tenant.not_found`, `tenant.invalid_state` |
| `may_publisher` | `oaf-api` (in-process) | `session`, `api_key`, `delegation` | no | — (returns a decision) |
| `delegation_actions` | `oaf-api` (in-process: M1), `oaf-orchestrator`, `oaf-triggers` | `delegation` | no | — |
| `issue_delegation_token` | `oaf-api` | `session`, `api_key` (publisher) | yes | `tenant.no_access`, `tenant.action_not_allowed`, `tenant.grant_not_active`, `tenant.suspended` |
| `record_installation_access`, `end_installation_access` | `oaf-api` (M14) | `session`, `api_key`, `delegation` | yes | `tenant.installation_not_allowed` |
| `SupportGrants.request` | `oaf-api` | `session`, `api_key` (the publisher; never `delegation`) | yes | `tenant.not_parent`, `tenant.grant_duration_too_long` |
| `SupportGrants.decide` | `oaf-api` | `session` only — never `api_key` or `delegation`, so a publisher cannot approve its own grant (`set_support_grant_state`) | yes | `tenant.grant_not_found`, `tenant.grant_invalid_state` |
| `SupportGrants.revoke` | `oaf-api` | `session`, `api_key` (the buyer's admin or the requesting publisher; never `delegation`) | yes | `tenant.grant_not_found`, `tenant.grant_invalid_state` |
| `SupportGrants.list_for_buyer`, `SupportGrants.list_for_publisher` | `oaf-api` | `session`, `api_key` (never `delegation`) | no | `request.bad_cursor` |
| `TenantExports.start_export` | `oaf-api` | `session` (owner) | yes | `tenant.export_in_progress` |
| `TenantExports.get_export` | `oaf-api` | `session` (owner) | no (read) | `tenant.export_not_found` |

### Cross-tenant definers (ruling R21)

ADR 0014 measured that a definer owned by the table owner runs under FORCE and sees only the caller's
derived tenant's rows. So every M2 operation that touches **another** tenant's rows (a publisher on its
buyers, the operator on any workspace, sign-up with no tenant yet) runs through a definer in
`m02_tenancy` **owned by `oaf_tenancy`** (`NOLOGIN BYPASSRLS`, limited by grants to M2's tenancy tables,
`oaf.tenant_links`, `oaf.support_grant_links` and `oaf.lifecycle_ops`, as `oaf_fleet` is; created in M01's
role set, with its per-table grants in M01 section 1). Each one, **inside the function**:

0. **checks the caller's credential kind** (fix round 2, ruling R35) with `oaf.current_credential_kind()`
   against the kinds the table below admits. BYPASSRLS removes the database's own confinement of
   delegations (ADR 0014), so the definer restores it: tenant-lifecycle, membership and support-grant
   definers refuse `delegation`, `run`, `job`, `broker`, `approval_link` and `file_link` credentials, so a
   publisher's delegation into a buyer can never approve its own grant, delete or restore the buyer, or
   create a tenant; delete and restore of the caller's own tenant admit only an owner's `session`;
1. verifies the caller: the caller's derived tenant (`oaf.current_tenant()`) is the `parent_id` on the
   target's `oaf.tenant_links` row, **or** `oaf.current_credential_is_operator()` is true, **or** (sign-up
   only) the calling role is `oaf_auth` / a valid setup token is presented;
2. takes the **target** tenant id from that verified row. An argument only selects which row to look at;
   the function never writes to a tenant id taken from ctx or from a free argument, and refuses a
   target equal to the caller's derived tenant on every buyer and operator operation;
3. for a lifecycle step, inserts an `oaf.lifecycle_ops` row (`target_tenant_id`, `op`, `by`, the current
   `txid`) and passes **its id** to the `…_for` definers of M3 and M1, which read the target from it;
4. keeps `oaf.tenant_links` (and `oaf.support_grant_links`) in step with the row it changed, writes M2's
   `outbox` row, and returns only lifecycle fields (never another tenant's data).

| Definer (`m02_tenancy.`) | Executable by | Admits kinds (step 0) | Verifies | Does |
|---|---|---|---|---|
| `create_personal_tenant(text, text, uuid, text)` | `oaf_auth` (sign-up), `oaf_app` (first admin: refused unless the last argument passes `oaf.check_setup_token`) | none (no credential exists yet; any presented credential is refused) | the role / the setup token | generates the tenant id inside (never from input), refuses a tombstoned id (`oaf.tenant_id_tombstoned`), inserts `tenants`, `tenant_links` and a `create` lifecycle row with `by` = `signup` or `setup` and `owner_user_id` = the user, calls `oaf.create_owner_membership(lifecycle_id)` (ruling R36: tenant and user from that row); returns `(tenant_id, lifecycle_id)`. The caller then stores the tenant key: in `oaf-api` in the same transaction through `M03.create_tenant_key_for`; in `oaf-auth` after this transaction commits, through the internal call `M03.create_tenant_key_for_signup(lifecycle_id)`, since `oaf_auth` holds no grant on any M3 function (rulings R23, T11) |
| `create_my_workspace(text, text)` (A178, amended 2026-12-09; `RETURNS TABLE(tenant_id uuid, lifecycle_id uuid, membership_id uuid)`) | `oaf_app` | `session` only (any other kind, or no subject: 42501) | `oaf.current_subject()`; the installation setting through M1's `oaf.may_create_workspace()`, asked inside the body (`auth.operator_required` when no) | backs `createMyWorkspace` (M01 section 3). Validates the name (trimmed non-empty, at most 200) and language (`en` / `es`) with 22023; then writes exactly what A56 writes for a sign-up: the tenant, its `tenant_links` row, a `create` lifecycle row **by `signup`** with the subject as `owner_user_id` and key state `pending_key`, the owner membership through `oaf.create_owner_membership` and the durable key job through `oaf.enqueue_signup_key_job`; the `tenancy.tenant.created` event carries `actor_kind = 'session'`. `by = 'signup'` here means *a person's own workspace*, made at sign-up or later by that person; the event's actor tells the two apart. Reusing it keeps the key worker, A141's `setting_up`, A63's restore and `login_memberships` unchanged. Owner `oaf_tenancy`. Returns no tenant id to the caller (ruling R9) |
| `create_buyer_tenant(text, text)` | `oaf_app` | `session`, `api_key` | caller's derived tenant is a publisher and not a buyer | inserts the child with `parent_id` = the caller's derived tenant, `tenant_links`, a `create` lifecycle row (`by = 'publisher'`); returns `(tenant_id, lifecycle_id)`; the caller then mints the buyer's one key with `M01.mint_buyer_api_key(lifecycle_id)` in this transaction (R34) |
| `list_buyer_tenants(text, int, text)`, `get_buyer_tenant(uuid)` | `oaf_app` | `session`, `api_key` | `parent_id` = caller's derived tenant | lifecycle fields of the caller's children only |
| `set_buyer_suspended(uuid, boolean, text)` | `oaf_app` | `session`, `api_key` | parent link | suspend: `state`, `suspended_by = 'publisher'`; reactivate: refused with `tenant.suspended_by_operator` unless `suspended_by = 'publisher'` |
| `delete_buyer_tenant(uuid)` | `oaf_app` | `session`, `api_key` | parent link; child not already deleted | the deletion steps below **for the child**: state, purge schedule, `delete` lifecycle row, event, then `oaf.destroy_tenant_keys_for`, `oaf.enqueue_tenant_purge_for`, `oaf.revoke_tenant_credentials_for` with the lifecycle id |
| `delete_current_tenant(text)`, `restore_current_tenant()` | `oaf_app` | `session` of an owner (incl. the restore session) | target = the caller's derived tenant (a tenant acting on **itself**) | state, `purge_schedule`, `tenant_links`, lifecycle row; restore refuses after `purge_after`; restoring a deletion made by the publisher (`by = 'publisher'`) is allowed and also writes `tenancy.buyer.restored` in the publisher's tenant (R39); **restore refuses a buyer whose publisher is deleted**: after its own two row locks and state checks and before it claims the grace, `restore_current_tenant` takes `FOR UPDATE` on the **parent's** `oaf.tenant_links` row and raises `tenant.invalid_state` with `DETAIL = 'publisher_deleted'` when that row is `deleted` or absent (fail closed). A62 holds the publisher's own `tenant_links` row from before it looks for live buyers, so a restore racing the publisher's deletion serialises on that row: whichever runs second reads committed state and refuses, the restore with `tenant.invalid_state`, the deletion with `tenant.has_buyers`. The parent's row is locked last, and nothing that locks it goes on to lock a buyer's row, so no pair waits both ways (accepted 2026-11-05, oaf-api#219, PR #274) |
| `set_workspace_suspended_as_operator(uuid, boolean, text)`, `set_workspace_publisher_status(uuid, boolean)`, `list_workspaces_for_operator(text, int, text)` | `oaf_app` | `session` | `oaf.current_credential_is_operator()` (which does not check a recent second factor: `M01.require_operator` does that first, minor m11) | lifecycle fields only (`id`, `name`, `kind`, `state`, `created_at`); operator suspension sets `suspended_by = 'operator'` |
| `request_support_grant(uuid, text[], interval, text)`, `list_requested_support_grants(int, text)` | `oaf_app` | `session`, `api_key` | parent link / `publisher_tenant_id` = caller's derived tenant | writes the grant row in the **buyer's** tenant and its `oaf.support_grant_links` row |
| `my_workspaces(uuid, int)` (A141; parameters `p_after uuid`, `p_limit integer`; `RETURNS TABLE(membership_id uuid, workspace_name text, role text, state text)`) | `oaf_app` (owner `oaf_tenancy`) | `session` only (any other credential: `auth.credential_kind_not_accepted`) | the caller's own memberships (user from `oaf.current_subject()`) | backs `listMyMemberships`. `state` is `setting_up` when the tenant is `active` and its `signup` `create` lifecycle row has `key_state = 'pending_key'`, else `active`, `suspended` or `deleted`; deleted rows only while `purge_after > now()`. Ordered by membership id; the cursor is the last membership id; a NULL `p_after` starts from the beginning; `p_limit` 1..100, NULL means 50, out of range is `request.validation` (ruled 2026-11-03 (run-ahead), review round 1); the tenant id is never returned (ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131) |
| `operator_workspace_directory(uuid, int, text, uuid[])` (parameters `p_after`, `p_limit` 1–201, `p_search`, `p_ids`; `RETURNS TABLE(id uuid, name text, kind text, state text, created_at timestamptz, member_count integer, owner_ids uuid[])`) | `oaf_app` (owner `oaf_tenancy`) | `session` | `oaf.current_credential_kind() = 'session'` and `oaf.current_credential_is_operator()`, else 42501 | reads `tenants` and `oaf.memberships` (`user_id`, `tenant_id`, `role`); no workspace data; writes nothing |
| `set_support_grant_state(uuid, text)` | `oaf_app` | approve, reject: `session` only; revoke: `session`, `api_key` | caller is the grant's buyer (approve, reject, revoke) or its publisher (revoke only) | state change on the grant and its link row |
| `record_delegation(uuid, uuid, uuid, text[], text)` (A70; parameters `p_delegation uuid, p_installation uuid, p_grant uuid, p_actions text[], p_credential text`; `RETURNS timestamptz`; **replaces** `record_delegation(uuid, uuid, uuid, text[], timestamptz)`, which is dropped; ruled 2026-11-04, oaf-api#138 S1, S3) | `oaf_app` | `session`, `api_key` | the installation's or grant's publisher = caller's derived tenant; a grant that is unknown, not the caller's, or whose buyer is the caller answers `tenant.no_access`, and `tenant.grant_not_active` only for the caller's own grant that is not approved or has expired | the metadata row in the buyer's `delegations`, tied to its credential: `p_credential` is the sha256 of the value the caller has just minted, and the definer asks `oaf.minted_delegation(text, uuid, uuid)` (A149) for the one live delegation this transaction minted from the caller's own credential for exactly that installation or grant; it records that credential's `credential_id`, and the row's expiry is the credential's own, never a value the caller states. Returns that expiry |
| `delegation_buyer(uuid, uuid)` (A147; parameters `p_installation uuid, p_grant uuid`, exactly one non-NULL; `RETURNS TABLE (buyer_id uuid, active boolean)`; `STABLE`; owner `oaf_tenancy`; worker ruling on oaf-api#138, accepted by the coordinator) | `oaf_app` | `session`, `api_key` | the installation's `publisher_tenant_id`, or the grant's `publisher_id`, is the caller's derived tenant and the buyer is not the caller | the buyer of the caller's own installation or support grant, and whether that grant is live (`approved` and unexpired; always true for an installation); **no row** for anything else, so the publisher learns nothing about a row that is not its own. The publisher needs the buyer before it mints, because a delegation value carries its buyer's id (README C73) |
| `parent_workspace_name()` (A148; no argument; `RETURNS text`; `STABLE`; owner `oaf_tenancy`; ruled 2026-11-04, oaf-api#138 S4) | `oaf_app` | `session`, `api_key` | the caller's own `oaf.tenant_links` row | the `name` of the caller's own parent workspace and nothing else; `NULL` for a workspace with no parent. It takes no argument, so it cannot be pointed at another tenant. Backs `SupportGrant.publisher_name` |
| `restored_buyer(uuid)` (A161; parameter `p_event uuid`, the event id `oaf.dequeue_event_job` returns; `RETURNS TABLE (buyer_id uuid, buyer_name text)`; `STABLE`; owner `oaf_tenancy`, which gains `SELECT (id, tenant_id, type, payload)` on `m02_tenancy.outbox`; worker ruling on oaf-api#363, same shape as A147) | `oaf_worker` only, pinned: **out of the API's reach**, since `oaf_app` holds no grant on it | `job` only (42501 for any other kind or none) | the event is in the caller's own `outbox` and of type `tenancy.buyer.restored`, and the buyer its payload names is still the caller's own child (`oaf.tenant_links.parent_id` = the caller's derived tenant, not the caller itself) | the id and `name` of that buyer and nothing else; **no row** for anything else, one answer for an unknown, foreign or wrong-type event. It tells the publisher nothing it does not already hold: the buyer is its own child and its own listing shows the same name. M13's `buyer_restored` consumer reads it so the mail to the publisher's owners and admins names the buyer (R39), since the worker sees no payload (A76, R33, R38) |

`test_operator_cannot_read_workspace_data_through_lifecycle_definers`,
`test_publisher_cannot_destroy_own_keys_through_buyer_operation` and
`test_tenancy_definers_refuse_delegation_run_and_job_at_the_database` (section 7) hold this boundary.

**The delegation's own read path** (ruled 2026-11-04, oaf-api#138 S1; migrated by M2's chain, in `oaf`):

| Function | Executable by | Notes |
|---|---|---|
| `oaf.current_delegation_actions()` (A146; `RETURNS text[]`, `STABLE`) | `oaf_app` | backs `delegation_actions`: the `actions` of the live `delegations` row whose `credential_id` is the presented credential's (`oaf.current_credential_id()`), in the presented credential's tenant, unexpired, and for a support-grant delegation only while the grant is approved and unexpired; `{}` for any other credential and for any other kind. The only read of `delegations` a delegation has. **Owner `oaf_tenancy`, not `oaf_owner`**: `delegations` is `FORCE ROW LEVEL SECURITY` and owned by `oaf_owner`, which does not bypass it, so a definer owned by it is held to the wall that refuses a delegation and reads nothing for exactly the credential it exists to answer (measured by mutation; accepted by the coordinator on oaf-api#138). `oaf_tenancy` gains `EXECUTE` on `oaf.current_credential_id()` for it |

### The deletion transaction

Both forms run in **one** `scoped_transaction` (design 6.2; ADR 0006 rule 10 and A6; ADR 0016 point 5).
The audit entry and the event are written **before** any credential is removed: every RLS policy
re-derives the tenant from a live credential row (rules 15), so a write after the credential is gone
would be refused and roll the whole deletion back.

**A tenant deleting itself** (`delete_current_tenant`, owner's session):

**A publisher that still has buyers cannot delete itself** (ruled 2026-11-04):
`delete_current_tenant` refuses 409 `tenant.has_buyers` while any buyer whose `parent_id` is the caller's
tenant is not itself `deleted`; the owner deletes the buyers first. So the grace-end purge never meets a
publisher whose `tenants` row is still referenced by a live buyer, and A26 also deletes the rows in its
buyers' tenants that name the purged publisher (support grants, delegations), for buyers deleted earlier in
the grace. A buyer's data is never destroyed as a side effect of its publisher leaving.


1. `m02_tenancy.delete_current_tenant(confirm_name)`: `state = 'deleted'`, `deleted_at`,
   `purge_after = deleted_at + 30 days`, `purge_schedule` row, `tenant_links`;
2. emit `tenancy.tenant.deleted` (same transaction, rules 4);
3. `M13.record_audit` — "tenant deleted";
4. `M03.destroy_tenant_keys()` (ctx-based; the tenant acting on itself) — secrets, `file_keys`, minted
   tokens, publisher keys and every key version, so every secret and stored file of the tenant is
   unreadable at commit;
5. `oaf.enqueue_tenant_purge()` — the tombstone row in M18's `tenant_tombstones`;
6. `M01.revoke_tenant_credentials()` — **last**: removes **all** the tenant's `oaf.jobs` and
   `oaf.credentials` rows, whatever their state (Task 8A ruling on A6).

**A publisher deleting its buyer** (`delete_buyer_tenant`, publisher's `session` or `api_key`; ruling
R21): steps 1–2 and 4–6 run **inside** `m02_tenancy.delete_buyer_tenant(buyer_id)` for the child read
from the verified link row, with a `delete` lifecycle row: `oaf.destroy_tenant_keys_for(lifecycle_id)`,
`oaf.enqueue_tenant_purge_for(lifecycle_id)`, `oaf.revoke_tenant_credentials_for(lifecycle_id)`. Step 3
is `M13.record_audit` under the publisher's credential, in the **publisher's** log ("buyer deleted"),
written before the definer runs. The buyer's own log gets **no** entry (minor m10): the publisher holds
no credential in the buyer, and the buyer's credentials are removed in this transaction; the buyer's
owners see the deletion as the tenant's state and the `tenancy.tenant.deleted` event with `by:
"publisher"`. **No ctx-keyed key, purge or credential operation runs in this form**,
so the publisher's own keys and credentials cannot be touched; each `…_for` definer also refuses a
target equal to the caller's derived tenant.

A failure at any step rolls back the whole deletion. **What undo cannot bring back:** secrets
(reconnect connections, 6.2) and stored files (their keys are gone, ADR 0006 rule 5); the restore
screen says so. **What undo turns back on:** the tenant's state and its owners' sign-in. Triggers (M11)
and outbound deliveries (M12) that deletion stopped stay stopped until an owner re-enables them, and the
restore screen says so: the connections they use lost their secrets anyway. Restore creates a new tenant
key (`M03.create_tenant_key`) in its transaction, so new secrets can be stored at once.

### Grace-end purge

At `purge_after`, the tenant's rows in every module are removed and its `tenants` row is deleted; M18's
purge of bytes then becomes claimable (it needs the `tenants` row gone, ADR 0006 rule 10). Ruling R16
(with R6) decides the mechanism: this is **installation maintenance** run by the maintenance role (the
login `oaf_files_maintenance` of `oaf-files-maintenance`, amended 2026-11-16, oaf-api#406), keyed
on M2's own `purge_schedule` rows (the ADR 0006 pattern):

1. `oaf.claim_grace_end_purge()` returns one tenant whose `purge_after` has passed and marks the
   `purge_schedule` row claimed;
2. for each module schema with tenant tables, the module's own maintenance definer
   `<schema>.purge_tenant_rows(uuid)` deletes that tenant's rows; each refuses unless
   `oaf.tenant_purge_claimed(uuid)` is true. The definers are listed, one per module, in the cross-check
   amendments (`contracts/README.md`); each is written and owned by its module;
3. `oaf.purge_tenant_authority_rows(uuid)` deletes the tenant's rows in M1's `oaf` tables:
   `memberships`, any `credentials` left, `credential_grants`, `jobs`, `installations` (as buyer and as
   publisher), `broker_tokens`, `support_grant_links`, `lifecycle_ops` whose target is the tenant (fix
   round 2, minor m3; it holds no foreign key), `tenant_links` (fix round 1; the `tenants` row's foreign
   keys would otherwise refuse step 4);
4. `oaf.complete_grace_end_purge(uuid)` deletes the `tenants` and `purge_schedule` rows and emits
   `tenancy.tenant.purged` into the installation stream.

A failure leaves the claim to be retried; the purge never names a tenant from input.

**The hold is reported** (accepted 2026-11-05, oaf-api#219, PR #274). Step 1 does not offer a tenant that any `tenants` row still names as its parent, which is how a publisher that deleted itself while a buyer of its own was inside its grace waits for that buyer. **`oaf.count_purges_held_by_buyers()`** (A154; `RETURNS bigint`, `STABLE`; in `oaf`, migrated by M2's chain; owner `oaf_purge`, because every table it reads is `FORCE` row-level security and the maintenance call carries no tenant credential; `EXECUTE` to the maintenance role `oaf_maint` only, pinned) counts the due, still-`deleted` tenants step 1 passes over on step 1's own three conditions (grace ended, `tenants` row still `deleted`, some `tenants` row names it as parent), so the count and the skip cannot drift apart. The grace-end purge run reads it after each run and logs a non-zero count as a warning; it is a count and names no tenant, and failing to read it never fails a finished run.

### Definer functions M2 calls (in `oaf`, migrated by M1)

| Function | Executable by | Notes |
|---|---|---|
| `oaf.mint_delegation(text, uuid)` | `oaf_app` | ADR 0014: buyer from `oaf.installations`; refused under a resolver bug and for the buyer's own session. Called through `M01.mint_delegation_credential`. The delegation lives **15 minutes** (Open question 7; ruled 2026-11-04, oaf-api#138 S3) |
| `oaf.minted_delegation(text, uuid, uuid)` (A149) | `oaf_tenancy` only (called inside `record_delegation`) | ruled 2026-11-04, oaf-api#138 S1: owner `oaf_minting`; the delegation this transaction minted from the caller's own credential, for exactly the installation or grant named, live: its `credential_id`, buyer and expiry, or no row (M01 section 2) |
| `oaf.mint_delegation_for_grant(text, uuid)` | `oaf_app` | **proposed** (fix round 1; OQ 4): the support-grant form; buyer and publisher from `oaf.support_grant_links`; expiry capped at the grant's |
| `oaf.mint_install_delegation(text, uuid)` | `oaf_app` | **proposed** (fix round 1): first install into a buyer; parent link from `oaf.tenant_links`; called through `M01.mint_install_delegation` |
| `oaf.revoke_delegations(uuid, uuid)` | `oaf_app` | **proposed** (fix round 1): through `M01.revoke_delegations` |
| `oaf.enqueue_tenant_purge()` | `oaf_app` | ADR 0006 A3: tenant from the deleting credential's derived tenant (**self-deletion only**) |
| `oaf.enqueue_tenant_purge_for(uuid)`, `oaf.revoke_tenant_credentials_for(uuid)` | `oaf_tenancy` | **proposed** (R21): target from the lifecycle row; used by `delete_buyer_tenant` |
| `oaf.record_installation_access(uuid, uuid)` | `oaf_app` | **proposed** (ADR 0014 *Installation writes*: "must check the parent link at install time", read from `oaf.tenant_links`); OQ 3 |
| `oaf.mint_buyer_api_key(uuid)` | `oaf_app` | **proposed** (rulings R16, R21, R34): the argument is `create_buyer_tenant`'s `create` lifecycle row of this transaction, so the key is minted once, at creation; called through `M01.mint_buyer_api_key` |
| `oaf.mint_restore_session(uuid, text, uuid, uuid)` | `oaf_auth` | **proposed** (ruling R16); the owner's login to undo a deletion (`createRestoreSession`). The fourth argument is the required refresh family (ruled 2026-11-03 (run-ahead), oaf-api#158); this row said three until 2027-01-01 |
| `oaf.claim_grace_end_purge()`, `oaf.complete_grace_end_purge(uuid)`, `oaf.tenant_purge_claimed(uuid)`, `oaf.purge_tenant_authority_rows(uuid)` | maintenance role | **proposed** (rulings R6, R16; the last from fix round 1) |
| `oaf.tenant_id_tombstoned(uuid)` | `oaf_app`, `oaf_auth` | **proposed** (ADR 0006 A6); called through `M18.is_tenant_id_tombstoned` and inside `create_personal_tenant` / `create_buyer_tenant` |
| `oaf.current_credential_is_operator()` | `oaf_app`, `oaf_auth` | **proposed** (fix round 1); the operator check inside the operator definers |
| `oaf.create_owner_membership(uuid)` | `oaf_tenancy` only (inside `create_personal_tenant`) | pinned (fix round 2, ruling R36): the argument is the `create` lifecycle row of this transaction; tenant and owner user come from that row; M01 OQ 3 |

**M2's own event definers** (fix round 2, rulings R33, R38; they replace fix round 1's
`oaf.tenant_lifecycle_event(uuid)`), migrated by M2:

| Function | Executable by | Notes |
|---|---|---|
| `m02_tenancy.read_outbox(bigint, int)` | `oaf_admission` (M1's admission cache) and `oaf_worker` (the lifecycle consumers of M9, M10, M11, M12, M14); never `oaf_app` (amended 2026-11-18, oaf-api#464) | owned by `m02_tenancy_outbox_reader` (`NOLOGIN BYPASSRLS`, `SELECT` on `m02_tenancy.outbox` only, now including its `xact` column, no other grant): event ids, types and the allowlisted id fields of whole finished transactions after a transaction cursor, ordered by `(xact, seq)`, each row carrying `xact`, the cursor to pass back; never a payload body (README A76, amended 2026-11-14, oaf-api#185, built in oaf-api PR #338) |
| `m02_tenancy.tenant_lifecycle_event(uuid)` | the maintenance role, and the owners of the `<schema>.on_tenant_lifecycle(uuid)` definers (M09, M10, M11, M14) | owned by the same `m02_tenancy_outbox_reader`: reads one `m02_tenancy.outbox` row by id and returns its tenant id and type (`suspended`, `reactivated`, `deleted`, `restored`) only; refuses any other event type |

## 3. Public API

The screen word is **workspace** (design 5); paths use `tenant` only where no tenant id is named.

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/tenant` | `getCurrentTenant` | — | `TenantState` | — | `session`, `api_key`, `run`, `delegation` |
| PATCH | `/v1/tenant` | `updateCurrentTenant` | `{name?, default_language?}` | `TenantState` | `tenant.suspended` | `session`, `api_key` (admin+) |
| POST | `/v1/tenant/deletion` | `deleteCurrentTenant` | `{confirm_name}` | `TenantState` (`deleted`, `purge_after`, backup bound text key) | `tenant.confirmation_mismatch`, `tenant.invalid_state`, `tenant.has_buyers` | `session` (owner) |
| POST | `/v1/tenant/restoration` | `restoreCurrentTenant` | — | `TenantState` | `tenant.invalid_state` (409; with `details.reason = "publisher_deleted"` when the workspace is a buyer whose publisher is deleted, so a caller can tell that case from a workspace that is not deleted; `details.reason` is answered only from the service's allowlist of definer reasons, never database text; oaf-api#219, PR #274), `tenant.grace_expired` | `session` (owner) |
| POST | `/v1/tenant/exports` | `createTenantExport` | — | `TenantExport` (`exp_…`) | `tenant.export_in_progress` | `session` (owner) |
| GET | `/v1/tenant/exports/{export_id}` | `getTenantExport` | — | `TenantExport` | `tenant.export_not_found` | `session` (owner) |
| POST | `/v1/buyer-tenants` | **`createBuyerTenant`** (allow-listed, R9) | `{name, default_language?}` | `BuyerCreated`: the new buyer's `TenantState` incl. its `id`, and its first `api_key` (`{api_key_id, value, role: "admin", expires_at}`) **shown once** (ruling R16; the buyer's-first-key ruling) | `tenant.buyer_cannot_have_children`, `tenant.not_publisher`, `tenant.suspended` | `session`, `api_key` (admin+) |
| GET | `/v1/buyer-tenants` | `listBuyerTenants` | `limit`, `cursor`, `state?` | `Page[TenantState]` | — | `session`, `api_key` |
| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | — | `TenantState` | `tenant.not_found` | `session`, `api_key` |
| POST | `/v1/buyer-tenants/{buyer_id}/suspension` | `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.invalid_state` | `session`, `api_key` (admin+) |
| POST | `/v1/buyer-tenants/{buyer_id}/reactivation` | `reactivateBuyerTenant` | — | `TenantState` | `tenant.not_parent`, `tenant.invalid_state`, `tenant.suspended_by_operator` | `session`, `api_key` (admin+) |
| DELETE | `/v1/buyer-tenants/{buyer_id}` | `deleteBuyerTenant` | — | `TenantState` | `tenant.not_found`, `tenant.invalid_state` | `session`, `api_key` (owner) — the publisher's own credential; the deletion runs through `m02_tenancy.delete_buyer_tenant` (R21) |
| POST | `/v1/buyer-tenants/{buyer_id}/support-grants` | `requestSupportGrant` | `{actions: SupportAction[], duration_hours, reason}` | `SupportGrant` (`sgr_…`) | `tenant.not_parent`, `tenant.grant_duration_too_long` | `session`, `api_key` (admin+) |
| GET | `/v1/requested-support-grants` | `listRequestedSupportGrants` | `limit`, `cursor` | `Page[SupportGrant]` | — | `session`, `api_key` |
| GET | `/v1/support-grants` | `listSupportGrants` | `limit`, `cursor`, `state?` | `Page[SupportGrant]` | — | `session`, `api_key` (admin+) |
| POST | `/v1/support-grants/{grant_id}/approval` | `approveSupportGrant` | — | `SupportGrant` | `tenant.grant_not_found`, `tenant.grant_invalid_state` | `session` (admin+) |
| POST | `/v1/support-grants/{grant_id}/rejection` | `rejectSupportGrant` | — | `SupportGrant` | same | `session` (admin+) |
| POST | `/v1/support-grants/{grant_id}/revocation` | `revokeSupportGrant` | — | `SupportGrant` | same | `session`, `api_key` (admin+, buyer or requesting publisher) |
| POST | `/v1/install-delegations` | `createInstallDelegation` | `{buyer_id}` | `{token, delegation_id, installation_id, actions, expires_at}` — token shown once | `tenant.not_parent`, `tenant.suspended` | `session`, `api_key` (publisher, admin+) |
| POST | `/v1/delegation-tokens` | `createDelegationToken` | `{installation_id? , support_grant_id?, actions[]}` (exactly one of the two) | `{token, delegation_id, buyer_id, actions, expires_at}` — token shown once | `tenant.no_access`, `tenant.action_not_allowed`, `tenant.grant_not_active`, `tenant.suspended` | `session`, `api_key` (publisher) |
| GET | `/v1/operator/workspaces` | `listWorkspacesForOperator` | `limit`, `cursor`, `state?` | `Page[{id, name, kind, state, created_at}]` — **no tenant data** | — | `session` (operator, second factor; no tenant scope) |
| GET | `/v1/operator/directory/workspaces` | `listWorkspaceDirectory` | `limit`, `cursor`, `search?` (part of the name) | `Page[{id, name, kind, state, created_at, member_count, owners: [{id, name, email}]}]` — no workspace data | `request.bad_cursor` | `session` (operator, second factor; no tenant scope; read only; see *Amendments (2026-12-09, operator directory)*) |
| POST | `/v1/operator/workspaces/{workspace_id}/suspension` | `suspendWorkspaceAsOperator` | `{reason?}` | same row | `tenant.not_found`, `tenant.invalid_state` | `session` (operator) |
| POST | `/v1/operator/workspaces/{workspace_id}/reactivation` | `reactivateWorkspaceAsOperator` | — | same row | same | `session` (operator) |
| PUT | `/v1/operator/workspaces/{workspace_id}/publisher-status` | `setWorkspacePublisherStatus` | `{is_publisher}` | same row | `tenant.not_found`, `tenant.invalid_state` | `session` (operator) |

**The `Errors` column is a vocabulary, not a mapping.** Which single code an operation answers for both
"no such id" and "not yours" is *Identity refusals* at the end of this section, which governs this table
and section 2's; a row that named two of those codes would be an enumeration oracle.

**Ids minted:** `ten_` (tenant), `sgr_` (support grant), `dlg_` (delegation), `exp_` (export).

**Tenant-id naming (ruling R9).** Only `createBuyerTenant` returns the id of a tenant that did not exist.
The `{buyer_id}` and `{workspace_id}` path parameters address a tenant **as an object the caller
administers** (its own child; any workspace for the operator) and never choose where the call acts:
publisher calls act in the publisher's tenant, operator calls in no tenant. Each such operation passes
`check_openapi` **only because it is on the explicit allowlist** in `contracts/README.md`
(`createBuyerTenant`, `getBuyerTenant`, `suspendBuyerTenant`, `reactivateBuyerTenant`,
`deleteBuyerTenant`, `requestSupportGrant`, `suspendWorkspaceAsOperator`,
`reactivateWorkspaceAsOperator`, `setWorkspacePublisherStatus`), never because of a parameter's name.
Fix round 1's `createBuyerApiKey` is **removed** (ruling R34): a publisher receives a buyer key only once,
from `createBuyerTenant`.

**Every state-changing call in a suspended tenant** is refused with `tenant.suspended`, except reads,
the owner's export, and the restore and reactivation paths (6.2: "owners can still log in, read, and
export"). M1 enforces the credential side (section 4 of M01).


**Actions** (ruled 2026-11-01; declared as `ActionSpec`s in `oaf-kernel`'s contract module, not in a fake, and checked with `M01.authorize`; operator routes use `M01.require_operator` and declare none):

| `ActionSpec.name` | Operations | `min_role` | `reads_only` | `shareable` | `run_scope` | `job_ok` |
|---|---|---|---|---|---|---|
| `tenancy.read` | `getCurrentTenant`, `listBuyerTenants`, `getBuyerTenant`, `listRequestedSupportGrants` | `viewer` | true | false | `none` | false |
| `tenancy.manage` | `updateCurrentTenant`, `createBuyerTenant`, `suspendBuyerTenant`, `reactivateBuyerTenant`, `requestSupportGrant`, `approveSupportGrant`, `rejectSupportGrant`, `revokeSupportGrant`, `createDelegationToken` | `admin` | false | false | `none` | false |
| `tenancy.support_grants.read` | `listSupportGrants` | `admin` | true | false | `none` | false |
| `tenancy.delete` | `deleteCurrentTenant`, `deleteBuyerTenant` | `owner` | false | false | `none` | false |
| `tenancy.export` | `createTenantExport`, `getTenantExport` (reads_only so a suspended tenant can still take its data out, 6.2) | `owner` | true | false | `none` | false |

`restoreCurrentTenant` declares no action: it is admitted only by the owner's restore session (`createRestoreSession`, R16), checked by M2's existing owner-and-restore-session test, because a deleted tenant's normal sessions are gone (ruled 2026-11-01). The publisher, parent-link and grant checks stay M2's own, after `authorize`. A `run` or `delegation` credential reads `getCurrentTenant` by its credential kind, not by role.


### Identity refusals: one code for "not yours" and "no such id"

**The rule.** An operation that can refuse a target both because **no such object exists** and because
**the object is not the caller's** answers the **same** error code for both, and the table below names
which one per operation. Under this contract, and in oaf-api, no operation of this module distinguishes
the two cases, so none is an enumeration oracle; and because each is uniform in itself, comparing two of them against each other
leaks nothing either.

**Why it is written down, 2026-11-04 (OpenAgenticFramework#170).** Section 2's `Errors` column and the
HTTP table above list each operation's codes **without saying which input produces which**, and the
mapping is the part that prevents the oracle. Left to the implementer, the natural mapping —
`tenant.not_found` for an id that is not there, `tenant.not_parent` for one that is but is not theirs —
*is* the oracle: a publisher may call `suspendBuyerTenant` on any id it likes, so the status code alone
would tell it which workspace ids exist on the installation, through an operation it is allowed to call.
Measured on oaf-api#123 before it was fixed: the caller's own id and a stranger's answered
`tenant.not_parent`/403, while a well-formed unused id and a malformed one answered
`tenant.not_found`/404. **What produced that leak was the absence of this mapping, not a wrong code** —
a list of codes cannot be wrong about a mapping it does not state — which is why the rule is here once,
governing both tables, rather than rediscovered per operation.

**The four cases each row below covers**, unless its last column says otherwise:

1. a well-formed id that names nothing;
2. a **malformed** id within the path parameter's declared length bound (80 characters in oaf-api) — refused
   with the same code, before the database sees it, because a parse failure answered differently is
   the same oracle (`request.bad_id` is not used on these paths). An id **over** the bound is refused
   `request.validation` (422) before the service runs, for every caller and every id alike, so it
   reveals nothing;
3. an object that exists and belongs to another workspace;
4. the caller's **own** id, which is never its own child (ruling R21).

The rule is about the code, not the latency: oaf-api's definers A60 (`suspend_buyer`,
`reactivate_buyer`), A61 (`delete_buyer_tenant`) and A69 (`SupportGrants.decide`, `revoke`) take the
target's row lock before checking that it is the caller's, so a refused call on a row another
transaction holds waits where one on an id that names nothing does not.

**Identity-refusal codes:** `tenant.not_found`, `tenant.not_parent`, `tenant.no_access`,
`tenant.installation_not_allowed`, `tenant.grant_not_found`, `tenant.export_not_found`.

Every row of section 2's operation table and of the HTTP table above names **exactly one** of these,
never two. The contract's statements of this mapping — section 2 and the HTTP table — and oaf-api
read the same. `oaf-kernel`'s fake does not yet: it answers `tenant.not_found` for an unknown id and
`tenant.not_parent` for a foreign one on `suspend_buyer`, `reactivate_buyer` and
`issue_install_delegation`, and its suite asserts no unknown id; that is oaf-kernel#112. The glue repository's `check_contracts.py` check 9
asserts the first two against this table, so a row that moves on its own fails instead of drifting.

| Operation (section 2) | `operationId` | The one code | Notes |
|---|---|---|---|
| `get_buyer_tenant` | `getBuyerTenant` | `tenant.not_found` (404) | ruled 2026-11-01 |
| `suspend_buyer` | `suspendBuyerTenant` | `tenant.not_parent` (403) | the suite's fixed choice; implemented on oaf-api#123 |
| `reactivate_buyer` | `reactivateBuyerTenant` | `tenant.not_parent` (403) | as above. `tenant.suspended_by_operator` is a **state** refusal on a buyer the caller has already been shown is its own |
| `delete_buyer_tenant` | `deleteBuyerTenant` | `tenant.not_found` (404) | the suite's one exception to `tenant.not_parent`, and the same code `getBuyerTenant` gives |
| `issue_install_delegation` | `createInstallDelegation` | `tenant.not_parent` (403) | a buyer id that is unknown, malformed, or not this publisher's. One code for all three, as `suspendBuyerTenant` gives: the operation became public on 2027-01-01 (glue#57) and a public door is where the enumeration oracle of oaf-api#123 would have been rebuilt |
| `issue_delegation_token` | `createDelegationToken` | `tenant.no_access` (403) | on the `installation_id` or the `support_grant_id`: unknown, malformed, or not the caller's, and a buyer equal to the caller. `tenant.grant_not_active` is a **state** refusal on a grant already known to be the caller's |
| `SupportGrants.request` | `requestSupportGrant` | `tenant.not_parent` (403) | case 4: oaf-api's definer A67 raises SQLSTATE 42501 for a buyer equal to the caller, so the service checks for its own id before calling it and answers this code |
| `SupportGrants.decide` | `approveSupportGrant`, `rejectSupportGrant` | `tenant.grant_not_found` (404) | a grant id that is unknown, malformed, or not in the caller's workspace. Case 4 does not arise: the id is a grant, not a tenant |
| `SupportGrants.revoke` | `revokeSupportGrant` | `tenant.grant_not_found` (404) | as above, where "the caller's" is the buyer **or** the requesting publisher |
| `TenantExports.get_export` | `getTenantExport` | `tenant.export_not_found` (404) | the target: an export id that is unknown, malformed, or another workspace's. Until exports are built (oaf-api#123) the shipped answer is `platform.unavailable` (503) for every id, which is uniform too |
| `record_installation_access`, `end_installation_access` | — (in-process, M14) | `tenant.installation_not_allowed` (403) | an installation id that is unknown, malformed, or not this buyer-and-publisher pair's |

**Not an identity refusal:** `get_tenant_state` and `getCurrentTenant` take no id and report the
caller's own derived tenant, so their `tenant.not_found` is about the caller's own row; and the operator
operations — `suspend_as_operator`, `reactivate_as_operator`, `set_publisher_status_as_operator`,
`list_workspaces_for_operator`, `suspendWorkspaceAsOperator`, `reactivateWorkspaceAsOperator`,
`setWorkspacePublisherStatus`, `listWorkspacesForOperator` — have no "not yours" case at all: the
operator may read **every** workspace through `listWorkspacesForOperator`, so `tenant.not_found` for an
id that names nothing discloses nothing it could not already list. An operation added to either table
that can refuse both ways belongs in the table above, not here; check 9 fails on one that is in neither.

**The state codes are not identity refusals and this rule does not collapse them.**
`tenant.invalid_state`, `tenant.suspended`, `tenant.suspended_by_operator`, `tenant.deleted`,
`tenant.grace_expired`, `tenant.grant_invalid_state`, `tenant.grant_not_active` and
`tenant.export_in_progress` answer a target the caller has **already been shown it may address**, so
they tell it nothing about an object it cannot see. A row therefore names its one identity-refusal code
**and** whatever state codes it has, and the two kinds never merge: answering `tenant.not_parent` for a
buyer that is the caller's own but already suspended would hide a state the caller is entitled to see
and can act on.

## 4. Events

**Emitted** (in the transaction of the change; `tenant_id` = the tenant the event is about):

| `type` | Payload |
|---|---|
| `tenancy.tenant.created` | `{tenant_id, kind, parent_id \| null, language}` |
| `tenancy.tenant.suspended` | `{tenant_id, by: "operator" \| "publisher", reason \| null}` |
| `tenancy.tenant.reactivated` | `{tenant_id, by}` |
| `tenancy.tenant.deleted` | `{tenant_id, deleted_at, purge_after, by: "owner" \| "publisher"}` |
| `tenancy.tenant.restored` | `{tenant_id}` — M1 re-admits the owners' credentials and M14 marks the tenant's installation records active (nothing reinstalled); **no trigger, delivery or run is switched back on** (section 2, *The deletion transaction*; M9 cancelled every run, waiting ones included, at deletion) |
| `tenancy.tenant.purged` | `{tenant_id}` (emitted into the installation stream; the tenant no longer exists) |
| `tenancy.tenant.publisher_status_changed` | `{tenant_id, is_publisher}` (installation stream; M1 re-reads the two-factor requirement) |
| `tenancy.support_grant.requested` | `{grant_id, publisher_tenant_id, actions, duration_hours}`. Emitted into the **buyer's** tenant stream (ruled 2026-11-01). Its buyer-side consumer, running as a `job` bound to the buyer (ADR 0006 A2), lists the buyer's owners and admins (`M01.list_members_with_role`) and sends `M13.send_email` with template `support_grant_requested`. The publisher's request never reads the buyer's members. |
| `tenancy.support_grant.approved` | `{grant_id, expires_at}` |
| `tenancy.support_grant.rejected` | `{grant_id}` |
| `tenancy.support_grant.revoked` | `{grant_id, by: "buyer" \| "publisher"}` |
| `tenancy.support_grant.expired` | `{grant_id}` |
| `tenancy.installation_access.granted` | `{installation_id, publisher_tenant_id}` |
| `tenancy.installation_access.ended` | `{installation_id, publisher_tenant_id}` |
| `tenancy.buyer.restored` | `{buyer_id, restored_at}` — `tenant_id` = the **publisher**; written when a buyer's owner undoes a deletion the publisher made (R39); M13 emails the publisher's owners and admins |

Events are written to `m02_tenancy.outbox` in the transaction of the change and read by consumers
through the ADR 0015 pattern (coalesced `NOTIFY`, backstop poll, cursor; ruling R10). Consumers: M1
(credential admission cache), M9 (on `suspended`, cancel queued and running runs and hold waiting ones;
on `deleted`, cancel every run, waiting ones included; `restored` resumes nothing), M10 (destroy boxes,
revoke broker tokens), M11 (stop triggers; on `restored`, no trigger is re-enabled), M12 (pause outbound
deliveries on `suspended`, stop them on `deleted`; phase 5), M14 (installations removed; on `restored`,
marked active again, nothing reinstalled). Rows are removed by the grace-end purge, not
by consumers of `tenancy.tenant.purged`.

**The lifecycle read path** (event-consumer rule, README *Event consumers*). Consumers that change
another module's tenant rows on `tenancy.tenant.suspended`, `reactivated`, `deleted` and `restored` do so
as installation maintenance through their own `<schema>.on_tenant_lifecycle(uuid)` definer, passing the
id of the M2 outbox row; each reads the tenant and the type through M2's own
`m02_tenancy.tenant_lifecycle_event(uuid)` (ruling R38), so the target comes from M2's row, never from the
consumer, and no consumer's definer reads M2's table. The outbox carries those four types with the
payloads above, written in the transaction of the change.

**Consumed:** none. (M2 is called, not notified: M14 calls `record_installation_access` directly.)

## 5. Errors

| Code | Status | en | es |
|---|---|---|---|
| `tenant.not_found` | 404 | Workspace not found. | No se encontró el espacio de trabajo. |
| `tenant.suspended` | 403 | This workspace is suspended. You can still sign in, read and export, but nothing can be changed or run. | Este espacio de trabajo está suspendido. Todavía puedes iniciar sesión, leer y exportar, pero no se puede cambiar ni ejecutar nada. |
| `tenant.deleted` | 410 | This workspace has been deleted. | Este espacio de trabajo fue eliminado. |
| `tenant.invalid_state` | 409 | The workspace is not in a state that allows this. | El espacio de trabajo no está en un estado que permita esta acción. |
| `tenant.suspended_by_operator` | 409 | The server operator suspended this workspace, so only the operator can reactivate it. | El operador del servidor suspendió este espacio de trabajo, así que solo él puede reactivarlo. |
| `tenant.confirmation_mismatch` | 400 | The name you typed does not match the workspace name. | El nombre que escribiste no coincide con el del espacio de trabajo. |
| `tenant.has_buyers` | 409 | Delete this workspace's buyer workspaces first. | Elimina primero los espacios de trabajo de tus compradores. |
| `tenant.grace_expired` | 410 | The 30-day period to undo this deletion has ended. | El plazo de 30 días para deshacer esta eliminación ya terminó. |
| `tenant.buyer_cannot_have_children` | 403 | A buyer workspace cannot create workspaces of its own. | Un espacio de trabajo comprador no puede crear sus propios espacios de trabajo. |
| `tenant.not_publisher` | 403 | Only a publisher workspace can do this. | Solo un espacio de trabajo publicador puede hacer esto. |
| `tenant.not_parent` | 403 | This workspace is not one of your buyers. | Este espacio de trabajo no es uno de tus compradores. |
| `tenant.id_tombstoned` | 409 | This workspace id was used before and cannot be reused. | Este identificador de espacio de trabajo ya se usó y no puede reutilizarse. |
| `tenant.no_access` | 403 | You have no access to this buyer's data. | No tienes acceso a los datos de este comprador. |
| `tenant.action_not_allowed` | 403 | This access does not allow that action. | Este acceso no permite esa acción. |
| `tenant.installation_not_allowed` | 403 | This publisher cannot be given access to that installation. | No se puede dar acceso a este publicador sobre esa instalación. |
| `tenant.grant_not_found` | 404 | Support access request not found. | No se encontró la solicitud de acceso de soporte. |
| `tenant.grant_invalid_state` | 409 | This support access request can no longer be changed. | Esta solicitud de acceso de soporte ya no se puede cambiar. |
| `tenant.grant_not_active` | 403 | This support access is not active. | Este acceso de soporte no está activo. |
| `tenant.grant_duration_too_long` | 400 | Support access cannot last that long. | El acceso de soporte no puede durar tanto tiempo. |
| `tenant.export_not_found` | 404 | Export not found. | No se encontró la exportación. |
| `tenant.export_in_progress` | 409 | An export is already being prepared. | Ya se está preparando una exportación. |

Kernel codes raised as-is: `auth.unauthenticated`, `auth.forbidden`, `request.bad_id`,
`request.validation`, `request.bad_cursor`. From M1: `auth.operator_required` (every operator operation,
raised by `M01.require_operator`).

## 6. The fake

`FakeTenancy` (in `oaf-kernel`) implements `Tenants`, `PublisherAccess`, `SupportGrants` and
`TenantExports` over dicts keyed by tenant id, with an injectable clock (`advance(timedelta)`).

- **Tenant derivation:** it reads `ctx.tenant_id` and `ctx.credential` from the `TenantContext` and never
  takes a tenant from an argument; `get_tenant_state` on an unknown tenant raises `tenant.not_found`.
- **Seeding:** `seed_tenant(name, kind="standard", parent=None, is_publisher=False, state="active")`
  returns a `TenantRef`; `seed_installation(installation_id, buyer, publisher)`.
- **Lifecycle:** the deletion transaction is simulated in order and calls the fakes of M1 and M3 it was
  given (`FakeIdentity.revoke_tenant_credentials`, `FakeVault.destroy_tenant_keys`); `restore` inside 30
  days works, after `advance(30 days)` raises `tenant.grace_expired`; `run_grace_end()` emits
  `tenancy.tenant.purged`.
- **Delegation:** `issue_delegation_token` returns a random token, registers its hash with the M1 fake
  as a `delegation` credential bound to the buyer and the installation, and records the actions;
  tokens expire after 15 minutes of fake time (Open question 7), never after their grant's expiry;
  `issue_install_delegation` allocates a fresh installation id.
- **Cross-tenant operations** take the target from the fake's link records and call
  `FakeVault.create_tenant_key_for` / `destroy_tenant_keys_for` with a lifecycle id; the fake refuses a
  target equal to `ctx.tenant_id`, as the real definers do.
- **Events:** every emitted event is appended to `fake.events` for assertions.
- **Told to raise:** `fake.fail_next(operation, code)` makes the next call of that operation raise the
  kernel `ApiError` for any code in section 5 (with its status); `fake.suspend(tenant, by="operator")`
  and `fake.delete(tenant)` put a tenant in that state directly.

## 7. Contract tests

- `test_my_workspaces_states_ordering_and_no_tenant_id` (oaf-api#131) — `setting_up` while the signup key is pending, `deleted` rows only within `purge_after`, ordered by membership id with the last id as cursor, no tenant id in any row, refused for any credential but `session`.
- `test_create_buyer_sits_under_its_publisher` — the buyer's parent is the caller's derived tenant.
- `test_buyer_cannot_create_children` — `tenant.buyer_cannot_have_children`.
- `test_create_buyer_takes_no_tenant_from_input` — no request field can choose the parent.
- `test_create_tenant_refuses_tombstoned_id` — `tenant.id_tombstoned`.
- `test_tenant_sees_only_its_own_row` — `get_tenant_state` and `getCurrentTenant` never return another tenant.
- `test_publisher_without_grant_is_refused_and_audited` — buyer runs outside installations: `auth.forbidden`, and an audit entry exists (Review Focus 5).
- `test_installation_access_covers_that_installation_only` — a delegation for I1 is refused for I2 and for non-installation items.
- `test_installation_access_ends_at_uninstall` — `end_installation_access` then a delegation for it is refused, and outstanding ones fail.
- `test_installation_access_never_reaches_secrets` — no `PublisherAction` maps to a vault action; delegation on a vault operation is refused.
- `test_support_grant_needs_buyer_admin_approval` — requested grants give no access; a non-admin cannot approve.
- `test_support_grant_expires_at_its_time` — access ends at `expires_at` + 0 s.
- `test_support_grant_revocation_is_immediate` — delegations issued under it stop working.
- `test_publisher_cannot_approve_its_own_grant` — a delegation credential calling approve is refused.
- `test_delegation_token_bound_to_one_buyer` — used against the publisher's own tenant it sees nothing.
- `test_delegation_token_actions_are_enforced` — `delegation_actions` returns exactly the requested subset.
- `test_delegation_token_shown_once` — no read returns it again.
- `test_suspension_stops_every_token_kind` — API key, run and delegation credentials refused; owner session can read and export.
- `test_suspended_tenant_refuses_changes` — `tenant.suspended` on writes.
- `test_reactivation_by_operator_or_publisher_only` — a buyer's own admin cannot reactivate.
- `test_publisher_cannot_reactivate_operator_suspension` — `tenant.suspended_by_operator`.
- `test_operator_suspension_audited_in_installation_stream`
- `test_delegation_expiry_capped_at_grant_expiry`
- `test_end_installation_access_revokes_outstanding_delegations_at_once`
- `test_install_delegation_reaches_only_its_new_installation` — first install without a grant, own children only.
- `test_buyer_key_rotates_itself_and_rotation_is_audited_in_buyers_log` (R34) — through M01's `rotateCurrentApiKey`; the old key is revoked.
- `test_publisher_cannot_mint_buyer_key_after_creation` (R34, NC1) — no operation exists; `oaf.mint_buyer_api_key` refuses outside `create_buyer_tenant`'s transaction.
- `test_tenancy_definers_refuse_delegation_run_and_job_at_the_database` (R35) — each `oaf_tenancy` definer called directly under a `delegation`, `run`, `job` and `approval_link` credential is refused; delete and restore refuse a non-owner `session`.
- `test_create_owner_membership_takes_tenant_and_user_from_lifecycle_row` (R36)
- `test_lifecycle_event_reaches_consumer_through_m2_reader` (R38, NI4) — a `suspended` event written by M2 is seen by a consumer loop with no credential and applied by its `on_tenant_lifecycle` definer.
- `test_grace_end_purge_removes_oaf_authority_rows` — memberships, credentials, grants, jobs, installations, links.
- `test_deletion_destroys_tenant_key_at_once` — after commit, M3 reports no key and every secret unreadable.
- `test_deletion_removes_queued_jobs_and_credentials` — A6.
- `test_deletion_writes_tombstone` — `oaf.enqueue_tenant_purge` called before credentials are removed.
- `test_deletion_audit_entry_committed_with_deletion` — audit and event written before credentials go; the deletion commits.
- `test_deletion_is_atomic` — a forced failure in any step leaves the tenant active with its key.
- `test_delete_buyer_destroys_buyer_keys_not_publishers` (R21) — after `deleteBuyerTenant`, the buyer's secrets are unreadable and the publisher's still open.
- `test_publisher_cannot_destroy_own_keys_through_buyer_operation` (R21) — a buyer id equal to, or resolving to, the caller's own tenant is refused, and every `…_for` definer refuses a lifecycle row targeting the caller.
- `test_lifecycle_row_from_another_transaction_refused` (R21)
- `test_operator_cannot_read_workspace_data_through_lifecycle_definers` (R21) — operator definers return lifecycle fields only, and no tenant table is readable to an operator session.
- `test_create_buyer_creates_the_buyers_key_not_the_publishers` (R21)
- `test_sign_up_tenant_created_with_owner_and_key_without_credential` (R21)
- *Retired 2026-11-01:* the sign-up key test that wrapped the key in the sign-up transaction and rolled the sign-up back on a failed wrap. Ruling (2026-10-29) T11 governs instead: the key is created after the sign-up commits, and the durable `create_tenant_key` job (T13) is the fallback, so a failed key call no longer rolls the sign-up back. Covered by M03's `test_oaf_auth_has_no_grant_on_any_m03_function` and `test_signup_key_created_once_after_commit_and_retry_is_idempotent` (T11) and `test_signup_key_created_by_job_when_oaf_auth_dies_after_commit` (T13), and M01's `test_enqueue_signup_key_job_only_for_current_transaction_signup_or_restore_row` and `test_email_verification_reports_setting_up_until_key_exists` (T13).
- `test_tenant_lifecycle_event_returns_tenant_and_type_only` — `m02_tenancy.tenant_lifecycle_event`; refuses an outbox row of any other type.
- `test_restore_within_grace` — state returns to active; secrets stay destroyed.
- `test_restored_tenant_can_store_new_secrets` — restore creates a new tenant key.
- `test_restore_reenables_no_triggers_or_deliveries`
- `test_restore_after_grace_refused` — `tenant.grace_expired`.
- `test_buyer_owner_restores_publisher_deletion_and_publisher_is_notified` (R39) — the restore succeeds within grace and `tenancy.buyer.restored` is written in the publisher's tenant.
- `test_grace_end_emits_purged` — at `purge_after`.
- `test_events_emitted_in_same_transaction` — a rolled-back change emits nothing.
- `test_operator_list_shows_no_tenant_data` — only id, name, kind, state, created_at.
- `test_operator_endpoints_refuse_non_operator` — `auth.operator_required` (from `M01.require_operator`; ruled 2026-10-31).
- `test_create_buyer_returns_its_api_key_once` — the key works in the buyer only, has role admin and an expiry (R16).
- `test_create_buyer_refused_unless_operator_made_caller_a_publisher` (R16).
- `test_publisher_status_set_by_operator_only` (R16).
- `test_grace_end_purge_runs_every_module_purge_then_deletes_tenant_row` (R16).
- `test_module_purge_definer_refuses_unclaimed_tenant` (R16).
- `test_restore_login_within_grace_admits_restore_and_reads_only` (R16; through `createRestoreSession`).

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | Everything above except exports' contents. **First M2 task of phase 1: measure the `oaf_tenancy` cross-tenant definer pattern (ruling R21) together with the support-grant delegation (OQ 4).** Then: tenants, lifecycle with the 30-day grace and undo, parent/child, `createBuyerTenant` (the buyer's one key; it rotates itself through M1), support grants, delegation tokens, `may_publisher`, the installation-access model (exercised with seeded installations; M14 fills it in phase 5), operator suspend/reactivate, the deletion transaction against real M1 and M3. The export endpoint exists and returns an archive of what exists (members, settings) once M18 can store it (phase 2). |
| 2 | Export includes run history (M9) and is stored through M18; suspend/delete stop runs, boxes and triggers (consumers in M9, M10, M11). |
| 3 | Export includes agents (M6). |
| 4 | Export includes workflows (M8). |
| 5 | `record_installation_access` / `end_installation_access` called by M14 for real installations; outbound deliveries paused on suspend (M12); Buyers fleet view (M14). |

## Open questions

3. **Installation access and the parent link.** Design 6.2 (decided 2026-10-28) gives access to "the
   publisher" of an installed template; 6.2's delegation paragraph and ADR 0014 *Installation writes*
   say M2 checks the parent/child link; the ADR 0014 spike fixture has an installation by a non-parent
   publisher (I2). Is installation-scoped access only for the parent publisher? Also the definer
   `oaf.record_installation_access` and its `publisher` argument are not yet on the ADR 0014 allowlist;
   the argument names the **other party**, never the acting tenant.
4. **Support-grant delegations and RLS** (owner: M2, measured at phase 1 start; ruling R16). ADR 0014 measured delegations scoped by installation list
   only, and tables with no `installation_id` admit no delegation. A support grant reaches the buyer's
   own definitions and runs outside installations, so its delegation needs a different policy clause.
   It also needs a new minting form: `oaf.mint_delegation(text, uuid)` derives the buyer from
   `oaf.installations` only, and a grant has no installation, so this contract proposes
   `oaf.mint_delegation_for_grant(text, uuid)` reading `oaf.support_grant_links` (README A). Needs an
   ADR 0014 amendment before phase 1 builds support grants.
   **Measured 2026-10-31: PASS** (oaf-api `measurements/r21_tenancy.py`, result
   `measurements/results/r21-2026-10-30.txt`, eight clauses, each negative control failing only its own
   clause). The policy clause for buyer tables that a support grant may read is
   `tenant_id = (SELECT oaf.current_tenant()) AND ((SELECT oaf.current_credential_kind()) IN ('session','api_key','run') OR cardinality((SELECT oaf.current_support_grants())) > 0)`,
   with the new definer `oaf.current_support_grants()` (README A109). Under that clause a support-grant
   delegation reads the buyer's definitions, reads nothing once the grant is revoked or expired, and reads
   no secrets. **A support-grant delegation is read-only in phase 1:** M2's definers and the app layer
   refuse writes under a `delegation` credential; a per-action database check is deferred.
   **The deferred check has a phase: 5, with installation writes** (audit G2; phase 1 Task 40). Phase 1's
   read-only rule needs no per-action check, because the refusal is the same for every action; the check
   only becomes load-bearing when a grant may write, and the first writes a delegation makes are the
   installation writes of phase 5, where the clause has to say *which* action on *which* row rather than
   "no writes". Until then the two layers above are the whole mechanism and the read-only test is what
   proves it.
7. **Delegation token lifetime** ("a short time", 6.1) and **maximum support-grant duration** (6.2's
   example is 24 hours) are not fixed. The fake uses 15 minutes and 24 hours.
8. **"Act as a buyer user"** is listed in 6.2 as needing the buyer's grant; this contract offers no
   support action for it, because nothing says what it would mean. Decide or drop.
10. **Files and undo.** Deleting a tenant destroys its file keys (ADR 0006 rule 10), so an undone
    deletion has lost every stored file as well as its secrets. Design 6.2 mentions only secrets.
    Confirm, and say it on the deletion screen.

Owners: 3, 7, 8, 10 — M2 at phase 1 start; 4 — M2, measured at phase 1 start (R16); the per-action database check deferred out of 4 — M2, **phase 5** with the installation writes.

**Resolved in fix round 1 (2026-10-29):** a publisher deleting its buyer (was OQ 6) — ruling R21: the
publisher's own credential, through `m02_tenancy.delete_buyer_tenant`, which acts on the buyer read from
the verified link row; the buyer's first key (was OQ 9) — the buyer's-first-key ruling: an admin-role,
expiring API key of the buyer; installation-scoped narrowing applies once an installation exists
(phase 5, with M1's key scopes). **Changed in fix round 2 (ruling R34):** `createBuyerApiKey` is removed;
the key rotates itself (`M01.rotateCurrentApiKey`, audited in the buyer's log).

**Decided in fix round 3 (ruling R39; was deferred minor m9):** a buyer's owner **may** undo a deletion its
publisher made, within the grace (the buyer owns its data). `m02_tenancy.restore_current_tenant()` then
also writes `tenancy.buyer.restored` into M2's outbox **in the publisher's tenant** (the parent from
`oaf.tenant_links`), so the publisher is notified (M13 emails its owners and admins); the publisher may
suspend the buyer again with `suspendBuyerTenant`. Not once the publisher itself is deleted: the restore is then
refused with `tenant.invalid_state`, reason `publisher_deleted` (section 2; accepted 2026-11-05, oaf-api#219).

**Resolved in the cross-check (2026-10-29):** tenant ids as objects (was OQ 1) — ruling R9, explicit
allowlist; who is a publisher (was OQ 2) — ruling R16, an operator-set attribute; grace-end purge
(was OQ 5) — rulings R6 and R16, per-module maintenance definers (whether a deleted tenant's audit log
is kept stays M13's OQ 4); undo needs a login (was OQ 6, first half) — ruling R16,
`oaf.mint_restore_session`; the no-human buyer's first credential (was OQ 9) — ruling R16.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A8, A22, A24–A29 (rulings R6, R16); fix round 1: A40–A45 and the `oaf_tenancy` definers
  A56–A70 (ruling R21), A71's sign-up grant to `oaf_auth` (R23); fix round 2: A3
  (`oaf.create_owner_membership(uuid)`, R36), A22 keyed on the `create` lifecycle row (R34), A76
  (`m02_tenancy.read_outbox`) and A78 (`m02_tenancy.tenant_lifecycle_event(uuid)`), M2's own (R38); after the R21 measurement (2026-10-31): A109 (`oaf.current_support_grants()`, M02 OQ 4).
- **A:** 2026-11-14: A76 for M2's own `m02_tenancy.read_outbox`: the commit-safe watermark (transaction cursor, `xact` column), oaf-api#185, built in oaf-api PR #338.
- **A:** 2026-11-18: A76 and A77 grants: `m02_tenancy.read_outbox` executable by `oaf_admission` and `oaf_worker`, not `oaf_app`; `m02_tenancy.enqueue_event_job` by `oaf_worker` only, oaf-api#464 (M01 *Amendments (2026-11-18, oaf-api#464)*).
- **A:** 2026-11-03: A141 (`m02_tenancy.my_workspaces(uuid, int)`), ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131.
- **A:** 2026-11-05: A146 (`oaf.current_delegation_actions()`, owner `oaf_tenancy`), A147 (`m02_tenancy.delegation_buyer(uuid, uuid)`), A148 (`m02_tenancy.parent_workspace_name()`) and A149 (`oaf.minted_delegation(text, uuid, uuid)`, owner `oaf_minting`); A70 now `m02_tenancy.record_delegation(uuid, uuid, uuid, text[], text)`, recording the credential on the new `delegations.credential_id`; `oaf.mint_delegation` mints 15 minutes. Coordinator rulings 2026-11-04 on OpenAgenticFramework/oaf-api#138 (S1, S3, S4), built in oaf-api PR #254.
- **A:** 2026-11-05: A63 (`m02_tenancy.restore_current_tenant()`) refuses a buyer whose publisher is deleted; A154 (`oaf.count_purges_held_by_buyers()`, owner `oaf_purge`, executable by `oaf_maint`). oaf-api#219, built in oaf-api PR #274; *Amendments (2026-11-05)*.
- **A:** 2026-11-14: A161 (`m02_tenancy.restored_buyer(uuid)`, owner `oaf_tenancy`, executable by `oaf_worker` only, out of the API's reach), worker ruling on oaf-api#363, built in oaf-api PR #363.
- **A:** 2026-12-09: A178 (`m02_tenancy.create_my_workspace(text, text)`, owner `oaf_tenancy`, executable by `oaf_app` only), backing `createMyWorkspace` (create and join workspaces).
- **A:** 2026-12-09: A180 (`m02_tenancy.operator_workspace_directory(uuid, int, text, uuid[])`, owner `oaf_tenancy`), the operator's workspace directory; *Amendments (2026-12-09, operator directory)*.
- **C:** C111 (`createInstallDelegation`, the public door for the first install into a buyer, and
  the fourteen-entry tenant-naming allowlist; 2027-01-01, glue#57); C19 (publisher status, buyer key, undo, purge); fix round 1: C27 and C28 (`oaf_tenancy`,
  `oaf.tenant_links`, `oaf.support_grant_links`, `oaf.lifecycle_ops`), C35 (buyer key rotation,
  operator suspension, restore, first install); after fix round 1: C9 (non-run events through each module's
  `outbox`), C48 (the lifecycle read path), C49
  (the sign-up key wrapped in `oaf-api`, R23); fix round 2: C53 (M2's own event definers), C60
  (`createBuyerApiKey` removed; the buyer key rotates itself, R34), C61 (credential-kind checks, R35), C62
  (`create_owner_membership` from the lifecycle row, R36); fix round 3: C69 (buyer key expiry and the
  owner's undo of a publisher deletion, R39).

## Amendments (2026-11-03, run-ahead)

1. **A141 `m02_tenancy.my_workspaces(p_after uuid, p_limit integer)`** (section 2 cross-tenant definers table): owner `oaf_tenancy`, `EXECUTE` to `oaf_app`, `session` only, `RETURNS TABLE(membership_id uuid, workspace_name text, role text, state text)`; state, ordering, cursor and the withheld tenant id as in the table row. M01 section 3 `listMyMemberships` is served by it. ruled 2026-11-03 (run-ahead), OpenAgenticFramework/oaf-api#131

## Amendments (2026-11-05)

Records a deviation oaf-api shipped, reviewed and merged there; the body text above is fixed in place
to match the merged code.

1. **A63 refuses restoring a buyer while its publisher is deleted** (section 2, cross-tenant
   definers table and *Definer functions*; section 3 `restoreCurrentTenant`). It takes `FOR UPDATE`
   on the parent's `oaf.tenant_links` row before reading its state and answers 409
   `tenant.invalid_state` with `DETAIL = 'publisher_deleted'` (`details.reason` in the response)
   when that row is `deleted` or missing. This closes the last path to a live buyer under a deleted
   publisher: the publisher deletes the buyer, then itself (A62's `tenant.has_buyers` passes because
   the buyer is `deleted`), and the buyer's owner restores within the buyer's grace. R39's ruling in
   *Open questions* (a buyer's owner may undo a deletion its publisher made) still holds while the
   publisher is live. oaf-api#219, PR #274.
2. **A154 `oaf.count_purges_held_by_buyers()` and two indexes** (section 1; section 2 *Grace-end
   purge*). The count of purges held behind a buyer row, owned by `oaf_purge`, executable by
   `oaf_maint`, logged after each grace-end purge run; indexes on `support_grants.publisher_tenant_id`
   and `delegations.publisher_tenant_id`. oaf-api#219, PR #274.

## Amendments (2026-11-16, oaf-api#406)

1. **The grace-end purge runs as `oaf_files_maintenance`** (section 2 *Grace-end purge*): the
   `oaf-files-maintenance` process runs it with M18's step under its own login, which holds `EXECUTE` on
   the claim, the completion and the held-by-buyers count (M01 section 1 *Maintenance logins*).
   Coordinator ruling on OpenAgenticFramework#71.

## Amendments (2026-12-09, create and join workspaces)

1. **`m02_tenancy.create_my_workspace(text, text)`** (section 2 *Cross-tenant definers*): a signed-in
   person creates a workspace of their own, which they own; it backs M01's `createMyWorkspace`. The
   installation's `workspace_creation` setting (M01 section 1) is asked inside the body through
   `oaf.may_create_workspace()`. The rows are a sign-up's, `by = 'signup'` included, so no other
   definer changes. Migration `m02_tenancy/0032_create_my_workspace`.
2. **No new error code.** When the operator keeps workspace creation to themselves the answer is
   `auth.operator_required` (403, M01 section 5), whose message already says only the operator can
   do this.

## Amendments (2026-12-09, operator directory)

1. **`listWorkspaceDirectory`** (section 3) and its definer `m02_tenancy.operator_workspace_directory`
   (section 2, cross-tenant definers table). The installation's owner asked for a view of every
   workspace with who is in it, which `listWorkspacesForOperator` deliberately does not answer
   (lifecycle only, ruled 2026-10-31). That operation is unchanged; this is a second, read-only one
   beside it that adds a member count and the owners' names and emails.
2. **Why it may cross the wall.** `tenants` carries FORCE row-level security, so a list of every
   workspace is a cross-tenant read and needs a `BYPASSRLS` owner. It uses `oaf_tenancy`, which
   already owns A66 and A141 and already holds `SELECT` on `tenants` and on `oaf.memberships`
   (`id`, `user_id`, `tenant_id`, `role`), so no grant is added. The body refuses anything but the
   operator's own session (42501) before it reads a row, and the route asks
   `M01.require_operator(recent_second_factor=True)` first. It reads no workspace data (no agent,
   run, connection, secret, file or audit row) and no tenant id leaves to anyone but the operator,
   who already sees every id through A66. It is named in the isolation suite's list of reachable
   crossings (`tests/isolation/test_negative_controls.py`) and pinned in the guard manifest.
3. **The owners' names come from M1.** This module does not read M1's tables; the route, outside
   both module packages, asks M01's `oaf.operator_user_directory` for the owners by id (M01
   *Amendments (2026-12-09, operator directory)*). README definer list A180.

## Phase 5 start amendments (2027-01-01, glue#57)

Written by [glue#57](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/57), which
writes M12's phase 5 sections. README entry C111. One operation, no definer, no new error code.

1. **`createInstallDelegation`** (sections 2 and 3, and the identity-refusal mapping).
   `issue_install_delegation` has been in-process since phase 0, called only by M14 inside `oaf-api`.
   Phase 5 puts the SDKs and the MCP server outside that process, so a publisher installing a
   template into its own buyer is now an outside call with no door. `POST /v1/install-delegations`
   is that door: same operation, same checks, same `installation.manage` delegation scoped to the
   new installation id M2 allocates.

   It names `{buyer_id}` in its request, so it joins the tenant-naming allowlist in
   [`README.md`](README.md) (ruling R9), which goes from thirteen entries to fourteen. It qualifies on
   the same ground the other thirteen do: the buyer is an object the publisher administers, and the
   call still acts in the **publisher's** tenant, not the buyer's.

   **Its identity refusal is `tenant.not_parent` (403), for all three of unknown, malformed and not
   yours**, which is what the mapping table already said for the in-process form. Making it public is
   exactly the moment that mapping starts to matter: an outside caller that could tell "no such
   buyer" from "not your buyer" would enumerate buyer ids through an operation it is allowed to call,
   which is the defect oaf-api#123 measured. The row's `operationId` column changes from `—` to the
   new name, so `check_contracts.py` check 9 now reads the HTTP row too.
