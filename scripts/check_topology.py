#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The three compose topology rules, asserted against resolved `docker compose config` output.

    docker compose -f compose.yaml config --format json | python3 -I scripts/check_topology.py
    python3 -I scripts/check_topology.py resolved.json

Prints, for each of the three rules in turn, either one `PASS` line or every `FAIL <why>` line
that rule found -- rules 1 and 3 can each find several -- and exits 1 if any rule failed, 2 if it
could not read the document at all. `scripts/check_topology.sh` is what CI runs; it drives this over the
committed install, over a release that emits every service, and over eighteen controls.

## Why this reads resolved output and not the file

The rules are:

1. no service other than `api` and `ui` publishes a host port;
2. the container engine's socket reaches `runner` and nothing else;
3. each service sees exactly its own login's password file, and the two that populate a secret
   volume see the whole of it.

`tests/test_release_manifest.py` asserts all three by matching text in the generated YAML. Every
such assertion is a check on one *spelling* of a key, and YAML accepts others that `docker compose`
reads identically: eight review rounds on OpenAgenticFramework#154 found eight of them, and the
author recorded one the text form cannot reach at all -- a volume **alias** whose top-level
definition carries `name:` resolving to the same underlying volume names that volume nowhere.

`docker compose config` resolves the indirection before anything here looks at it, measured on
**Compose 2.40.3**, which is the version on the self-hosted runner the `Smoke (docker compose)` job
uses:

* an inline flow list, `ports: ["9999:9999"]`, comes back as the same mapping the long form does;
* a quoted `source: "/var/run/docker.sock"` comes back unquoted;
* an alias keeps its own `source:` in the service's mount -- so **resolution is still this script's
  job** -- but the top-level `volumes` map carries each alias's resolved `name:`, and two keys with
  one resolved name are one volume. That is the whole reason rule 3 below keys on the resolved
  name rather than on the compose-level key.

## What it refuses to guess

A check whose failure mode is silence is indistinguishable from a healthy one, and across a Compose
major version field names and key presence can move. So a shape this script does not recognise is a
`FAIL`, never a quiet pass: a missing `services`, a mount that is not a mapping (which would mean
compose did not normalise it), a mount `type` it does not model, a volume mount whose `source` is in
no top-level entry, a top-level volume with no resolved `name`, a ports entry that is not a mapping,
and a service named in none of the tables below. "I could not see" is not "nothing is wrong".

**What "a shape" covers, exactly, because the honest scope is narrower than the sentence above
sounds:** the keys of the top-level document, of each service, of each top-level volume and network
entry, of each mount and its nested `volume`/`bind` mapping, and of each ports entry -- every level
measured over both documents. It does not allowlist the insides of `healthcheck`, `depends_on`,
`ipam` or a service's `networks` values, because none of those is a route to a host port, the engine
socket or a password file. A new route beneath one of those would be a quiet pass, and that is the
remaining edge of this instrument rather than something it claims to cover.

The widest of those refusals is the **key allowlist** below, and it exists because the alternative
did not converge. Three review rounds found route after route into a container that none of the
three rules reads, every one of them measured and every one of them passing cleanly:
`volumes_from` inheriting another service's mounts; a named volume whose `driver_opts` bind a host
directory, which reaches the engine socket behind a `type: volume` mount; `secrets:` and `configs:`
putting a file at any target; `devices:`; `privileged`, `cap_add`, `pid`, `ipc` and `userns_mode`,
where `pid: service:runner` plus SYS_PTRACE reaches that container's mounts through
`/proc/<pid>/root` with nothing mounted at all; `tmpfs:` shadowing a mount from outside the
`volumes:` list; a bind of `/var/lib/docker/volumes/<name>/_data`, which is every login's password
file and mentions no volume; and a host network joined through `networks:` rather than
`network_mode:`. The round that was asked whether any routes were left found another one.

(`configs:` is now read, narrowly, since the thin slice delivers the engine descriptor as one: a
config whose content is inline in the document, at a target compared with the mounts like any
other. A config filled from a file or an environment variable is still refused -- see `CONFIG_KEYS`.)

Each of those got its own check, and that was the mistake: a denylist of ways into a container is
unbounded, so the next round finds the next member. The allowlist is the same inversion
OpenAgenticFramework#154 made for spellings, and what makes it cheap is that `docker compose config`
emits **only the keys that are actually set** -- so the key set of a resolved document is small and
enumerable, and an unmodelled key is refused whatever it holds. `network_mode` is the one of those
fields that IS modelled, because `secrets-init` has one; rule 1 then checks its value.

Binds are refused the same way and for the same reason: a bind's source is a host path, and this
document says nothing about what is under it. Only the one bind the install uses is read.

**Three bounds it does not close, stated rather than claimed.** An arbitrary symlink on the host --
a path bound into a service that happens to lead to the socket -- is invisible in a resolved
document, which holds paths and not their targets; the two spellings of the engine socket that
Linux itself creates are written out below, and no more than that is claimed. A **named volume that
already exists** can have bind-backed or plugin-backed storage the document does not describe at
all; a volume declared with options is refused, but a bare `name:` is taken at its word. And this
reads a resolved document, not a running engine: it says what the install asks for.

Shadowing is NOT on that list, and an earlier version of this file wrongly said it was safe to
over-report. It is not. A mount nested under another hides what is beneath it, and both rules 2 and
3 read presence as well as absence -- a shadowed socket would be reported as reaching `runner` when
it does not, and a shadowed password file as being seen when it is not. So a service whose mounts
sit at or under one another **by their written targets** is refused. Two targets that are the same
directory only through a symlink INSIDE the image -- `/run` and `/var/run` in an image where one
links to the other -- are not caught: that is filesystem state in an image, and a resolved compose
document does not describe it. A fourth bound, stated for the same reason as the other three.

