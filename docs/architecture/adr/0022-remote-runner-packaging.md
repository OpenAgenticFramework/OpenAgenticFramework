# ADR 0022: Remote-runner language and packaging

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)** (phase 0, 2026-10-29; revised 2026-10-29 in fix rounds 1 and 2). **The language and channel were decided in the design** (design 8.5); this
ADR records that and decides how the program installs, runs as a service on Linux and macOS, stores
its identity and updates itself.

## Question

The remote runner of ADR 0017 is a program installed on machines the platform does not control. In
what language is it written, how is it distributed and installed, and how does it run as a long-lived
service on Linux and macOS?

## Design constraints

Section 12 has no line for this question. The design lines it records and must satisfy:

> `oaf-remote-runner` | the program installed on other machines (Python, installed from PyPI with
> `pipx` or `uv tool`) | M10 | Apache-2.0 | package (8.5)

> **Install and register.** A small runner program is installed on the machine and registered with a
> **one-time registration token** copied from the UI (or made by API). (6.10)

> **Visible state.** The UI lists runners as idle, busy or offline, with their labels, version and
> current run. Runners update themselves to the platform's version. (6.10)

> **Publishing (Proposed, pending a decision):** while the code is private, pieces install from the
> organization's private repositories and private container registry. Publishing to PyPI and npm under
> the `oaf-` names starts on the day the code goes public, using trusted publishing from CI (no stored
> upload tokens). (8.5)

## Options considered

The language and channel are decided; these are recorded for the trade-off.

1. **Python, from PyPI, installed with `pipx` or `uv tool`** (decided). Same language as every other
   service, so the runner's message types come straight from `oaf-kernel`'s contracts. Needs a Python
   on the machine; `uv` can fetch one itself. The Docker SDK for Python (Apache-2.0) talks to the
   container engine.
