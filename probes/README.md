# Probes

Short scripts that check one claim about a place we deploy to, before a design depends on it.
Each prints one `PASS` or `FAIL` line per check and exits non-zero on any `FAIL`. Results go in
`results/` and are quoted in the ADR that relies on them.

## `managed-postgres.sh`

Question (ADR 0012, ADR 0014): can a Postgres whose admin login is **not** a superuser hold the roles
the tenant wall needs? Managed services, DigitalOcean included, never hand out a superuser.

| mode | command | cost |
|---|---|---|
| local, run first | `./probes/managed-postgres.sh` | none: `postgres:16` in docker, admin `doadmin` with `NOSUPERUSER CREATEROLE CREATEDB REPLICATION BYPASSRLS` |
| negative control | `PROBE_FORCE_FAIL=bypassrls ./probes/managed-postgres.sh` | as local; `roles.bypassrls_role` must be the only `FAIL` |
| DigitalOcean | `PROBE_TARGET=do ./probes/managed-postgres.sh` | the smallest managed Postgres 16, billed hourly, destroyed on every exit path; needs `doctl` signed in |

The local admin's attributes are our assumption about DigitalOcean's `doadmin`. The DigitalOcean run
prints the real ones on its `INFO` line, so the two can be compared.

What it checks, as the admin: login and `NOLOGIN` roles; a `BYPASSRLS` role (`oaf_fleet`);
`NOBYPASSRLS` on an app login; a `SECURITY DEFINER` function owned by a non-superuser; `FORCE ROW
LEVEL SECURITY` filtering an app login; `TEMP` and database rights revoked from `PUBLIC`; an
`oaf_maint` login that can dump, restore into a new database and rename it. Then it runs the
tenant-isolation spike (`measure.py --candidate rls --setup correct`, in the maintainers' private notes, not published) with
the admin in place of the superuser.

Two install steps differ from a superuser install, both found by the local run:

1. Postgres 16 lets an admin make a role own a database or object only if the admin can `SET ROLE`
   to it. The suite runs with `createrole_self_grant=set,inherit`, which grants that on every role
   the admin creates.
2. An object can be handed only to a role with `CREATE` on its schema. The spike grants `CREATE` on
   `oaf` to `oaf_fleet` for the one `ALTER FUNCTION … OWNER TO oaf_fleet` and revokes it right after.