The tables are written out here rather than read from `scripts/gen_compose.py`: a check that takes
its expectation from the code it is checking agrees with every value that code could hold.
"""

import re
import json
import sys
from collections import Counter

# Rule 1. The two services the install publishes, from the shared rules ("Only `api` and `ui`
# publish ports").
PUBLISHERS = ("api", "ui")

# Rule 2. Written out, not imported: moving the generator's constant must not move the assertion.
# BOTH spellings, because `/var/run` is a symlink to `/run` on every distribution we run on -- read
# from the Smoke runner, where `/var/run/docker.sock` and `/run/docker.sock` are the same socket. A
# bind of either, or of any directory above either, is the same route in.
DOCKER_SOCKET = "/var/run/docker.sock"
ENGINE_SOCKETS = (DOCKER_SOCKET, "/run/docker.sock")
SOCKET_HOLDERS = ("runner",)

# Rule 3. The two volumes that carry passwords, by their compose-level key in the generated file.
PASSWORD_VOLUMES = ("oaf-secrets", "pg-admin")

# Rule 3, continued: the service tokens of ADR 0020 point 3. **One volume per token**, named after
# the service that reads it, because the ADR is explicit that no shared volume holds every token --
# so a whole-volume mount written by accident exposes one service's token rather than the
# install's. Each volume holds one file, and each is present exactly when its service is: a missing
# one is a service that cannot start, since its subpath names a file no volume holds, and a left-
# over one is a secret nothing reads.
TOKEN_FILE = "service.token"
TOKENS = "/run/oaf/tokens"
# The setting each reader names its own token file in, and the one value it may hold. Written out,
# like every other expectation here.
TOKEN_ENV = "OAF_SERVICE_TOKEN_FILE"
# A token volume is one of a FAMILY, and the names below are its members. That makes the set of
# names OPEN in a way nothing else in this file is, so the prefix is refused rather than read: a
# member this check does not name would not be a secret volume to it at all. Measured --
# `oaf-token-sweeper`, mounted whole and writable on two services with no writer holding it,
# passed all three rules. That is the "chase the next member of an unbounded set" fault this file's
# header was written against, reappearing in the one place where the set grows by itself.
TOKEN_PREFIX = "oaf-token-"
TOKEN_VOLUME = {
    "api": "oaf-token-api",
    # The api's internal listener presents the same identity's token for its one outward call,
    # oaf-orchestrator's `get_run_pins`, which names the caller `api` (oaf-kernel#185): the runner's
    # box start asks it for a run's package mounts, and only the orchestrator knows the run's pins.
    "api-internal": "oaf-token-api",
    "auth": "oaf-token-auth",
    "worker": "oaf-token-worker",
    "runner": "oaf-token-runner",
    # The one token two services hold: the orchestrator's listeners and its run worker are one
    # service identity, `orchestrator`, to every callee (oaf-kernel's M01 and M06 declarations name
    # that caller and no other), so both present the token registered under that name. Still one
    # volume per TOKEN; what is shared is the identity, and no third service may hold it.
    "orchestrator": "oaf-token-orchestrator",
    "orchestrator-worker": "oaf-token-orchestrator",
    # The same shape for the runner: the broker is a second process of the runner image and calls
    # M01, M03 and M04 as service `runner`, the caller oaf-kernel v0.5.0 declares for every one of
    # those operations (oaf-runner#32), so it presents the token registered under that name.
    "broker": "oaf-token-runner",
    # oaf-triggers' one process, which calls M01 and M13 on the api's internal listener and M09 on
    # the orchestrator's, each as the caller `triggers`.
    "triggers": "oaf-token-triggers",
}
# The services that exist in order to make internal calls: emitted at all, each MUST hold its
# own token. Written out here rather than left to the generator's manifest guard, which is the whole
# reason this file exists -- a check that relies on the code it is checking agrees with every value
# that code could hold, so relaxing or losing that guard would otherwise defeat this rule in
# silence. `api` is not here: its token has one use site and a release with no runner needs none.
# `runner` since oaf-runner v0.1.0, which refuses to start without one (its allowlist audits
# through M13 on the internal listener).
# `orchestrator` and `orchestrator-worker` since the thin slice: both call M01 and M06 on the api's
# internal listener, and M10 on the runner's, and every one of those operations names its caller.
# `triggers` since phase 2 Task 11: oaf-triggers refuses to start without one.
TOKEN_REQUIRED = (
    "auth", "worker", "runner", "broker", "orchestrator", "orchestrator-worker", "triggers",
)
# The only writer of a token VALUE, and so the gate: it generates each token and registers its
# hash, which has to be one process, because a token is usable only once its hash is in
# `oaf.service_identities`. A release whose image cannot run it declares no token at all.
TOKEN_WRITER = "first-boot"
# Readers of a token volume that a release may leave out while the volume's other readers are
# emitted. `api-internal` is the api's internal listener, an entry point a release names or not
# (`entry_points` on the api piece), so `api` without it is a whole release; emitted, it holds the
# `api` token like any reader. Every other shared token is one identity's processes, which appear
# together.
OPTIONAL_TOKEN_READERS = ("api-internal",)
# The two that hold every token volume whole: `secrets-init` prepares each one for the api image's
# user, and the writer puts the token in it.
TOKEN_WRITERS = ("secrets-init", TOKEN_WRITER)

# Rule 3, continued: M3's master-key volume (OpenAgenticFramework#173). Policed here for the reason
# the header of this file was written for -- **a volume this check does not name is not a secret
# volume to it at all**, so until it was listed, key material sat in a volume any service could
# mount with all three rules still passing. Measured: adding the mount turned rule 3 red on the
# second `oaf-secrets` file and said nothing whatever about this one.
#
# Unlike every password and token mount it is held WHOLE and WRITABLE, by `api` and by
# `api-internal`, because an api process is the only writer as well as the only reader: it creates
# each key file and writes the sealed backups into the same directory. So it belongs in
# `WHOLE_VOLUME` below rather than in `OWN_SECRET`, and a read-only mount of it is a failure to
# work rather than a tighter install -- which that table already says.
#
# `secrets-init` held it until OpenAgenticFramework#211 and does not any more: the api image
# prepares its own key directory and drops privileges (oaf-api#230), so the one-shot that used to
# chown a fresh root-owned volume has no reason to see it. Removing its row here is what enforces
# that -- a service in none of the three tables may not touch the volume at all.
KEY_VOLUME = "oaf-master-keys"

# Who may be ROOT while holding that volume, which is the other half of the same custody question
# (ruling on oaf-api#227, carried out in OpenAgenticFramework#211). Holding the keys and being root
# are each checked, and so is the combination: these two start as root only to prepare the
# directory and then drop to uid 10001 before exec, so the grant is theirs and a third service
# carrying it with this volume is refused here rather than caught by review.
#
# Both directions fail. A holder that is NOT root cannot prepare a fresh root-owned volume, so the
# first start refuses and the install dies -- and `api-internal` CAN reach the volume before `api`
# does, because it waits only on `migrate-api` while `api` also waits on `first-boot`. Waiting on
# fewer services makes it eligible earlier rather than ordered earlier; there is no happens-before
# here, and none is needed. A shape that can fail on a clean install is one the gate must refuse. A root holder that is not one of these two
# is an escalation nobody ruled on.
KEY_ROOT_SERVICES = ("api", "api-internal")

# Root by uid, not by spelling: `user` may be "0", "0:0", "root" or "root:root", and comparing
# against one of them is a check on one spelling of the same fact. The uid field is what decides,
# and a name is refused outright because this file cannot resolve one against the image's passwd.
ROOT_UID = "0"

SECRET_VOLUMES = (
    PASSWORD_VOLUMES
    + (KEY_VOLUME,)
    # Each volume once, although two services share one: a duplicate here would check a service's
    # mounts of that volume twice and report one fault as two.
    + tuple(sorted(set(TOKEN_VOLUME.values())))
)

# One service, one volume, one file -- the logins the architecture fixes for each process
# (section 1, Background work). Anything not listed here may not touch that volume at all.
OWN_SECRET = {
    ("api", "oaf-secrets"): "oaf_app.password",
    # The internal listener is a second process over the api image on the api's own login
    # (oaf-api#153), so it holds that login's file and no other. It is the callee of the internal
    # calls (ADR 0020 point 1) and verifies a caller through `oaf.verify_service_token`; its one
    # outward call presents the `api` token (TOKEN_VOLUME).
    ("api-internal", "oaf-secrets"): "oaf_app.password",
    ("auth", "oaf-secrets"): "oaf_auth.password",
    ("worker", "oaf-secrets"): "oaf_worker.password",
    ("sweeper", "oaf-secrets"): "oaf_sweeper.password",
    ("runner", "oaf-secrets"): "oaf_worker.password",
    # The broker reads the operator egress allowlist (`m10_runner.egress_allowlist`) on the
    # runner's own login, which holds those four columns.
    ("broker", "oaf-secrets"): "oaf_worker.password",
    ("migrate-api", "oaf-secrets"): "oaf_owner.password",
    # The second migration one-shot. `m10_runner`'s chain ships in oaf-runner, not here, and runs
    # as the same owner login after this one (ADR 0010; oaf-api's guard manifest lists the module
    # in `EXTERNAL_MODULES`). So the owner login is held by the MIGRATION STEPS rather than by
    # `migrate-api` alone -- a sentence that used to be below this row and was true until
    # OpenAgenticFramework#156. Both are one-shots that exit; no long-running service holds it,
    # and that is the claim worth keeping.
    ("migrate-runner", "oaf-secrets"): "oaf_owner.password",
    # The third, for `m09_orchestrator`'s chain from the orchestrator image (thin slice S9): the
    # same owner login, the same one-shot shape.
    ("migrate-orchestrator", "oaf-secrets"): "oaf_owner.password",
    # The fourth, for `m11_triggers`' chain from the triggers image (phase 2 Task 11).
    ("migrate-triggers", "oaf-secrets"): "oaf_owner.password",
    # The orchestrator's two processes, on the logins its own schema grants (oaf-orchestrator
    # migration 0001 grants its tables to `oaf_app` and `oaf_worker`, and 0002 gives the claim to
    # `oaf_worker` alone): the listeners on the api's login, the run worker on `oaf_worker`.
    ("orchestrator", "oaf-secrets"): "oaf_app.password",
    ("orchestrator-worker", "oaf-secrets"): "oaf_worker.password",
    # oaf-triggers' listeners on the api's login, which its migration 0001 grants M11's tables;
    # its second login, `oaf_worker`, is in ALSO_ALLOWED below.
    ("triggers", "oaf-secrets"): "oaf_app.password",
    # The tenancy lifecycle consumer reads M2's outbox as `oaf_worker` (A76's grantee); its second
    # login is in ALSO_ALLOWED below (oaf-api#406).
    ("orchestrator-consumers", "oaf-secrets"): "oaf_worker.password",
    # M18's maintenance pass on its own login (oaf-api#406), never `oaf_maint`.
    ("files-maintenance", "oaf-secrets"): "oaf_files_maintenance.password",
    # The token writer has a login of its own (oaf-api#133): two EXECUTEs, spent once setup
    # completes. Not the api's: `oaf_app` can do neither of its writes.
    ("first-boot", "oaf-secrets"): "oaf_firstboot.password",
    ("postgres", "pg-admin"): "postgres.password",
    ("bootstrap", "pg-admin"): "bootstrap-admin.password",
    # One service, one token volume, one file.
    **{(service, volume): TOKEN_FILE for service, volume in TOKEN_VOLUME.items()},
}

# Files a service may hold IN ADDITION to its own login, by subpath and read-only
# (OpenAgenticFramework#173). Kept apart from `OWN_SECRET` deliberately, after trying it as one
# table and measuring the result: making that table a set of files turned it from a floor-and-
# ceiling into a ceiling alone, so `test_a_service_with_no_password_file_at_all_fails` started
# PASSING -- a service holding no login at all became legal. The two questions are different and
# need two tables:
#
#   OWN_SECRET    -- the one file it MUST hold, exactly once, read-only (the floor)
#   ALSO_ALLOWED  -- further files it MAY hold, each read-only (the ceiling's extra room)
#
# `api` holds M3's own service login because its process opens the vault's second engine with it
# (`settings.vault_service_conninfo`); without it `build_master_keys` returns `VaultNotConfigured`
# and every operator vault route answers `vault.unavailable`. It is an allowance rather than a
# requirement here because a release that has not wired the vault exposes nothing by lacking it;
# that the shipped install DOES wire it is asserted by the generator's own tests.
#
# Both processes that build the vault also hold `oaf_notify`'s file (oaf-api#281): installation
# keys are read only through definers that login may execute, so without it sealing a TOTP seed
# answers `vault.unavailable`. `api-internal` builds the same vault because it serves M3 to
# `oaf-auth`, so it holds the same two. Both also hold `oaf_admission`'s file
# (OpenAgenticFramework#339): M1's and M2's outbox readers are executable by it and `oaf_worker`
# only, never `oaf_app`, and the admission cache reads them on it.
ALSO_ALLOWED: dict[tuple[str, str], tuple[str, ...]] = {
    ("api", "oaf-secrets"): ("oaf_vault_service.password", "oaf_notify.password",
                             "oaf_admission.password"),
    ("api-internal", "oaf-secrets"): ("oaf_vault_service.password", "oaf_notify.password",
                                      "oaf_admission.password"),
    # The maintenance logins of oaf-api#406, each held by the one process that applies it: the
    # runner's row sweep and tenancy consumer (A86-A88), and M9's lifecycle consumer (A85). Each
    # is an allowance, not a floor: a release that runs neither job exposes nothing by lacking it.
    ("runner", "oaf-secrets"): ("oaf_runner_maintenance.password",),
    ("orchestrator-consumers", "oaf-secrets"): ("oaf_orchestrator_consumers.password",),
    # oaf-triggers' webhook handler runs its no-credential steps (`oaf.resolve_webhook_endpoint`,
    # `oaf.enqueue_webhook_firing`, `oaf.firing_outcome`) as `oaf_worker`, the login those
    # definers are granted to (oaf-triggers migration 0002). Its own two (oaf-triggers#24): the
    # schedule loop's login and the tenancy lifecycle consumer's.
    ("triggers", "oaf-secrets"): (
        "oaf_worker.password",
        "oaf_triggers_worker.password",
        "oaf_triggers_maintenance.password",
    ),
}

# The two that populate a volume hold all of it, read-write: `secrets-init` generates the superuser
# password, `bootstrap` writes one file per login.
WHOLE_VOLUME = {
    ("secrets-init", "pg-admin"),
    ("secrets-init", "oaf-secrets"),
    ("bootstrap", "oaf-secrets"),
    # M3's master-key volume (OpenAgenticFramework#173). `api` creates the key files and the
    # sealed backups in it. Every other service falls through to "may not touch it", which is the
    # point of naming it at all -- and `secrets-init`'s row was removed by
    # OpenAgenticFramework#211, so the one-shot is now one of those every-other services.
    ("api", KEY_VOLUME),
    # The internal listener builds the same vault to serve M3 to `oaf-auth` (oaf-api#281). It
    # creates no key, but the api image's entry point sets the directory's mode on every start and
    # probes that a file can be made in it, so a read-only mount does not start (oaf-api v0.3.0,
    # `oaf_api/entrypoint.py`).
    ("api-internal", KEY_VOLUME),
} | {(writer, volume) for writer in TOKEN_WRITERS for volume in TOKEN_VOLUME.values()}

# Services that may hold no secret volume at all. A service in none of these three tables fails,
# which is the point: the next one added is accounted for here or the check refuses it.
# `pull-engines-minimal` is the one-shot that pulls the minimal engine's box image and runs its
# self-test, with no network and no volume; it reads nothing. `pull-engines-opencode` is the same
# for the coding engine's image. And `pull-box-diagnostic`, `pull-box-ingestion` and `pull-runner-check` for the diagnostic box image, the knowledge ingestion box image and the
# runner check's test box (phase 2 Task 11). `pull-box-workflow` is the same for the workflow box
# image (glue#506); its tmpfs carries nothing into the container.
NO_SECRETS = (
    "ui", "pull-engines-minimal", "pull-engines-opencode", "pull-box-diagnostic",
    "pull-box-ingestion", "pull-box-workflow", "pull-runner-check",
)

# The mount types the install uses, plus `tmpfs`, which carries nothing INTO a container and so is
# allowed here in order that a tmpfs over another mount's target be caught by the nesting check
# rather than by this one. `npipe`, `cluster` and `image` are refused: an `image` mount puts a
# chosen image's files in the container, which is a route, and none of the three is modelled.
MOUNT_TYPES = ("volume", "bind", "tmpfs")

# The nested mappings, measured the same way as the top-level ones over both documents. Without
# these the allowlist stops one level short, and a future route beneath an already-allowed key
# would be a quiet pass -- which is the whole fault this file exists to avoid.
MOUNT_KEYS = ("bind", "read_only", "source", "target", "type", "volume")
MOUNT_VOLUME_KEYS = ("subpath",)
MOUNT_BIND_KEYS = ("create_host_path",)
PORT_KEYS = ("host_ip", "mode", "protocol", "published", "target")

# ---------------------------------------------------------------- the keys this check understands
#
# An ALLOWLIST, and the reason it is one is the whole history of this file. Seven routes into a
# container were found across three review rounds, each one a field the three rules below do not
# read: `volumes_from`, `secrets:`, `configs:`, `devices:`, a bind-backed named volume,
# `network_mode: host`, a host network reached through `networks:`, the runner's PID namespace,
# `tmpfs:` shadowing a mount, a bind of the engine's own volume storage. Each was measured, each
# passed, each got a check. That is a denylist, and Docker has more ways into a container than
# anybody will enumerate -- the eighth was found by the round that was asked whether any were left.
#
# This is the same inversion OpenAgenticFramework#154 made for spellings: stop chasing the next
# member of an unbounded set. `docker compose config` emits only the keys that are actually SET, so
# the set of keys in a resolved document is small, bounded and enumerable -- measured on Compose
# 2.40.3 against both the committed install and a release that emits every service, where the union
# is exactly what is written below. Anything outside it is refused.
#
# **The cost, stated because it is also the point:** a legitimate new key fails this check until
# somebody models it. That is the moment the check would otherwise go blind, and a red build is the
# right thing to happen then.
TOP_KEYS = ("configs", "name", "networks", "services", "volumes")
# `logging` since every service caps its log (OpenAgenticFramework#172): it says where the engine
# writes a container's output and how much it keeps, and puts nothing into the container.
# `group_add` since the runner needs the engine socket's group to use the socket at all; rule 2
# allows it on the socket's holders only. `read_only` since the worker and the sweeper run on a
# read-only root (glue#36): it only takes writes away, and opens no route to a host port, the engine
# socket or a password file. `tmpfs` since the workflow box image's one-shot (glue#506), whose entry
# point verifies the built-ins into a private /tmp: a tmpfs is memory the container makes for
# itself and carries nothing in, and the one thing it can do to a route -- shadow another mount
# (see the nesting check) -- is closed by reading it only on a service that mounts nothing at all:
# no `volumes` and no `configs`. A tmpfs on any other service is refused, not judged.
# `deploy` since the run worker is replicated (glue#460): the whole key is read, but only
# `replicas`, and only as a count. A replica is another container of a service THIS DOCUMENT already
# describes in full -- same image, same mounts, same networks, same command -- so it brings in no
# host path, no engine socket and no password file that the single container did not already have,
# which is the test every other key on this list had to pass. What it does change is arithmetic the
# port reasoning does by hand: one service is no longer one listener. So a replicated service that
# publishes a port is REFUSED below rather than judged, because this check's answer about ports
# would be about a container count it was not reading.
# `labels` since the engine descriptor's holders carry the descriptor's digest as one
# (OpenAgenticFramework#607), so that a new descriptor recreates them. A label is metadata on the
# container and opens no route to a host port, the engine socket or a password file -- but labels
# are also how the runner FINDS the broker (`com.docker.compose.*`, OAF_BROKER_CONTAINER_LABELS),
# so a label is not harmless in general: a planted `com.docker.compose.service=broker` would make
# that lookup ambiguous. So only the one label the generator writes is read, only with a sha256
# value, and only on a service that mounts a config; anything else is refused, not judged.
SERVICE_KEYS = ("command", "configs", "depends_on", "deploy", "entrypoint", "environment",
                "group_add", "healthcheck", "image", "labels", "logging", "network_mode",
                "networks", "ports", "read_only", "restart", "tmpfs", "user", "volumes")
#: The only service label read (gen_compose.DESCRIPTOR_LABEL; one spelling, asserted by a test).
DESCRIPTOR_LABEL = "org.openagenticframework.engines-descriptor-sha256"
# `placement` and `resources` are here because COMPOSE PUTS THEM THERE. Measured on Compose 2.40.3:
# `deploy: {replicas: 2}` resolves to `{"replicas": 2, "resources": {}, "placement": {}}` -- the YAML
# rendering omits both because they are empty, and the JSON this check reads carries them. So they
# are read, and refused the moment either is NOT empty: an empty mapping says nothing about where a
# container runs or what it may consume, and a populated one says something this check does not
# model. `mode` and `endpoint_mode` are refused outright.
DEPLOY_KEYS = ("placement", "replicas", "resources")
#: Under `deploy`, the keys that are readable only while they carry nothing.
DEPLOY_EMPTY_ONLY = ("placement", "resources")
VOLUME_KEYS = ("name",)
# `configs` is modelled since the thin slice, which delivers the release's engine descriptor as one
# (OAF_ENGINES_DESCRIPTOR, slice amendment S0-7). It was on the list of routes above, and what made
# it one is its SOURCE: `file:` puts a host path's contents in the container and `environment:` a
# variable of whoever runs compose, and neither is described by this document. An inline `content:`
# IS the document -- whatever it carries is already in the file this check reads, so it brings
# nothing in that the file does not show. So a top-level config is read only when its source is
# `content`, and each service entry only as a source and a target; anything else is refused.
CONFIG_KEYS = ("content", "name")
SERVICE_CONFIG_KEYS = ("source", "target")
NETWORK_KEYS = ("enable_ipv6", "internal", "ipam", "name")

# The only `network_mode` the install uses. The KEY is understood -- `secrets-init` has one -- so
# the allowlist above lets it through and rule 1 checks its value.
NETWORK_MODES = ("none",)

# The one bind the install uses: the engine socket on `runner`. Every other bind is refused rather
# than reasoned about, because a bind's source is a host path and this document says nothing about
# what is under it. A bind of `/var/lib/docker/volumes/oaf_oaf-secrets/_data` is every login's
# password file and mentions no volume at all; it was measured, and it passed all three rules.
ALLOWED_BINDS = ENGINE_SOCKETS


class Unreadable(Exception):
    """The document is not one this script can answer about."""


def _known_keys(what: str, body: dict, allowed: tuple) -> None:
    """Refuse a mapping carrying a key this check does not model."""
    unknown = sorted(k for k in body if k not in allowed)
    if unknown:
        raise Unreadable(f"{what} carries {', '.join(unknown)}, which this check does not model; "
                         f"it understands only {', '.join(allowed)}")


def _replicas(name: str, body: dict) -> int:
    """How many containers of this service the document describes, or a refusal.

    A count this check cannot read is a refusal and not a 1: every rule below reasons about "the
    service", and a document that says something else about how many there are is one this script
    cannot answer about. The combination that matters is `replicas` with `ports`, because a
    published host port belongs to one container and the rules say nothing about which.
    """
    deploy = body.get("deploy")
    if deploy is None:
        return 1
    if not isinstance(deploy, dict):
        raise Unreadable(f"service {name} has a `deploy` that is not a mapping")
    _known_keys(f"service {name}'s `deploy`", deploy, DEPLOY_KEYS)
    for key in DEPLOY_EMPTY_ONLY:
        if deploy.get(key):
            raise Unreadable(f"service {name} has a non-empty `deploy.{key}`, "
                             "which this check does not model")
    count = deploy.get("replicas")
    if count is None:
        return 1
    # `isinstance(True, int)` is True, so a bare `replicas: yes` would read as 1 here.
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise Unreadable(f"service {name} has `deploy.replicas` {count!r}, "
                         "which this check cannot read as a container count")
    if count > 1 and body.get("ports"):
        raise Unreadable(f"service {name} publishes a port and asks for {count} replicas; "
                         "this check's port rules are written about one container per service")
    return count


def _absolute(what: str, path: object) -> str:
    """A path this check can compare, or a refusal.

    Every component has to be a real one. A relative path cannot be compared to an absolute one
    without a filesystem this script is not looking at; `/var/../run` IS the socket's directory;
    and `//var/run` and `/var//run` hold an empty component that Linux collapses and a string
    comparison does not.
    """
    if not isinstance(path, str) or not path:
        raise Unreadable(f"{what} is {path!r}")
    parts = path.rstrip("/").split("/")
    if not path.startswith("/") or any(part in (".", "..", "") for part in parts[1:]):
        raise Unreadable(f"{what} is {path!r}, which this check cannot compare to an absolute path")
    return path.rstrip("/") or "/"


def _labels(name: str, body: dict) -> None:
    """A service's `labels`: the descriptor digest alone, on a config holder (see SERVICE_KEYS)."""
    if "labels" not in body:
        return
    labels = body["labels"]
    if not isinstance(labels, dict):
        raise Unreadable(f"service {name}: `labels` is not a mapping")
    _known_keys(f"service {name}'s `labels`", labels, (DESCRIPTOR_LABEL,))
    value = labels.get(DESCRIPTOR_LABEL)
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise Unreadable(f"service {name}: label {DESCRIPTOR_LABEL} is not a sha256 hex digest")
    if not body.get("configs"):
        raise Unreadable(f"service {name} carries {DESCRIPTOR_LABEL} but mounts no config, which "
                         f"this check does not model")


