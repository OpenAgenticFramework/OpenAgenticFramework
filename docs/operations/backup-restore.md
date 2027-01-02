# Backup and restore

This page covers `oaf-admin backup`, `oaf-admin restore` and `oaf-admin restore-drill`: where they
run, how to reach a Compose install from the host, what each command writes, and what it refuses.

> **In the release.** These commands are in the oaf-api version every current release tag pins
> (oaf-api 0.8.4; oaf-api#334, #350, #357, #353), and the release gate runs the restore drill on
> every release before it is published. Use the `oaf-admin` of the same oaf-api version as the
> install's api image (below), and check that it lists the command (`oaf-admin --help`).

## Keep this in mind

- The **master key backup** you downloaded and confirmed in setup's step 3 is separate from these
  commands, and it matters most. Keep the file and its passphrase off the server. Without the
  master key or that backup, every stored secret is gone for good. `restore` and `restore-drill`
  ask for that passphrase.
- On a Compose install everything lives in volumes: the database in `pgdata`, the master key in
  `oaf-master-keys`, and the service passwords and credentials in `pg-admin`, `oaf-secrets` and the
  `oaf-token-*` volumes. On disk their names start with the Compose project name, `oaf_`.
- `docker compose down -v` deletes all of them, and nothing can bring them back except a backup set.
  Use `docker compose down`, without `-v`, to stop the server.

## Where these commands run: on the host, never in a container

The maintenance commands run **on the host, as you, the operator**. They do not run inside the
install, and `docker compose run ... oaf-admin backup` is not a supported way to call them. This is a
design decision, not a gap (ADR 0010 point 7a): the `oaf_maint` login they use can read and write
every row on the server, so its password stays with the operator and **outside every service's
reach**. A process inside the install is within a service's reach. So the platform images ship no
`pg_dump`, nothing hands the `oaf_maint` password to a container, and it is never written to the
secrets volume.

The one operator command that does run inside the install is `first-boot`, and it has a narrower
login of its own for that reason.

### What the host needs

- **`oaf-admin`**, from the oaf-api commit the install runs: the `commit:` line under `api:` in
  the install's `release.yaml`. Install it with [uv](https://docs.astral.sh/uv/). oaf-api fetches
  the shared `oaf-kernel` library over SSH, so this needs `git` and an SSH key registered with a
  GitHub account (any account):

  ```bash
  API_COMMIT=$(awk '/^  api:/{f=1} f&&/commit:/{print $2; exit}' release.yaml)
  uv tool install --python 3.12 \
    "git+https://github.com/OpenAgenticFramework/oaf-api.git@${API_COMMIT}"
  oaf-admin --help
  ```

- **The PostgreSQL 16 client tools** `pg_dump`, `pg_restore` and `psql` on the `PATH` (on Debian
  and Ubuntu, the `postgresql-client-16` package). `backup` runs `pg_dump`; `restore` renders the
  dump with `pg_restore` and runs it with `psql`.
- **The Docker CLI**, with access to the engine the install runs on, to open the maintenance route
  below. `upgrade-check` also uses it to run the new release's migrations in a container.
- **The `oaf_maint` password** you kept at [install](install.md#keep-the-maintenance-password-now).
- For `restore` and `restore-drill`: **the master key backup passphrase** from setup's step 3.

### Two database logins

The commands connect as two logins, on purpose:

- **`oaf_maint`**, which you hold, dumps and restores the database and writes the record of each
  run;
- **the vault's own service login** reads the state of the master keys. Its password is on the
  install's secrets volume; the commands read it from `OAF_VAULT_SERVICE_PASSWORD_FILE`.

`oaf_maint` is not allowed to read the vault's key states. Keeping it that way keeps the vault's
reach as narrow as it is; do not grant it to make the commands need one login.

## Open a maintenance session

On a Compose install, Postgres sits only on the install's internal network and publishes no port,
and the master keys are in a named volume. A maintenance session opens both to you for as long as
you work, and closes them again afterwards. Run these from the folder that holds `compose.yaml`,
with the same settings as the install.

**1. A private folder** for the copies the commands read. Nobody but you can open it:

```bash
export OAF_MAINT_DIR="$HOME/oaf-maintenance"
install -d -m 0700 "$OAF_MAINT_DIR"
```

**2. Find the address of Postgres.** A Linux host reaches a container at its own address, with no
published port, so nothing is restarted and no run is disturbed:

```bash
export OAF_MAINT_HOST=$(docker inspect "$(docker compose ps -q postgres)" \
  --format '{{range .NetworkSettings.Networks}}{{println .IPAddress}}{{end}}' | sed '/^$/d' | head -n 1)
export OAF_MAINT_PORT=5432
timeout 5 bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$OAF_MAINT_HOST" "$OAF_MAINT_PORT" && echo reachable
```

It must print `reachable`. Docker can give the container another address whenever it starts, so do
this again for each session. For an [upgrade](upgrade-rollback.md), and where this does not print
`reachable` (Docker Desktop, or Docker running without root), use
[a published port](#publish-postgres-on-a-port-instead) for this step.

**3. Copy the master keys, the vault service password and the object store** into the private
folder, through a one-shot helper container that mounts the volumes read-only and has no network.
Take the helper's image from the running container rather than matching on a name: the Postgres
image is `pgvector/pgvector`, so a pattern anchored on `postgres:` matches nothing and leaves
`PG_IMAGE` empty.

Read the compose project the same way, and use it for every volume name. The project is not always
`oaf`, and `docker run -v <name>:/dst` **creates** a volume of that name when it does not exist
rather than refusing, so a name typed wrong can read an empty volume and exit `0`. Check the echo
below prints both: an empty `PROJECT` makes the volume name `_oaf-files`, which Docker refuses with
exit `125`, so that one case is loud on its own.

```bash
PG_CONTAINER=$(docker compose ps -q postgres)
PG_IMAGE=$(docker inspect "$PG_CONTAINER" --format '{{.Config.Image}}')
PROJECT=$(docker inspect "$PG_CONTAINER" \
  --format '{{index .Config.Labels "com.docker.compose.project"}}')
echo "image=$PG_IMAGE project=$PROJECT"   # both must be non-empty
docker run --rm --network none \
  -v "${PROJECT}_oaf-master-keys":/src/keys:ro -v "${PROJECT}_oaf-secrets":/src/secrets:ro \
  -v "${PROJECT}_oaf-files":/src/files:ro \
  -v "$OAF_MAINT_DIR":/out --entrypoint sh "$PG_IMAGE" -c '
    set -eu; umask 077
    mkdir /out/keys /out/files; cp -a /src/keys/. /out/keys/; cp -a /src/files/. /out/files/
    cat /src/secrets/oaf_vault_service.password > /out/vault-service.password
    chown -R "$1" /out/keys /out/files /out/vault-service.password
    chmod 0700 /out/keys /out/files' \
  sh "$(id -u):$(id -g)"
```

Tenant objects stay sealed in the copy, as the store holds them, but the master keys that open
them are in the same folder — so from here until you close the session `$OAF_MAINT_DIR` is as
sensitive as the dump itself. That is why step 1 makes it `0700`. Installation objects are signed
platform code and are stored unencrypted by design.

The copy is a point in time. Re-run this step before each backup, or open and close the session per
run: an object written after the copy and before the dump is referenced by the dump's rows and
absent from the copy, which `backup` reports as a missing object rather than as a stale copy.

**4. Point the commands at them:**

```bash
export OAF_DATABASE_HOST="$OAF_MAINT_HOST" OAF_DATABASE_PORT="$OAF_MAINT_PORT" OAF_DATABASE_NAME=oaf
export OAF_MASTER_KEY_DIR="$OAF_MAINT_DIR/keys"
export OAF_VAULT_SERVICE_PASSWORD_FILE="$OAF_MAINT_DIR/vault-service.password"
export OAF_FILES_DIR="$OAF_MAINT_DIR/files"
```

Without `OAF_FILES_DIR`, `backup` reads an object store that is not there and refuses with
`ObjectsMissing: N of N object(s) the database snapshot references could not be copied whole from
the object store`. Every install has objects to copy from its first boot onwards, so this is not a
case only a busy install meets.

Without the last two, a command refuses with `maintenance.vault_not_configured` and names the one
that is missing.

### Close the session

When you are done, delete the copies. If you published a port, first put Postgres back, with the
last commands of [that section](#publish-postgres-on-a-port-instead):

```bash
rm -rf "$OAF_MAINT_DIR"
unset OAF_MAINT_HOST OAF_MAINT_PORT
unset OAF_DATABASE_HOST OAF_DATABASE_PORT OAF_DATABASE_NAME OAF_MASTER_KEY_DIR OAF_VAULT_SERVICE_PASSWORD_FILE OAF_FILES_DIR
```

### Publish Postgres on a port instead

In place of step 2, when the host cannot reach the container's address, and for an upgrade, which
starts Postgres again from the new release's file while you are connected to it. It publishes
Postgres on `127.0.0.1` only. Choose a free local port and write this override next to
`compose.yaml`. The extra non-internal network is needed: Docker publishes no port for a service
that is only on an internal network.

```bash
export OAF_MAINT_HOST=127.0.0.1 OAF_MAINT_PORT=55432
cat > maintenance.override.yaml <<'EOF'
services:
  postgres:
    ports:
      - target: 5432
        published: "${OAF_MAINT_PORT}"
        host_ip: 127.0.0.1
        protocol: tcp
    networks:
      internal: {}
      oaf-maintenance: {}
networks:
  oaf-maintenance:
    internal: false
EOF
docker compose -f compose.yaml -f maintenance.override.yaml up -d --no-deps postgres
docker compose port postgres 5432        # must print 127.0.0.1:55432
```

This recreates the Postgres container, so the services lose their database connections for a few
seconds, and **a run that saves something in those seconds fails**. Do it at a quiet time, and never
from a timer. Go on with step 3.

**Only when you close the session**, put Postgres back, which recreates it once more:

```bash
docker compose up -d --no-deps postgres
docker network rm "${PROJECT}_oaf-maintenance"
docker compose port postgres 5432        # must print nothing: no port is published
```

## Giving a command the `oaf_maint` password

Each command reads the password the same way `oaf-admin setup-link` does: typed at a prompt, which
is not echoed and does not reach your shell's history, or from `OAF_MAINT_URL` in the environment of
that one command. Never put it on a command line.

To be asked for it, run the command at a terminal. To hand it over in the environment instead:

```bash
read -r -s -p "oaf_maint password: " OAF_MAINT_PASSWORD; echo
export OAF_MAINT_URL="postgresql://oaf_maint:${OAF_MAINT_PASSWORD}@${OAF_MAINT_HOST}:${OAF_MAINT_PORT}/oaf"
unset OAF_MAINT_PASSWORD
oaf-admin backup --out <dir> --no-prompt
unset OAF_MAINT_URL
```

`OAF_MAINT_URL` must name the `oaf_maint` user; any other user is refused. With `--no-prompt`, or
anywhere a password cannot be typed, a missing password is refused with
`maintenance.credential_required` and nothing is written. The passphrase works the same way, from
`OAF_BACKUP_PASSPHRASE` or a prompt.

The commands pass the password to the Postgres tools in their environment, never as an argument, so
it does not show up in `ps` for other users of the host.

## Take a backup

In a maintenance session:

```bash
oaf-admin backup --out /srv/oaf-backups/2026-11-14T0300
```

The `--out` directory **must not exist yet**: the command creates it. If it exists, even empty, the
command refuses and writes nothing. That is deliberate. Reusing a directory would leave behind a
sealed key that the new backup no longer carries, including a retired key the server has
deliberately destroyed, and two runs sharing a path could mix into a set that looks whole. Use a new
directory name for each run, for example one with the date and time in it.

The command works in a fixed order:

1. It opens a record of the run (kind `backup`).
2. It dumps Postgres **first**.
3. Then it writes the sealed backup of every master key the server still keeps. A key that was
   retired and is past its retention period is never included: a backup set that carried one would
   undo its deletion.
4. It writes `manifest.json` last, then closes the record.

Keys are read after the database so that every key in the set matches the rows the set contains. A
run that stops part-way leaves its record open (no finish time, no result), which reads as "started,
never finished", never as a success.

On success it prints:

```text
backup written to /srv/oaf-backups/2026-11-14T0300: 1 sealed master-key backup(s)
```

### What a backup set contains

```text
<out>/
  manifest.json            # format, record id, start and finish time, sealed key count
  postgres.dump            # pg_dump custom format, taken first
  master-keys/
    000.sealed             # one file per key still kept, numbered in order
    001.sealed
```

The sealed files are numbered rather than named after their key, so nothing read from a file's
contents ever becomes part of a path.

Each `.sealed` file is encrypted with your master key backup passphrase, but `postgres.dump` is
**not encrypted** and holds every row on the server. Keep backup sets somewhere only the operator
can read, and off the server: a backup on the same disk is lost with it.

**Stored files.** In the pinned oaf-api a backup set also carries the stored files the database
dump refers to, copied still sealed, so nothing in them opens without the master key backup.
`backup` refuses a backup that took longer than the file deletion grace period, because a file
deleted during it could then be missing from the set.

### Scheduled backups

A scheduled backup keeps the `oaf_maint` password in **your own scheduler**, for example the host's
crontab or a secret store it reads from, and never anywhere a service of the install can reach.

`scripts/scheduled_backup.sh` is the whole job. It opens a maintenance session, takes one set and
uploads it with `scripts/backup_to_spaces.sh` (below), and deletes the session's copies, also when
the run fails or is stopped. Only a `kill -9` or a power cut leaves them, in a folder named
`oaf-maintenance.` and eight more characters in that user's home: delete it. It reaches Postgres at its own address, so **no container is restarted and runs carry
on**. Run it from the folder that holds `compose.yaml`, as an operator who can use Docker and read
the two secrets, for example from root's crontab:

```text
16 3 * * * cd /opt/oaf && set -a && . /root/oaf-backup.env && set +a && scripts/scheduled_backup.sh
```

Keep that file `0600` and owned by the same user. It sets `OAF_MAINT_PASSWORD`, the destination and
the upload client's key, as in the table below, and a `PATH` that finds `oaf-admin`, since cron's
own is short. The script sets the session's own variables and
`OAF_MAINT_URL` itself. A backup needs no passphrase.

If your own job publishes Postgres on a port and puts it back, replace it: each of those two steps
restarts the database under whatever is running.

#### Taking the set off the host: `scripts/backup_to_spaces.sh`

A backup on the same disk as the install is lost with it, so a scheduled run has to end somewhere
else. `scripts/backup_to_spaces.sh` is the middle of the job above: it takes one set with
`oaf-admin backup`, uploads it to S3-compatible object storage (DigitalOcean Spaces), lists the
objects back to confirm they arrived, and **only then** removes the local copy. It opens no session:
`scripts/scheduled_backup.sh` does, or you do, if you run this one by hand.

It runs on the host, as the operator, like every other command on this page. There is no Compose
service for it and there will not be one.

| variable | what it is |
|---|---|
| `OAF_BACKUP_SPACES_BUCKET` | **Required.** `s3://bucket`, `s3://bucket/prefix`, or a bare bucket name. |
| `OAF_BACKUP_SPACES_ENDPOINT` | The region endpoint. Default `https://sfo3.digitaloceanspaces.com`. |
| `OAF_BACKUP_LOCAL_DIR` | Staging root, one new directory per run. Default `/srv/oaf-backups`. |
| `OAF_BACKUP_STAMP` | Names this run's directory and its object prefix. Default the UTC start time. |
| `OAF_BACKUP_UPLOAD_CMD` | The upload client, an AWS-CLI-compatible one. Default `aws`. |
| `OAF_BACKUP_ADMIN_CMD` | Default `oaf-admin`. |
| `OAF_MAINT_URL` | **Required**, in that one command's environment, as above. |
| `OAF_FILES_DIR` | **Required.** The session's copy of the object store. Must be an existing directory, not a symlink. |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION` | The Spaces key, read by the upload client. |

Plus the maintenance session's own variables (`OAF_DATABASE_HOST`, `OAF_MASTER_KEY_DIR`,
`OAF_VAULT_SERVICE_PASSWORD_FILE` and the rest), which `oaf-admin` names itself if any is missing.

**Every refusal says which check failed**, as a `backup.<reason>` code on one line, because a timer's
only reader is a log: `backup.bucket_not_configured`, `backup.upload_tool_missing`,
`backup.maint_url_not_set`, `backup.files_dir_not_set`, `backup.output_directory_exists`,
`backup.command_failed`, `backup.set_incomplete`, `backup.upload_failed`, `backup.listing_failed`,
`backup.upload_not_confirmed`. The first five are checked before anything is created or dumped, so a
misconfigured timer costs a log line rather than a half-written set. **Nothing local is removed
except after a confirmed upload**, so every refusal leaves whatever was written on the host. The
sync's exit status is not the confirmation: the script asks whether every file of the local set has
a key in the remote listing, so an empty or truncated listing fails rather than passing for want of
errors.

#### The destination bucket's access policy is load-bearing

As above: the `.sealed` files open with nothing but the master key backup passphrase, but
`postgres.dump` is **not encrypted** and holds every row on the server. Uploading a set makes the
bucket exactly as sensitive as the database.

- **Private.** No public read and no public listing. A bucket at an address nobody has guessed is
  not access control; it is an address nobody has guessed *yet*.
- **A key scoped to that one bucket**, and to writing. The host that takes backups does not need to
  read or delete them, and a key that cannot delete is a key ransomware cannot use.
- **Versioning on**, so a wrong sync or a truncated upload cannot overwrite a good set.
- **Not on the install's host, and not in the same account as the master key backup.** The master
  key backup from setup's step 3 is still separate and still matters most: without it or the master
  key, the sealed files in every set here are gone for good.

#### Retention

The script **deletes nothing in the bucket**. Retention belongs in the bucket's own lifecycle rule,
where it applies whether or not a run happened:

- **Daily sets: 30 days.** Each set is whole on its own — removing an old one never damages a newer
  one, because a set carries its own sealed keys and its own `manifest.json`.
- **Non-current versions: 7 days**, enough to undo a bad sync.
- Keep the local staging root (`OAF_BACKUP_LOCAL_DIR`) empty between runs. A successful run empties
  it; a directory still there is a run that failed, and it is evidence, not litter.

A retired master key past its retention period is never in a new set, deliberately — so an old set
is the only place such a key still exists. That is a reason to let the lifecycle rule expire old
sets on schedule rather than keeping them indefinitely.

#### Rehearse the restore, on a schedule of its own

A backup nobody has restored is a backup nobody has, and a schedule only multiplies whatever the
first set got wrong. Run [the restore drill](#the-restore-drill) on the live install on a cadence —
monthly, and always before a `docker compose down -v` — and fetch one set back out of the bucket and
restore it onto a throwaway host at least once, so the upload half is proved too. The drill proves
`oaf-admin`'s half of the path; only a download proves the bucket's.

## Restore onto a database-only install

`restore` goes onto an install whose database exists and holds **nothing but what bootstrap made**:
no migrate step has run on it. It refuses a database that already has module schemas, before
writing anything, and it never merges a set into an install that is in use. On a new host, follow
[Install](install.md) up to `docker compose up`, and stop there. On the same host, the old install's
volumes have to go first, with `docker compose down -v`: do that only once the [restore drill](#the-restore-drill)
has passed on the old install, you have taken the backup set you are about to restore, and you hold
the master key backup and its passphrase. Nothing brings those volumes back except that set.

**1. Bring up the database only.** `create` makes every volume, the master-key volume included;
`up -d bootstrap` then starts exactly the secrets step, Postgres and bootstrap, and no migrate step:

```bash
docker compose create
docker compose up -d bootstrap
docker compose logs --no-log-prefix bootstrap      # the NEW oaf_maint password
```

A new bootstrap prints a new `oaf_maint` password. Keep it, as at install: it replaces the old one,
and the restore uses it.

**2. Open a maintenance session** as above, steps 1, 2 and 4, but with an **empty** key directory in
place of step 3's copy. Step 3 still has to copy the vault service password:

`OAF_FILES_DIR` is set for a restore as it is for a backup, and for the same reason: the command
needs a directory to put the objects in. It must be **empty**, because the restore refuses a store
that already holds something. Step 5 below carries that directory onto the install's `oaf-files`
volume; until it has run, the restored objects exist only in the session folder, which closing the
session deletes.

Resolve the install's compose project and the Postgres image **once**, here, and use them for every
volume below. The project is not always `oaf`, and `docker run -v <name>:/dst` creates a volume of
that name when it does not exist rather than refusing, so a typed name that is wrong writes into a
stray volume and exits `0`:

```bash
install -d -m 0700 "$OAF_MAINT_DIR/keys" "$OAF_FILES_DIR"
PG_CONTAINER=$(docker compose ps -q postgres)
PG_IMAGE=$(docker inspect "$PG_CONTAINER" --format '{{.Config.Image}}')
PROJECT=$(docker inspect "$PG_CONTAINER" \
  --format '{{index .Config.Labels "com.docker.compose.project"}}')
echo "image=$PG_IMAGE project=$PROJECT"   # both must be non-empty
docker run --rm --network none -v "${PROJECT}_oaf-secrets":/src/secrets:ro -v "$OAF_MAINT_DIR":/out \
  --entrypoint sh "$PG_IMAGE" -c '
    set -eu; umask 077
    cat /src/secrets/oaf_vault_service.password > /out/vault-service.password
    chown "$1" /out/vault-service.password' sh "$(id -u):$(id -g)"
```

**3. Restore:**

```bash
oaf-admin restore --from /srv/oaf-backups/2026-11-14T0300 --project oaf --compose compose.yaml
```

`--project` and `--compose` name this install's compose project and file (repeat `--compose` for
each file you start the install with): the restore runs this install's first-boot service through
them, so it needs the `docker` CLI with compose on the host it runs on.

It asks for the `oaf_maint` password and the master key backup passphrase, and takes both **before
it starts any work**, so it never stops half-way to ask. Then:

1. It checks the set: `manifest.json` in a format this release reads, `postgres.dump` present, and
   as many `.sealed` files as the manifest states. A set with a key missing is refused.
2. It opens every sealed file with the passphrase, in memory. A wrong passphrase is refused here
   (`vault.backup_invalid`), before Postgres is touched.
3. It takes a lock that a second restore or a migrate step would also need, and refuses if either is
   already running. Then it confirms the database holds no module schema.
4. It restores Postgres in **one transaction**. A restore that is interrupted or killed commits
   nothing.
5. It reapplies the database settings a dump does not carry: the connect grants for each login and
   the rights taken away from everyone else. Bootstrap's own step does this, so the two cannot drift.
6. It writes each master key into `OAF_MASTER_KEY_DIR`, each checked first against the check value
   the restored database recorded when that key was created.
7. It runs the database safety check (the guard). Any finding fails the restore.
8. It registers **this** install's service tokens. The set holds the old install's service
   identities, which match token files that stayed on the old host (a backup never holds them), so
   right after step 5 the restore removes them. Now it runs this install's first-boot service once:
   it writes the new token files and registers none, because setup is finished. Then the restore
   registers each of them with the `oaf_maint` password, the same step `oaf-admin upgrade` uses for a
   service a new release adds. It never replaces a service's existing identity: if one is found, or
   a token the compose file declares was not written, the restore fails and undoes itself.

A restore that fails after it has started writing undoes itself: it drops every schema it created
and removes every key file it wrote (token files first boot wrote stay on their volumes; the next
attempt reuses them), so the install is database-only again and you can run the
command once more. The run is recorded as kind `restore`. On success it prints:

```text
restored /srv/oaf-backups/2026-11-14T0300: 1 master key(s), 6 object(s), guard clean; 6 restored service identit(ies) forgotten, 6 service token(s) of this install registered
```

**4. Put the restored keys on the install's master-key volume.** The api reads key files owned by its
own user (uid `10001`) with mode `0600`:

```bash
docker run --rm --network none -v "$OAF_MAINT_DIR/keys":/src:ro -v "${PROJECT}_oaf-master-keys":/dst \
  --entrypoint sh "$PG_IMAGE" -c '
    set -eu
    [ -n "$(find /src -type f -print -quit)" ] || { echo "no key files in /src" >&2; exit 1; }
    cp /src/* /dst/; chown 10001:10001 /dst/*; chmod 0600 /dst/*'
```

**5. Put the restored objects on the install's object store volume.** It reads from
`$OAF_FILES_DIR`, the directory the restore was told to write into, so that a wrong value fails
here rather than copying an empty directory that step 2 created. The api reads this store as its own
user (uid `10001`) and the store makes its directories `0700` and its files `0600`
(`oaf-api/src/oaf_api/m18_files/store_local.py`), so the copy sets the same:

```bash
docker run --rm --network none -v "$OAF_FILES_DIR":/src:ro -v "${PROJECT}_oaf-files":/dst \
  --entrypoint sh "$PG_IMAGE" -c '
    set -eu
    [ -n "$(find /src -type f -print -quit)" ] || {
      echo "nothing to copy from /src: is OAF_FILES_DIR the directory the restore wrote to?" >&2
      exit 1; }
    [ -z "$(find /dst -type f -print -quit)" ] || {
      echo "the object store volume already holds objects; a restore goes onto an empty one" >&2
      exit 1; }
    cp -a /src/. /dst/
    chown -R 10001:10001 /dst
    find /dst -type d -exec chmod 0700 {} +
    find /dst -type f -exec chmod 0600 {} +
    echo "objects on the volume: $(find /dst -type f ! -name ".*" | wc -l)"'
```

Both refusals matter. An empty source is the failure this step exists to prevent, and it would
otherwise exit `0` having copied nothing. A destination that already holds objects means you are
restoring onto a store that was not wiped, which the restore's own emptiness check cannot see: it
inspects `OAF_FILES_DIR`, never the volume.

The `objects on the volume` figure is a sanity figure, not a verification. Counting it against the
database proves nothing: the restore refuses outright when an object is missing from the set, and
the guards above refuse an empty source and a dirty destination, so any count that reaches this
point already agrees with the database by construction. It cannot tell you the objects went onto the
volume this install mounts, which is the failure this step exists to prevent.

**The verification is step 7: download a restored file.** Nothing short of that exercises the
hand-off.

**If an attempt failed**, read what the restore said about undoing itself. It removes every object it
created, and says so; the page's own description of that is above. If it instead printed that
restored objects could not be removed, it tells you to start again from an empty database and an
empty object store, and that is the instruction to follow rather than a retry of step 3.

If this install has a different address from the one in the backup, record the new one now
([Restore onto a different address](#restore-onto-a-different-address)).

**6. Close the maintenance session** as above, **then start the install as usual:**

```bash
docker compose up -d
```

The migrate steps find every module at its head, the guard runs again, and the api opens the vault
with the restored key.

**7. Verify, through the running install.** Sign in. Check that a stored provider key still works,
which exercises the master keys from step 4. Then **download a file that existed before the backup**
and confirm it opens: that is the only check on this page that proves step 5 put the objects where
the api looks for them. A file list that renders while every download fails is exactly what a
restore onto the wrong volume produces.

### Restore onto a different address

A restored install trusts the **old** address until you change it. The backup holds the origins the
old install recorded, and the recorded ones win over the environment on purpose: they decide which
address may sign in, so an edited or outdated `.env` must not change them on a restart. Setup cannot
record them again either, because the backup says it is finished.

Change them with `oaf-admin set-origins`, which comes with the first release after v2026.12.41.
Check that `oaf-admin --help` lists it.

**1. Set the new address in `.env`**, before step 1 of the restore, all four variables. The links in
files, messages and webhooks read these and not the recorded origins, so the change needs both:

```bash
OAF_UI_ORIGIN=https://app.example.com
OAF_ALLOWED_ORIGINS=["https://app.example.com"]
OAF_API_BASE_URL=https://app.example.com
OAF_API_PUBLIC_ORIGIN=https://app.example.com
```

If you use the bundled proxy, also set `OAF_PUBLIC_DOMAIN`
([Reach it at a real address over HTTPS](public-address.md)).

**2. Do steps 1 to 5 of the restore**, and keep the maintenance session open.

**3. Record the new address**, in that session. It asks for the `oaf_maint` password:

```bash
oaf-admin set-origins --api https://app.example.com --ui https://app.example.com
```

`--api` is the address browsers use for the API, the same as `OAF_API_PUBLIC_ORIGIN`. `--ui` is the
address people type, the same as in `OAF_ALLOWED_ORIGINS`; repeat it for each one, with the main one
first, because links use the first. Each is a scheme, a name and a port if it is not the default,
with no path and no trailing slash. A bad address is refused and changes nothing. The list replaces
the old one, so the old address is no longer trusted unless you name it again. The change is
written to the installation audit log.

**4. Go on with steps 6 and 7 of the restore**: close the session, run `docker compose up -d`, and
verify. The API must answer with the new address in `origins`:

```bash
curl -s https://app.example.com/v1/setup
```

If the install is already running, open a maintenance session, run step 3, close the session, set
`.env` and run `docker compose up -d`, which restarts the services whose settings changed. An
operator who can still sign in at the old address can use `PUT /v1/operator/origins`, with a
recent second factor, in place of step 3; `.env` still has to change.

**What else still has the old address.** Nothing on the server needs another command, but some
things live outside it:

- **OAuth apps**, at each provider (Google, Microsoft and so on). Add the new redirect addresses to
  the app: `<API address>/v1/connections/oauth/callback` for connections, and
  `<API address>/v1/auth/callback/<provider>` for each sign-in provider. Until then the provider
  refuses the sign-in. Connections that already work keep working.
- **Webhooks.** Every service that calls a workflow or agent still calls the old address. Replace
  the scheme, name and port there; the rest of the address stays the same.
- **API and MCP clients** that name the old address. Their keys stay valid.
- **Links already sent**: invitations, password resets, approvals and file downloads. Send new ones.

People sign in again, because the browser keeps its session cookie for the old address only.
Passwords and two-factor codes stay valid; neither is tied to an address, and there are no passkeys.

### Why `oaf_maint` is a member of every owner role

A dump recreates each object and then hands it to its owner, so the login running the restore has to
be able to act as every role that owns something (ADR 0010 point 7a). Bootstrap makes `oaf_maint` a
member of all of them. An install bootstrapped before this was added gets the memberships from the
plain bootstrap its next start runs, and the guard refuses any object whose owner `oaf_maint` cannot
act as.

## The restore drill

```bash
oaf-admin restore-drill --out /srv/oaf-backups/drill-2026-11-14
```

The drill does cover the objects, and it is the strongest evidence on this page that they come
back. Its check below brings every object back from the set into a store of the run's own, decrypts
each tenant file under its data key and hashes it against its row's digest and size, naming any file
that is missing, altered, or decrypts to other bytes. A run on this install printed:

```text
restore drill passed: 181 table(s) compared, 2 changed during the backup, 1 master key(s) opened, 41 file(s) restored and decrypted, 0 published workflow test(s) passed and 0 not run; oaf_drill_20261211080905_ae2be0a5 dropped
```

What the drill does **not** cover is the hand-off in step 5 above: it restores into its own
throwaway store and never writes to the install's `oaf-files` volume. So a passing drill says your
set is whole and every file in it decrypts; it says nothing about whether a real restore put them
where the api will look.

A backup nobody has restored is a backup nobody has. The drill proves the whole path on a live
install **without changing it**: in a maintenance session, it takes a backup into `--out` (which must
not exist yet), restores it into a throwaway database `oaf_drill_<timestamp>` on the same server and
the sealed keys into a throwaway `0700` key directory, and checks:

1. the restore ran and the database settings were reapplied;
2. the guard is clean on the restored copy;
3. **every row is there.** Each table's row count and digest is read from the live database just
   before and just after the backup, and every table that did not change in between must match the
   copy exactly. A table that changed while the backup ran (the backup's own record, a work queue) is
   listed and not compared, but must still exist in the copy;
4. **every key opens it.** The set must be whole, each sealed key must be the key it claims to be,
   and the active key must be among them;
5. **every file restores and decrypts.** The set's object half must be whole, every row's object must
   come back into a store of the run's own, and each must be read back: every tenant file decrypted
   under its data key and hashed against its row's plaintext digest and size, every installation
   object hashed against its recorded digest. A file the set lacks, one altered in the set, one whose
   key does not open, or one that decrypts to other bytes each fail and name the file id;
6. **every published workflow still carries what it needs.** Each published version's node kinds,
   built-in tool pins, expression language and box image are checked against the release over the
   restored copy. The workflow *test runs* are a separate half and are always reported as **not
   run**: a run needs an orchestrator attached to the copy and the drill has none, so the passed
   figure is `0` on every install and carries no information.

The throwaway database and key directory are removed whatever happens; the drill never writes to
the install's master-key volume. It asks for the `oaf_maint` password and the passphrase. On success
it prints a line like:

```text
restore drill passed: <N> table(s) compared, <M> changed during the backup, <K> master key(s) opened, <F> file(s) restored and decrypted, 0 published workflow test(s) passed and <W> not run; oaf_drill_<timestamp>_<suffix> dropped
```

and it exits `1` with one line per failure otherwise. It does not yet decrypt each stored secret's
value, which needs every workspace's context: it proves the rows that hold them are identical and
that the keys they are wrapped under are present and genuine.

The release gate runs the drill against every release before it is published (ADR 0021). That does
not test your backups: run the drill on your own install from time to time.

## Exit codes and records

| Code | Meaning |
|---|---|
| `0` | Done. |
| `2` | Refused before doing anything: a missing password or passphrase, missing vault settings. The message starts with the error code. |
| `1` | Failed: the directory exists (backup), the set is incomplete or the target is not database-only (restore), a wrong passphrase (`vault.backup_invalid`), a Postgres tool failed, the guard reported findings, or a drill check failed. |

Messages never repeat the connection string, the password or the passphrase. When a Postgres tool
fails, the command reports its exit code and how much it wrote to stderr rather than the text
itself, because that text can echo connection details.

Every run writes one maintenance record. A signed-in operator can read them from the API with
`GET /v1/operator/maintenance` (filter with `?kind=backup`, `restore` or `restore_drill`), and one
with `GET /v1/operator/maintenance/{record_id}`; a backup's record id is in its `manifest.json`. Like
every operator call, they need a second factor no older than the installation's
`operator_step_up_window`, 15 minutes by default (see
[signing in to the API](provider-key.md)).

## Related pages

- [Upgrade and rollback](upgrade-rollback.md): every upgrade starts with a backup, and a rollback
  restores it.
- [First sign-in](first-run.md#step-3-master-key-and-backup): the master key backup and its
  passphrase.
