# ADR 0010: Database access and migrations

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): point 7a's amendment to ADR 0014 (six login roles, with `oaf_maint`) is applied in ADR 0014; the
> full role roster is in ADR 0014's *Amendments*, item 3, and the architecture document's *Storage*.
>
> **Amended 2026-11-01 (runtime licence allowlist, `scripts/licences/allowlist.txt`):** MIT-0 allowed, ruled 2026-11-01; e.g. cffi via cryptography.

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)** (phase 0, 2026-10-29; revised 2026-10-29 in fix rounds 1–4). Settled without a spike; the data path it chooses is the one ADR 0014
measured.

## Question

How does Python code in the `oaf-…` services talk to Postgres 16, and how is the schema changed, given
ADR 0014's roles (a migration owner, `NOBYPASSRLS` application roles, definer functions, the coverage
guard as a CI check), several repositories each owning modules' tables, migrations that run
automatically on start, several replicas starting at once, and a pre-upgrade dry run?

## Design constraints

Section 12 has no line for this question; the plan added it. The design lines it must satisfy:

> **Fixed module edges.** The platform is cut into the modules below. Each one owns its data; no
> module reads or writes another module's tables or storage. (8)

> **Before upgrading**, a check runs against the real install: migrations in a dry run, and every
> published agent, workflow and installation checked for compatibility with the new version. (6.15)

> **A backup is taken automatically** right before the upgrade; migrations then run on start. (6.15)

> **Rolling back** is one action that restores that backup and the previous image. (Code downgrades
> across migrations are still not supported; the backup is the way back.) (6.15)

From ADR 0014: the migration role owns every table and runs every migration; `oaf_app`, `oaf_worker`
and `oaf_auth` own nothing; every transaction's first statement sets the scope with
`set_config(..., true)`; the manifest guard and the isolation suite are required CI checks; data
migrations across tenants need a separate, normally disabled `BYPASSRLS` role.

## Options considered

1. **SQLAlchemy 2 (async) + Alembic** (both MIT). The most used Python pairing; async engine and Core
   are mature; Alembic supports several version tables, branch labels, offline SQL output and
   `op.execute` for hand-written SQL. Autogenerate does not understand RLS policies, grants or
   functions, so those are hand-written anyway. ADR 0014 measured SQLAlchemy 2.0.36 async with
   psycopg 3.2.3; the earlier product uses SQLAlchemy async, asyncpg and Alembic (27 migrations), so the team
   knows it.
2. **SQLModel** (MIT). A thin layer over SQLAlchemy and Pydantic. It adds one more maintainer
   dependency between us and SQLAlchemy, its async and relationship support trail SQLAlchemy's, and it
   mixes API models with table models, which works against contracts living in `oaf-kernel`. It still
   needs Alembic.
3. **Raw SQL over a driver + a SQL-file migration tool** (e.g. numbered `.sql` files with a small
   runner). Nothing hides the SQL, which suits RLS and definer functions. But every module rewrites
   query building, typing and pooling, and the tools in this class are smaller projects with less
   multi-branch support.

Drivers: **psycopg 3** (LGPL-3.0, compatible with Apache-2.0) or **asyncpg** (Apache-2.0). ADR 0014's
measured path used psycopg; ADR 0015's listener spike used asyncpg.

## Decision

**SQLAlchemy 2 async (Core first, ORM allowed) over psycopg 3, with Alembic; one database, one schema
per module, migrations run by a separate one-shot migrate step that holds the owner login and nothing
else does.**

1. **Access.** Every module opens transactions only through one kernel helper,
   `scoped_transaction(ctx)`, whose first statement sets `app.credential_hash` and `app.tenant_id`
   (ADR 0014). A lint forbids `set_config('app.` and bare `session.begin()` elsewhere. The ORM may be
   used for mapping; queries that the policy cost matters for (ADR 0014: about 30 µs per statement)
   are batched.