def _tmpfs(name: str, body: dict) -> None:
    """A service's `tmpfs`, read only where it can shadow nothing (see SERVICE_KEYS)."""
    if "tmpfs" not in body or body["tmpfs"] is None:
        return
    entries = body["tmpfs"]
    if not isinstance(entries, list) or not all(isinstance(e, str) and e for e in entries):
        raise Unreadable(f"service {name}: `tmpfs` is not a list of paths")
    if body.get("volumes") or body.get("configs"):
        raise Unreadable(f"service {name} carries tmpfs beside a mount, which this check does not "
                         f"model: a tmpfs is read only on a service that mounts nothing")


def _services(doc: object) -> dict:
    if not isinstance(doc, dict):
        raise Unreadable("the resolved document is not a mapping")
    _known_keys("the resolved document", doc, TOP_KEYS)
    services = doc.get("services")
    if not isinstance(services, dict) or not services:
        raise Unreadable("the resolved document has no `services` mapping")
    for name, body in services.items():
        if not isinstance(body, dict):
            raise Unreadable(f"service {name} is not a mapping")
        _known_keys(f"service {name}", body, SERVICE_KEYS)
        _tmpfs(name, body)
        _labels(name, body)
        _replicas(name, body)
    # A top-level network is in this map only when a service joins it, and `external: true` with
    # `name: host` attaches that service to the host's own network stack -- every listener on a host
    # port, with no `ports:` key and no `network_mode:` key to read. `driver: macvlan` is the same
    # shape. Measured: both passed all three rules.
    networks = doc.get("networks")
    if networks is not None:
        if not isinstance(networks, dict):
            raise Unreadable("the resolved document's top-level `networks` is not a mapping")
        for key, body in networks.items():
            if body is None:
                continue
            if not isinstance(body, dict):
                raise Unreadable(f"top-level network {key} is not a mapping")
            _known_keys(f"top-level network {key}", body, NETWORK_KEYS)
    configs = doc.get("configs")
    if configs is not None:
        if not isinstance(configs, dict):
            raise Unreadable("the resolved document's top-level `configs` is not a mapping")
        for key, body in configs.items():
            if not isinstance(body, dict):
                raise Unreadable(f"top-level config {key} is not a mapping")
            _known_keys(f"top-level config {key}", body, CONFIG_KEYS)
            if not isinstance(body.get("content"), str):
                raise Unreadable(f"top-level config {key} has no inline `content`, so what it "
                                 f"puts in a container is not in this document")
    # And every service's config names one of those. Compose refuses an undefined one, but this
    # reads what it is handed, and an entry naming nothing here is a file of unknown origin.
    for name in services:
        for entry in _configs(services, name):
            if entry["source"] not in (configs or {}):
                raise Unreadable(f"service {name}: config {entry['source']!r} is in no top-level "
                                 f"config, so what it holds is not in this document")
    return services


