# M11 — Triggers (contract)

| | |
|---|---|
| Module | M11 Triggers |
| Repository | `oaf-triggers` (webhook, schedule, watcher and inbound-email workers; serves the public `/v1/triggers…` and `/v1/hooks/…` paths, routed by M12's gateway as R11 routes M9's — amended 2026-11-03, P2-G5) (design 8.5) |
| Owning phase | 2 (webhook, schedule, missed schedules, per-trigger limits, the credential-free sample watcher); 4 (inbound email, connector watchers) |
| Kind | **Full contract** |
| ADRs implemented | 0014 (*Not measured*: production enqueue paths keyed on the trigger's own row; the open bug class for workers), 0020 (point 4: work with neither a user nor a run borrows no credential), 0015 (coalesced wake-ups, backstop poll), 0010 (schema `m11_triggers`), 0006 (attachments stored by M18) |
| Design | 6.9, 6.3 (M11 uses connection secrets for watchers), 6.1 (M11 keeps webhook signing secrets), 6.2 (suspension stops triggers), 6.6 and 6.8 (stopping a published agent or workflow stops its triggers), 6.5 (outside text is untrusted), 8.1 |
| Rulings that bind this module | R4, R5, R6, R8, R10, R17, R18, R20, R24, R31 — the 10 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

## Depends on

| Call | Why |
|---|---|
| `M01.authorize`, `M01.require_operator` | permission checks on trigger administration (rules 2); the inbound mail domain (operator) |
| `oaf.resolve_webhook_endpoint(text)`, `oaf.enqueue_webhook_firing(uuid, text, jsonb)` | a webhook: look up the endpoint by its URL token (no credential exists yet), then record the firing with a pre-allocated run id, count `max_starts_per_minute` and return the firing id, the run id and the firing's **bound `job` credential**, keyed on the endpoint row (rulings R6, R8, R31; fixes I11, I12) |
| `oaf.mint_bound_job_credential(text, uuid)` (M1's definer; fix round 3) and M11's own `oaf.firing_binding(uuid)` | inside `oaf.enqueue_webhook_firing`: M1 reads the firing's tenant and trigger through M11's binding definer (refused unless the firing was inserted, or reopened (fix round 5: only an `abandoned` row or one whose credential is dead, after every other credential of it was revoked), in the current transaction) and mints a `job` credential bound to that firing, expiring within 10 minutes and revoked when the handler answers; `authorize` admits it only for that trigger's firing actions |
| `M09.get_triggered_run` | the run for (trigger, firing key), under a live firing credential (fix round 3) |
| `oaf.firing_outcome(uuid)` (M11's own definer; fix round 4), M9's `m09_orchestrator.run_committed(uuid)` and M1's `oaf.revoke_firing_credentials(uuid)` (fix round 5) | the outcome lookup, and the keyed-retry check: keyed on the delivery's firing row, no tenant credential; in one transaction it revokes every credential of the firing, then reads and records the outcome; returns only committed / not committed and the run id |
| `oaf.enqueue_due_schedules()` | schedules: finds due `schedules` rows across tenants, applies the missed-run policy and enqueues one firing job per due slot, keyed on the schedule rows (fix I12) |
| `oaf.enqueue_trigger_run(uuid, text)` | the profile's test button: one firing of a known trigger with a test firing key, keyed on the trigger row, executable by `oaf_app` only for a trigger of the caller's derived tenant |
| `oaf.enqueue_watcher_polls()`, `oaf.enqueue_email_intake(text)` | watchers (keyed on the watcher rows) and inbound email (keyed on the address row found by its local part) |
| `m11_triggers.on_tenant_lifecycle(uuid)` (M11's own definer) | applies `tenancy.tenant.*` as installation maintenance, keyed on M2's outbox row (event-consumer rule) |
| `M09.start_triggered_run` | start a run from a firing job (`ctx` = the job credential, whose tenant the firing definer took from the trigger's row) with the pre-allocated run id, the trigger row's pinned target and its `source_node_id` (oaf-orchestrator#104); enforces `max_running` |
| `M09.await_trigger_response` | the respond-with-result webhook mode, awaited by the firing job |
| `M08.trigger_nodes` | inside `set_triggers_enabled_for(enabled=True)` for a workflow: create, retarget or disable the triggers of this version's trigger nodes (fix I18) — phase 4 |
| `M06.current_published` | check a trigger's target is a published agent version (6.6) |
| `M08.current_published` | check a trigger's target is a published workflow version (6.8) — phase 4 |
| `M05.get_connection` | a connector watcher's connection — phase 4 |
| `M03.use_secret` | a connector watcher polling a connection, as M11's service identity under the job's credential, audited with the reason (6.3 table; rulings R4, R6) — phase 4. M11's vault client is built with `vault.for_module("M11")`, the module identity M3 records (M03 *Module identity*); M11's tests use the M3 fake's `for_module("M11")` |
| `M03.verify_webhook_signature` | checking an inbound webhook signature **before any job exists** (fix round 2, ruling R24): an ADR 0020 internal call with no credential, by the secret's **handle** and the endpoint id that `oaf.resolve_webhook_endpoint` returned from M11's own row; M3 reads only its own tables, checks the MAC and answers true or false, for `oaf-triggers` only, audited by M3 with reason `webhook_signature` (decides OQ 2). No definer of M3 reads an M11 table |
| `M03.create_secret`, `M03.replace_secret_value`, `M03.delete_secret` | a webhook signing secret is stored encrypted by M3 with `purpose="webhook_signing"` and `bound_ref` = the endpoint id; M11 keeps its `sec_…` handle (6.1 table: "only a hash or an encrypted value is stored"; ruling R4's pattern) |
| `M10.proxy_fetch` | every watcher poll of an outside URL goes through M10's egress proxy (ruling R8) |
| `M18.store_file` | inbound-email attachments as files (6.9), owner kind `trigger`, under the intake job's `job` credential — phase 4 |
| `M13.record_audit` | audit of every trigger change and secret rotation |
| `M13.record_installation_audit` | the inbound mail domain (operator, ruling R5) |
| `M13.raise_alert` | "a watcher stops" alerts (6.13); M13 also consumes `trigger.watcher.stopped` |

## 1. Owns

Schema `m11_triggers` (ADR 0010). Tenant tables carry `tenant_id` with RLS enabled and forced;
`installation_id` where a trigger belongs to an installed template.

**Tables whose pinned policy admits the `job` credential** (ruling of 2026-10-29; for Task 12):
`triggers` (read; status of a failing watcher), `trigger_firings` (the firing job writes the outcome,
run id and response, and clears the payload), `watchers` and `watcher_seen` (the poll job),
`email_addresses` (read by the intake job: sender allowlist), `outbox`. `webhook_endpoints` and
`schedules` are read and written only by the definers above, never by a job.

**Definers M11 owns** (`oaf.resolve_webhook_endpoint`, `oaf.enqueue_webhook_firing`,
`oaf.enqueue_due_schedules`, `oaf.enqueue_trigger_run`, `oaf.enqueue_watcher_polls`,
`oaf.enqueue_email_intake`, `oaf.firing_outcome`) read and write `m11_triggers` rows, so they are written, tested and migrated
by M11's repository (`oaf-triggers`) into the `oaf` schema by an owner whose grants reach only the named
`m11_triggers` tables; M01's guard pins them by signature (as M9's, M09 *Depends on*).

| Table | Holds |
|---|---|
| `triggers` | id, kind (`webhook`, `schedule`, `watcher`, `email`), target (`agent` or `workflow`, id, **pinned published version**; or `diagnostic`, the built-in version 1 — amended 2026-11-03, P2-G2), `source_node_id` (a workflow's trigger node, so a republish keeps the trigger), enabled, `disabled_by_suspension` (on only while a suspension turned it off), `max_running`, `max_starts_per_minute`, created by, `installation_id` |
| `webhook_endpoints` | trigger id, the URL's random path token, auth mode (`signature` or `header_key`), the secret (**hash** for a header key; for a signing secret, the **M3 handle** of the value M3 stores encrypted), response mode (`at_once`, `with_result`), wait timeout |
| `schedules` | trigger id, cron expression or plain interval ("every N minutes", "daily at 09:00"), **time zone (required)**, missed-run policy (`run_once`, `skip`), next fire time, last fired slot |
| `watchers` | trigger id, source kind (`rss`, `http_poll` in phase 2; per-connector kinds in phase 4), URL or connection id, interval, push subscription where the service offers one, status (`active`, `failing`, `stopped`), last poll, last error |
| `watcher_seen` | trigger id, item key (a hash of the item's identity), first seen — what the watcher "has already seen" (6.9) |
| `email_addresses` | trigger id, the random local part, optional sender allowlist (phase 4) |
| `trigger_firings` | id (a **random uuid**, unguessable: it is the only key `oaf.firing_outcome` takes; fix round 5), trigger id, **firing key** (webhook delivery id, schedule slot, watcher item key, email message id, test key), **run id pre-allocated by the firing definer**, input payload (until the job has started the run; then cleared), outcome (`pending`, `started`, `limited`, `refused`, `abandoned`), `reopened_txid` and `credential_expires_at` (the current bound credential's expiry, copied at mint; fix round 5), the response for a with-result webhook, time — used for per-minute limits, de-duplication, the waiting webhook handler and the trigger's history |
| `inbound_email_settings` | installation scope, no `tenant_id`: the mail domain; inbound email is off until it is set (6.9) |
| `outbox` | this module's events, written in the transaction of the change (ruling R10) |

## 2. Internal interface

`oaf_kernel.contracts.m11`; internal paths `/internal/m11/v1/…`.

### Models (summary)

- `TriggerTarget(kind: Literal["agent","workflow","diagnostic"], id: str, version: int)`. **Amended
  2026-11-03 (P2-G2):** `diagnostic` names M09's built-in diagnostic definition (`id` `"diagnostic"`,
  `version` 1, always published, so `trigger.target_not_published` never applies to it). Only a tenant
  **admin** may create, update or enable a trigger whose target is `diagnostic` (`auth.forbidden`
  otherwise, whatever the credential kind). Its firings start a diagnostic run that runs a **fixed**
  script; the firing payload (a webhook body, a polled item) is passed as data only and never chooses
  the run's actions (M09 *The diagnostic task*). It exists so the phase 2 exit check shows
  webhook, schedule and watcher runs on the real path before agents (phase 3) and workflows (phase 4).
- `TriggerCreate` — one of `WebhookSpec(auth_mode, response_mode, timeout_s)`,
  `ScheduleSpec(cron | every_minutes | daily_at, time_zone, missed: Literal["run_once","skip"])`,
  `WatcherSpec(source: Literal["rss","http_poll"] | ConnectorWatcher, url | connection_id, interval_s)`,
  `EmailSpec(sender_allowlist: list[str] | None)`; plus `target`, `max_running`,
  `max_starts_per_minute`.
- `ConnectorWatcher(kind: Literal["gmail.new_message", "imap.new_message", "github.new_issue"], params:
  dict)` (phase 4, P4S-30) — `params`: Gmail `{query?}` (a Gmail search, default `in:inbox`), IMAP
  `{mailbox = "INBOX"}`, GitHub `{repository, labels?}`; the item key is the message id or the issue
  number. All three **poll** on `interval_s` (minimum 60); none uses push in phase 4.
- **The inbound email run input** (phase 4, P4S-29): `{message_id, from, to, subject, text, html?,
  attachments: list[FileRef]}` (M09's `FileRef`), every field untrusted outside text.
- `Trigger(id, kind, target, enabled, limits, spec_view, url | address | None, created_at)` — never
  a secret.
- `TriggerSecretIssued(trigger_id, secret: SecretStr)` — returned once.

```python
class Triggers(Protocol):
    async def create_trigger(self, ctx: TenantContext, req: TriggerCreate) -> tuple[Trigger, TriggerSecretIssued | None]:
        """Create a trigger on a published version; a webhook's secret is returned once, never again."""
        # Kinds: session, api_key, delegation (installation items). Callers: oaf-api.
    async def get_trigger(self, ctx: TenantContext, trigger_id: str) -> Trigger:
        """One trigger, without its secret."""
    async def list_triggers(self, ctx: TenantContext, filters: TriggerFilter, page: PageParams) -> Page[Trigger]:
        """Triggers in the tenant, filterable by target and kind."""
    async def update_trigger(self, ctx: TenantContext, trigger_id: str, update: TriggerUpdate) -> Trigger:
        """Change limits, schedule, interval, response mode or allowlist."""
    async def delete_trigger(self, ctx: TenantContext, trigger_id: str) -> None:
        """Delete a trigger; its URL or address stops answering at once."""
    async def set_trigger_enabled(self, ctx: TenantContext, trigger_id: str, enabled: bool) -> Trigger:
        """Turn one trigger on or off."""
    async def rotate_webhook_secret(self, ctx: TenantContext, trigger_id: str) -> TriggerSecretIssued:
        """Issue a new signing secret or header key, shown once; the old one stops working."""
    async def set_triggers_enabled_for(self, ctx: TenantContext, target: TriggerTarget, enabled: bool) -> int:
        """Turn off (on stop) or on (on publish) every trigger of an agent or workflow, retargeting them to
        `target.version`; for a workflow on publish, reads `M08.trigger_nodes(target)` and creates the
        triggers of new trigger nodes, keeps those of unchanged node ids, and disables those of removed
        nodes; returns how many are on. A webhook created this way has no secret until its node panel calls
        `rotateTriggerSecret` (shown once); until then it refuses every call."""
        # Kinds: session, api_key, delegation, run (on-behalf-of: an assistant publish, R20). Callers: oaf-api (M6, M8).
    async def fire_test(self, ctx: TenantContext, trigger_id: str, input: dict) -> str:
        """The profile's "test" button: one firing through `oaf.enqueue_trigger_run(trigger, test key)`,
        then the same firing job as any other; returns the pre-allocated run id."""
        # Kinds: session, api_key. Callers: oaf-api.

class InboundEmailSettingsApi(Protocol):
    async def get_inbound_email_settings(self) -> InboundEmailSettings:
        """The installation's mail domain, or none."""
        # Kinds: none (installation scope, operator). Callers: oaf-api (M17 operator settings).
    async def update_inbound_email_settings(self, settings: InboundEmailSettings) -> InboundEmailSettings:
        """Set or clear the mail domain."""
```

### Worker behaviour (inside `oaf-triggers`, not called by other modules)

Every firing, poll and email is a **job** (ruling R6): it is enqueued through a definer keyed on its own
row, and the job runs with a `job` credential of the tenant that definer took from that row. Runs start
only through `M09.start_triggered_run(ctx, trigger_id, firing_key, input, limits, run_id, target,
source_node_id)` from a firing job (ADR 0014; ADR 0020 point 4) — **no worker ever passes a tenant id, and no worker borrows a user's
credential.**

**The firing sequences** (written once here; fixes I11, I12):

| Kind | No-credential step (`oaf-triggers`) | Definer (keyed on) | Job (`job` credential) |
|---|---|---|---|
| Webhook | `receiveWebhook`: `oaf.resolve_webhook_endpoint(hook_token)` → endpoint id, auth mode, header-key hash or signing-secret handle, live (enabled trigger, active tenant) — else 404; check the header-key hash, or the signature with `M03.verify_webhook_signature(secret_id, endpoint_id, …)` (R24), **before the body is parsed** | `oaf.enqueue_webhook_firing(endpoint_id, firing_key, payload)` (the endpoint row): counts `max_starts_per_minute` in `trigger_firings`, inserts the firing with a **pre-allocated run id**; answers `limited`, or the firing id, the run id and the firing's bound `job` credential from `oaf.mint_bound_job_credential('webhook_firing', firing_id)` (R31; fix round 3) | **in the request, by the handler itself** (R31): `M09.start_triggered_run(ctx, …, run_id)` creates the queued run (refuses at `max_running` → 429 at once); the handler records the outcome on the firing row and only then answers; in with-result mode it then waits with `M09.await_trigger_response(ctx, …)` |
| Schedule | the schedule loop | `oaf.enqueue_due_schedules()` (the schedule rows): missed-run policy, firing key = slot | `M09.start_triggered_run` |
| Watcher | the poll loop | `oaf.enqueue_watcher_polls()` (the watcher rows) | `M10.proxy_fetch` (and `M03.use_secret` for a connector) → per new item `M09.start_triggered_run`, firing key = item key, then `watcher_seen` |
| Email | the intake listener | `oaf.enqueue_email_intake(local_part)` (the address row; unknown address refused) | sender allowlist, `M18.store_file` for attachments, `M09.start_triggered_run` |
| Test button | `testTrigger` (session or API key) | `oaf.enqueue_trigger_run(trigger_id, test_key)` (the trigger row, caller's tenant only) | `M09.start_triggered_run` |

**Every triggered start runs under a credential bound to its firing** (amended 2026-11-17, oaf-api#420).
`oaf.enqueue_due_schedules()` and `oaf.enqueue_watcher_polls()` write their jobs through M1's
`oaf.enqueue_firing_job_row` (README A169), with the trigger, the slot (schedule) and the watcher
connection's secret handle taken from their own rows. `oaf.dequeue_job()` then hands the job a `job`
credential bound to it, and that is the only kind of `job` M1's `record_run_scope` and M9's
`start_triggered_run` accept. `oaf.firing_binding(uuid)` also returns the webhook firing's key. Email
and test-button firings are bound the same way, with the trigger id and the firing key; an unbound `job`
cannot start a run (M01 *Amendments (2026-11-17, oaf-api#420)*).

**The start names the trigger's node, and M9 checks it against the row** (amended 2026-11-19,
oaf-orchestrator#104). Every firing job passes the trigger row's pinned `target` and its
`source_node_id` (`None` for a trigger that names no node: an agent's, the diagnostic one, and a
workflow trigger made by `createTrigger`), read from the row the job's binding names. M9 does not take
them on trust: in the start's transaction it calls M11's own definer **`oaf.bound_trigger_target()`**
(README A174), which answers that row's `trigger_id`, pinned target and `source_node_id` from the
calling credential's binding alone, holding the row `FOR SHARE` to commit, and refuses a request that
differs (`auth.forbidden`). A workflow run starts at that node (M09 section 9 *Entry node*), so a
workflow with several trigger nodes runs the branch of the trigger that fired.

**A webhook's answer follows the run, never precedes it** (fix round 2, ruling R31; replaces fix round
1's "202 within 5 s, maybe refused later"). The handler starts the run itself, inside the request, with
the firing job's credential: `limited` by the per-minute count → **429** with `Retry-After`; refused by
`max_running` → **429** (`webhook.too_many_running`) at once; started → **202 with the run id** in
at-once mode, sent only after M9 has committed the queued run; in with-result mode it then waits up to
the timeout for the response, and answers it, or 202 with the run id (the run carries on).

**When M9 does not answer the start in time** (fix round 3, controller ruling on duplicates; fix round 4,
ruling on NI3-A). **Once the run is committed, the answer is always 202 with the run id; 503 is returned
when the start is known not to have committed — or, as the one residual, when even the outcome lookup
cannot be answered within the request's limit** (minor m3-1). The handler calls
**`oaf.firing_outcome(firing_id)`**, M11's definer keyed on the delivery's own firing row and executable by
M11's handler role (`oaf_worker` in `oaf-triggers`), which needs **no tenant credential**. In **one
transaction**, holding the firing row `FOR UPDATE`, it (1) revokes **every** credential bound to the firing
through M1's `oaf.revoke_firing_credentials(firing_id)` (fix round 5), which takes each credential row
`FOR UPDATE` — M1's scope-setting function takes the bound credential row `FOR SHARE` in the transaction
that commits the run (M9 never touches M1's table, minor m3-3), so the revocation waits for a start already
committing and every later start fails; (2) asks M9's own `m09_orchestrator.run_committed(run_id)` for the
row's pre-allocated run id; (3) records the outcome on the row: `started`, or `abandoned`. It returns only
`committed` / `not_committed` and the run id. Committed → **202** with the run id; not committed → the
start is known rolled back and, because no credential of the firing is live any more, **final**: the
firing can start again only through a reopen (below), which mints a new credential. The answer is then
**503** `webhook.unavailable` with `Retry-After`. If the lookup itself cannot be answered, the handler
answers 503 and the firing stays `pending` with its outcome readable on `listTriggerFirings`.

**A retry with the same delivery key** reaches `oaf.enqueue_webhook_firing` with a firing key that already
has a row (fix round 4; fix round 5, ruling on NI4-A). Holding that row `FOR UPDATE`, the definer decides
by its state: `started` → it returns the run id and the handler answers **202**, starting nothing;
`pending` with a **live** credential (not past `credential_expires_at`; a `pending` row's credential is
revoked only inside `oaf.firing_outcome`, which records `started` or `abandoned` in the same transaction —
the handler's answer-time revocation comes after it has recorded the outcome) → the
first request is still in flight, nothing is reopened or minted, and the handler answers **503**
`webhook.delivery_in_progress` with `Retry-After`. **Only an `abandoned` row, or a `pending` row whose
credential is dead (revoked or expired), is reopened**: the definer first runs `oaf.firing_outcome` on it,
which revokes every credential of the firing (waiting for any start still committing under the expired
one) and reads the outcome; `committed` → **202** without starting; `not_committed` → it **reopens the
same row in this transaction** (same pre-allocated run id, `reopened_txid` set) and mints a new bound
credential through `oaf.mint_bound_job_credential('webhook_firing', firing_id)`, which accepts a firing row
inserted **or reopened** in the current transaction. So **one firing never holds two live credentials**,
and a `not_committed` answer stays final for every credential revoked before it; the handler then starts
the run as for a new firing. So a keyed retry starts the run exactly once. **Without a
delivery key, a sender's own retries can create duplicate runs** — each keyless request is its own
firing — so senders are told (on the trigger's profile and in the API docs) to send a delivery key; with
one, a retry is the same firing and the same run. **No 202 is ever sent for a firing that can later be
refused.** Watcher polls of outside URLs go only through
`M10.proxy_fetch` (ruling R8). A worker that handles several
tenants' triggers holds each firing's state in one per-firing object dropped at its end (ADR 0014,
open bug class).

- **Webhook** (6.9): a unique URL per trigger plus a signing secret or header key; **no open webhooks**.
  The signature or key is checked before the body is parsed (sequence above). *Respond at once:* 202 with the run id
  once the run is queued (R31); the status URL stays M9 OQ 12. *Respond with result:* wait with `M09.await_trigger_response` up to the timeout, answer
  with the response — its status, its body, and its `headers` put through `TriggerResponse`'s allow-list
  **again here** (`content-type` and `cache-control`, lower-cased; any other name dropped and the reply
  still sent; amended 2026-11-19, glue#362, oaf-kernel#232), because M9's filter runs when the response
  is built and this is the hop that writes a header into a real reply: a `model_copy(update=…)` or a
  mutation of `headers` in place reaches M11 unvalidated. The handler sends no header of its own.
  On timeout **202 with the run id and a status URL, and the run carries on** —
  timing out a request never cancels a run. The delivery's idempotency header (when the caller sends
  one) is the firing key; otherwise each request is its own firing.
- **Schedule** (6.9): cron or plain interval, always with a time zone, correct across daylight-saving
  changes. **Missed runs:** if the platform was down at one or more scheduled times, the schedule runs
  **once** when it is back (never once per missed slot), or not at all when set to `skip`. The firing
  key is the slot time, so a restart never fires one slot twice.
- **Watcher** (6.9): checks on its interval, or uses push notifications where the service has them;
  **one run per new item**; the item key is recorded in `watcher_seen` only after the start is accepted
  (the item key is the firing key, so a crash between the two cannot start a second run). A restart
  never replays old items. A watcher whose source keeps failing goes to `failing`, then `stopped`, and
  raises an alert. **Phase 2 ships the credential-free sample watcher** (RSS / HTTP poll). Connector
  watchers (new email, new GitHub issue) are built-in only and use the connection's secret as M11's
  service identity (6.3 table); extension code never runs here (6.5).
- **Inbound email** (6.9, phase 4): `<random>@in.<install domain>`; mail is accepted only for known
  addresses, with the sender allowlist when set; each email starts a run with sender, subject, body and
  attachments (as M18 files). Off until the operator sets the mail domain, which is **always the
  operator's own** on every install, hosted included (D5, decided 2026-12-03, glue#47).
  **Reception** (P4S-29, was OQ 4): an SMTP listener in `oaf-triggers`, started under a compose profile
  that is **off by default**, so `docker compose up` stays edit-free; it accepts mail only for
  `<local part>@in.<mail domain>` with a known local part (else SMTP 550) and only from an allowed sender
  when the address has a list (550, `inbound_email.sender_not_allowed`); the local part is **20**
  lowercase base32 characters; a message over **25 MiB** is refused at `DATA` (552). The listener calls
  `oaf.enqueue_email_intake(local_part)` (keyed on the address row, as today) and hands the message to
  that job; the job, under its `job` credential, stores attachments with `M18.store_file` (owner kind `trigger`) and starts the run.
  Content is untrusted input. **The platform provides no mailbox** (D5, decided 2026-12-03,
  glue#47): the `<mail domain>` above is always the operator's own, hosted or self-hosted, and the
  operator arranges delivery to this listener for it. **This path takes no mailbox credential** —
  mail arrives at the listener, so there is nothing here to sign in to; the operator-supplied
  address, username, password and port in D5 are the configuration of their own mail service, not an
  input to this contract. There is no platform mail domain or MX record for this contract to turn
  on.
- **Connector watchers** (P4S-30, plan Gap G16): `gmail.new_message` and `github.new_issue` poll the
  service's HTTP API through `M10.proxy_fetch` with the connection's secret (R8), as the sample watcher
  does. `imap.new_message` is in the type and in the fake, but its real poller is **not built in phase
  4**: IMAP is not HTTP, R8 sends every watcher poll through M10's HTTP egress proxy, and no IMAP egress
  route exists. Until one is designed, creating it answers `watcher.kind_unavailable`. M10's `mail`
  broker route (amended 2026-11-20, OpenAgenticFramework#382, ruling P4S-42) does **not** change this
  answer: it is reachable only from a box holding a broker token on the run's own network, and a watcher
  poll has neither a box nor a broker token, so `FetchRouteKind` does not carry `mail`. A platform-side
  mail fetch is still owed.
- **Per-trigger limits** (6.9): `max_running` is checked by M9 at start, inside the webhook request (R31);
  `max_starts_per_minute` is counted here from `trigger_firings`. Over either limit a webhook gets **429**
  (with `Retry-After`) at once, never a 202 and never a growing queue; a schedule slot over the limit is recorded as `limited`; a watcher leaves the
  item unseen for its next poll.
- **Untrusted input** (6.5): webhook payloads, polled items and email content are outside text. M9 sets
  the run's `untrusted_input_seen` itself for every triggered start (M09 *Operation ledger*); M11 relies
  on no box to report it.
- **Fairness** between tenants (the per-tenant cap) is M9's, not M11's.

## 3. Public API

| Method | Path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|---|
| POST | `/v1/triggers` | `createTrigger` | `TriggerCreate` | 201 `{trigger, secret?}` (secret shown once) | `trigger.target_not_published`, `trigger.schedule_invalid`, `trigger.time_zone_invalid`, `trigger.limit_out_of_range`, `trigger.kind_not_available`, `auth.forbidden` | session, api_key, delegation |
| GET | `/v1/triggers` | `listTriggers` | `target_kind`, `target_id`, `kind`, `limit`, `cursor` | `Page[Trigger]` | `request.bad_cursor` | session, api_key, delegation |
| GET | `/v1/triggers/{trigger_id}` | `getTrigger` | — | `Trigger` | `trigger.not_found` | session, api_key, delegation |
| PATCH | `/v1/triggers/{trigger_id}` | `updateTrigger` | `TriggerUpdate` | `Trigger` | `trigger.not_found`, `trigger.schedule_invalid`, `trigger.time_zone_invalid`, `trigger.limit_out_of_range` | session, api_key, delegation |
| DELETE | `/v1/triggers/{trigger_id}` | `deleteTrigger` | — | 204 | `trigger.not_found` | session, api_key, delegation |
| POST | `/v1/triggers/{trigger_id}/enable` | `enableTrigger` | — | `Trigger` | `trigger.not_found`, `trigger.target_not_published` | session, api_key, delegation |
| POST | `/v1/triggers/{trigger_id}/disable` | `disableTrigger` | — | `Trigger` | `trigger.not_found` | session, api_key, delegation |
| POST | `/v1/triggers/{trigger_id}/rotate-secret` | `rotateTriggerSecret` | — | `{secret}` (once) | `trigger.not_found`, `trigger.no_secret` | session, api_key |
| POST | `/v1/triggers/{trigger_id}/test` | `testTrigger` | `{input}` | 202 `{run_id}` (through `oaf.enqueue_trigger_run` and a firing job) | `trigger.not_found`, `trigger.disabled` | session, api_key |
| GET | `/v1/triggers/{trigger_id}/firings` | `listTriggerFirings` | `limit`, `cursor` | `Page[Firing]` | `trigger.not_found` | session, api_key, delegation |
| POST | `/v1/hooks/{hook_token}` | `receiveWebhook` | any body; signature or key header | 202 `{run_id, status_url}` **only once the run is queued** (R31; `status_url` is `/v1/runs/<run_id>`, readable only with a credential of that tenant, P2-G20), or 200 with the run's response | `webhook.unauthenticated`, `webhook.not_found`, `webhook.rate_limited`, `webhook.too_many_running` (both 429 at once), `webhook.payload_too_large`, `webhook.unavailable` (503 with `Retry-After`; the same delivery key retries the same firing), `webhook.delivery_in_progress` (503 with `Retry-After`; fix round 5) | **none** — authenticated by the trigger's signature or header key, never by a platform credential |
| GET | `/v1/operator/inbound-email` | `getInboundEmailSettings` | — | `{mail_domain?}` | — | session (operator) |
| PUT | `/v1/operator/inbound-email` | `updateInboundEmailSettings` | `{mail_domain?}` | `{mail_domain?}` | `inbound_email.domain_invalid` | session (operator) |

**Served by `oaf-triggers`** (amended 2026-11-03, P2-G5): it owns the tables, and the webhook sequence
must run where the firing definers are called. M12's gateway routes `/v1/triggers…` and `/v1/hooks/…`
to it as ruling R11 routes M9's paths; `/v1/hooks/*` has its own per-address limit at the gateway
(M12 section 2 point 6, P2-G6). The operator inbound-email paths stay with the trigger administration.

`receiveWebhook` answers `webhook.not_found` (404) alike for an unknown token, a disabled trigger and
a suspended tenant, so the URL reveals nothing about the tenant. The **API / MCP trigger** ("run this
published agent or workflow with this input", 6.9) is M9's `startRun`, reached through M12; the
**workflow → workflow** trigger is an M9 child run.

**Actions** (amended 2026-11-17, oaf-api#426; the M03 shape). Checked with `M01.authorize` by
`oaf-triggers`; `oaf-api` registers them beside M9's, because M1 refuses an action its registry does
not know. The operator inbound-email paths use `M01.require_operator` and declare none;
`receiveWebhook` takes no platform credential and declares none.

| `ActionSpec.name` | Operations | `min_role` | `reads_only` | `shareable` | `run_scope` | `job_ok` |
|---|---|---|---|---|---|---|
| `trigger.read` | `getTrigger`, `listTriggers`, `listTriggerFirings` | `viewer` | true | false | `none` | false |
| `trigger.edit` | `createTrigger`, `updateTrigger`, `deleteTrigger`, `enableTrigger`, `disableTrigger`, `rotateTriggerSecret` | `builder` | false | false | `none` | false |
| `trigger.test` | `testTrigger` | `operator` | false | false | `none` | false |

The roles follow design 6.1's table: builders edit what starts a run, operators run published
versions. No action admits a `job`, so a webhook firing's bound credential, which `authorize` admits
only for `job_ok` actions on its own trigger, gets none of them; a firing's own steps go through M11's
and M1's definers. A trigger whose target is `diagnostic` also needs M9's `run.start_diagnostic` (admin)
on create, update, enable, test and secret rotation (P2-G2).

## 4. Events

### Emitted

Module events in `m11_triggers.outbox`, read through the ADR 0015 pattern (ruling R10); each carries `trigger_id`.

| Type | Payload |
|---|---|
| `trigger.trigger.created` / `.updated` / `.deleted` | `trigger_id`, `kind`, `target` |
| `trigger.trigger.enabled` / `.disabled` | `trigger_id`, `by` |
| `trigger.trigger.fired` | `trigger_id`, `firing_key`, `run_id` |
| `trigger.trigger.limited` | `trigger_id`, `firing_key`, `limit` (`max_running`, `max_starts_per_minute`) |
| `trigger.schedule.missed` | `trigger_id`, `slots_missed`, `policy`, `ran: bool` |
| `trigger.watcher.failing` | `trigger_id`, `error` (no secret) |
| `trigger.watcher.stopped` | `trigger_id`, `reason` (drives "a watcher stops", 6.13) |
| `trigger.secret.rotated` | `trigger_id` (no value) |

### Consumed

| Type | From | Effect |
|---|---|---|
| `tenancy.tenant.suspended` / `tenancy.tenant.deleted` | M2 | stop every enabled trigger of the tenant and set its `disabled_by_suspension` (6.2) |
| `tenancy.tenant.reactivated` | M2 | re-enable exactly the triggers with `disabled_by_suspension` set, and clear it; triggers a person had turned off stay off |
| `tenancy.tenant.restored` | M2 | clear `disabled_by_suspension` **without** re-enabling any trigger: restore switches nothing back on, because deletion destroyed the secrets the triggers use (M02 *The deletion transaction*); an owner re-enables each trigger |

**Credential (event-consumer rule):** these are applied as installation maintenance — M11's consumer loop
(no credential) calls `m11_triggers.on_tenant_lifecycle(event_id)`, an M11 definer keyed on M2's outbox
row that takes the tenant id from that row. It applies as M11's own maintenance login
`oaf_triggers_maintenance` (amended 2026-11-17, oaf-triggers#24), which the definer requires as its
session user, and reads M2's outbox as `oaf_worker`. The webhook definer also refuses a suspended or deleted
tenant's endpoint at once (404), before the consumer has run.

Stopping and republishing an agent or workflow reach M11 through `set_triggers_enabled_for`, called by
M6 and M8, not as events.

## 5. Errors

| Code | HTTP | en | es |
|---|---|---|---|
| `trigger.not_found` | 404 | Trigger not found. | No se encontró el disparador. |
| `trigger.target_not_published` | 409 | A trigger can only start a published version. | Un disparador solo puede iniciar una versión publicada. |
| `trigger.schedule_invalid` | 400 | The schedule is not valid. | La programación no es válida. |
| `trigger.time_zone_invalid` | 400 | The time zone is not recognised. | No se reconoce la zona horaria. |
| `trigger.limit_out_of_range` | 400 | The limit must be within the range this installation allows. | El límite debe estar dentro del rango que permite esta instalación. |
| `trigger.kind_not_available` | 409 | This kind of trigger is not available on this installation yet. | Este tipo de disparador aún no está disponible en esta instalación. |
| `trigger.disabled` | 409 | This trigger is turned off. | Este disparador está desactivado. |
| `trigger.no_secret` | 409 | This trigger has no secret to rotate. | Este disparador no tiene un secreto que rotar. |
| `webhook.unauthenticated` | 401 | The webhook signature or key is missing or wrong. | Falta la firma o la clave del webhook, o es incorrecta. |
| `webhook.not_found` | 404 | No webhook answers at this address. | Ningún webhook responde en esta dirección. |
| `webhook.rate_limited` | 429 | Too many calls to this webhook; try again shortly. | Demasiadas llamadas a este webhook; inténtalo de nuevo en un momento. |
| `webhook.too_many_running` | 429 | This webhook already has as many runs going as it allows. | Este webhook ya tiene tantas ejecuciones en curso como permite. |
| `webhook.payload_too_large` | 413 | The webhook body is too large. | El cuerpo del webhook es demasiado grande. |
| `webhook.unavailable` | 503 | The run was not started; send the delivery again shortly, with a delivery key so a retry is never run twice. | No se inició la ejecución; vuelve a enviar la entrega en un momento, con una clave de entrega para que un reintento nunca se ejecute dos veces. |
| `webhook.delivery_in_progress` | 503 | This delivery is still being handled; send it again shortly with the same delivery key. | Esta entrega aún se está procesando; vuelve a enviarla en un momento con la misma clave de entrega. |
| `watcher.connection_needs_attention` | 409 | The watcher's connection needs attention. | La conexión del observador necesita atención. |
| `watcher.source_unreachable` | 502 | The watcher could not reach its source. | El observador no pudo contactar su origen. |
| `inbound_email.domain_invalid` | 400 | The mail domain is not valid. | El dominio de correo no es válido. |
| `watcher.kind_unavailable` | 400 | That kind of watcher is not available on this installation yet. | Ese tipo de observador todavía no está disponible en esta instalación. |
| `inbound_email.sender_not_allowed` | — (mail refused) | This address does not accept mail from this sender. | Esta dirección no acepta correo de este remitente. |

Kernel codes also returned: `auth.unauthenticated`, `auth.forbidden`, `request.validation`,
`request.bad_id`, `request.bad_cursor`.

## 6. The fake

`FakeTriggers` in `oaf_kernel.fakes.m11`:

- Stores triggers in memory; returns a secret once and never again; `get`/`list` never include it.
- **A fake clock** (`fake.advance(to=datetime)`) drives schedules and watchers; schedules honour the
  time zone and the missed-run policy exactly as the real worker; `fake.downtime(start, end)` simulates
  the platform being down.
- `fake.webhook(hook_token, body, headers)` runs the webhook path against the configured M9 (fake or
  real) and returns the HTTP status and body it would send.
- `fake.feed(trigger_id, items)` sets what the sample watcher sees on its next poll.
- **Error injection:** `fake.fail_next(operation_name, code)` for any code in section 5;
  `fake.source_fails(trigger_id, n)` makes a watcher fail `n` polls in a row.

## 7. Contract tests

- `test_trigger_secret_shown_once_and_never_returned`
- `test_unsigned_or_wrong_key_webhook_refused_401`
- `test_unknown_disabled_and_suspended_webhooks_all_answer_404`
- `test_respond_at_once_returns_202_only_after_run_is_queued` (R31)
- `test_webhook_never_answers_202_for_a_firing_later_refused` (R31) — `max_running` refusal is 429 in the same request.
- `test_unknown_outcome_lookup_runs_after_revocation` (fix round 4) — `oaf.firing_outcome` answers with no tenant credential.
- `test_keyed_retry_after_503_starts_the_run_once` (fix round 4) — the abandoned row is reopened and gets a new bound credential.
- `test_keyed_retry_of_committed_firing_answers_202_without_starting` (fix round 4)
- `test_firing_outcome_returns_only_status_and_run_id` (fix round 4)
- `test_keyed_retry_while_first_request_pending_does_not_mark_running_firing_abandoned` (fix round 5, NI4-A) — a `pending` row with a live credential answers `webhook.delivery_in_progress`; nothing is reopened or minted, and the first request's run ends `started`.
- `test_reopen_only_abandoned_or_dead_credential_firing` (fix round 5, NI4-A) — `abandoned` and expired-credential rows are reopened; a live `pending` row is not.
- `test_reopen_revokes_every_other_firing_credential_first` (fix round 5, NI4-A) — after a reopen the firing has exactly one live credential, and a start under an earlier one fails.
- `test_not_committed_after_firing_outcome_is_final_for_revoked_credentials` (fix round 5, NI4-A) — a start held `FOR SHARE` under the old credential either commits before the answer (then `committed`) or never.
- `test_firing_id_is_random_uuid` (fix round 5)
- `test_webhook_unknown_outcome_looked_up_and_committed_run_answers_202` (fix round 3)
- `test_webhook_503_only_after_revocation_and_lookup_find_no_run` (fix round 3)
- `test_firing_job_credential_revoked_when_handler_answers` (fix round 3)
- `test_firing_credential_reaches_only_its_trigger` (fix round 3)
- `test_webhook_signature_checked_by_handle_through_m03` (R24) — M11 never holds the plaintext; M3's definer reads no M11 table.
- `test_respond_with_result_returns_the_response` (amended 2026-11-19, glue#362, oaf-kernel#232) — it also
  reads the reply's headers: M9's allow-listed `Content-Type` and `Cache-Control` reach the caller
  lower-cased, and a `Set-Cookie` M9 answered with, or one whose value carries CR or LF, never does, even
  when it reached M11 without going through `TriggerResponse`'s own validation. No other name here looks
  at the reply's headers, so the handler could drop every one of them and this suite would stay green.
- `test_respond_with_result_timeout_returns_202_and_run_continues`
- `test_webhook_over_per_minute_limit_gets_429`
- `test_webhook_over_running_limit_gets_429`
- `test_same_delivery_key_starts_one_run`
- `test_schedule_fires_at_local_time_across_dst_change`
- `test_schedule_after_downtime_runs_once`
- `test_schedule_after_downtime_skips_when_set`
- `test_schedule_slot_never_fires_twice_after_restart`
- `test_watcher_three_new_items_start_three_runs`
- `test_watcher_restart_never_replays_seen_items`
- `test_watcher_over_limit_leaves_item_for_next_poll`
- `test_failing_watcher_stops_and_raises_alert`
- `test_trigger_on_unpublished_target_refused`
- `test_stopping_target_disables_its_triggers`
- `test_suspended_tenant_triggers_stop`
- `test_start_never_takes_tenant_from_request`
- `test_worker_firing_state_never_crosses_tenants`
- `test_trigger_input_marked_untrusted` (M9 sets the flag on every triggered start)
- `test_bound_trigger_target_answers_the_source_node` (amended 2026-11-19, oaf-orchestrator#104): the
  row's `source_node_id`, null for a trigger with no node; still only for the calling credential's own
  live firing binding
- `test_firing_passes_the_bound_source_node_to_the_start` (amended 2026-11-19, oaf-orchestrator#104):
  each firing kind sends the row's node id; a workflow with a schedule node then a webhook node runs the
  webhook branch on a webhook firing, end to end
- `test_webhook_signature_checked_before_any_job_or_body_parse` (fix I12, OQ 2)
- `test_restore_reenables_no_trigger` (M02: restore switches nothing back on; reactivation does)
- `test_webhook_202_carries_the_preallocated_run_id` (fix I11; the run exists when the 202 is sent, R31)
- `test_webhook_per_minute_limit_counted_by_definer_without_credential` (fix I12)
- `test_due_schedules_found_across_tenants_by_definer_only` (fix I12)
- `test_test_button_starts_through_a_firing_job` (m10)
- `test_watcher_poll_goes_only_through_proxy_fetch` (R8, R18)
- `test_reactivation_reenables_only_triggers_disabled_by_suspension` (m10, fix I20)
- `test_republish_keeps_trigger_of_unchanged_node` (fix I18)
- `test_lifecycle_definer_takes_tenant_from_event_row` (event-consumer rule)
- `test_job_credential_admitted_only_on_listed_tables`
- `test_inbound_email_off_until_domain_set` (phase 4)
- `test_inbound_email_unknown_address_or_sender_refused` (phase 4)
- `test_inbound_email_attachments_become_files` (phase 4)
- Phase 4 additions (P4S-29, P4S-30): `test_inbound_email_over_25_mib_refused`,
  `test_inbound_email_local_part_is_20_base32_characters`, `test_connector_watcher_new_item_starts_one_run`
  (Gmail and GitHub), `test_imap_watcher_refused_until_egress_route_exists`
  (`watcher.kind_unavailable`); `test_republish_keeps_trigger_of_unchanged_node` now runs against
  `FakeWorkflows`.

## 8. Phase

| Phase | Delivers |
|---|---|
| 2 | Fake first. Webhooks (signature or header key, both response modes, 202 on timeout); schedules (cron and plain, time zone, DST, missed runs once or skipped); per-trigger limits; **the credential-free sample watcher** (RSS / HTTP poll) with "already seen"; trigger administration API; suspension handling |
| 3 | Agent triggers: the profile's webhook, test button and schedules; `set_triggers_enabled_for` called by M6 on stop and publish |
| 4 | Workflow triggers (M8); inbound email (per-workflow address, allowlist, attachments as files, operator mail domain); connector watchers (new email, new GitHub issue) using connection secrets |
| 5 | Delegation credentials on trigger administration for installed templates |

## Handed to

- **"Publishing a workflow with more than one respond node on the same path is refused"**: M8.
- **What a waiting webhook caller gets** (agent final output; first respond node, else last node), and
  **which headers it may carry** (`TriggerResponse`'s allow-list): M9's `await_trigger_response`. M11 only
  waits and answers, adding no header of its own and re-applying that allow-list as it writes the reply.
- **The per-tenant fairness cap**: M9.
- **API / MCP triggers**: M9 (`startRun`) through M12; **workflow → workflow**: M9 child runs.
- **The trigger list on an agent's profile and its test button UI**: M6's screens, on this API.

## Open questions

4. ~~**Inbound email reception**~~ **Ruled 2026-11-18 (P4S-29, phase 4 plan Gap G11):** an SMTP listener
   in `oaf-triggers` under a compose profile that is off by default (section 2 *Inbound email*).
   Attachments are stored by the intake job under its `job` credential (ruling R6; README C5 already lists
   `email_addresses` for it). A hosted operator who prefers a provider's inbound webhook needs an adapter
   later. The mail domain is the operator's own: **the platform provides no mailbox** (D5, decided
   2026-12-03, glue#47).
5. ~~**Status URL for an unauthenticated webhook caller**~~ **Resolved 2026-11-03 (P2-G20):** the 202
   body is `{run_id, status_url: "/v1/runs/<run_id>"}`; reading it needs a credential of that tenant (an
   API key); there is no unauthenticated status. Shared with M9 OQ 12.

**Resolved in the cross-check (2026-10-29):** no-credential paths (was OQ 1) — ruling R6, jobs enqueued
through definers keyed on their own rows; where webhook signing secrets live (was OQ 2, first half) —
stored encrypted by M3, as ruling R4 does for outbound ones; watchers polling from the platform (was
OQ 3) — ruling R8, `M10.proxy_fetch`; non-run event transport (was OQ 6) — ruling R10.

**Resolved in fix round 1 (2026-10-29):** checking a webhook signature before the job exists (was OQ 2)
— `oaf.resolve_webhook_endpoint` plus, since fix round 2, `M03.verify_webhook_signature` by the secret's
handle (ruling R24); the firing sequences, the pre-allocated run id and who calls which definer (fixes I11, I12); due
schedules (`oaf.enqueue_due_schedules()`); the test button through a firing job; `trigger_nodes` read
inside `set_triggers_enabled_for`; `tenancy.tenant.restored` and `disabled_by_suspension`.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A14 (`oaf.enqueue_trigger_run(uuid, text)`), A16 (`oaf.enqueue_watcher_polls()`), A17
  (`oaf.enqueue_email_intake(text)`), A79–A81 (`oaf.resolve_webhook_endpoint(text)`,
  `oaf.enqueue_webhook_firing(uuid, text, jsonb)`, `oaf.enqueue_due_schedules()`), A89
  (`m11_triggers.on_tenant_lifecycle(uuid)`), A95 and A97 (`oaf.mint_bound_job_credential`,
  `oaf.firing_binding(uuid)`; fix round 3), A100 (`oaf.firing_outcome(uuid)`, fix round 4), A105 (`oaf.revoke_firing_credentials(uuid)`, M1's, fix round 5), A174 (`oaf.bound_trigger_target()`, oaf-kernel#216; its `source_node_id`, 2026-11-19, oaf-orchestrator#104); the migration note on M11-owned `oaf` definers (A).
- **B:** B3 (inbound webhook signing secrets).
- **C:** C5 (tables admitting `job`), C6 (work with no user, R6), C52 (the webhook check by handle, R24), C55 (a webhook's 202 follows the queued run, R31), C67 (the firing's bound job credential), C70 (503 only when the start is known not committed), C71 (the outcome definer and the keyed retry; fix round 5: reopen only `abandoned` or dead-credential rows), C22 (the inbound mail domain under
  `/v1/operator/…`), C15 and C42 (watcher polls through the
  egress proxy, R8, R18), C20 (webhook secrets stored by M3, R4), C48 (the event-consumer rule), C51
  (the signature check before any job, through `M03.verify_webhook_signature` since fix round 2); phase 4
  start (glue#81): C99 (inbound email reception and connector watchers).

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. Section 2: `TriggerTarget.kind` gains `diagnostic`, admin only (P2-G2).
2. Header and section 3: `oaf-triggers` serves `/v1/triggers…` and `/v1/hooks/…`, routed by the gateway
   like R11 (P2-G5); `/v1/hooks/*` is limited per client address at 1,200/min, not 60/min (P2-G6, M12).
3. Section 3 and OQ 5: the webhook 202 body is `{run_id, status_url}` (P2-G20).
4. Phase 2 values (P2-G12; also the `triggers` table and section 3's limits): per-trigger `max_running` default **10**, range **1–1,000**;
   `max_starts_per_minute` default **60**, range **1–6,000** (outside either, `trigger.limit_out_of_range`);
   webhook body at most **1 MiB** (`webhook.payload_too_large`); with-result timeout default **30 s**,
   maximum **120 s**; watcher interval at least **60 s**; a watcher is `failing` after **3** failed polls in a
   row and `stopped` after **10**.
5. Audit from `oaf-triggers` is written over the internal listener after commit, keyed and retried
   (M13 OQ 1, P2-G10).

## Amendments (2026-11-16, oaf-api#27)

1. A97's binding definer lives in the `oaf` schema (see M01 *Amendments (2026-11-16, oaf-api#27)*);
   owner and execute list unchanged.

## Amendments (2026-11-17, oaf-api#426)

1. Section 3 gains the **Actions** table: `trigger.read` (viewer, reads only), `trigger.edit`
   (builder), `trigger.test` (operator), none shareable, none `job_ok`. Before this, M11 listed no
   actions, M1 registered none, and every trigger call was refused. No error code is added, so section 5
   is unchanged.

## Amendments (2026-11-17, oaf-triggers#24)

1. **oaf-triggers gets its own two logins** (coordinator ruling on oaf-triggers#24; M01 section 1
   *Database roles*). `oaf_triggers_maintenance` applies the tenancy lifecycle events: `EXECUTE` on
   `m11_triggers.on_tenant_lifecycle(uuid)`, which now refuses every other session user, and `SELECT,
   UPDATE` on `m11_triggers.lifecycle_cursor`. Before this the consumer applied as `oaf_maint`, whose
   password is stored nowhere (ADR 0010 point 7a), so on a real install it never ran.
   `oaf_triggers_worker` runs the schedule loop: `oaf.enqueue_due_schedules()`,
   `oaf.dequeue_firing_job(text)` and `oaf.finish_firing_job(uuid, boolean)` (both now refuse every
   other session user), and, under a firing job's credential, `SELECT` on `triggers` and
   `trigger_firings`, `UPDATE (outcome, limit_hit, payload, updated_at)` on `trigger_firings` and
   `INSERT` on the outbox. `oaf_worker`, which four services share, no longer takes or finishes a
   firing job and no longer runs A81; it keeps the webhook handler's steps.
2. A deletion turns the tenant's triggers off at once (section 4 *Consumed*); the grace-end purge
   removes their rows (`m11_triggers.purge_tenant_rows`, unchanged).

## Amendments (2026-11-19, glue#362, oaf-kernel#232)

1. **A with-result reply carries M9's allow-listed headers** (section 2 *Webhook*). `TriggerResponse`
   gained `headers` (M09 section 2 *Field lists*), so the respond node's `Content-Type` and
   `Cache-Control` reach the caller, lower-cased. M11 chooses none of them and adds none of its own.
2. **The handler applies the allow-list again** (section 2 *Webhook*). M9's filter runs when the response
   is built, and neither `model_copy(update=…)` nor a mutation of `headers` in place goes back through
   validation, so the allow-list is applied once more where the answer becomes a reply. A name outside it
   is dropped and the reply is still sent; a value that is not an HTTP field value is dropped with its
   name, so a header value carrying CR or LF cannot write a dropped header back into the response.
3. **Section 7** does not gain a name: `test_respond_with_result_returns_the_response` now also reads the
   reply's headers, including a `Set-Cookie` M9 answered with. Nothing in the suite looked at them before,
   so the handler could have dropped every header and the suite would have stayed green.

## Amendments (2026-11-19, oaf-orchestrator#104)

1. **`oaf.bound_trigger_target()` answers `source_node_id`** (README A174, which also records the definer
   oaf-kernel#216 added without a row). The column is added beside the pin; the function keeps its
   owner, its single grant to `oaf_app`, its binding-only key and its `FOR SHARE`. Changing a function's
   result columns needs a drop and a create, so the migration that adds it re-creates the function in
   the same transaction, with the same grant.
2. **Every firing job sends the row's node id** with its target (section 2 *Worker behaviour*); M9
   compares both with the definer's answer and starts the run at that node (M09 *Amendments
   (2026-11-19, oaf-orchestrator#104)*).
3. **Section 7** gains `test_bound_trigger_target_answers_the_source_node` and
   `test_firing_passes_the_bound_source_node_to_the_start`.

## Amendments (2026-11-27, OpenAgenticFramework#562)

`set_triggers_enabled_for(enabled=True)` serves the caller's publish. For a workflow target it sends
`operation_id="publishWorkflow"` on its M1 check and on `M08.current_published` and
`M08.trigger_nodes`, so the assistant's `run (on-behalf-of)` is decided as the publish it is (M08
*Amendments (2026-11-27, OpenAgenticFramework#562)*). For an agent target it sends
`operation_id="publishAgent"` on its M1 check only; `M06.current_published` still refuses that
run, which is tracked separately. A stop sends none. The live-version check under the lifecycle
lock is unchanged.

## Amendments (2026-11-28, OpenAgenticFramework#612, #614)

Two defects share one fetch. A workflow's **test run** fed an RSS-triggered workflow an empty `{}`
item, so nothing was read from the feed (#612); and a **published** workflow had no way to be run by
hand from its page (#614). Both need "what would this trigger hand the run right now", fetched once,
without a firing, a run or a seen mark.

1. **`sample_watcher`** (internal, `Triggers`):

   ```python
   async def sample_watcher(self, ctx: TenantContext, spec: WatcherSpec) -> TriggerSample:
       """One fetch of a watcher's source, exactly as a poll fetches and parses it (the same
       OutboundRequest through `M10.proxy_fetch`, the same parser and caps, route kind `watcher`),
       answering the newest item. No firing, no run, no `watcher_seen` write, no watcher row: `spec`
       is a draft's `trigger.watcher` node settings or a trigger row's."""
       # Kinds: session, api_key, run (on-behalf-of, serving `startWorkflowTestRun` only).
       # Callers: oaf-api (M08's test run), and this module's own `fire_test` (point 2).
   ```

   `TriggerSample(item: dict, item_key: str, title: str | None, fetched_at, source: Literal["rss",
   "http_poll"])`. `item` is exactly the input a poll would give that item's run (an RSS item's
   `{guid, link, title, published, summary}`, each field capped as the poller caps it); `title` is
   the item's `title` when it has one, for the reader. **The newest item** is the one with the latest
   `published` when every item carries a parseable one, else the first in the document. Connector
   watchers (`gmail.new_message`, `imap.new_message`, `github.new_issue`) answer
   `trigger.sample_unavailable` (422): fetching one under a person's credential would use the
   connection's secret outside a firing job, which 6.3's table does not allow; a person or the
   assistant gives a sample instead.

   Errors, both before anything is started: **`trigger.sample_failed`** (502, details `{reason}`:
   M10's `egress.unreachable`, which covers a host the egress allowlist refuses and one that does not
   answer, alike (M10 gives no oracle); `http_<status>` for a non-2xx answer; `source_unreadable` for
   a body the parser refuses; `timeout`), and **`trigger.sample_empty`** (422: the source answered
   with no item that has an identity).

2. **`testTrigger` takes an optional `input`: "Run now"** (`fire_test(ctx, trigger_id, input: dict |
   None)`). With `input` given nothing changes. With it omitted:

   | Trigger kind | The firing's input |
   |---|---|
   | `watcher`, source `rss` or `http_poll` | `sample_watcher` of the row's spec, then one firing with that item as input; the item is **not** recorded in `watcher_seen` (a run by hand is outside the poll: the poller still starts its own run for an item it has not seen) |
   | `schedule` | the payload the schedule loop gives a slot, `{slot}`, for the current minute in the schedule's time zone |
   | `webhook`, `email`, connector `watcher` | refused, `trigger.input_required` (422): the caller sends the payload (the UI prefills the last received one, point 4) |

   A failed fetch is `trigger.sample_failed` / `trigger.sample_empty` and creates no firing. The firing
   key stays `test:<uuid>`, so it is never de-duplicated against a real delivery, slot or item key.
   The run is an ordinary run of the trigger's pinned published version (`test = false`), as every
   test-button firing already is. `trigger.test` keeps `min_role` `operator` (design 6.1: operators run
   published versions).

3. **Who pressed it.** `trigger_firings` gains `requested_by` (a user id; set only by `fire_test`, from
   the caller's actor, or the API key's owner; null on every other firing). `oaf.bound_trigger_target()`
   (README A174) answers it as a sixth column, `requested_by`, non-null only for a live `test_firing`
   binding. M9 records it as the run's `started_by` (M09 *Amendments (2026-11-28,
   OpenAgenticFramework#614)*), so Runs reads "Started by hand by <person>". It is never taken from the
   request.

4. **The UI's "Run now"** (M16, oaf-ui) on a published workflow's page, for the trigger node the run
   starts at (M09 section 9 *Entry node*): a `trigger.manual` or `trigger.api` entry opens a form from
   the node's `input_schema` and calls M09's `startRun` (the published version, `test = false`); a
   `schedule` or rss/http_poll `watcher` entry calls `testTrigger` on that node's trigger with no input;
   a `webhook` entry opens a payload editor prefilled with the input of the trigger's latest run
   (`listRuns?trigger_id=` then `getRun`, when its data was kept), editable, then calls `testTrigger`
   with it. An **`email` or connector `watcher`** entry (`gmail.new_message`, `imap.new_message`,
   `github.new_issue`) gets no sample path: "Run now" is shown **disabled** with the reason "This
   trigger starts only when a message or event arrives", and `testTrigger` without an input still
   answers `trigger.input_required` for any client that calls it. Each opens the run it started. The
   button is shown only when the caller holds the action
   the call needs (`trigger.test`, or M09's start action for a manual entry), and never on a draft (a
   draft keeps *Test*) or a stopped workflow (its triggers are off: `trigger.disabled`).

5. **Errors** (section 5) gain:

   | Code | HTTP | English | Spanish |
   |---|---|---|---|
   | `trigger.sample_failed` | 502 | Could not fetch a sample from the trigger. | No se pudo obtener una muestra del disparador. |
   | `trigger.sample_empty` | 422 | The trigger's source has no item to use as a sample. | La fuente del disparador no tiene ningún elemento para usar como muestra. |
   | `trigger.sample_unavailable` | 422 | This trigger cannot fetch a sample; give one instead. | Este disparador no puede obtener una muestra; proporciona una. |
   | `trigger.input_required` | 422 | This trigger needs an input to run now. | Este disparador necesita una entrada para ejecutarse ahora. |

6. **The fake** (section 6): `sample_watcher` answers the newest of what `fake.feed(trigger_id, items)`
   (or a new `fake.feed_url(url, items | error)`, for a spec with no trigger row) holds, or the
   configured failure; `fire_test` with no input follows the table above.

7. **Section 7** gains `test_sample_watcher_answers_the_newest_item_and_marks_nothing_seen`,
   `test_sample_watcher_fails_with_the_fetch_reason` (an allowlist refusal and an HTTP error),
   `test_sample_watcher_refuses_a_connector_watcher`, `test_fire_test_without_input_fetches_the_feed_once`,
   `test_fire_test_without_input_on_a_webhook_is_input_required`,
   `test_fire_test_records_who_pressed_it_and_the_binding_answers_it`, and
   `test_bound_trigger_target_answers_no_requester_for_a_real_firing`.

**Order.** oaf-kernel (the `TriggerSample` model, `sample_watcher` on the protocol, the four codes,
`requested_by` on the A174 row's return type) → oaf-runner (M10: `proxy_fetch` admits `run`
on-behalf-of for route kind `watcher`, M10 *Amendments (2026-11-28, OpenAgenticFramework#612)*;
without it the assistant's sample fetch is refused) → oaf-triggers (the fetch, `fire_test`, the column
and the definer) → oaf-orchestrator (`started_by`) → oaf-api (M08's test run, point 1 of its
amendment) → oaf-box and the prompt (M15) → oaf-ui (the test panel's sample line, "Run now").
*Corrected 2026-11-28 (M10 Erratum, oaf-kernel#300):* a person's sample fetch (`session` /
`api_key`) **does** need the M10 change, which admits those kinds as well as `run` on route kind
`watcher`; no sample fetch works before oaf-runner lands.

## Amendments (2026-11-28, OpenAgenticFramework#657)

M08's `startWorkflowTriggers` and `stopWorkflowTriggers` (M08 *Amendments (2026-11-28,
OpenAgenticFramework#657)*) reach this module through `set_triggers_enabled_for`.

1. **`SetTriggersEnabledForRequest.operation_id: str | None`**, one of `publishAgent`,
   `publishWorkflow`, `startWorkflowTriggers`, `stopWorkflowTriggers`; any other value is
   `auth.forbidden`; one whose direction is not `enabled`'s, or whose kind of target is not the call's, is
   `request.validation`. Absent, the call is decided exactly as before, and it is **left out of the
   wire body when absent** (an earlier listener forbids the key).
2. **With one of the two trigger operations** the M1 check (`workflow.publish`), `M08.current_published`
   and, on a start, `M08.trigger_nodes` all name that operation, so the assistant's run is admitted to
   the change its approval named and to nothing else. Its approval is M08's to consume first; the run
   cannot reach this listener (callers: `api` only).
3. **The target must be the live version, in both directions**, read under the workflow's lifecycle lock in the
   transaction that writes. The lock is the one already shared across the two services: the Postgres
   transaction advisory lock keyed `oaf.workflow_lifecycle:<tenant>:<workflow>`, which M08's publish, stop,
   roll back and delete hold until their commit and M11's follow holds from before this read until its
   own (one database; `WORKFLOW_LIFECYCLE_KEY` is the same expression in both). So a publish either
   committed before this read, and is seen, or waits until the trigger rows are written. **M08's
   `current_published` and `trigger_nodes` never take that lock, nor any row lock**: they are plain reads of
   the committed row, so calling them while holding it cannot deadlock (as a publish's follow has done
   since oaf-triggers#5). M08 calls M11 only after its own commit, holding no lifecycle lock, for the
   same reason. A read that does not answer ends at the internal client's 30 seconds and is refused as
   below, and the transaction, with its lock, ends with it. Another version live, a workflow not published, or a read M11 cannot make
   (M08 refusing it, failing or not answering) is `trigger.target_not_published`. Nothing changes in any of them. This is stricter than a stop **of the workflow**
   (no `operation_id`), whose rule is unchanged: that one applies unless a newer version is proven
   live, because leaving a stopped workflow's triggers on is the worse failure. Here the worse failure
   is turning off triggers nobody asked about.
4. A start otherwise follows a publish's follow (create, keep, drop by node id; every trigger on except
   one off for a suspension), **but a start that cannot set every trigger up is refused and changes
   nothing**. A publish's follow turns every trigger off then, because the previous version's triggers
   must not fire for a version no longer live; on a start the same version is live before and after,
   and nobody asked to turn off what is running. A stop turns every trigger of the workflow off. Events
   and audit entries as today.
5. **The fake:** `set_triggers_enabled_for(..., operation_id=)`, the live version read from the bound
   `FakeWorkflows.live_version` with nothing awaited before the write; with none bound it refuses.
   **Section 7** (own tests): `test_a_trigger_operation_changes_only_the_live_version`, `test_a_refused_start_changes_nothing`,
   `test_a_set_operation_must_match_the_call`, `test_an_absent_operation_is_left_off_the_wire`.
