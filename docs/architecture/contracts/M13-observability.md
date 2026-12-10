# M13 — Audit, observability & notifications

## Header

| | |
|---|---|
| **Module** | M13 Audit, observability & notifications (`area:observability`) |
| **Status** | Full (phase 0, 2026-10-29) |
| **Repository** | `oaf-api` (design 8.5); contract in `oaf-kernel` |
| **Owning phase** | 1 for audit and email; 2–5 for the rest (design 8.1; phase 1 plan Task 5) |
| **Design sections** | 6.13; 6.1 (email: "M1 owns verification, invitations and resets; M13 sends the messages"); 6.3 (M13 uses the email-delivery secret; audit never holds a secret; "the tenant is alerted"); 6.15 (platform health); 8.1 additions (chat-message approvals, OpenTelemetry export, the master-key backup warning with M3) |
| **ADRs implemented** | 0001 (usage views read M4's records); 0006 A3, A5 and rule 10 (installation-secret reader; the tombstone-overdue alert); 0009 points 2, 3, 11 (warnings shown in platform health); 0016 (the backup warning, rotation progress, retired backups past R); 0020 points 4, 6 (`traceparent`; credential hashes never in traces) |
| **Database schema** | `m13_observability` |
| **Rulings that bind this module** | R5, R6, R10, R11, R16, R17, R19, R23, R30, R38, R39, T13, T14, T16 — the 14 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**Depends on**

- `M01.authorize` — every endpoint (`audit.read`, `audit.export`, `usage.read`, `alert_rule.manage`).
- `M01.require_operator` — email delivery, telemetry and platform health endpoints.
- `M01.describe_users` — actor names in the audit view.
- `M01.list_members_with_role` — who receives an alert by email.
- `M01.auth_health` — platform health.
- `M03.read_installation_secret` — the email-delivery credential (ADR 0006 A3); M13 runs in `oaf-api`,
  the only process with M3's code (ruling R23).
- `M03.store_installation_secret` — saving it when the operator enters it.
- `M03.seal_installation_value`, `M03.open_installation_value` — link tokens (invitation, reset, approval
  links) waiting in `outgoing_email` are sealed under the installation key (purpose `email_link`), opened
  only to send (was OQ 5; decided in fix round 1).
- `M03.vault_health` — the master-key backup warning, rotation progress, retired backups past R, and
  sign-up keys still pending after 5 minutes (`pending_signup_keys_over_5_min`; any value above 0 raises the
  operator's `health.signup_key_pending` platform-health warning, Ruling (2026-10-29) T13).
- `M04.query_usage` — the usage screen (ADR 0001: M13's views read M4's records).
- `M04.provider_error_rates` — platform health.
- `M09.listRuns` — the Runs screen's data, with 6.13's filters (agent, workflow, trigger, status, time);
  the screen calls the public operation, which M12 routes to `oaf-orchestrator` (ruling R11).
- `M09.queue_health` — platform health: queue depth.
- `M09.start_run` — an alert whose channel is a workflow, under a `job` bound to that `alert_rule`
  (`bound_source_kind`, scope `{alert_rule_id, workflow_id}`), starting the rule's
  target at the version `M08.current_published` answers (M09 section 2 *Runs*; amended 2026-11-20,
  glue#372, P4S-40).
- `M01.issue_approval_link` — the single-use, recipient-bound `approval_link` credential each chat or
  email approve/reject link carries (ruling R16, phase 4). The answer goes from the link straight to
  M9's `approvePendingAction` / `rejectPendingAction`; M13 makes no answer call itself.
- `M10.capacity` — platform health: runner capacity, failing boxes.
- `M17.get_install_checks` — platform health: setup unfinished, not on HTTPS, cross-site layout, last backup.
- `M18.purge_health` — tombstones past `deleted_at` + grace + 1 day (ADR 0006 rule 10).

An alert whose channel is an outbound webhook (phase 5) is delivered by M12, which consumes
`observability.alert.raised` with the rule's `subscription_id`; M13 calls nothing on M12.

**Handed to**

- **The Runs list itself** (every run in the tenant, filterable by agent, workflow, trigger, status,
  time; 6.13) → M9's `listRuns`, because M9 owns runs. M13 owns the Runs **screen** and no run data;
  the filter list is a requirement on M9's endpoint.
- **Pending actions** (creating, answering, deadlines) → M9. M13 only delivers them and turns a chat
  button into an answer.
- **Who may read the usage figures' raw records**, prices and soft limits → M4. M13 shows them.
- **What each module puts in an audit entry** → that module; M13 stores, queries and exports.
- **Sending each service's own spans, metrics and logs** → every service, using the export settings and
  the attribute rule M13 owns.

## 1. Owns

| Table / storage | Key | RLS | Notes |
|---|---|---|---|
| `audit_entries` | `(tenant_id, id)` | yes; admits `job` (below); application roles hold **`INSERT` and `SELECT` only** (no `UPDATE`, no `DELETE`), so a tenant cannot edit or delete an entry (6.13) | the kernel `AuditEntry` shape: `actor`, `source` (`ui` / `api_key` / `mcp` / `assistant` / `publisher` / `system`), `action`, `target_kind`, `target_id`, `before`, `after` (already redacted), `at` (UTC), `request_id`; plus `service_identity` and `reason` for secret reads (6.3) |
| `installation_audit` | `id` | no tenant; operator read only | the **installation-scope audit stream** (ruling R5): operator and installation-scope actions (sign-in settings, email delivery, master-key operations, suspending a workspace, trust policy, runner administration, setup and maintenance), and failed logins (M1). **Enforced at the database:** application roles (`oaf_app`, `oaf_auth`, `oaf_worker`) hold `INSERT` only, no `SELECT`, `UPDATE` or `DELETE`; the one read path is the definer `m13_observability.list_installation_audit(int, text)` (fix round 1), executable by `oaf_app` and refused unless `oaf.current_credential_is_operator()` |
| `email_settings` | singleton | installation; no tenant role privilege | `mode` (`smtp` / `provider`), host, port, TLS, sender address, provider name, `secret_id` (an M3 installation secret), `last_test_at`, `last_test_ok` |
| `outgoing_email` | `id` | installation-scoped queue; **no tenant column, by design** (amended 2026-11-04, OpenAgenticFramework#167): `send_untenanted_email` queues mail for an address that has no tenant in scope (verification, self-service reset), and a nullable `tenant_id` under a `tenant_id = oaf.current_tenant()` policy either hides every NULL row or admits it, so it cannot carry a fail-closed wall. Mail queued by `send_email` carries no tenant here either. Do not add one; whether a purged tenant's queued mail is deleted is not a question this table can raise | `template`, `language`, recipient, `state` (`queued` / `sent` / `failed`), `attempts`, `last_error_key`, `sealed_link` (fix round 1: a link's bearer token **never in clear**, sealed with `M03.seal_installation_value`, purpose `email_link`, context the email id; opened only to render the message at send; set to null once sent or failed for good) |
| `alert_rules` | `(tenant_id, id)` | yes; admits `job` (below) | `condition` (`workflow_failed` / `watcher_stopped` / `connection_needs_attention` / `soft_spend_limit_passed`), optional filter (a workflow, watcher, connection or provider id), `channel` (`email` / `webhook` / `workflow`), channel target (role list, M12 subscription id, or workflow id), `enabled` |
| `alerts` | `(tenant_id, id)` | yes; admits `job` (below) | `rule_id`, `condition`, `subject_kind`, `subject_id`, `raised_at`, `delivery_state` |
| `notification_channels` | `(tenant_id, id)` | yes | per member: `user_id`, `kind` (`email` / `mattermost` / `telegram`), `address`, `verified_at` (phase 4); `verification_code_hash`, `verification_expires_at`, `verification_attempts` (phase 4, P4S-31: the hex sha256 of the one-time code, never the code) |
| `mattermost_settings` | `tenant_id` | yes | phase 4 (P4S-31): one row per tenant: `server_url`, `secret_id` (the bot token, an M3 **tenant** secret of purpose `chat_adapter`), `configured_by`, `configured_at`. Never the token |
| `telegram_settings` | singleton | installation; no tenant role privilege | phase 4 (P4S-31): `secret_id` (the bot token, an M3 **installation** secret of purpose `telegram_bot`), `bot_username`, `configured_at`. Never the token |
| `notification_deliveries` | `(tenant_id, id)` | yes | what was sent for a pending action: `pending_action_id`, `user_id` (the person it was sent to), `channel`, `sent_at`. The link's credential is an M1 `approval_link` (ruling R16); M13 keeps **no** hash or token of it |
| `telemetry_settings` | singleton | installation | OpenTelemetry endpoint, protocol, enabled. **No header secret** (fix round 1): services export without one; a backend that needs an authentication header is reached through an OpenTelemetry Collector the operator runs and configures outside the platform (README C33) |
| `outbox` | `id` | tenant and installation; admits `job` (below) | this module's events, written in the transaction of the change (ruling R10) |

**Tables that admit `job` credentials** (job-credential ruling; each by a pinned policy change, listed
in README C30): `audit_entries` (`record_audit` from background work), `alerts` and `alert_rules`
(`raise_alert` matches rules and stores the alert), `outbox` (`observability.alert.raised`).

M13 stores **no usage records** (M4 does) and **no run data** (M9 does).

## 2. Internal interface

```python
from typing import Literal, Protocol, Sequence, Any
from datetime import datetime
from pydantic import BaseModel
from oaf_kernel import TenantContext, AuditEntry, Page, PageParams

class AuditFilter(BaseModel):
    actor_id: str | None = None
    source: str | None = None
    action: str | None = None
    target_kind: str | None = None
    target_id: str | None = None
    request_id: str | None = None             # one call's entries (M15's undo derivation)
    from_: datetime | None = None
    to: datetime | None = None

class AuditRecord(BaseModel):
    id: str                                   # aud_…
    entry: AuditEntry
    actor_name: str | None                    # from M1, for display

# Split with the operations (2026-11-02): the distinction has to be expressible as a TYPE, or the
# kernel Protocol cannot carry it and it survives only in two docstrings.
#
# `password_reset` is in BOTH: self-service reset through `/v1/auth/*` forwards no credential, while
# `createPasswordResetLink` (M01) is admin-triggered under a `session` inside a tenant.
# `verify_email` is untenanted only -- sent before any credential exists, invited or not.
UntenantedEmailTemplate = Literal["verify_email", "password_reset"]
TenantedEmailTemplate = Literal["password_reset", "invitation", "support_grant_requested",
                                "alert", "pending_action", "buyer_restored"]
# The whole set, derived from the two above rather than restated, so the three cannot drift apart.
# It names every template for reference and is **not** a parameter type: no operation takes it, and
# a sender that did is exactly the defect the 2026-11-02 amendment removed.
EmailTemplate = UntenantedEmailTemplate | TenantedEmailTemplate

class SendResult(BaseModel):
    status: Literal["queued", "not_configured"]   # not_configured: the caller shows a copyable link
    email_id: str | None = None                   # eml_…, set only when queued, so the caller can ask
                                                  # undelivered_emails later; added 2026-12-09

AlertCondition = Literal["workflow_failed", "watcher_stopped",
                         "connection_needs_attention", "soft_spend_limit_passed"]

class HealthReport(BaseModel):
    runners: dict[str, Any]                   # capacity, busy, offline (M10)
    queue_depth: int | None                   # M9
    queue_oldest_wait_s: float | None = None  # M9 queue_health.oldest_wait_s; added 2026-11-17 with a
                                              # default, so a report built without it still validates
    failing_boxes: int | None                 # M10
    provider_error_rates: dict[str, float]    # M4
    vault: dict[str, Any]                     # M3 VaultHealth: backup warning, rotation, retired keys
    auth: dict[str, Any]                      # M1 AuthHealth
    purges_overdue: int | None                # M18
    signup_keys_pending: int                  # M3, T13: sign-up keys pending over 5 minutes; > 0 is a warning
    warnings: list[str]                       # message keys, each translated; includes a standing
                                              # "reachable from every workspace" note while M10 reports
                                              # installation-wide egress allowlist entries (R30)

class AuditLog(Protocol):
    async def record_audit(self, ctx: TenantContext, entry: AuditEntry) -> None:
        """Store one entry; refuses an entry whose tenant is not ctx's derived tenant. `source` and `actor`
        must equal ctx's (ruling R5; M01's source table). The kernel `AuditEntry` requires both, so the
        caller builds them from ctx; an entry naming a different source or actor is refused with
        audit.context_mismatch. An entry whose `scope` is `installation` is refused with
        audit.scope_mismatch and nothing is written (ruled 2026-11-02, oaf-api#156)."""

    async def record_installation_audit(self, ctx: TenantContext | None, entry: AuditEntry) -> None:
        """Operator and installation-scope actions (no tenant), readable by the operator only (ruling R5).
        ctx is None for maintenance with no credential (M18's purge, M10's sweeper, M3's scheduled
        rotation); M13 accepts no credential on it and records `source = system`. An entry whose `scope`
        is `tenant` is refused with audit.scope_mismatch and nothing is written; it is never recorded
        here with its tenant dropped (ruled 2026-11-02, oaf-api#156)."""

    async def query_audit(self, ctx: TenantContext, flt: AuditFilter,
                          params: PageParams) -> Page[AuditRecord]:
        """Owners and admins; newest first. Also a `run` credential (fix round 1, for M15's undo, ruling
        R19): it sees **only** entries written under that same run's credential (actor = its run), and
        must give `request_id`; any other filter widens nothing."""

class Email(Protocol):
    async def email_delivery_configured(self) -> bool:
        """Whether an email can be sent at all (6.1: otherwise callers produce a copyable link). Takes no
        tenant and **no forwarded credential**. It reads the `email_settings` singleton, which is
        installation-scoped with no tenant role privilege, so there is no tenant to pair with a
        credential hash and `none` is the only declarable value (ADR 0020 points 2 and 4).
        `record_installation_audit` already declares `none` while every one of its callers holds a
        credential, so the pattern is established. (`telemetry_settings` also declares `none`, but it
        is not an example of the same thing: its callers are "every service at start" and hold none.)
        Amended 2026-11-02."""

    async def send_email(self, ctx: TenantContext, template: TenantedEmailTemplate, to: str,
                         language: Literal["en", "es"], params: dict[str, str]) -> SendResult:
        """Render the template in the recipient's language and queue it; never raises for 'not set up'.
        Tenant-scoped: `ctx` is required. Amended 2026-11-02 — it was `TenantContext | None`, which is
        two operations in one signature; the no-tenant case is `send_untenanted_email`."""

    async def send_untenanted_email(self, template: UntenantedEmailTemplate, to: str,
                                    language: Literal["en", "es"], params: dict[str, str]) -> SendResult:
        """Mail sent on a path that forwards **no credential**: email verification, and self-service
        password reset through `/v1/auth/*`. Takes no tenant and no forwarded credential (ADR 0020
        point 2). **Not "before any tenant exists"** — an invited sign-up and every reset happen
        against a tenant that already exists; what is absent is the forwarded credential, and ADR 0020
        point 4 forwards the credential hash and the tenant as one pair, so no credential means no
        tenant reaches the callee. Admin-triggered reset mail (`createPasswordResetLink`, M01) carries
        a `session` and uses `send_email`. Added 2026-11-02."""

class EmailOutcomes(Protocol):
    """What became of mail already queued. Its own protocol, so a sender that only sends (`oaf-auth`)
    does not have to answer it. Added 2026-12-09."""

    async def undelivered_emails(self, ctx: TenantContext, email_ids: list[str]) -> dict[str, str]:
        """Which of `email_ids` (from `SendResult.email_id`) failed for good, each with its reason word
        (`smtp_connect_failed`, `smtp_auth_refused`, ...). A message still queued or sent is not in the
        answer, and neither is an unknown id. Never the address or the body. In process only: M1 reads
        it to show an invitation whose mail never left. Added 2026-12-09."""

class Alerts(Protocol):
    async def raise_alert(self, ctx: TenantContext, condition: AlertCondition,
                          subject_kind: str, subject_id: str, details: dict[str, str]) -> None:
        """Match the tenant's rules and deliver on each rule's channel. De-duplicated: a second raise for
        the same (condition, subject_kind, subject_id) within 24 hours of the last one is recorded on that
        alert and delivers nothing."""

class Notifications(Protocol):
    async def notify_pending_action(self, ctx: TenantContext, pending_action_id: str,
                                    recipient_user_ids: Sequence[str], summary_key: str,
                                    summary_params: dict[str, str]) -> None:
        """Send a pending action to each recipient's channels; each link carries its own `approval_link`
        credential from M01.issue_approval_link, bound to that recipient (ruling R16). M13 is the only caller
        of issue_approval_link, in process (P4S-37); the credential goes only into the message to that
        recipient and is never returned, stored or logged.

        Amended 2026-11-19 (oaf-kernel#231): `ctx` is a **`run`** credential only, and only **the run that
        owns the action** (the action's run). Any other run, a run of another tenant, or an action that
        does not exist answers `auth.forbidden` before any link is minted or anything is sent. M13 delivers
        to a chat channel **as itself**: it reads the adapter's bot token through its own in-process M3
        door (purpose `chat_adapter`) and sends through `M10.proxy_fetch` under route kind
        `chat_delivery`, forwarding this same run credential, from which R30 takes the allowlist tenant
        (M10 rule 10). A link dies once its action is answered, by any recipient or by anyone else (M01
        section 2 *How `authorize` decides*): after the first answer, every other recipient's link is
        refused."""

class PlatformHealth(Protocol):
    async def platform_health(self, ctx: TenantContext) -> HealthReport:
        """Operator only; ids, counts and timings, no tenant data."""

class Telemetry(Protocol):
    async def telemetry_settings(self) -> dict[str, Any]:
        """Where each service exports OpenTelemetry (endpoint, protocol, enabled) and the attribute
        allow-list below; never a secret (there is none to return). `endpoint` and `protocol` are
        null while export is off and nothing is set.

        Over the internal listener (amended 2026-11-17, oaf-kernel#152) the same answer is typed:
        request `TelemetrySettingsQuery` (no fields), response `TelemetrySettingsState`
        (`enabled`, `endpoint`, `protocol`, `allowed_attributes`, and no other field), so a header
        secret cannot be added to the answer without failing validation."""

UserId = str                                   # a `usr_…` id (M01 section 2 *Ids minted*), non-empty

class NotifyPendingActionRequest(BaseModel):   # the wire request of notify_pending_action; extra fields refused
    pending_action_id: str                     # non-empty; the action the forwarded run owns
    recipients: list[UserId]                   # at least one, no repeats
    summary_key: str                           # the in-process signature's, unchanged: the message key M13 renders
    summary_params: dict[str, str] = {}        # its parameters; never a credential
```

**`notify_pending_action` over the internal listener** (amended 2026-11-19, oaf-kernel#231): request
`NotifyPendingActionRequest`, response `Recorded` (no fields; the in-process method returns nothing).
It is mutating, so the orchestrator sends an idempotency key, and a repeat with the same key sends
nothing twice. M13 refuses with `auth.forbidden` unless the forwarded `run` credential's run is the
action's run, before any link is minted or any message queued. M13 cannot read M9's table, so the
check reads the action's run through M9's binding `oaf.pending_action_binding`, which answers it as
`run_id` (null for an action with no run, which no run therefore owns), and is made where that
binding is already read: in M1's `oaf.mint_approval_link`, which refuses a `run` caller whose run
(`oaf.current_subject()`) is not the action's `run_id`. A refusal of the first recipient's mint is the
refusal of the call: nothing is sent to anyone.

| Operation | Callers (service identities) | Credential kinds | Idempotency key | Errors |
|---|---|---|---|---|
| `record_audit` | every service: `oaf-api` (in-process), `oaf-auth`, `oaf-orchestrator`, `oaf-triggers`, `oaf-runner` | `session`, `api_key`, `run`, `delegation`, `job`, `approval_link` (M9 audits an answer given through a chat or email link); **not** `file_link`: an upload through a link is audited by M18's `oaf.complete_link_upload` through M13's own `m13_observability.record_link_audit(text)` (action only; the file, like the tenant, comes from the link's own `file_link` credential — `oaf.current_file_link()` and `oaf.current_tenant()` — never an argument, so it cannot name another file; Ruling (2026-10-29) T16; actor = the issuing credential's actor, read from the credential through M1's `oaf.current_file_link()`, never a caller argument, source `file_link` — Ruling (2026-10-29) on m4-6 and T14; executable only by the owner of `oaf.complete_link_upload`) | yes (over HTTP) | `audit.tenant_mismatch`, `audit.context_mismatch`, `audit.scope_mismatch` (an `installation`-scoped entry) |
| `record_installation_audit` | `oaf-api` (incl. M18's purge maintenance and M3's scheduled rotation, with `ctx=None`), `oaf-auth`, `oaf-runner`, `oaf-triggers`, the M17 commands | none (installation scope) | yes | `audit.scope_mismatch` (a `tenant`-scoped entry) |
| `query_audit` | `oaf-api` (in-process: the audit screen; M15's `recordAssistantChange`) | `session`, `api_key` (admin+); `run` (own run's entries, by `request_id`; M15) | no | `audit.bad_range`, `audit.request_id_required` |
| `email_delivery_configured` | `oaf-api` (M1, M2), `oaf-auth`, `oaf-orchestrator` | none — reads the `email_settings` singleton (installation, no tenant role privilege) and takes no `ctx`, so there is nothing to pair with a credential hash; amended 2026-11-02 | no | — |
| `send_email` | `oaf-api` (M1, M2), `oaf-orchestrator`, `oaf-worker` | any | yes | `notify.unknown_template` |
| `undelivered_emails` | `oaf-api` (in-process: M1's `listInvitations`) | `session`, `api_key` (admin+, as `listInvitations`); added 2026-12-09 | no | — |
| `send_untenanted_email` | `oaf-auth` | none — the path forwards **no credential** (not "no tenant": an invited sign-up and every reset have one); added 2026-11-02 | yes | `notify.unknown_template` |
| `raise_alert` | `oaf-api`, `oaf-orchestrator`, `oaf-triggers` | `session`, `api_key`, `run`, `job` (background work is a job, ruling R6) | yes | — |
| `notify_pending_action` | `oaf-orchestrator` | `run` only: the run that owns the pending action (amended 2026-11-19, oaf-kernel#231; `session` and `api_key` removed) | yes | `auth.forbidden` (a run that does not own the action, a run of another tenant, or no such action) |
| `platform_health` | `oaf-api` | `session` (operator) | no | `auth.operator_required` |
| `telemetry_settings` | every service at start: `oaf-api` and `oaf-auth` read the row in process; `oaf-orchestrator`, `oaf-runner` and `oaf-triggers` over the internal listener (amended 2026-11-17, oaf-kernel#152) | none — an installation singleton read before any request, so no credential is held to forward | no | — |

**Amended 2026-11-02 (the email operations could not be declared).** The single row for
`email_delivery_configured` and `send_email` gave their credential kinds as *"any, or none for sign-up
and reset mail (no tenant yet)"*. Under ADR 0020 point 2 that is not declarable as one operation: *"For
every operation that declares at least one credential kind, the adapter refuses when the kind is NULL
or not in the operation's list, before any data query of the operation runs"* — the second clause is
what makes a caller allow-list enforceable,
and *"Operations declared with no credential kind ... are refused if a credential is forwarded to them."*
So a non-empty set **requires** a forwarded credential and an empty one **forbids** it, and no single
operation serves both `oaf-auth`'s no-tenant verification mail and the worker's job-credential mail. The
`send_email` signature carried the same contradiction as `ctx: TenantContext | None`.

Split three ways, with no change to behaviour anyone has built: `send_email` is tenant-scoped and
requires `ctx`; **`send_untenanted_email`** is the sign-up and reset path and takes no tenant and no
credential; and `email_delivery_configured`, which takes no `ctx` at all, is corrected from `any` to
**none** — under `any` it would have been refused exactly when `oaf-auth` asks it, before a tenant
exists. `oaf-worker` is added as a caller of **`send_email` only** — not of
`send_untenanted_email`, whose paths forward no credential, and not of
`email_delivery_configured`, since `send_email` already returns `not_configured`. The
architecture document's M13 row says
*"from phase 1 its event consumers run in the separate `oaf-worker` process ... and there the same two
— M1's member lookup and M13's own mail sender — become internal calls under the job credential."*

Found while declaring the kernel Protocols for these operations (oaf-kernel#62), which is the first
time anything tried to express this row as a type.

**Corrected by a cold review round before merging, and the corrections matter more than the split.**
The first draft split the prose and **not the type**, so `send_untenanted_email` still accepted
`alert`, `pending_action` and `invitation` — leaving the distinction in two docstrings, which is the
same defect one level down. `EmailTemplate` is now split as well. The draft also justified the split
as *"no tenant yet"*, which is **false**: an invited sign-up (`signUp` takes `invitation_token?`) and
every password reset happen against a tenant that already exists. The property is that the path
forwards **no credential**; the conclusion held and the stated reason did not, and the wrong reason
would have sent `createPasswordResetLink` — admin-triggered, `session`, inside a tenant — to the
operation ADR 0020 refuses it from. Finally the draft added `oaf-worker` to **four** operations where
the architecture document names **two**; `describe_users` is not needed, because
`list_members_with_role` already returns `MemberContact` carrying `email` and `language`. A caller
allow-list is enforced at the callee, so that was a permission rather than a note.

**Audit write semantics.** An in-process caller in `oaf-api` writes the entry **inside its own
scoped transaction**, so a change that rolls back leaves no entry and a committed change always has
one. A caller in another process calls the internal listener with an idempotency key (ADR 0020 point
6); see OQ 1. **Refusals** that matter are audited too (phase 1 Review Focus 5: a publisher refused a
buyer's data).

**`source` and `actor` come from the call context** (ruling R5): the entry point sets `source` (M12 sets
`mcp`) and M1's resolver fills the rest by its source table (M01 section 2); M13 writes ctx's values,
so a module cannot label its own entry `ui` when it was a job.

**Every entry is redacted before it reaches M13** (the kernel `AuditEntry` validators pass `before`
and `after` through `redact`); M13 additionally refuses to store an entry whose `before` or `after`
still holds a `SecretStr`.

**The OpenTelemetry rule** (6.13; ADR 0020 point 4): spans, metrics and logs carry ids, timings and
counts; **never** tenant data (inputs, outputs, names, prompts, file contents), never a credential, a
credential hash or a secret. The attribute allow-list lives in `oaf-kernel` with this contract and is
checked by a kernel test that fails on any attribute key outside it.

## 3. Public API

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|
| GET | `/v1/audit` | `listAuditEntries` | `limit`, `cursor`, `actor_id?`, `source?`, `action?`, `target_kind?`, `target_id?`, `from?`, `to?` | `Page[AuditRecord]` | `audit.bad_range` | `session`, `api_key` (admin+) |
| GET | `/v1/audit/export` | `exportAuditEntries` | same filters, `format=jsonl\|csv` | streamed file | `audit.bad_range` | `session`, `api_key` (admin+) |
| GET | `/v1/usage` | `getUsage` | `group_by=provider\|agent\|workflow\|day` (`agent` and `workflow` group by M4's trusted `version_ref`, which the broker takes from M1's `BrokerGrant`, never by the box's label), `from`, `to`, `limit`, `cursor` | `Page[{key, calls, input_tokens, output_tokens, cached_tokens, unknown_usage_calls, estimated_spend}]` | `usage.bad_range` | `session`, `api_key` (`usage.read`) |
| GET | `/v1/alert-rules` | `listAlertRules` | `limit`, `cursor` | `Page[AlertRule]` | — | `session`, `api_key` (admin+) |
| POST | `/v1/alert-rules` | `createAlertRule` | `{condition, filter?, channel, target}` | `AlertRule` (`alr_…`) | `alert.channel_unavailable`, `request.validation` | `session`, `api_key` (admin+) |
| PATCH | `/v1/alert-rules/{alert_rule_id}` | `updateAlertRule` | `{enabled?, channel?, target?, filter?}` | `AlertRule` | `alert.rule_not_found`, `alert.channel_unavailable` | `session`, `api_key` (admin+) |
| DELETE | `/v1/alert-rules/{alert_rule_id}` | `deleteAlertRule` | — | 204 | `alert.rule_not_found` | `session`, `api_key` (admin+) |
| GET | `/v1/alerts` | `listAlerts` | `limit`, `cursor`, `condition?` | `Page[Alert]` (`alt_…`) | — | `session`, `api_key` (admin+) |
| GET | `/v1/me/notification-channels` | `listMyNotificationChannels` | — | `Page[NotificationChannel]` | — | `session` |
| POST | `/v1/me/notification-channels` | `addMyNotificationChannel` | `{kind: "mattermost" \| "telegram", address}` | `NotificationChannel` (`nch_…`) | `notify.channel_kind_unavailable`, `notify.verification_rate_limited` (phase 4) | `session` |
| DELETE | `/v1/me/notification-channels/{channel_id}` | `removeMyNotificationChannel` | — | 204 | `notify.channel_not_found` | `session` |
| POST | `/v1/me/notification-channels/{channel_id}/verify` | `verifyMyNotificationChannel` | `{code}` | `NotificationChannel` (with `verified_at`) | `notify.channel_not_found`, `notify.verification_failed`, `notify.verification_expired` | `session` |
| GET | `/v1/settings/notifications/mattermost` | `getMattermostAdapter` | — | `{server_url, configured, configured_at}` — never the token | — | `session`, `api_key` (admin+) |
| PUT | `/v1/settings/notifications/mattermost` | `configureMattermostAdapter` | `{server_url, bot_token?}` (`bot_token` write-only, stored by M3 in the tenant scope; it may be omitted only when `server_url` is unchanged, and a changed URL without a token is `notify.chat_settings_invalid`) | same as GET | `notify.chat_settings_invalid` | `session`, `api_key` (admin+) |
| GET | `/v1/operator/notifications/telegram` | `getTelegramAdapter` | — | `{bot_username, configured, configured_at}` — never the token | `auth.operator_required` | `session` (operator) |
| PUT | `/v1/operator/notifications/telegram` | `configureTelegramAdapter` | `{bot_token}` (write-only, stored by M3 in the installation scope) | same as GET | `notify.chat_settings_invalid`, `auth.operator_required` | `session` (operator) |
| GET | `/v1/operator/email-delivery` | `getEmailDelivery` | — | settings without the secret, `configured`, `last_test_ok` | `auth.operator_required` | `session` (operator) |
| PUT | `/v1/operator/email-delivery` | `configureEmailDelivery` | `{mode, host?, port?, tls?, sender, provider?, credential}` (credential to M3, write-only) | same | `notify.email_settings_invalid` | `session` (operator) |
| POST | `/v1/operator/email-delivery/test` | `testEmailDelivery` | `{to}` | `{ok}` | `notify.email_delivery_failed` | `session` (operator) |
| GET | `/v1/operator/health` | `getPlatformHealth` | — | `HealthReport` | `auth.operator_required` | `session` (operator) |
| GET | `/v1/operator/audit` | `listInstallationAudit` | `limit`, `cursor` | `Page[AuditRecord]` | `auth.operator_required` | `session` (operator) |
| GET / PUT | `/v1/operator/telemetry` | `getTelemetrySettings` / `updateTelemetrySettings` | `{enabled, endpoint, protocol}` | same | `telemetry.settings_invalid` | `session` (operator) |

**Chat and email approvals** (ruling R16): each link opens an M13 page in the UI that presents the link's
`approval_link` credential (never in a URL path or query) to M9's `approvePendingAction` or
`rejectPendingAction`; M1 refuses it for anyone but its recipient, for any other pending action, and
after one use or its expiry.

**The public `AuditRecord`** carries every `AuditEntry` field **except `tenant_id`** (the tenant is the
caller's; no tenant id appears in the public document, rules 1).

**Ids minted:** `aud_` (audit entry), `alr_` (alert rule), `alt_` (alert), `nch_` (notification
channel), `ndl_` (notification delivery record).

**Actions declared for M1** (`ActionSpec`): `audit.read` and `audit.export` (min role admin;
owners and admins, 6.13); `usage.read` (OQ 7); `alert_rule.manage` (admin).


**Actions** (ruled 2026-11-01; declared as `ActionSpec`s in `oaf-kernel`'s contract module, not in a fake, and checked with `M01.authorize`; operator routes use `M01.require_operator` and declare none):

| `ActionSpec.name` | Operations | `min_role` | `reads_only` | `shareable` | `run_scope` | `job_ok` |
|---|---|---|---|---|---|---|
| `audit.read` | `listAuditEntries` | `admin` | true | false | `none` | false |
| `audit.export` | `exportAuditEntries` | `admin` | true | false | `none` | false |
| `usage.read` | `getUsage` | `admin` | true | false | `none` | false |
| `alert.read` | `listAlertRules`, `listAlerts` | `admin` | true | false | `none` | false |
| `alert_rule.manage` | `createAlertRule`, `updateAlertRule`, `deleteAlertRule` | `admin` | false | false | `none` | false |
| `notification_settings.manage` | `getMattermostAdapter`, `configureMattermostAdapter` (phase 4, P4S-31) | `admin` | false | false | `none` | false |

`/v1/me/notification-channels` acts only on the caller's own user and declares no action. The operator
Telegram paths use `M01.require_operator` and declare none.

**Chat adapters and channel verification** (phase 4; P4S-31, plan Gap G15, design 6.13). Mattermost is
configured **per tenant** by a tenant admin: the server URL and a bot token, the token stored by M3 as a
tenant secret of purpose `chat_adapter` (written through M3's `ChatAdapterSecrets` door, which admits M13
only, from `configureMattermostAdapter`; absent from M3's generic secret operations as `provider_key` is) and used for each delivery through
`M03.use_secret(…, reason="chat_delivery")`. Telegram is configured **once per installation** by the
operator: one bot token, an M3 installation secret of purpose `telegram_bot`, read with
`M03.read_installation_secret`. **A Mattermost token is bound to the URL it was saved with.** Changing `server_url` requires a new `bot_token`: the stored token is discarded (its M3 secret deleted) in the same change, and a changed URL sent without a token is refused with `notify.chat_settings_invalid` and changes nothing. Every use of a token — the check below and each delivery — targets only the `server_url` stored in the same `mattermost_settings` row, so a stored token is never sent to a server it was not entered for. `configure…` checks the token against the service once (Mattermost
`GET /api/v4/users/me`, Telegram `getMe`), from M13's process as email delivery reaches its server, and answers
`notify.chat_settings_invalid` without storing it when that fails. WhatsApp is not built (6.13).
`addMyNotificationChannel` takes `kind` `mattermost` (address: the user's Mattermost username on the
tenant's server) or `telegram` (address: the numeric chat id the user gets by starting a chat with the
installation's bot); it answers `notify.channel_kind_unavailable` while that adapter is not configured,
and **sends a one-time code on the channel**: six digits, valid 10 minutes, at most 5 attempts, stored
only as its hash. `verifyMyNotificationChannel` sets `verified_at`; a wrong code is
`notify.verification_failed` and the fifth wrong one, or a late one, `notify.verification_expired` (add the
channel again for a new code). **An unverified channel receives nothing except its own verification code**: the one-time code message is the only thing ever sent to it, at most 3 codes per channel per hour and 10 per user per hour (a further add answers `notify.verification_rate_limited` and sends nothing). Email needs no channel row:
the user's verified account email is always a channel.


## 4. Events

**Emitted:**

| `type` | Payload |
|---|---|
| `observability.alert.raised` | `{alert_id, rule_id, condition, subject_kind, subject_id, channel, subscription_id?}` — for a webhook channel, M12 delivers it to `subscription_id` |
| `observability.alert_rule.changed` | `{alert_rule_id, change: "created" \| "updated" \| "deleted"}` |
| `observability.email_delivery.changed` | `{configured}` (installation stream) |

Audit writes emit **no** event (an audit-of-an-audit loop is not wanted). Events are written to
`m13_observability.outbox` and read through the ADR 0015 pattern (ruling R10).

**Consumed:**

| `type` | From | Action |
|---|---|---|
| `run.run.failed` | M9 | `raise_alert(workflow_failed, …)` when `definition.kind` is `workflow` |
| `trigger.watcher.stopped` | M11 | `raise_alert(watcher_stopped, …)` |
| `tools.connection.needs_attention` | M5 | `raise_alert(connection_needs_attention, "connection", connection_id, …)` — a connection's credentials expired |
| `vault.secret.mint_failed` | M3 | `raise_alert(connection_needs_attention, "connection", connection_id, …)` (6.3). One failure can produce both events; both use the connection as the subject, so `raise_alert`'s de-duplication sends one alert |
| `provider.spend_limit.passed` | M4 | `raise_alert(soft_spend_limit_passed, …)` |
| `tenancy.buyer.restored` | M2 | email the publisher's owners and admins (template `buyer_restored`) that a buyer's owner undid the publisher's deletion (fix round 3, ruling R39), through M2's `enqueue_event_job` |
| `file.tenant_purge.stalled` | M18 (installation stream) | adds the `tenant_purge_stalled` warning to platform health (operator only; ADR 0006 rule 10's overdue-tombstone alert) and records it with `record_installation_audit(None, …)`. Installation scope: no tenant alert rule applies and `raise_alert` is not called. M18 calls no `raise_alert` |

The tenant's rows are removed at the end of the grace by `m13_observability.purge_tenant_rows(uuid)` under
M2's grace-end purge (ruling R16), audit entries included unless OQ 4 decides otherwise.

## 5. Errors

| Code | Status | en | es |
|---|---|---|---|
| `audit.tenant_mismatch` | 400 | This audit entry belongs to a different workspace. | Esta entrada de auditoría pertenece a otro espacio de trabajo. |
| `audit.request_id_required` | 400 | A run can read only one call's audit entries, by its request id. | Una ejecución solo puede leer las entradas de auditoría de una llamada, por su identificador de solicitud. |
| `audit.context_mismatch` | 400 | This audit entry names a different source or actor than the request. | Esta entrada de auditoría indica un origen o autor distinto al de la solicitud. |
| `audit.scope_mismatch` | 400 | This audit entry's scope does not match the operation it was sent to. | El alcance de esta entrada de auditoría no coincide con la operación a la que se envió. |
| `audit.bad_range` | 400 | The start of the period must be before its end. | El inicio del período debe ser anterior a su fin. |
| `usage.bad_range` | 400 | The start of the period must be before its end. | El inicio del período debe ser anterior a su fin. |
| `alert.rule_not_found` | 404 | Alert rule not found. | No se encontró la regla de alerta. |
| `alert.channel_unavailable` | 400 | That way of sending alerts is not available yet. | Esa forma de enviar alertas todavía no está disponible. |
| `notify.unknown_template` | 500 | The message template is missing. | Falta la plantilla del mensaje. |
| `notify.email_settings_invalid` | 400 | These email settings are not complete. | Esta configuración de correo no está completa. |
| `notify.email_delivery_failed` | 502 | The test email could not be sent. Check the settings and try again. | No se pudo enviar el correo de prueba. Revisa la configuración e inténtalo de nuevo. |
| `notify.channel_not_found` | 404 | Notification channel not found. | No se encontró el canal de notificación. |
| `notify.channel_kind_unavailable` | 400 | That chat app is not available yet. | Esa aplicación de chat todavía no está disponible. |
| `notify.verification_failed` | 400 | That code is not right. Check the message and try again. | Ese código no es correcto. Revisa el mensaje e inténtalo de nuevo. |
| `notify.verification_expired` | 410 | That code has expired. Add the channel again to get a new one. | Ese código venció. Agrega el canal de nuevo para recibir otro. |
| `notify.verification_rate_limited` | 429 | Too many codes were requested. Wait a while and try again. | Se pidieron demasiados códigos. Espera un rato e inténtalo de nuevo. |
| `notify.chat_settings_invalid` | 400 | The chat app did not accept these settings. Check the address and the bot token. | La aplicación de chat no aceptó esta configuración. Revisa la dirección y el token del bot. |
| `telemetry.settings_invalid` | 400 | These telemetry settings are not valid. | Esta configuración de telemetría no es válida. |

Kernel codes raised as-is: `auth.unauthenticated`, `auth.forbidden`, `request.bad_id`,
`request.validation`, `request.bad_cursor`. From M1: `auth.operator_required`.

**Platform health warning keys** (`HealthReport.warnings`; message text in the kernel catalogue):

| Key | When | en | es |
|---|---|---|---|
| `health.master_key_backup_unconfirmed` | `VaultHealth.backup_confirmed` is false | The master key backup has not been confirmed yet. Save the backup and confirm it. | La copia de seguridad de la clave maestra aún no se ha confirmado. Guarda la copia y confírmala. |
| `health.signup_key_pending` | `signup_keys_pending` > 0 (T13) | Some new workspaces are still waiting for their encryption key after 5 minutes. Check that the vault is unlocked. | Algunos espacios de trabajo nuevos siguen esperando su clave de cifrado después de 5 minutos. Comprueba que la bóveda esté desbloqueada. |
| `health.egress_installation_wide` | M10 reports at least one installation-wide egress allowlist entry (R30, C59), phase 2 | Some egress allowlist entries are reachable from every workspace. | Algunas entradas de la lista permitida de salida son accesibles desde todos los espacios de trabajo. |
| `health.tenant_purge_stalled` | M18's `file.tenant_purge.stalled` event (section 4; ADR 0006 rule 10's overdue tombstone), phase 2 | A deleted workspace's files are overdue for removal. Check the files service and its storage. | La eliminación de los archivos de un espacio de trabajo borrado está atrasada. Revisa el servicio de archivos y su almacenamiento. |

The Spanish text gets the same native-speaker pass as the email templates before phase 1 closes.

**Email templates** (each with an `en` and an `es` version, chosen by the recipient's language, phase 1
plan Task 5): `verify_email`, `invitation`, `password_reset` (phase 1); `support_grant_requested`
(phase 1, M2); `buyer_restored` (phase 1, M2, R39); `alert` (phase 2); `pending_action` (phase 4). Every template is read by a native
Spanish speaker before phase 1 closes (phase 1 plan Task 11).

## 6. The fake

`FakeObservability` (in `oaf-kernel`) implements the protocols above in memory. Each part lands in the
phase that delivers it (section 8); until then the protocol is a type only (ruled 2026-10-31):

| Phase | Fake behaviour for | Kernel task |
|---|---|---|
| 1 | `AuditLog`, `Email` (templates except `alert` and `pending_action`), `PlatformHealth` | phase 1 Task 11 |
| 2 | `Alerts`, `Telemetry`, the `alert` email template | phase 2 Task 0f |
| 4 | `Notifications`, pending-action credentials and `fake.link_for`, the `pending_action` email template | phase 4 Task 0c |

- **Audit:** entries in a list per tenant; `record_audit` checks the entry's tenant against `ctx`, refuses
  an entry whose `source` or `actor` differs from `ctx`'s (`audit.context_mismatch`) and re-runs `redact` (a `SecretStr` left
  in `before`/`after` raises); there is no update or delete
  method at all. `fake.entries(tenant)` for assertions.
- **Email:** `fake.configure_email(True | False)`; when false, **both senders** return
  `not_configured`; when true, messages land in `fake.outbox` rendered in the recipient's language,
  so a caller can click the link in a test. **Each entry records which operation sent it**
  (`send_email` or `send_untenanted_email`) and the tenant it carried, if any (a test aid only: the `outgoing_email` table holds no tenant, section 1) — without that a test
  cannot tell the two senders apart, and telling them apart is the whole point of the 2026-11-02
  split. **Each sender refuses a template outside its own subset, and queues nothing when it does** — a
  refusal after queueing has already sent the mail and still passes a raises-check, so the
  *nothing-queued* half is the load-bearing one. **The fake must enforce this**, because
  `UntenantedEmailTemplate` and `TenantedEmailTemplate` bind a type checker and nothing at run time:
  a fake that queues `alert` from `send_untenanted_email` lets every test of the 2026-11-02 split
  pass against an implementation that split nothing. **Derive both subsets from the declared
  `Literal`s** rather than restating their members here, exactly as `EmailTemplate` is derived from
  them in section 2 — a fake carrying its own copy of a membership list is a third place for it to
  drift. Note that `password_reset` is **in both subsets**, so it is a violation for neither sender.
  **The subset check comes FIRST, in every configuration state**: a template outside the sender's
  subset raises whether delivery is configured or not, and never returns `not_configured`. Stated
  because the two rules are otherwise both unconditional — a fake checking configuration first
  would answer `not_configured` to a bad template, failing the subset test in a way that reads as
  the check being **absent** rather than as a question of order, so the symptom points at the
  wrong defect.
  The two **credential** refusals of ADR 0020 point 2 are **not** the fake's to make — see section 7.
- **Alerts and notifications:** `fake.alerts` and `fake.sent` record deliveries;
  `fake.link_for(pending_action_id, user_id)` returns the `approval_link` credential the M1 fake issued,
  which a test presents to the M9 fake.
- **Health:** `fake.set_health(**parts)`.
- **Told to raise:** `fake.fail_next(operation, code)` for any code in section 5;
  `fake.fail_email_delivery()` makes the test send raise `notify.email_delivery_failed`.
  Each queued message carries the `email_id` its send returned (`fake.outbox[i].id`);
  `fake.give_up_on(email_id, reason)` marks it failed for good, which `undelivered_emails` then
  reports (added 2026-12-09).

## 7. Contract tests

- `test_audit_entry_has_the_standard_shape` — every field of `AuditEntry`; `at` in UTC.
- `test_record_link_audit_executable_only_by_m18_link_owner` (fix round 4)
- `test_platform_health_warns_on_signup_key_pending_over_five_minutes` (T13)
- `test_record_link_audit_records_only_the_bound_file` (T16) — the entry's file is always the credential's.
- `test_record_link_audit_cannot_record_another_actor` (T14) — it takes no actor argument; the entry's actor always equals the issuer recorded on the credential.
- `test_record_link_audit_takes_tenant_from_scope_and_records_issuing_actor_with_source_file_link` (Task 12 fix round 1, m4-6) — a call under any credential other than a `file_link` is refused; the entry's tenant is the derived one; actor and source as ruled.
- `test_secret_change_logged_without_value` — "secret X changed" with id and metadata only (phase 1 Task 5).
- `test_entry_with_secret_value_refused` — the entry is not stored and the call raises. A secret in an
  entry is a programming error, so there is no M13 code: it surfaces as `platform.internal` (500).
- `test_tenant_admin_cannot_edit_or_delete_entry` — no endpoint; the database refuses `UPDATE` and `DELETE` from application roles.
- `test_audit_readable_by_owner_and_admin_only`
- `test_audit_entry_for_other_tenant_refused` — `audit.tenant_mismatch`.
- `test_scope_must_match_operation` — a `tenant`-scoped entry to `record_installation_audit` and an `installation`-scoped entry to `record_audit` are each `audit.scope_mismatch`, asserted separately, and neither stream changes (ruled 2026-11-02, oaf-api#156).
- `test_source_and_actor_must_match_call_context` — an entry whose source or actor differs from ctx's is `audit.context_mismatch`; a matching one is stored.
- `test_approval_link_answer_audited_under_its_credential`
- `test_installation_audit_unreadable_except_through_operator_definer`
- `test_connection_needs_attention_alert_sent_once_for_one_failure`
- `test_queued_email_holds_no_link_token_in_clear` — the row holds a sealed link only, null after send.
- `test_telemetry_settings_hold_no_secret`
- `test_usage_grouped_by_workflow_through_version_ref` — **real only** (`REAL_ONLY`): `GET /v1/usage` reads
  M4's records through `M04.query_usage`; there is no M13 internal operation for it and the fake has no
  usage.
- `test_job_credential_writes_audit_and_alerts_only_through_listed_tables` (job-credential ruling)
- `test_audit_query_never_crosses_tenants`
- `test_run_credential_reads_only_its_own_runs_entries_by_request_id` (M15 undo, R19)
- `test_stalled_purge_event_raises_platform_health_warning` (M18's installation event)
- `test_installation_audit_accepts_no_credential_from_maintenance`
- `test_publisher_actions_marked_publisher_in_buyer_log`
- `test_rolled_back_change_leaves_no_entry` (in-process)
- `test_audit_export_matches_query`
- `test_invitation_without_email_delivery_returns_link` — Review Focus 4, with M1.
- `test_every_email_template_has_en_and_es` — over the **derived** `EmailTemplate`, so a template
  added to either subset is covered without touching this test.
- `test_email_sent_in_recipient_language`
- `test_each_sender_refuses_a_template_outside_its_own_subset` (2026-11-02) — **outside its own**,
  not *from the other*: `password_reset` is in **both** subsets (section 2), so a test that reads the
  name as "the other subset's templates" would pick the overlap and assert a refusal this contract
  requires **not** to happen — two lines from the test that exists to protect that case. Parametrised
  over both senders, asserting that the call raises **and that nothing is queued**; the exception
  **type is not pinned**, because section 5 declares no code for it and the listener answers it with
  **422** `request.validation` from the request model, which is a request-shape problem rather than a
  decision M13 makes. That holds because the request model takes its template type **from this
  Protocol**, and ADR 0020 point 2 requires the declaration and the model not to drift — cited so a
  reader is not left assembling the argument. The types forbid it and nothing enforces them at run time, so this is the module suite's
  half of the split. **Each direction must be asserted non-empty**: the parametrisation is over a set
  difference, one side of which has a single member today, so an edit moving `verify_email` into the
  tenanted subset would empty that direction and it would pass having asserted nothing. A
  parametrised test with no cases is an empty answer sheet, and it is green.

- `test_verification_and_self_service_reset_use_the_untenanted_sender` (2026-11-02) — and the
  admin-triggered `createPasswordResetLink` (M01) uses `send_email`, under a `session` inside a
  tenant. Reset mail is two paths and this is the test that keeps them apart.

**Two names were retracted from this list on 2026-11-02, and they are recorded rather than removed.**
An earlier draft named `test_untenanted_sender_refuses_a_forwarded_credential` and
`test_tenanted_sender_refuses_a_null_credential_kind` here. **Neither is expressible as a module
contract test.** `send_untenanted_email` takes no `ctx`, so nothing can forward a credential through
it, and `TenantContext.credential` is a required `CredentialKind` with no default, so there is no
NULL to hand `send_email`. Both refusals are the **internal adapter's** — ADR 0020 point 2 — and are
asserted in `oaf-kernel`'s adapter tests, where an adapter exists; the NULL-kind path is reached
there through an **unknown credential hash**, since the definer returns a kind only for a row
matching hash *and* tenant.

They are named here rather than silently dropped because **nothing automated reads a name in this
section** — measured: `scripts/contracts/check_contracts.py` contains no reference to a test name at
all. So a removed name is indistinguishable from one that never existed, and *"the contract names a
test for it"* is exactly the assurance a reader takes from a name that is present.
- `test_email_credential_read_through_installation_secret_and_audited`
- `test_alert_raised_for_each_condition` (phases 2–5 as sources arrive)
- `test_alert_delivered_on_rule_channel`
- `test_alert_delivered_on_workflow_channel` (glue#372, P4S-40) — `createAlertRule` accepts
  `channel="workflow"` with a published workflow as its target, and a matching `raise_alert` starts one
  run of that workflow's current published version in the rule's tenant; a second raise inside the
  de-duplication window starts none.
- `test_notification_link_single_use` (with M1's and M9's fakes, R16)
- `test_notification_link_bound_to_recipient` — a forwarded link answered by another person is refused;
  and once the first recipient has answered, **the other recipient's own link is refused too**: a link
  dies once its action is answered (amended 2026-11-19, oaf-kernel#231, as oaf-api#495 built it).
- `notify_pending_action`'s caller (amended 2026-11-19, oaf-kernel#231):
  `test_notify_pending_action_admitted_for_the_owning_run` (a link reaches each recipient),
  `test_notify_pending_action_refused_for_a_run_that_does_not_own_the_action` (another run of the
  same tenant: `auth.forbidden`, nothing sent),
  `test_notify_pending_action_refused_for_another_tenants_run` (`auth.forbidden`, nothing sent).
- `test_notification_link_refused_when_recipient_lost_permission`
- `test_notification_link_expires`
- `test_no_link_token_or_hash_stored_by_m13` (R16)
- Phase 4 additions (P4S-31): `test_approval_link_answer_audited_under_its_credential`,
  `test_channel_unverified_receives_nothing` (only its verification code), `test_channel_verification_code_single_use_and_expires`,
  `test_verification_codes_rate_limited`, `test_mattermost_url_change_requires_new_token_and_discards_old`,
  `test_mattermost_token_only_sent_to_its_saved_url`,
  `test_mattermost_token_never_returned_or_logged`, `test_telegram_adapter_operator_only`,
  `test_channel_kind_unavailable_until_adapter_configured`.
- `test_operator_actions_written_to_installation_stream_only` (R5)
- `test_webhook_channel_alert_carries_subscription_id`
- `test_platform_health_operator_only_and_free_of_tenant_data`
- `test_health_shows_backup_warning_until_confirmed` — while `VaultHealth.backup_confirmed` is false,
  `HealthReport.warnings` holds the key `health.master_key_backup_unconfirmed`.
- `test_telemetry_attributes_within_allow_list` — no tenant data, no credential hash.
- `test_trace_spans_services_with_traceparent` (phase 2)

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | Audit log: write, query, export, no edit or delete; installation audit for operator actions; email delivery (SMTP or provider key in M3's installation scope) with the copy-a-link fallback; the `verify_email`, `invitation`, `password_reset` and `support_grant_requested` templates in `en` and `es`; the usage screen over M4's records; platform health with what exists in phase 1 (vault warnings from M3, auth warnings from M1, provider error rates from M4). |
| 2 | OpenTelemetry export (design 9) with the metric names below; platform health gains runner capacity, queue depth and the oldest queued run's wait, failing boxes and overdue purges, and the standing installation-wide egress note; alert rules with the email channel for `workflow_failed` (sources as M9 and M11 arrive) and `watcher_stopped`. |
| 3 | `connection_needs_attention` alerts (M5, M3). |
| 4 | Notification adapters for Mattermost and Telegram, and pending actions sent to chat and email with single-use, person-bound approve/reject links (design 6.13; phase 4 exit check: approved from a chat message); alerts whose channel is a workflow. |
| 5 | Alerts whose channel is an outbound webhook (M12). WhatsApp later, not yet decided (6.13). |

The Runs screen and the run view are **M9's** (M09 section 8; design 8.1: screens belong to their
module). This section listed "the Runs screen over M9's `listRuns`" in phase 2 until 2026-11-03; it is
removed so there is one screen, built under M9, and M13's acceptance test is reused there (P2-G26,
audit G13).

### Metric names (amended 2026-11-03, P2-AG47)

The OpenTelemetry metrics the platform emits, by name. The kernel exports this list as
`oaf_kernel.telemetry.METRIC_NAMES` and its test fails on a metric emitted outside it, so adding or
renaming a metric is a contract change here first. Attributes come only from the kernel's
`ALLOWED_ATTRIBUTES`; a value is a count or a time, never tenant data, a credential or its hash.

| Name | Kind, unit | Emitted by | Attributes |
|---|---|---|---|
| `oaf.http.server.duration` | histogram, ms | every service with an HTTP listener | `http.request.method`, `http.route`, `http.response.status_code`, `oaf.module` |
| `oaf.internal.call.duration` | histogram, ms | every ADR 0020 internal client | `oaf.operation_id`, `oaf.status` |
| `oaf.telemetry.dropped_attributes` | counter | every service | `oaf.module` |
| `oaf.audit.write_failed` | counter | `oaf-orchestrator`, `oaf-runner`, `oaf-triggers` (P2-G10) | `oaf.module` |
| `oaf.runs.started` | counter | `oaf-orchestrator` | `oaf.status` (the definition kind) |
| `oaf.runs.ended` | counter | `oaf-orchestrator` | `oaf.status` (the terminal state) |
| `oaf.runs.queue_depth` | gauge | `oaf-orchestrator` | — |
| `oaf.runs.queue_oldest_wait` | gauge, s | `oaf-orchestrator` | — |
| `oaf.runs.claim.duration` | histogram, ms | `oaf-orchestrator` | — |
| `oaf.run_events.latency` | histogram, ms | `oaf-orchestrator` (write to SSE send; budget p95 ≤ 1 s) | — |
| `oaf.run_events.notify_batches` | counter | `oaf-orchestrator` (the coalescer) | — |
| `oaf.sse.subscribers` | gauge | `oaf-orchestrator` | — |
| `oaf.ledger.outcome_unknown` | counter | `oaf-orchestrator` | `oaf.status` (`reconcile` or `await_approval`) |
| `oaf.pending_actions.open` | gauge | `oaf-orchestrator` | — |
| `oaf.boxes.running` | gauge | `oaf-runner` | — |
| `oaf.boxes.start.duration` | histogram, ms | `oaf-runner` | `oaf.status` |
| `oaf.boxes.lost` | counter | `oaf-runner` | — |
| `oaf.boxes.swept` | counter | `oaf-runner` (the sweeper) | `oaf.status` (the reason) |
| `oaf.broker.added_latency` | histogram, ms | `oaf-runner` (budget p95 ≤ 10 ms on a cache hit, ≤ 40 ms on a miss) | `oaf.status` (`hit` or `miss`) |
| `oaf.broker.refusals` | counter | `oaf-runner` | `oaf.error_code` |
| `oaf.proxy_fetch.requests` | counter | `oaf-runner` | `oaf.status`, `oaf.error_code` |
| `oaf.triggers.firings` | counter | `oaf-triggers` | `oaf.status` (the trigger kind) |
| `oaf.webhooks.received` | counter | `oaf-triggers` | `http.response.status_code` |
| `oaf.watchers.polls` | counter | `oaf-triggers` | `oaf.status` |
| `oaf.files.bytes` | counter, bytes | `oaf-api` (M18) | `oaf.status` (`upload` or `download`) |
| `oaf.files.transfer.duration` | histogram, ms | `oaf-api` (M18) | `oaf.status` |
| `oaf.alerts.raised` | counter | `oaf-worker` (M13) | `oaf.status` (the condition) |
| `oaf.email.sent` | counter | `oaf-worker` (M13) | `oaf.status` |

## Open questions

1. ~~**Audit atomicity across processes.**~~ **Resolved for phase 2 (2026-11-03, P2-G10):** M9, M10
   and M11 write audit entries over the internal listener after their commit, with an idempotency key
   derived from the change and a bounded retry (3 attempts, back-off); a write that still fails
   increments `oaf.audit.write_failed` and raises a platform-health warning. No new outbox kind. A crash
   between commit and audit can still lose one entry; closing that means an audit row per module outbox.
   (Was: in `oaf-api` the entry is written in the caller's transaction; a caller in another process
   writes over HTTP after its own commit.)
2. **The kernel shape of installation-scope entries and events** (owner: kernel 0.2.0 with M13). Ruling
   R5 decides the installation stream; `AuditEntry.tenant_id` and `Event.tenant_id` are still required
   plain `str`s (rules Gap 5).
4. ~~**Audit retention and tenant deletion.**~~ **Resolved 2026-11-03 (P2-AG54):** audit entries and
   the installation stream are kept **400 days**; a deleted tenant's audit log is purged with the rest of
   its data by M2's grace-end purge (ruling R16; section 4, under the events table). The period is M13's; rules.md *Retention* holds every table's.
7. **Who may read usage.** 6.13 does not restrict the usage screen; this contract declares
   `usage.read` and leaves its minimum role to the M1 role table review (admin proposed, since it
   shows spend).
8. ~~**Mattermost and Telegram credentials**~~ **Ruled 2026-11-18 (P4S-31, phase 4 plan Gap G15):**
   Mattermost per tenant (server URL and bot token in M3's tenant scope, set by a tenant admin through
   `configureMattermostAdapter`); Telegram per installation (one bot token in M3's installation scope, set
   by the operator through `configureTelegramAdapter`); `getMattermostAdapter` and `getTelegramAdapter`
   return no secret; a channel is verified by a one-time code (section 3 *Chat adapters and channel
   verification*).

Owners: 1, 2, 4, 7 — M13 at phase 1 start; 8 — ruled at phase 4 start (P4S-31).

**Resolved in fix round 1 (2026-10-29):** link tokens in the email queue (was OQ 5) — sealed under the
installation key through `M03.seal_installation_value`; the telemetry header secret — none is held: an
authenticated backend is reached through an operator-run OpenTelemetry Collector; audit `source` — taken
from the call context; duplicate soft-limit alerts — only the `provider.spend_limit.passed` event path
raises it (M4 calls no `raise_alert`); an operator's suspension of a workspace is written to the
installation stream only, **by design** (the owners see it as the tenant's state, M02).

**Resolved in the cross-check (2026-10-29):** installation-scope audit (OQ 2, all but the kernel shape)
— ruling R5; the credential behind a chat answer (was OQ 3) — ruling R16, M1's `approval_link`; alerts
from work with no credential (was OQ 6) — ruling R6, a `job` credential; the Runs screen (was OQ 9) —
M9's `listRuns` offers 6.13's filters (agent, workflow, trigger, status, time).

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A73 (`m13_observability.list_installation_audit`); A104 (`m13_observability.record_link_audit`, fix round 4; `(text)` since Task 12 fix round 3, T14 and T16); A50's grant to M13's service login
  `oaf_notify` (never `oaf_app`); A76 and A77 (M13's own `read_outbox` and `enqueue_event_job`, R38).
- **C:** C11 (installation stream and audit source), C23 (kernel shape); fix round 1: C30 (tables
  admitting `job`), C33 (no telemetry header secret), C34 (sealed email links), C38 (audit source from
  the call context); after fix round 1: C46 (`query_audit` under the assistant's run credential, for
  the undo table); fix round 2: C53 (per-module event definers; M13's alert jobs come from the emitters'
  own `enqueue_event_job`), C59 (the installation-wide egress note on platform health, R30); fix round 3: C69 (the `buyer_restored`
  email to the publisher, R39); fix round 4: C72 (the link-upload audit); phase 4 start (glue#81): C100 (chat
  adapter credentials and channel verification).

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. Section 8: the Runs screen removed from phase 2 (it is M9's; P2-G26, audit G13).
2. Section 8 *Metric names*: the list every service emits (P2-AG47).
3. OQ 1 resolved for phase 2 (P2-G10); OQ 4 resolved by rules.md *Retention* (P2-AG54).
4. Section 5: the warning key `health.tenant_purge_stalled` and its en/es text (2026-11-15). Section 4
   already raised it on `file.tenant_purge.stalled`; the table lacked its row (found by oaf-kernel#24).
5. Three gaps found building platform health and telemetry export (oaf-api#36; oaf-kernel#152,
   2026-11-17), all additive:
   - Section 2: the `telemetry_settings` row names its listener callers (`orchestrator`, `runner`,
     `triggers`), which until now had no way to learn whether or where to export. Not mutating, no
     credential kind, returns no secret.
   - Section 2: `HealthReport.queue_oldest_wait_s`, M9's `queue_health.oldest_wait_s`, with a
     default of null. It is null when the queue is empty or M9 could not be asked, never zero.
   - Section 5: the warning key `health.egress_installation_wide`, the standing R30 note C59 already
     required on the health screen, with its en/es text.

## Amendments (2026-11-19, oaf-kernel#231)

oaf-kernel#231 (the Phase 4 exit check "approved from a chat message") stopped on three gaps here.

1. **`notify_pending_action` admits `run` only, and only the run that owns the action** (section 2:
   the docstring, the table row, and *`notify_pending_action` over the internal listener*). `session`
   and `api_key` are removed: the orchestrator, the only caller, holds a run, and a person's credential
   would let a member send any action's links. Any other run, a run of another tenant, or no such
   action answers `auth.forbidden`, which the row now declares. The check is made in M1's
   `oaf.mint_approval_link` against `run_id`, a new column of M9's `oaf.pending_action_binding`
   (oaf-orchestrator and oaf-api add them; M01 and M09 amendments of this date).
2. **The wire request model** `NotifyPendingActionRequest(pending_action_id, recipients: list[UserId],
   summary_key, summary_params)`, response `Recorded`. The two summary fields are the in-process
   signature's, which the orchestrator already sends (`pending_action.notify.<kind>`); without them the
   listener could not carry the message.
3. **Chat delivery as M13**: the bot token through M13's own M3 door (purpose `chat_adapter`), sent
   through `M10.proxy_fetch` under route kind `chat_delivery` with the run credential forwarded (M10
   amendments of this date).
4. **A link dies once its action is answered** (section 2 docstring; section 7's
   `test_notification_link_bound_to_recipient`): after the first answer the other recipient's link is
   refused, as oaf-api#495 built. Section 7 also gains the three caller tests.

## Amendments (2026-11-20, glue#372)

1. **An alert whose channel is a workflow is delivered through `M09.start_run`** under a `job` bound to
   that rule (section 1 *Depends on*; M09 and M08 amendments of this date, P4S-40). `raise_alert` keeps its
   kinds; the delivery's own credential is the bound one, so the event job's plain `job` starts nothing.
   Section 7 gains `test_alert_delivered_on_workflow_channel`.

## Amendments (2026-12-09, invitation delivery)

An invitation whose mail ran out of retries showed as pending, and the admin had no way to know the
person never got it: `send_email` answered only a status, and the queue keeps nothing that names who
asked for a message.

1. **`SendResult.email_id`** (section 2): the queued message's id, `eml_` plus the `outgoing_email`
   row id, set only when `status` is `queued`. A default of null, so a result built without it still
   validates and no caller breaks.
2. **`EmailOutcomes.undelivered_emails(ctx, email_ids)`** (section 2): the ids among those given that failed for
   good, each with the same reason word `getEmailDelivery.last_failure.reason` uses. In process only;
   its one caller is M1, which stores the id on the invitation (M01 amendment of this date). Nothing
   about the queue changes: the row was already kept with its state and last error.
3. Section 6: the fake's `outbox[i].id` and `give_up_on`.