def aliases(doc: dict) -> dict[str, set[str]]:
    """Every compose-level volume key that resolves to the same underlying volume, by key.

    This is the indirection no text assertion reaches. `volumes: {loot: {name: oaf_oaf-secrets}}`
    and `volumes: {oaf-secrets: {}}` under project `oaf` are one volume, and a service mounting
    `loot` is mounting the secrets volume however little it says so.
    """
    top = doc.get("volumes")
    if top is None:
        top = {}
    if not isinstance(top, dict):
        raise Unreadable("the resolved document's top-level `volumes` is not a mapping")
    resolved: dict[str, str] = {}
    for key, body in top.items():
        if not isinstance(body, dict):
            raise Unreadable(f"top-level volume {key} is not a mapping")
        # `name` and nothing else. `driver`, `driver_opts` and `external` each point the volume at
        # storage this document does not describe -- a host directory, or storage a second volume
        # also names -- so the resolved name would settle nothing. Measured:
        # `{driver: local, driver_opts: {type: none, device: /var/run, o: bind}}` mounted
        # `type: volume` reached the engine socket, and an earlier version of this script passed it.
        _known_keys(f"top-level volume {key}", body, VOLUME_KEYS)
        if not isinstance(body.get("name"), str) or not body["name"]:
            raise Unreadable(f"top-level volume {key} carries no resolved `name`")
        resolved[key] = body["name"]
    # An unnamed member of the token family, under either spelling. The compose-level KEY is what
    # the generator writes, and the resolved NAME is what the engine uses, so a key with no prefix
    # whose `name:` resolves to `oaf_oaf-token-sweeper` is the same volume under an alias.
    #
    # An alias of a member this check DOES name is deliberately not refused: two keys with one
    # resolved name are one volume to the machinery below, so rule 3 attributes a mount through the
    # alias and reports which service may not touch it -- a better answer than declining to look.
    named = set(TOKEN_VOLUME.values())
    named_names = {name for key, name in resolved.items() if key in named}
    for key, name in resolved.items():
        if key in named:
            continue
        if key.startswith(TOKEN_PREFIX) or (TOKEN_PREFIX in name and name not in named_names):
            raise Unreadable(
                f"top-level volume {key} (resolved {name}) is one of the {TOKEN_PREFIX}* family "
                f"and this check does not name it, so what it carries and who may hold it are "
                f"undecided; it understands only {', '.join(sorted(named))}")
    return {key: {k for k, n in resolved.items() if n == name} for key, name in resolved.items()}


