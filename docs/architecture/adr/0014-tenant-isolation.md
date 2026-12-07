# ADR 0014: Tenant isolation

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)), consolidating:
> ADR 0006 A1, A2, A3, A6; ADR 0010 point 7a; ADR 0020 points 2, 3 and 4; the contracts' amendments
> ([`../contracts/README.md`](../contracts/README.md)) list A (the definer allowlist) and C1–C5, C8,
> C27, C28, C43, C44, C47, C50, C52, C53, C56, C60–C62, C67, C68, C72; and the naming corrections of
> rules.md Gap 13 (the authentication service is **M1**, not M2). The measured text below is unchanged;
> where a line is superseded it is edited in place and marked, and the rest is in
> [*Amendments (2026-10-29)*](#amendments-2026-10-29) at the end. **Amended 2026-11-01:** installation-scope
> vault writes ([*Amendment (2026-11-01)*](#amendment-2026-11-01-installation-scope-vault-writes)), and
> where the API's tenant comes from ([*Amendment (2026-11-01): the API reads the tenant from the credential
> value*](#amendment-2026-11-01-the-api-reads-the-tenant-from-the-credential-value)).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31).** What that acceptance covers,
plainly:

- **Measured (phase 0, revised in fix rounds 1 and 2):** the database layer **for the round-0 set** —
  the credential kinds `session`, `api_key`, `run`, `delegation`, the definers `current_tenant`,
  `mint_session`, `mint_api_key`, `enqueue_job`, `dequeue_job`, `mint_delegation`, `buyer_health`, the
  roles of Decision 1 and `oaf_fleet`, and the guard over them.
- **Amended on 2026-10-29 but not measured — design until phase 1:** everything in *Amendments
  (2026-10-29)* — the `job`, `approval_link` and `file_link` kinds and the pinned policies admitting
  them; the list A definers (107 plus 14 purge definers); the new owner roles, most of them `BYPASSRLS`
  (item 3); `oaf_maint`.
- **Phase 1 gate:** the manifest guard and the isolation suite run against the **full amended definer
  and role set**, each `BYPASSRLS` definer with a negative control (a tenant argument or row it must
  refuse); M2's first task measures the `oaf_tenancy` and support-grant paths (item 5).
- **API layer:** first shown by phase 1's exit check ("a test suite proves neither can read the other's
  rows … or secrets through the API"). **Storage layer:** first shown in **phase 2**, when M18 builds the
  object store, links and per-file encryption (design 8.1: M18 is phase 2), by M18's contract suite with
  its cross-tenant refusals (ADR 0006 rule 12), and by design 9's phase 2 exit check, which carries file
  isolation since 2026-10-29 (Ruling (2026-10-29) T10). **Runner layer:** phase 2's exit check (a
  box cannot reach the database or another tenant's box).

**The section 12 clause is not yet shown met: storage, API and runner are design only, and one bug
class is open.**

Against the clause, plainly:

- **Database: met for every bug class measured here.** The database derives the tenant from the
  presented credential. So a resolver that picks the **wrong tenant for the presented credential**
  yields zero rows. Credentials, run tokens and jobs are minted and enqueued only through definer
  functions that take the tenant from database state, never from an argument. The same holds for a
  missing tenant filter, a pooled connection, a mid-transaction error, a forged setting and a swapped
  worker context.
- **Open: multi-tenant in-process state.** This means picking the wrong **valid credential** together
  with its matching tenant, in any process that holds more than one tenant's credentials or data at
  once. That includes the authentication service, which handles many users' logins: a substituted user
  id there **crosses the wall**. The database cannot tell which live request, job or login a valid
  credential or identity belongs to. Each place it can happen has an owner (see *The open bug class*).
- **Storage, API and runner are design here, not measurement.**

Evidence: the `tenant-isolation` spike, in the maintainers' private notes, not published.

## Question

Design section 6.2 makes the tenant the hard data wall. Section 12 leaves the mechanism to phase 0.

This ADR decides how the **database** enforces the wall, using measurements. Two candidates:

- Postgres row-level security (RLS) keyed per request;
- one schema per tenant.

It also states how storage, the API, the runner and cross-tenant workers enforce the wall, so that no
single bug crosses it.

## Must satisfy (verbatim)

> No single bug crosses the wall: database, storage, API and runner each enforce it

From design section 12, "Tenant isolation mechanism". The phase 0 plan's measurable form:

> With the API layer's tenant filter **deliberately removed**, a query from tenant A returns zero rows
> of tenant B (the database layer holds on its own); a pooled connection never carries the previous
> request's tenant

## Options considered

1. **RLS keyed on a plain per-transaction setting** (round 0). The policy is
   `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`. It holds against a missing
   filter. But the setting is whatever the application says, and any role can call
   `set_config('app.tenant_id', ...)`. So a bug in the credential→tenant resolver crosses the API and
   the database together.
   - Measured as the negative control `nc-plain-setting`: A's credential plus a forged `app.tenant_id=B`
     read B's rows.
2. **RLS with a database-derived tenant** (fix round 1, chosen). The API sets two values per
   transaction: `app.credential_hash` (the sha256 of the bearer credential the caller presented) and
   `app.tenant_id` (the tenant the API resolved). The policy reads `(SELECT oaf.current_tenant())`.
   - `oaf.current_tenant()` is a `STABLE SECURITY DEFINER` plpgsql function. It returns a tenant only
     when the hash names a live, unrevoked, unexpired credential row **for that same tenant**, and NULL
     otherwise.
   - Credential rows live in `oaf.credentials`, which the application role can neither read nor write.
   - The two resolutions are independent and must agree. A bug in either one alone gives NULL, which
     means zero rows.
3. **Schema per tenant.** Measured in round 0:
   - one shared role choosing the tenant by `search_path`: leaks;
   - a role per tenant with default `INHERIT` membership: leaks when `SET ROLE` is forgotten;
   - `WITH INHERIT FALSE`: holds, at the cost of a role and a full schema copy per tenant.

A database per tenant was not considered: for hundreds of app-created buyer tenants (6.2) it is ruled
out before any measurement.

## Measurements

These ran on Postgres 16.15 in Docker on a 16-core test machine, 28 and 29 Oct 2026. The quoted output is from the
fix-round-2 run. The runner was Python 3.12,
SQLAlchemy 2.0.36 async and psycopg 3.2.3.

Fixture:
- 100 tenants × 10,000 `items` rows; t001–t010 are buyers of publisher t000;
- 2,000 of buyer B's rows belong to installation I1;
- a partitioned `events` table;
- 300 queued jobs;
- installations I1 (A in B) and I2 (t020 in B);
- a user who is a member of A only.

Full output: that spike's `results-run-all.txt`, in the maintainers' private notes, not published.

That machine was running other spikes throughout: load average about 10 on 16 cores in fix round 1, and
about 6 in fix round 2. So absolute timings are inflated, and only comparisons interleaved inside one
run count.

### Negative controls first: 14 of 14 fired

`run-all.sh` requires each broken setup to print `OVERALL: FAIL` with its named check `[FAIL]`:

```
NEGATIVE-CONTROL-FIRED setup=nc-rls-disabled (isolation.select_unscoped)
NEGATIVE-CONTROL-FIRED setup=nc-app-is-owner (isolation.select_unscoped)
NEGATIVE-CONTROL-FIRED setup=nc-app-bypassrls (isolation.select_unscoped)
NEGATIVE-CONTROL-FIRED setup=nc-fail-open-policy (fail_closed.fresh_connection)
NEGATIVE-CONTROL-FIRED setup=nc-session-set (pool.no_carry_over)
NEGATIVE-CONTROL-FIRED setup=nc-plain-setting (derived.forged_tenant_setting)
NEGATIVE-CONTROL-FIRED setup=nc-view-bypass-owner (isolation.view)
NEGATIVE-CONTROL-FIRED setup=nc-no-force (coverage.guard)
NEGATIVE-CONTROL-FIRED setup=nc-no-force-definer-view (isolation.view)
NEGATIVE-CONTROL-FIRED setup=nc-extra-policy-true (coverage.guard)
NEGATIVE-CONTROL-FIRED setup=nc-partition-no-rls (isolation.partition_direct)
NEGATIVE-CONTROL-FIRED setup=nc-worker-app-can-dequeue (worker.app_cannot_dequeue)
NEGATIVE-CONTROL-FIRED setup=nc-mint-trusts-argument (mint.api_key_tenant_from_db)
NEGATIVE-CONTROL-FIRED setup=nc-rewritten-current-tenant (coverage.guard)
SPIKE-FINISHED controls_ok=1 rls_rc=0 schema_rc=1
```

Fix round 3 added a fifteenth control, `nc-definer-overload`. It was run on its own, beside `correct`,
`nc-rewritten-current-tenant` and `nc-mint-trusts-argument`, with the signature-keyed guard. Output
is in that spike's `results-fix3-guard.txt` (in the maintainers' private notes, not published):

```
RESULT setup=correct candidate=rls checks=38 failed=0 []
[FAIL] mint.no_trusting_overload: two-argument mint_api_key(hash, B) under A's scope -> ok, key tenant=B (expect none)
[FAIL] coverage.guard: problems=['definer function oaf.mint_api_key(text,uuid) executable by oaf_app (not allowlisted)', 'definer function oaf.mint_api_key(text,uuid): not in the reviewed migration text']
RESULT setup=nc-definer-overload candidate=rls checks=38 failed=2 ['mint.no_trusting_overload', 'coverage.guard']
```

In the correct setup the same two-argument call is refused with `42883` (no such function).

**Which rule each control proves.** This corrects round 0, which attributed the view result to FORCE
using a control that changed two things at once.

| control | what it changes | what fails | what it proves |
|---|---|---|---|
| `nc-plain-setting` | policy reads the plain setting, not the derived tenant | `derived.forged_tenant_setting`, `derived.wrong_credential`, `derived.revoked_or_expired`, all three `delegation.*`, `worker.swapped_context` | **deriving the tenant is load-bearing** against resolver bugs |
| `nc-view-bypass-owner` | FORCE **kept**; view owned by a `BYPASSRLS` role, no `security_invoker` | `isolation.view` (990,000 foreign rows) | **`security_invoker` is load-bearing whenever a view's owner is exempt from RLS** (`BYPASSRLS`, superuser, or the table owner without FORCE). FORCE does not help here. |
| `nc-no-force` | FORCE dropped **alone**; app not the owner; views `security_invoker` | only `roles.attributes`, `coverage.guard`; **no isolation check** | FORCE is **not** load-bearing for the app's own queries. It protects code that runs **as the owner**. |
| `nc-no-force-definer-view` | FORCE dropped **and** an owner-owned view without `security_invoker` | `isolation.view` | the owner-run path FORCE protects: a definer object owned by the table owner |
| `nc-extra-policy-true` | a second permissive policy `USING (true)` | 21 checks, including every isolation check | permissive policies OR together; the guard must check the **set** of policies |
| `nc-partition-no-rls` | `events_p1` without RLS, and the app granted it directly | `isolation.partition_direct` | a partition queried directly uses its **own** RLS, not its parent's |
| `nc-worker-app-can-dequeue` | API role may call `oaf.dequeue_job()` | `worker.app_cannot_dequeue` | the dequeue grant is load-bearing: it mints run credentials for any tenant |
| `nc-mint-trusts-argument` | `mint_api_key` and `enqueue_job` take the tenant as an argument | `mint.api_key_tenant_from_db` (a key minted for B read 10,000 B rows), `enqueue.tenant_from_db` (a job queued for B), `coverage.guard` | **minting and enqueue must take the tenant from database state**: an argument moves the resolver bug there, and every later layer agrees |
| `nc-rewritten-current-tenant` | an out-of-band `CREATE OR REPLACE` makes `current_tenant()` trust the setting | `derived.forged_tenant_setting` (tenants row of B visible), `coverage.guard` (body differs) | the guard's source pin catches a rewrite. The `items` checks alone did not: that policy also calls `current_scope_all()`, which re-derives independently. |
| `nc-definer-overload` (fix round 3) | an added `oaf.mint_api_key(text, uuid)` that trusts its tenant argument, granted to `oaf_app`, beside the approved `mint_api_key(text)` | `mint.no_trusting_overload` (a key minted for B), `coverage.guard` (`oaf.mint_api_key(text,uuid)` not allowlisted and not in the migration text) | the guard must key definer functions by signature, not by name |
| `nc-rls-disabled`, `nc-app-is-owner`, `nc-app-bypassrls` | RLS off / app is owner / app `BYPASSRLS` | 22–26 checks | two roles, and RLS enabled |
| `nc-fail-open-policy` | `COALESCE(current_tenant(), tenant_id)` | 13 checks | the policy must fail closed |
| `nc-session-set` | `set_config(..., false)` (session scope) | the pool checks | per-transaction scope |

### Candidate 2 (chosen): RLS with a database-derived tenant, correct setup

```
[PASS] isolation.select_unscoped: tenant A sees own=10000 (expect 10000), other tenants' rows=0 (expect 0)
[PASS] isolation.update: UPDATE B's row -> rowcount 0 (expect 0), B's row unchanged=True; own row rowcount 1 (expect 1)
[PASS] isolation.delete: DELETE B's row -> rowcount 0 (expect 0), B's row still present=True
[PASS] isolation.insert_foreign_tenant: INSERT tenant_id=B -> 42501 new row violates row-level security policy for table "items"; rows planted in B=0 (expect 0); own insert ok
[PASS] isolation.partitioned_parent_and_tenants: events (partitioned) own=100 (expect 100), foreign=0; tenants rows visible=1 (expect 1)
[PASS] isolation.partition_direct: SELECT events_p1 directly -> refused 42501
[PASS] derived.forged_tenant_setting: A's credential + app.tenant_id=B -> items visible=0 (B's=0), tenants rows=0; no credential + app.tenant_id=B -> 0 (expect 0, 0, 0)
[PASS] derived.wrong_credential: app.tenant_id=A + B's credential hash -> rows visible=0 (B's=0) (expect 0)
[PASS] derived.revoked_or_expired: revoked credential -> 0, expired credential -> 0 (expect 0, 0)
  RESIDUAL (not a check): B's own credential + app.tenant_id=B, i.e. a request context that is wholly B's, sees B's rows=10000. The database cannot tell which live request a valid credential came from.
[PASS] derived.app_cannot_touch_credentials: SELECT/INSERT oaf.credentials, INSERT oaf.credential_grants, SELECT oaf.matched_credential(), CREATE OR REPLACE oaf.current_tenant(), CREATE public.current_tenant(), SET ROLE oaf_fleet: all refused 42501
[PASS] delegation.installation_scoped: delegation token (publisher A in buyer B, grant=I1): I1 rows=2000 (expect 2000), B's non-installation rows=0 (expect 0), other tenants=0 (expect 0), events=0 (expect 0)
[PASS] delegation.write_outside_installation: INSERT into B outside I1 -> 42501 (rows written=0); inside I1 -> written=1 (expect 1)
[PASS] delegation.bound_to_buyer: delegation token with app.tenant_id=A (publisher) -> rows=0 (expect 0)
[PASS] fleet.publisher_counts_only: publisher A session -> 10 buyer rows (expect 10), each count {10000} (expect {10000}), columns=['buyer_tenant_id', 'item_count']
[PASS] fleet.non_publisher_gets_nothing: rows returned: {'buyer B session': 0, 'no credential': 0, 'delegation token': 0, "A's session + app.tenant_id=B": 0, 'unrelated tenant t050': 0} (expect all 0)
[PASS] worker.app_cannot_dequeue: oaf_app: {'SELECT * FROM oaf.dequeue_job()': 'refused 42501'}
[PASS] worker.queue_unreadable: SELECT * FROM oaf.jobs: refused 42501; worker: SELECT * FROM oaf.jobs: refused 42501; worker: SELECT * FROM oaf.credentials: refused 42501
[PASS] worker.each_job_once_and_scoped: 8 workers dequeued 300 jobs (300 distinct, expect 300) in 0.72s; jobs whose run credential saw anything but its own tenant's 10000 rows=0 (expect 0)
[PASS] worker.swapped_context: run token of job 1 + tenant of job 2 -> rows=0 (expect 0)
[PASS] mint.api_key_tenant_from_db: A's session mints a key -> ok, key tenant=A; resolver bug (A credential, tenant B) -> refused 42501, key tenant=None (expect none), B rows readable with it=0 (expect 0); a run token minting a key -> refused 42501 (expect refused)
[PASS] enqueue.tenant_from_db: A enqueues -> ok; resolver bug (A credential, tenant B) -> refused 42501; delegation token enqueues -> refused 42501; jobs added per tenant={'A': 1} (expect {'A': 1})
[PASS] mint.delegation_buyer_from_db: A mints for its installation I1 -> ok, buyer=B:True; for another publisher's installation I2 -> refused 42501; resolver bug (A credential, tenant B) -> refused 42501; buyer B's own session minting on I1 -> refused 42501
[PASS] mint.session_auth_role_and_membership: oaf_auth mints for a member tenant -> ok; for a tenant the user is not in -> refused 42501; oaf_app calls mint_session -> refused 42501
[PASS] fail_closed.reused_connection: scoped txn saw 10000 (expect 10000); next txn with nothing set: settings=('', ''), count=0 (expect 0)
[PASS] roles.app_cannot_bypass: DISABLE / NO FORCE / DROP POLICY / SET ROLE oaf_owner / CREATE TABLE / row_security=off: all refused 42501
[PASS] coverage.guard: 5 manifest tables, 14 relations scanned, 0 problems
  pool: 4000 requests, concurrency 64, SQLAlchemy async pool_size=10 max_overflow=0, 3.52s; distinct backend pids=10; borrows that followed a different tenant on the same backend=3981
[PASS] pool.no_carry_over: borrows that found a previous scope set or rows visible before setting one=0/4000 (expect 0); responses not exactly own tenant's 10000 rows=0; 'forgot to set tenant' requests=400, of which saw rows=0
[PASS] pool.after_mid_transaction_error: errored requests=400 (expected 400); next borrower of that same backend checked=399, dirty=0 (expect 0)
RESULT setup=correct candidate=rls checks=37 failed=0 []
OVERALL: PASS
```

Two lines are condensed and some passing checks are left out. The full output is in the results file.

### Overhead

All shapes were timed round-robin in one loop, so the box's load lands on each alike. Units are
microseconds. "Timing off" is `EXPLAIN (ANALYZE, TIMING OFF)`, which removes the per-node clock reads
that inflate plans with extra nodes. The policies compared:

- `derived_inst`: the product policy, with the installation clause;
- `derived_full`: derived tenant only;
- `plain`: the round-0 setting policy;
- `none`: no RLS.

```
  overhead (microseconds)      client p50   client p95   server p50 (timing on)   server p50 (timing off)   n
    derived_inst_point              201.3        256.5               51.0                     39.0   5000
    derived_full_point              160.1        202.0               44.0                     36.0   5000
    plain_point                     134.9        169.4               19.0                      9.0   5000
    none_point                      124.0        155.7               16.0                      9.0   5000
    derived_inst_count              925.6       1198.7             1511.0                    874.0   500
    derived_full_count              851.2       1093.9             1423.0                    763.0   500
    plain_count                     728.3        942.3             1328.0                    673.0   500
    none_count                      631.0        810.7              851.0                    539.0   500
    txn_none                        148.1        187.1                nan                      nan   5000
    txn_scoped_plain                210.8        266.1                nan                      nan   5000
    txn_scoped_derived_full         244.9        311.8                nan                      nan   5000
    txn_scoped_derived_inst         241.7        308.7                nan                      nan   5000
    txn_none_x5                     423.4        537.2                nan                      nan   5000
    txn_scoped_plain_x5             484.4        612.9                nan                      nan   5000
    txn_scoped_derived_inst_x5      637.1        797.3                nan                      nan   5000
```

**The unit is the statement.** The policy's initplans, which call the derived-tenant functions, run
once per statement, not once per transaction. So the cost grows with the number of statements in a
transaction.

**Point lookup, per statement.** Deriving the tenant costs about +30 µs of server time: 39 vs 9 µs
with timing off, for the product policy against no RLS. Fix round 1, on a busier box, measured
+45–50 µs.

**Per-tenant count of 10,000 rows**, with timing off:

| policy | server time | vs no RLS |
|---|---|---|
| product (`derived_inst`) | 874 µs | +62% |
| plain | 673 µs | +25% |
| none | 539 µs | — |

**The round-0 figures, read correctly.** Round 0 reported the plain policy at +17% client side and
**+58% server side** (1,340 vs 847 µs, timing on) for the same count. The gap between the two figures
is mostly instrumentation:

- with timing on, this run gives the plain policy +56% (1,328 vs 851 µs);
- with timing off, it gives +25%.

The RLS plan adds a `Result` node whose per-row clock reads `EXPLAIN ANALYZE` charges to the query.

**Transactions, p50**, against a transaction with no RLS and no `set_config`:

| transaction | p50 | vs no RLS |
|---|---|---|
| 1 statement, no RLS | 148 µs | — |
| 1 statement, plain | 211 µs | +63 µs |
| 1 statement, product | 242 µs | **+94 µs** |
| 5 statements, no RLS | 423 µs | — |
| 5 statements, plain | 484 µs | +61 µs |
| 5 statements, product | 637 µs | **+214 µs** |

What these show:

- **Measured:** the plain policy's cost is flat with statement count. The derived policy's cost grows by
  about 30 µs per additional statement.
- **Inference, not measured separately:** about 50–60 µs of each "+" is the `set_config` round trip,
  because the plain policy itself adds about 10 µs per statement. A pipelined variant measured in fix
  round 1 was not faster.
- **Inference:** at about 30 µs per statement plus about 60 µs per transaction, a transaction of about
  **14 statements** reaches the +0.5 ms threshold. API handlers that issue many statements should
  batch them.

**What the first fix-round build cost, and what fixed it:**
- With SQL-language definer functions, a point lookup cost about 165 µs of server time
  (`results-fix1-run1-sql-functions.txt`). The functions were re-planned on every call; plpgsql caches
  the plan.
- Without `installation_id` in the tenant index, the installation clause forced a bitmap heap scan,
  5.1 ms vs 0.68 ms (`results-fix1-smoke-plpgsql-no-include.txt`). With `INCLUDE (installation_id)` the
  count is an index-only scan again.

**Acceptable threshold (my judgement; the design states no latency budget):**
- at most **+0.5 ms p50 added per API transaction**;
- at most **2× server time** on an indexed per-tenant scan, compared with no RLS.

Measured: +0.09 ms for one statement and +0.21 ms for five, both within the threshold. The scan is
1.6× (874 vs 539 µs), also within. Transactions over about 14 statements are inferred to exceed the
threshold and are not measured. If phase 1 sets a latency budget, re-check against it.

### Candidate 3: schema per tenant (round 0, re-run in each fix round)

```
[FAIL] schema.shared_role.isolation: search_path=t_a: unqualified count=1000; a query that names t_b.items read 1000 of tenant B's rows (expect 0)
[FAIL] schema.role_per_tenant.inherit_default.isolation: SET LOCAL ROLE oaf_t_a: own count=1000, t_b.items -> 42501; no role set (forgot SET ROLE): t_b.items -> READ
[PASS] schema.role_per_tenant.inherit_false.isolation: SET LOCAL ROLE oaf_t_a: own count=1000, t_b.items -> 42501; no role set (forgot SET ROLE): t_b.items -> 42501
  schema-per-tenant cost: create 1000 tenant schemas (1 table + 2 indexes + sequence each) 33.85s; one ADD COLUMN migration across all 3.57s (3.57 ms/tenant); pg_class rows=6423
```

The timings are from the loaded box. On a quiet box in round 0 they were 2.75 s and 0.33 s. Schema
per tenant also has the same resolver problem: a per-tenant role chosen by the application is a
forgeable setting.

## Decision

**Postgres row-level security keyed on a tenant the database derives from the presented credential,**
on every tenant table. Each rule below has a negative control or a measurement behind it.

1. **Two roles.** The migration role owns every table and runs every migration. The API (`oaf_app`) and
   workers (`oaf_worker`) are `NOSUPERUSER NOBYPASSRLS`, own nothing and hold only DML grants.
   (`nc-app-is-owner`, `nc-app-bypassrls`)
2. **The tenant is derived, not asserted.** Every transaction sets `app.credential_hash` and
   `app.tenant_id` with `set_config(..., true)`, as its first statement, in one request dependency
   (**amended 2026-11-01:** the API reads `app.tenant_id` from the presented value's non-secret tenant
   part and hashes the whole value; see the amendment at the end).
   The policy reads `(SELECT oaf.current_tenant())`, which returns a tenant only if both agree with a
   live row in `oaf.credentials`. (`nc-plain-setting`, `nc-session-set`)
3. **Policies fail closed** and are exactly the pinned expressions: one permissive policy per table,
   with `USING` equal to `WITH CHECK`. (`nc-fail-open-policy`, `nc-extra-policy-true`)
4. **ENABLE and FORCE** on every tenant table **and every partition**. FORCE protects code that runs
   as the owner. (`nc-no-force-definer-view`, `nc-partition-no-rls`)
5. **Every view is `security_invoker = true`.** This is load-bearing whenever the view's owner is exempt
   from RLS, whatever FORCE says. (`nc-view-bypass-owner`)
6. **Definer functions are plpgsql (`buyer_health()` included), with `SET search_path = pg_catalog`,
   schema-qualified, and `EXECUTE` revoked from `PUBLIC`.** Lookups are `STABLE`; mint, enqueue and
   dequeue are `VOLATILE`. **No function trusts a tenant argument from an application role** (amended
   2026-10-29: the exceptions, each bounded, are listed in *Amendments* item 4). `mint_session`'s tenant is checked
   against `oaf.memberships`. The guard pins each function **by full signature** (`regprocedure`):
   body, owner, `proconfig` (the `search_path`) and volatility, all against the reviewed migration
   text. So an added overload is a new, unapproved function. (`nc-definer-overload`) Only allowlisted functions are executable by the app or worker
   roles. The application roles have no `CREATE` anywhere (measured: refused) and no `TEMP` (database privileges revoked from `PUBLIC`; temp-object shadowing was not tested), so they cannot shadow a name.
7. **Index columns the policy reads** (`INCLUDE (installation_id)`), so policy evaluation keeps
   index-only scans.
7a. **Credentials and jobs are created only through definer functions that take the tenant from
   database state** (see *Minting and enqueue*). (`nc-mint-trusts-argument`)
8. **The manifest guard (below) and the isolation suite are required CI checks** in `oaf-api`. They are
   rewritten as product tests, not imported from the spike.

Schema per tenant is rejected:

- Its default forms leak.
- Its safe form needs a role and a full schema copy per tenant, which grows with app-created buyer
  tenants.
- It does not solve the resolver problem either.

### How each credential maps to a row, and who mints it

`oaf.credentials` is keyed by `hash` (sha256 of the bearer value) and carries the following columns:

- `tenant_id`;
- `kind` (`session` / `api_key` / `run` / `delegation`; **amended 2026-10-29**: also `job` (ADR 0006 A2,
  widened by contracts C5), `approval_link` (C1) and `file_link` (C56). A box's **broker token** is
  not a platform credential: it is a `broker` row in `oaf.broker_tokens`, never in this table, accepted
  only by the broker (C2));
- `acting_tenant_id`, for delegations;
- `revoked` and `expires_at`.

No application role can `INSERT` into it (measured). Every row comes from a definer function, and
**the tenant of every row comes from database state, never from a free argument.**

| credential | minted by (role → function) | where the tenant comes from | measured |
|---|---|---|---|
| **Session** | `oaf_auth`, the authentication service (**M1**; amended 2026-10-29, was "M2"), a separate login → `oaf.mint_session(user, hash, tenant)`. `oaf_app` cannot call it. | `oaf.memberships`, which no application role can write. The requested tenant is refused unless the user is a member. | yes: member → row; non-member → refused; `oaf_app` → refused |
| **API key** | `oaf_app` → `oaf.mint_api_key(hash)`, with **no tenant argument** | the caller's **derived** tenant, and only for a `session` credential (a run or delegation token cannot mint keys) | yes: lands in A; resolver bug → refused; run token → refused |
| **Run token** | `oaf_worker` → `oaf.dequeue_job()` (as measured). **Amended 2026-10-29 (C4, C43):** in the product the run credential is minted by `oaf.claim_run()` through `oaf.mint_run_credential(uuid, timestamptz)` in the claim's transaction, with the lease's expiry, renewed with the lease and revoked by the next claim; `oaf.dequeue_job()` mints a `job` credential for non-run work | the queued job's row (the run row, for a claim) | yes (the dequeue shape) |
| **Job (enqueue)** | `oaf_app` → `oaf.enqueue_job()`, with no tenant argument | the caller's derived tenant, for full-scope credentials only | yes: lands in A; resolver bug → refused; delegation → refused |
| **Delegation token** | `oaf_app`, acting for the publisher → `oaf.mint_delegation(hash, installation)` | the **buyer** comes from `oaf.installations` (the installation must belong to the caller's derived publisher tenant). The publisher is the caller's derived tenant. | yes: own installation → buyer B; another publisher's installation → refused; resolver bug → refused; the buyer's own session → refused |
| **Stateless signed token** (e.g. a JWT from an outside IdP) | **exchanged** at the authentication service (`oaf_auth`), which verifies it and calls `mint_session` for a member tenant | `oaf.memberships` | not measured. There is **no "first use" minting in the API**: the API never creates a row from a token it merely parsed. |

**Finding from building this.** A definer function owned by the table owner runs **under FORCE**. It
therefore sees only the derived tenant's rows of RLS tables: `mint_delegation` could not see the buyer's
`tenants` row. Authority data that minting needs (installations, memberships) lives in `oaf.*` tables
without RLS, which no application role can reach. This is also a safety property: owner-owned definer
code cannot read across tenants by accident.

**How the authority tables are protected.** `oaf.credentials`, `oaf.credential_grants`,
`oaf.memberships`, `oaf.installations` and `oaf.jobs` are not under RLS. They are protected by grants:
no application role holds any privilege on them (measured for credentials, grants and jobs), plus the
guard's pin on every definer function that touches them.

`oaf_owner` owns them and can write a credential for any tenant. So the migration login is as sensitive
as the data. **Product recommendation, not built in the spike:**
- a `NOLOGIN` minting role owns the mint and enqueue functions;
- it holds `INSERT` only on `oaf.credentials`, `oaf.credential_grants` and `oaf.jobs`, and `SELECT`
  only on `oaf.credentials`, `oaf.memberships` and `oaf.installations`.

A bug in a mint function then cannot update or delete credentials, and the owner login is never on a
request path.

**The one argument that still carries identity is `mint_session`'s user id.** That is the authentication
step itself. A substituted user id **crosses the wall**, as listed in *The open bug class*. It is held
by a separate role and process (M1's authentication service, `oaf-auth`; amended 2026-10-29, was "M2"), never by the API.

The hash is a bearer value at the database layer: whoever holds the application role **and** a hash
can act as that credential. So the hash must not be logged. That rules out `log_statement=all` with
parameters, and `log_min_duration_statement` with bind parameters for the scope statement. Not measured.

### Publisher and buyer access (6.2)

- **Installation-scoped delegation (measured).** The items policy admits a row when
  `tenant_id = current_tenant()` and **either** the credential is a full-scope kind (session, API key,
  run) **or** `installation_id = ANY(current_installations())`. The installation list comes from
  `oaf.credential_grants` for that delegation credential.
  - Measured: the publisher's delegation token in buyer B saw exactly B's 2,000 installation rows,
    0 of B's other rows, 0 of other tenants and 0 events.
  - Writing outside the installation was refused.
  - The same token against the publisher's own tenant saw 0.
  - Tables with no `installation_id` require full scope. A delegation therefore sees none of them,
    which is the safe default.
- **The fleet view (measured).** `oaf.buyer_health()` is a definer function **owned by `oaf_fleet`**,
  a `NOLOGIN BYPASSRLS` role that holds `SELECT` on exactly the tables it aggregates.
  - It returns `(buyer_tenant_id, item_count)` only, for children of the **derived** tenant, and only
    to session or API-key credentials.
  - Measured: the publisher saw 10 buyers with counts. A buyer, no credential, a delegation token, a
    forged tenant, and an unrelated tenant each got 0 rows.
  - Definer functions owned by a `BYPASSRLS` role are the most privileged code in the system. They are
    allowlisted by the guard and return aggregates only.

### Cross-tenant workers (orchestrator, triggers)

Measured shape:

- Workers connect as `oaf_worker`, which can neither read nor write `oaf.jobs` and cannot read
  `oaf.credentials`.
- They dequeue through `oaf.dequeue_job()`, a definer function. It uses
  `FOR UPDATE SKIP LOCKED`, marks the job taken, and **mints a run credential row** that expires in
  15 minutes. It returns only `(job_id, job_tenant_id, run_token)`.
- The worker then acts through the same derived path as the API: hash of the run token plus the job's
  tenant.

Measured: 8 workers took 300 jobs, each exactly once. Every job's credential saw only its own tenant's
10,000 rows. A swapped context (job 2's token with job 4's tenant) saw 0. The API role cannot dequeue.

Under `nc-plain-setting`, `worker.swapped_context` **failed**: the derived tenant is what protects a
worker that holds many tenants' jobs over its lifetime.

## How it meets each clause

The clause is "No single bug crosses the wall: database, storage, API and runner each enforce it."

### Database (measured)

These bugs alone yield 0 foreign rows:
- a missing `WHERE tenant_id`;
- a wrong tenant from the resolver;
- a forged `app.tenant_id`;
- a wrong, revoked or expired credential;
- a pooled connection after a commit or an error;
- a forgotten scope;
- a swapped worker context;
- a definer or reporting view;
- a direct partition read;
- a delegation outside its installation;
- a mint or enqueue attempted under a resolver bug, or a key minted from a run token (refused).

The app role cannot read or alter credentials, and can mint only through tenant-deriving functions. It cannot disable or drop the policy, cannot become
the owner, and cannot dequeue.

### API (design)

- The tenant comes from the verified credential only, never from a request parameter.
- One request dependency resolves it and sets both values. A lint forbids `set_config('app.` anywhere
  else.
- Request context: the credential and resolved tenant live only in request-scoped state (a `contextvar`
  set per request), and each transaction is opened inside that scope. See *The open bug class*.
- The API still filters by tenant in its own queries. That is a second, independent layer.

### The open bug class: multi-tenant in-process state

The database admits any **valid** credential presented with its own tenant. So a single bug that picks
up the wrong valid credential, together with its matching tenant, crosses every layer below it. That
can happen wherever one process holds state for several tenants at once:

| where | the single bug | what must enforce it | owner |
|---|---|---|---|
| API request context | a credential or resolved tenant kept in module or global state, or leaked across concurrent requests | request-scoped `contextvar` only; a concurrent multi-tenant integration test | API / M12 |
| Workers over their life | a worker that has held several run tokens uses an earlier job's token **and** that job's tenant for the current job | one job per unit of work; token and tenant held together in one per-job object, dropped at job end. A swapped pair yields 0 rows (measured). | M9 / M11 |
| Application caches | a cache keyed without the tenant returns another tenant's data before the database is asked | every cache key includes the tenant, and a test per cache | every module with a cache |
| Event fan-out | an event published to subscribers of the wrong tenant | channel or subscription keyed by tenant and checked against the subscriber's credential (see ADR 0015) | M9 / M13 |
| Authentication service | a substituted `p_user` (another user's verified identity) passed to `mint_session`. This mints a valid session for **that user's** tenants, which **crosses the wall**: every later layer agrees with it. | process and role separation: only `oaf_auth`, a separate process with its own database login, can call `mint_session`, and `oaf_app` cannot (measured). The service is small, holds identity in per-login state only, and has its own tests, including concurrent logins of users in different tenants. | M1 (amended 2026-10-29, was M2) |
| Internal callee holding many callers' credentials (amended 2026-10-29, ADR 0020 point 4) | a forwarded credential hash or resolved tenant kept beyond its call, or crossed between concurrent calls | the pair held only in a request-scoped `contextvar` set per call, the same rule as the API request context; a concurrent multi-tenant test per internal service | every service with an internal listener |
| The broker, holding many runs' credential hashes (amended 2026-10-29, contracts C8) | the broker forwards the run credential hash it resolved from a broker token (`BrokerGrant.run_credential_hash`) to `M04.record_usage` and M3; a hash kept from one grant and used for another run's call crosses runs and tenants | the hash held only with its grant in per-request state, never in a cache keyed without the token; the broker cache's own per-key tests (ADR 0019 rule 7) | M10 |
| `BYPASSRLS` owner roles (amended 2026-10-29): `oaf_tenancy` (M2's cross-tenant definers) | inside the definer the verified-row check is the only layer: a bug that takes the target from ctx or an argument, or skips the credential-kind check, acts on another tenant | the target only from a lifecycle or link row verified in the transaction; the credential-kind check (contracts C61); a negative-control test per definer; R21's phase 1 measurement is the first place it is shown | M2 |
| `oaf_crossmint` (`oaf.mint_buyer_api_key`) | minting a key in a tenant other than the buyer created in this transaction | keyed on the `create` lifecycle row of the current transaction only (C60); test per refusal | M1 / M2 |
| `oaf_vault_lifecycle`, `oaf_vault_webhook`, `oaf_vault_link` (M3) | creating or destroying another tenant's keys; re-keying a deleted tenant; returning a webhook secret or file key of another tenant | `create_tenant_key_for` and `destroy_tenant_keys_for`: the lifecycle row verified **in the current transaction**. The one exception is a signed-up tenant's first key (Ruling (2026-10-29) T12): `m03_vault.create_signup_tenant_key` locks a committed `signup` row of an earlier transaction `FOR UPDATE`, accepts it **only in key state `pending_key`**, sets it `key_created` in the same transaction (single use; a second or racing call returns `already_created`, T16), refuses a deleted tenant, and is executable only by M3's service login `oaf_vault_service`, whose jobs come from its own `m03_vault.dequeue_tenant_key_job()` (T15). Webhook secrets by `purpose` and `bound_ref`; file keys only for the file named by `oaf.current_file_link()`, and the tenant's current key read and counted only for a live `PUT` link whose file has no key yet (A168, 2026-11-16, oaf-api#405). A negative control each, incl. a second use, a deleted tenant and an earlier-transaction non-`signup` row | M3 |
| `oaf_vault_job_owner` (`m03_vault.dequeue_tenant_key_job()`, Rulings (2026-10-29) T15, T17) — not `BYPASSRLS`, but table-wide on `oaf.jobs`, which has no RLS | leasing, cancelling or deleting a job of another kind, or returning a tenant not taken from the job's lifecycle row | no login and no application-role grant on `oaf.jobs`, so the privileges are reachable only through the one pinned body; every statement names `kind = 'create_tenant_key'`; the tenant is read from the lifecycle row, and `create_signup_tenant_key` re-derives it; a planted job of another kind as negative control | M3 |
| `<schema>_outbox_reader`, `<schema>_event_jobs` (one per emitting module) | a reader returning payload or tenant data, or an event-job definer enqueuing for a tenant other than its event row's | readers return ids, types and allowlisted id fields only; the tenant only from the module's own event row; `consumer` from a fixed set (C53, A92) | each emitting module |
| The purge owner (ADR 0006 A3) and the maintenance role | purging a live tenant | `oaf.tenant_purge_claimed(uuid)` checked in every `purge_tenant_rows`; the backstop check that the tenant row is gone | M2 / M18 |
| `m18_link_lookup` (`oaf.redeem_file_link`, Ruling (2026-10-29) T9) | a redemption that mints a credential for the wrong link, file, method or tenant | the link secret verified inside; the tenant, file and method only from the link row; M1's mint refuses a dead or other-tenant issuer and a second `PUT` credential; the role can read `file_links` and nothing else, and write nothing | M18 / M1 |
| M13's `record_link_audit` owner (`BYPASSRLS`, `INSERT` on `audit_entries` only) | an audit row written in the wrong tenant | the tenant from `oaf.current_tenant()` under the link's own `file_link` credential, never an argument; `EXECUTE` only for M18's completion definer | M13 |

None of these is measured here, apart from `oaf_app` being refused `mint_session`.

### Storage (design)

- Object keys live under `tenants/<tenant_id>/...`. The storage adapter takes the tenant from **the
  database-derived value** (`SELECT oaf.current_tenant()` in the request's transaction) and refuses a
  key whose prefix differs from the API-resolved tenant. So a resolver bug meets a mismatch there too.
- ~~Where the backend allows it (S3 or DigitalOcean Spaces policies, presigned URLs), the URL or
  credential handed out is scoped to the prefix.~~ **Amended 2026-10-29 (ADR 0006 A1): no presigned
  bucket URLs; every link points at M18**, which checks the caller and serves the bytes itself (ADR 0006
  rule 6); a redeemed link is a `file_link` credential reaching one file and one method (contracts C56,
  C68).
- On local disk, the adapter refuses any resolved path outside the tenant's directory, including `..`
  and symlinks.

### Runner (design)

- A box holds one run's token and **no database credential**. It reaches data only through the API with
  that token, so everything above applies.
- Boxes of different tenants are on separate networks with no route between them. ADR 0019, the egress
  proxy, refuses hosts not bound to the run.
- Run tokens expire and are revoked at run end.

## The coverage guard: what round 0 shipped, and what the product needs

**Round-0 guard limits.** It is kept in the spike as `guard_v1` and printed as INFO. It:

- looked at the `public` schema only;
- matched `relkind = 'r'`, which misses partitioned parents;
- found tables by a column named `tenant_id`, which misses a tenant table with a differently named
  column (for example `tenants.id`);
- passed on any policy count above zero, so it accepted `USING (true)` and a second permissive policy;
- never read the policy expression;
- never checked the application role's attributes or memberships;
- never checked views or definer functions.

Separately, round 0 left the `tenants` table readable in full by the app role. It is now under RLS
too: `tenants rows visible=1`.

**Measured across the 14 broken setups of the fix-round-2 full run:**
- `guard_v1` said PASS on 9: `nc-app-bypassrls`, `nc-fail-open-policy`, `nc-session-set`,
  `nc-plain-setting`, `nc-view-bypass-owner`, `nc-extra-policy-true`, `nc-worker-app-can-dequeue`,
  `nc-mint-trusts-argument` and `nc-rewritten-current-tenant`.
- The new guard failed 13 of 14.
- The one it passes, `nc-session-set`, is a code bug invisible in the catalog. The pool tests catch it.
- In fix round 3, the signature-keyed guard also failed `nc-definer-overload`.
- **Inferred, not run:** the round-2 guard keyed definer functions by name. It would have approved the
  overload's grant, because the name `oaf.mint_api_key` was allowlisted. Its body check built a dict
  keyed by name, which keeps only one of the two rows, so whether it caught the overload depended on
  row order.

**What the product guard checks,** and what the spike's `check_guard` now does:

- **A manifest:** every table the application may reach, partitions included, mapped to its pinned
  policy expression. A reachable table not in the manifest fails, as does a manifest table that is
  missing.
- **An allowlist of reachable tables with no tenant wall:** global catalogue tables only (6.2). A
  reachable relation outside both lists fails.
- **For each manifest table:** RLS enabled and forced; exactly one permissive `ALL` policy for
  `PUBLIC`; `USING` and `WITH CHECK` byte-equal to the pinned Postgres deparse of the intended
  expression. The literals are pinned by hand, never read from the policy under test.
- **Every reachable view** has `security_invoker`. A reachable materialized view or foreign table
  fails, because RLS does not apply to them.
- **The application roles:** not superuser, not `BYPASSRLS`, own nothing, members of no role.
- **Every `SECURITY DEFINER` function executable by an application role** is on an allowlist keyed by
  **full signature** (`p.oid::regprocedure`, e.g. `oaf.mint_api_key(text)`) and role. This includes the
  mint and enqueue functions.
- **Every `SECURITY DEFINER` function,** keyed by signature, matches the reviewed migration text on:
  - body (`prosrc`);
  - owner (`proowner`): `oaf_owner`, or `oaf_fleet` for `buyer_health()`; **amended 2026-10-29**: or one
    of the owner roles of *Amendments (2026-10-29)*, item 3, each pinned per function;
  - `proconfig`: `search_path=pg_catalog`;
  - volatility (`provolatile`).

  None may exist outside that text. The spike parses the expected values from its migration strings,
  never from the catalog.
  - `nc-rewritten-current-tenant` fails the guard with
    `definer function oaf.current_tenant(): body differs from the reviewed migration text`.
  - `nc-mint-trusts-argument` fails it for `mint_api_key` and `enqueue_job`.

The guard runs against all non-system schemas.

## Not measured

| item | owner |
|---|---|
| PgBouncer transaction pooling (both settings use `SET LOCAL` semantics, as designed) | M1 / platform |
| asyncpg; SQLAlchemy ORM `after_begin` to set scope; the request-context-substitution integration test | M1 (`oaf-api`) |
| Session rows across tenants (`(hash, tenant_id)` key) and API-key scopes | M1 (amended 2026-10-29, was M2) |
| **Authentication itself.** `mint_session` trusts its user id. One bug in the authentication service mints sessions for the wrong user's tenants, and **that crosses the wall**. It is listed in *The open bug class*; the mitigation is role and process separation of `oaf_auth`, plus its own tests. | M1 (amended 2026-10-29, was M2) |
| **Outside signed-token exchange** at the authentication service. One bug in verification there mints a session for whatever member tenant the token claims. | M1 (amended 2026-10-29, was M2) |
| **Membership writes.** Whoever writes `oaf.memberships` decides which tenants a user can mint sessions for. One bug there grants a tenant. It must be a definer function deriving the inviting tenant from the caller's credential. | M1 (amended 2026-10-29, was M2) |
| **Installation writes.** Whoever writes `oaf.installations` decides which buyer a delegation reaches. One bug there points a publisher at a non-child tenant. It must check the parent link at install time. | M14 / M2 |
| **Production enqueue paths:** triggers, schedules and webhooks enqueue without a user credential. One bug that enqueues for a tenant taken from an argument queues work in tenant B with a run token every later layer accepts. Each needs a definer path keyed on the trigger's own row. | M9 / M11 |
| **The four in-process residual places** (see *The open bug class*) | API / M12, M9 / M11, every module with a cache, M9 / M13 |
| Delegation lifecycle: issue, expiry, uninstall removing grants, the 24-hour support grant (6.2) | M2 |
| The full fleet health set (runs, failures, last run time) beyond one count | M14 |
| The orchestrator and trigger workers beyond the dequeue shape; queue throughput at scale; a separate worker database login | M9 / M11 |
| Storage prefix enforcement and the DB-derived prefix check | storage module (section 12 "Object storage") |
| Runner network separation, and the box holding no database credential | runner (6.10) / ADR 0019 |
| Cross-tenant FK references: FK checks bypass RLS. Design rule: composite `(tenant_id, id)` FKs. | M1 |
| Unique-key and sequence existence oracles: unique keys include `tenant_id`; ids are UUIDs | M1 |
| `LISTEN/NOTIFY`, which RLS does not cover | ADR 0015 |
| `COPY`, backups, replication and restores, all run as privileged roles | platform |
| Hash leakage through server logs | platform |
| Shadowing a definer function's names through temporary objects (configured against, not tested) | M1 |
| Complex joins, non-leakproof functions in `WHERE`, and tenants far larger than 10,000 rows | M1 |
| Overhead on a quiet box (fix-round timings ran beside other spikes), and transactions over 5 statements | re-measure in phase 1 |
| Data migrations that must touch every tenant (the owner is under FORCE) | M1 |

## Consequences

- **Every tenant table carries `tenant_id`.** Tables with publisher-managed data also carry
  `installation_id`, included in the tenant index.
- **Five database roles:** owner, API, worker, authentication (session minting only), and a
  `NOLOGIN BYPASSRLS` fleet role that owns aggregate functions only. **Amended 2026-10-29:** six login
  roles with `oaf_maint` (ADR 0010 point 7a), plus the `NOLOGIN` owner roles listed in *Amendments
  (2026-10-29)*, item 3. Install docs and the Helm chart must keep each login separate.
- **Credentials gain a database row and a lifecycle.** Revocation becomes immediate at the data layer,
  which is a benefit. Stateless tokens stop being stateless at the database.
- **About +30 µs per statement plus a `set_config` round trip per transaction:** +0.09 ms for one
  statement and +0.21 ms for five, and 1.6× server time on per-tenant scans, measured under load. This
  is within the stated threshold. Long transactions approach it.
- **Definer functions are security-critical code:** few, plpgsql, allowlisted, source-pinned, and
  reviewed. Those owned by `BYPASSRLS` roles return aggregates only (**amended 2026-10-29**: no longer
  true — the owner roles of *Amendments* item 3 mint credentials, read outboxes, write audit rows and act
  on other tenants' lifecycle; each is a single-bug crossing point listed in *The open bug class*). No
  function trusts a tenant argument from an application role; `mint_session`'s tenant is checked against
  `oaf.memberships`.
- **Cross-tenant data migrations** need a separate, normally disabled `BYPASSRLS` role, or must iterate
  over tenants. Turning FORCE off is not an option.
- **Required CI checks on `oaf-api`:** the manifest guard and the isolation suite. Without them the
  wall depends on every future table being written correctly.

## Amendments (2026-10-29)

Applied by the architecture document ([`../README.md`](../README.md)). Each names its source; the
detailed specification is in the source, which this ADR now adopts.

1. **Credential kinds and columns** (ADR 0006 A2; contracts C1, C3, C5, C30, C50, C56, C67).
   `oaf.credentials.kind` is `session`, `api_key`, `run`, `delegation`, `job`, `approval_link` or
   `file_link`. A `job` credential is minted by `oaf.dequeue_job()` (or, bound to one OAuth flow or one
   webhook firing, by `oaf.mint_bound_job_credential`) and is **not** full-scope: each module admits it
   only on the tables its contract lists, each by a pinned policy change (C5, C30); it cannot mint keys
   or enqueue. An `approval_link` reaches one pending action for one recipient, once, and only M9's
   approve and reject endpoints accept it. A `file_link` is admitted only by M18's `files` policy, for
   the one row named on the credential (C68), and by M18's `outbox` policy for rows about that file
   (Ruling (2026-10-29) T9). New columns: `credential_id` (a random non-secret id,
   distinct from the hash), `subject_id`, `pending_action_id`, `bound_runner_id`, `file_id`, `method`,
   `bound_source_kind`, `bound_source_id`, `bound_scope` (M01 section 1).
2. **Run credentials and the claim** (C4, C43, C44). `oaf.claim_run()` leases the run row and mints the
   run credential in the same transaction (round-robin across tenants within each tenant's cap); the
   credential lives exactly one claim (minted with the lease's expiry, extended by
   `oaf.renew_run_lease`, revoked with the previous claim's broker tokens by the next claim). A remote
   run's credential is bound to its runner id and admitted only on that runner's mutual-TLS channel (C50).
   `pending_actions` record their creator, and a run never answers its own (C44).
3. **Roles** (ADR 0010 point 7a; ADR 0006 A3; C27; Task 8A and 8C rulings). Login roles: `oaf_owner`
   (migrate step only), `oaf_app`, `oaf_worker`, `oaf_auth` and **`oaf_maint`** (`LOGIN NOSUPERUSER
   CREATEDB BYPASSRLS NOCREATEROLE`, member of `oaf_owner`, `oaf_fleet` and the minting role, a member of
   no application role and with no application role a member of it; its credential is held by the
   operator, never by a service). `NOLOGIN` owner roles, each owning only the functions named and holding
   only the grants its contract lists: `oaf_fleet` (aggregates); the **minting role** (mint and enqueue
   functions); `oaf_tenancy` (M2's cross-tenant definers); `oaf_crossmint` (`oaf.mint_buyer_api_key`
   only); `oaf_vault_lifecycle`, `oaf_vault_webhook`, `oaf_vault_link` (M3's); `oaf_operator_check`
   (`oaf.current_credential_is_operator`); the installation-secret reader and the purge owner of ADR 0006
   A3 (the purge owner is `BYPASSRLS` with `SELECT` on tenants only, by the Task 8A ruling, so the
   backstop check sees live tenants); `m18_link_lookup` (`BYPASSRLS`, `SELECT` on `m18_files.file_links` only — the redeem definer's owner, Ruling (2026-10-29) T9,
   replacing `m18_files_link_redeemer`); M13's `record_link_audit`
   owner; and one `<schema>_outbox_reader` and one
   `<schema>_event_jobs` role per emitting module (C53); and `oaf_vault_job_owner` (`NOLOGIN`, not
   `BYPASSRLS`; owns `m03_vault.dequeue_tenant_key_job()` only; Ruling (2026-10-29) T15). One more **login**
   role: M3's service login **`oaf_vault_service`** in `oaf-api` (T12, T15) — `LOGIN NOSUPERUSER
   NOBYPASSRLS NOCREATEDB NOCREATEROLE`, owns nothing, member of no role and with no member, `EXECUTE` only
   on `m03_vault.dequeue_tenant_key_job()` and `m03_vault.create_signup_tenant_key(uuid, bytea, text)`, never
   on `oaf.dequeue_job()` (**amended 2026-11-01:** also on A112–A119 and A122, owned by the new
   `oaf_vault_installation`; see *Amendment (2026-11-01)* at the end; **amended 2026-11-03 (security check):** six more owner roles, see *Amendment (2026-11-03)* at the end). The guard's role-attribute and membership checks
   list every one of them beside `oaf_fleet`, and check that no application role is a member of
   `oaf_maint` or of any owner role. M13's and M18's service logins (`oaf_notify`, `oaf_files`) read
   installation secrets only through the allowlisted definer (ADR 0006 A3). The data-migration role of
   *Consequences* stays normally disabled.
4. **The allowlist** (ADR 0006 A3; ADR 0020 points 2 and 3; contracts list A). Every `SECURITY DEFINER`
   function executable by an application role, or owned by a role other than `oaf_owner`, is one of:
   the functions of this ADR; `oaf.read_installation_secret(uuid)`, `oaf.enqueue_sweep_jobs()`,
   `oaf.enqueue_tenant_purge()`, `oaf.claim_tenant_purge()`, `oaf.complete_tenant_purge(uuid)` (ADR 0006
   A3); `oaf.current_credential_kind()` (executable by `oaf_app`, `oaf_worker`, `oaf_auth`) and the
   service-identity lookup over `oaf.service_identities` (`oaf.verify_service_token(text)`, ADR 0020);
   and the 144 numbered entries (count updated 2026-11-03 (security check)) plus the fourteen `<schema>.purge_tenant_rows(uuid)` definers of
   [contracts README, list A](../contracts/README.md#a-new-definer-functions-for-adr-0014s-allowlist-144),
   each with the signature, owner role and `EXECUTE` list given there and in M01 section 2. That table is
   the allowlist's text; the guard pins each entry by full signature, body, owner, `proconfig` and
   volatility against the reviewed migration of the module that writes it. The same rules hold for every
   entry: plpgsql, `SET search_path = pg_catalog`, `EXECUTE` revoked from `PUBLIC`, and **no function
   trusts a tenant argument from an application role** — a target tenant comes only from a verified row.
   The definers that do take a tenant (or tenant-identifying) argument, each callable only by a pinned
   owner role and bounded as stated: `oaf.mint_session` (checked against `oaf.memberships`);
   `oaf.mint_file_link_credential` (the link row's tenant, refused unless it equals the live issuing
   credential's tenant; executable only by the redeem definer's owner); `oaf.enqueue_event_job_row`
   (tenant read by the calling module definer from its own event row; `EXECUTE` only for the
   `<schema>_event_jobs` owners); every `<schema>.purge_tenant_rows(uuid)` and
   `oaf.purge_tenant_authority_rows(uuid)` (refused unless `oaf.tenant_purge_claimed`; maintenance role
   only); `oaf.tenant_id_tombstoned(uuid)` (a read-only lookup); **added 2026-11-01:**
   `m03_vault.rewrap_tenant_key(uuid, integer, text, text, bytea)` (A115) and the paging cursor of
   `m03_vault.master_rewrap_batch` (A114), both executable by `oaf_vault_service` only, bounded as in
   *Amendment (2026-11-01)* below. `m13_observability.record_link_audit` no
   longer takes one (Task 12 fix round 1).
5. **Authority tables and the cross-tenant rule** (C2, C28, C52, C53, C61, C62). `oaf` gains
   `tenant_links`, `support_grant_links`, `lifecycle_ops` (the verified lifecycle row: target tenant,
   op, by, txid) and `broker_tokens`; `credential_grants` gains `support_grant_id`. A definer that acts on
   another tenant takes the target from a row it verified in the current transaction, never from ctx or a
   free argument; every `oaf_tenancy` definer checks the caller's credential kind and refuses
   `delegation`, `run`, `job`, `broker`, `approval_link` and `file_link` for lifecycle, membership and
   support-grant operations (C61); `oaf.create_owner_membership(uuid)` takes a `create` lifecycle row of
   the current transaction only (C62). The one definer that accepts a lifecycle row of an **earlier**
   transaction is `m03_vault.create_signup_tenant_key` (A107; Ruling (2026-10-29) T12): only a `create`
   row by `signup` in key state `pending_key`, locked `FOR UPDATE` and consumed by setting `key_created` in
   the same transaction (a repeat returns `already_created`, T16), never for a deleted tenant, executable
   only by M3's service login; the durable job that drives it is enqueued in the sign-up transaction — or,
   for a tenant restored before its key existed, in the restore transaction (T16) — by
   `oaf.enqueue_signup_key_job` (A106, T13), and taken by `m03_vault.dequeue_tenant_key_job()` (A108, T15). **No module's definer
   reads another module's tables** (C52): each
   module's events are read through its own reader definers (C53).
6. **Tenant deletion** (ADR 0006 A6; Task 8A ruling). M2's deletion transaction removes **all** the
   tenant's `oaf.jobs` and `oaf.credentials` rows (not only queued and unexpired ones: the foreign keys
   have no `ON DELETE`), after enqueueing the purge; tenant creation refuses an id with a tombstone.
7. **Files** (ADR 0006 A1; C47, C56, C68, C72). Storage enforcement is as amended under *Storage
   (design)*: no presigned bucket URLs, links through M18, a link bound to its issuing credential and
   dying with it, the upload completed by M18's own definer under the link's own `file_link` credential.
8. **Open bug class** (ADR 0020 point 4; C8). Two rows added to the table under *The open bug class*:
   internal callees, and the broker holding many runs' credential hashes.

**Not applied here, and why:** the kernel side of item 1 (the `TenantContext.credential` literal gains
`run`, `job`, `approval_link`, `file_link`; contracts C23) is a kernel 0.2.0 release, not this document.
The support-grant delegation path under RLS and the `oaf_tenancy` pattern (ruling R21) are measured as
the first M2 task of phase 1; until that measurement, item 5 is design.

## Measured: the `oaf_tenancy` pattern and support-grant delegations (2026-10-31)

Ruling R21 and M02 OQ 4 were measured as the first M2 task of phase 1 (oaf-api
`measurements/r21_tenancy.py`; result `measurements/results/r21-2026-10-30.txt`). The run used the real
phase 1 role bootstrap and `oaf` baseline, with stand-in definers in a throwaway database. All eight
clauses **PASS**, and each of the three negative controls (`no-kind-check`, `target-from-arg`,
`grant-clause-true`) fails only its own clause:

1. a `create_buyer_tenant` stand-in owned by `oaf_tenancy`, called by `oaf_app` under a publisher session,
   writes the child under FORCE RLS and its `lifecycle_ops` row;
2. it refuses `delegation`, `run`, `job` and `approval_link` credentials;
3. a target equal to the caller's own tenant is refused;
4. a `lifecycle_ops` row from an earlier transaction is refused;
5. a support-grant delegation is minted only from an approved, unexpired grant, expiring no later than it;
6. that delegation reads the buyer's definitions through the clause below, and nothing after revoke or expiry;
7. it reads none of the buyer's secrets;
8. the guard pins every stand-in and fails when the kind check is removed.

So item 5 is **measured**, not design. The support-grant clause is
`tenant_id = (SELECT oaf.current_tenant()) AND ((SELECT oaf.current_credential_kind()) IN ('session','api_key','run') OR cardinality((SELECT oaf.current_support_grants())) > 0)`,
with the new definer `oaf.current_support_grants()` (contracts README A109).

Phase 1 obligations that follow (carried in the Task 19 issue):
- `oaf_tenancy` gets `EXECUTE` on `oaf.current_tenant()` and `oaf.current_credential_kind()`.
- `oaf_owner` holds the ADMIN option (no SET, no INHERIT) on `oaf_tenancy` and `oaf_crossmint`, and hands
  ownership over with the momentary grant inside the migration, as for `oaf_fleet` and `oaf_minting`.
- A support-grant delegation is read-only in phase 1. Writes under a `delegation` credential are refused by
  M2's definers and the app layer. A per-action database check is deferred.

## Amendment (2026-11-01): installation-scope vault writes

Maintainer decision of 2026-11-01 (oaf-api#11), specified in contracts M03 section 2, *Installation-scope
writes*, and README list A111–A122. It amends *Amendments (2026-10-29)* items 3 and 4:

- **Item 3, roles.** One more `NOLOGIN BYPASSRLS` owner role, **`oaf_vault_installation`**, owns the
  twelve `m03_vault` definers A111–A122 and nothing else, with the grants M03 lists (the installation
  tables, `UPDATE (master_key_id, wrapped_dek)` on `tenant_keys`, `INSERT` on `outbox`, `EXECUTE` on
  `oaf.current_credential_is_operator()` and `oaf.check_setup_token(text)`; no `DELETE` anywhere). M3's
  service login **`oaf_vault_service`** gains `EXECUTE` on A112–A119 and A122, and on nothing else; its
  attributes and memberships are unchanged. The guard's role checks list the new owner.
- **Item 4, the allowlist.** The twelve definers join it. Each checks its caller inside its body as well as
  by grant: M3's service login by `session_user`, an operator by `session_user = 'oaf_app'` and
  `oaf.current_credential_is_operator()`, and — for the first master key only — a valid setup token by
  `oaf.check_setup_token`. Every other caller is refused `42501`.
- **The tenant argument it adds.** A115 takes a tenant id and A114 a tenant paging cursor. The bound: only
  `oaf_vault_service` executes them; A115 changes only `master_key_id` and `wrapped_dek` of an existing row
  still on the old master key, never creates, deletes or moves a row; and the tenant-key wrap's associated
  data binds the tenant id (ADR 0016 point 2), so a key wrapped for another tenant never opens.
- **Installation-scope events** are written to `m03_vault.outbox` with a NULL tenant only by these
  bodies, through the owner's `BYPASSRLS`; the outbox policy stays the tenant wall for every application
  role.

## Amendment (2026-11-01): the API reads the tenant from the credential value

Maintainer decision of 2026-11-01 on oaf-api#12 (gap G1: the resolver had no way to learn a bearer's tenant,
since `oaf_app` cannot read `oaf.credentials`). Specified in contracts M01 section 2, *Bearer value
format*, and README C73.

- **Every credential value names its tenant**: `<kind prefix>_ten_<tenant hex>_<secret>`, with `oafs`,
  `oafk`, `oafr`, `oafd`, `oafj`, `oafa`, `oafl` for `session`, `api_key`, `run`, `delegation`, `job`,
  `approval_link`, `file_link`; the tenant part is the row's `tenant_id` (for a delegation, the buyer).
- **Decision 2 keeps two independent resolutions.** The API's is the tenant part, read by `resolve(request)`
  into `app.tenant_id`; the database's is the hash, `app.credential_hash` = sha256 of the **whole** value,
  looked up by `oaf.current_tenant()`, which returns a tenant only when that live row has that tenant. A
  forged or mistyped tenant part gives NULL — zero rows — exactly like `nc-plain-setting`'s forged
  setting, so the measured controls (`derived.forged_tenant_setting`, `derived.wrong_credential`) still
  describe the property. The tenant part is never trusted alone and no definer reads it; no hash-to-tenant
  lookup definer is added. The residual stays as measured: a value that is wholly B's acts as B.
- **Refusals carry no oracle:** a malformed value, a wrong tenant part, an unknown, revoked or expired
  hash, and a kind other than the prefix's all answer the same 401 `auth.unauthenticated`.
- **Minting:** a definer that builds a value takes the tenant part from the row it inserts; where M1's
  code builds the value and passes the hash (`oaf.mint_session`, `oaf.mint_api_key`, the delegation
  mints), a tenant part that disagrees with the row makes a credential that never resolves — the defect
  fails closed. The rule that a credential's tenant comes from database state, never a free argument, is
  unchanged.
- **Not tenant-bound:** refresh tokens (ADR 0009 point 2), setup tokens, service tokens (ADR 0020) and
  broker tokens carry no tenant part, keep their own lookups and never resolve as a platform credential.

## Amendment (2026-11-03): owner roles of the run-ahead definers (security check)

From the security check on OpenAgenticFramework#149, ruled 2026-11-03 (security check); specified in contracts M01 section 1, M10
section 1 and README list A127–A144. It amends *Amendments (2026-10-29)* items 3 and 4:

- **Item 3, roles.** Six more `NOLOGIN` owner roles, each owning only the functions named and holding only
  the grants its contract lists, column-limited wherever the statements allow (`DELETE` has no column form, and an `INSERT` that
  writes every column of the row is table-wide by nature); no login and no application role is a member of any of them:
  - **`oaf_setup_writer`** (`NOBYPASSRLS`): A131, A132; executes `oaf.check_setup_token(text, text)`,
    `oaf.consume_setup_token(text, text)` and `oaf.revoke_all_sessions(uuid)`.
  - **`oaf_key_revoker`** (`NOBYPASSRLS`): A130, which enforces the admin role itself.
  - **`oaf_auth_settings_writer`** (`NOBYPASSRLS`): A133, A134; no privilege on any `m03_vault` table, it
    calls M3's predicate A142 instead.
  - **`oaf_invitation_accept`** (**`BYPASSRLS`**): A137, A138; executable by `oaf_auth` only.
  - **`oaf_profile_owner`** (`NOBYPASSRLS`): A139, A140.
  - **`oaf_egress_writer`** (`NOBYPASSRLS`): M10's A143, A144; executable by `oaf_worker` only.

  The installation-secret reader also owns A142 and gains `EXECUTE` on `oaf.current_credential_is_operator()`
  for it. The guard's role-attribute checks assert `NOLOGIN NOBYPASSRLS` for the five and list
  `oaf_invitation_accept` beside `oaf_fleet`; its membership checks cover all six. rules.md 15 carries the
  same list, so the guard reads one list.
- **Item 4, the allowlist.** A127–A144 join it (144 numbered entries). The definers of the six roles
  above and A142 check their caller inside the body as well as by grant, and none of them reads a table of
  another module (the `oaf.*` authority tables, M2's `oaf.tenant_links` among them, are read under their
  own rules).
- **The `BYPASSRLS` bound.** `oaf_invitation_accept`'s verified-row check is the only layer, so its grants are
  limited to the columns its statements read and write, every row it writes carries the verified
  invitation's tenant, and a two-tenant negative control (M01 section 7) shows another tenant's invitation
  and rows are untouched.

