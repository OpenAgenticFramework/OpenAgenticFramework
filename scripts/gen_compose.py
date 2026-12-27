# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Generate compose.yaml from release.yaml (ADR 0021 point 3).

    python3 -I scripts/gen_compose.py release.yaml > compose.yaml
    python3 -I scripts/gen_compose.py --images release.yaml    # one pinned image per line

compose.yaml is never edited by hand: change release.yaml or this file, then regenerate. CI
regenerates it and fails on any difference (scripts/check_compose_drift.sh).

release.yaml is read with a small strict parser (standard library only, so the check runs with a
bare `python3 -I`): comments, a top-level `release:` scalar, an optional top-level `kernel_floor:`
version (every piece that carries a kernel version must be built against it or later; see
`check_kernel_floor`; a piece's `kernel:` is `none`, `X.Y.Z` or `X.Y.Z+<commit>`, see `KERNEL`) and a `pieces:` mapping of piece name to a mapping of scalar fields. Anything
else is refused rather than guessed at.

Database logins (oaf-api#102): nothing here holds a password. On the first `up`, `secrets-init`
generates the Postgres superuser password into the `pg-admin` volume, `bootstrap` runs
`oaf-migrate bootstrap`, which writes one password file per login into the `oaf-secrets` volume,
and each service mounts only its own login's file, read-only (a volume subpath). `api` gets the
file's path and its role name, never a URL with a password in it.

Service tokens (ADR 0020 point 3, OpenAgenticFramework#155): the install DECLARES one volume per
service token and writes none. `first-boot` generates each token and registers its hash, which has
to be one process, and the declarations are gated on it -- so a release whose image cannot run the
writer emits no token at all, rather than a mount nothing wrote. `TOKEN_CALLERS` below says who
holds one and why.

Five more processes the architecture describes (section 1) are generated here, and each is gated,
but **not all by the same thing** (OpenAgenticFramework#145) -- a blanket sentence here has been
wrong twice, so the two gates are spelled out separately below. Neither inspects an image: a
manifest says what its pinned images provide, and this file emits nothing it has not been told.

* `auth`, `internal`, `worker` and `sweeper` are further entry points of the **`api` image**, so
  they share its pin and gain none of their own. The `api` piece's `entry_points` field names the
  ones the pinned image provides; `none` is the honest answer while it provides none. A piece named
  after one of them is refused, so nobody adds a phantom pin. Three are emitted as a service of
  their own name; `internal` is the api's internal listener rather than a process of a different
  kind, so its service is `api-internal` and says whose listener it is.
* `runner` is a separate image, so its service is emitted when — and only when — `release.yaml`
  pins it.

The reason the gate is a manifest field rather than a comment is measured, and it differs by how a
service fails. `docker compose up -d` **exits 1** when a service's first argv word is not in its
image, or when a `volume.subpath` names a file the volume does not hold. What it does to the rest
was measured for **both** of those shapes rather than inferred from one, and it is narrower than it
sounds: that service's container is created and never started, any service with a `depends_on` on
it is created and never started too, and **every service that does not depend on it starts
normally**, because compose brings them up in parallel. Nothing here depends on `auth`, `worker` or
`sweeper`, so their shape of failure is a non-zero `up` with one service down, not an install that
halts at it. `worker` and `sweeper` invoke console scripts, so for them a missing entry point is
that case -- and every `up -d` claim here, before and after this sentence, is about a service
**nothing waits on**. `auth` and `api-internal` both run `uvicorn`, which the image has, so a
missing module is the restart-looping case below rather than this one. A one-shot that
another service needs is different: `migrate-api` depends on `bootstrap` with
`condition: service_completed_successfully`, so a `bootstrap` that starts and then exits non-zero
fails the `up` rather than being survivable. **Since oaf-api v0.3.0 the api image sets an
`ENTRYPOINT`** (`oaf-entrypoint`, oaf-api#230), so every `command:` below is that entry point's
arguments rather than argv[0]. It prepares the master-key directory when `OAF_MASTER_KEY_DIR` is
set, drops to the `oaf` user, and `execvp`s the arguments; an `execvp` failure is caught, printed
and returned as exit 1 (`oaf_api/entrypoint.py`, `main`, read at v0.3.0 and not yet measured
under compose). So for a service on the api image a missing console script is no longer compose's
create-time refusal described above: the container **starts** and exits 1, which is the case
below. The services that set their own `entrypoint:` (`bootstrap`, `migrate-api`) are unaffected.
A service that **starts** and then exits non-zero, and that nothing waits on, is quieter still:
`up -d` returns 0,
and what happens next is the **restart policy's** doing rather than compose's. Every long-running
service here is emitted `restart: unless-stopped`, so such a container restart-loops -- measured
against a service with no policy, which exits once and stays `exited`, `up -d` returning 0 either
way. So restart-looping is what `auth` would do here, since `uvicorn` is in the image and the
module it loads is not, and a service written ahead of its image either fails the `up` with itself
never started or restart-loops inside an install that otherwise came up: neither is the clean
install phase 1's exit line claims. Switching on an entry point is a one-word change to this
manifest plus a regenerate; `runner` is not -- it needs its own pinned piece, which is the other
gate. Either way the drift check then proves the service appeared.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

# ------------------------------------------------------------------------------- the manifest

PIECE_NAME = re.compile(r"[a-z][a-z0-9-]*")
# An image reference pinned by digest; an optional tag before it is kept for readers only. A
# registry with a port (`localhost:5000/`) may lead it: a from-source build pins the images it
# pushed to a local registry that way (scripts/build_from_source.sh).
IMAGE = re.compile(
    r"([a-z0-9][a-z0-9.-]*:[0-9]{1,5}/)?"
    r"[a-z0-9][a-z0-9./_-]*(:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?@sha256:[0-9a-f]{64}"
)
# `kernel:` (OpenAgenticFramework#201) is `none`, `X.Y.Z` or `X.Y.Z+<40 hex>`. `X.Y.Z` says the
# piece was built against oaf-kernel's tag vX.Y.Z itself. `X.Y.Z+<sha>` says it was built against
# kernel commit <sha>, and that vX.Y.Z is the highest kernel tag that commit descends from: the
# repositories pin the kernel by `rev`, and two different trees can declare the same version, so
# the version alone cannot tell them apart. Every rule that compares kernels (the floor here, one
# major per release in check_kernel_major.py) reads the tag part; check_kernel_major.py, given an
# oaf-kernel checkout, verifies the tag part against the commit.
# Canonical numbers only (no leading zero): the tag part is matched against the kernel's tag
# names as written, so `00.2.0` must not be a second spelling of v0.2.0.
_CANONICAL = r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
KERNEL = re.compile(rf"none|{_CANONICAL}(\+[0-9a-f]{{40}})?")
KERNEL_VERSION = re.compile(_CANONICAL)
VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]*")
COMMIT = re.compile(r"[0-9a-f]{40}")
# The platform root's fingerprint (M03 section 8, rulings P3S-1; ADR 0018's key encoding), the one
# top-level value that is not a version: `sha256:` and 64 lowercase hex characters, the form
# oaf-api's `platform_root_fingerprint` setting accepts and no other.
FINGERPRINT = re.compile(r"sha256:[0-9a-f]{64}")
# "none", or the entry points the pinned image provides, separated by single spaces.
ENTRY_POINTS = re.compile(r"none|[a-z]+( [a-z]+)*")
FIELDS = {
    "version": VERSION,
    "image": IMAGE,
    "kernel": KERNEL,
    "commit": COMMIT,
    "entry_points": ENTRY_POINTS,
}
REQUIRED_FIELDS = ("version", "image", "kernel")

# The pieces compose knows how to run: one pinned image each. A piece is emitted only when
# release.yaml pins it, so `runner` adds no service until there is an image to pin, and neither
# does `orchestrator`.
#
# The engine pieces (`engines-minimal`, `engines-opencode`) are not long-running services. Each is
# the image a run's BOX runs (M07 section 1, the thin slice's S7), started per run by the runner
# and never by compose; what compose does with it is pull it, check it, and tell the two services
# that need to know its reference (see `ENGINE_PIECES`).
KNOWN_PIECES = (
    "postgres", "api", "runner", "orchestrator", "triggers", "engines-minimal",
    "engines-opencode", "box-diagnostic", "box-ingestion", "box-workflow", "runner-check", "ui",
    "caddy",
)
REQUIRED_PIECES = ("postgres", "api", "ui")

# Pieces that ship NO image: a library another piece's image installs at build time, pinned by
# version, commit and kernel so the release still names every piece it is made of (ADR 0021 point
# 1) and the kernel's dependents list can be compared with it (check_dependents.py). Piece name ->
# its repository. `box` is oaf-box's in-box tool library (slice 2, S16), which the minimal engine's
# image installs; compose runs nothing from it and emits nothing for it. Such a piece must not name
# an image: one would be a second, unchecked claim about what the engine image already carries.
LIBRARY_PIECES = {"box": "oaf-box"}
LIBRARY_REQUIRED_FIELDS = ("version", "commit", "kernel")

# Box images that are NOT engines (phase 2 Task 11). Like an engine image each is started per run
# by the runner and never by compose, so compose pulls it with a one-shot (`pull-<piece>`) that the
# runner waits on, and it goes into the runner's allowlist. Piece -> the command that one-shot runs:
#
# * `box-diagnostic` is oaf-box's diagnostic image (P2-1b). Its entry point's `--self-test` prints
#   `ok`, the check its publishing workflow runs. It is also given to both orchestrator processes
#   as OAF_DIAGNOSTIC_IMAGE: M9 adds the built-in diagnostic engine with exactly this image.
# * `runner-check` is the runner check's test box (oaf-runner `runner_check_image`), busybox. The
#   daemon does not pull on create, so without the pull the check answers `box_image_missing` and
#   setup step 6 never passes. `true` proves the image runs. It is given to the runner as
#   OAF_RUNNER_CHECK_IMAGE, so the pull and the check cannot name two different images, and it is
#   NOT in the allowlist: a run's box spec can never ask for it.
# * `box-ingestion` is the knowledge ingestion box image (oaf-engines#32, images/minimal's
#   `ingestion` target). Its entry point is the ingestion task, which needs a run token and so
#   cannot run here; the one-shot replaces it (`BOX_IMAGE_ENTRYPOINTS`) with the import check its
#   publishing workflow runs. It goes into the allowlist and to both orchestrator processes as
#   OAF_INGESTION_IMAGE: M9 starts a `knowledge_ingestion` system run's box with exactly this image.
# * `box-workflow` is oaf-box's workflow box image (P4-4c, images/workflow; glue#506): the step
#   executor, the built-ins and the code runner. Its entry point verifies the built-ins against the
#   platform root the image was built for before it runs anything, extracting into /tmp, so the
#   one-shot gets the private noexec /tmp the runner gives every box (`BOX_IMAGE_TMPFS`) and runs
#   the self-test the image's publishing workflow runs. It goes into the allowlist and to both
#   orchestrator processes as OAF_WORKFLOW_IMAGE: M9's worker starts every workflow box -- each
#   data, code and tool node -- with exactly this image, and without it fails that step
#   `engine.not_found`.
BOX_IMAGE_PIECES = {
    "box-diagnostic": ["--self-test"],
    "box-ingestion": ["-c", "import oaf_box.ingestion.task"],
    "box-workflow": ["oaf-box-diagnostic", "--self-test"],
    "runner-check": ["true"],
}
BOX_IMAGE_ENTRYPOINTS = {"box-ingestion": ["python"]}
# As the runner mounts it for a box, and as oaf-box's image workflow runs the workflow image's
# self-test: without a writable /tmp the entry point refuses (exit 70) before the check runs.
BOX_IMAGE_TMPFS = {"box-workflow": "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=0700,uid=10001"}
DIAGNOSTIC_PIECE = "box-diagnostic"
INGESTION_PIECE = "box-ingestion"
WORKFLOW_PIECE = "box-workflow"
# Single-quoted in the file: compose substitutes inside it, and YAML must read the list as a
# string. The default is the UI port, not 22 (glue#724): the check needs a port the host REALLY
# listens on, because the runner must connect to the target itself before a refusal from inside a
# box means anything, and a host with no SSH server then leaves the check unable to pass and setup
# unable to finish. `ui` is in REQUIRED_PIECES and publishes this port, so it is the one port the
# install can promise. It is written as the same expression the `ui` service publishes rather than a
# second literal 8080, so changing OAF_UI_PORT moves both.
RUNNER_CHECK_HOST_PORTS = "'${OAF_RUNNER_CHECK_HOST_PORTS:-[${OAF_UI_PORT:-8080}]}'"
RUNNER_CHECK_PIECE = "runner-check"

# Engine piece -> the `engine_id` its image runs, in the release's descriptor file. The name is the
# image's own (`oaf-engines-<name>`), because the piece regex admits no dot: `engines.minimal` is
# how the plans spell the first. `engines-opencode` is the coding engine (Engine A, oaf-engines#21):
# opencode in a public image, `oaf-engines-opencode`.
ENGINE_PIECES = {"engines-minimal": "minimal", "engines-opencode": "engine_a.opencode"}
# Engine pieces whose pull is opt-in: piece -> the compose profile that pulls it. An opt-in pull is
# emitted under its profile and nothing depends on it, so a plain `docker compose up` never names
# its image. None today: every engine image is public, so every install pulls and offers every
# engine (glue#116, where a private engine was listed by an install that could not pull it).
OPTIONAL_ENGINE_PROFILES: dict[str, str] = {}
# The release's engine descriptor (M07 section 1; slice amendment S0-7): the `engines.json` the
# publishing run of oaf-engines writes into an artifact, committed beside release.yaml unchanged.
# Read by `load`, checked against the engine pins, and handed to the services that read it.
ENGINES_FILE = "engines.json"

# The api image's other entry points (architecture section 1). They are services, never pieces:
# they run the image the `api` piece already pins, so a pin of their own would be a second,
# unchecked claim about the same image. `entry_points` on the api piece names the ones its image
# provides, in this fixed order whatever order the field gives them.
#
# A name here is the ENTRY POINT, not always the compose service: `internal` is emitted as
# `api-internal`, because it is the api's own internal listener (ADR 0020 point 1) and not a
# process of a different kind, and `firstboot` as the one-shot `first-boot`.
# `_ENTRY_POINT_SERVICE` below is where the two meet.
API_ENTRY_POINTS = ("firstboot", "auth", "internal", "worker", "sweeper", "files")
# The field belongs to the piece whose image provides them, and to no other.
ENTRY_POINTS_PIECE = "api"


class ManifestError(Exception):
    """release.yaml is not in the accepted shape; the message names the line."""


def _strip_comment(line: str) -> str:
    # A comment starts at a '#' that begins the line or follows whitespace. Values never hold
    # '#' (digests, versions, names), so this cannot cut a value short.
    m = re.search(r"(^|\s)#", line)
    return (line[: m.start()] if m else line).rstrip()


def parse_manifest(text: str) -> dict:
    """``{"release": str, "pieces": {name: {field: value}}}``, plus ``"kernel_floor"`` and
    ``"platform_root_fingerprint"`` when the manifest names them, or ``ManifestError``."""
    release = None
    kernel_floor = None
    platform_root = None
    pieces: dict[str, dict[str, str]] = {}
    in_pieces = False
    current = None
    for n, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw:
            raise ManifestError(f"line {n}: tab character; indent with spaces")
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        m = re.fullmatch(r"([a-z_][a-z0-9_-]*):(?: (.*))?", line.strip())
        if not m:
            raise ManifestError(f"line {n}: expected 'key: value', got {raw.strip()!r}")
        key, value = m.group(1), (m.group(2) or "").strip()
        if value.startswith(("'", '"', "[", "{", "&", "*", "!", "|", ">")):
            raise ManifestError(f"line {n}: only plain scalars are accepted ({key})")
        if indent == 0:
            current = None
            if key == "release" and value:
                if release is not None:
                    raise ManifestError(f"line {n}: release given twice")
                release = value
                in_pieces = False
            elif key == "kernel_floor" and value:
                if kernel_floor is not None:
                    raise ManifestError(f"line {n}: kernel_floor given twice")
                if not KERNEL_VERSION.fullmatch(value):
                    raise ManifestError(f"line {n}: kernel_floor {value!r} is not a version")
                kernel_floor = value
                in_pieces = False
            elif key == "platform_root_fingerprint" and value:
                if platform_root is not None:
                    raise ManifestError(f"line {n}: platform_root_fingerprint given twice")
                if not FINGERPRINT.fullmatch(value):
                    raise ManifestError(
                        f"line {n}: platform_root_fingerprint {value!r} is not sha256: and 64 "
                        "lowercase hex characters"
                    )
                platform_root = value
                in_pieces = False
            elif key == "pieces" and not value:
                if pieces:
                    raise ManifestError(f"line {n}: pieces given twice")
                in_pieces = True
            else:
                raise ManifestError(f"line {n}: unknown top-level key {key!r}")
        elif indent == 2 and in_pieces and not value:
            if not PIECE_NAME.fullmatch(key):
                raise ManifestError(f"line {n}: bad piece name {key!r}")
            if key in pieces:
                raise ManifestError(f"line {n}: piece {key!r} given twice")
            current = pieces[key] = {}
        elif indent == 4 and current is not None and value:
            if key not in FIELDS:
                raise ManifestError(f"line {n}: unknown field {key!r}")
            if key in current:
                raise ManifestError(f"line {n}: field {key!r} given twice")
            if not FIELDS[key].fullmatch(value):
                raise ManifestError(f"line {n}: {key} {value!r} is not in the accepted form")
            current[key] = value
        else:
            raise ManifestError(f"line {n}: unexpected indentation or empty value ({key})")
    if release is None:
        raise ManifestError("no release: line")
    for name, fields in pieces.items():
        if name in LIBRARY_PIECES:
            if "image" in fields:
                raise ManifestError(f"piece {name}: a library piece ships no image; name none")
            missing = [f for f in LIBRARY_REQUIRED_FIELDS if f not in fields]
        else:
            missing = [f for f in REQUIRED_FIELDS if f not in fields]
        if missing:
            raise ManifestError(f"piece {name}: missing {', '.join(missing)}")
    manifest: dict = {"release": release, "pieces": pieces}
    if kernel_floor is not None:
        manifest["kernel_floor"] = kernel_floor
    if platform_root is not None:
        manifest["platform_root_fingerprint"] = platform_root
    return manifest


def entry_points(manifest: dict) -> tuple[str, ...]:
    """The api image's extra entry points this release runs, in ``API_ENTRY_POINTS`` order.

    This validates as it reads rather than trusting an earlier ``check_pieces``, because
    ``render`` can be reached without one: ``check_dependents.py`` calls ``parse_manifest`` alone,
    and anything that parses and renders would otherwise hand an unknown or repeated name straight
    to the renderer, which would drop it and emit a stack nobody asked for. ``none auth`` is the
    sharp case — it names something invalid and would still have emitted ``auth``.
    """
    for name, fields in manifest["pieces"].items():
        if "entry_points" in fields and name != ENTRY_POINTS_PIECE:
            # Read here as well, not only in `check_pieces`: this function looks the field up on
            # one piece, so the same field on another would be ignored in silence, which reads
            # exactly like an image that cannot run the process.
            raise ManifestError(
                f"piece {name}: entry_points belongs to the {ENTRY_POINTS_PIECE} piece, whose "
                "image provides them"
            )
    field = manifest["pieces"].get(ENTRY_POINTS_PIECE, {}).get("entry_points", "none")
    if field == "none":
        return ()
    named = field.split(" ")
    bad = [n for n in named if n not in API_ENTRY_POINTS]
    if bad:
        raise ManifestError(
            f"entry_points: {', '.join(sorted(set(bad)))} is not an entry point this generator "
            f"has a service for ({', '.join(API_ENTRY_POINTS)})"
        )
    twice = sorted({n for n in named if named.count(n) > 1})
    if twice:
        raise ManifestError(f"entry_points: {', '.join(twice)} named twice")
    return tuple(name for name in API_ENTRY_POINTS if name in named)


# The entry points whose service exists in order to make internal calls, and so cannot be run by a
# release that does not also run the writer that gives it a token. `auth` reaches sign-in's client
# secrets, TOTP sealing and a sign-up's tenant key ONLY through M3's internal calls (R23, C49), and
# `worker` reaches `M01.list_members_with_role` and `M13.send_email` the same way.
#
# An entry point whose service exists in order to make internal calls needs TWO other things in the
# same release, and a manifest naming it without either is refused rather than emitted half-wired.
# Nothing in the field distinguishes an image whose `auth` needs none of this from one whose `auth`
# cannot work without it, and only the second exists.
#
# * the WRITER, `firstboot`, which gives it a token: without one its calls carry no
#   `Authorization: Service` header, and the setting pointing at a file nothing wrote would make it
#   fail to build (the api image raises on a missing or empty token file at construction);
# * the CALLEE, `internal`, which answers the call: every internal operation these two make is
#   served by the api image's internal listener, so without it the call reaches no listener at all.
#
# `auth` is the hard case for both: ruling R23 gives it no grant on any M3 function, so the internal
# call is the ONLY route by which sign-in works. `worker` is here because its failure shape cannot
# be read -- its entry point exists in no image yet -- and the honest answer to an unknown is to
# fail closed.
#
# These are statements about images at a moment and they will flip. The cost if they flip in the
# wrong order: an image that ships `oaf-worker` BEFORE `oaf-admin` and the listener cannot be run by
# this install at all -- no outbox processing -- until this table is relaxed. That is the right way
# round for a credential, and it is a cost rather than a free check.
#
# `api` is deliberately not a key here. It is emitted by every release, so naming it would refuse
# every manifest that runs no entry point at all -- which is the manifest in this repository today.
# And it would be wrong anyway: its token has exactly one use site, `operator_forward` in the
# gateway, the operator routes forwarded to `oaf-runner`, which answer 503 `platform.unavailable`
# without one. A release that pins no runner loses nothing.
WRITER_ENTRY_POINT = "firstboot"
LISTENER_ENTRY_POINT = "internal"
INTERNAL_CALLER_NEEDS = {
    "auth": (WRITER_ENTRY_POINT, LISTENER_ENTRY_POINT),
    "worker": (WRITER_ENTRY_POINT, LISTENER_ENTRY_POINT),
}


def token_services(manifest: dict) -> tuple[str, ...]:
    """The emitted services that hold a service token, or ``ManifestError``.

    Gated on the WRITER rather than on each reader. `first-boot` generates every token and
    registers its hash, so a release whose image cannot run it must declare none: a token mount
    with nothing behind it makes `up -d` exit 1 on a subpath the volume does not hold, and that
    environment variable with nothing behind it makes the reader fail to build and restart-loop.
    The two therefore appear or vanish together, and the broken state in between never exists.

    And a release that runs a service whose whole job is internal calls, without the writer, is
    refused rather than emitted tokenless: nothing else distinguishes an image whose `auth` needs
    no token from one whose `auth` cannot work without it, and the second is the only one we have.
    """
    pieces = manifest["pieces"]
    running = entry_points(manifest)
    missing = {}
    for caller, needs in INTERNAL_CALLER_NEEDS.items():
        if caller in running:
            absent = [name for name in needs if name not in running]
            if absent:
                missing[caller] = absent
    # `runner` is a piece rather than an entry point, and it needs the same two: oaf-runner v0.1.0
    # refuses to start without `OAF_SERVICE_TOKEN_FILE`, because its allowlist writes audit through
    # M13's `record_installation_audit` on the internal listener (oaf-runner app.py).
    if "runner" in pieces:
        absent = [name for name in (WRITER_ENTRY_POINT, LISTENER_ENTRY_POINT) if name not in running]
        if absent:
            missing["runner"] = absent
    # `orchestrator` is a piece too, and needs one more thing than the runner does: the runner
    # itself. Both of its processes exist to drive runs, and every run is a box `start_box` asks
    # the runner for, so an orchestrator without one claims a run and can only fail it. And like
    # the runner it calls the api's internal listener (M01's run scope, M06's frozen definition)
    # under its own token, so it needs the writer and the listener as well.
    if "orchestrator" in pieces:
        absent = [name for name in (WRITER_ENTRY_POINT, LISTENER_ENTRY_POINT) if name not in running]
        if "runner" not in pieces:
            absent.append("runner")
        if absent:
            missing["orchestrator"] = absent
    # `triggers` (oaf-triggers) calls the api's internal listener under its own token like the
    # orchestrator, and a firing exists only to start a run: `M09.start_triggered_run` on the
    # orchestrator's internal listener. Without the orchestrator every webhook would be accepted
    # by its token and then answer 503 `webhook.unavailable`, so it is refused here instead.
    if "triggers" in pieces:
        absent = [name for name in (WRITER_ENTRY_POINT, LISTENER_ENTRY_POINT) if name not in running]
        if "orchestrator" not in pieces:
            absent.append("orchestrator")
        if absent:
            missing["triggers"] = absent
    if missing:
        raise ManifestError(
            "; ".join(
                f"{caller} makes internal calls and cannot work without "
                + " and ".join(f"`{name}`" for name in absent)
                for caller, absent in sorted(missing.items())
            )
            + ": name them in the api piece's entry_points as well, or do not run these services "
              "in this release"
        )
    if WRITER_ENTRY_POINT not in running:
        return ()
    emitted = {"api", *running}
    emitted.update(name for name in ("runner", "orchestrator", "triggers") if name in pieces)
    return tuple(name for name in TOKEN_CALLERS if name in emitted)


def check_pieces(manifest: dict) -> None:
    pieces = manifest["pieces"]
    as_pieces = sorted(set(pieces) & set(API_ENTRY_POINTS))
    if as_pieces:
        # Not "unknown": the generator knows them, and the point is that they need no pin.
        raise ManifestError(
            f"{', '.join(as_pieces)}: an entry point of the {ENTRY_POINTS_PIECE} image, not a "
            f"piece; it shares that image's pin. Name it in the {ENTRY_POINTS_PIECE} piece's "
            "entry_points instead"
        )
    unknown = sorted(set(pieces) - set(KNOWN_PIECES) - set(LIBRARY_PIECES))
    if unknown:
        raise ManifestError(f"pieces the generator does not know: {', '.join(unknown)}")
    missing = [p for p in REQUIRED_PIECES if p not in pieces]
    if missing:
        raise ManifestError(f"required pieces missing: {', '.join(missing)}")
    check_kernel_floor(manifest)
    # Reads the field for its own sake: every check on it lives where it is read, so that this
    # call reports at load time and nothing can reach `render` around it.
    entry_points(manifest)
    token_services(manifest)


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def kernel_tag(value: str) -> str:
    """The `X.Y.Z` tag part of a `kernel:` value (`0.8.0+<sha>` -> `0.8.0`)."""
    return value.split("+", 1)[0]


def kernel_rev(value: str) -> str | None:
    """The commit of a rev-form `kernel:` value, or None for `X.Y.Z` and `none`."""
    return value.split("+", 1)[1] if "+" in value else None


def check_kernel_floor(manifest: dict) -> None:
    """Refuse a piece built against an oaf-kernel older than the release's ``kernel_floor``.

    A release that moves to a new kernel minor ships pieces that only work together at that minor
    (slices 3-4: the full-id run branch, which M09, the broker and the engine must all derive the
    same way from oaf-kernel v0.7.0). A piece left behind on the older kernel still parses, renders
    and starts, and disagrees with the others at run time; the floor turns that into a refusal here,
    so the drift check fails before anything is brought up. Library pieces count too: the engine
    image installs them. Pieces with ``kernel: none`` have no kernel dependency and are not counted.

    This compares what the manifest **declares**: the generator runs where there is no docker and no
    network. The release gate compares the kernel each image installs (``check_image_kernels.py``).
    """
    floor = manifest.get("kernel_floor")
    if floor is None:
        return
    behind = sorted(
        f"{name} ({piece['kernel']})"
        for name, piece in manifest["pieces"].items()
        if piece["kernel"] != "none" and _version_tuple(kernel_tag(piece["kernel"])) < _version_tuple(floor)
    )
    if behind:
        raise ManifestError(
            f"pieces built against an oaf-kernel older than this release's kernel_floor {floor}: "
            f"{', '.join(behind)}; pin builds of them made against {floor} or later"
        )


def _digest_of(image: str) -> str:
    return image.rsplit("@", 1)[1]


def read_descriptor(manifest: dict, text: str) -> list[dict]:
    """The release's engine descriptors, each pointing at its pinned image, or ``ManifestError``.

    ``text`` is the ``engines.json`` the publishing run of oaf-engines wrote into an artifact. Its
    ``image_digest`` is a bare ``sha256:...`` -- the only thing that workflow knows -- and it must
    equal the digest the engine's piece pins, because the two are one claim about one image and a
    release where they disagree has no single answer to "which image does a run start".

    What this returns carries the **pinned reference** in ``image_digest`` instead of the bare
    digest, and that is a decision rather than a tidy-up. oaf-orchestrator copies the field into
    ``BoxSpec.image`` as it stands (``engine/boxspec.py``), oaf-runner admits a spec only when that
    string is in ``OAF_ALLOWED_BOX_IMAGES`` and hands it to the daemon as the container's
    ``Image`` (``backends/docker.py``), and the daemon reads a bare ``sha256:...`` as an image ID --
    the digest of the image's configuration, not the registry digest pinned here -- so a bare
    digest names no image the daemon holds. The repository-qualified form names exactly the image
    the `pull-engines-*` one-shot pulled. The field is a ``str`` with no format in the M07 types.

    One image may carry several versions of its engine (slice 2: oaf-engines' image publishes
    ``minimal@0.1.0`` and ``minimal@0.2.0`` from one build, so an agent published against 0.1.0
    keeps running), so an engine piece has one entry **per version**, every one of them naming the
    pinned digest.

    Refused: anything but ``{"engines": [...]}``, an engine piece with no entry, two entries for
    one version (or an entry with no version), a digest that disagrees with the pin, an entry for an engine this release does not pin (a
    descriptor nobody can start a box from, since the runner would not admit its image), and any
    character the generated file cannot carry verbatim inside a single-quoted scalar.
    """
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ManifestError(f"{ENGINES_FILE}: not JSON ({exc})") from None
    engines = data.get("engines") if isinstance(data, dict) else None
    if not isinstance(engines, list) or not all(isinstance(e, dict) for e in engines):
        raise ManifestError(f'{ENGINES_FILE}: expected {{"engines": [{{...}}, ...]}}')
    pinned = {ENGINE_PIECES[name]: name for name in ENGINE_PIECES if name in manifest["pieces"]}
    ids = [e.get("engine_id") for e in engines]
    stray = sorted(str(i) for i in ids if i not in pinned)
    if stray:
        raise ManifestError(
            f"{ENGINES_FILE}: {', '.join(stray)} has no engine piece in release.yaml, so no "
            "runner would admit its image"
        )
    out = []
    for engine_id, piece in pinned.items():
        found = [e for e in engines if e.get("engine_id") == engine_id]
        if not found:
            raise ManifestError(
                f"{ENGINES_FILE}: piece {piece} needs an entry for engine {engine_id!r}, found none"
            )
        versions = [e.get("version") for e in found]
        if not all(isinstance(v, str) and v for v in versions) or len(set(versions)) != len(versions):
            raise ManifestError(
                f"{ENGINES_FILE}: piece {piece} needs one entry per version of engine "
                f"{engine_id!r}, each naming its version; found {versions!r}"
            )
        image = manifest["pieces"][piece]["image"]
        for entry in found:
            if entry.get("image_digest") != _digest_of(image):
                raise ManifestError(
                    f"{ENGINES_FILE}: engine {engine_id!r} {entry.get('version')} has image_digest "
                    f"{entry.get('image_digest')!r} and piece {piece} pins {_digest_of(image)}; "
                    "copy both from the same publishing run"
                )
            out.append({**entry, "image_digest": image})
    rendered = _descriptor_json(out)
    # Single-quoted in the generated file: a quote would end the scalar, a backslash is refused by
    # the file's canonical form, and compose interpolates a dollar inside a config's content.
    bad = sorted({c for c in rendered if c in "'\\$" or not c.isprintable()})
    if bad:
        raise ManifestError(f"{ENGINES_FILE}: holds {bad!r}, which the compose file cannot carry")
    return out


def _descriptor_json(engines: list[dict]) -> str:
    return json.dumps({"engines": engines}, separators=(", ", ": "), ensure_ascii=True)


# An install's added coding tools (`./oaf coding-tool`): the operator file beside compose.yaml,
# untracked, read only with `--coding-tools`. Each tool is one more engine piece, pulled, checked
# and allowed like the release's own, with its image in the install's own registry on 127.0.0.1.
# Its image was built FROM the release's engine-a image (`engines-opencode`): a tool built on
# another release runs that release's engine code, so it is refused until it is rebuilt.
CODING_TOOLS_FILE = "coding-tools.json"
ENGINE_A_PIECE = "engines-opencode"
CODING_TOOL_IMAGE = re.compile(
    r"localhost:[0-9]{1,5}/oaf-coding-tool-[a-z0-9-]+@sha256:[0-9a-f]{64}"
)
CODING_TOOL_NAME = re.compile(r"[a-z][a-z0-9-]{1,40}")


def _coding_tool_piece(name: str, version: str) -> str:
    return f"coding-tool-{name}-{version.replace('.', '-')}"


def read_coding_tools(manifest: dict, text: str) -> list[dict]:
    """The added tools of ``text`` (``CODING_TOOLS_FILE``), each as ``{piece, image, entry}``
    with ``entry`` its descriptor pointing at its image, or ``ManifestError``."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ManifestError(f"{CODING_TOOLS_FILE}: not JSON ({exc})") from None
    tools = data.get("tools") if isinstance(data, dict) else None
    if not isinstance(tools, list) or not all(isinstance(t, dict) for t in tools):
        raise ManifestError(f'{CODING_TOOLS_FILE}: expected {{"tools": [{{...}}, ...]}}')
    engine_a = manifest["pieces"].get(ENGINE_A_PIECE, {}).get("image")
    if tools and not engine_a:
        raise ManifestError(f"{CODING_TOOLS_FILE}: this release pins no {ENGINE_A_PIECE} to build on")
    built_in = set(ENGINE_PIECES.values())
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for tool in tools:
        name = tool.get("name")
        entry = tool.get("descriptor")
        if not isinstance(name, str) or not CODING_TOOL_NAME.fullmatch(name):
            raise ManifestError(f"{CODING_TOOLS_FILE}: a tool has no valid name: {name!r}")
        if not isinstance(entry, dict):
            raise ManifestError(f"{CODING_TOOLS_FILE}: {name} has no descriptor")
        engine_id, version = entry.get("engine_id"), entry.get("version")
        if engine_id in built_in:
            raise ManifestError(
                f"{CODING_TOOLS_FILE}: {name} names {engine_id!r}, which is a built-in engine"
            )
        if engine_id != "engine_a." + name.replace("-", "_"):
            raise ManifestError(f"{CODING_TOOLS_FILE}: {name} names engine {engine_id!r}")
        if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise ManifestError(f"{CODING_TOOLS_FILE}: {name} has no valid version: {version!r}")
        if (engine_id, version) in seen:
            raise ManifestError(f"{CODING_TOOLS_FILE}: {name} {version} is listed twice")
        seen.add((engine_id, version))
        piece = _coding_tool_piece(name, version)
        if tool.get("piece") != piece:
            raise ManifestError(f"{CODING_TOOLS_FILE}: {name} {version} must be piece {piece}")
        image = tool.get("image")
        if not isinstance(image, str) or not CODING_TOOL_IMAGE.fullmatch(image):
            raise ManifestError(
                f"{CODING_TOOLS_FILE}: {name}'s image {image!r} is not in the local registry "
                "(localhost:PORT/oaf-coding-tool-NAME@sha256:...)"
            )
        if entry.get("image_digest") != _digest_of(image):
            raise ManifestError(
                f"{CODING_TOOLS_FILE}: {name}'s descriptor has image_digest "
                f"{entry.get('image_digest')!r} and its image is {_digest_of(image)}"
            )
        if tool.get("built_on") != engine_a:
            built = str(tool.get("built_on"))
            raise ManifestError(
                f"{CODING_TOOLS_FILE}: {name} {version} was built on {built.rsplit('@', 1)[-1]} "
                f"and this release's engine-a is {_digest_of(engine_a)}; run "
                "`./oaf coding-tool upgrade --to <tag>` to rebuild it"
            )
        out.append({"piece": piece, "image": image, "entry": {**entry, "image_digest": image}})
    if out:
        rendered = _descriptor_json([t["entry"] for t in out])
        bad = sorted({c for c in rendered if c in "'\\$" or not c.isprintable()})
        if bad:
            raise ManifestError(f"{CODING_TOOLS_FILE}: holds {bad!r}, which compose cannot carry")
    return out


def load(path: str, coding_tools: str | None = None) -> dict:
    manifest = parse_manifest(Path(path).read_text())
    check_pieces(manifest)
    if any(name in manifest["pieces"] for name in ENGINE_PIECES):
        descriptor = Path(path).parent / ENGINES_FILE
        manifest["engines"] = read_descriptor(manifest, descriptor.read_text())
    if coding_tools is not None:
        tools = read_coding_tools(manifest, Path(coding_tools).read_text())
        if tools:
            manifest["coding_tools"] = [{"piece": t["piece"], "image": t["image"]} for t in tools]
            manifest["engines"] = [*manifest.get("engines", []), *(t["entry"] for t in tools)]
    return manifest


# ------------------------------------------------------------------------------- the compose file

# The api image's own user (Dockerfile: useradd --system --uid 10001); its group is the image's.
API_UID = 10001
# The three services that start as root on purpose. `secrets-init` chowns the login and token
# volumes; `api` and `api-internal` prepare the master-key directory and then drop (see
# MASTER_KEYS). One spelling, so the topology gate and this generator cannot disagree about it.
ROOT_USER = "0:0"
SECRETS = "/run/oaf/secrets"
PG_ADMIN = "/run/oaf/pg-admin"

# The service tokens of ADR 0020 point 3. **One volume per token**, named after the service that
# reads it: the ADR is explicit that there is no shared volume holding every token, and the reason
# is worth keeping -- a whole-volume mount written by accident then exposes one service's token
# rather than the install's. PR #154's round 2 found exactly that shape on the password volume.
#
# The install DECLARES them and writes none. `oaf-admin first-boot` generates each token and
# registers its hash (oaf-api#133), and that has to be one process: a token is usable only once its
# hash is in `oaf.service_identities`, and a writer that cannot register leaves two owners for one
# secret and a runtime 401 whenever they drift. `secrets-init` cannot register -- it runs
# `network_mode: none` -- so its part is to make each volume writable by the api image's user, the
# same thing it already does for the login password volume.
#
# The two paths are not the same, deliberately: the writer holds each volume whole at
# `<TOKENS>/<service>` and creates `service.token` in it, while a reader mounts only its own file,
# read-only, by subpath, at `<TOKENS>/service.token`. So every reader's setting is one path.
TOKENS = "/run/oaf/tokens"
TOKEN_FILE = "service.token"

# M3's master-key volume (contract M03 section 1; ADR 0016 points 6 and 10; oaf-api#118, and
# OpenAgenticFramework#173 for this wiring). **Its own top-level volume, by requirement, not a path
# inside `pgdata` or `oaf-secrets`:** oaf-api's own comment puts it "outside the database volume and
# the backup set", and the reason is the whole point of a sealed backup -- it has to live somewhere a
# database dump does not reach. Nesting it inside either would satisfy a mount check and defeat that.
#
# Held WHOLE and writable, unlike every password and token mount, because this process is the only
# writer as well as the only reader: `LocalFileMasterKey` creates each key file with `O_EXCL` at
# 0600 and the sealed backups go to the same directory. A read-only mount here is the operator vault
# failing to work rather than a tighter install.
#
# The CONSUMERS are `api` and `api-internal`, and nothing else. `api` builds the operator vault in
# `create_app`; the internal listener builds the same vault to serve M3 to `oaf-auth` (oaf-api#281,
# `create_internal_app`). A volume mounted on a process that reads nothing is the `runner` token
# mistake recorded above: the topology check would then pass that service for holding key material
# rather than for being able to use it. Whichever ticket gives another process a vault adds it
# here, and says which setting that process reads.
#
# **`secrets-init` used to hold it too, and no longer does** (OpenAgenticFramework#211, closing
# #189). A fresh named volume is root-owned, so somebody has to chown it before uid 10001 can
# write a key, and until the api image could do that for itself the one-shot did it. That was a
# real escalation rather than "the same trust as the password volume": the identity was unchanged,
# but a login password gets you ciphertext and a master key turns it into plaintext, and the
# sealed backups sit in this same directory.
#
# **What replaced it is the image preparing its own directory and then dropping privileges**
# (oaf-api#230). So `api` and `api-internal` carry `user: "0:0"` here, start as root, prepare the
# directory, and become uid 10001 before they exec anything. The grant is per service rather than
# in the image, by the ruling on oaf-api#227, so that `bootstrap` and `migrate-api` -- which set
# no `user:` -- do not become root because a third service needed to.
#
# **The custody boundary is still this file, and that is why the gate names the pair.** Anyone who
# can add this mount to a service can add it to any service, so `scripts/check_topology.py` holds
# both halves: which services may hold this volume at all, and which may be root while holding it.
# A third root holder is refused there rather than caught by review.
#
# `api-internal` needs the grant in its own right and not by symmetry: it waits only on
# `migrate-api` while `api` also waits on `first-boot`, so on a fresh install it can reach the
# root-owned volume first. It cannot mint or seal a key on that path -- `create_initial_master_key`
# is called only from M17's setup routes, which this process does not mount, and its startup runs
# the fail-closed boot check, which reads -- so reaching the volume early moves no custody.
MASTER_KEYS = "/run/oaf/master-keys"
MASTER_KEY_VOLUME = "oaf-master-keys"
# M18's object store (ADR 0006 rule 11; oaf-api `files_dir`, its default path): a directory on a
# named volume of its own, SEPARATE from `pgdata` and from the master-key volume, so neither a
# database dump nor the key directory holds file bytes and the backup set can name each apart.
# `api` mounts it (and the two below). A fresh named volume is root-owned and the api drops to uid 10001 before
# it serves, so `secrets-init` prepares it the way it prepares the login volume; it holds file
# bytes sealed under M3's file keys, never a key. `files-maintenance` holds it too: it deletes a
# purged tenant's bytes and the installation's orphans. And `api-internal` (oaf-kernel#185): M18's
# `get_installation_object_for_run` streams a pinned package's archive from it to the runner.
FILES_DIR = "/var/lib/oaf/files"
FILES_VOLUME = "oaf-files"
# The broker's spend reservation journal (oaf-runner#74, #78): in-flight reservations survive a
# broker restart only if this directory does, so it is a named volume of its own. The runner image
# creates the directory owned by the broker's user (mode 0700), and a new named volume takes that
# ownership on its first mount. A journal that cannot be written refuses limited calls only.
BROKER_JOURNAL_VOLUME = "oaf-broker-journal"
BROKER_JOURNAL_DIR = "/var/lib/oaf-broker"
# M3's own service login. `bootstrap` already writes one password file per login, so this file
# exists in `oaf-secrets` and nothing mounted it; the api process needs it to open the vault's
# second engine (`settings.vault_service_conninfo`).
VAULT_SERVICE_PASSWORD = "oaf_vault_service.password"
# Rulings RA2 and RA3 (OpenAgenticFramework#157, #227): the two compose networks sit at fixed
# subnets inside 172.28.0.0/16, the runner has a fixed address on `internal` and binds every
# listener to it, and the runner refuses every address in the platform networks below. oaf-runner
# refuses to start without the address and the networks, and unless its own interfaces' subnets lie
# inside them. Each subnet and the address can be overridden for a host where they collide with an
# existing Docker network; an override must stay inside 172.28.0.0/16 and keep the address inside
# the `internal` subnet, or the runner refuses to start and says which.
INTERNAL_SUBNET = "${OAF_INTERNAL_SUBNET:-172.28.0.0/24}"
EDGE_SUBNET = "${OAF_EDGE_SUBNET:-172.28.1.0/24}"
RUNNER_ADDRESS = "${OAF_RUNNER_ADDRESS:-172.28.0.10}"
# The broker's fixed address on `internal`, for the same reason as the runner's: its control
# listener binds this one address (oaf-runner's `OAF_BIND_ADDRESS`, RA3), and it is on `edge` as
# well, where the name `broker` could resolve and nothing listens. Override with the runner's.
BROKER_ADDRESS = "${OAF_BROKER_ADDRESS:-172.28.0.11}"
# Where Docker may hand out addresses on `internal`: the upper half of the subnet, so a container
# that starts before the runner or the broker can never be given their fixed addresses
# (oaf-orchestrator#68). Without it a restart of the whole platform starts services in whatever
# order their dependencies allow, Docker gives the first ones .10 and .11, and the runner or the
# broker then fails to start with "Address already in use" -- every run after that fails. The
# fixed addresses stay in the lower half. Overridden together with OAF_INTERNAL_SUBNET.
INTERNAL_IP_RANGE = "${OAF_INTERNAL_IP_RANGE:-172.28.0.128/25}"
# 172.30.0.0/16 is the per-run network pool (oaf-runner#3). JSON, because the runner parses a list.
PLATFORM_NETWORKS = '["172.28.0.0/16","172.30.0.0/16"]'
# The vault's second login (oaf-api#281): installation keys and installation secrets are read only
# through definers `oaf_notify` may execute, so sealing and opening a TOTP seed needs it. Without it
# the process still starts and those operations answer `vault.unavailable`, which fails setup step 2.
NOTIFY_PASSWORD = "oaf_notify.password"
# The admission cache's own login (OpenAgenticFramework#339, oaf-api#464): `m01_identity.read_outbox`
# and `m02_tenancy.read_outbox` are executable by it and `oaf_worker` only, never by `oaf_app`, so
# the cache reads M1's and M2's events on this login. Both api processes hold it. Without it the api
# still serves, but its cache is invalidated only by its 5-second expiry, and it logs that once, as
# an error naming OAF_ADMISSION_PASSWORD_FILE.
ADMISSION_PASSWORD = "oaf_admission.password"
# First boot's own login (oaf-api#133): exactly two EXECUTEs, registering a service identity and
# minting the `first_run` setup link while setup is not finished, so the password is spent once
# setup completes.
FIRSTBOOT_LOGIN = "oaf_firstboot"
# The address first boot prints the setup link under. It cannot read the recorded UI origins -- that
# read is `oaf_app`'s, and widening its own login would trade away the property above -- so it is
# told, with the same local default the api's `OAF_ALLOWED_ORIGINS` uses.
UI_ORIGIN = "${OAF_UI_ORIGIN:-http://localhost:${OAF_UI_PORT:-8080}}"
# The browser origins the API and `oaf-auth` accept (CORS, and `oaf-auth`'s Origin check on every
# cookie-setting call), and the API's own public origin, which decides the refresh cookie's name and
# `Secure` (ADR 0009 points 3, 5, 11). Both processes read them until M17's recorded origins replace
# the setting there; `oaf-auth` left on its built-in `http://localhost:8080` refuses every sign-in
# from a UI on any other port with 403 `auth.origin_refused`.
ALLOWED_ORIGINS = """'${OAF_ALLOWED_ORIGINS:-["http://localhost:${OAF_UI_PORT:-8080}"]}'"""
API_PUBLIC_ORIGIN = "${OAF_API_PUBLIC_ORIGIN:-http://localhost:${OAF_API_PORT:-8000}}"
# The services that make internal calls, and so hold a token: the callers the module contracts
# declare (`auth`, `worker`, `runner`), plus `api` for the operator routes its gateway forwards to
# the runner. Written out rather than derived: `sweeper` is in no caller list, because its work
# goes through definers keyed on its own rows (ADR 0020 point 4), and `api-internal` is the callee,
# which verifies a caller through `oaf.verify_service_token` and presents nothing.
#
# These are SERVICE names, and for three of the five entry points the service name is the entry
# point's own -- so `token_services` can intersect them with a set built from entry-point names.
# `api-internal` and `first-boot` are the two where the names differ, and neither is here: adding
# either by its service name would never match, so if one ever becomes a caller the intersection
# below has to learn the mapping first.
# `runner` is here since oaf-runner v0.1.0, whose image reads `OAF_SERVICE_TOKEN_FILE` and refuses to
# start without it: its allowlist writes audit through M13's `record_installation_audit`, whose
# declared callers are `auth`, `runner` and `triggers` (oaf-kernel's M13 contract).
# `orchestrator` since the thin slice: M01's run scope and M06's frozen definition are internal
# operations whose declared caller is the bare identity `orchestrator`. That identity is held by
# BOTH of its processes -- the listeners and the run worker are one service to every callee, so
# they present one token, which is why the worker mounts the `orchestrator` volume rather than a
# volume of its own name (a token registered as `orchestrator-worker` would be refused by every
# operation that names its caller).
# `triggers` since phase 2 Task 11: oaf-triggers refuses to start without its token
# (`required_service_token`), because every request it serves calls out -- M01's `authorize` and
# M13's `record_audit` on the api's internal listener, M09's `start_triggered_run` on the
# orchestrator's -- and each of those operations names the caller `triggers`.
TOKEN_CALLERS = ("api", "auth", "worker", "runner", "orchestrator", "triggers")

#: How many `orchestrator-worker` containers the default install runs. One worker drives one run at
#: a time, so this is the installation's ceiling on concurrent runs, whatever any workspace's own
#: cap allows -- which is what makes raising it a deployment change and not a platform one. See the
#: comment on the service for the measurement that set it to 2.
RUN_WORKERS = 2

# Generated once by secrets-init; every later `up` reuses it. Two copies, one per reader, each 0400:
# Postgres reads its file as the postgres user, bootstrap reads its own as the api image's user.
_SECRETS_INIT = (
    "set -eu; umask 077; d=" + PG_ADMIN + "; "
    "if [ ! -s $$d/postgres.password ]; then "
    "head -c 32 /dev/urandom | od -An -tx1 -v | tr -dc 0-9a-f > $$d/.new; "
    "mv $$d/.new $$d/postgres.password; rm -f $$d/bootstrap-admin.password; fi; "
    "if [ ! -s $$d/bootstrap-admin.password ]; then "
    "cp $$d/postgres.password $$d/.new; mv $$d/.new $$d/bootstrap-admin.password; fi; "
    "chown root:root $$d; chmod 0711 $$d; "
    "chown postgres:postgres $$d/postgres.password; chmod 0400 $$d/postgres.password; "
    f"chown {API_UID} $$d/bootstrap-admin.password; chmod 0400 $$d/bootstrap-admin.password; "
    f"chown {API_UID} {SECRETS}; chmod 0700 {SECRETS}; "
    f"chown {API_UID} {FILES_DIR}; chmod 0700 {FILES_DIR}"
)

def _secrets_init(tokens_for: tuple[str, ...]) -> str:
    """The one-shot's script: the superuser password, and the login and token volumes.

    It writes **no** service token. Only `first-boot` can register a hash, so only `first-boot`
    generates a token; this prepares each token volume for the api image's user, exactly as it
    already does for the login password volume, and nothing else about them.

    **It does not touch the master-key volume** (OpenAgenticFramework#211). It used to chown that
    volume on first boot, because a fresh named volume is root-owned and the api image ran as uid
    10001 and could not chown what it does not own. The api image prepares its own key directory
    now and drops privileges, so the one-shot neither mounts nor prepares it -- which removes the
    reach, not merely the action. See MASTER_KEYS.
    """
    return (
        _SECRETS_INIT
        + "".join(
            f"; chown {API_UID} {TOKENS}/{name}; chmod 0700 {TOKENS}/{name}"
            for name in tokens_for
        )
    )


# The admin URL lives only in this one-shot process's environment (oaf-migrate bootstrap reads it
# once and never stores it). The password is hex, so it needs no escaping in a URL.
_BOOTSTRAP = (
    "set -eu; pw=$$(cat " + PG_ADMIN + "/bootstrap-admin.password); "
    "export OAF_BOOTSTRAP_ADMIN_URL=postgresql://postgres:$$pw@postgres:5432/postgres; "
    "exec oaf-migrate bootstrap --secrets-dir " + SECRETS
)

# The owner login, used only here (docs/SPEC.md section 4). oaf-migrate takes a URL, so it is
# built inside this one-shot process from the owner's password file (URL-safe characters only).
#
# EVERY chain the api image ships, not only `oaf` (OpenAgenticFramework#192). Each module keeps
# its own schema and version table (ADR 0010 point 3), and from oaf-api v0.1.0 the api reads
# `m01_identity` at startup, so an install that migrated `oaf` alone came up with the api
# unhealthy on `schema "m01_identity" does not exist`. Measured on the Smoke job, not inferred.
#
# The list and its order are read from the IMAGE at run time -- `MIGRATION_ORDER` filtered by
# `shipped_modules()`, the same two the api's own guard job walks -- rather than written here,
# because which chains a release ships is a fact about its image and a copy in this file would
# drift on the next pin. `static_findings()` is checked first: a chain on disk that the order
# does not name would otherwise be skipped in silence, and an empty list is refused, so this
# step cannot succeed having migrated nothing.
#
# Not the guard job's own `python -m oaf_api.db.guard.coverage migrate`: that takes the URL as an
# argument and passes it on as one, which puts the owner's password in argv, readable from the
# host's process list. Here it stays in this process's environment, as before.
# The program and the shell around it hold no double quote, no backslash and no `#`, because the
# generated file is held to a form with none of them (see the canonical-form tests): so the
# program uses no string literal, exits with the findings list itself (printed to stderr), and
# prints `module package` pairs as plain words the shell walks two at a time.
_MIGRATE_API_LIST = (
    "import sys; "
    "from oaf_api.db.guard.coverage import shipped_modules, static_findings; "
    "from oaf_api.db.migrations import MIGRATION_PACKAGES as P; "
    "f = static_findings(); f and sys.exit(f); "
    "m = shipped_modules(); m or sys.exit(1); "
    "print(*[w for k in m for w in (k, P[k])])"
)
_MIGRATE_API = (
    "set -eu; pw=$$(cat " + SECRETS + "/oaf_owner.password); "
    "export OAF_DATABASE_URL=postgresql://oaf_owner:$$pw@postgres:5432/oaf; "
    "chains=$$(python -c '" + _MIGRATE_API_LIST + "'); "
    "set -- $$chains; [ x$${1:-} != x ] || exit 1; "
    "while [ x$${1:-} != x ]; do echo migrate-api: upgrading $$1; "
    "oaf-migrate upgrade --module $$1 --migrations $$2; shift 2; done; "
    # The platform install (oaf-api#556, OpenAgenticFramework#403): after every chain, as the
    # same login. Not from the URL above, which carries the password and which oaf-api's
    # `Settings` accepts only with OAF_ENV=dev, so the URL is dropped first and the login is
    # given the way every long-running service gets its own: host, port, name, user and the
    # password FILE. `oaf-platform-install` refuses any login but `oaf_owner`.
    "unset OAF_DATABASE_URL pw; "
    "export OAF_DATABASE_HOST=postgres OAF_DATABASE_PORT=5432 OAF_DATABASE_NAME=oaf "
    "OAF_DATABASE_USER=oaf_owner OAF_DATABASE_PASSWORD_FILE=" + SECRETS + "/oaf_owner.password; "
    "echo migrate-api: installing the platform packages; "
)

# The release generation (contract M17, rulings U6-12; OpenAgenticFramework#33, #34): after the
# platform install and as the same login, `oaf-release-record` records the generation this release
# is (its engine descriptor and the platform package digests just installed) and makes it current,
# then `oaf-frozen-generation-backfill` stamps that generation on every published version and test
# snapshot that has none. In that order, because the backfill refuses when no generation is current,
# and the record refuses a package the install did not store. `set -e` makes each one's failure the
# step's, so no service starts on a half-recorded release: every service waits on this one-shot
# completing successfully.
#
# Emitted only with the engine descriptor, the same gate as the api's OAF_ENGINES_DESCRIPTOR: the
# record refuses to run without the file, so a release that pins no engine (a hand-written one; the
# shipped release always pins them) keeps the platform install as its last step.
GENERATION_STEPS = ("oaf-platform-install", "oaf-release-record", "oaf-frozen-generation-backfill")
_GENERATION_TAIL = (
    "oaf-platform-install; "
    "echo migrate-api: recording the release generation; oaf-release-record; "
    "echo migrate-api: backfilling the frozen versions; exec oaf-frozen-generation-backfill"
)


def migrate_api_script(generation: bool) -> str:
    """`migrate-api`'s shell: the chains, the platform install and, with a descriptor, the
    release generation's two steps after it."""
    return _MIGRATE_API + (_GENERATION_TAIL if generation else "exec oaf-platform-install")


# `m10_runner` is migrated by oaf-runner, not by this chain: ADR 0010, and oaf-api's guard
# manifest lists it in `EXTERNAL_MODULES` -- "another repository migrates [it], with its own
# `oaf-migrate` run after this chain". The command is the one oaf-runner's own
# `oaf_runner/migrations/__init__.py` docstring names, and it runs as `oaf_owner` like the api's.
#
# `--no-guard` is REQUIRED here, not chosen, and the distinction matters because a flag that
# switches a guard off is otherwise exactly the shape of a silent opt-out. `oaf-migrate` comes
# from oaf-kernel, which this image has; the `guard` hook is an oaf-api entry point
# (`oaf_kernel.migrate_hooks`), and oaf-runner depends on oaf-kernel and NOT on oaf-api, so the
# hook is absent from this image and oaf-kernel's `migrate` refuses the run outright without the
# flag. The coverage is not lost: oaf-api's guard checks `m10_runner`'s tables "like any other",
# taking the revisions its own version table records as applied, on every `migrate-api` run.
# What that leaves is narrow and worth knowing: on a FIRST install nothing re-runs the guard
# after this step, so these tables are first guarded by the next upgrade's `migrate-api`.
_MIGRATE_RUNNER = (
    "set -eu; pw=$$(cat " + SECRETS + "/oaf_owner.password); "
    "export OAF_DATABASE_URL=postgresql://oaf_owner:$$pw@postgres:5432/oaf; "
    "exec oaf-migrate upgrade --module m10_runner --migrations oaf_runner.migrations --no-guard"
)


def _q(s: str) -> str:
    """A YAML double-quoted scalar."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# Which login passwords each service mounts from `oaf-secrets`: why each one is needed.
#
# **Awaiting a reviewed, per-service reconciliation (oaf-api#323, second half).** oaf-api's install
# suite proves each service mounts exactly what this generator declares for it; it cannot prove the
# declaration is the minimum each service needs (ADR 0020 point 3, ADR 0010 point 7), because the
# declaration is what it compares against. That is a person's review against those ADRs, recorded
# here once, one row per service and password, with any mount that cannot be justified filed as a
# finding. Until it lands, treat every `_secret_file(...)` call below as declared, not justified.
def _secret_file(name: str) -> list[str]:
    """Mount one file of the oaf-secrets volume, read-only, at its usual path."""
    return [
        "      - type: volume",
        "        source: oaf-secrets",
        f"        target: {SECRETS}/{name}",
        "        read_only: true",
        "        volume:",
        f"          subpath: {name}",
    ]


def _vault_env() -> list[str]:
    """The settings the vault is built from, for both processes that build one.

    None of these names appears as a literal in oaf-api -- pydantic derives them from the field names and
    `env_prefix="OAF_"` -- so a code search for any of them returns zero and that zero says nothing.
    """
    return [
        f"      OAF_MASTER_KEY_DIR: {MASTER_KEYS}",
        f"      OAF_VAULT_SERVICE_PASSWORD_FILE: {SECRETS}/{VAULT_SERVICE_PASSWORD}",
        f"      OAF_NOTIFY_PASSWORD_FILE: {SECRETS}/{NOTIFY_PASSWORD}",
    ]


def _admission_env() -> list[str]:
    """The admission cache's login, for both api processes (OpenAgenticFramework#339).

    Not a vault setting: it is the login M1's and M2's outbox readers are granted to, which
    `oaf_app` is not. Like the vault's, the name is derived by pydantic and appears nowhere as a
    literal in oaf-api.
    """
    return [f"      OAF_ADMISSION_PASSWORD_FILE: {SECRETS}/{ADMISSION_PASSWORD}"]


def _platform_root_env(fingerprint: str | None) -> list[str]:
    """The release's platform root, for both api processes (oaf-api#466; M05 R15, plan Gaps 5).

    Each builds M5's trust policy, which pins this root by default with the platform publisher
    `oaf` approved for it, and each refuses to start without it (`PlatformRootSettingError`), so
    it goes on both or the second process restart-loops. Written from `release.yaml` and not
    overridable from the shell: it is the release's trust anchor, and an operator who trusts
    another root pins it through M5's trust routes, which audit the change. A release that names
    none emits nothing, for an api image from before oaf-api#466.
    """
    return [] if fingerprint is None else [f"      OAF_PLATFORM_ROOT_FINGERPRINT: {fingerprint}"]


def _migrate_api_env(fingerprint: str | None, descriptor: bool) -> list[str]:
    """What `oaf-platform-install` reads in `migrate-api` besides its login (oaf-api#556).

    The platform root it verifies the image's packages against -- the release's, the same value
    both api processes pin -- and M18's object store, where it stores what it installs. A
    release that names no root emits none, and the step then installs nothing. With a
    descriptor, also the descriptor path `oaf-release-record` reads (see GENERATION_STEPS).
    """
    return [
        "    environment:",
        *_platform_root_env(fingerprint),
        f"      OAF_FILES_DIR: {FILES_DIR}",
        *(_descriptor_env() if descriptor else []),
    ]


def _token_volume(service: str) -> str:
    """The compose-level name of one service's token volume."""
    return f"oaf-token-{service}"


def _token_file(service: str) -> list[str]:
    """One service's own token, read-only, by subpath: the one file, never the volume."""
    return [
        "      - type: volume",
        f"        source: {_token_volume(service)}",
        f"        target: {TOKENS}/{TOKEN_FILE}",
        "        read_only: true",
        "        volume:",
        f"          subpath: {TOKEN_FILE}",
    ]


# The settings name for a service's own token file. Written out once: the api image and the
# oaf-runner image (v0.1.0 onward) both read it under this name.
TOKEN_ENV = "OAF_SERVICE_TOKEN_FILE"


# Where a caller reaches oaf-api's internal listener. oaf-api and oaf-runner both default it to
# `http://api:9000`, but the listener is its own service here (`api-internal`), so a caller left on
# the default cannot connect: oaf-auth then revokes the session it just made because its login audit
# was not written, and answers 503.
API_INTERNAL_URL = "http://api-internal:9000"  # INTERNAL_PORT, defined further down


def _token_env() -> list[str]:
    """Where this process reads its own service token, and where it presents it.

    The path is the same in every service, because each one is a different volume mounted at it.
    A token exists to call the internal listener, so every holder is told where that listener is.
    """
    return [
        f"      {TOKEN_ENV}: {TOKENS}/{TOKEN_FILE}",
        f"      OAF_API_INTERNAL_URL: {API_INTERNAL_URL}",
    ]


def _db_login(user: str) -> list[str]:
    """What a service needs to log in as ``user`` from that login's own password file."""
    return [
        "      OAF_DATABASE_HOST: postgres",
        '      OAF_DATABASE_PORT: "5432"',
        "      OAF_DATABASE_NAME: oaf",
        f"      OAF_DATABASE_USER: {user}",
        f"      OAF_DATABASE_PASSWORD_FILE: {SECRETS}/{user}.password",
    ]


def _publish(addr_var: str, port_var: str, port_default: int, target: int) -> str:
    """One published port, on that service's own bind address, falling back to OAF_BIND_ADDR.

    Three services publish a host port in the default install and they shared one address setting,
    `OAF_BIND_ADDR`. That made two reasonable requests mutually exclusive: binding the api and the
    ui to loopback for a reverse proxy also unbound inbound email's port 25, which
    `docs/operations/production-readiness.md` requires on a public address. So each gets its own
    variable and falls back to the shared one:

        ${OAF_API_BIND_ADDR:-${OAF_BIND_ADDR:-0.0.0.0}}

    compose resolves the inner expression first, so an install that sets only `OAF_BIND_ADDR` keeps
    today's behaviour exactly, and one that sets neither still publishes on every address.

    **`OAF_BIND_ADDRESS` is a different setting** -- the runner's and the broker's fixed address on
    the internal network, which comes from the deployment (ADR 0020 point 8). The near-identical
    name is a trap; nothing here touches it.
    """
    return f'      - "${{{addr_var}:-${{OAF_BIND_ADDR:-0.0.0.0}}}}:${{{port_var}:-{port_default}}}:{target}"'


def _after_migrate(token: bool = False, after: tuple[str, ...] = ()) -> list[str]:
    """After the migrations, and -- for a service that reads a token -- after the writer.

    The second half is measured rather than tidy. A `volume.subpath` naming a file the volume does
    not hold makes `up -d` exit 1 with that service created and never started, and oaf-api's
    `_read_service_token` raises on a missing or empty file from inside `build_gateway`, at
    construction. So a reader that starts before `first-boot` has finished is a broken install,
    not a slow one.

    ``after`` names further one-shots this service waits on, for a module migrated by another
    repository. It goes in THIS block rather than a second `depends_on`, which compose would
    read as a duplicate key and silently keep one of.
    """
    return [
        "    depends_on:",
        "      migrate-api:",
        "        condition: service_completed_successfully",
        *(["      first-boot:",
           "        condition: service_completed_successfully"] if token else []),
        *[line for name in after for line in
          (f"      {name}:", "        condition: service_completed_successfully")],
    ]


# The two internal listeners the gateway forwards to (phase 1 plan Task 27, Ruling I3). Neither is
# published: the UI's one address reaches every public operation through the gateway. `auth` is
# reached by name; `runner` by its fixed address, for the reason given where the forward is written.
# Both are written out so that renaming a service without changing the forward is a visible
# difference rather than a silent one.
AUTH_PORT = 8001
RUNNER_PORT = 8002
# The api's internal listener (ADR 0020 point 1), which every other service calls it on. The api's
# `internal_port` setting DECLARES this port and binds nothing -- an ASGI factory returns an app
# and the server picks the socket -- so the `--port` below is what actually makes it true, and the
# two have to stay in step. Published by nobody: it is reached on the internal network only.
INTERNAL_PORT = 9000
assert API_INTERNAL_URL.endswith(f":{INTERNAL_PORT}"), "API_INTERNAL_URL and INTERNAL_PORT disagree"
DOCKER_SOCKET = "/var/run/docker.sock"
# The runner joins the socket's group at start, read from the socket itself (OpenAgenticFramework
# #518). The runner image runs as `oaf` (uid 10001) with a group of its own, and the engine's socket
# is `root:<docker group>` with mode 660, so without that group every Docker call is `Permission
# denied` and the runner logs `box event stream failed: ConnectError` for ever. The group's number
# is the HOST's (the runner host: 125; Docker Desktop: 0, where the socket is `root:root`), so no default
# written here can be right everywhere. It used to be `group_add: ["${OAF_DOCKER_GID:-0}"]`, which
# the scripts here set and a plain `docker compose up` -- the documented install -- did not, so the
# documented install could not start a box and no test noticed.
#
# So the container starts as root, and this step stats the mounted socket, takes its group as the
# process's only supplementary group, drops to the image's own user and group, restores the HOME
# that user had, and execs the image's command. The runner process is then exactly what it was
# before -- uid 10001, PID 1, its own primary group -- plus the one group the socket needs. Root
# for those few lines grants nothing the socket does not already: whoever holds this socket can
# start a privileged container on the host. A socket that is absent, or a path that is not one, stops
# the start with the reason, rather than leaving a runner up that can never start a box. No `$` anywhere in
# it, so compose interpolates nothing; it is plain Python because the image is (python:3.12-slim
# promises no `setpriv`). Only the runner: the broker shares the image and holds no socket.
RUNNER_USER = "oaf"
# One line of `;`-joined statements: the generated file carries no backslash and no block scalar,
# which the release tests hold it to, so neither a `\n` escape nor a `try:` block is available.
RUNNER_START = "; ".join((
    "import os, pwd, stat, sys",
    f"s = '{DOCKER_SOCKET}'",
    # A socket, not merely a path: a bind whose host path is missing makes an empty DIRECTORY
    # there, which stats fine and carries root's group.
    "os.path.exists(s) and stat.S_ISSOCK(os.stat(s).st_mode) or sys.exit(f'runner start: {s} is "
    "not a socket, so this service cannot start a box; mount the container engine socket there')",
    "g = os.stat(s).st_gid",
    f"u = pwd.getpwnam('{RUNNER_USER}')",
    "os.setgroups([g])",
    "os.setgid(u.pw_gid)",
    "os.setuid(u.pw_uid)",
    "os.environ['HOME'] = u.pw_dir",
    "print(f'runner start: uid {u.pw_uid} with the group of {s} ({g})', flush=True)",
    "os.execvp(sys.argv[1], sys.argv[1:])",
))


def _service_auth(image: str, tokens: tuple[str, ...]) -> list[str]:
    """`oaf-auth`: sign-in, sessions and refresh, in a process of its own (ADR 0009)."""
    token = "auth" in tokens
    return [
        "  # A second entry point of the api image: M1's sign-in, sessions and refresh, under its",
        "  # own login `oaf_auth` — the only role that may mint a session (ADR 0014, T3). It holds",
        "  # no M3 code, no master key and no grant on any M3 function (R23, T11), so the",
        "  # master-key volume is absent here rather than merely unused, and it reads nothing from",
        "  # the secrets volume but its own login's file. The gateway forwards `/v1/auth/` to it on",
        "  # the internal network, so it publishes no port.",
        "  auth:",
        f"    image: {image}",
        *_after_migrate(token),
        '    command: ["uvicorn", "oaf_api.auth_app:create_auth_app", "--factory",'
        f' "--host", "0.0.0.0", "--port", "{AUTH_PORT}"]',
        "    environment:",
        *_db_login("oaf_auth"),
        *(_token_env() if token else []),
        "      # A JSON array: the process parses this setting as a list.",
        f"      OAF_ALLOWED_ORIGINS: {ALLOWED_ORIGINS}",
        f"      OAF_API_PUBLIC_ORIGIN: {API_PUBLIC_ORIGIN}",
        # The gateway calls on `internal` and forwards the client address it worked out. When it
        # could not see past a proxy it forwards that proxy's address, on `edge` or in the
        # operator's list, and this service logs a trusted address as `unknown` rather than as the
        # client (OpenAgenticFramework#111). No comma after the subnets when the operator set none.
        f"      OAF_TRUSTED_PROXIES: {INTERNAL_SUBNET},{EDGE_SUBNET}"
        "${OAF_TRUSTED_PROXIES:+,${OAF_TRUSTED_PROXIES:-}}",
        "    volumes:",
        *_secret_file("oaf_auth.password"),
        *(_token_file("auth") if token else []),
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


def _service_internal(
    image: str, tokens: tuple[str, ...], platform_root: str | None = None
) -> list[str]:
    """`api-internal`: the api's internal listener, the callee of every internal call -- and,
    for the runner's box start, a caller of one (oaf-kernel#185)."""
    # The `api` identity's token, the one `api` itself presents: oaf-orchestrator's
    # `get_run_pins` names its caller `api`, and both processes are the api to every callee, as
    # the orchestrator's two processes share the `orchestrator` token. A token registered under
    # `api-internal` would be refused by that declaration.
    token = "api" in tokens
    pins = token and "orchestrator" in tokens
    return [
        "  # A second process over the api image: the internal listener of ADR 0020 point 1, which",
        f"  # serves `/internal/<module>/v<major>/...` on port {INTERNAL_PORT} for the other",
        "  # services. Callers reach it at `http://api-internal:" + str(INTERNAL_PORT) + "` -- the",
        "  # service is named after whose listener it is, since it is the api's own second process",
        "  # and not a module of its own. It serves no public route and publishes no port: the",
        "  # gateway on `api` is the only way in from outside.",
        "  #",
        "  # The api's own login, `oaf_app`: the same image, the same grants and the same password",
        "  # file, which is what makes a second process of it legitimate. It verifies a caller",
        "  # through `oaf.verify_service_token` (ADR 0020 point 3), and since oaf-kernel#185 it also",
        "  # calls out once: the runner's box start asks it for a run's package mounts and package",
        "  # objects, and it reads which packages the run pins from oaf-orchestrator's `get_run_pins`",
        "  # under the run's credential. That call presents the `api` identity's token -- the same",
        "  # file `api` reads, since the declaration names the caller `api` -- and without it both",
        "  # operations answer 503. The package bytes are M18's, so it holds `oaf-files` as `api`",
        "  # does. And the release's platform root, which its trust policy pins, as on `api`.",
        "  #",
        "  # It also serves M3 to `oaf-auth` (oaf-api#281): sealing and opening a TOTP seed. So it",
        "  # builds the vault from the same settings as `api` -- the master-key volume, M3's service",
        "  # login and `oaf_notify`'s. And the admission cache's login, `oaf_admission`, as on `api`",
        "  # (OpenAgenticFramework#339). It holds the key volume whole and WRITABLE although it",
        "  # creates no key: the image's entry point sets the directory's mode on every start and",
        "  # probes that a file can be made in it, and refuses a read-only mount at the mode.",
        "  api-internal:",
        f"    image: {image}",
        # Root on purpose and dropped immediately, as on `api` (OpenAgenticFramework#211). This
        # service needs it in its own right rather than by symmetry: it waits only on
        # `migrate-api`, while `api` also waits on `first-boot`, so on a fresh install it CAN
        # reach the root-owned key volume before `api` does -- eligible earlier, not ordered
        # earlier, which is enough to break the install on any `up` where it wins.
        f'    user: "{ROOT_USER}"',
        *_after_migrate(token),
        '    command: ["uvicorn", "oaf_api.app:create_internal_app", "--factory",'
        f' "--host", "0.0.0.0", "--port", "{INTERNAL_PORT}"]',
        "    environment:",
        *_db_login("oaf_app"),
        *(_token_env() if token else []),
        *([f"      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:{INTERNAL_PORT}"]
          if pins else []),
        *_vault_env(),
        *_admission_env(),
        *_platform_root_env(platform_root),
        f"      OAF_FILES_DIR: {FILES_DIR}",
        "    volumes:",
        *_secret_file("oaf_app.password"),
        *_secret_file(VAULT_SERVICE_PASSWORD),
        *_secret_file(NOTIFY_PASSWORD),
        *_secret_file(ADMISSION_PASSWORD),
        f"      - {MASTER_KEY_VOLUME}:{MASTER_KEYS}",
        f"      - {FILES_VOLUME}:{FILES_DIR}",
        *(_token_file("api") if token else []),
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


def _service_worker(image: str, tokens: tuple[str, ...]) -> list[str]:
    """`oaf-worker`: the per-module outbox readers and the event-job loop."""
    token = "worker" in tokens
    return [
        "  # A third entry point of the api image: the per-module outbox readers and the event-job",
        "  # loop (architecture section 1; phase 1 plan Task 19b). It reaches an outbox only",
        "  # through that module's reader definer and jobs only through `oaf.dequeue_job()`, which",
        "  # mints the `job` credential each one runs under (R38, C9, C53) — no table grant, no",
        "  # listener of its own and so no port.",
        "  worker:",
        f"    image: {image}",
        *_after_migrate(token),
        '    command: ["oaf-worker"]',
        # A read-only root: measured running (glue#36) it writes nowhere on its filesystem, so
        # it gets no tmpfs either.
        "    read_only: true",
        "    environment:",
        *_db_login("oaf_worker"),
        *(_token_env() if token else []),
        "    volumes:",
        *_secret_file("oaf_worker.password"),
        *(_token_file("worker") if token else []),
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


# The three maintenance logins of oaf-api#406, each with its own password file that `bootstrap`
# writes like every other login's. They replace `oaf_maint` for the services, whose password is
# printed once and stored nowhere (ADR 0010 point 7a), so no service could ever hold it.
FILES_MAINTENANCE_LOGIN = "oaf_files_maintenance"
ORCHESTRATOR_CONSUMERS_LOGIN = "oaf_orchestrator_consumers"
RUNNER_MAINTENANCE_LOGIN = "oaf_runner_maintenance"
# oaf-triggers' own two (oaf-triggers#24), the same shape: the tenancy lifecycle consumer's apply
# login (A89 and its cursor) and the firing loop's (A81, the firing-job dequeue and finish, and the
# firing's reads and outcome write under its job's credential). `oaf_worker`, which four services
# share, no longer takes a firing job.
TRIGGERS_MAINTENANCE_LOGIN = "oaf_triggers_maintenance"
TRIGGERS_WORKER_LOGIN = "oaf_triggers_worker"
# How often `files-maintenance` runs its one pass. `oaf-files-maintenance` does one pass and exits
# ("the install schedules it"), so the service is a loop around it. An hour by default: the purge
# grace is 24 hours, and a pass that finds nothing is a few queries.
FILES_MAINTENANCE_INTERVAL = "${OAF_FILES_MAINTENANCE_INTERVAL_S:-3600}"
_FILES_MAINTENANCE = (
    "trap 'exit 0' TERM INT; while :; do "
    "oaf-files-maintenance || echo files-maintenance: the pass exited $$?; "
    f"sleep {FILES_MAINTENANCE_INTERVAL} & wait $$!; done"
)


def _service_files_maintenance(image: str, tokens: tuple[str, ...]) -> list[str]:
    """`oaf-files-maintenance`: M18's tenant byte purge, installation sweep and purge health."""
    return [
        "  # A fifth entry point of the api image: M18's maintenance pass (oaf-api#30, #406) -- the",
        "  # grace-end tenant byte purge, the installation sweep and the purge-health read -- run",
        "  # once an hour by the loop below, since the program does one pass and exits. Its own login",
        f"  # `{FILES_MAINTENANCE_LOGIN}`, which may execute exactly the purge's definers, and the",
        "  # object volume, whose bytes it deletes. No token, no vault, no listener and no port.",
        "  files-maintenance:",
        f"    image: {image}",
        *_after_migrate(),
        f'    command: ["sh", "-c", {_q(_FILES_MAINTENANCE)}]',
        "    environment:",
        *_db_login(FILES_MAINTENANCE_LOGIN),
        f"      OAF_FILES_DIR: {FILES_DIR}",
        "    volumes:",
        *_secret_file(f"{FILES_MAINTENANCE_LOGIN}.password"),
        f"      - {FILES_VOLUME}:{FILES_DIR}",
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


def _service_sweeper(image: str, tokens: tuple[str, ...]) -> list[str]:
    """`oaf-sweeper`: the scheduled jobs (owner decision D1, option A)."""
    token = "sweeper" in tokens
    return [
        "  # A fourth entry point of the api image: the work phase 1 needs with nobody at the",
        "  # keyboard — grace-end purge, master-key rotation, the sign-up key worker and the",
        "  # rate-limit sweep (architecture section 1, Background work). **Owner decision D1",
        "  # (OpenAgenticFramework#42, decided 2026-10-31): option A** — its own login",
        "  # `oaf_sweeper` with its own 0400 password file, rather than reusing `oaf_worker`, so",
        "  # bulk deletion stays away from the login every run touches. `EXECUTE` on exactly those",
        "  # definers and no table grant; each job takes an advisory lock, so a second sweeper is",
        "  # safe. No listener and no port.",
        "  sweeper:",
        f"    image: {image}",
        *_after_migrate(token),
        '    command: ["oaf-sweeper"]',
        # A read-only root: measured running (glue#36) it writes nowhere on its filesystem, so
        # it gets no tmpfs either.
        "    read_only: true",
        "    environment:",
        *_db_login("oaf_sweeper"),
        *(_token_env() if token else []),
        "    volumes:",
        *_secret_file("oaf_sweeper.password"),
        *(_token_file("sweeper") if token else []),
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


def _service_migrate_runner(image: str) -> list[str]:
    """`migrate-runner`: `m10_runner`'s chain, from the runner image, after the api's chain."""
    return [
        "  # One-shot: `m10_runner`'s migrations, which live in oaf-runner rather than in this",
        "  # chain (ADR 0010; oaf-api's guard manifest lists the module in `EXTERNAL_MODULES`).",
        "  # It runs the RUNNER image, because that is the only one holding those scripts, and as",
        "  # the owner login like `migrate-api`. Emitted only when `release.yaml` pins a runner,",
        "  # the same gate as the `runner` service, so the pair appear and vanish together.",
        "  migrate-runner:",
        f"    image: {image}",
        "    depends_on:",
        "      migrate-api:",
        "        condition: service_completed_successfully",
        f'    entrypoint: ["sh", "-c", {_q(_MIGRATE_RUNNER)}]',
        "    volumes:",
        *_secret_file("oaf_owner.password"),
        "    networks: [internal]",
        '    restart: "no"',
    ]


# `m09_orchestrator` is migrated by oaf-orchestrator, as `m10_runner` is by oaf-runner, and for the
# same reasons: the scripts live in that image, they run as the owner login, and `--no-guard` is
# required because the orchestrator image has oaf-kernel's `oaf-migrate` and not oaf-api's guard
# hook. The command is the one `oaf_orchestrator/migrations/__init__.py` names.
_MIGRATE_ORCHESTRATOR = (
    "set -eu; pw=$$(cat " + SECRETS + "/oaf_owner.password); "
    "export OAF_DATABASE_URL=postgresql://oaf_owner:$$pw@postgres:5432/oaf; "
    "exec oaf-migrate upgrade --module m09_orchestrator --migrations oaf_orchestrator.migrations"
    " --no-guard"
)

# The orchestrator's two listeners (oaf-orchestrator `settings.py`): the public run API the
# gateway forwards `/v1/runs` to (ruling R11), and its internal listener. Neither is published.
ORCHESTRATOR_PORT = 8003

# Where every service that reads the release's engine descriptor finds it (slice amendment S0-7).
# A compose config rather than a volume: its content is the descriptor itself, written into this
# file by `render`, so there is no writer, no ordering and nothing on the host to point at. Compose
# mounts it read-only and world-readable (measured on Compose 2.40.3: `-r--r--r--`, root-owned, read
# by uid 10001). It carries no secret -- it is a list of public image references.
DESCRIPTOR_CONFIG = "engines-descriptor"
DESCRIPTOR_PATH = "/run/oaf/engines.json"


def release_pieces(manifest: dict) -> str:
    """The release's own list, as ``OAF_RELEASE_PIECES`` carries it to the api (contract M17,
    *Amendments (2026-12-10, image versions on Platform health)*): the release name and each piece
    with an image, by name, version and image, in manifest order. A piece with no image of its own
    (``box``, whose images are pulled by the runner) is not a running piece and is left out."""
    pieces = [
        {"name": name, "version": fields["version"], "image": fields["image"]}
        for name, fields in manifest["pieces"].items()
        if fields.get("image")
    ]
    value = json.dumps({"release": manifest["release"], "pieces": pieces}, separators=(",", ":"))
    if "\\" in value:
        # JSON escaped a quote, backslash or control character, and compose.yaml carries no
        # backslash (the comment strip's bound). No release name, version or image has one.
        raise ManifestError("a release, piece name, version or image holds a character JSON escapes")
    return value


def _release_pieces_env(manifest: dict) -> list[str]:
    # Single-quoted, as OAF_ALLOWED_BOX_IMAGES is: JSON's double quotes then need no backslash,
    # which this file never emits (the comment strip's bound, test_release_manifest). `$$` because
    # Compose interpolates `$` inside any value, quoted or not, and reads `$$` as one `$`.
    value = release_pieces(manifest).replace("'", "''").replace("$", "$$")
    return [f"      OAF_RELEASE_PIECES: '{value}'"]


def _descriptor_env() -> list[str]:
    return [f"      OAF_ENGINES_DESCRIPTOR: {DESCRIPTOR_PATH}"]


# Compose leaves a running container alone when only a config's `content` changes: the service
# names the config, not its bytes, so `docker compose up -d` (and `oaf-admin upgrade`, which stops
# the services and starts them again from the new file) keeps every reader of the descriptor on the
# old one. Measured on Compose 2.40.3: a container mounting a content config read the first content
# after `up -d` with the second. A release that changed only an engine image then left the
# orchestrator handing boxes the old digest while the runner, whose environment did change, admitted
# only the new one: `box.image_not_allowed` on every run (OpenAgenticFramework#607). This label is
# the descriptor's digest, so a new descriptor is a new service definition and Compose recreates
# each reader with it (measured the same way: recreated on `up -d`, and on `up -d` after `stop`).
DESCRIPTOR_LABEL = "org.openagenticframework.engines-descriptor-sha256"


def descriptor_digest(engines: list[dict]) -> str:
    """The sha256 of the descriptor exactly as the compose file carries it."""
    return hashlib.sha256(_descriptor_json(engines).encode("ascii")).hexdigest()


def _descriptor_config(digest: str) -> list[str]:
    return [
        "    configs:",
        f"      - source: {DESCRIPTOR_CONFIG}",
        f"        target: {DESCRIPTOR_PATH}",
        "    labels:",
        f"      {DESCRIPTOR_LABEL}: {_q(digest)}",
    ]


def _service_migrate_orchestrator(image: str, after_runner: bool) -> list[str]:
    """`migrate-orchestrator`: `m09_orchestrator`'s chain, from the orchestrator image."""
    return [
        "  # One-shot: `m09_orchestrator`'s migrations, which ship in oaf-orchestrator (ADR 0010),",
        "  # as the owner login, after the api's chain and the runner's -- the order the phase 2",
        "  # plan fixes. Emitted only when `release.yaml` pins an orchestrator, like its services.",
        "  migrate-orchestrator:",
        f"    image: {image}",
        "    depends_on:",
        "      migrate-api:",
        "        condition: service_completed_successfully",
        *(["      migrate-runner:",
           "        condition: service_completed_successfully"] if after_runner else []),
        f'    entrypoint: ["sh", "-c", {_q(_MIGRATE_ORCHESTRATOR)}]',
        "    volumes:",
        *_secret_file("oaf_owner.password"),
        "    networks: [internal]",
        '    restart: "no"',
    ]


def _orchestrator_env(
    token: bool, descriptor: str, diagnostic: str | None = None, ingestion: str | None = None,
    workflow: str | None = None,
) -> list[str]:
    """What both orchestrator processes are told beyond their login."""
    return [
        *(_token_env() if token else []),
        # By the runner's fixed address, for the reason `render` gives for the gateway's forwards:
        # the name can resolve to the runner's `edge` address, where nothing listens.
        f"      OAF_RUNNER_INTERNAL_URL: http://{RUNNER_ADDRESS}:{INTERNAL_PORT}",
        # What the worker writes into each box's engine spec: the broker's routes and the relay,
        # by the host names the runner gives the broker on that run's network.
        *_box_urls(),
        *(_descriptor_env() if descriptor else []),
        # The diagnostic box image, by digest (oaf-orchestrator `diagnostic_image`). Both processes
        # read it: the listener to admit a diagnostic start, the worker to start its box.
        *([f"      OAF_DIAGNOSTIC_IMAGE: {diagnostic}"] if diagnostic else []),
        # The knowledge ingestion box image, by digest (oaf-orchestrator `ingestion_image`), read
        # the same way: the listener admits a `knowledge_ingestion` system run, the worker starts it.
        *([f"      OAF_INGESTION_IMAGE: {ingestion}"] if ingestion else []),
        # The workflow box image, by digest (oaf-orchestrator `workflow_image`): the worker starts
        # every workflow box with it. Given to both processes like the two above, so the pair can
        # never disagree about it.
        *([f"      OAF_WORKFLOW_IMAGE: {workflow}"] if workflow else []),
    ]


def _service_orchestrator(
    image: str, tokens: tuple[str, ...], descriptor: str, diagnostic: str | None = None,
    ingestion: str | None = None, workflow: str | None = None,
) -> list[str]:
    """`oaf-orchestrator`: the public run API and the internal listener, one process."""
    token = "orchestrator" in tokens
    return [
        "  # M9's two doors (oaf-orchestrator; ruling R11): the public run API on "
        f"{ORCHESTRATOR_PORT}, which the",
        "  # gateway forwards `/v1/runs` to, and the internal listener on "
        f"{INTERNAL_PORT}. One process, the image's",
        "  # default command. The api's login `oaf_app`, which is the one its schema grants the",
        "  # listeners (its migration 0001); the claim and the lease are the worker's, below. Its",
        "  # token is the `orchestrator` identity's, shared with the worker. No published port.",
        "  orchestrator:",
        f"    image: {image}",
        *_after_migrate(token, after=("migrate-orchestrator",)),
        "    environment:",
        *_db_login("oaf_app"),
        *_orchestrator_env(token, descriptor, diagnostic, ingestion, workflow),
        "    volumes:",
        *_secret_file("oaf_app.password"),
        *(_token_file("orchestrator") if token else []),
        *(_descriptor_config(descriptor) if descriptor else []),
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


def _service_orchestrator_worker(
    image: str, tokens: tuple[str, ...], descriptor: str, diagnostic: str | None = None,
    ingestion: str | None = None, workflow: str | None = None,
) -> list[str]:
    """`oaf-orchestrator-worker`: claims runs and drives each one to a terminal state."""
    token = "orchestrator" in tokens
    return [
        "  # The orchestrator's run worker, a second entry point of the same image: it claims a",
        "  # run, asks the runner for its box and drives it to the end. Its own login `oaf_worker`,",
        "  # because only that login may execute `oaf.claim_run()` and mint a run credential",
        "  # (rules.md), so a compromised listener can take no run. It reads the engine descriptor",
        "  # to find the image a run's engine runs as. No listener, no port.",
        "  #",
        "  # **Two of them, and the second one is load-bearing.** A worker claims one run and drives",
        "  # it to the end -- `run_once` awaits `drive`, whose docstring is \"watch the run until it",
        "  # ends\" -- so one worker is a ceiling of one running run per install. Measured 23 Nov",
        "  # 2026: a long-lived assistant run held the only worker from 10:08:34, a knowledge",
        "  # ingestion run queued at 10:12:03 was never claimed, and the interface gave up waiting",
        "  # for the source to read Ready at 10:14:03. The worker was healthy throughout and renewing",
        "  # its lease every 10 s, so nothing was about to free: the run was simply not finished, and",
        "  # a queued run waits for a worker rather than for a lease to lapse. The",
        "  # database was never the limit: `oaf.claim_run()` allows `run_cap_default.cap` = 10",
        "  # concurrent runs per tenant and claims `FOR UPDATE ... SKIP LOCKED`, so two workers never",
        "  # claim the same queued run in the same moment -- a narrower promise than it sounds.",
        "  # a run whose lease lapses IS handed to another worker, deliberately, and fencing is what",
        "  # makes that safe -- so the guarantee here is against a double claim, not against a run",
        "  # ever changing hands. The deployment was the limit, at 1 of 10.",
        "  #",
        "  # Two is a floor, not a fix for the class: two long-lived runs reproduce it exactly. Nothing",
        "  # ties this number to the per-tenant cap -- the cap is what one workspace may run, this is",
        "  # what this installation can run at all, and it is the lower of the two that bites. An",
        "  # install whose people build in parallel raises `replicas` rather than finding the ceiling.",
        "  orchestrator-worker:",
        f"    image: {image}",
        *_after_migrate(token, after=("migrate-orchestrator",)),
        '    command: ["oaf-orchestrator-worker"]',
        "    environment:",
        *_db_login("oaf_worker"),
        *_orchestrator_env(token, descriptor, diagnostic, ingestion, workflow),
        "    volumes:",
        *_secret_file("oaf_worker.password"),
        *(_token_file("orchestrator") if token else []),
        *(_descriptor_config(descriptor) if descriptor else []),
        "    networks: [internal]",
        "    restart: unless-stopped",
        "    deploy:",
        f"      replicas: {RUN_WORKERS}",
    ]


def _service_orchestrator_consumers(image: str) -> list[str]:
    """`oaf-orchestrator-consumers`: M9's tenancy lifecycle consumer."""
    return [
        "  # The orchestrator's third entry point: M9's tenancy lifecycle consumer. It reads M2's",
        "  # outbox through M2's reader as `oaf_worker` (A76's grantee) and applies each suspension,",
        "  # reactivation, deletion or restore through A85 as its own login",
        f"  # `{ORCHESTRATOR_CONSUMERS_LOGIN}` (oaf-api#406, oaf-orchestrator#44): two logins, each",
        "  # with its own password file, each for one call. It calls no other service, so it holds",
        "  # no token. No listener, no port.",
        "  orchestrator-consumers:",
        f"    image: {image}",
        *_after_migrate(after=("migrate-orchestrator",)),
        '    command: ["oaf-orchestrator-consumers"]',
        "    environment:",
        *_db_login("oaf_worker"),
        f"      OAF_MAINT_DATABASE_PASSWORD_FILE: {SECRETS}/{ORCHESTRATOR_CONSUMERS_LOGIN}.password",
        "    volumes:",
        *_secret_file("oaf_worker.password"),
        *_secret_file(f"{ORCHESTRATOR_CONSUMERS_LOGIN}.password"),
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


# `m11_triggers` is migrated by oaf-triggers, as `m09_orchestrator` is by oaf-orchestrator: the
# scripts live in that image (its Dockerfile import-checks `oaf_triggers.migrations`), they run as
# the owner login, and `--no-guard` because the image has oaf-kernel's `oaf-migrate` and not
# oaf-api's guard hook. oaf-api's guard pins this chain by digest and checks it on the next
# `migrate-api`. The command is the one `oaf_triggers/migrations/__init__.py` names.
_MIGRATE_TRIGGERS = (
    "set -eu; pw=$$(cat " + SECRETS + "/oaf_owner.password); "
    "export OAF_DATABASE_URL=postgresql://oaf_owner:$$pw@postgres:5432/oaf; "
    "exec oaf-migrate upgrade --module m11_triggers --migrations oaf_triggers.migrations"
    " --no-guard"
)

# The trigger service's public listener (oaf-triggers `settings.py`, `port`): the trigger API and
# `receiveWebhook`, which the gateway forwards `/v1/triggers` and `/v1/hooks` to (M11 section 3,
# P2-G5). Not published: an outside sender reaches a webhook through the api's one address.
TRIGGERS_PORT = 8004


def _service_migrate_triggers(image: str, after: tuple[str, ...]) -> list[str]:
    """`migrate-triggers`: `m11_triggers`' chain, from the triggers image, last of the chains."""
    return [
        "  # One-shot: `m11_triggers`' migrations, which ship in oaf-triggers (ADR 0010), as the",
        "  # owner login, last: the phase 2 plan's order is migrate-api, migrate-runner,",
        "  # migrate-orchestrator, migrate-triggers. Emitted only when `release.yaml` pins triggers.",
        "  migrate-triggers:",
        f"    image: {image}",
        "    depends_on:",
        "      migrate-api:",
        "        condition: service_completed_successfully",
        *[line for name in after for line in
          (f"      {name}:", "        condition: service_completed_successfully")],
        f'    entrypoint: ["sh", "-c", {_q(_MIGRATE_TRIGGERS)}]',
        "    volumes:",
        *_secret_file("oaf_owner.password"),
        "    networks: [internal]",
        '    restart: "no"',
    ]


def _service_triggers(image: str, tokens: tuple[str, ...]) -> list[str]:
    """`oaf-triggers`: the trigger API, webhook ingress and the internal listener, one process."""
    token = "triggers" in tokens
    return [
        "  # M11's service (oaf-triggers): the trigger API and webhook ingress on "
        f"{TRIGGERS_PORT}, which the",
        "  # gateway forwards `/v1/triggers` and `/v1/hooks` to, and the internal listener on "
        f"{INTERNAL_PORT}. One",
        "  # process, the image's default command. Four logins, each from its own password file;",
        "  # the api's `oaf_app`, which its schema grants the listeners (its migration 0001);",
        "  # `oaf_worker` for the webhook handler's no-credential steps",
        "  # (`oaf.resolve_webhook_endpoint`, `oaf.enqueue_webhook_firing`, `oaf.firing_outcome`) and",
        "  # to read M2's outbox (A76); and its own two (oaf-triggers#24),",
        f"  # `{TRIGGERS_WORKER_LOGIN}` for the schedule loop (A81, the firing-job dequeue and",
        f"  # finish) and `{TRIGGERS_MAINTENANCE_LOGIN}` for the tenancy lifecycle consumer (A89).",
        "  # Its own token, the `triggers` identity's. No published port.",
        "  triggers:",
        f"    image: {image}",
        *_after_migrate(token, after=("migrate-triggers",)),
        "    environment:",
        *_db_login("oaf_app"),
        "      OAF_WORKER_DATABASE_USER: oaf_worker",
        f"      OAF_WORKER_DATABASE_PASSWORD_FILE: {SECRETS}/oaf_worker.password",
        f"      OAF_TRIGGERS_WORKER_DATABASE_USER: {TRIGGERS_WORKER_LOGIN}",
        f"      OAF_TRIGGERS_WORKER_DATABASE_PASSWORD_FILE: {SECRETS}/{TRIGGERS_WORKER_LOGIN}.password",
        f"      OAF_MAINT_DATABASE_USER: {TRIGGERS_MAINTENANCE_LOGIN}",
        f"      OAF_MAINT_DATABASE_PASSWORD_FILE: {SECRETS}/{TRIGGERS_MAINTENANCE_LOGIN}.password",
        *(_token_env() if token else []),
        # M09's `start_triggered_run` and `await_trigger_response`. oaf-triggers' default is this
        # same address; written out so a renamed service is a visible difference.
        f"      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:{INTERNAL_PORT}",
        # The origin a webhook's URL is shown under (`Trigger.url`): the gateway's, as an outside
        # sender reaches it, which is the api's public origin.
        f"      OAF_PUBLIC_URL: {API_PUBLIC_ORIGIN}",
        "    volumes:",
        *_secret_file("oaf_app.password"),
        *_secret_file("oaf_worker.password"),
        *_secret_file(f"{TRIGGERS_WORKER_LOGIN}.password"),
        *_secret_file(f"{TRIGGERS_MAINTENANCE_LOGIN}.password"),
        *(_token_file("triggers") if token else []),
        "    networks: [internal]",
        "    restart: unless-stopped",
    ]


# The inbound-email listener's port inside the container (oaf-triggers `settings.py`,
# `smtp_port`), and the compose profile that starts it. Off by default, so `docker compose up`
# needs no mail setup and publishes no mail port (oaf-triggers `__main__.py`).
SMTP_PORT = 2525
INBOUND_EMAIL_PROFILE = "inbound-email"


def _service_triggers_smtp(image: str, tokens: tuple[str, ...]) -> list[str]:
    """`oaf-triggers smtp`: the inbound-email listener and the email intake loop (P4S-29)."""
    token = "triggers" in tokens
    return [
        "  # M11's inbound email (oaf-triggers `smtp`, P4S-29): the SMTP listener an operator points",
        "  # their MX at, and the intake loop that starts each message's run. Only under the",
        f"  # `{INBOUND_EMAIL_PROFILE}` profile: `docker compose --profile {INBOUND_EMAIL_PROFILE} up`.",
        f"  # It publishes host port 25 (OAF_SMTP_PORT) to its {SMTP_PORT}, and every RCPT is refused",
        "  # until the operator sets the mail domain (`PUT /v1/operator/inbound-email`). One login,",
        f"  # `{TRIGGERS_WORKER_LOGIN}`: the listener needs no credential (A17 and",
        "  # `oaf.resolve_email_address` are its definers) and the intake job runs under its bound",
        "  # credential, so it gets neither `oaf_app` nor `oaf_worker`. The `triggers` identity's token,",
        "  # for M9's start and M18's attachment store. On `edge` because it publishes a port.",
        "  triggers-smtp:",
        f"    image: {image}",
        f"    profiles: [{INBOUND_EMAIL_PROFILE}]",
        '    command: ["oaf-triggers", "smtp"]',
        *_after_migrate(token, after=("migrate-triggers",)),
        "    environment:",
        *_db_login(TRIGGERS_WORKER_LOGIN),
        f"      OAF_TRIGGERS_WORKER_DATABASE_USER: {TRIGGERS_WORKER_LOGIN}",
        f"      OAF_TRIGGERS_WORKER_DATABASE_PASSWORD_FILE: {SECRETS}/{TRIGGERS_WORKER_LOGIN}.password",
        *(_token_env() if token else []),
        f"      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:{INTERNAL_PORT}",
        "    volumes:",
        *_secret_file(f"{TRIGGERS_WORKER_LOGIN}.password"),
        *(_token_file("triggers") if token else []),
        "    ports:",
        _publish("OAF_SMTP_BIND_ADDR", "OAF_SMTP_PORT", 25, SMTP_PORT),
        "    networks: [internal, edge]",
        "    restart: unless-stopped",
    ]


# The bundled HTTPS front door's profile, and the volume its certificate store lives in. Off by
# default, exactly as `inbound-email` is: a plain `docker compose up` starts no proxy and publishes
# neither port, so the default install, the quickstart and the three topology rules are untouched.
# `check_topology.py` reads resolved `docker compose config` output, which omits a profile that is
# not enabled, so a profiled publisher never trips rule 1 -- the arrangement `triggers-smtp` has
# used for host port 25 since oaf-triggers#38.
TLS_PROFILE = "tls"
CADDY_DATA_VOLUME = "oaf-caddy"
# Where the generated Caddyfile is written inside the container, and the api paths the proxy sends
# to `api` rather than `ui`. Everything else is the UI, so one public name serves both and the
# browser calls the API same-origin.
CADDYFILE = "/etc/caddy/Caddyfile"
CADDY_API_PATHS = ("/v1/*", "/healthz", "/readyz")


def _caddyfile_lines(site: str) -> list[str]:
    """The Caddyfile, one list entry per line of it.

    Single-quoted where a word would otherwise be read by the shell that writes it: the braces and
    the path glob. The site address is the only substituted value.
    """
    return [f"{site} '{{'",
            *(f"reverse_proxy '{path}' api:8000" for path in CADDY_API_PATHS),
            "reverse_proxy ui:80",
            "'}'"]


def _service_caddy(image: str) -> list[str]:
    """`caddy`: the optional HTTPS front door (ADR 0023), under the `tls` profile alone."""
    site = "${OAF_PUBLIC_DOMAIN:-localhost}"
    write = "; ".join(
        f"echo {line} {'>' if n == 0 else '>>'} {CADDYFILE}"
        for n, line in enumerate(_caddyfile_lines(site))
    )
    return [
        "  # The bundled HTTPS front door (ADR 0023, Oscar's decision of 2026-12-10, which reverses",
        "  # install.md's bring-your-own-proxy advice): Caddy terminates TLS for the browser-facing",
        "  # door and reverse-proxies to `api` and `ui`. Started only under the"
        f" `{TLS_PROFILE}` profile,",
        f"  # by `docker compose --profile {TLS_PROFILE} up -d`.",
        "  #",
        "  # The certificate. With OAF_PUBLIC_DOMAIN set to a publicly resolvable name, Caddy obtains",
        "  # and renews a Let's Encrypt certificate itself over ACME HTTP-01 -- no timer, no reload",
        "  # hook -- which needs host port 80 reachable from the internet. With it unset the site is",
        "  # `localhost` and Caddy signs with its own internal CA, so a local HTTPS install works with",
        "  # no public name at all. HTTP-01 cannot issue a public certificate on a private network;",
        "  # DNS-01 would, and needs a provider plugin compiled in, which this image does not carry.",
        "  #",
        "  # It publishes 80 and 443 on EVERY address, and deliberately takes no bind variable: it is",
        "  # the listener the install is reached through, and it is the port the isolation check can",
        "  # name once the api and the ui are on loopback behind it (OAF_RUNNER_CHECK_HOST_PORTS; see",
        "  # docs/operations/install.md).",
        "  #",
        "  # The Caddyfile is written at start rather than shipped beside compose.yaml, because",
        "  # compose.yaml is the only file an install needs and this generator emits no multi-line",
        "  # scalar. Each `echo` below is one line of it.",
        "  caddy:",
        f"    image: {image}",
        f"    profiles: [{TLS_PROFILE}]",
        '    entrypoint: ["/bin/sh", "-c"]',
        f'    command: ["{write}; exec caddy run --config {CADDYFILE} --adapter caddyfile"]',
        "    volumes:",
        # The certificate store and the account key: lose it and every restart asks the CA again,
        # which the rate limits notice.
        f"      - {CADDY_DATA_VOLUME}:/data",
        "    ports:",
        '      - "${OAF_HTTP_PORT:-80}:80"',
        '      - "${OAF_HTTPS_PORT:-443}:443"',
        "    networks: [edge]",
        "    restart: unless-stopped",
    ]


def _service_pull_engine(piece: str, image: str) -> list[str]:
    """`pull-<engine piece>`: puts a box image in the local engine and checks it."""
    profile = OPTIONAL_ENGINE_PROFILES.get(piece)
    return [
        "  # One-shot, and the reason it exists is that nothing else would pull this image: a box",
        "  # is started per run by the runner, which creates the container and pulls nothing, so",
        "  # an image compose never names is an image the daemon does not have when the first run",
        "  # asks for it. Naming it here makes `up` pull it with every other pin, and the image's",
        "  # own `--self-test` (the check its publishing workflow runs before the push) makes a",
        "  # broken image fail here rather than in a run. No network, no volume, no secret.",
        *([f"  # Opt-in: only under the `{profile}` profile, because this image is in a private",
           "  # registry and a default pull would fail a plain `up` for anybody without access to it.",
           f"  # `docker compose --profile {profile} up -d` pulls and checks it. Nothing depends on it,",
           "  # so a run naming this engine on an install started without the profile fails on an",
           "  # absent image. With the profile, use `up -d`: `up --wait` reads the exit of a one-shot",
           "  # nothing waits on as a failure."] if profile else []),
        f"  pull-{piece}:",
        f"    image: {image}",
        *([f"    profiles: [{profile}]"] if profile else []),
        '    command: ["--self-test"]',
        "    network_mode: none",
        '    restart: "no"',
    ]


def _service_pull_box_image(piece: str, image: str) -> list[str]:
    """`pull-<box image piece>`: puts a non-engine box image in the local engine and checks it."""
    return [
        "  # One-shot, for the reason `pull-engines-*` exists: the runner starts this image per run",
        "  # (or per runner check) and pulls nothing, so compose names it to pull it. No network, no",
        "  # volume, no secret.",
        f"  pull-{piece}:",
        f"    image: {image}",
        *([f"    entrypoint: {json.dumps(BOX_IMAGE_ENTRYPOINTS[piece])}"]
          if piece in BOX_IMAGE_ENTRYPOINTS else []),
        f"    command: {json.dumps(BOX_IMAGE_PIECES[piece])}",
        *([f"    tmpfs: [\"{BOX_IMAGE_TMPFS[piece]}\"]"] if piece in BOX_IMAGE_TMPFS else []),
        # On a read-only root, as the runner starts every box: the diagnostic image's
        # `--self-test` refuses a writable root (oaf-box `self_test`, exit 70), and that check is
        # the point of running it here.
        "    read_only: true",
        "    network_mode: none",
        '    restart: "no"',
    ]


# The broker's control listener (oaf-runner `broker_control_port`): open, drain and close, called by
# the runner only. Its box-facing listeners (8080 broker, 8081 relay) are bound per run on its
# address on that run's network, never here.
BROKER_CONTROL_PORT = 8090
# What a box is told, in its engine spec, by both the orchestrator (which writes the spec) and the
# runner (which gives the broker these host names as aliases on each run's network). The two must
# agree, so they are written once.
BOX_BROKER_URL = "http://broker:8080"
BOX_API_URL = "http://broker:8081"
# The broker finds itself by these labels (oaf-runner `OAF_BROKER_CONTAINER_LABELS`): compose's own,
# for this project and this service, so two installs on one host never match each other's broker.
# `COMPOSE_PROJECT_NAME` is set by compose for interpolation from `-p` or `name:` (measured on
# Compose 2.40.3). JSON, because the runner parses a list.
BROKER_LABELS = (
    "'[\"com.docker.compose.project=${COMPOSE_PROJECT_NAME}\","
    "\"com.docker.compose.service=broker\"]'"
)


BOX_CEILINGS = [
    "      OAF_BOX_MAX_CPU: ${OAF_BOX_MAX_CPU:-4}",
    "      OAF_BOX_MAX_MEMORY_MB: ${OAF_BOX_MAX_MEMORY_MB:-8192}",
    "      OAF_BOX_MAX_DISK_MB: ${OAF_BOX_MAX_DISK_MB:-20480}",
    "      OAF_BOX_MAX_RUN_TIME_S: ${OAF_BOX_MAX_RUN_TIME_S:-604800}",
    "      OAF_BOX_MAX_WORKSPACE_MB: ${OAF_BOX_MAX_WORKSPACE_MB:-2048}",
]


def _box_urls() -> list[str]:
    return [
        f"      OAF_BOX_BROKER_URL: {BOX_BROKER_URL}",
        f"      OAF_BOX_API_URL: {BOX_API_URL}",
    ]


def _service_broker(image: str, tokens: tuple[str, ...]) -> list[str]:
    """`oaf-runner-broker`: the credential broker and the API relay, a second process of the runner image."""
    token = "runner" in tokens
    return [
        "  # The credential broker and its API relay (ADR 0019; oaf-runner#32): a second entry point",
        "  # of the runner image. A box's model call goes to it on the box's own network, and it",
        "  # adds the provider key the box never holds, after M01 resolves the box's broker token;",
        "  # the relay is the box's only path to the public API. It is service `runner` to every",
        "  # callee, so it reads the runner's token and the runner's login (the egress allowlist).",
        "  #",
        f"  # Its one listener here is the control listener on {BROKER_CONTROL_PORT}, bound to the fixed",
        "  # address below and called by the runner alone. The box-facing ports are opened per run on",
        "  # its address on that run's network, which the runner attaches it to, so no box-facing",
        "  # port is ever open on a compose network. No published port and no engine socket.",
        "  broker:",
        f"    image: {image}",
        *_after_migrate(token, after=("migrate-runner",)),
        '    command: ["oaf-runner-broker"]',
        "    environment:",
        *_db_login("oaf_worker"),
        *(_token_env() if token else []),
        f"      OAF_BIND_ADDRESS: {BROKER_ADDRESS}",
        f"      OAF_EGRESS_PLATFORM_NETWORKS: '{PLATFORM_NETWORKS}'",
        f"      OAF_BROKER_CONTROL_PORT: \"{BROKER_CONTROL_PORT}\"",
        # The relay's one destination, fixed at start. `api` is on both compose networks, so the
        # name can resolve to either address, and the gateway networks are exactly those two.
        "      OAF_PUBLIC_API_URL: http://api:8000",
        f"      OAF_RELAY_GATEWAY_NETWORKS: '[\"{INTERNAL_SUBNET}\",\"{EDGE_SUBNET}\"]'",
        *_box_urls(),
        # The journal's directory, written out (oaf-runner's default) so a moved path is a
        # visible difference from the volume mounted below.
        f"      OAF_BROKER_STATE_DIR: {BROKER_JOURNAL_DIR}",
        "    volumes:",
        *_secret_file("oaf_worker.password"),
        *(_token_file("runner") if token else []),
        f"      - {BROKER_JOURNAL_VOLUME}:{BROKER_JOURNAL_DIR}",
        # `edge` for the route out to a provider, which the broker's own egress check judges
        # (an operator allowlist entry for a private address), as it judges the runner's fetches.
        "    networks:",
        "      internal:",
        f"        ipv4_address: {BROKER_ADDRESS}",
        "      edge: {}",
        "    restart: unless-stopped",
    ]


def _service_runner(
    image: str,
    tokens: tuple[str, ...],
    box_images: tuple[str, ...] = (),
    orchestrator: bool = False,
    engine_pieces: tuple[str, ...] = (),
    box_pieces: tuple[str, ...] = (),
    runner_check: str | None = None,
) -> list[str]:
    """`oaf-runner`: M10's phase 1 slice — the address check and `proxy_fetch`."""
    token = "runner" in tokens
    return [
        "  # Its own service token, which M13's `record_installation_audit` on the internal listener",
        "  # needs: the allowlist audits every write there, and the image refuses to start without it.",
        "  #",
        "  # M10's phase 1 slice: the address check and `proxy_fetch`, which every platform-side",
        "  # fetch of a tenant-supplied address goes through (R18; architecture section 6 row 19,",
        "  # for M4's key tests). A separate image, so `release.yaml` pins it and this service",
        "  # exists only when it does. Its listener is internal; the gateway forwards to it.",
        "  runner:",
        f"    image: {image}",
        # Root only until RUNNER_START has joined the socket's group and dropped to the image's
        # user (OpenAgenticFramework#518); the reason is written there.
        f'    user: "{ROOT_USER}"',
        f"    entrypoint: {json.dumps(['python', '-c', RUNNER_START])}",
        '    command: ["oaf-runner"]',
        # Its own module's chain as well as the api's: the tables this image reads are created by
        # `migrate-runner`, so starting in parallel with it is a broken install, not a slow one.
        #
        # And the engine one-shots, which is an ORDERING claim and also the only thing that makes
        # `up --wait` able to return 0. A one-shot nothing depends on is a service compose waits on
        # as though it were long-running, so its exit 0 is read as a failure and the documented
        # first command of a clean install reports one -- measured on Compose 2.40.3, where the same
        # one-shot with and without a dependant gives exit 1 and exit 0. The runner is the right
        # dependant because it is what needs the image: a box is started per run by this service,
        # which pulls nothing, so the pull has to have finished before a run can ask for it. These
        # names and the `pull-*` services are built from one `engine_pieces` tuple at the call site,
        # so they cannot name different sets. An opt-in engine's pull (OPTIONAL_ENGINE_PROFILES) is
        # left out: a dependency on a service under a profile that is not enabled fails `up`, which
        # is exactly what making that pull opt-in exists to avoid.
        *_after_migrate(token, after=(
            "migrate-runner", *(f"pull-{n}" for n in (*engine_pieces, *box_pieces)
                                if n not in OPTIONAL_ENGINE_PROFILES))),
        "    environment:",
        *_db_login("oaf_worker"),
        *(_token_env() if token else []),
        # RA3: every listener on the one fixed address below, never the unspecified one. RA2: the
        # ranges it refuses outright. oaf-runner's 0002 seeds the same two into
        # `m10_runner.egress_platform_networks`, which A143 reads to refuse an overlapping entry.
        f"      OAF_BIND_ADDRESS: {RUNNER_ADDRESS}",
        f"      OAF_EGRESS_PLATFORM_NETWORKS: '{PLATFORM_NETWORKS}'",
        # The box images it may start (ADR 0021: platform images only, by digest), which are the
        # release's engine pins and nothing else. Unset, the runner admits no image at all, which
        # is the right answer for a release that pins no engine; JSON, because it parses a list.
        # It keeps listing an opt-in engine (OPTIONAL_ENGINE_PROFILES): a run naming that engine on
        # an install started without its profile fails on an absent image, not on this list.
        *([f"      OAF_ALLOWED_BOX_IMAGES: '{json.dumps(list(box_images))}'"] if box_images else []),
        # The broker, which every release with a runner runs beside it: found by its compose
        # labels on each start and teardown, and called on its fixed address (see BROKER_ADDRESS).
        f"      OAF_BROKER_CONTAINER_LABELS: {BROKER_LABELS}",
        f"      OAF_BROKER_CONTROL_URL: http://{BROKER_ADDRESS}:{BROKER_CONTROL_PORT}",
        *_box_urls(),
        # The installation maximums for one box. The defaults are the runner's own, because an empty
        # string is not "unset" for a number: the runner refuses to start on it.
        *BOX_CEILINGS,
        # Its maintenance login (oaf-api#406, oaf-runner#56): the sweeper's row pass and the tenancy
        # consumer, M10's A86-A88, which refuse every other session user.
        f"      OAF_MAINTENANCE_PASSWORD_FILE: {SECRETS}/{RUNNER_MAINTENANCE_LOGIN}.password",
        # The runner check's test box (setup step 6), the image `pull-runner-check` pulled.
        *([f"      OAF_RUNNER_CHECK_IMAGE: {runner_check}"] if runner_check else []),
        # The host ports the runner check probes to prove a box cannot reach this host: ports the
        # host DOES listen on, since a closed port refuses and a probe cannot tell that from no
        # route (oaf-runner `runner_check_host_ports`). The default is the UI port, which this
        # install always publishes; `[22]` assumed an SSH server and failed on hosts without one
        # (glue#724). A JSON list,
        # because the runner parses a list. `:-`, not `-`: an empty value takes the default too, so
        # the runner is never handed an empty string, which it would refuse at start.
        f"      OAF_RUNNER_CHECK_HOST_PORTS: {RUNNER_CHECK_HOST_PORTS}",
        # M9's `report_box_state` and `claim_is_current`; only on `internal`, so the name is safe.
        *([f"      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:{INTERNAL_PORT}"]
          if orchestrator else []),
        "    volumes:",
        *_secret_file("oaf_worker.password"),
        *_secret_file(f"{RUNNER_MAINTENANCE_LOGIN}.password"),
        *(_token_file("runner") if token else []),
        "      # The container engine, for one internal network per run with no host address",
        "      # (ADR 0019 point 3). This is the only service that gets the socket. It is not",
        "      # marked read-only: a read-only bind restricts no call a Docker client can make",
        "      # over it, so `read_only` here would state a limit that does not hold.",
        f"      - {DOCKER_SOCKET}:{DOCKER_SOCKET}",
        # Egress, ruled on OpenAgenticFramework#157 (2026-11-02): `proxy_fetch` exists to reach
        # tenant-supplied and builder-allowed addresses, so this service needs a route out, and
        # `internal: true` is exactly no route out. What restricts those reaches is the allowlist
        # the runner enforces in its own code -- `oaf_runner.egress`, with its own table, policy
        # and two operations -- never reachability at the network layer, which was never the
        # control and cannot be one for an address the tenant supplies. It still publishes **no**
        # port: egress and a published port are different properties, and only `api` and `ui` have
        # the second. The two refused options are on that issue with their reasons.
        # The block form, because the fixed address needs it: the only service written this way.
        "    networks:",
        "      internal:",
        f"        ipv4_address: {RUNNER_ADDRESS}",
        "      edge: {}",
        "    restart: unless-stopped",
    ]


# The all-zero fingerprint release.yaml carries until a maintainer creates the platform root
# (glue#77): a root no key has, so no platform package verifies under it.
NO_PLATFORM_ROOT = "sha256:" + "0" * 64
# What `first-boot` adds to its output while the release pins that placeholder
# (OpenAgenticFramework#518). The setup link is the one line of that output every installer reads,
# so the one thing a plain install lacks is said beside it rather than only in a document. Single
# quotes only and no `$`: it sits in a `sh -c` inside a JSON string, and the generated file carries
# no backslash. scripts/first_run.sh, whose per-run root replaces the placeholder, knows the line.
NO_PLATFORM_ROOT_NOTE = (
    "first-boot: this release pins no platform root yet (glue#77), so the platform packages "
    "oaf/builtin and oaf/assistant are not installed and the assistant cannot run (every assistant "
    "run ends platform.unavailable). See docs/operations/install.md, What a plain install lacks."
)


def _first_boot_command(platform_root: str | None) -> str:
    """The one-shot's command: the setup link, and the note while the root is the placeholder."""
    if platform_root != NO_PLATFORM_ROOT:
        return '    command: ["oaf-admin", "first-boot"]'
    # `|| exit`: the note is never printed in place of a failure, and the exit status is the
    # command's own (`$$` is compose's escape for one `$`).
    return ("    command: " + json.dumps(
        ["sh", "-c", f"oaf-admin first-boot || exit $$?; echo '{NO_PLATFORM_ROOT_NOTE}'"]))


def _service_first_boot(
    image: str, tokens: tuple[str, ...], platform_root: str | None = None
) -> list[str]:
    """`first-boot`: the one-shot that generates and registers every service token."""
    return [
        "  # One-shot: `oaf-admin first-boot` (M17 section 2b; phase 1 plan Task 26). It generates",
        "  # one service token per service, registers each hash in `oaf.service_identities`",
        "  # (ADR 0020 point 3) and prints the setup link once.",
        "  #",
        "  # **Two requirements on that command, not descriptions of it** -- it is not built yet",
        "  # (oaf-api#133), and the volumes mounted below are its input, so both are this file's",
        "  # to state. One: write a token for each token directory that is MOUNTED and skip the",
        "  # rest, because a release emits only the ones its services need and writing into a",
        "  # directory that is not there exits non-zero, which now stops `api` from starting at",
        "  # all. Two: never rewrite a token file that already holds one -- a regenerated token",
        "  # moves the hash while a running reader still holds the old value in memory, and a",
        "  # second `up` does not recreate a service whose configuration has not changed, so",
        "  # every internal call would answer 401 until somebody restarted it by hand. Which makes",
        "  # **the file the source of truth**: a run that wrote a token and then died before the",
        "  # registration leaves a file whose hash is nowhere, and `never rewrite` plus `do",
        "  # nothing when the install looks complete` would leave that token unverifiable for",
        "  # good. So register the hash of whatever the file holds whenever that hash is absent,",
        "  # and treat a missing FILE as the thing to repair -- absent, it is not a 401 but a",
        "  # service that cannot start at all.",
        "  #",
        "  # **The only writer of a service token**, and that is the whole reason this service is",
        "  # gated together with the mounts below. A token is usable only once its hash is",
        "  # registered, and this is the one process that can do both: `secrets-init` runs",
        "  # `network_mode: none` and can never reach Postgres. Splitting the two would leave two",
        "  # owners for one secret, and a drift between them reads at runtime as a 401 from",
        "  # `oaf.verify_service_token` rather than as the install-ordering fault it is.",
        "  #",
        "  # Its login is `oaf_firstboot` (oaf-api#133): two EXECUTEs and nothing else, one to",
        "  # register a service identity and one to mint the `first_run` setup link, the second",
        "  # only while setup is unfinished -- so once setup completes, this password can do",
        "  # nothing. Neither `oaf_app` (measured: it can do neither write) nor the owner login",
        "  # (it can replace any definer) keeps that property. It",
        "  # holds every token volume whole and writable -- it creates the files the readers mount",
        "  # by subpath -- and no token of its own, because it calls nobody.",
        "  first-boot:",
        f"    image: {image}",
        *_after_migrate(),
        _first_boot_command(platform_root),
        "    environment:",
        *_db_login(FIRSTBOOT_LOGIN),
        f"      OAF_UI_ORIGIN: {UI_ORIGIN}",
        "    volumes:",
        *_secret_file(f"{FIRSTBOOT_LOGIN}.password"),
        *[f"      - {_token_volume(name)}:{TOKENS}/{name}" for name in tokens],
        "    networks: [internal]",
        '    restart: "no"',
    ]


# Entry point -> the function that emits its service. The service NAME lives in that function, and
# is not always the entry point's: `internal` is emitted as `api-internal` and `firstboot` as
# `first-boot`. Every renderer takes the same two arguments -- the image and the services that
# hold a token -- so each one answers that question about itself and no caller can answer it
# wrongly on its behalf.
_ENTRY_POINT_SERVICE = {
    "firstboot": _service_first_boot,
    "auth": _service_auth,
    "internal": _service_internal,
    "worker": _service_worker,
    "sweeper": _service_sweeper,
    "files": _service_files_maintenance,
}

# Emitted BEFORE `api` rather than after it: the install's documented order (phase 1 plan Task 27)
# and the dependency agree -- the writer of the service tokens goes ahead of every service that
# reads one.
BEFORE_API = ("firstboot",)


def _service_networks(lines: list[str]) -> dict[str, list[str]]:
    """Each rendered service's networks, in order, from either form this generator emits.

    The flow line `networks: [a, b]`, and the block form `networks:` followed by one `      name:`
    line per network, which `runner` uses for its fixed address (RA3). Nothing else is read.
    """
    found: dict[str, list[str]] = {}
    current, in_block = None, False
    for line in lines:
        name = re.fullmatch(r"  ([a-z][a-z0-9-]*):", line)
        if name:
            current, in_block = name.group(1), False
            continue
        if current is None:
            continue
        if line == "    networks:":
            in_block = True
            found.setdefault(current, [])
            continue
        if in_block:
            child = re.fullmatch(r"      ([a-z0-9_-]+):(?: \{\})?", line)
            if child:
                found[current].append(child.group(1))
                continue
            if not line.startswith("        "):
                in_block = False
        flow = _networks_of(line)
        if flow:
            found[current] = flow
    return found


def _networks_of(line: str) -> list[str]:
    """The complete network names on a service's `networks: [a, b]` line, or none.

    Parsed rather than tested with `in`, which reads `edge-private` as `edge` and would count a
    service as reaching outward when it reaches a network of a similar name. The flow form is the
    only one this generator emits and `test_the_internal_network_comment_names_its_actual_residents`
    asserts that, so this parser's input is constrained rather than its reader being taught every
    YAML spelling. Raised by a review round against the substring form.
    """
    inside = re.fullmatch(r"    networks: \[([a-z0-9, _-]*)\]", line)
    return [] if inside is None else [name for name in inside.group(1).split(", ") if name]


def _internal_residents(lines: list[str]) -> str:
    """The services attached to `internal` in what has been rendered so far, in order.

    Read back out of the emitted text so the comment cannot disagree with the file it is in. A
    service is a resident when its own `networks:` list names `internal`; `secrets-init` runs
    `network_mode: none` and so is deliberately absent.
    """
    return ", ".join(s for s, nets in _service_networks(lines).items() if "internal" in nets)


def _outward_residents(lines: list[str]) -> str:
    """The services on `internal` **and** `edge` in what has been rendered so far, in order.

    Read back out of the emitted text for the same reason as `_internal_residents`: the comment
    this feeds has been wrong every time it was written by hand. These are the services for which
    `internal: true` says nothing useful on its own -- they reach outward through the other network
    -- which is why they are named rather than left inside a list that reads as "no route out".
    """
    return ", ".join(
        s for s, nets in _service_networks(lines).items() if {"internal", "edge"} <= set(nets)
    )


# Docker's own default for `json-file` has no size cap, so a service logging in a loop fills the
# host's disk (OpenAgenticFramework#172). At most 30 MiB per container, the same as the runner gives
# the containers it creates (oaf-runner `box_log_max_size`, `box_log_max_file`).
LOGGING = '    logging: {driver: json-file, options: {max-size: "10m", max-file: "3"}}'


def _with_log_limits(lines: list[str]) -> list[str]:
    """``lines`` with ``LOGGING`` under the image line of every service.

    Applied to the finished text and not by each renderer, so a service added later has it too.
    """
    start, end = lines.index("services:"), lines.index("networks:")
    out = lines[: start + 1]
    for line in lines[start + 1 : end]:
        out.append(line)
        if line.startswith("    image: "):
            out.append(LOGGING)
    return out + lines[end:]


def render(manifest: dict) -> str:
    p = manifest["pieces"]
    img = {name: piece["image"] for name, piece in p.items() if name not in LIBRARY_PIECES}
    # The install's added coding tools (`load(coding_tools=...)`), engine pieces like the rest.
    added = tuple(manifest.get("coding_tools", ()))
    img.update({tool["piece"]: tool["image"] for tool in added})
    running = entry_points(manifest)
    # The services that hold a service token, which is also where a release running a reader
    # without the writer is refused.
    tokens_for = token_services(manifest)
    # `api-internal` takes the release's platform root as well; the other entry points do not.
    entry_service = {
        **_ENTRY_POINT_SERVICE,
        "internal": lambda image, tokens: _service_internal(
            image, tokens, manifest.get("platform_root_fingerprint")
        ),
        # And `first-boot`, which says beside the setup link when that root is the placeholder.
        "firstboot": lambda image, tokens: _service_first_boot(
            image, tokens, manifest.get("platform_root_fingerprint")
        ),
    }
    # The services this release emits, and of those, the ones that hold a service token. The
    # tokens are gated on the WRITER rather than on each reader: `first-boot` generates and
    # registers every one of them, so a release whose image cannot run it must declare none --
    # otherwise a reader mounts a subpath that does not exist, or reads a setting pointing at a
    # file nothing wrote, and neither is an install that comes up.
    # A forward is written only when the service it names exists, so the api is never pointed at
    # a service this release does not run.
    forwards: list[str] = []
    if "auth" in running:
        forwards.append(f"      OAF_AUTH_URL: http://auth:{AUTH_PORT}")
    if "runner" in p:
        # By the runner's fixed address, not its name. It is on `internal` and `edge`, and binds
        # every listener to its `internal` address only (ruling RA3); `api` shares both networks, so
        # the name can resolve to the runner's `edge` address, where nothing listens, and every
        # forward then fails as 503 `platform.unavailable`. The first-run E2E hit it at setup step 4.
        forwards.append(f"      OAF_RUNNER_URL: http://{RUNNER_ADDRESS}:{RUNNER_PORT}")
        forwards.append(f"      OAF_RUNNER_INTERNAL_URL: http://{RUNNER_ADDRESS}:{INTERNAL_PORT}")
    if "orchestrator" in p:
        # `/v1/runs` and everything under it (M09 section 3, ruling R11). oaf-api's own default is
        # this same address; written out so a renamed service is a visible difference.
        forwards.append(f"      OAF_ORCHESTRATOR_URL: http://orchestrator:{ORCHESTRATOR_PORT}")
        # M09.get_run on the orchestrator's internal listener, for M18's file visibility (oaf-api
        # v0.8.3+, fix I17). The same default as oaf-api's, written out for the same reason.
        forwards.append(f"      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:{INTERNAL_PORT}")
    if "triggers" in p:
        # `/v1/triggers` and `/v1/hooks/...` (M11 section 3, P2-G5). oaf-api's own default is this
        # same address; written out so a renamed service is a visible difference.
        forwards.append(f"      OAF_TRIGGERS_URL: http://triggers:{TRIGGERS_PORT}")
    # The engine pins, and the descriptor that names them. Read by `load` from the release's
    # `engines.json`; a manifest that reached here without it is refused rather than emitted with
    # no descriptor, which would leave publishing answering `engine.not_found`.
    engine_pieces = tuple(name for name in ENGINE_PIECES if name in p)
    engine_pieces += tuple(tool["piece"] for tool in added)
    if engine_pieces and "engines" not in manifest:
        raise ManifestError(
            f"{', '.join(engine_pieces)} pinned but no {ENGINES_FILE} was read; load the release "
            "with `load`, which reads the descriptor beside it"
        )
    # An engine piece with no `runner` cannot be emitted correctly, so it is refused here rather
    # than generated. Two reasons, and the second is the one that makes this a guard and not a
    # preference. Nothing else would ever start that box image: the runner is the only service that
    # creates a box. And its `pull-*` one-shot would have no service able to depend on it, which is
    # exactly the defect this guard's sibling above fixes -- `up --wait` could not return 0 on the
    # resulting install. `runner` is not in REQUIRED_PIECES, so this combination is reachable from a
    # hand-written release and produces a file whose own topology check refuses it.
    if engine_pieces and "runner" not in p:
        raise ManifestError(
            f"{', '.join(engine_pieces)} pinned but no runner; the runner is what starts a box and "
            f"what waits on the pull, so pin `runner` or drop {', '.join(engine_pieces)}"
        )
    # The descriptor's digest, empty when there is none (see DESCRIPTOR_LABEL).
    descriptor = descriptor_digest(manifest["engines"]) if engine_pieces else ""
    box_pieces = tuple(name for name in BOX_IMAGE_PIECES if name in p)
    # A box image nothing starts is refused for the same reason an engine without a runner is, and
    # the diagnostic image has a second starter: only the orchestrator ever asks for a diagnostic
    # box, so without it the image would be pulled and allowed for nothing.
    if box_pieces and "runner" not in p:
        raise ManifestError(
            f"{', '.join(box_pieces)} pinned but no runner; the runner is what starts a box and "
            f"what waits on the pull, so pin `runner` or drop {', '.join(box_pieces)}"
        )
    if DIAGNOSTIC_PIECE in p and "orchestrator" not in p:
        raise ManifestError(
            f"{DIAGNOSTIC_PIECE} pinned but no orchestrator; only the orchestrator starts a "
            f"diagnostic run, so pin `orchestrator` or drop {DIAGNOSTIC_PIECE}"
        )
    if INGESTION_PIECE in p and "orchestrator" not in p:
        raise ManifestError(
            f"{INGESTION_PIECE} pinned but no orchestrator; only the orchestrator starts a "
            f"knowledge ingestion run, so pin `orchestrator` or drop {INGESTION_PIECE}"
        )
    if WORKFLOW_PIECE in p and "orchestrator" not in p:
        raise ManifestError(
            f"{WORKFLOW_PIECE} pinned but no orchestrator; only the orchestrator starts a "
            f"workflow box, so pin `orchestrator` or drop {WORKFLOW_PIECE}"
        )
    diagnostic = img.get(DIAGNOSTIC_PIECE)
    ingestion = img.get(INGESTION_PIECE)
    workflow = img.get(WORKFLOW_PIECE)
    runner_check = img.get(RUNNER_CHECK_PIECE)
    # The runner's allowlist: the engine images, the diagnostic, ingestion and workflow images,
    # never the runner check's (that one is started by the runner itself, with a fixed command, and
    # no spec may name it).
    box_images = (tuple(img[name] for name in engine_pieces) + ((diagnostic,) if diagnostic else ())
                  + ((ingestion,) if ingestion else ()) + ((workflow,) if workflow else ()))
    out: list[str] = []
    add = out.extend
    add([
        "# GENERATED from release.yaml by scripts/gen_compose.py. Do not edit: change release.yaml or",
        "# the generator and regenerate. CI fails on any difference (compose-drift).",
        f"# Release: {manifest['release']}",
        "#",
        "# One-file setup: docker compose up (Docker Engine 26+ and Compose 2.26+: volume subpaths).",
        "# Every setting has a working default; override from the shell environment. There is no",
        "# built-in password: the first `up` generates the Postgres superuser password and one",
        "# password file per database login, and each service reads only its own.",
        *(["#",
           "# This release runs `first-boot`, which also generates one service token per service",
           "# and registers its hash. Each token has a volume of its own and each service mounts",
           "# only its own, read-only."] if tokens_for else []),
        "name: oaf",
        "",
        "services:",
        "  # One-shot: generates the Postgres superuser password (kept on later runs) and prepares",
        "  # the login password volume for the api image's user.",
        "  secrets-init:",
        f"    image: {img['postgres']}",
        f'    user: "{ROOT_USER}"',
        "    network_mode: none",
        f'    entrypoint: ["sh", "-c", {_q(_secrets_init(tokens_for))}]',
        "    volumes:",
        f"      - pg-admin:{PG_ADMIN}",
        f"      - oaf-secrets:{SECRETS}",
        f"      - {FILES_VOLUME}:{FILES_DIR}",
        # Each token volume, so the `chown` above has something to act on: a fresh named volume is
        # root-owned, and `first-boot` runs as the api image's user, so without this it could not
        # create the file. The same preparation this one-shot already does for the login volume.
        *[f"      - {_token_volume(name)}:{TOKENS}/{name}" for name in tokens_for],
        '    restart: "no"',
        "",
        "  postgres:",
        f"    image: {img['postgres']}",
        # A client cut off by a partition never closes its connections, and an idle backend sends
        # nothing, so without keepalives the server holds each one for the kernel's two hours: a few
        # partitions of the orchestrator filled max_connections for good (OpenAgenticFramework#516).
        # Probes from 60 s idle, every 10 s, 3 unanswered: an idle dead client is let go within 90 s.
        '    command: ["postgres", "-c", "tcp_keepalives_idle=60", "-c", "tcp_keepalives_interval=10",'
        ' "-c", "tcp_keepalives_count=3"]',
        "    depends_on:",
        "      secrets-init:",
        "        condition: service_completed_successfully",
        "    environment:",
        f"      POSTGRES_PASSWORD_FILE: {PG_ADMIN}/postgres.password",
        "    volumes:",
        "      - pgdata:/var/lib/postgresql/data",
        "      - type: volume",
        "        source: pg-admin",
        f"        target: {PG_ADMIN}/postgres.password",
        "        read_only: true",
        "        volume:",
        "          subpath: postgres.password",
        "    networks: [internal]",
        "    # Over TCP: on a fresh volume the image's first, socket-only server would pass a socket check.",
        "    healthcheck:",
        '      test: ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U postgres -d postgres"]',
        "      interval: 3s",
        "      timeout: 3s",
        "      retries: 20",
        "    restart: unless-stopped",
        "",
        "  # One-shot: oaf-migrate bootstrap creates the roles and the database and writes one",
        "  # password file per login (0400, directory 0700). A later `up` finds the install complete",
        "  # and changes nothing. It prints the oaf_maint password once, on the first run only.",
        "  bootstrap:",
        f"    image: {img['api']}",
        "    depends_on:",
        "      postgres:",
        "        condition: service_healthy",
        f'    entrypoint: ["sh", "-c", {_q(_BOOTSTRAP)}]',
        "    volumes:",
        "      - type: volume",
        "        source: pg-admin",
        f"        target: {PG_ADMIN}/bootstrap-admin.password",
        "        read_only: true",
        "        volume:",
        "          subpath: bootstrap-admin.password",
        f"      - oaf-secrets:{SECRETS}",
        "    networks: [internal]",
        '    restart: "no"',
        "",
        "  # One-shot: the oaf schema's migrations, as the owner login (the only service that",
        "  # holds its password file), then `oaf-platform-install`: the signed platform packages",
        "  # the image carries, verified against the release's platform root and stored as M18",
        "  # installation objects on the files volume. With the all-zeros root it installs nothing.",
        "  # With an engine descriptor, then `oaf-release-record` (this release's generation) and",
        "  # `oaf-frozen-generation-backfill` (that generation on versions published before it).",
        "  migrate-api:",
        f"    image: {img['api']}",
        "    depends_on:",
        "      bootstrap:",
        "        condition: service_completed_successfully",
        f'    entrypoint: ["sh", "-c", {_q(migrate_api_script(bool(descriptor)))}]',
        *_migrate_api_env(manifest.get("platform_root_fingerprint"), bool(descriptor)),
        "    volumes:",
        *_secret_file("oaf_owner.password"),
        f"      - {FILES_VOLUME}:{FILES_DIR}",
        *(_descriptor_config(descriptor) if descriptor else []),
        "    networks: [internal]",
        '    restart: "no"',
    ])
    # Immediately after the api's chain, because that is what it waits on, and before the `runner`
    # service that waits on it. Same gate as `runner`: no pinned runner, no module to migrate.
    if "runner" in p:
        add(["", *_service_migrate_runner(img["runner"])])
    if "orchestrator" in p:
        add(["", *_service_migrate_orchestrator(img["orchestrator"], "runner" in p)])
    if "triggers" in p:
        after = tuple(f"migrate-{name}" for name in ("runner", "orchestrator") if name in p)
        add(["", *_service_migrate_triggers(img["triggers"], after)])
    # Before `api`, and before every other reader: see `BEFORE_API`.
    for name in running:
        if name in BEFORE_API:
            add(["", *entry_service[name](img["api"], tokens_for)])
    add([
        "",
        "  api:",
        f"    image: {img['api']}",
        # Root on purpose, and dropped immediately: the image is `USER oaf`, and its entry point
        # prepares the master-key directory and then becomes uid 10001 before it execs uvicorn
        # (oaf-api#230). A fresh named volume is root-owned, so without this the first start
        # refuses -- and `prepare_key_directory`'s own refusal names this setting as the remedy.
        # The ruling on oaf-api#227 put it here rather than in the image so that `bootstrap` and
        # `migrate-api`, which set no `user:`, do not silently become root as well.
        f'    user: "{ROOT_USER}"',
        *_after_migrate("api" in tokens_for),
        "    environment:",
        *_db_login("oaf_app"),
        *(_token_env() if "api" in tokens_for else []),
        *forwards,
        # The first two are needed or the vault is not built at all: `build_master_keys` returns
        # `VaultNotConfigured` when either is missing, and every operator vault route then answers
        # `vault.unavailable`. The third is `oaf_notify`'s, without which sealing a TOTP seed fails.
        *_vault_env(),
        # The admission cache's login: without it the cache waits out its 5-second expiry.
        *_admission_env(),
        *_platform_root_env(manifest.get("platform_root_fingerprint")),
        "      # A JSON array: the API parses this setting as a list.",
        f"      OAF_ALLOWED_ORIGINS: {ALLOWED_ORIGINS}",
        f"      OAF_API_PUBLIC_ORIGIN: {API_PUBLIC_ORIGIN}",
        # A comma-separated CIDR list of the proxies whose forwarded client address is believed.
        # Empty is the setting's own default (trust none); the process refuses an entry it cannot parse.
        "      OAF_TRUSTED_PROXIES: ${OAF_TRUSTED_PROXIES:-}",
        # M6 checks an agent's engine and settings at publish against the descriptor (S0-7);
        # without it publishing answers `engine.not_found`.
        *(_descriptor_env() if descriptor else []),
        # Platform health's Versions: the pins the api lists beside its own report (M17, amended
        # 2026-12-10). Without it the screen says the server was not told its release.
        *_release_pieces_env(manifest),
        # M18's local-disk object store (ADR 0006 rule 11): the `oaf-files` volume, see FILES_DIR.
        f"      OAF_FILES_DIR: {FILES_DIR}",
        "    volumes:",
        *_secret_file("oaf_app.password"),
        *_secret_file(VAULT_SERVICE_PASSWORD),
        *_secret_file(NOTIFY_PASSWORD),
        *_secret_file(ADMISSION_PASSWORD),
        f"      - {MASTER_KEY_VOLUME}:{MASTER_KEYS}",
        f"      - {FILES_VOLUME}:{FILES_DIR}",
        *(_token_file("api") if "api" in tokens_for else []),
        *(_descriptor_config(descriptor) if descriptor else []),
        "    ports:",
        _publish("OAF_API_BIND_ADDR", "OAF_API_PORT", 8000, 8000),
        "    networks: [internal, edge]",
        "    healthcheck:",
        """      test: ["CMD", "python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz', timeout=3).status == 200 else 1)"]""",
        "      interval: 3s",
        "      timeout: 5s",
        "      retries: 20",
        "    restart: unless-stopped",
    ])
    for name in running:
        if name not in BEFORE_API:
            add(["", *entry_service[name](img["api"], tokens_for)])
    if "runner" in p:
        add(["", *_service_runner(img["runner"], tokens_for, box_images,
                                  "orchestrator" in p, engine_pieces, box_pieces, runner_check)])
        add(["", *_service_broker(img["runner"], tokens_for)])
    if "orchestrator" in p:
        add(["", *_service_orchestrator(img["orchestrator"], tokens_for, descriptor, diagnostic,
                                        ingestion, workflow)])
        add(["", *_service_orchestrator_worker(img["orchestrator"], tokens_for, descriptor,
                                               diagnostic, ingestion, workflow)])
        add(["", *_service_orchestrator_consumers(img["orchestrator"])])
    if "triggers" in p:
        add(["", *_service_triggers(img["triggers"], tokens_for)])
        add(["", *_service_triggers_smtp(img["triggers"], tokens_for)])
    for name in engine_pieces:
        add(["", *_service_pull_engine(name, img[name])])
    for name in box_pieces:
        add(["", *_service_pull_box_image(name, img[name])])
    add([
        "",
        "  ui:",
        f"    image: {img['ui']}",
        "    depends_on:",
        "      api:",
        "        condition: service_healthy",
        "    environment:",
        "      OAF_API_BASE_URL: ${OAF_API_BASE_URL:-http://localhost:${OAF_API_PORT:-8000}}",
        "    ports:",
        _publish("OAF_UI_BIND_ADDR", "OAF_UI_PORT", 8080, 80),
        "    networks: [edge]",
        "    restart: unless-stopped",
        "",
    ])
    # The optional front door, and the gate is load-bearing: a release that does not pin `caddy`
    # emits no proxy at all, so the minimal manifest still publishes exactly `api` and `ui`.
    if "caddy" in p:
        add([*_service_caddy(img["caddy"]), ""])
    # Split from the block above so the residents are read from EVERY rendered service, `ui`
    # included. While these were one list literal, `ui` was not yet in `out` when the comment was
    # built, so the comment came out right even if the test that picks residents were wrong --
    # correct by evaluation order rather than by the check, which a mutation sweep then cannot see.
    add([
        "networks:",
        # Derived from what was actually attached above, not described by hand: this comment has
        # been wrong three times. Once it named residents the network had gained; once it claimed
        # "everything but `ui`" while `secrets-init` runs with `network_mode: none`; and until
        # OpenAgenticFramework#157 it said "No route out and no published port" of a list whose
        # members include `api` -- which has a route out through `edge` and publishes 8000. The
        # derivation was right and the sentence was about the wrong subject: `internal: true` is a
        # property of the NETWORK, and what a service reaches is its own `networks:` line. So the
        # claim is now about the network, and the services that reach outward are named from the
        # text as well rather than left for a reader to work out.
        "  # `internal: true`: no route out through this network. A service here reaches outward",
        "  # only by being on `edge` too. Here: " + _internal_residents(out) + ".",
        "  # On both, and so reaching outward: " + _outward_residents(out) + ".",
        "  # Fixed subnets, rulings RA2 and RA3: see INTERNAL_SUBNET in the generator for the override.",
        "  internal:",
        "    internal: true",
        "    enable_ipv6: false",
        "    ipam:",
        "      config:",
        f"        - subnet: {INTERNAL_SUBNET}",
        "          # Dynamic addresses only here, never the runner's or the broker's: INTERNAL_IP_RANGE.",
        f"          ip_range: {INTERNAL_IP_RANGE}",
        "  edge:",
        "    enable_ipv6: false",
        "    ipam:",
        "      config:",
        f"        - subnet: {EDGE_SUBNET}",
        "",
        "volumes:",
        "  pgdata:",
        "  pg-admin:",
        "  oaf-secrets:",
        # Its own volume, deliberately: see MASTER_KEYS. Nested inside pgdata or oaf-secrets it
        # would still mount, and the sealed backup would then sit where the database dump reaches.
        f"  {MASTER_KEY_VOLUME}:",
        # M18's objects, their own volume as well: neither the database's nor the master keys'.
        f"  {FILES_VOLUME}:",
        # The broker's journal, only where the broker is emitted (with the runner).
        *([f"  {BROKER_JOURNAL_VOLUME}:"] if "runner" in p else []),
        # The front door's certificate store, only where the proxy is emitted.
        *([f"  {CADDY_DATA_VOLUME}:"] if "caddy" in p else []),
        # One volume per service token, and only for the services this release emits: a token
        # volume for a service that is not here is a secret nothing reads.
        *[f"  {_token_volume(name)}:" for name in tokens_for],
    ])
    if descriptor:
        add([
            "",
            # The release's engine descriptor, verbatim but for each image reference (see
            # `read_descriptor`). One line, single-quoted: the file's canonical form admits no block
            # scalar and no backslash, and JSON needs neither.
            "configs:",
            f"  {DESCRIPTOR_CONFIG}:",
            f"    content: '{_descriptor_json(manifest['engines'])}'",
        ])
    return "\n".join(_with_log_limits(out)) + "\n"


def images(manifest: dict) -> list[str]:
    return [manifest["pieces"][name]["image"] for name in KNOWN_PIECES if name in manifest["pieces"]]


def main(argv: list[str]) -> int:
    args = list(argv)
    want_images = "--images" in args
    if want_images:
        args.remove("--images")
    coding_tools = None
    if "--coding-tools" in args:
        at = args.index("--coding-tools")
        if at + 1 >= len(args):
            args = []
        else:
            coding_tools = args[at + 1]
            del args[at : at + 2]
    if len(args) != 1:
        print("usage: gen_compose.py [--images] [--coding-tools FILE] release.yaml", file=sys.stderr)
        return 2
    try:
        manifest = load(args[0], coding_tools)
    except (ManifestError, OSError) as exc:
        print(f"gen_compose: {args[0]}: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write("\n".join(images(manifest)) + "\n" if want_images else render(manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