2. **One schema per module** (`m01_identity`, `m09_orchestrator`, …) plus `oaf`, the authority schema
   of ADR 0014 (credentials, memberships, jobs, definer functions), owned by M1 in `oaf-api`. **No
   foreign key crosses a module schema**, because module edges are contracts (8): a module's tables
   change on its own release cycle and another module may not depend on their shape. This is **not**
   a promise that a module can move to its own database: ADR 0014's wall needs `oaf.current_tenant()`
   and the credential rows in the same database as every tenant table, so splitting the database would
   need a redesign of 0014. Inside a module, foreign keys are composite `(tenant_id, id)` (ADR 0014).
   - **A cross-module dependency that must block deletion is modelled inside the owning module, never
     as a cross-module foreign key.** The case that forced this rule: ADR 0016's tenant-key rotation is
     safe because `secrets` → `tenant_keys` is `ON DELETE RESTRICT`, and ADR 0006 wraps M18's file keys
     under the tenant key. So **M3 owns the wrapped file keys** in its own schema, with the same
     `ON DELETE RESTRICT` foreign key to `tenant_keys` inside M3; M18 stores only a key handle and asks
     M3 to wrap and unwrap through M3's contract. Any later case follows the same shape: the module whose
     row must not disappear owns the dependent row, and the other module holds a handle.
   - **How edges are enforced.** All services share ADR 0014's roles (`oaf_app`, `oaf_worker`,
     `oaf_auth`); one database role per repository is **not** chosen, because it multiplies the roles
     the 0014 guard must pin and would not stop two modules inside `oaf-api` from reaching each other.
     So edges are enforced by a lint (a module's queries and migrations name only its own schema and
     `oaf`'s allowlisted functions), by review, and by a **schema-level test**, `test_module_edges`, run
     on a fully migrated database in CI: it fails on any foreign key, view or function body whose
     dependencies (`pg_constraint`, `pg_depend`) cross from one module schema into another.
3. **Each repository owns its modules' migrations**, shipped as package data, with **one Alembic
   version table per module** in that module's schema. Policies, grants and definer functions are
   hand-written `op.execute` SQL; the 0014 guard parses expected function bodies from this migration
   text. Autogenerate may draft table changes; a person reviews every migration.
4. **The migrate step.** A one-shot command, `oaf-migrate`, in each service image, run with the
   **owner login**:
   - on `docker compose up`: one `migrate` service per repository, chained with
     `depends_on: condition: service_completed_successfully`, `oaf-api`'s first (it owns `oaf`); every
     long-running service depends on the last one;
   - on Kubernetes: a Helm pre-install and pre-upgrade hook Job, never an init container on each
     replica.
   The owner login is mounted only into that step. API, worker and authentication processes never see
   it, which keeps it off every request path as ADR 0014 requires.
5. **Locking.** Even with one migrate step, two can run (a retried Job, an operator running it by
   hand). Each module's upgrade runs under `pg_advisory_lock(hashtext('oaf-migrate:<module>'))` on a
   dedicated session. Session-level advisory locks need a **direct connection to Postgres**, never one
   through PgBouncer in transaction mode (the lock would be held by whichever client next got that
   server connection); the migrate step always connects directly. The second runner waits, then finds the version table at head and exits. Each
   migration runs in its own transaction with `lock_timeout = 5s`, so a migration that cannot get its
   table lock fails loudly instead of stalling live traffic. `CREATE INDEX CONCURRENTLY` and other
   non-transactional steps go in their own autocommit block.
6. **The guard at start, not only in CI.** After upgrading, the migrate step runs ADR 0014's coverage
   guard against the live database. A failure stops the start, because every service depends on the
   migrate step. An out-of-band change to a policy or definer function is caught at the next start.
7. **Bootstrap.** Roles (`oaf_owner`, `oaf_app`, `oaf_worker`, `oaf_auth`, `oaf_fleet`, the minting
   role, and a `NOLOGIN BYPASSRLS` role for approved cross-tenant data migrations) are created once by
   `oaf-migrate bootstrap` with the Postgres superuser on first boot. Their passwords are generated
   and written to the install's secrets volume, each login readable only by the service that uses it;
   nobody edits a file. **The superuser credential is used only for bootstrap and discarded after
   it**: on the compose install, the generated superuser password is not kept on the secrets volume
   and the bundled Postgres's superuser is reachable only by local socket for recovery; on a managed
   Postgres, the provider's admin credential is entered once at bootstrap and not stored.

   **The container log is how the operator receives the `oaf_maint` password** (decided 2026-12-25).
   `oaf-migrate bootstrap` prints it once and stores it nowhere, because any file holding it would be
   a lasting copy of the most powerful credential in the install. The log is that copy only until the
   container is removed, so the install guide tells the operator to remove it once the password is
   kept. A log collector on the host can still have taken a copy, and the guide says that too.
7a. **The maintenance role, `oaf_maint`, performs backup, restore, the dry run and rollback.** It is
   created at bootstrap:
   - **attributes:** `LOGIN NOSUPERUSER CREATEDB BYPASSRLS NOCREATEROLE`. `BYPASSRLS` is needed because
     every tenant table is under FORCE: a dump or restore by a role subject to RLS would read or write
     no tenant rows. `CREATEDB` lets it create the scratch and restore databases.
   - **memberships:** member of `oaf_owner`, `oaf_fleet` and the minting role (the roles that own
     objects), so a restore can recreate objects with their original owners; member of no application
     role, and no application role is a member of it.
   - **grants:** it owns the platform's database objects at the database level (the `oaf` database
     and every `oaf_dryrun_*` and `oaf_restore_*` database it creates), and holds `CONNECT` on them;
     it is granted nothing on any application path.
   - **where its credential lives:** **held by the operator, not stored by the app.** No `oaf-…`
     service, the migrate step included, can read it; it is not on the install's secrets volume. The
     operator supplies it to M17's `backup`, `restore`, `upgrade-check`, `upgrade`, `rollback`,
     `restore-drill` and `setup-link` commands at run time (prompt or an environment variable of
     that one command). A scheduled backup keeps it in the operator's own scheduler (host crontab
     or a Kubernetes Secret the operator creates for that one Job), outside every service's reach.