def _configs(services: dict, name: str) -> list[dict]:
    """One service's resolved configs, each a source and a target, or a refusal."""
    raw = services[name].get("configs")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise Unreadable(f"service {name}: `configs` is not a list")
    for entry in raw:
        if not isinstance(entry, dict):
            raise Unreadable(f"service {name}: a config is {type(entry).__name__}, not a mapping")
        _known_keys(f"service {name}: a config", entry, SERVICE_CONFIG_KEYS)
        if not isinstance(entry.get("source"), str) or not isinstance(entry.get("target"), str):
            raise Unreadable(f"service {name}: a config without both a `source` and a `target`")
    return raw


def mounts(services: dict, name: str) -> list[dict]:
    """One service's resolved mounts, or a refusal.

    Refuses: a mount that is not a mapping (compose did not normalise it), a mount type this check
    does not know, a bind of anything but the one bind the install uses, a target it cannot
    compare, and any two mounts where one sits at or under the other's target.
    """
    raw = services[name].get("volumes")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise Unreadable(f"service {name}: `volumes` is not a list")
    for entry in raw:
        if not isinstance(entry, dict):
            # A bare string here means compose did not normalise the mount, so nothing below can
            # read it. That is a refusal, not a mount with no fields.
            raise Unreadable(f"service {name}: a mount is {type(entry).__name__}, not a mapping")
        if entry.get("type") not in MOUNT_TYPES:
            raise Unreadable(f"service {name}: mount type {entry.get('type')!r} is not one this "
                             f"check knows ({', '.join(MOUNT_TYPES)})")
        _known_keys(f"service {name}: a mount", entry, MOUNT_KEYS)
        for nested, allowed in (("volume", MOUNT_VOLUME_KEYS), ("bind", MOUNT_BIND_KEYS)):
            body = entry.get(nested)
            if body is None:
                continue
            if not isinstance(body, dict):
                raise Unreadable(f"service {name}: a mount's `{nested}` is not a mapping")
            _known_keys(f"service {name}: a mount's `{nested}`", body, allowed)
        if entry.get("type") == "bind":
            source = _absolute(f"service {name}: a bind mount's `source`", entry.get("source"))
            if source not in ALLOWED_BINDS:
                raise Unreadable(f"service {name} binds the host path {source}, and what is under "
                                 f"it is not described in this document; only "
                                 f"{' and '.join(ALLOWED_BINDS)} is read here")
    # No mount may sit at or under another mount's target. A nested mount hides what is beneath it,
    # and that cuts BOTH ways: it can hide the engine socket from a holder this check then reports
    # as holding it, and it can hide a service's own password file while the mount that provides it
    # is still in the list. Both halves of rules 2 and 3 read presence, so a document that can
    # shadow is a document this check cannot answer about. The install nests nothing.
    targets = [_absolute(f"service {name}: a mount's `target`", e.get("target")) for e in raw]
    # A config is a file at a target too, so it shadows and can be shadowed like a mount; its
    # target joins the comparison below. It is not returned with the mounts: it is no volume, and
    # rule 3 reads volumes.
    targets += [_absolute(f"service {name}: a config's `target`", c["target"])
                for c in _configs(services, name)]
    for i, outer in enumerate(targets):
        for j, inner in enumerate(targets):
            if i < j and (inner == outer or inner.startswith(outer.rstrip("/") + "/")
                          or outer.startswith(inner.rstrip("/") + "/")):
                raise Unreadable(f"service {name}: the mounts at {outer} and {inner} sit one at or "
                                 f"under the other, so what either holds cannot be read from this "
                                 f"document")
    return raw


