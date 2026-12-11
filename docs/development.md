# Developer guide

How to run OpenAgenticFramework on your machine, run its tests, and make the most common change
(a new error code). The platform is split across several repositories, so this guide starts with
where things live.

## Repositories

The code lives in the [OpenAgenticFramework organization](https://github.com/OpenAgenticFramework),
one public repository per deployable or shared piece. [Components](components.md) lists them all.
This guide uses four of them:

| Repository | What it is | Tooling |
|---|---|---|
| `OpenAgenticFramework` (this one) | Design, ADRs, module contracts, the one-file compose setup, the release manifest | Docker Compose |
| `oaf-kernel` | Shared platform rules: error shape and messages, request ids, ids, pagination, audit, redaction | Python 3.12, uv |
| `oaf-api` | The control-plane API (FastAPI). Depends on `oaf-kernel`, pinned by commit over https | Python 3.12, uv |
| `oaf-ui` | The web UI (Vite, React, Tailwind) | Node 22, pnpm 9 |

All of them are public. Cloning them, and the `oaf-kernel` dependency that `uv sync` fetches, need
no GitHub account and no SSH key.

Clone them side by side:

```bash
mkdir oaf && cd oaf
git clone https://github.com/OpenAgenticFramework/OpenAgenticFramework.git
git clone https://github.com/OpenAgenticFramework/oaf-kernel.git
git clone https://github.com/OpenAgenticFramework/oaf-api.git
git clone https://github.com/OpenAgenticFramework/oaf-ui.git
export CLONES=$PWD    # the blocks below start with cd "$CLONES/..." so each works from any shell
```

## Prerequisites

| Tool | Version | Needed for |
|---|---|---|
| Git | any recent | everything |
| [uv](https://docs.astral.sh/uv/) | 0.12.x (the images pin 0.12.19) | `oaf-kernel`, `oaf-api` |
| Python | 3.12 | `oaf-kernel`, `oaf-api`. uv installs it on demand (`.python-version` says `3.12`) |
| Node.js | 22 | `oaf-ui` |
| pnpm | 9 (`oaf-ui` pins 9.15.9 in `packageManager`) | `oaf-ui` |
| Docker Engine with Compose v2 | Compose 2.x (`docker compose`, not `docker-compose`) | the full stack, the smoke check, a local Postgres |
| GNU coreutils | any recent | `scripts/check_topology.sh` and `scripts/smoke.sh`, which bound every step that can hang |

If you do not have pnpm 9, put `npx --yes pnpm@9` where this guide writes `pnpm`, or run
`corepack enable` once so the version in `packageManager` is used.

**On macOS, `brew install coreutils`.** Those two scripts run their long steps under GNU `timeout`,
which macOS does not ship; Homebrew installs it as `gtimeout` and the scripts take either, printing
which one they used (`bounded by: …`). With neither they refuse rather than running a step unbounded,
and say so naming both. **Nothing on a Mac is bounded by default**, so this is a prerequisite rather
than a nicety.

The platform images, `ghcr.io/openagenticframework/oaf-api`, `.../oaf-ui` and the rest, are not
public yet, so `docker compose up` cannot pull them until they are. To run the whole platform
before then, build every image from these repositories with
[Build everything from source](operations/install.md#build-everything-from-source).

## Run everything: `docker compose up`

From this repository:

```bash
cd "$CLONES/OpenAgenticFramework"
docker compose up
```

That starts the whole platform from the images pinned in `release.yaml`: Postgres 16, the API, the
UI, the runner and the other services the [install guide](operations/install.md#start-it) lists.
Nothing is built locally and nothing needs configuring. Then:

| What | Where |
|---|---|
| UI | <http://localhost:8080> |
| API liveness | <http://localhost:8000/healthz> (`{"status":"ok",...}`) |
| API readiness (checks Postgres) | <http://localhost:8000/readyz> (`{"status":"ready"}`, or 503 while the database is unreachable) |
| Runtime UI config | <http://localhost:8080/config.json> |

`docker compose up` and `scripts/smoke.sh` run for real in this repository's required CI job,
**Smoke (docker compose)**.

Stop it, and delete the database volume, with `docker compose down -v`.

`up` pulls the minimal engine's image and runs its `--self-test` (`pull-engines-minimal`). Engine A is opt-in, because its image is in a private registry: `docker compose --profile engine-a up -d` pulls it and runs its self-test (`pull-engines-engine-a`), and nothing depends on that one-shot, so a plain `up` works without registry access. The runner admits both engine images and the diagnostic image; without the profile, a run that names Engine A fails because its image is absent. The broker keeps its spend reservation journal in its own volume, `oaf-broker-journal`, mounted at `/var/lib/oaf-broker`, so a recreated broker keeps its in-flight reservations. `down -v` deletes it with the rest.

The signed platform packages, `oaf/builtin` and `oaf/assistant`, are verified against `platform_root_fingerprint` in `release.yaml`; [What a plain install lacks](operations/install.md#what-a-plain-install-lacks) says how to confirm they installed.

An install started before the networks had fixed subnets (rulings RA2 and RA3) needs `docker compose down` once, without `-v`, before its next `up`: Compose refuses to change an existing network's subnet in place. The volumes, and so the data, are kept.

Every setting has a default in `compose.yaml` and can be overridden from the shell:

| Variable | Default | Meaning |
|---|---|---|
| `OAF_API_PORT` | `8000` | Host port for the API |
| `OAF_UI_PORT` | `8080` | Host port for the UI |
| `OAF_BIND_ADDR` | `0.0.0.0` | Host address the ports bind to. Use `127.0.0.1` on a shared machine |
| `OAF_API_BIND_ADDR`, `OAF_UI_BIND_ADDR`, `OAF_SMTP_BIND_ADDR` | `OAF_BIND_ADDR` | One published port's own host address; each falls back to `OAF_BIND_ADDR`, then `0.0.0.0` |
| `OAF_PUBLIC_DOMAIN`, `OAF_HTTP_PORT`, `OAF_HTTPS_PORT` | unset, `80`, `443` | The bundled HTTPS front door (`--profile tls`): the name it serves and the two ports it publishes |
| `OAF_API_BASE_URL` | `http://localhost:$OAF_API_PORT` | Where the browser finds the API (written into `config.json`) |
| `OAF_ALLOWED_ORIGINS` | `["http://localhost:$OAF_UI_PORT"]` | CORS origins the API accepts. A JSON array, never `*` |
| `OAF_API_PUBLIC_ORIGIN` | `http://localhost:$OAF_API_PORT` | The API's public address, read by the API and the sign-in service for the refresh cookie's name and `Secure` flag. Set it with `OAF_API_BASE_URL` when the API is not on localhost |
| `OAF_UI_ORIGIN` | `http://localhost:$OAF_UI_PORT` | The address first boot prints the setup link under. Set it with `OAF_ALLOWED_ORIGINS` when the UI is not on localhost |
| `OAF_INTERNAL_SUBNET`, `OAF_EDGE_SUBNET` | `172.28.0.0/24`, `172.28.1.0/24` | The two compose networks' subnets. Change them only if they collide with a Docker network already on the host, and keep both inside `172.28.0.0/16`, or the runner refuses to start |
| `OAF_INTERNAL_IP_RANGE` | `172.28.0.128/25` | The part of `internal` Docker may hand out to the other services: the upper half, so a container that starts first can never take the runner's or the broker's fixed address. Move it with `OAF_INTERNAL_SUBNET`, and keep both fixed addresses outside it |
| `OAF_RUNNER_ADDRESS` | `172.28.0.10` | The runner's fixed address on `internal`, which every runner listener binds to. Keep it inside `OAF_INTERNAL_SUBNET` |
| `OAF_BROKER_ADDRESS` | `172.28.0.11` | The broker's fixed address on `internal`, which its control listener binds to and the runner calls. Keep it inside `OAF_INTERNAL_SUBNET` |
| `OAF_POSTGRES_USER`, `OAF_POSTGRES_PASSWORD`, `OAF_POSTGRES_DB` | `oaf` | Database credentials |
| `OAF_BUILD_COMMIT` | `unknown` | Commit id the API reports in `/healthz` |
| `OAF_DATABASE_URL` | built from the three above | Full connection string, if you bring your own database |

If you change a port, change both ends: `OAF_UI_PORT=9090 OAF_API_PORT=9000 docker compose up`
works because the defaults for `OAF_API_BASE_URL` and `OAF_ALLOWED_ORIGINS` follow the ports.

### What reaches the internet, and what stops it

Two networks: `internal`, declared `internal: true` and so with no route out, and `edge`. A service
reaches the internet only by being on `edge` — today `api` and `ui`, and `runner` as well once a
release pins it. **Being on `internal` only is where a service has no route out; it is not a
security control for one that does.**

`runner` is on `edge` because that is its job: `proxy_fetch` reaches addresses a tenant or a builder
supplied, and every platform-side fetch of one goes through it. **What restricts those reaches is an
allowlist, not reachability** — `oaf-runner` enforces it in its own code, from its own table, with
two operations that only the API's service identity may call. So if you are hardening an install, the
place to narrow what the runner may reach is that allowlist; taking `edge` away instead does not
narrow it, it breaks the component the fetches were moved into.

Only `api` and `ui` publish host ports, and `api` is on both networks — so "on `internal`" is not by
itself a statement that a service publishes nothing, and nothing **only** on `internal` publishes a
port. Egress and a published port are different properties: `runner` has the first and not the
second.

The same stack is exercised end to end by `scripts/smoke.sh` (it brings the stack up under a
throwaway project name, checks `/healthz`, `/readyz` and `config.json`, and always tears down).
It needs `curl`, `python3` and images it can pull. `OAF_SMOKE_FREE_PORTS=1 scripts/smoke.sh`
picks free ports on `127.0.0.1`, which is what you want on a shared host.

`compose.yaml` repeats the image tags from `release.yaml` because compose cannot read that file.
`scripts/smoke.sh` fails if the two disagree, so change both together.

## Run the backend alone

You need Postgres only for `/readyz`; `/healthz` works without it. The simplest database is a
throwaway container:

```bash
docker run -d --name oaf-dev-pg \
  -e POSTGRES_USER=oaf -e POSTGRES_PASSWORD=oaf -e POSTGRES_DB=oaf \
  -p 127.0.0.1:5432:5432 pgvector/pgvector:0.8.0-pg16
```

Then, in `oaf-api`:

```bash
cd "$CLONES/oaf-api"
uv sync --frozen
OAF_DATABASE_URL=postgresql://oaf:oaf@localhost:5432/oaf \
  uv run uvicorn oaf_api.app:create_app --factory --reload --port 8000
```

`uv sync` fetches `oaf-kernel` at the commit `pyproject.toml` pins, over https.

Check it:

```bash
curl localhost:8000/healthz   # {"status":"ok","version":"0.0.1","commit":"dev"}
curl localhost:8000/readyz    # {"status":"ready"}
```

Without `OAF_DATABASE_URL` the API looks for the host `postgres`, which exists only inside the
compose network, so `/readyz` answers `503` with the error code `platform.database_unreachable`.
That is the designed behaviour, not a bug in your setup.

The settings the API reads (all prefixed `OAF_`) are in `oaf-api/src/oaf_api/settings.py`:
`OAF_DATABASE_URL`, `OAF_ALLOWED_ORIGINS` (a JSON array; the default allows
`http://localhost:8080` and `http://localhost:5173`), `OAF_BUILD_COMMIT`, `OAF_VERSION` (defaults to the installed package version).

Remove the database when you are done: `docker rm -f oaf-dev-pg`.

### Working on the kernel and the API together

`oaf-api` takes `oaf-kernel` from a git tag, so an edit in your `oaf-kernel` clone is invisible to
it. To try a kernel change against the API without tagging, install your clone over the pinned one:

```bash
cd "$CLONES/oaf-api"
uv sync --frozen
uv pip install -e ../oaf-kernel
uv run --no-sync pytest        # --no-sync: plain `uv run` would put the pinned commit back
```

`uv sync --frozen` returns you to the pinned commit. A change only ships once the kernel PR is merged,
a release manager tags a new version through the kernel's tag gate, and `oaf-api` moves the `rev`
in `[tool.uv.sources]` to the tagged commit and runs `uv lock` (see *How a contract change lands*).

## Run the UI alone, against a separate API

The UI never has the API address compiled in. It fetches `/config.json` when it starts and reads
`apiBaseUrl` from it. In the container, `docker-entrypoint.sh` writes that file from the
`OAF_API_BASE_URL` environment variable.

**With the image** (build it from your `oaf-ui` clone):

```bash
cd "$CLONES/oaf-ui"
docker build -t oaf-ui:dev .
docker run --rm -p 8080:80 -e OAF_API_BASE_URL=https://api.example.test oaf-ui:dev
```

The API you point at must list the UI's origin (here `http://localhost:8080`) in its
`OAF_ALLOWED_ORIGINS`, or the browser blocks the calls.

**With the dev server** (no Docker):

```bash
cd "$CLONES/oaf-ui"
pnpm install --frozen-lockfile
pnpm dev                       # http://localhost:5173
```

The dev server serves `public/config.json`, which points at `http://localhost:8000`, so with the
backend from the previous section running there is nothing to configure. The API's default
`OAF_ALLOWED_ORIGINS` already allows `http://localhost:5173`. To use a different API, edit
`apiBaseUrl` in `oaf-ui/public/config.json` and reload; do not commit that edit
(`git checkout public/config.json` puts it back). The environment variable `OAF_API_BASE_URL` only
applies to the container, not to `pnpm dev`.

## Run the tests

These are the same commands CI runs: `oaf-kernel`, `oaf-api` and `oaf-ui` each have a `test.yml`
workflow with them. Every repository also has a `ci.yml` (Validate Repository Files), and
`oaf-api` and `oaf-ui` have an `image.yml` that builds the image.

`oaf-kernel`:

```bash
cd "$CLONES/oaf-kernel"
uv sync --frozen
uv run ruff check .
uv run mypy src
uv run pytest
```

`oaf-api` (identical commands; the tests need no database):

```bash
cd "$CLONES/oaf-api"
uv sync --frozen
uv run ruff check .
uv run mypy src
uv run pytest
```

`oaf-ui`:

```bash
cd "$CLONES/oaf-ui"
pnpm install --frozen-lockfile
pnpm typecheck
pnpm lint
pnpm test
pnpm build
```

This repository has no `test.yml`. Its unit tests (standard library only) run with
`python3 -I -m unittest discover -s tests`, or `uv run pytest tests -q`; its
`.github/workflows/ci.yml` runs them with the file and markdown validation, the contract checks and
the compose smoke check (`scripts/smoke.sh`).

## Add an error code

Every client-visible error carries a code of the form `<area>.<reason>` (for example
`tenant.not_found`) and a message in each supported language. The messages live in `oaf-kernel`,
because every service shares them. Example: a new code `billing.limit_reached`.

1. In `oaf-kernel/src/oaf_kernel/messages/en.json`, add the code and its English message. Keep the
   keys in alphabetical order.
2. In `oaf-kernel/src/oaf_kernel/messages/es.json`, add **the same key** with the Spanish message.
   The test `test_every_error_code_has_en_and_es` fails if the two files differ in even one key.
3. Run the kernel checks from the previous section.
4. Raise it where it happens:

   ```python
   from oaf_kernel.errors import ApiError

   raise ApiError("billing.limit_reached", status=402, details={"limit": 5})
   ```

   The error handler builds the response body, picks `en` or `es` from `Accept-Language`, falls back
   to English, and puts `errors.billing.limit_reached` in `message_key` for the UI. `details` is
   redacted before it is sent.
5. The UI keeps its own strings in `oaf-ui/src/i18n/en.json` and `es.json` (nested objects, with
   no `errors` section yet). If a screen needs to show this error itself, add an entry under the
   `message_key` the API sends to both files. The key is dotted, the JSON is nested:
   `errors.billing.limit_reached` becomes
   `{ "errors": { "billing": { "limit_reached": "..." } } }`.
6. Release: merge the kernel change, have a release manager tag a new version (*How a contract
   change lands*), then move the kernel pin (`rev`) in
   `oaf-api` (see "Working on the kernel and the API together") so the service sees the new code.
   Until then the API sends the raw code as the message.

## Repository layout

This repository:

```text
compose.yaml          one-file local setup (postgres, api, ui)
release.yaml          image pins for one release; compose.yaml repeats them
scripts/smoke.sh      brings the stack up and checks it; used by CI
docs/
  development.md      this guide
  architecture/       shared rules, ADRs (adr/), one contract per module (contracts/)
.github/workflows/    ci.yml (repository checks and the compose smoke check)
```

`oaf-kernel`:

```text
src/oaf_kernel/       errors.py (ApiError, handlers), messages/{en,es}.json, ids.py,
                      pagination.py, context.py, audit.py, events.py, redaction.py, time.py,
                      openapi_rules.py
tests/                tests for most modules (not every module has its own file)
```

`oaf-api`:

```text
src/oaf_api/          app.py (create_app), settings.py, health.py (/healthz, /readyz)
tests/                test_health.py, test_cors.py
Dockerfile            multi-stage build; fetches the kernel dependency over https
```

`oaf-ui`:

```text
src/                  main.tsx, config.ts (loads /config.json), api.ts, i18n/, pages/
public/config.json    dev-server runtime config
Dockerfile, nginx.conf, docker-entrypoint.sh   the image; the entrypoint writes config.json
```

## How changes get in

Every change arrives as a pull request against `main`, reviewed and
with its checks green. The sections below cover the two kinds that need more than that: a
change to a contract, and a platform release.

`main` is protected in every repository: changes arrive by pull request, the required checks must
pass, and the rule applies to administrators too. Work on a branch, open a PR, wait for green.

The heavy jobs (the `test` and `image` jobs and the smoke job) run on a self-hosted runner, labelled `self-hosted, heavy`,
which is a shared machine. The required checks in this repository are **Validate Repository Files**
and **Smoke (docker compose)**.

The required **Smoke (docker compose)** runs on a GitHub-hosted runner and holds no lane. Every
heavy job waits in one of two serialising lanes, so at most two compose installs from this
repository run on the runner host at a time: `glue-heavy-chaos` holds the two chaos jobs and nothing
else, and `glue-heavy-long` holds the first run, both E2E slices, the release gate, the topology
gate, the upgrade check, the assistant bench and the release proposal. A release's gate and its
chaos run therefore run side by side. A chaos run started any way but the schedule first cancels a
queued or running nightly chaos run, so a release never waits behind it. When a pull request
closes, `Reap closed pull requests` cancels its unfinished runs so a merged branch stops holding a
place in either lane. The shape is asserted in `tests/test_heavy_job_serialisation.py`, over every
workflow file, so a new heavy job added without a lane fails the unit suite.

The runners are six instances on one host (`alkaturbo-oaf` to `alkaturbo-oaf-6`, labels
`self-hosted, heavy, oaf, docker`), each in its own `~/actions-runner-oaf*` directory. Six is more
than the two lanes need; the spare ones take the jobs of other runs while two lanes are busy. A
runner on a second machine would need what this one has: Linux on x86-64 (the only platform the
jobs have run on; the topology gate uses WireGuard), Docker with buildx and Compose (2.40.3 here),
Python 3 and an SSH key that reads oaf-box and oaf-kernel. The browser suites run Playwright in a
container. Register it with a label of its own first and move one lane to it on purpose: a second
machine answering `heavy` takes jobs from both lanes. `oaf-kernel` requires **Validate Repository Files** and **test**;
`oaf-api` and `oaf-ui` also require **image**. First-time contributors sign the Contributor License Agreement
(see `CONTRIBUTING.md`).

### How a contract change lands

A contract is design (design 8, point 2), so it never changes inside a feature pull request. It
reaches `oaf-api`, `oaf-runner` and the UI in this order:

1. **Glue pull request.** The change is written here first (`docs/architecture/contracts/`), with
   both contract scripts green, reviewed and merged under tier 1 or 3 above. Each phase's **Task 0**
   carries that phase's amendments.
2. **Kernel pull request.** `oaf-kernel` implements it: types, fake and contract suite. Its own
   `test` check must be green.
3. **Dependents are tested against that kernel commit, before the tag.** Two mechanisms, and only
   one is live:
   - **Today: the nightly fallback and the tag gate** (ADR 0021 point 7, P1-34, P1-35, P1-36). Every
     repository listed in `oaf-kernel`'s `dependents.yaml` runs `kernel-contract.yml` nightly at
     02:30 UTC against the kernel's `main`, installing that commit **in place of its pin** without
     changing it, and writes `kernel sha: <sha>` into the job summary. A breaking change is found a day
     late, after the kernel merge, so the **tag** is what is gated: `oaf-kernel`'s
     `docs/RELEASING.md` holds every kernel tag until each dependent has a successful nightly run
     whose summary names **exactly** the commit being tagged, linked in a *Kernel release* issue.
     `kernel-contract.yml` also takes `workflow_dispatch` with a `kernel_sha`, which tests a commit
     early, but **a dispatched run does not clear the gate**: `docs/RELEASING.md` counts only runs
     started by the nightly schedule.
   - **Once the two ADR 0021 Apps exist (a maintainer action, then P1-38): the fan-out.** Every kernel
     pull request dispatches each dependent's `kernel-contract.yml` with the head sha, waits at most
     45 minutes and fails closed on a missing or pending result. It is a required check, so a kernel
     change that breaks a dependent cannot merge. `docs/RELEASING.md` then says the gate is automatic;
     until that change lands, the manual gate is the rule.
4. **Kernel tag.** A release manager (`oaf-kernel`'s `.github/CODEOWNERS`) tags the
   commit through the gate: a **minor** version for an additive change, a **major** one for a breaking
   change (ADR 0021 point 8). Agents never tag.
5. **Pin-bump pull request, one per dependent.** Today a person opens it in each dependent: move the
   `rev` in `[tool.uv.sources]` to the tagged commit (each dependent pins the kernel by commit), run
   `uv lock`, push. With P1-38 the `pin-bump.yml` workflow opens them
   from the kernel tag with the pin-bump App's token; the App cannot merge.
6. **Dependent pull request.** The bump runs the dependent's own tests (including `tests/contract`)
   on the new pin, is reviewed and merges under *Who merges*. Code that **uses** the new contract
   lands here or after, never before the bump.

`oaf-ui` does not pin the kernel and is not in `dependents.yaml`; its contract is the API's released
`openapi/v1.json` (ADR 0011), so a contract change reaches it through an `oaf-api` release.
A repository joins `dependents.yaml` once it pins the kernel and has a `kernel-contract.yml`, and this
repository's **Dependents** job fails if that list differs from the pieces in `release.yaml` that
carry a kernel version (P1-37).

### How a platform release is made

A platform release only **selects** pieces that were already released on their own (ADR 0021
point 5). So there are two kinds of release, in this order.

**1. Each piece releases itself: a tag, then an image by digest.**

| Piece | Repository | Who tags | What publishes |
|---|---|---|---|
| kernel package | `oaf-kernel` | a release manager, through `docs/RELEASING.md` | nothing: dependents pin the tagged commit and fetch it over https |
| `api` image (also `oaf-auth`, the internal listener, `oaf-worker`, `oaf-sweeper`) | `oaf-api` | a release manager | `image.yml` on the `v*` tag |
| `ui` image | `oaf-ui` | a release manager | `image.yml`, same rule |
| `runner` and the later pieces (`oaf-orchestrator`, `oaf-triggers`, `oaf-box`, `oaf-engines`) | their own repositories | a release manager | `oaf-runner`: `image.yml` on the `v*` tag; the later pieces have none yet and each adds one of the same shape |

- **Who tags.** A `v*` tag in any repository is made by a release manager of that repository
  (*Who merges*). Agents and the coordinator never tag.
- **Which workflow publishes.** Each image repository's `image.yml` builds the image on every pull
  request without pushing it (the required **image** check) and **pushes to
  `ghcr.io/openagenticframework/…` only on a `v*` tag**, with that job's own `GITHUB_TOKEN`
  (`packages: write`). Merging to `main` publishes nothing. `image.yml` has **no
  `workflow_dispatch` trigger**, so a leaked dispatch key cannot publish (ADR 0021 point 9). Read in
  `oaf-api`'s `image.yml` on 2026-11-04; `oaf-ui`'s was not re-read for this guide, and every image
  repository must match that shape.
- **By digest.** The tag on the image is for people; the release pins the `sha256:` digest that run
  pushed, read from the registry or the run's build log, never typed and never a tag. Say where
  each digest came from (`release.yaml`'s header does it for `api`: tag, commit and image run).

**2. The platform release: `release.yaml`, the gate, the glue tag.**

1. **Propose.** A pull request here bumps `release.yaml` to the chosen piece versions, each with its
   image **digest**, its source commit and the kernel version it was built against. `compose.yaml` is
   regenerated from it (`python3 -I scripts/gen_compose.py release.yaml > compose.yaml`), never edited;
   the **compose-drift**, **Kernel major** and **Dependents** jobs check both files. From P1-45 the
   **propose-release** workflow opens this pull request: started by `workflow_dispatch` by someone
   with write access, it runs only from `main`, in the `release-proposal` environment, whose
   deployment-branch rule admits `main` only (that environment has no required reviewers; they are
   added if the repository's plan supports them). It bumps every piece to its latest release (or
   the versions named; a lower version only with `allow_downgrade`) by digest, never by tag, and
   regenerates `compose.yaml`. A piece can also be named by commit, `api=<commit>` or
   `ui=X.Y.Z+<commit>`, to pin the image its repository built for that commit on `main`: the
   commit is read from the image's `org.opencontainers.image.revision` label, never from the
   argument, and an image without that label is refused. The library piece `box` moves only that
   way, `box=<commit>`, read from what the pinned engines-minimal image installs. The rules,
   including where each version's X.Y.Z comes from, are in `scripts/propose_release.py`'s docstring
  . The reviewer updates the provenance lines in `release.yaml`'s
   header, which the workflow never edits. Until P1-45 merges, the pull request is written by hand
   and each digest is copied from the image run's log, never from memory.
2. **Gate.** `.github/workflows/release-gate.yml` (`scripts/release_gate.sh`) runs against **the
   exact digests** of that pull request's branch. It has no `pull_request` trigger: the
   propose-release workflow calls it (P1-45), and until then a person starts it by hand on the
   branch and links the run in the pull request. It checks compose drift and one kernel major,
   `docker compose up` and the smoke checks, the restore drill (`oaf-admin restore-drill`), and an
   upgrade from the previous release with `oaf-admin upgrade-check`. Each line prints `PASS`,
   `FAIL <why>` or `NOT RUN <why>`, and `NOT RUN` fails the gate. Today it cannot pass: the pinned `api` image has no `oaf-admin` yet
   (P1-26) and no release tag exists to upgrade from. That is the gate working, not a check to skip.
3. **Merge and tag.** The coordinator merges the release pull request only with a passing gate run
   for its head commit; a **release manager** tags that merge commit. That glue tag **is** the platform release. Platform release numbers are `YYYY.M.N` (calendar
   month, then a counter; a proposed value, fixed by P1-45, `docs/overview/decisions.md` part c).
   P1-45 also fixes how the tag is spelled; today `scripts/release_gate.sh` finds the previous
   release as the newest `v*` tag, so a tag without the `v` would not be found.
4. **Install the upgrade (operator).** An operator moves an install to the new release with the
   operator commands of M17, run by a person holding `oaf_maint`:
   - `oaf-admin upgrade-check --to <version>` first: it takes the pre-upgrade backup, restores it into a
     scratch database, runs the new release's migrations there for real, runs the guard and
     `test_module_edges`, records what would break, and always drops the scratch database;
   - then `oaf-admin upgrade --to <version>`: stop, back up, migrate, start the new images. Nothing
     upgrades itself;
   - `oaf-admin rollback` restores the pre-upgrade backup and starts the previous images, in one step.

   Whether `upgrade` refuses to run without a passing check for that version is still open in M17
   (OQ 7); P1-26 builds the default, a refusal unless a passing check for the same target was recorded
   in the last 24 hours. Run the check yourself first either way. These are commands only; phase 2 adds a read-only "last upgrade
   check" screen (D2, decided 2026-11-04). The operator guide (`docs/operations/`, P1-42) carries the
   step-by-step version.

Nothing is published to PyPI or npm.

## Where to read next

- [`overview/README.md`](overview/README.md) — how everything connects, with diagrams.
- [`overview/roadmap.md`](overview/roadmap.md) — phases, epics and what can start now.
  the design, and its tasks in order.

## Design rules

These hold for every change in this repository. A change that cannot keep one of them is a design question, not a patch.

- **Contracts are design.** A contract file changes only in a phase's Task 0 or as a separately reviewed design change, never inside another task's pull request. Run both
  contract scripts on every change under `docs/architecture/`; a planted fault the checks miss means the
  check is broken. Keep amendments dated and cite their ruling.
- **The design and the plans are decisions already taken.** Do not reword a ruling to fit an
  implementation. A plan that is wrong gets a dated note and a coordinator decision, not a silent edit.
- **Owner decisions are a maintainer's.** Never decide a `needs:human` question (D1–D14, the Apps of,
  spend, licences). A task that waits on one says so and stops there.
- **Generated files are never hand-edited:** `compose.yaml`, `compose.app-runtime.yaml`,
  `deploy/helm/oaf/values.generated.yaml`. Change `release.yaml` or the generator, then regenerate; the
  drift checks must fail on a hand edit.
- **`release.yaml` pins by digest, one kernel major per release,** and nobody types a digest by hand
  (the propose-release workflow does it). Tags and releases are a maintainer's.
- **`docker compose up` works on a clean clone with no file edited and no `.env`;** every variable has a
  working default. Only `api` and `ui` publish ports; internal listeners stay on the internal network;
  one compose secret per service token; the master-key volume is separate from the database volume and
  the backup set; the Docker socket is mounted into `runner` only.
- **The three topology rules are asserted on resolved `docker compose config` output**, not on the
  generated file's text (`scripts/check_topology.py`): who publishes a host
  port, who gets the engine socket, and which password file each service sees. A text assertion over
  YAML is a check on one spelling of a key and YAML accepts others, so a new rule about the install's
  shape belongs in that checker. The text assertions in `tests/test_release_manifest.py` stay as a
  fast backstop and are not the guard. It is developed and measured against the Compose on the
  self-hosted runner the Smoke job actually lands on, **2.40.3** — read from that box, not assumed —
  because field names and key presence can move across a Compose major version. Any shape it does
  not recognise is a FAIL, never a skip — and a `network_mode` other than `none`, a top-level volume
  carrying `driver`, `driver_opts` or `external`, a service carrying `volumes_from`, `secrets`,
  `configs`, `devices`, `cap_add`, `privileged`, `pid`, `ipc` or `userns_mode`, and any two mounts
  on one service that nest, are each refused outright. Each is a route into a container, or a way to
  hide one, that the fields these rules read do not mention. A generator change that needs one of
  them changes that checker first.
- **An upgrade across a changed box or engines image is its own question** (ruling U6-6).
  The release gate upgrades from whatever main last pinned, so whether that
  pair changes the `box` piece or an `engines-*` image is luck: `scripts/check_upgrade_pins.py` reads
  the two manifests and the gate appends what the pair crossed to its upgrade line. A PASS that says
  `covers: nothing` is not evidence about a box change; a pair it cannot compare is `NOT RUN`, which
  fails the gate. The piece names it watches come from the
  generator's own `ENGINE_PIECES`, `BOX_IMAGE_PIECES` and `LIBRARY_PIECES`, never a second list.
- **Exit and probe scripts fail closed.** Each check prints `PASS`, `FAIL <why>` or `NOT RUN`, and
  `NOT RUN` fails. Every suite has a negative control that must fail when planted. Any cloud resource is
  created only after an explicit decision, and a `trap` destroys it on every exit path.
- **Live tests** (`-m live`: the real factory issue, the DigitalOcean install) run by hand, never in CI.
- **No public repository is written** by any task here. The factory targets private `oaf-…` repositories
  only, opens pull requests and never merges, never force-pushes, never deletes a ref.
- **`factory/` is Apache-2.0** with its own `LICENSE` (pending D12). Its texts carry no tool or assistant
  names; the forbidden patterns live in the template's settings, not in docs or plans.
- **User-facing docs** come in `en` and `es` where the plan says so, say "workspace", never "tenant"
  (design 5), and every example must run as written.
