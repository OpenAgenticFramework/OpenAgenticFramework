# Install

This page installs the whole platform on one Linux machine with Docker Compose. Nothing is built
on the machine: Compose pulls the images that `release.yaml` pins by digest and starts them.

The release manifest pins the signing root and the images. See
[Production readiness](production-readiness.md) for deployment checks.

## The whole path

A first install, from an empty machine to an agent that answers, is these pages in order:

1. **This page:** check the host, get the files for a release, start the platform, keep the
   maintenance password.
2. [First sign-in](first-run.md): open the one-time setup link, create the first account, back up
   the master key, connect an AI provider, pass the isolation check.
3. [Add an AI provider key](provider-key.md): which providers need an egress allowlist entry, and
   how to add one. Read it before setup's step 4 if your provider runs on your own network.
4. **Your first agent:** after setup you land on Home. Ask the assistant for the agent you want in
   plain words, or build one under **Agents**. [The assistant](../user/en/assistant.md) and
   [Agents](../user/en/agents.md) describe both screens.

Later: [Upgrade and rollback](upgrade-rollback.md), [Backup and restore](backup-restore.md), and
[Remove the install](#remove-the-install) below. When something goes wrong, see
[Troubleshooting](#troubleshooting) and [Report a problem](#report-a-problem).

## What the host needs

- **A 64-bit x86 (amd64) Linux machine.** The platform images are published for `linux/amd64`
  only, so an ARM machine (a Raspberry Pi, an ARM cloud server, or a Mac with Apple silicon) cannot
  run them. The install is tested on Ubuntu 24.04 and 26.04; any Linux distribution that runs a current
  Docker Engine should work.
- **Memory and disk.** With nobody using it, the platform's services take about 1.8 GB of memory
  together; each agent or workflow run starts a container of its own on top of that. Give it at
  least **4 GB of memory** (8 GB is more comfortable) and **20 GB of free disk**: the release's
  images take about 6 GB, and the database, stored files and Docker's own data grow from there.
- **Docker Engine 26 or later with Compose 2.26 or later** (`docker compose`, not `docker-compose`).
  The install mounts volume subpaths, which older versions do not support. Check with
  `docker --version` and `docker compose version`. Docker's own
  [install guide for Ubuntu](https://docs.docker.com/engine/install/ubuntu/) installs both; the
  distribution's `docker.io` package can be older than 26.
- **`git` and `curl`.** Nothing else: no Python, Node or build tools.
- **Internet access** to `github.com`, `ghcr.io` (the platform images) and Docker Hub (the
  PostgreSQL and BusyBox images), and to the AI provider you will use.
- **No account or credential to download anything.** The repository is public: `git clone` works
  without signing in to GitHub, and no SSH key or registry login is used.
  The platform images in `ghcr.io/openagenticframework` are public and need no login.
- **Two free ports** for the web UI and the API: 8080 and 8000 unless you choose others.
- **Free address ranges.** Compose creates its two networks inside `172.28.0.0/16`
  (`172.28.0.0/24` and `172.28.1.0/24`), and the runner gives each agent run a network of its own
  from `172.30.0.0/16`. If another Docker network on the host already uses one of these, `up` fails
  with *pool overlaps*; choose other subnets inside `172.28.0.0/16` as shown under
  [Settings](#settings).

## Get the install files

Clone the repository, then check out the newest release tag, if there is one:

```bash
git clone https://github.com/OpenAgenticFramework/OpenAgenticFramework.git
cd OpenAgenticFramework
TAG=$(git tag --list 'v20*' --sort=-version:refname | head -n 1)
echo "$TAG"            # the release you are installing, for example v2026.12.3; empty if none is tagged
[ -z "$TAG" ] || git checkout "$TAG"
```

If the repository has no release tag yet, `TAG` is empty and you stay on `main`.

Install the newest release unless you were told to install a particular one; then set `TAG` to
that tag (for example `TAG=v2026.12.3`) instead of the `git tag` line, and check it out the same way.

Releases are tagged `vYYYY.M.N` and listed, with what changed and the known issues, on the
repository's [Releases page](https://github.com/OpenAgenticFramework/OpenAgenticFramework/releases).
Read the notes of the release you install before you start. A release tag fixes
everything the install runs: `release.yaml` at that tag pins every image by digest, and the
`compose.yaml` beside it is generated from that `release.yaml`, so two installs of the same tag run
the same images. These pages, read at the same tag, describe that release.

`main` also installs, but it carries whatever was pinned last, which may not have been released
yet. Install from a release tag when one exists.

`compose.yaml` is generated from `release.yaml` and is the only file Compose needs. Do not edit it;
choose settings from the shell instead.

## Settings

The default HTTP ports are reachable on every host interface. Use a trusted network for first
setup. To reach the install at a real name over HTTPS, start the bundled proxy with
`docker compose --profile tls up -d` and follow
[Reach it at a real address over HTTPS](public-address.md): it gets and renews the certificate,
and it needs the `https://` origins set before setup. Bringing your own reverse proxy is the
advanced path: bind the ports to loopback, terminate HTTPS there, set `OAF_TRUSTED_PROXIES`, and
configure the runner probe port described below.

The local runner controls the host Docker daemon through its socket. Run it on a host you trust
with that level of access. Treat the bootstrap and first-boot logs as sensitive because they carry
the maintenance password and one-time setup link. Restrict log access and keep those logs out of
shared collectors and support bundles.

Every setting has a working default. Set them in the shell before `docker compose up`, or put them in
a `.env` file next to `compose.yaml`, which Compose reads on its own. Keep using the same values for
every later `docker compose` command on this install.

You do not need to tell the install the Docker socket's group. The runner starts each agent's sealed
box through the host's container engine, and it reads the group of `/var/run/docker.sock` from the
socket itself every time it starts (on a stock Ubuntu host, the `docker` group; under Docker
Desktop, `0`). Its log says so in its first line:

```bash
docker compose logs --no-log-prefix runner | grep 'runner start:'
```

```text
runner start: uid 10001 with the group of /var/run/docker.sock (125)
```

Older guides asked for `OAF_DOCKER_GID`. It is no longer read, and a value left in a `.env` file is
ignored. [Check the runner](runner-check.md) shows how to confirm the runner can use the engine.

The ones you are most likely to change:

| Setting | Default | When to change it |
|---|---|---|
| `OAF_BIND_ADDR` | `0.0.0.0` | The host address the UI and API ports are published on. The default publishes them on every interface. Use `127.0.0.1` on a shared machine, or when a reverse proxy on the same host is the only way in. A loopback address leaves the isolation check (setup step 6) no port it can reach, so also set `OAF_RUNNER_CHECK_HOST_PORTS` to a port another service on this host listens on on every address (`0.0.0.0`), such as `[22]` for an SSH server that does ([Check the runner](runner-check.md)). |
| `OAF_UI_PORT`, `OAF_API_PORT` | `8080`, `8000` | When those ports are taken. |
| `OAF_API_BIND_ADDR`, `OAF_UI_BIND_ADDR`, `OAF_SMTP_BIND_ADDR` | the value of `OAF_BIND_ADDR` | The host address **one** published port is on, when the three should not share one. Each falls back to `OAF_BIND_ADDR` and then to `0.0.0.0`, so an install that sets none of them is unchanged. The case this exists for: a reverse proxy in front of the UI and the API (`OAF_API_BIND_ADDR=127.0.0.1`, `OAF_UI_BIND_ADDR=127.0.0.1`) while inbound email keeps port 25 on an address the internet reaches, which [Production readiness](production-readiness.md) requires. The same note about the isolation check applies: a loopback `OAF_UI_BIND_ADDR` leaves the default probe port unreachable, so name `OAF_RUNNER_CHECK_HOST_PORTS` as well. Not to be confused with `OAF_BIND_ADDRESS`, which is the runner's and the broker's address on the install's internal network. |
| `OAF_PUBLIC_DOMAIN`, `OAF_HTTP_PORT`, `OAF_HTTPS_PORT` | unset, `80`, `443` | Read only by the bundled HTTPS front door, which starts only with `docker compose --profile tls up -d`. Set `OAF_PUBLIC_DOMAIN` to the name browsers use and the proxy gets and renews a certificate for it over ACME HTTP-01, which needs host port 80 reachable from the internet. Left unset, the proxy serves `localhost` with its own internal CA, so a local HTTPS install works with no public name. With the proxy in front, its `OAF_HTTPS_PORT` is a port this host listens on at every address, so it is the value to give `OAF_RUNNER_CHECK_HOST_PORTS` once the UI is on loopback ([Check the runner](runner-check.md)). |
| `OAF_TRUSTED_PROXIES` | empty | A comma-separated list of CIDR ranges of the proxies in front of the API. Empty, `X-Forwarded-For` is never read. Leave it empty behind a proxy and the whole install shares one 60-a-minute limit for unauthenticated requests, including sign-in. See [Reach it at a real address](public-address.md#oaf_trusted_proxies). |
| `OAF_BOX_MAX_CPU`, `OAF_BOX_MAX_MEMORY_MB`, `OAF_BOX_MAX_DISK_MB`, `OAF_BOX_MAX_RUN_TIME_S`, `OAF_BOX_MAX_WORKSPACE_MB` | `4`, `8192`, `20480`, `604800`, `2048` | Ceilings on what one agent run may request. Lower them on a small host. |
| `OAF_UI_ORIGIN` and `OAF_ALLOWED_ORIGINS` | `http://localhost:<UI port>` | When people reach the UI at any address other than `localhost`, for example `https://agents.example.com`. First boot prints the setup link under `OAF_UI_ORIGIN`, and the API refuses browser calls from any origin not in `OAF_ALLOWED_ORIGINS` (a JSON array, never `*`). |
| `OAF_API_BASE_URL` and `OAF_API_PUBLIC_ORIGIN` | `http://localhost:<API port>` | When the browser reaches the API at any address other than `localhost`. **The origins are recorded in the database when the first administrator is created, and the environment stops deciding after that**, so set them, with the `https://` scheme if you use HTTPS, before setup ([Reach it at a real address](public-address.md#set-the-https-origin-by-hand-before-setup)). |
| `OAF_RUNNER_CHECK_HOST_PORTS` | the UI port (`[8080]` unless `OAF_UI_PORT` is set) | A JSON list of ports this host listens on, for the isolation check to prove a box cannot reach the host. The default is the UI port because this install publishes it, so the check works with no setting. Change it only if that port is not reachable from the runner's network on your host ([Check the runner](runner-check.md)). **A host firewall still has to let the runner reach it** -- Ubuntu's `ufw` denies incoming by default ([Check the runner](runner-check.md)). |
| `OAF_INTERNAL_SUBNET`, `OAF_INTERNAL_IP_RANGE`, `OAF_EDGE_SUBNET`, `OAF_RUNNER_ADDRESS`, `OAF_BROKER_ADDRESS` | `172.28.0.0/24`, `172.28.0.128/25`, `172.28.1.0/24`, `172.28.0.10`, `172.28.0.11` | When those ranges clash with an existing network. Pick other `/24`s inside `172.28.0.0/16` (the runner refuses to start on a network outside it), move the runner and broker addresses into the lower half of the new internal subnet, and set `OAF_INTERNAL_IP_RANGE` to its upper half: Docker hands out only that range, so no other service can take the runner's or the broker's address when the platform restarts. An install made before `OAF_INTERNAL_IP_RANGE` existed takes it at its next upgrade, with one extra step ([Upgrade and rollback](upgrade-rollback.md#when-the-new-release-changes-the-internal-network)). |

The [developer guide](../development.md#run-everything-docker-compose-up) lists every setting.

### How much log is kept

Each service keeps at most 30 MB of log on the host, in three files of 10 MB. The oldest lines go
first, so send logs to your own collector if you need them for longer. An install made before this
limit gets it at its next upgrade, which recreates every container once, PostgreSQL included. The
data stays in its volumes; the old containers' logs go with them.

The install names Docker's `json-file` log driver for every service, so a different default driver in
the Docker daemon's own settings does not apply to it. To use another driver, set `logging:` for each
service in a `compose.override.yaml`.

## Start it

```bash
docker compose up -d
```

Compose starts `secrets-init` and `postgres` first, then `bootstrap` (database roles, the database
and one password file per service login), then the migrations, `first-boot` (service credentials
and the setup link) and the image pulls, and each service once the jobs it depends on have exited.
This is everything a plain `docker compose up -d` creates, read from `compose.yaml`:

<!-- BEGIN compose services: generated from compose.yaml by scripts/gen_install_services.py; do not edit by hand -->
- **Thirteen one-shot jobs**, which run once and exit (`docker compose ps -a` shows each `Exited (0)`):
  - setup: `secrets-init`, `bootstrap`, `first-boot`;
  - four migrations: `migrate-api`, `migrate-runner`, `migrate-orchestrator`, `migrate-triggers`;
  - six image pulls, each fetching an image the runner starts boxes from and checking that it starts: `pull-engines-minimal`, `pull-engines-opencode`, `pull-box-diagnostic`, `pull-box-ingestion`, `pull-box-workflow`, `pull-runner-check`.
- **Fourteen services**, which keep running: `postgres`, `api`, `auth`, `api-internal`, `worker`, `sweeper`, `files-maintenance`, `runner`, `broker`, `orchestrator`, `orchestrator-worker`, `orchestrator-consumers`, `triggers`, `ui`.
- **Not started by a plain `docker compose up -d`**, only when you enable one of its profiles: `triggers-smtp` (`--profile inbound-email`), `caddy` (`--profile tls`).

Between them they use twelve distinct images, all pulled on the first `docker compose up -d`.
<!-- END compose services -->

The first start includes downloading the release images. Startup time depends on your network
and whether Docker already has those images.

Two engines come with every install: `minimal`, the default, and the coding engine, which runs
[opencode](https://opencode.ai) (MIT licence) in its own box. Both images are public and pulled
on the first start. The coding engine uses the workspace's own model key, through the platform,
and works with providers that speak the OpenAI chat format, such as OpenAI and OpenRouter.

## What a plain install lacks

`docker compose up -d` on a clean checkout of a release tag, with no `.env`, comes up whole:
sign-in, setup, providers, the runner starting boxes, and the built-in assistant.

The assistant runs from the platform package `oaf/assistant`, and the built-in tools ship as
`oaf/builtin`. Both are signed by the **platform root**, the key whose fingerprint `release.yaml`
pins as `platform_root_fingerprint`, and `migrate-api` installs them on the first start. Its log
shows both stored:

```bash
docker compose logs --no-log-prefix migrate-api | grep 'platform install:'
```

```text
platform install: oaf/assistant 0.12.0 sha256:… (stored)
platform install: oaf/builtin 0.1.3 sha256:… (stored)
```

The versions are the ones the release pins; on later starts the lines say `(already stored)`.

Right after the packages, `migrate-api` records the release generation and stamps it on any version
published before it (`release generation: sha256:… (recorded)` and
`frozen generation backfill: 0 rows -> sha256:…` on a fresh install). If either fails, no service
starts; see [Upgrade and rollback, The release generation](upgrade-rollback.md#the-release-generation-after-the-packages).

There is nothing to set on your side. Do not replace the fingerprint with one of your own: the
packages are signed by the maintainers' key, so no other root verifies them.

`release.yaml` pins the real root. Before 3 December 2026 it pinned a placeholder fingerprint of
all zeros instead, because the platform root did not exist yet. An install whose
`release.yaml` carries that placeholder stores neither package: the assistant cannot run, every assistant run ends `platform.unavailable`, and
`first-boot` says so beside the setup link:

```text
first-boot: this release pins no platform root yet (glue#77), so the platform packages oaf/builtin and oaf/assistant are not installed and the assistant cannot run (every assistant run ends platform.unavailable). See docs/operations/install.md, What a plain install lacks.
```

If you see that line, your checkout is older than that: check out the current `main` or a
release tag and install that.

The repository's own end-to-end tests sign both packages with a throwaway root of their own
(`scripts/first_run.sh`); that is a test device, not an install step.

## Build everything from source

The images a release pins were built by the project's own workflows. If you would rather not
trust those builds, build every image yourself from the public repositories and install from what
you built. `scripts/build_from_source.sh` does it on one machine, with no registry login and no SSH
key:

```bash
git clone https://github.com/OpenAgenticFramework/OpenAgenticFramework.git
cd OpenAgenticFramework
scripts/build_from_source.sh --up
```

It needs what [What the host needs](#what-the-host-needs) lists, plus `docker buildx`, `python3`
(3.11 or later), port 5000 free on `127.0.0.1` (`OAF_SRC_REGISTRY_PORT` picks another) and an hour or less for the builds. It:

1. clones `oaf-api`, `oaf-ui`, `oaf-runner`, `oaf-orchestrator`, `oaf-triggers`, `oaf-engines` and
   `oaf-box` over https (each at `main`; set `OAF_SRC_REF`, or `OAF_SRC_REF_OAF_API` and so on for
   one repository, to build a tag, branch or commit);
2. starts a throwaway registry (`registry:2`, container `oaf-src-registry`) on `127.0.0.1:5000`;
3. builds each image with `docker buildx build` (with `OAF_SRC_NO_CACHE=1`, `--no-cache --pull`,
   so no layer is reused from an earlier build on the machine) and pushes it there as `localhost:5000/<image>`, so
   every image has a digest: `oaf-api`, `oaf-ui`, `oaf-runner`, `oaf-orchestrator`, `oaf-triggers`,
   `oaf-engines-minimal` (and its `ingestion` target), `oaf-box-diagnostic`, `oaf-workflow` and
   `oaf-box`, plus `oaf-engines-opencode`, which installs opencode from the npm registry at the
   version its Dockerfile pins. PostgreSQL and BusyBox stay the public images `release.yaml` pins by digest;
4. makes a **platform root of your own**, signs `oaf/builtin` and `oaf/assistant` with it, and
   builds them into the api and workflow box images. The key exists only inside the one container
   that signs and is gone when it exits;
5. writes `build-from-source/oaf-src/release.yaml` with those digests, the commits they were built
   from and your root's fingerprint (`scripts/source_release.py`), and generates
   `build-from-source/oaf-src/compose.yaml` from it with `scripts/gen_compose.py`. The committed
   `release.yaml` and `compose.yaml` are not changed;
6. with `--up`, runs `docker compose up -d` on that compose file.

From there the install is the one this page describes, run from `build-from-source/oaf-src`
(`docker compose ps`, `docker compose logs`, the settings above in its shell or a `.env` there).
Its Compose project is `oaf-src`, written to the `.env` in that folder, so it never collides with an
install of the published images on the same machine; set `COMPOSE_PROJECT_NAME` before running the
script to choose another name.
Continue with [Keep the maintenance password now](#keep-the-maintenance-password-now) and
[First sign-in](first-run.md).

What differs from an install of the published images:

- `migrate-api` logs `platform install: ... (stored)` for packages signed by **your** root, and
  the services pin your root's fingerprint, not the one in the committed `release.yaml`. Packages
  signed by the maintainers' root do not install on this build, and yours do not install on theirs.
- Nothing can sign for your root again once the script has finished. A later build makes a new
  root, so treat a from-source install as one you rebuild rather than upgrade; to move to a newer
  release, [remove the install](#remove-the-install) and build again.
- The images exist only on this machine. The registry is needed only while building and starting:
  `docker rm -f oaf-src-registry` once the install is up. `docker compose ... down --rmi all`
  removes the images too, and a later `up` then needs the script again.

## Keep the maintenance password now

The first start of `bootstrap` prints the password of the `oaf_maint` database login **once**, and
stores it nowhere. You need it later for the maintenance commands, starting with
[`oaf-admin setup-link`](first-run.md#lost-or-expired-setup-link). Copy it into your own secret store
straight away:

```bash
docker compose logs --no-log-prefix bootstrap
```

```text
oaf_maint password (shown once, stored nowhere; keep it in the operator's own secret store):
<the password>
```

It stays readable in that container's log until the container is removed. Once the password is in
your secret store and [setup is finished](first-run.md), remove the two containers whose logs held a
secret:

```bash
docker compose rm -f bootstrap first-boot
```

They are finished jobs, so nothing stops. The next `docker compose up` makes them again, and they
print neither the password nor a link for an install that is already set up. A copy your own log
collector took is not removed by this.

## Check that it is up

```bash
docker compose ps
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/readyz        # 200: the API reaches its database
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8080/config.json   # 200: the UI is served
```

With `OAF_API_PORT` or `OAF_UI_PORT` set, use those ports instead.

In `docker compose ps`, `api` and `postgres` show `(healthy)` and the other services show
`running`. The one-shot jobs have exited; `docker compose ps -a` shows each with `Exited (0)`. A job
that exited with any other code stopped the services after it from starting: read its log with
`docker compose logs <job>`.

| What | Where |
|---|---|
| Web UI | `http://localhost:8080` |
| API liveness | `http://localhost:8000/healthz` |
| API readiness (checks the database) | `http://localhost:8000/readyz` |

## If bootstrap stopped half-way

A first start can stop in the middle of `bootstrap`: the database connection drops, the disk fills,
the container is killed. The next start then refuses, says
`partial install; finish it with oaf-migrate bootstrap --resume`, and lists what is missing.

**Do not delete anything.** Run the bootstrap again with `--resume`, in the `bootstrap` service's own
container, with the same secrets volume and the bundled database superuser the stack already has:

```bash
docker compose run --rm --no-deps --entrypoint sh bootstrap -c \
  'pw=$(cat /run/oaf/pg-admin/bootstrap-admin.password)
   OAF_BOOTSTRAP_ADMIN_URL="postgresql://postgres:${pw}@postgres:5432/postgres" \
     exec oaf-migrate bootstrap --secrets-dir /run/oaf/secrets --resume'
```

That is the `bootstrap` service's own command with `--resume` added. The superuser's password is
read from its file inside the container, so it never reaches your shell or a command line.
`--no-deps` uses the `postgres` that is already running; if it is not, start it first with
`docker compose up -d postgres`.

`oaf-migrate bootstrap --resume` creates only what is missing and drops nothing. It ends with
`oaf resumed; the install is complete` (or, if nothing was missing,
`oaf is already bootstrapped and complete; nothing changed`). Then run `docker compose up -d` again
to start the rest. What it keeps, when it prints a new `oaf_maint` password, and how to read a
refusal are in the API's
[bootstrap page](https://github.com/OpenAgenticFramework/oaf-api/blob/main/docs/operations/bootstrap.md).

## Stop it

```bash
docker compose down        # stop, keep every volume
docker compose down -v     # stop and DELETE every volume: the database, the master key and every password file
```

`down -v` is not a reset you can undo. Only a backup set brings the data back (see
[Backup and restore](backup-restore.md)), so on an install you care about, never run it.

## Upgrade to a newer release

Nothing updates itself. To move to a newer release tag, follow
[Upgrade and rollback](upgrade-rollback.md): it proves the new release's migrations on a copy of
your data, backs up, and gives you a way back. On a throw-away test install you can instead
[remove the install](#remove-the-install) and install the new tag from scratch.

## Remove the install

To take everything off the machine: the containers, the networks, every volume (the database, the
master key and every password file) and the images the install pulled. Run it from the folder
that holds `compose.yaml`, with the same settings as the install:

```bash
docker compose --profile inbound-email down -v --rmi all --remove-orphans
docker ps -a --filter name=oaf-run- --format '{{.Names}}'   # any agent box still listed:
                                                             # docker rm -f <name>
dir="$(pwd)" && cd .. && rm -rf "$dir"   # the folder you cloned into
```

Agent boxes (containers named `oaf-run-...`) are removed when their run ends, so the second line
normally lists nothing. This deletes your data for good, as `down -v` does above. If you opened
a port in a host firewall for the isolation check ([Check the runner](runner-check.md)), remove
that rule too, for example with `sudo ufw status numbered` and `sudo ufw delete <number>`.

## Troubleshooting

**Start with what failed.** `docker compose ps -a` lists every service and one-shot job. A job
that shows anything but `Exited (0)` stopped everything after it; its log says why:
`docker compose logs --no-log-prefix <job>`.

| You see | What it means, and what to do |
|---|---|
| `port is already allocated` or `address already in use` | Another program uses 8080 or 8000. Set `OAF_UI_PORT` or `OAF_API_PORT` ([Settings](#settings)) and run `docker compose up -d` again. |
| `Pool overlaps` (when Compose creates its networks) | Another Docker network uses the platform's address ranges. Choose other subnets ([Settings](#settings), the `OAF_INTERNAL_SUBNET` row). |
| An error about a volume `subpath`, or an unknown Compose key | Docker or Compose is older than the versions under [What the host needs](#what-the-host-needs). Upgrade Docker. |
| `no matching manifest for linux/arm64` | The machine is ARM. The images are amd64 only; use an x86 machine. |
| `denied`, `unauthorized` or `not found` when pulling an image | Check the address and your network, or [build everything from source](#build-everything-from-source). |
| The UI loads on the server itself but not from your laptop, or sign-in fails with an origin or network error | The defaults assume you browse on the server at `localhost`. From another machine, set the four addresses to the one you browse to (below). |
| The setup link does not open, or names `localhost` when you browse from another machine | Same cause. Fix the addresses, then get a new link with `oaf-admin setup-link` ([First sign-in](first-run.md#lost-or-expired-setup-link)). |
| Setup's step 4 says `provider.unreachable` | A provider on a private address, or a host with IPv6 addresses only, needs an egress allowlist entry first: [Add an AI provider key](provider-key.md). Otherwise check the address and the host's outbound network. |
| Setup's step 6, the isolation check, does not pass | Usually a host firewall (`ufw` on Ubuntu) dropping the runner's probe, or `OAF_BIND_ADDR=127.0.0.1` without `OAF_RUNNER_CHECK_HOST_PORTS`. [Check the runner](runner-check.md) shows the rule to add and how to read each failure. |
| `partial install; finish it with oaf-migrate bootstrap --resume` | [If bootstrap stopped half-way](#if-bootstrap-stopped-half-way). Do not delete anything. |

**Browsing from another machine.** When the server is a VM or a box on your network, say at
`192.0.2.10`, put this in a `.env` file next to `compose.yaml` **before the first start**, with your
server's address and your ports:

```bash
OAF_UI_ORIGIN=http://192.0.2.10:8080
OAF_ALLOWED_ORIGINS=["http://192.0.2.10:8080"]
OAF_API_BASE_URL=http://192.0.2.10:8000
OAF_API_PUBLIC_ORIGIN=http://192.0.2.10:8000
```

Then `docker compose up -d`. The default ports are published on every interface, so anyone who can
reach this machine can reach them: do this on a network you trust, as [Settings](#settings) says.

### The assistant is slow to answer

`scripts/speed_probe.py` measures where a chat's time goes. It signs in as an ordinary user over
the public address, asks the assistant something that needs a lookup, sends one short follow-up,
approves any card it shows, ends the conversation so it holds no box, and prints a table from the
run's own events: box start, engine start, message pickup, each model call, each tool call and
the gap after it, and each message's total. It needs only `python3` on any machine that can reach
the install.

```bash
# A file with two lines, "email: ..." and "password: ...", for a builder account.
# Add an "otpauth: ..." line if that account has two-factor sign-in.
chmod 600 ~/.oaf-probe-user
OAF_PROBE_URL=https://app.example.com OAF_PROBE_CREDS_FILE=~/.oaf-probe-user \
  python3 -I scripts/speed_probe.py            # --json for the same as JSON
```

All times come from the install's clock, so your network does not skew them; the round trips seen
from your machine are printed below the table. It exits 1 if the chat fails or takes longer than
`--bound` seconds (default 180). `OAF_PROBE_MESSAGE` replaces the first message. It costs two or
three model calls on the workspace's assistant model.

## What leaves this machine

The platform sends **no telemetry, usage statistics or crash reports** to the project or to anyone
else. It reaches out only to:

- `ghcr.io` and Docker Hub, to download the images on `docker compose up`;
- the AI providers you add, with the prompts and data of your agents' runs;
- the services your agents and workflows are given (a connection, a web address a tool fetches, a
  webhook), each through the runner's address check;
- an email server or an OpenTelemetry collector, only if you configure one.

The web UI loads nothing from outside the install. Its **Read more** links open the help pages in
this repository on GitHub when you click them.

## Report a problem

Open an issue on
[this repository](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/new?template=bug_report.md),
even if you are not sure which component is at fault. Include the release tag or commit (`git describe --tags --always`),
your OS, `docker --version` and `docker compose version`, the settings you changed, the output of
`docker compose ps -a` and the log of what failed.

**Remove secrets first.** Never paste the setup link, the `oaf_maint` password, a provider key or an
access token into an issue. A security problem does not go in an issue at all: see
[SECURITY.md](https://github.com/OpenAgenticFramework/OpenAgenticFramework/blob/main/SECURITY.md).

## Next

[First sign-in](first-run.md).
