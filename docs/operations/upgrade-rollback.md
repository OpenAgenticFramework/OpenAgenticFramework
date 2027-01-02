# Upgrade and rollback

This page covers moving an install to a new release and back: `oaf-admin upgrade-check`,
`oaf-admin upgrade` and `oaf-admin rollback`.

> **What works today, and the gap.** The three commands are in the pinned release (oaf-api 0.8.4;
> oaf-api#352, #353), and the release gate runs `upgrade-check` and `upgrade` on every release before
> it is published. None of them starts an agent box, so an upgrade **across a new agent box or a new
> engine image** can finish, report success, serve the UI and the API, and still leave every assistant
> run failing at box start. Why, and which half is fixed, is in
> [Why each of those happened](#why-each-of-those-happened-and-what-changed). Read
> [When the new release changes the agent box or an engine image](#when-the-new-release-changes-the-agent-box-or-an-engine-image)
> before you upgrade, and do the two checks there by hand.

## How an upgrade works

An upgrade is always the operator's choice: nothing on the server updates itself. It takes a first
step and three commands, in this order:

0. **The new release's `bootstrap`**, run once from the new release's compose file on the running
   install ([below](#run-the-new-releases-bootstrap-first)).
1. **`upgrade-check`** proves the new release's migrations work on a scratch copy of your data,
   without changing the live database, and records exactly which image it proved.
2. **`upgrade`** stops the install, backs it up, and starts the new release. It refuses unless step 1
   passed for the same version in the last 24 hours, and it starts only the image step 1 proved.
3. **`rollback`**, only if the new release misbehaves, puts the database and master keys from step
   2's backup back and starts the previous release.

**`upgrade` checks no agent box today.** It reports success once the new release's migrate steps have
finished and its services are up, which says nothing about whether a box starts or loads its package.
Do [the check by hand](#when-the-new-release-changes-the-agent-box-or-an-engine-image).

There are no down-migrations. Going back is always a restore of the backup taken before the upgrade,
never a migration run in reverse.

**What about just `docker compose up -d` on the new file?** It is what most people will reach for, and
it does more than you might think and less than you need. It *does* run the new release's migrations
and then its platform package step, because `migrate-api` runs both on every start. The api, auth,
runner, broker, worker and orchestrator services wait on that step. It does **not** replace a stored
platform package, take the pre-upgrade backup, prove the migrations on a copy of your data first, or
check a box afterwards. On an install you care about, use the three commands.

### Platform packages on an upgrade, today

`upgrade` and a bare `docker compose up -d` both start the new release's `migrate-api`, so both do the
same thing with its platform packages (`oaf/builtin`, `oaf/assistant`). With the pinned
oaf-api, that is one of these:

- **The release names no platform root** (an all-zeros `platform_root_fingerprint` in `release.yaml`,
  as in the pinned release): the step installs nothing and succeeds. A package already stored stays as
  it was, even if the new box refuses it.
- **The release names a root, and the stored package of the same name and version is identical:** it
  is left as it is, and the step succeeds.
- **The release names a root and carries the same name and version with different contents**, which is
  what a new agent-box build produces: the step refuses with `package.version_conflict` and
  `migrate-api` fails. The old package stays, and the services that wait on `migrate-api` are not
  started. `upgrade` then fails, with the pre-upgrade backup recorded for
  [`rollback`](#roll-back); a bare `docker compose up -d` leaves you without that backup.
  `upgrade-check` does not find this first: it runs the migrations, not the package step.

### The release generation, after the packages

From the release that pins an api with `oaf-release-record`, `migrate-api` does two more things after
the platform packages, in this order, and stops at the first that fails:

1. **`oaf-release-record`** records this release's generation: its engine list (`engines.json`) and
   the digests of the platform packages just installed, under one id, and makes it the current one.
   Its log line is `release generation: sha256:… (recorded)`, or `(already recorded)` when a
   release with the same engines and packages ran before.
2. **`oaf-frozen-generation-backfill`** stamps that generation on every published agent and workflow
   version, and every test snapshot, that has none yet. It logs
   `frozen generation backfill: <n> rows -> sha256:…`; on every later start it logs `0 rows`.

Read them with:

```bash
docker compose logs --no-log-prefix migrate-api | grep -E '^migrate-api:|release generation|frozen generation|refused'
```

Every service waits on `migrate-api` finishing successfully, so a failure in either step leaves the
install with no service started. `upgrade` then fails with the pre-upgrade backup recorded for
[`rollback`](#roll-back).

| What failed | What it means | What to do |
|---|---|---|
| `oaf-platform-install` | A package was refused (see above). Neither later step ran. | As above. |
| `oaf-release-record: refused: … not stored` | A platform package the image carries is not stored with that digest, so the packages step did not finish what it should have. | Read the `platform install:` lines above it. Fix that first; then `docker compose up -d` runs all three again. |
| `oaf-release-record: refused: … descriptor …` | `engines.json` was missing or did not parse in `migrate-api`. The compose file was edited by hand or does not match the release. | Use the release's own `compose.yaml` unchanged and start again. |
| `oaf-frozen-generation-backfill` exits non-zero | No generation is current, which should not happen after step 1 succeeded, or the database refused the write. | Read its message. A second start is safe: both steps are idempotent. If it keeps failing, [roll back](#roll-back) and report it. |

Both steps are safe to run again: recording a generation that exists only makes it current, and the
backfill touches only rows that have none. A [rollback](#roll-back) restores the database from before
the upgrade, so the generation the failed upgrade may have recorded is gone with it.

### Where the commands run

All three commands run **on the host, as the operator**, never inside a container, in a
[maintenance session](backup-restore.md#open-a-maintenance-session), with the `oaf_maint` password
given [the same way as for a backup](backup-restore.md#giving-a-command-the-oaf_maint-password).
The host needs what [backup and restore need](backup-restore.md#what-the-host-needs), including the
Docker CLI. Run them from the folder that holds `compose.yaml`.

On one machine an upgrade means a short outage, from the moment the services stop until the new
release is up. Plan for it.

## Get the new release's compose file

A release is its generated `compose.yaml`, which pins every image by digest. Keep the current file
where it is, and put the new release's file **next to it** under its own name, so the same `.env`
and settings apply to both. Do not `git pull` over the current `compose.yaml`: the commands need the
current release's file as well as the new one.

```bash
git fetch --tags
git show <new release tag>:compose.yaml > compose.<new version>.yaml
NEW_API_IMAGE=$(docker compose -f compose.<new version>.yaml config --images | grep '/oaf-api@' | sort -u)
```

If you added coding tools ([Coding tools](coding-tools.md)), make the new file with
`./oaf coding-tool upgrade --to <new release tag>` instead of `git show`. It rebuilds each tool on
the new release and writes `compose.<new version>.yaml` with the tools in it. A file made with
`git show` has no tools in it, so agents on them would stop with `engine.not_found`.

## Run the new release's bootstrap first

Before `upgrade-check`, run the new release's `bootstrap` service on the running install, from the
folder that holds `compose.yaml` (so it is the same Compose project, `oaf`):

```bash
docker compose -f compose.<new version>.yaml run --rm --no-deps bootstrap
```

The new release can need role memberships the current release's bootstrap never granted (from
oaf-api 0.7.0, `oaf_maint` is a member of every owner role), and `upgrade-check` refuses with
`upgrade.dry_run_failed`, naming the role finding, until they exist; bootstrap only adds what is
missing and drops nothing, so the current release keeps running unchanged. `--no-deps` leaves the
running database as it is. `upgrade-check` does not run bootstrap for you: it never changes the live
install, and bootstrap needs the database administrator's password, which it does not hold.

### When the new release changes the internal network

Docker fixes a network's address settings when it creates it. When the new release's compose file
gives the `internal` network other settings than your install's (the release that adds
`OAF_INTERNAL_IP_RANGE` does, for every install made before it), Compose removes and recreates that
network on the next command run from the new file. Run as `run --no-deps` beneath the running
install, that takes the database off the network: bootstrap fails with `container ... is not
connected to network oaf_internal`, or the database is left unreachable to the running services.

So check first. These two lines print the network's settings as they are, then as the new file
wants them:

```bash
docker network inspect oaf_internal -f '{{range .IPAM.Config}}{{.Subnet}} {{.IPRange}}{{end}}'
docker compose -f compose.<new version>.yaml config --format json | python3 -c '
import json, sys
for c in json.load(sys.stdin)["networks"]["internal"]["ipam"]["config"]:
    print(c.get("subnet", ""), c.get("ip_range", ""))'
```

If they print the same, run bootstrap as above. If they differ:

1. **If you changed `OAF_INTERNAL_SUBNET`**, set `OAF_INTERNAL_IP_RANGE` in `.env` first, to the half
   of the subnet that holds none of the fixed addresses (`OAF_RUNNER_ADDRESS`, `OAF_BROKER_ADDRESS`):
   usually the upper half (subnet `172.28.5.0/24`, runner and broker at `.10` and `.11`: range
   `172.28.5.128/25`). If you moved the runner or broker into the upper half, use the lower half,
   `172.28.5.0/25`; if they sit in both halves, move one first ([install settings](install.md)).
   Docker hands out any address in the range, a fixed one included. The new file's default range,
   `172.28.0.128/25`, belongs to the default subnet only, and Docker refuses a range outside the
   subnet.
2. **Take the install down, keeping its data**, and start only the database from the new file, so
   the network is recreated with nothing on it. The outage starts here rather than at `upgrade`:

   ```bash
   docker compose -f compose.yaml down --remove-orphans
   docker compose -f compose.<new version>.yaml up -d --no-deps --wait postgres
   docker compose -f compose.<new version>.yaml run --rm --no-deps bootstrap
   ```

   **Never add `-v` to `down`**: `-v` deletes the database and the keys. Without it, `down` removes
   only containers and networks, and every volume stays as it was.

3. **Until `upgrade` has finished, start Postgres only from the new release's file.** Open the
   [maintenance session](backup-restore.md#open-a-maintenance-session) with it, on
   [a published port](backup-restore.md#publish-postgres-on-a-port-instead), and close it with it:

   ```bash
   docker compose -f compose.<new version>.yaml -f maintenance.override.yaml up -d --no-deps postgres
   ```

   A command from `compose.yaml` that starts Postgres would change the network back while the
   database is on it. Compose then reconnects the running database without its `postgres` name, and
   nothing on the network can reach it: the new release's bootstrap fails on its first connection.

Then continue with `upgrade-check` and `upgrade` as below, with the same four files. `upgrade` only
stops services from `compose.yaml` and starts the new release on a network that already has the new
settings. If you decide not to upgrade, take the install down again and start the current release:

```bash
docker compose -f compose.<new version>.yaml down --remove-orphans
docker compose -f compose.yaml up -d
```

**For this one upgrade, do not count on `upgrade` restarting the current release by itself, or on
`rollback`.** Both start the previous release while the database is still running, which changes the
network back beneath it in the same way. If `upgrade` reports that it restarted the current release,
or you need to go back, run the two commands above. To roll back the data as well, restore the
pre-upgrade backup as [Backup and restore](backup-restore.md) describes.

The release gate runs this same sequence when it upgrades from the previous release.

## Check an upgrade first

In a maintenance session:

```bash
oaf-admin upgrade-check --to <new oaf-api version> --image "$NEW_API_IMAGE" \
  --out /srv/oaf-upgrades/check-<new version>-2026-11-14 \
  --network oaf_internal --secrets-volume oaf_oaf-secrets \
  --postgres-container "$(docker compose ps -q postgres)"
```

`--to` is the new release's oaf-api version, as its `release.yaml` names it. `--image` pins the exact
image to check; without it the command checks the published image of that version. `--network` and
`--secrets-volume` are where the new release's migrations run: in a throwaway container of that
image, on the install's internal network, logging in as the migrate step's own login from the
secrets volume. `--postgres-container` is where free space is measured. `--out` must not exist yet.

The check never tries migrations on the live database: that would take the same locks as the real
upgrade and could stall the install. In order, it:

1. drops any `oaf_dryrun_*` database an earlier, interrupted check left behind;
2. **checks free space** on the database volume: at least the database's size plus 20 %. If there is
   less, or if it cannot measure, it refuses with `upgrade.insufficient_space` before writing
   anything;
3. **takes the pre-upgrade backup**, the same kind of set `oaf-admin backup` writes;
4. **restores that backup** into a scratch database `oaf_dryrun_<timestamp>` on the same server and
   reapplies the database settings a dump does not carry. So the check also proves the backup
   restores;
5. **runs the new release's migrations** on the scratch database, for real, then the database safety
   check (the guard) and the check that no module reaches into another module's tables;
6. **records the result**: the target image's immutable id, how long each step took, every failure
   and finding, and the SQL the migrations would run;
7. **drops the scratch database**, on success, on failure and on interruption.

While the scratch copy exists, the database uses about twice its usual disk space, which is why the
free-space check comes first. The live database is only read; the one thing written to it is the
record of this check (and of its backup).

On success it prints:

```text
upgrade check to <version> passed; report in /srv/oaf-upgrades/check-<version>-2026-11-14 (record <id>)
```

A failed check changes nothing on the live install. It exits `2`, names `upgrade.dry_run_failed`
(the migrations failed) or `upgrade.guard_failed` (they ran, but the guard found a problem), and
prints where the report is. Interrupted with Ctrl-C, it still drops the scratch database and records
the run as interrupted.

### Read the report

```text
<out>/
  backup/          # the pre-upgrade backup, exactly as `oaf-admin backup` writes it
  offline.sql      # the SQL the new release's migrations would run
  report.json      # the same report recorded in the maintenance record
```

The record is kind `upgrade_check`. Read it as a signed-in operator with
`GET /v1/operator/maintenance?kind=upgrade_check`, or one record with
`GET /v1/operator/maintenance/{record_id}`.

In this phase the check covers the database: migrations, the guard and the module boundaries. From
later phases it also checks every published agent, workflow and installation against the new
version.

The release gate runs the same check against every release before it is published, from the
release before it (ADR 0021). That does not replace yours: yours runs on your data.

## Upgrade

In a maintenance session, within 24 hours of a passing check for the same version. `upgrade` needs
the services of the new release that do not run the api image; this lists them:

```bash
NON_API=$(docker compose -f compose.<new version>.yaml config --format json | python3 -c '
import json, sys
for name, body in sorted(json.load(sys.stdin)["services"].items()):
    if "/oaf-api@" not in body.get("image", ""):
        print("--non-api-service", name)')
oaf-admin upgrade --to <new oaf-api version> --project oaf \
  --out /srv/oaf-upgrades/upgrade-<new version>-2026-11-14 \
  --compose compose.yaml --compose maintenance.override.yaml \
  --to-compose compose.<new version>.yaml --to-compose maintenance.override.yaml \
  $NON_API
```

The maintenance override goes with both releases, so Postgres stays reachable from the host while the
new release starts. The command records every file it was given, and `rollback` uses those paths
later: **keep all four files where they are** until you are sure you will not roll back.

**It refuses unless the newest finished `upgrade-check` for `--to` passed in the last 24 hours.** The
newest, not any: a check that passed on Monday and failed on Tuesday blocks the upgrade. **And it
starts only the image that check proved:** every service of the new compose file, except the database
and the `--non-api-service` ones, must be pinned by digest and resolve to the image id the check
recorded. A tag is never accepted, because a tag can move after the check ran. A refusal exits `2`
with `upgrade.dry_run_failed`, and changes nothing: no service is stopped and no backup is taken.

Otherwise, on one machine, it:

1. stops every service of the install **except the database**;
2. takes the pre-upgrade backup into `<out>/backup` (`--out` must not exist yet);
3. starts the new release from its compose files. Its migrate steps run on start, as on every start.

On success it prints:

```text
upgraded to <version>: pre-upgrade backup in /srv/oaf-upgrades/upgrade-<version>-2026-11-14/backup (record <id>)
```

If the backup fails, the current release is started again and nothing has changed. If the new release
fails to start, the install is left stopped with the backup recorded: that is the state `rollback`
starts from. Then close the maintenance session.

That success message does not cover an agent box: nothing in `upgrade` starts one. Agents and the
assistant do their work inside a **box**, a short-lived container started from one of the release's box
images, so a release can migrate your database, serve the UI and answer `/readyz` with 200, and still
run no agent at all.

### Upgrading across secret assignments

Secret assignments (choose which agents and workflows may use a secret) arrive in two releases of
`oaf-api`, because a running API process of an older release ignores the assignments table:

- **release 1** (oaf-api#698) enforces assignments and lists them, and keeps every connection
  unrestricted (a database check refuses a restricted row);
- **release 2** (oaf-api#710) drops that check, lets a signed-in person assign and remove, and creates
  every new API key or bearer token connection **restricted**: no agent or workflow can use it until it
  is assigned on the secret's page. Connections that existed before stay unrestricted.

**From release 1 or later**, upgrade as on this page: every process of release 1 already enforces.

**From a release before release 1, every container of the API image must be stopped before release 2's
migration runs**, and only release 2's started afterwards. `oaf-admin upgrade` does exactly that (step
1 above stops every service but the database). Do not upgrade such an install by starting the new
compose file over a running one (`docker compose up -d` with the new file and nothing stopped): an API
container of the old release would keep serving while the migration makes connections restricted, and
it would let any agent use them.

**Rolling back below release 2 depends on what the backup holds, not on when it was taken.** A release
before 2 must never start on a database that holds a restricted connection or an assignment: it would
let any agent use them. `rollback` (below) starts the release that was running when its backup was
taken, so the pair always matches; check it yourself whenever the release you are going back to is
before release 2, or whenever you restore a backup by hand into another release:

```bash
# The backup's own schema says whether it can hold a restricted connection. Read it first, and stop
# if pg_restore cannot: an unreadable backup proves nothing, and must never read as "absent".
D=<out>/backup/postgres.dump
if ! toc=$(pg_restore -l "$D") || ! schema=$(pg_restore --schema-only -f - "$D"); then
  echo "cannot read $D: stop, do not roll back"
elif printf '%s\n' "$schema" | grep -q 'connections_no_assignment_required_in_release_1'; then
  echo 'release 1: holds no restricted connection'
elif ! printf '%s\n' "$toc" | grep -q 'TABLE m05_tools connection_assignments'; then
  echo 'before release 1: holds no restricted connection'
else
  echo 'release 2 or later: may hold restricted connections and assignments'
fi
```

(Release 1 created the assignments table and its check together, so a readable backup without the table
is from before release 1.)

If it says release 2 or later, the backup was taken while release 2 or later ran and may hold restricted
connections and assignments (the backup of an upgrade **from** release 2 to a later one, for instance).
Then put it back only under release 2 or later, which is what `rollback` does with its own backup; to
go further back, restore it into a scratch database first and roll back only if both of these are 0:

```sql
SELECT count(*) FROM m05_tools.connections WHERE assignment_required;
SELECT count(*) FROM m05_tools.connection_assignments;
```

Assignments made after the upgrade, and connections created after it, are not in the backup; the
replaced database keeps them.

Stopping the API containers is the operator's step (`oaf-admin upgrade` takes it for you); nothing
checks afterwards that it happened. The release gate's upgrade line reports only what it reads from the
two databases' schemas (`secret assignments schema release 1 -> release 2`, for instance), fails an
upgrade that lands on an earlier release than it started from, and fails when a database's release
cannot be read.

## When the new release changes the agent box or an engine image

This is the case that needs your attention: it has broken a real install twice. Two of a release's
pins decide what runs inside a box:

- the **`box`** piece, the agent-box build (`oaf-box`) that the engine image installs, which is what
  built the platform tool package your install stores;
- the **`engines-*`** and **`box-*`** pieces, the images a box is started from.

Compare them between the release you are on and the one you are moving to, from a checkout of the
platform repository:

```bash
git show <current release tag>:release.yaml > /tmp/current-release.yaml
python3 -I scripts/check_upgrade_pins.py /tmp/current-release.yaml release.yaml
```

The last line says what the move crosses: `covers: nothing` (nothing inside a box changes),
`covers: engines` (a new box image), `covers: box` (a new agent-box build behind the stored package),
or several of them.

**If it says anything but `covers: nothing`, check the assistant by hand straight after the upgrade,
before you tell anybody the install is upgraded.** Open the assistant and send it one message. This
tells you something only if the assistant replied before the upgrade: an install that stores no
platform package answers `platform.unavailable` instead of replying. A reply means the box started and loaded its package. A failed run shows the code in the run's error;
these mean the upgrade did not finish the job inside the box:

| Code | What it means |
|---|---|
| `box.image_not_allowed` | the run asked for a box image the runner does not admit |
| `engine.setting_unsupported` with `CodeMismatch` | the box refused the stored tool package: it was built by a different agent-box build than the one now running |

For either of them the answer is [`rollback`](#roll-back) — there is no hand repair for a stored
package, and reinstalling costs you the data and the sign-ins.

### Why each of those happened, and what changed

**`box.image_not_allowed` after a release that changed only an engine image.** The engine descriptor
reaches the `api`, `orchestrator` and `orchestrator-worker` services as a compose config, and Compose
does not recreate a running container when only a config's content changes. So `docker compose up -d`
(and `upgrade`, which stops the services and starts them again) recreated the runner, whose list of
admitted images is in its environment, and left the three readers on the old descriptor: every run
asked for the old image, and the runner admitted only the new one. From this release on each of those
services carries the descriptor's digest as the label
`org.openagenticframework.engines-descriptor-sha256`, so a new descriptor recreates them. Moving onto
this release from an earlier one recreates them once anyway. To see which descriptor a running service
holds:

```bash
docker compose exec orchestrator cat /run/oaf/engines.json | grep -o 'sha256:[0-9a-f]*' | sort -u
```

**`CodeMismatch`, or `package.version_conflict` from `migrate-api`, after a release that changed the
`box` piece.** Every build of the agent box shipped its tool package as `oaf/assistant` version
`0.1.0`, whatever it changed. An install keeps one copy per version, so it either kept the old copy
(and the new box refused it) or, under the same platform root, refused the new one with
`package.version_conflict`. From oaf-box#106 on, a box build gives a changed package a new version and
a changed tool a new schema version, so a release pinning such a box installs the new copy beside the
old one and a new conversation uses it. Until the `box` piece pins that build, the check above stands.
Three limits remain even then:

- **Upgrades across a box change are supported from the 30 Nov 2026 release onward** (the release
  that pins oaf-box `69e08b9`). oaf-box#106's record of shipped package versions starts there, so an
  install made from an earlier release may hold a copy of `0.1.0` the record does not know, and the
  new release can refuse it. Reinstall it instead of upgrading.
- **A conversation started before such an upgrade stays on the package it started with**, which the
  new box refuses. The assistant says so (oaf-ui#198) and Try again opens a new conversation.
- **A first-run test install cannot be upgraded across a box change.** It signs its packages with a
  throwaway root whose key is gone when the run ends, and the release's own compose file names a
  different root. Install it fresh.

### Engine images of older releases

An agent or workflow published on an older release keeps running on that release's engine image
until someone moves it to the current one. The new release's compose file pulls only its own
images, so the older image stays on the host from before. If it is gone (a `docker image prune`,
or the install restored onto a new host), the runner pulls it by its digest the first time a run
needs it. If the host cannot reach the registry, that run fails `box.start_failed` with
`reason: image_unavailable` and names the image.

**A host with no registry access must pre-load those images itself**, for every release it still
keeps. `oaf-admin collect-generations` (below; with no `--yes` it only lists) starts by printing each stored release generation and the engine images it names,
as `repository@sha256:<digest>`. Load each of those onto the host before you need it. The list is
printed even when the command cannot go on to collect anything.

## Disk after several upgrades

Each release that changes an engine image or a platform package records a new release generation,
and the install keeps every older one, with the images and package copies it names. A published
agent or workflow keeps running on the generation it was published on until someone moves it to a
newer one (the version's **Move to the current release** action, which makes a new version), so
nothing is removed on its own.

To free that disk, as the operator, from the folder that holds `compose.yaml`. The command runs in
the `first-boot` container, which can reach the orchestrator to ask which releases its unfinished
runs still use. It takes the `oaf_maint` password the same way `oaf-admin setup-link` does (see
[First run](first-run.md)), with the host `postgres`:

```bash
# lists what it would collect, and why it keeps the rest
docker compose run --rm --no-deps -e OAF_MAINT_URL first-boot oaf-admin collect-generations --no-prompt
# collects them
docker compose run --rm --no-deps -e OAF_MAINT_URL first-boot oaf-admin collect-generations --yes --no-prompt
```

A generation is collected only when it is not the current one and no published version, test
snapshot or unfinished run names it. If any of those cannot be asked, nothing is collected and the
command exits non-zero, naming which one. No upgrade or release step runs this command.

It never removes an image. After collecting it prints each image digest that no remaining
generation names, with a `docker image rm` line for each. Run those yourself, once you know nothing
else on the host uses the image.

## Roll back

In a maintenance session on
[a published port](backup-restore.md#publish-postgres-on-a-port-instead), since the previous release
is started while you are connected, with the keys copied in as usual:

```bash
oaf-admin rollback --project oaf
```

It asks for the `oaf_maint` password and the master key backup passphrase, before any work. Then it:

1. **finds the pre-upgrade backup of the most recent upgrade** and verifies it: the set opens, it
   holds every sealed key its manifest states, the previous compose files still exist, and the
   passphrase opens every key. Any failure refuses with `rollback.no_backup` (or
   `vault.backup_invalid`), with nothing stopped. It never falls back to an older set, which would
   silently undo a later upgrade as well;
2. stops every service but the database;
3. restores the backup into a **new** database `oaf_restore_<timestamp>`, leaving the live one
   untouched;
4. reapplies the database settings a dump does not carry;
5. runs the guard on it. A finding refuses the rollback (`upgrade.guard_failed`) before anything is
   swapped: the copy is dropped and the services that were running start again;
6. **swaps the database names**: the live database becomes `<name>_replaced_<timestamp>` and the
   restored copy takes its name;
7. restores the set's sealed master keys into `OAF_MASTER_KEY_DIR`;
8. starts the **previous** release, from the compose files the upgrade recorded, and reports success
   only once its migrate steps have finished and its services are up.

On success it prints:

```text
rolled back to <backup>; the replaced database is kept as <name>_replaced_<timestamp> until you drop it
```

**The replaced database is kept.** `rollback` never drops it, so whatever was written after the upgrade
is still there to look at. Drop it yourself once you are sure you do not need it.

Step 7 writes keys to the copy in your maintenance folder. Before closing the session, copy any key
file the volume does not hold back onto it, keeping the ones already there:

```bash
docker run --rm --network none -v "$OAF_MAINT_DIR/keys":/src:ro -v oaf_oaf-master-keys:/dst \
  --entrypoint sh "$PG_IMAGE" -c 'set -eu; cp -n /src/* /dst/; chown 10001:10001 /dst/*; chmod 0600 /dst/*'
```

## Exit codes

`0` done; `2` refused with nothing changed (the message starts with the error code); `1` failed;
`130` interrupted with Ctrl-C or a stop signal, after the command has cleaned up what it made.

## Related pages

- [Backup and restore](backup-restore.md): the maintenance session, the backup every upgrade takes,
  and the restore drill.
- [Install](install.md): the settings and the `oaf_maint` password every command here needs.
