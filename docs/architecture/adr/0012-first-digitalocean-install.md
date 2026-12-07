# ADR 0012: First DigitalOcean install timing

## Status

**Proposed — undecided: the spend is an open decision** (phase 0, 2026-10-29; revised 2026-10-29 in fix rounds 1 and 2). The timing (first real install during phase 6, task 4) and the install format (a Helm chart) are recommended here; **whether to spend on the phase 1 managed-Postgres probe, the late phase 5 cluster probe and the phase 6 standing cluster is a spending decision** and is not taken. If the probes are declined, option 2 stands, with the managed-Postgres question carried as a phase 6 risk (Decision).

**Managed-Postgres probe: PASS** (2026-10-29, Phase 1 Task 1, `probes/managed-postgres.sh`). The
spend was approved on 2026-10-29, on condition that a local run passed first. DigitalOcean's managed
Postgres 16 (`db-s-1vcpu-1gb`, one node, destroyed after the run) gives an admin `doadmin` that is
`super=f createrole=t createdb=t replication=t bypassrls=t`. As that admin, every role the tenant wall
needs could be made and behaves as designed: login and `NOLOGIN` roles, a `BYPASSRLS` role
(`oaf_fleet`), `NOBYPASSRLS` app logins, `SECURITY DEFINER` functions owned by a non-superuser, `FORCE
ROW LEVEL SECURITY` filtering an app login, `TEMP` revoked from `PUBLIC`, and an `oaf_maint` login
that dumps, restores and renames a database. The tenant-isolation spike's `rls` candidate passes there
too (38 checks, 0 failed; the overhead benchmark is skipped because over the internet it measures
network delay). Two install steps differ from a superuser install and Task 5 must carry them: the
admin needs `SET` on every role it makes own something (`createrole_self_grant = 'set, inherit'`), and handing an object to `oaf_fleet` needs a momentary
`CREATE` on its schema. Results: `probes/results/2026-10-29-managed-postgres-{do,local,local-nc-bypassrls}.txt`.
So the managed service stays the plan for phase 6; it is no longer a carried risk.

## Question

When does the platform first run on Kubernetes on DigitalOcean: before phase 6, or during phase 6 as
the phase 6 plan has it (task 4, "after the cost is approved")? And what does that install use
(Helm chart or an equivalent; the phase 6 plan leaves that to this ADR)?

## Must satisfy (verbatim)

From design section 12, "First DigitalOcean install timing":

> Before or during phase 6

Related design lines:

> **Decided:** every agent run and workflow run executes in its own box; the runner is swappable:
> Docker on AInvirion's machines first, then Kubernetes on DigitalOcean (6.10)

> **Kubernetes (hosted):** a Helm chart (or equivalent) in phase 2 or later; **Phase 0** decides when
> the first DigitalOcean install happens. (6.15)

> **The control plane runs on AInvirion's own machines first**, so a merge is not a production deploy
> during the build phases. (11)

## Options considered

1. **Before phase 6** — a standing DigitalOcean Kubernetes (DOKS) install from phase 2 onward.
   - For: Kubernetes-specific failures surface early, while the code that causes them is fresh. The
     merged ADRs list several things measured only with Docker on one machine: the per-run
     NetworkPolicy, DNS rule and encrypted box→broker hop (ADR 0019), event delivery across pods and
     PgBouncer (ADRs 0014, 0015), and the KMS adapter of the vault (ADR 0016).
   - Against: the Kubernetes runner backend is phase 6 work, so a phase 2 cluster would run the
     control plane but not boxes, which is the part most worth testing. A standing cluster, managed
     database, Spaces bucket and load balancer cost money every month for phases 2–5, and every
     merge to a deploying branch becomes a production-like deploy, which design call 11 avoids. It
     pulls infrastructure into milestones whose exit checks do not need it.
2. **During phase 6** (the plan as written) — the first install is phase 6 task 4, after the
   Kubernetes backend, once the monthly cost is approved.
   - For: spends nothing until the platform has something to host; one install, built once, against
     a finished runner interface (phase 2 makes it backend-neutral, with a fake remote backend).
   - Against: everything above is discovered late, at the end of the longest phase. One of those
     findings could reach back into phase 1: **whether DigitalOcean's managed Postgres lets us create
     the roles ADR 0014 depends on** — a `BYPASSRLS` role (`oaf_fleet`), `NOBYPASSRLS` application
     logins, `SECURITY DEFINER` functions owned by a non-superuser, and `FORCE ROW LEVEL SECURITY`.
     Managed Postgres services restrict superuser rights; I do not know DigitalOcean's limits here and
     have not checked them.