def rule_1_published_ports(services: dict) -> list[str]:
    """No service other than `api` and `ui` publishes a host port.

    And, deliberately wider than the rule as the shared rules word it: an `api` or `ui` that is
    present and publishes nothing fails too. The install is reached through those two ports, so a
    release that stopped publishing them is a broken install rather than a satisfied rule, and the
    only shape that makes the stricter half wrong is a service not being there at all -- which is
    the case it already allows for.
    """
    bad = []
    for name in sorted(services):
        mode = services[name].get("network_mode")
        if mode is not None and mode not in NETWORK_MODES:
            # `ports:` is not the only way onto a host port. `network_mode: host` puts every
            # listener there with no `ports:` key at all, which an earlier version of this read as
            # "publishes nothing".
            bad.append(f"FAIL rule 1 (published ports): {name} has network_mode {mode!r}; only "
                       f"{' and '.join(repr(m) for m in NETWORK_MODES)} is read as publishing "
                       f"nothing")
        raw = services[name].get("ports")
        if raw is None:
            published = []
        elif not isinstance(raw, list):
            raise Unreadable(f"service {name}: `ports` is not a list")
        else:
            published = []
            for entry in raw:
                if not isinstance(entry, dict):
                    raise Unreadable(f"service {name}: a ports entry is "
                                     f"{type(entry).__name__}, not a mapping")
                _known_keys(f"service {name}: a ports entry", entry, PORT_KEYS)
                if entry.get("published") in (None, ""):
                    # A `ports:` entry with no host side still publishes -- on an ephemeral host
                    # port the engine picks -- so this is refused because the rule cannot NAME what
                    # was published, not because nothing was.
                    raise Unreadable(f"service {name}: a ports entry has no `published`, so what "
                                     f"host port it takes cannot be read from this document")
                published.append(str(entry["published"]))
        if published and name not in PUBLISHERS:
            bad.append(f"FAIL rule 1 (published ports): {name} publishes "
                       f"{', '.join(published)}; only {' and '.join(PUBLISHERS)} may")
        if not published and name in PUBLISHERS:
            bad.append(f"FAIL rule 1 (published ports): {name} publishes nothing; "
                       f"the install is reached through it")
    return bad


def _holds_socket(mount: dict) -> bool:
    """Whether this mount puts the engine socket inside the container.

    An exact comparison, and it is exact because `mounts()` has already refused every bind that is
    not one of `ALLOWED_BINDS`. That refusal is strictly stronger than the ancestor test an earlier
    version did here -- `/var` holds the socket and is refused, and so is `/etc`, which does not.
    An empty component and a `..` are refused before this is reached; a trailing slash is not
    refused but NORMALISED AWAY, by the same call `mounts()` made, which is why
    `/var/run/docker.sock/` is an allowed bind that this still recognises. Both spellings count,
    because `/var/run` is a symlink to `/run` and the socket answers at either.

    Only a `bind` is read. A named volume CAN carry the socket too, through driver options binding
    the directory that holds it -- which is why such a volume is refused in `aliases()` rather than
    reasoned about, and not why it is skipped here.
    """
    if mount.get("type") != "bind":
        return False
    # Through `_absolute`, the same normalisation `mounts()` used to allow this bind at all --
    # otherwise `/var/run/docker.sock/` is an allowed bind that this then fails to recognise, which
    # is a hole opened by one of the two comparisons being stricter than the other.
    return _absolute("a bind mount's `source`", mount.get("source")) in ENGINE_SOCKETS


def rule_2_engine_socket(services: dict) -> list[str]:
    """The container engine's socket reaches `runner` and nothing else.

    `allowed` is intersected with the services present, so a release that pins no runner -- which
    is every release today -- satisfies this by holding the socket nowhere, and does not fail for
    the absence of a service it does not emit. A `runner` that IS emitted and lacks the socket
    fails, and so does any other holder.
    """
    holders = sorted(n for n in services if any(_holds_socket(m) for m in mounts(services, n)))
    allowed = [n for n in SOCKET_HOLDERS if n in services]
    # An added group is a second key to the same door: the socket is group-writable, so a service
    # in its group holding a path to it is a holder. Only the socket's holders may add a group.
    grouped = sorted(n for n in services if services[n].get("group_add") and n not in SOCKET_HOLDERS)
    if holders == allowed and not grouped:
        return []
    extra = [n for n in holders if n not in allowed]
    missing = [n for n in allowed if n not in holders]
    why = []
    if grouped:
        why.append(f"{', '.join(grouped)} adds a group (group_add); only {', '.join(SOCKET_HOLDERS)} may")
    if extra:
        why.append(f"{', '.join(extra)} given {DOCKER_SOCKET} (or a directory holding it)")
    if missing:
        why.append(f"{', '.join(missing)} without it")
    return [f"FAIL rule 2 (engine socket): {'; '.join(why)}"]


