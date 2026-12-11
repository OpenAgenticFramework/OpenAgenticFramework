# What the install runs

`docker compose up` starts every service below from the images `release.yaml` pins by digest. You
edit no file: every setting has a working default ([Install, Settings](install.md#settings)). This
page is the list an operator needs to read logs, plan backups and decide what to watch.

## Long-running services

| Service | What it does | Login | Listens on |
|---|---|---|---|
| `postgres` | The database | its own superuser | `internal` only |
| `api` | The public API and its gateway; the vault (master keys); stored files | `oaf_app`; `oaf_admission` for the admission cache to read sign-in and workspace events | **published**: `${OAF_API_PORT:-8000}` |
| `api-internal` | The API's internal listener, called by the other services; serves a box's tool packages from the stored files | `oaf_app`; `oaf_admission`, as on `api` | `internal` :9000 |
| `auth` | Sign-in, sessions and refresh | `oaf_auth` | `internal` :8001 |
| `worker` | The module event consumers | `oaf_worker` | none |
| `sweeper` | Scheduled jobs: grace-end purge, key rotation, rate-limit sweep | `oaf_sweeper` | none |
| `files-maintenance` | Once an hour (`OAF_FILES_MAINTENANCE_INTERVAL_S`): a purged workspace's stored files, the installation's orphaned objects, purge health | `oaf_files_maintenance` | none |
| `orchestrator` | The run API (`/v1/runs`, forwarded by the gateway) and its internal listener | `oaf_app` | `internal` :8003 and :9000 |
| `orchestrator-worker` (**two**) | Claims runs, starts each box through the runner, drives the run to its end | `oaf_worker` | none |
| `triggers` | Triggers: the trigger API (`/v1/triggers`) and webhook ingress (`/v1/hooks/<token>`), both forwarded by the gateway, and its internal listener | `oaf_app`; `oaf_worker` for a webhook's no-credential steps and to read workspace lifecycle events; `oaf_triggers_worker` for the schedule loop; `oaf_triggers_maintenance` to apply a workspace's suspension, reactivation, deletion or restore to its triggers | `internal` :8004 and :9000 |
| `orchestrator-consumers` | Applies a workspace's suspension, reactivation, deletion or restore to its runs | `oaf_worker` to read, `oaf_orchestrator_consumers` to apply | none |
| `runner` | Starts and stops sealed boxes; the egress allowlist; the isolation check; the box sweeper; stops a suspended workspace's boxes | `oaf_worker`, and `oaf_runner_maintenance` for its maintenance jobs | `internal` :8002 and :9000, on its fixed address |
| `broker` | Adds the provider key to a box's calls on the way out; the box's only route to the API | `oaf_worker` | `internal` :8090 (control), and per run on that run's network |
| `ui` | The web interface | none | **published**: `${OAF_UI_PORT:-8080}` |

**In the default install only `api` and `ui` publish a port.** Two profiles add a publisher: `tls` adds `caddy` on 80 and 443, and `inbound-email` adds `triggers-smtp`. Every other listener is on the `internal` network, which has no
route out. `api`, `runner` and `broker` are also on `edge`, the network with a route out: the API to
send mail and test providers, the runner and the broker to reach upstreams the egress allowlist
admits.

A webhook's sender reaches it through the API's published port, at the address the trigger shows
(`/v1/hooks/<token>` under `OAF_API_PUBLIC_ORIGIN`); `triggers` itself is never reachable from
outside. In this release a webhook authenticates with a header key (`OAF-Webhook-Key`); creating
a webhook with a signing secret fails until the vault's operations for signing secrets ship.

### Why two run workers

A worker claims one run and drives it to the end, so **the number of workers is the number of runs
this install can have going at once.** With one worker, a single long-running agent — an assistant
session, which lives as long as somebody is building with it — occupies the install, and everything
else waits. That is not a queue being slow: a knowledge source added while an assistant session is
open stays *pending* and the screen eventually says it never became ready, because the short
ingestion run behind it was never started.

The platform itself allows ten runs per workspace at once, so this was only ever a deployment
setting. The default is now two: one long-running session can hold a worker while short work keeps
moving.

**Raise it if your people work in parallel.** Two long assistant sessions fill both workers and the
symptom comes back, so size this against how many of your people build at the same time:

```
# compose.yaml, service orchestrator-worker
    deploy:
      replicas: 4
```

Each worker is a container of the same image with no port and no listener, so the cost of another
one is memory and whatever its runs do. Nothing else needs changing, and two workers cannot pick up
the same queued run — the claim is made in the database, and only one of them wins it.

## One-shot steps

They run in this order on every `up` and exit; a later `up` finds the work done and changes nothing.

1. `secrets-init`: generates the database superuser password (once) and prepares the password, token
   and file volumes for the services' user.
2. `bootstrap`: creates the roles and the database, and writes one password file per login. On the
   first start only it prints the `oaf_maint` password ([Install](install.md#keep-the-maintenance-password-now)).
3. `migrate-api`, then `migrate-runner`, then `migrate-orchestrator`, then `migrate-triggers`: each
   module's migrations.
4. `first-boot`: one service token per calling service, and the setup link.
5. `pull-engines-minimal`, `pull-box-diagnostic`, `pull-box-ingestion`, `pull-box-workflow`,
   `pull-runner-check`: put the box images in the local engine and check each one. A box is started
   by the runner, which pulls nothing, so these are what make the images present: the minimal
   engine's image, the diagnostic image (what a diagnostic run's box runs), the knowledge ingestion
   image (what a `knowledge_ingestion` system run's box runs), the workflow box image (what every
   data, code and tool node of a workflow runs in, once the release pins it) and the isolation
   check's test box.

## The container engine socket

The runner, and **only the runner**, mounts `/var/run/docker.sock`, and only the runner gets the
socket's group. It takes that group itself: its container starts as root, reads the group of the
mounted socket, joins it, drops to its own user (uid 10001) and only then starts the runner, so the
runner process never runs as root. Whoever holds that socket can start any container on the host,
so treat the runner's container as you would root on the host: nothing else in the install has it,
and a check in this repository fails the build if another service is given it.

## Volumes, and what a backup must hold

| Volume | Holds | In an `oaf-admin backup` set? |
|---|---|---|
| `pgdata` | The database | yes: the dump |
| `oaf-files` | Stored files (agents' artifacts and uploads), each sealed under a file key the vault holds | yes: every object the dump's rows reference, still sealed, read in the dump's own snapshot |
| `oaf-master-keys` | The master keys and the sealed key backups | the sealed master-key backups only ([Backup and restore](backup-restore.md)) |
| `pg-admin`, `oaf-secrets`, `oaf-token-*` | The superuser password, the service logins' password files, the service tokens | no; the install regenerates them only on a fresh volume |

Three separate volumes, on purpose: a database dump never contains a master key or a file's bytes,
and the files are useless without the keys. `oaf-admin backup` reads `OAF_FILES_DIR` for the
objects, so run it with that setting pointing at a copy or a mount of `oaf-files`. It refuses a backup
whose window reaches the 24-hour purge grace, and `oaf-admin restore` puts each object back and
refuses when one does not come back.

## What this release does not run

No service logs in as `oaf_maint`: that password is shown once, at the first start, and stored
nowhere, so the maintenance services each have a login of their own instead. Not started:

- **Triggers** (schedules, webhooks, watchers) are a later release.
- **An OpenTelemetry Collector** is yours to run, not the install's. The services send spans, metrics
  and logs that carry ids, timings and counts only, never workspace data or a secret, and they send
  no credential: authenticate at your Collector.

## One machine, for now

This install puts every service on one Docker host. Running the runner and its boxes on a host of
their own is a later release, with its own gate; until then do not split the services across hosts by
hand, since the runner's address rules assume one host's networks.