3. **During phase 6, plus two short, disposable probes earlier** (recommended). No standing install
   before phase 6. Instead:
   - **Phase 1, managed-Postgres probe — the first phase 1 task**, before any module builds on
     ADR 0014's roles: create the smallest DigitalOcean managed Postgres 16; check whether its admin
     user can do what `oaf-migrate bootstrap` needs (ADR 0010 point 7) without being a true
     superuser — create the login and `NOLOGIN` roles, create a `BYPASSRLS` role (`oaf_fleet`), set
     `NOBYPASSRLS` on the application logins, own `SECURITY DEFINER` functions as a non-superuser,
     `FORCE ROW LEVEL SECURITY`, revoke `TEMP` and database privileges from `PUBLIC`, and create
     ADR 0010's `oaf_maint` (`CREATEDB`, `BYPASSRLS`, membership in the owner roles) and use it to dump,
     restore into a new database and rename databases; then run ADR
     0014's guard and isolation suite against it; record the result; destroy it the same day. Hours of
     runtime.
   - **Phase 5, cluster probe:** a disposable DOKS cluster for a day, running the phase 2 isolation
     tests (box cannot reach the database or another tenant's box) and the broker tests (ADR 0019,
     decision item 4) with plain pods, then destroyed. This de-risks phase 6 task 4 without
     owning a cluster for months.

## Decision

**Recommend option 3: the first real install happens during phase 6 (task 4), preceded by a
managed-Postgres probe in phase 1 and a one-day cluster probe late in phase 5.** Both probes are
created and destroyed in the same working day, by a script in the glue repository, and leave a
written result in the phase's ADR or issue.

**A spending decision** settles whether to spend on the probes and, in phase 6, on the standing cluster. Prices are
not quoted here: I have not checked current DigitalOcean pricing, and the shape (node count, database
size) is fixed in phase 6 task 4. If the probes are declined, option 2 stands as planned, with the
managed-Postgres question carried as a known phase 6 risk.

**Install format: a Helm chart** in the glue repository, generated values pinned from `release.yaml`
(ADR 0021). Considered: Kustomize overlays (no templating, but no packaged releases or hooks) and raw
manifests (simplest, no upgrade hooks). The chart's pre-upgrade hook is what runs the migrate Job of
ADR 0010, so Helm's hooks are the deciding reason. Helm is Apache-2.0. Postgres on DigitalOcean is the
managed service unless the phase 1 probe shows it cannot hold ADR 0014's roles; then Postgres runs in
the cluster as a StatefulSet, and backup and restore (6.15) cover it.

## How the decision meets the clause

| Clause | How |
|---|---|
| Before or during phase 6 | The first install is during phase 6 (task 4); the probes before it are tests, not installs, and are destroyed the same day |
| Docker first, then Kubernetes on DigitalOcean (6.10) | Docker on AInvirion's machines through phase 5; Kubernetes on DigitalOcean from phase 6 |
| Helm chart or equivalent (6.15) | Helm chart, chosen for its upgrade hooks |
| A merge is not a production deploy during the build phases (11) | No standing hosted install exists before phase 6 |

## What this does not settle

- The cluster shape, region, managed database size and monthly cost (phase 6 task 4).
- Whether the hosted version keeps the vault master key in DigitalOcean's key management or elsewhere
  (ADR 0016 assumes a KMS; which one is a hosted-version decision).
- Object storage on Spaces is assumed S3-compatible per section 12; the storage ADR decides the
  adapter.
- `fleet/deployments.md` lists AInvirion's DigitalOcean apps; the new cluster must be added when it
  exists, so "merge deploys" is visible for this repository too.

## Consequences

- **M17, glue repository:** the Helm chart (phase 6), a `probes/` script that creates, tests and
  destroys the managed database (phase 1) and the cluster (phase 5).
- **M1:** the phase 1 probe result can change ADR 0014's role plan; a negative result is a design
  change and goes back through review.
- **M10:** the phase 5 probe runs the phase 2 isolation tests unchanged against plain pods, so the
  Kubernetes backend in phase 6 starts from known NetworkPolicy and DNS behaviour.
- **Plans:** phase 1 and phase 5 each gain one small, cost-gated task, labelled `area:infra`.