def _token_interface(services: dict, name: str, holds_own: bool) -> list[str]:
    """One service's half of the token interface that is not a mount.

    The setting that says which file this process reads, and the dependency that makes the writer
    finish before it starts. Both are read from the RESOLVED document rather than from the
    generated text: `environment` accepts a list as well as a mapping and `depends_on` a list as
    well as a mapping, and compose normalises both here, so a text assertion over either is a check
    on one spelling of a key that YAML accepts several ways.
    """
    bad = []
    env = services[name].get("environment")
    if env is None:
        env = {}
    if not isinstance(env, dict):
        raise Unreadable(f"service {name}: `environment` is not a mapping")
    reads = env.get(TOKEN_ENV)
    if not holds_own:
        if reads is not None:
            bad.append(f"FAIL rule 3 (one secret each): {name} sets {TOKEN_ENV} to {reads!r} and "
                       f"holds no token volume of its own, so it names a file it cannot read")
        return bad
    want = f"{TOKENS}/{TOKEN_FILE}"
    if reads != want:
        bad.append(f"FAIL rule 3 (one secret each): {name} holds its token volume and sets "
                   f"{TOKEN_ENV} to {reads!r}, not {want!r}")
    deps = services[name].get("depends_on")
    if deps is None:
        deps = {}
    if not isinstance(deps, dict):
        raise Unreadable(f"service {name}: `depends_on` is not a mapping")
    on_writer = deps.get(TOKEN_WRITER)
    if not isinstance(on_writer, dict):
        # The reason is measured, not stylistic: the writer is what creates the file this service
        # mounts by subpath, and a subpath naming a file the volume does not hold makes `up -d`
        # exit 1 with this service never started.
        bad.append(f"FAIL rule 3 (one secret each): {name} reads a service token and does not "
                   f"wait for {TOKEN_WRITER}, which writes it")
    elif on_writer.get("condition") != "service_completed_successfully":
        bad.append(f"FAIL rule 3 (one secret each): {name} waits for {TOKEN_WRITER} on "
                   f"{on_writer.get('condition')!r}, not service_completed_successfully, so it can "
                   f"start before the token is written")
    elif on_writer.get("required") is False:
        bad.append(f"FAIL rule 3 (one secret each): {name}'s wait for {TOKEN_WRITER} is not "
                   f"required, so a release without the writer starts it with no token")
    return bad


def rule_3_one_secret_each(services: dict, alias: dict[str, set[str]]) -> list[str]:
    """Each service sees exactly its own login's file; the two populators see the whole volume.

    Asserted on each service's whole resolved mount list of that volume, not on the presence of
    its own: an extra mount leaves the right one in place, which is how three spellings passed.
    """
    bad = []
    for volume in PASSWORD_VOLUMES:
        if volume not in alias:
            # Not "no violation": the volume this rule is about is not in the document, so the
            # rule was not checked.
            bad.append(f"FAIL rule 3 (one secret each): no top-level volume {volume}, so nothing "
                       f"about it was checked")
    # A token volume, unlike a password volume, is present only in some releases -- so its absence
    # is read against two things rather than reported outright, and both directions fail.
    #
    # The gate is the WRITER, not the reader. Without `first-boot` no token has been generated or
    # registered, so a declared token volume is a mount nothing wrote: a reader of it either fails
    # to start, because its subpath names a file the volume does not hold, or starts and
    # restart-loops on an empty one. With the writer present, a token volume is there exactly when
    # the service that reads it is: one missing is a reader that cannot start, and one left over is
    # a secret nothing reads.
    writing = TOKEN_WRITER in services
    # Per VOLUME, not per service: two services share the `orchestrator` token, and reading the
    # table row by row would report one stray volume twice and pass a volume whose readers are only
    # half emitted. With the writer present, the volume is there exactly when EVERY service that
    # reads it is.
    readers_of: dict[str, list[str]] = {}
    for service, volume in TOKEN_VOLUME.items():
        readers_of.setdefault(volume, []).append(service)
    for volume, readers in sorted(readers_of.items()):
        declared = volume in alias
        emitted = [r for r in readers if r in services]
        together = [r for r in readers if r not in OPTIONAL_TOKEN_READERS]
        emitted_together = [r for r in together if r in services]
        if len(emitted_together) not in (0, len(together)) or (emitted and not emitted_together):
            bad.append(f"FAIL rule 3 (one secret each): {volume} is read by "
                       f"{' and '.join(readers)}, and only {', '.join(emitted)} is emitted; the "
                       f"processes of one service identity appear together")
            continue
        service, reader = " and ".join(readers), bool(emitted)
        if declared and not writing:
            bad.append(f"FAIL rule 3 (one secret each): {volume} is declared and {TOKEN_WRITER} "
                       f"is absent; a service token is declared only together with the writer "
                       f"that generates it and registers its hash")
        elif declared != (writing and reader):
            bad.append(f"FAIL rule 3 (one secret each): {volume} is "
                       f"{'declared' if declared else 'absent'} and {service} is "
                       f"{'emitted' if reader else 'absent'}; with {TOKEN_WRITER} emitted, a "
                       f"token volume is in the document exactly when its reader is")
    for name in sorted(services):
        held_all = mounts(services, name)
        # Every named-volume mount must resolve, or the rule below is answering about a document it
        # cannot read: an unresolvable source is exactly where an extra mount would hide.
        for m in held_all:
            if m.get("type") == "volume":
                source = m.get("source")
                if not isinstance(source, str) or source not in alias:
                    raise Unreadable(f"service {name}: volume mount source {source!r} is in "
                                     f"no top-level volume, so it cannot be resolved")
        # Its own token volume, if this service has one, and whether it actually holds it. The
        # setting and the dependency are read against that: a service that holds no token must not
        # name one, and one that does must name the one path and wait for the writer.
        own = TOKEN_VOLUME.get(name)
        holds_own = own is not None and any(
            m.get("type") == "volume" and m.get("source") in alias.get(own, set())
            for m in held_all)
        if name in TOKEN_REQUIRED and not holds_own:
            bad.append(f"FAIL rule 3 (one secret each): {name} is emitted and holds no service "
                       f"token; every internal operation it makes needs one, so it cannot "
                       f"authenticate any of them")
        bad.extend(_token_interface(services, name, holds_own))
        # The master-key volume and root, as one question (OpenAgenticFramework#211). Read from the
        # same resolved mount list as everything else in this rule, so a second spelling of the
        # mount cannot miss it.
        holds_keys = any(
            m.get("type") == "volume" and m.get("source") in alias.get(KEY_VOLUME, set())
            for m in held_all)
        user = services[name].get("user")
        if user is None:
            is_root = False
        elif not isinstance(user, (str, int)):
            raise Unreadable(f"service {name}: user {user!r} is neither a string nor a number, "
                             f"so whether it is root cannot be read")
        else:
            uid = str(user).split(":", 1)[0]
            if not uid.isdigit():
                # A name, which this file cannot resolve against the image's passwd database. It
                # may well BE root, so refusing is the only answer that is not a guess.
                raise Unreadable(f"service {name}: user {user!r} names a user rather than a uid, "
                                 f"so whether it is root cannot be read here")
            is_root = uid == ROOT_UID
        if holds_keys and name in KEY_ROOT_SERVICES and not is_root:
            bad.append(f"FAIL rule 3 (one secret each): {name} holds {KEY_VOLUME} and is not "
                       f"root; a fresh named volume is root-owned, so its entry point cannot "
                       f"prepare the key directory and the first start refuses")
        if holds_keys and is_root and name not in KEY_ROOT_SERVICES:
            bad.append(f"FAIL rule 3 (one secret each): {name} holds {KEY_VOLUME} as root, and "
                       f"only {' and '.join(KEY_ROOT_SERVICES)} may; root plus the key volume is "
                       f"an escalation over every master key and every sealed backup")
        known = any((name, v) in OWN_SECRET or (name, v) in WHOLE_VOLUME for v in SECRET_VOLUMES)
        if not known and name not in NO_SECRETS:
            bad.append(f"FAIL rule 3 (one secret each): service {name} is in none of this check's "
                       f"tables, so what it may see is undecided")
            continue
        for volume in SECRET_VOLUMES:
            if volume not in alias:
                # Nothing to read about it on this service. Whether its absence is legitimate was
                # decided above, per volume, so this is not a rule going quiet.
                continue
            keys = alias.get(volume, set())
            held = [m for m in held_all
                    if m.get("type") == "volume" and m.get("source") in keys]
            spelt = sorted({str(m.get("source")) for m in held})
            if (name, volume) in WHOLE_VOLUME:
                if len(held) != 1 or (held[0].get("volume") or {}).get("subpath"):
                    bad.append(f"FAIL rule 3 (one secret each): {name} populates {volume} and must "
                               f"hold it once and whole; holds {len(held)} ({', '.join(spelt)})")
                elif held[0].get("read_only") is True:
                    # It writes the files every other service then reads, so read-only here is the
                    # install failing to come up rather than a tighter install.
                    bad.append(f"FAIL rule 3 (one secret each): {name} populates {volume} and "
                               f"mounts it read-only, so it cannot write it")
            elif (name, volume) in OWN_SECRET:
                want = OWN_SECRET[(name, volume)]
                allowed = ALSO_ALLOWED.get((name, volume), ())
                got = sorted(str((m.get("volume") or {}).get("subpath")) for m in held)
                # The floor: its own login, exactly once. A service holding none of its files used
                # to fail here on the count alone, and must still.
                if got.count(want) != 1:
                    # The volume SPELLINGS as well as the subpaths: an alias is how the volume was
                    # reached, and naming only the files loses that -- which is what the alias
                    # control exists to catch.
                    bad.append(f"FAIL rule 3 (one secret each): {name} mounts {volume} "
                               f"({', '.join(spelt) or 'never'}) as "
                               f"{', '.join(repr(f) for f in got) or 'never'}; it must hold "
                               f"{want!r} exactly once")
                    continue
                # The ceiling: anything else it holds is named in ALSO_ALLOWED or it is a leak,
                # and each named file at most ONCE. Counting only `want` passed three mounts --
                # the login plus the same allowed file twice -- because both duplicates were
                # filtered out of `extra` and `got.count(want)` was still one.
                seen = Counter(got)
                extra = [f for f in sorted(seen) if f != want and f not in allowed]
                twice = [f"{f} x{n}" for f, n in sorted(seen.items()) if n > 1]
                if twice:
                    bad.append(f"FAIL rule 3 (one secret each): {name} mounts {volume} "
                               f"({', '.join(spelt)}) more than once each: {', '.join(twice)}")
                    continue
                if extra:
                    bad.append(f"FAIL rule 3 (one secret each): {name} mounts {volume} "
                               f"({', '.join(spelt)}) at subpath "
                               f"{', '.join(repr(f) for f in extra)}; it may see only "
                               f"{', '.join(repr(f) for f in (want, *allowed))}")
                    continue
                # Read-only per mount, not on the first: with two files, reading `held[0]` would
                # pass a writable second one.
                writable = sorted(
                    str((m.get("volume") or {}).get("subpath"))
                    for m in held
                    if m.get("read_only") is not True
                )
                if writable:
                    bad.append(f"FAIL rule 3 (one secret each): {name}'s "
                               f"{', '.join(writable)} on {volume} is not read-only")
            elif held:
                bad.append(f"FAIL rule 3 (one secret each): {name} mounts {volume} "
                           f"({', '.join(spelt)}) and may not touch it")
    return bad