7b. **First boot is the one operator command that runs unattended, and it has a login of its own,
    `oaf_firstboot`** (added 2026-11-05; oaf-api#133, which measured the problem and built it).
    `oaf-admin first-boot` runs as a one-shot **inside the install** -- `docker compose up` with no
    edits has to reach the setup screens -- so it cannot be given the credential of 7a, and this
    ADR previously named no login for it while the grants it needs named only `oaf_maint`.
    - **what it may do:** exactly two things, and **both only while
      `m17_setup.setup_state.completed_at` is NULL**: register a service identity, through a
      definer of M17's own that wraps M1's writer (ADR 0020 point 3), and mint a **`first_run`**
      setup link. Nothing else: no membership, no ownership, no privilege on any table in any
      schema, `NOBYPASSRLS`, and no `CREATE` or `TEMP` on the database.
    - **the registration is gated, and the first version of this was not.** It granted M1's
      `oaf.register_service_identity` **directly**, which has no time condition, and justified it
      as "re-registering the hash a service already holds changes nothing". That is the wrong
      threat: an attacker registers the hash of a token **of their own choosing** for an admitted
      service, and because registration keeps two hashes live for the rotation overlap of ADR 0020
      point 3, the legitimate service keeps working beside the forged credential. So M1's function
      keeps exactly the grantees it had, and first boot reaches it only through the wrapper.
    - **why that is safe to put on the secrets volume**, which is the whole question: judge every
      credential there by *what it can do if the volume leaks on a running installation*. This one
      reaches **no data and no authority** — both functions refuse once setup is finished. The
      authority is **time-bounded**, not merely small.
    - **not "nothing at all"**, which is the sentence a later change would lean on: any Postgres
      login may **change its own password** (which locks the install's own first boot out and gains
      the holder nothing), and `pg_catalog` is readable by `PUBLIC`, so role, database and table
      **names** are visible. Neither reaches a row of anybody's data.
    - **why the gate is in the database.** It is enforced in both definers, in SQL. A check in the
      command would be a comment: whoever holds the password can call the function directly.
    - **and why a finished install still starts.** The install runs first boot as a one-shot every
      service waits on, so a finished installation calls both functions again on every `up`. They
      **answer** in that state rather than refusing, having written nothing; a refusal would end
      the one-shot non-zero and nothing in the install would start. The one case that fails is a
      token file that had to be **created** on a finished install -- a service added to a running
      one -- because no credential on the volume can register its hash, so it is said rather than
      left to appear as a 401.
    - **and why `setup-link` is not this login's.** After the finish the link it prints is a
      **recovery** link, whose holder resets the installation operator's password and forces
      two-factor re-enrolment (M17 section 2b). That is a takeover path, so it stays in 7a's hands
      and is listed there.
    - **neither `oaf_maint` nor `oaf_owner` could take this role.** The first by 7a above, the
      second because it can replace any definer and the install keeps its login in the migrate step
      alone — widening the most privileged login to avoid a migration is the wrong trade.
   - **rollback:** services stopped; restore the pre-upgrade backup into a new database
     `oaf_restore_<timestamp>`; **reapply the database-level state a dump does not carry with the
     tables**: `CONNECT` grants to each login role, the revocation of database privileges and `TEMP`
     from `PUBLIC` (ADR 0014), every `ALTER DATABASE … SET` setting, and every
     `ALTER ROLE … IN DATABASE … SET` setting; run the guard on it; swap
     database names; start the previous image. The replaced database is kept until the operator drops
     it. The dry run's scratch database gets the same reapplication, so the guard sees what production
     would.
   - **Blast radius, stated plainly:** `oaf_maint` can read and write every tenant's rows and, through
     its membership of `oaf_owner`, alter policies and replace definer functions — a full data
     compromise short of superuser. That is why its credential is operator-held (above). **On
     Kubernetes**, the Secret holding it for a scheduled backup **must** live in a **separate
     namespace** from the `oaf-…` services (Kubernetes RBAC only grants, it has no deny, so a shared
     namespace is not acceptable). In that namespace no `oaf-…` service account is granted `get`,
     `list` or `watch` on Secrets, nor `create` on pods or workloads (which would let it mount the
     Secret).
   - **Amendment to ADR 0014** (applied 2026-10-29 in ADR 0014): **0014's five roles become
     six**, adding `oaf_maint` with the attributes, memberships and credential rule above; 0014's guard
     checks that no application role is a member of it and that it is a member of no application
     role.
8. **Pre-upgrade dry run (6.15).** Migrations are never "tried and rolled back" on the live database:
   that takes the same table locks as the real thing and can stall the install. Instead the
   pre-upgrade check, run as `oaf_maint` (point 7a), restores **the automatic pre-upgrade backup just
   taken** (the one a rollback would
   restore, so the dry run also proves that backup restores) into a scratch database on the same server
   (`oaf_dryrun_<timestamp>`), runs the new release's `oaf-migrate` against it for real, runs the
   guard and `test_module_edges`, reports duration and any failure, and drops the scratch database.
   Alembic's offline SQL is also shown to the operator.
   - **Cost, not measured:** about twice the database's disk while the scratch copy exists, and the
     time of a restore plus the migrations. Before starting, the check verifies free space on the
     database volume (at least the database's size plus a margin) and refuses with a clear message if
     it is short.
   - **The scratch database is always dropped**: on success, on failure and on interruption (a
     `finally` step), and every migrate step drops any leftover `oaf_dryrun_*` database it finds.
9. **Upgrades with replicas.** On one machine, upgrade is stop → backup → migrate → start; a short
   outage is accepted. On Kubernetes, a release's migrations must be **expand-only** (add tables,
   nullable columns, new functions), so the previous release's pods keep working during a rolling
   deploy; contract steps (drops, renames, `NOT NULL`) ship one release later. ADR 0021's integration
   suite checks this by running the previous release's contract tests against the new schema.
10. **Data migrations across tenants** run under the approved `BYPASSRLS` role, only inside a
    migration file, and the review checklist flags every use. FORCE is never turned off.

## How the decision meets each constraint

| Constraint | How |
|---|---|
| Each module owns its data; no module reads another's tables | Schema per module, per-module version table, no cross-schema foreign keys, dependencies that block deletion owned by one module, lint plus `test_module_edges` (points 2, 3) |
| Migrations in a dry run before upgrading | Restore the backup into a scratch database, migrate it, run the guard (point 8) |
| Backup before upgrade, migrations run on start | The migrate step runs before every service on each start (point 4); backup is M17's step before it |
| Rollback restores backup and previous image; no code downgrades | No down-migrations are written; rollback is restore (point 9) |
| ADR 0014: owner role runs migrations, app roles own nothing | Only the migrate step holds the owner login (point 4) |
| ADR 0014: guard as a required CI check | Kept, and also run after every live migration (point 6) |
| Several replicas starting at once | One migrate step per deploy, plus advisory locks per module (points 4, 5) |

## What this does not settle

- **Driver for the `LISTEN` connection.** The data path is psycopg 3 (decided above). ADR 0015's single
  listener connection was measured on asyncpg; whether it moves to psycopg is a **phase 1 decision,
  owner M9**.
- PgBouncer transaction pooling for the request path (ADR 0014 lists it as not measured); the migrate
  step and the listener connect directly either way.
- How a managed Postgres (DigitalOcean) lets us create the bootstrap roles, `BYPASSRLS` in particular;
  see ADR 0012.
- Phase 1 sets the advisory-lock key scheme and the review checklist text.

## Consequences

- **`oaf-kernel`:** `scoped_transaction`, the `oaf-migrate` runner (lock, per-module version table,
  guard call), the lint rules.
- **Every service repository:** a `migrations/` package per module; a `migrate` service in
  `compose.yaml` and a hook Job in the chart.
- **`oaf-api` (M1):** owns the `oaf` schema and its migrations, which run first.
- **M3 and M18:** M3's schema holds the wrapped file keys with `ON DELETE RESTRICT` to `tenant_keys`;
  M18 keeps key handles and calls M3's wrap and unwrap operations (aligned with ADR 0006).
- **M17:** bootstrap, the scratch-database dry run, and the backup before migrate.
- **Glue repository:** `compose.yaml` gains the chained migrate services; ADR 0021's suite gains the
  previous-release compatibility run.