2. **A single self-contained binary (for example Go; GitHub's runner is a .NET program).** No interpreter needed and simpler
   self-update, but a second language and its own copy of every contract. Not chosen.
3. **Shipped as a container image.** Simple where Docker exists, but a runner that starts sibling
   containers needs the Docker socket mounted in, and macOS hosts would run it inside the Docker VM,
   losing host facts (OS, GPU, tools). Not chosen.

## Decision

**Python 3.12+, package `oaf-remote-runner` (console command `oaf-runner`), Apache-2.0, installed with
`pipx install oaf-remote-runner` or `uv tool install oaf-remote-runner`, run as a per-machine service
under systemd on Linux and launchd on macOS.**

1. **Distribution.** Until go-public, installation is from the organization's private repository
   **pinned by commit sha**, never by a movable tag or branch
   (`pipx install git+ssh://…/oaf-remote-runner@<40-hex sha>`, or `uv tool install` with the same URL);
   `release.yaml` records the sha with the version. From go-public, from PyPI through trusted publishing; where PyPI offers attestations for
   the upload, the updater checks them. The version a platform release expects is pinned in
   `release.yaml` (ADR 0021).
2. **Commands.** `oaf-runner register` (ADR 0017 point 2), `run` (foreground loop), `service install |
   uninstall | status`, `remove` (deregister and delete identity), `doctor` (container engine, clock,
   reachability, certificate expiry).
3. **State and identity.** Linux: `$XDG_STATE_HOME/oaf-runner` (default `~/.local/state/oaf-runner`), or
   `/var/lib/oaf-runner` for a system service. macOS: `~/Library/Application Support/oaf-runner`.
   The private key is created there with mode `0600` in a `0700` directory and never leaves the
   machine. The install method (`pipx` or `uv`) and its executable's absolute path are recorded at
   registration for the updater and the service file.
4. **Linux service.** `oaf-runner service install` writes a systemd unit:
   - **system unit** (default when run with root): `/etc/systemd/system/oaf-runner.service`,
     `User=oaf-runner` (a dedicated account in the `docker` group), `ExecStart=<absolute path> run`,
     `Restart=always`, `RestartSec=5`, `NoNewPrivileges=yes`, `ProtectSystem=strict`,
     `ReadWritePaths=/var/lib/oaf-runner`, `ProtectHome=yes`. Because `ProtectSystem=strict` makes
     everything else read-only, **the installer's own directories live under the state directory**,
     owned by the `oaf-runner` user, both when installing and in the unit's `Environment=`:
     `PIPX_HOME=/var/lib/oaf-runner/pipx`, `PIPX_BIN_DIR=/var/lib/oaf-runner/bin`,
     `PIPX_MAN_DIR=/var/lib/oaf-runner/man`,
     `UV_TOOL_DIR=/var/lib/oaf-runner/uv-tools`, `UV_TOOL_BIN_DIR=/var/lib/oaf-runner/bin`,
     `UV_CACHE_DIR=/var/lib/oaf-runner/cache` and `UV_PYTHON_INSTALL_DIR=/var/lib/oaf-runner/python`.
     `ExecStart` points at `/var/lib/oaf-runner/bin/oaf-runner`. So the self-update of point 6 can
     write its new environment from inside the hardened unit;
   - **user unit** without root: `~/.config/systemd/user/oaf-runner.service`, plus
     `loginctl enable-linger <user>` so it runs without a login session.
   Membership of the `docker` group is equivalent to root on that host; the install text says so,
   and rootless Docker or Podman's Docker-compatible socket are supported where present.
5. **macOS service.** launchd, with `RunAtLoad` and `KeepAlive`:
   - **LaunchAgent** (default): `~/Library/LaunchAgents/dev.openagenticframework.runner.plist`. It
     runs while the user is logged in, which is when Docker Desktop and similar per-user engines
     (OrbStack, Colima) are running.
   - **LaunchDaemon** (`/Library/LaunchDaemons/…`, `UserName` set) for headless machines whose
     container engine runs without a login. Which engines do that reliably I have not checked; the
     `doctor` command reports whether the engine is reachable from the service's context.
   Logs go to the state directory, rotated by the runner.
6. **Self-update.** On a version signal (ADR 0017 point 11) and only between jobs: run
   `pipx install --force oaf-remote-runner==X.Y.Z` or `uv tool install --force
   oaf-remote-runner==X.Y.Z` after go-public; before go-public, the sha that `release.yaml` pins,
   e.g. `pipx install --force "git+ssh://git@github.com/OpenAgenticFramework/oaf-remote-runner@<40-hex sha>"`
   (and the same URL with `uv tool install --force`); then exit with a dedicated
   code; the service manager restarts it on the new version. A failed update keeps the old version,
   which then refuses new jobs if it is below the minimum, and reports why. The update runs with the
   same `PIPX_*`/`UV_*` variables as the install (point 4), so it writes only under the state
   directory.
7. **Container engine.** Through the Docker API on the local socket. Boxes are Linux containers on
   both systems; on macOS they run inside the engine's Linux VM.
8. **Platforms.** Linux (x64, arm64) and macOS (arm64; x64 while it remains available). Windows is not
   supported in the first version.

## How the decision meets each constraint

| Constraint | How |
|---|---|
| Python, installed from PyPI with `pipx` or `uv tool` (8.5) | The package and both installers (point 1, Decision) |
| Apache-2.0, package (8.5) | Same licence; a Python package, no image |
| Installed on the machine and registered with a one-time token | `pipx`/`uv tool install`, then `oaf-runner register` (point 2) |
| Runners update themselves to the platform's version | Version signal, `install --force` to the pinned version, restart by the service manager (point 6) |
| Private until go-public; PyPI through trusted publishing after | Git install pinned by commit sha first, PyPI later (point 1) |
| Runs as a service on Linux and macOS | systemd system or user unit; launchd agent or daemon (points 4, 5) |

## What this does not settle

- **Native macOS work.** Jobs needing macOS tools (an iOS SDK) cannot run in a Linux container. A
  native mode (a per-run macOS user, or a macOS VM per run) is open and would change the isolation
  argument; it needs its own ADR before such jobs are accepted.
- Keeping the private key in the macOS Keychain or a Linux secret service instead of a file.
- How a private-repository install authenticates before go-public on a tenant's machine (fleet
  machines already have Git access; outside tenants will not need it until go-public).
- Exact `doctor` checks and log rotation sizes.

## Consequences

- **`oaf-remote-runner`:** the CLI, service-file templates for systemd and launchd, the updater, and
  tests that render each service file and check its absolute paths and hardening options.
- **Glue repository:** `release.yaml` pins the runner version; the install docs show both installers
  and both service modes.
- **M16/M10 screens:** the registration screen shows the exact install, register and service commands.
- **Phase 6 (task 1b):** the fleet's machines (Linux) register through this path; a macOS machine is
  registered at least once to prove the launchd agent; **a test performs a self-update under the real
  hardened system unit** (not a foreground run) with each installer and checks the new version is
  running after the restart.