RULE_1 = "rule 1 (published ports)"
RULE_2 = "rule 2 (engine socket)"
RULE_3 = "rule 3 (one secret each)"
RULES = (RULE_1, RULE_2, RULE_3)


def check(doc: object) -> dict[str, list[str]]:
    """Each rule's failure lines, by rule name.

    A dict rather than one flat list, because a rule that is not run must not be indistinguishable
    from a rule that found nothing. An earlier version returned the lines alone and printed `PASS`
    for any rule with no line against it -- so deleting a rule's call printed `PASS` for it, which
    is the guard-that-stays-green fault this whole script exists to avoid, in the script itself.
    **A rule absent from this mapping did not run**, and `main` says so and fails.
    """
    services = _services(doc)
    alias = aliases(doc)
    return {
        RULE_1: rule_1_published_ports(services),
        RULE_2: rule_2_engine_socket(services),
        RULE_3: rule_3_one_secret_each(services, alias),
    }


def failures(doc: object) -> list[str]:
    """Every failure line, in rule order.

    Raises if a rule is missing from `check`'s mapping rather than skipping it: this is what the
    tests assert through, and a helper that returned `[]` for a rule that never ran would hide the
    one fault this script is built around -- inside the assertion meant to catch it.
    """
    results = check(doc)
    missing = [rule for rule in RULES if rule not in results]
    if missing:
        raise Unreadable(f"these rules did not run: {', '.join(missing)}")
    return [line for rule in RULES for line in results[rule]]


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        print("usage: check_topology.py [resolved.json]   (default: stdin)", file=sys.stderr)
        return 2
    try:
        if argv:
            with open(argv[0], encoding="utf-8") as fh:
                text = fh.read()
        else:
            text = sys.stdin.read()
        doc = json.loads(text)
    except (OSError, ValueError) as exc:
        print(f"FAIL could not read the resolved compose document: {exc}")
        return 2
    try:
        results = check(doc)
    except Unreadable as exc:
        print(f"FAIL the resolved document is not one this check can answer about: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 - deliberate: see below
        # Any other exception is still "I could not answer", and it must not leave by the same door
        # as a violated rule. A resolved document carrying `"volume": "x"` where a mapping belongs
        # raised AttributeError, which exited 1 and read in the gate as a rule having failed.
        print(f"FAIL this check raised {type(exc).__name__} reading the resolved document: {exc}")
        return 2
    bad = False
    # Grouped by rule, in rule order, so a reader of a CI log sees which of the three failed: one
    # PASS line, or every failure that rule found. A rule this build did not run at all is a FAIL
    # naming itself, never an absent line.
    for rule in RULES:
        if rule not in results:
            print(f"FAIL {rule}: this rule did not run, so nothing was checked about it")
            bad = True
            continue
        for line in results[rule]:
            print(line)
            bad = True
        if not results[rule]:
            print(f"PASS {rule}")
    for rule, lines in results.items():
        if rule not in RULES:
            print(f"FAIL {rule}: a rule this script does not name reported {len(lines)} failures")
            bad = True
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
