# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Propose a platform release: move release.yaml's pieces to builds that exist, by digest.
ADR 0021 point 4. Usage, from the repository root:

    python3 -I scripts/propose_release.py [--allow-downgrade] release.yaml [piece=WHAT ...]
    python3 -I scripts/propose_release.py --check OLD NEW     # only versions and digests changed
    python3 -I scripts/propose_release.py --next-release      # YYYY.M.N from today and `git tag`
    python3 -I scripts/propose_release.py --set-release YYYY.M.N release.yaml  # the release: line
    python3 -I scripts/propose_release.py --release-not-behind release.yaml    # against the tags HEAD contains

WHAT is one of:

    X.Y.Z               the release tagged vX.Y.Z (or X.Y.Z) in ghcr
    <commit>            the build of that commit on main, 7 to 40 hex
    X.Y.Z+<commit>      the same build, with X.Y.Z stated rather than read from the image

With no `piece=WHAT`, every organization image piece moves to its highest `vX.Y.Z` image tag in
ghcr; with some, only those pieces move. A version whose X.Y.Z is lower than the one pinned is
refused unless `--allow-downgrade` comes first. A tag is only how a build is found: what is
written is the digest the registry answers for it, `ghcr.io/openagenticframework/<repo>@sha256:
<64 hex>`, never the tag.

**By commit** (OpenAgenticFramework#830). Each piece's image workflow tags a build of a commit on
main in its own way (`COMMIT_TAG`: `sha-<commit>`, the bare commit, or `ingestion-<commit>`); the
named commit, if short, must match exactly one such tag. The image's
`org.opencontainers.image.revision` label must be that same commit, and it is what `commit` gets:
an image without the label, or with another commit in it, is refused. The provenance comes from the
artifact, never from the argument.

**What `version` is.** A piece that pins `commit` carries `X.Y.Z+<first 7 hex of the commit>`, so
the two fields name the same build. X.Y.Z is, in order: the release tag's version when moved by
tag; the X.Y.Z named in `X.Y.Z+<commit>`; otherwise the version of the piece's own distribution as
installed in the image (`OWN_DISTRIBUTION`), which is its repository's pyproject.toml at the commit
built. The image's `org.opencontainers.image.version` label is not used: on a main build
docker/metadata-action sets it to the branch name (`main`, measured on oaf-api), not a version.
The repository's files are not read either: the propose-release job's token reads ghcr and this
repository only. So a stated X.Y.Z is the person's statement (the convention in release.yaml's
header: the highest release tag the commit descends from), shown as `named` in the output for the
reviewer; nothing here can check it against the piece's history. oaf-ui's image carries no package
version, so ui is named `ui=X.Y.Z+<commit>`.

**The library piece `box`** has no image and moves only by commit: `box=<commit>` or
`box=X.Y.Z+<commit>`, after the image pieces, because it is read from the engines-minimal image the
proposal pins (moved in the same run, or as pinned). That image's installed oaf-box gives the commit
(its `direct_url.json`, the file the smoke gate reads) and, when not named, the X.Y.Z; a named
commit the image does not install is refused. The box's `kernel` is oaf-box's own lock, read from
the box-diagnostic build of the same commit, whose revision label must agree; without that build
the box cannot be moved.

**Kernel.** A piece built against the kernel gets the `oaf-kernel` version installed in the image,
read from the package's METADATA file copied out of a created, never started, container: the
image's code is not run. When the kernel was installed from a git commit (its `direct_url.json`
names one, as `uv` writes for a `rev` pin), the value is `<version>+<commit>`
(OpenAgenticFramework#201); the CI `dependents` job then checks the version part is the highest
kernel tag that commit descends from, and a person corrects it when it is not. An installed kernel
with no recorded git commit fails the proposal: without provenance there is no value to write, and a
person pins that piece by hand from the image's build. The pieces in `NEVER_MOVED` -- `postgres`,
`runner-check` and `caddy` -- are refused by name, in every direction: a no-argument run skips them,
naming one is an error, and `--check` rejects a proposal that changed one. A person changes any of
them in its own reviewed pull request.

Nothing else in the file may change, and `--check` proves it line by line: same line count, and
every differing line is the value of `version`, `commit`, `image` or `kernel` inside a piece this
script may move, with any trailing comment intact, and each new value has the shape the resolver
writes: `X.Y.Z` or `X.Y.Z+<7 to 40 hex>` versions, a 40-hex commit, and an image in the same
organization repository as before, by sha256 digest. A changed piece that pins a commit must carry
its start in its version. Anything it cannot read or resolve is a failure, never a guess. Registry
credentials come from GHCR_USER and GHCR_TOKEN (the job's own GITHUB_TOKEN with `packages: read`);
they are sent only to ghcr.io and never printed.

Platform release numbers are `YYYY.M.N`: the calendar year and month (no leading zero), then a
counter from 1 within that month. The tag is `v` plus the number, which is what the release gate
reads as the previous release (`git tag -l 'v*'`).

The manifest's own top-level `release:` names that number. The proposal sets it with
`--set-release` to the release being proposed, which `--check` allows as the one line outside a
piece that may change; `--release-not-behind` fails when it names an older release than the highest
`vYYYY.M.N` tag HEAD contains (it read 2026.12.3 at tag v2026.12.7, so Platform health would
have named the wrong release).
"""

import base64
import datetime
import http.client
import json
import os
import re
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

# -I leaves the script's own directory off sys.path; the manifest parser lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import LIBRARY_PIECES, ManifestError, parse_manifest  # noqa: E402

REGISTRY = "ghcr.io"
#: Pieces this script never moves, whatever registry they are in.
#:
#: Keyed by NAME, not by registry, and that is the whole point. Eligibility used to be
#: `org_repo(image)` alone, which was the same question as "is this ours to bump" only while every
#: piece of ours was on ghcr and every piece that must not move was not. #191 broke that: it moved
#: `postgres` to ghcr.io/openagenticframework/oaf-postgres, which silently made the DATABASE pin
#: movable by a no-argument run. It is a no-op today only because that package carries no `vX.Y.Z`
#: tag for the resolver to find -- so the guard was luck, and it would have ended the first time
#: anybody tagged that repository.
#:
#: `runner-check` and `caddy` are public third-party images. `postgres` is ours and publishes by
#: commit sha with no version series, so there is nothing to resolve even when it is reachable.
NEVER_MOVED = frozenset({"postgres", "runner-check", "caddy"})
ORG = "openagenticframework"
ORG_IMAGE = re.compile(
    rf"{re.escape(REGISTRY)}/{ORG}/(?P<repo>[a-z0-9][a-z0-9._-]*)(:[^@]+)?@sha256:[0-9a-f]{{64}}"
)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
RELEASE_TAG = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
VERSION = re.compile(r"\d+\.\d+\.\d+")
# A piece that pins `commit` carries the short commit in its version: `X.Y.Z+<7 hex>` as written,
# 7 to 40 hex accepted when named. The short part is what ties `version` to `commit`.
SHORT = 7
PINNED_VERSION = re.compile(r"(?P<xyz>\d+\.\d+\.\d+)(\+(?P<short>[0-9a-f]{7,40}))?")
# What a proposal writes for `kernel:`: only the rev form, `X.Y.Z+<commit>`. A bare version would
# claim a build at the tag with no provenance behind it (see `resolve`).
KERNEL_PIN = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\+[0-9a-f]{40}")
COMMIT = re.compile(r"[0-9a-f]{40}")
PIECE = re.compile(r"[a-z][a-z0-9-]*")
# How each piece's image workflow tags a build of a commit on main, `{}` the 40-hex commit.
# Read from each repository's workflow on 2026-12-06: docker/metadata-action's `type=sha,
# format=long` (oaf-api, oaf-ui, oaf-runner, oaf-orchestrator, oaf-triggers); the bare commit
# (oaf-engines images.yml, oaf-box image.yml's diagnostic job); `ingestion-<commit>` for the
# ingestion target oaf-engines pushes into the engines-minimal package. Written out per piece: a
# piece not listed has no main build to move to by commit (box-workflow is built only by oaf-box's
# release workflow), and a default would invent one.
COMMIT_TAG = {
    "api": "sha-{}",
    "ui": "sha-{}",
    "runner": "sha-{}",
    "orchestrator": "sha-{}",
    "triggers": "sha-{}",
    "engines-minimal": "{}",
    "engines-opencode": "{}",
    "box-diagnostic": "{}",
    "box-ingestion": "ingestion-{}",
}
# The Python distribution each piece's image installs from its own repository, whose version is
# that repository's pyproject.toml at the commit built: the X.Y.Z of a piece named by bare commit.
# oaf-ui's image is nginx serving a static bundle and carries no package version, so it is named
# `ui=X.Y.Z+<commit>` instead.
OWN_DISTRIBUTION = {
    "api": "oaf-api",
    "runner": "oaf-runner",
    "orchestrator": "oaf-orchestrator",
    "triggers": "oaf-triggers",
    "engines-minimal": "oaf-engines",
    "engines-opencode": "oaf-engines",
    "box-ingestion": "oaf-engines",
    "box-diagnostic": "oaf-box",
}
# The library piece `box` (gen_compose.LIBRARY_PIECES): no image of its own. Its commit and version
# are what the engines-minimal image installs (the same `direct_url.json` the smoke gate reads), and
# its kernel is the one oaf-box's own lock pins, read from the box-diagnostic build of that commit,
# which installs oaf-box's uv.lock and nothing over it.
BOX_PIECE = "box"
BOX_INSTALLED_BY = "engines-minimal"
BOX_KERNEL_FROM = "box-diagnostic"
REVISION_LABEL = "org.opencontainers.image.revision"
# The fields a proposal may write; everything else in release.yaml is a person's.
PIN_FIELDS = ("version", "commit", "image", "kernel")
PLATFORM_TAG = re.compile(r"v(\d{4})\.([1-9]|1[0-2])\.([1-9]\d*)")


class ProposeError(Exception):
    """The proposal cannot be made as asked; the message says which piece and why."""


@dataclass(frozen=True)
class Pin:
    version: str
    digest: str | None  # None only for a library piece, which names no image
    commit: str | None  # written only where the piece already pins a commit
    kernel: str | None  # None: the piece is `kernel: none` and stays so
    source: str = ""    # where X.Y.Z came from, for the proposal's output; never written


def org_repo(image: str) -> str | None:
    m = ORG_IMAGE.fullmatch(image)
    return m.group("repo") if m else None


def _version_key(tag: str) -> tuple[int, int, int] | None:
    m = RELEASE_TAG.fullmatch(tag)
    return tuple(int(x) for x in m.groups()) if m else None


def _pinned_key(version: str) -> tuple[int, int, int] | None:
    """The X.Y.Z of a pinned `X.Y.Z` or `X.Y.Z+<short>`, as a key; None for anything else."""
    m = PINNED_VERSION.fullmatch(version)
    return _version_key(m.group("xyz")) if m else None


def commit_version(xyz: str, commit: str) -> str:
    """The version a piece that pins ``commit`` carries: `X.Y.Z+<first 7 hex of the commit>`."""
    return f"{xyz}+{commit[:SHORT]}"


def latest_version(tags: list[str]) -> str | None:
    """The highest `vX.Y.Z` (or `X.Y.Z`) among ``tags``, without the `v`; pre-releases ignored."""
    keyed = [(k, tag) for tag in tags if (k := _version_key(tag))]
    return ".".join(map(str, max(keyed)[0])) if keyed else None


def next_release(today: datetime.date, tags: list[str]) -> str:
    """`YYYY.M.N`: this month's next counter after the platform tags that already exist."""
    used = [
        int(m.group(3))
        for t in tags
        if (m := PLATFORM_TAG.fullmatch(t))
        and (int(m.group(1)), int(m.group(2))) == (today.year, today.month)
    ]
    return f"{today.year}.{today.month}.{max(used, default=0) + 1}"


_RELEASE_LINE = re.compile(r"release: (?P<value>\S+)(?P<rest>(\s+#.*)?)")


def set_release(text: str, number: str) -> str:
    """``text`` with its top-level ``release:`` value replaced by ``number``, and nothing else."""
    if not PLATFORM_TAG.fullmatch(f"v{number}"):
        raise ProposeError(f"release {number!r} is not YYYY.M.N")
    lines = text.split("\n")
    hits = [i for i, line in enumerate(lines) if _RELEASE_LINE.fullmatch(line)]
    if len(hits) != 1:
        raise ProposeError(f"expected one top-level release: line, found {len(hits)}")
    m = _RELEASE_LINE.fullmatch(lines[hits[0]])
    lines[hits[0]] = f"release: {number}{m.group('rest')}"
    return "\n".join(lines)


def highest_platform_tag(tags: list[str]) -> str | None:
    """The numerically highest `vYYYY.M.N` among ``tags``, or None."""
    keyed = [(tuple(map(int, m.groups())), t) for t in tags if (m := PLATFORM_TAG.fullmatch(t))]
    return max(keyed)[1] if keyed else None


def release_behind(release: str, reachable_tag: str) -> str | None:
    """Why ``release`` is behind ``reachable_tag`` (the highest `v*` tag the checkout descends
    from), or None when it is that release or a later one."""
    have, tag = PLATFORM_TAG.fullmatch(f"v{release}"), PLATFORM_TAG.fullmatch(reachable_tag)
    if not have:
        return f"release.yaml's release: {release!r} is not YYYY.M.N"
    if not tag:
        return f"{reachable_tag!r} is not a platform tag vYYYY.M.N"
    if tuple(map(int, have.groups())) < tuple(map(int, tag.groups())):
        return (f"release.yaml's release: is {release}, behind {reachable_tag}, which this checkout "
                f"descends from; set it to the release being cut (propose_release.py --set-release)")
    return None


# `piece=<commit>` and `piece=X.Y.Z+<commit>`: 7 to 40 lowercase hex. A short commit is resolved
# against the registry's tags for that piece, and must match exactly one.
BY_COMMIT = re.compile(r"(?:(?P<xyz>\d+\.\d+\.\d+)\+)?(?P<commit>[0-9a-f]{7,40})")


def parse_named(args: list[str]) -> dict[str, str]:
    """``piece=X.Y.Z`` (a release tag), ``piece=<commit>`` or ``piece=X.Y.Z+<commit>`` (a build of
    that commit on main), by piece. A `v` before X.Y.Z is dropped."""
    named: dict[str, str] = {}
    for arg in args:
        # A `v` only before an X.Y.Z: `v<hex>` is neither a tag nor a commit.
        m = re.fullmatch(rf"({PIECE.pattern})=(?:v?({VERSION.pattern}(?:\+[0-9a-f]{{7,40}})?)|([0-9a-f]{{7,40}}))", arg)
        if not m:
            raise ProposeError(f"{arg!r} is not piece=X.Y.Z, piece=<commit> or piece=X.Y.Z+<commit>")
        if m.group(1) in named:
            raise ProposeError(f"piece {m.group(1)} named twice")
        named[m.group(1)] = m.group(2) or m.group(3)
    return named


def _by_commit(want: str) -> tuple[str | None, str] | None:
    """``(X.Y.Z or None, commit prefix)`` when ``want`` names a commit, else None."""
    m = BY_COMMIT.fullmatch(want)
    return (m.group("xyz"), m.group("commit")) if m else None


def _commit_tag(name: str, repo: str, tags: list[str], prefix: str) -> tuple[str, str]:
    """``(tag, full commit)`` of the one build of a commit starting ``prefix`` among ``tags``."""
    form = COMMIT_TAG.get(name)
    if form is None:
        raise ProposeError(
            f"piece {name} has no build of a main commit to move to (it is built only by a "
            "release); name a released version, piece=X.Y.Z"
        )
    head, _, tail = form.partition("{}")
    shape = re.compile(re.escape(head) + r"(?P<commit>[0-9a-f]{40})" + re.escape(tail))
    found = sorted({
        (t, m.group("commit")) for t in tags
        if (m := shape.fullmatch(t)) and m.group("commit").startswith(prefix)
    })
    if not found:
        raise ProposeError(f"{repo}: no {form.format('<commit>')} tag for a commit {prefix} in {REGISTRY}")
    if len(found) > 1:
        raise ProposeError(f"{repo}: {prefix} matches {len(found)} builds; name more of the commit")
    return found[0]


def _revision(repo: str, labels: dict, commit: str, what: str) -> str:
    """The image's revision label, which must be the commit its tag names. Never guessed."""
    revision = labels.get(REVISION_LABEL)
    if not COMMIT.fullmatch(revision or ""):
        raise ProposeError(
            f"{repo} {what}: no {REVISION_LABEL} label, so the commit it was built from cannot be "
            "read from the image; rebuild it with the label"
        )
    if revision != commit:
        raise ProposeError(f"{repo} {what}: the tag names commit {commit} and the image's "
                           f"{REVISION_LABEL} says {revision}")
    return revision


def _image_kernel(name: str, repo: str, what: str, kernel: str | None) -> str:
    if not kernel:
        raise ProposeError(f"{repo} {what}: cannot read the oaf-kernel version in the image")
    if not KERNEL_PIN.fullmatch(kernel):
        # No git commit recorded for the installed kernel (no direct_url.json, or a local or
        # archive install): a bare version would claim a build at the tag with nothing behind it.
        # Refused; a person pins it from the image's build.
        raise ProposeError(
            f"piece {name} ({repo} {what}): the image's oaf-kernel {kernel!r} records no "
            "git commit, so its kernel cannot be stated; pin kernel: by hand as "
            "X.Y.Z+<commit> from the image's build"
        )
    return kernel


def _check_downgrade(repo: str, old: str, new_xyz: str, allow_downgrade: bool) -> None:
    old_key = _pinned_key(old)
    if not allow_downgrade and (old_key is None or _version_key(new_xyz) < old_key):
        raise ProposeError(
            f"{repo}: {new_xyz} is lower than the pinned {old} (or that is not "
            "X.Y.Z); a downgrade must be asked for with --allow-downgrade"
        )


def _tag_for(tags: list[str], version: str) -> str | None:
    """The tag that names ``version``: `v0.3.0` before `0.3.0`, as the image workflows tag."""
    for t in (f"v{version}", version):
        if t in tags:
            return t
    return None


def resolve(manifest: dict, registry, named: dict[str, str], allow_downgrade: bool = False) -> dict[str, Pin]:
    """The pins to write, by piece; a piece already at its target is left out. A version lower
    than the one pinned is refused unless ``allow_downgrade``.

    ``registry`` has ``tags(repo)``, ``digest(repo, tag)``, ``inspect(repo, digest)`` returning
    ``(labels, kernel_version_or_None)``, and ``installed(repo, digest, distribution)`` returning
    ``(version, git_commit_or_None)`` for a distribution installed in the image, or None.
    """
    pieces = manifest["pieces"]
    for name, want in named.items():
        if name not in pieces:
            raise ProposeError(f"piece {name} is not in release.yaml; add it by hand first")
        if name in LIBRARY_PIECES:
            if name != BOX_PIECE:
                raise ProposeError(f"piece {name} is a library this script cannot read; change it by hand")
            if _by_commit(want) is None:
                raise ProposeError(f"piece {name} is a library with no image tags: name its commit, "
                                   f"{name}=<commit> or {name}=X.Y.Z+<commit>")
        elif name in NEVER_MOVED:
            raise ProposeError(f"piece {name} is never moved by this script; change it by hand "
                               f"in its own reviewed pull request")
        elif not org_repo(pieces[name].get("image", "")):
            raise ProposeError(f"piece {name} is not an organization image; change it by hand")
    pins: dict[str, Pin] = {}
    for name, fields in pieces.items():
        # A library piece names no image and has no registry tags to read: moved only by commit,
        # after the image pieces, because it is read out of the engines image this proposal pins.
        repo = org_repo(fields.get("image", ""))
        if not repo or name in NEVER_MOVED or (named and name not in named):
            continue
        by_commit = _by_commit(named[name]) if name in named else None
        pin = (_resolve_commit(name, fields, repo, registry, *by_commit, allow_downgrade)
               if by_commit else _resolve_tag(name, fields, repo, registry, named.get(name), allow_downgrade))
        if pin is not None:
            pins[name] = pin
    if BOX_PIECE in named:
        pin = _resolve_box(pieces, pins, registry, *_by_commit(named[BOX_PIECE]), allow_downgrade)
        if pin is not None:
            pins[BOX_PIECE] = pin
    return pins


def _resolve_tag(name, fields, repo, registry, version, allow_downgrade) -> Pin | None:
    """A piece moved to a release tag `vX.Y.Z`: the tag's digest, and X.Y.Z from the tag."""
    tags = registry.tags(repo)
    version = version or latest_version(tags)
    if version is None:
        raise ProposeError(f"{repo}: no vX.Y.Z tag in {REGISTRY}, so no release to pin")
    _check_downgrade(repo, fields["version"], version, allow_downgrade)
    tag = _tag_for(tags, version)
    if tag is None:
        raise ProposeError(f"{repo}: no tag for version {version} in {REGISTRY}")
    digest = registry.digest(repo, tag)
    if not DIGEST.fullmatch(digest or ""):
        raise ProposeError(f"{repo} {tag}: the registry answered no sha256 digest")
    current = fields["image"].rsplit("@", 1)[1]
    pinned = PINNED_VERSION.fullmatch(fields["version"])
    if digest == current and pinned and pinned.group("xyz") == version:
        return None  # already the image this tag names, whichever form the version took
    # The pinned X.Y.Z is this release's, and the tag answers another digest. That is a moved tag
    # -- unless the pin is a MAIN build: `X.Y.Z+<c>` whose digest is what the piece's main-build
    # tag for <c> answers (a build of the bump commit, or of any later one before the tag). Moving
    # from a main build to the release image is an ordinary move. Asked of the registry, not
    # inferred from the version's shape: a release pinned as `X.Y.Z+<c>` is not a main build.
    if pinned and pinned.group("xyz") == version and not _is_main_build(name, fields, repo, tags, registry):
        raise ProposeError(
            f"{repo} {version}: the tag moved since it was pinned "
            f"({current} -> {digest}); a release is not re-pushed, find out why"
        )
    if digest == current:
        raise ProposeError(f"{repo}: version {version} has the digest pinned for {fields['version']}")
    commit = kernel = None
    if "commit" in fields or fields["kernel"] != "none":
        labels, image_kernel = registry.inspect(repo, digest)
        if "commit" in fields:
            commit = labels.get(REVISION_LABEL)
            if not COMMIT.fullmatch(commit or ""):
                raise ProposeError(f"{repo} {version}: no {REVISION_LABEL} label to pin as commit")
        if fields["kernel"] != "none":
            kernel = _image_kernel(name, repo, version, image_kernel)
    written = commit_version(version, commit) if commit else version
    return Pin(written, digest, commit, kernel, f"tag {tag}")


def _is_main_build(name, fields, repo, tags, registry) -> bool:
    """Whether the pinned image is the main build of the pinned commit, by the registry's answer
    for that build's tag (``COMMIT_TAG``)."""
    form, commit = COMMIT_TAG.get(name), fields.get("commit")
    if not (form and commit and PINNED_VERSION.fullmatch(fields["version"]).group("short")):
        return False
    tag = form.format(commit)
    return tag in tags and registry.digest(repo, tag) == fields["image"].rsplit("@", 1)[1]


def _resolve_commit(name, fields, repo, registry, xyz, prefix, allow_downgrade) -> Pin | None:
    """A piece moved to the build of a commit on main: that build's digest, `commit` from the
    image's revision label (which must be the tag's commit), X.Y.Z as named or else the version of
    the piece's own distribution installed in the image, and the kernel as for a tag."""
    tag, commit = _commit_tag(name, repo, registry.tags(repo), prefix)
    digest = registry.digest(repo, tag)
    if not DIGEST.fullmatch(digest or ""):
        raise ProposeError(f"{repo} {tag}: the registry answered no sha256 digest")
    current = fields["image"].rsplit("@", 1)[1]
    if fields.get("commit") == commit:
        if digest != current:
            raise ProposeError(
                f"{repo} {commit[:SHORT]}: the build of the pinned commit was re-pushed since it was "
                f"pinned ({current} -> {digest}); find out why"
            )
        # The same build. A named X.Y.Z still applies: it restates the version, nothing else.
        return _restated(name, fields, repo, xyz, commit, current, allow_downgrade)
    if digest == current:
        raise ProposeError(f"{repo}: the build of {commit[:SHORT]} has the digest pinned for {fields['version']}")
    labels, image_kernel = registry.inspect(repo, digest)
    _revision(repo, labels, commit, tag)
    source = "named"
    if xyz is None:
        dist = OWN_DISTRIBUTION.get(name)
        found = registry.installed(repo, digest, dist) if dist else None
        if not found or not VERSION.fullmatch(found[0] or ""):
            raise ProposeError(
                f"piece {name} ({repo} {tag}): no X.Y.Z can be read from the image (its own "
                f"package version); name it as {name}=X.Y.Z+{commit[:SHORT]}"
            )
        xyz, source = found[0], f"{dist} {found[0]} in the image"
    _check_downgrade(repo, fields["version"], xyz, allow_downgrade)
    kernel = None if fields["kernel"] == "none" else _image_kernel(name, repo, tag, image_kernel)
    return Pin(commit_version(xyz, commit), digest, commit if "commit" in fields else None, kernel,
               f"tag {tag}, X.Y.Z {source}")


def _restated(name, fields, repo, xyz, commit, digest, allow_downgrade) -> Pin | None:
    """The piece already pins ``commit``: None, unless a named X.Y.Z changes its version, in which
    case only the version moves (same digest, commit and kernel)."""
    version = commit_version(xyz, commit) if xyz else None
    if version is None or version == fields["version"]:
        return None
    _check_downgrade(repo, fields["version"], xyz, allow_downgrade)
    kernel = None if fields["kernel"] == "none" else fields["kernel"]
    return Pin(version, digest, commit, kernel, "same build, X.Y.Z named")


def _resolve_box(pieces, pins, registry, xyz, prefix, allow_downgrade) -> Pin | None:
    """The library piece `box`, from what the engines-minimal image of this proposal installs."""
    fields = pieces[BOX_PIECE]
    if BOX_INSTALLED_BY not in pieces:
        raise ProposeError(f"piece {BOX_PIECE} is read from {BOX_INSTALLED_BY}, which release.yaml does not pin")
    engine = pins.get(BOX_INSTALLED_BY)
    engine_image = pieces[BOX_INSTALLED_BY]["image"]
    engine_repo = org_repo(engine_image)
    engine_digest = engine.digest if engine else engine_image.rsplit("@", 1)[1]
    found = registry.installed(engine_repo, engine_digest, "oaf-box")
    if not found:
        raise ProposeError(f"{engine_repo} {engine_digest}: no oaf-box installed in the image")
    version, commit = found
    if not COMMIT.fullmatch(commit or ""):
        raise ProposeError(f"{engine_repo} {engine_digest}: oaf-box's direct_url.json records no git "
                           "commit, so the box commit cannot be read from the image")
    if not commit.startswith(prefix):
        raise ProposeError(
            f"piece {BOX_PIECE}: {prefix} was named, and the {BOX_INSTALLED_BY} image "
            f"{engine_digest} installs oaf-box {commit}; move {BOX_INSTALLED_BY} to a build that "
            "installs it first"
        )
    if fields.get("commit") == commit:
        return _restated(BOX_PIECE, fields, "oaf-box", xyz, commit, None, allow_downgrade)
    source = "named"
    if xyz is None:
        if not VERSION.fullmatch(version or ""):
            raise ProposeError(f"{engine_repo}: oaf-box's version {version!r} in the image is not X.Y.Z")
        xyz, source = version, f"oaf-box {version} in {BOX_INSTALLED_BY}"
    _check_downgrade("oaf-box", fields["version"], xyz, allow_downgrade)
    kernel = None
    if fields["kernel"] != "none":
        # oaf-box's own lock, as the box-diagnostic build of the same commit installed it.
        repo = org_repo(pieces.get(BOX_KERNEL_FROM, {}).get("image", "")) or "oaf-box-diagnostic"
        tag, _ = _commit_tag(BOX_KERNEL_FROM, repo, registry.tags(repo), commit)
        digest = registry.digest(repo, tag)
        if not DIGEST.fullmatch(digest or ""):
            raise ProposeError(f"{repo} {tag}: the registry answered no sha256 digest")
        labels, image_kernel = registry.inspect(repo, digest)
        _revision(repo, labels, commit, tag)
        kernel = _image_kernel(BOX_PIECE, repo, tag, image_kernel)
    return Pin(commit_version(xyz, commit), None, commit, kernel,
               f"{BOX_INSTALLED_BY} {engine_digest}, X.Y.Z {source}")


_LINE = re.compile(r"(?P<lead>    (?P<key>[a-z_]+): )(?P<value>\S+)(?P<rest>(\s+#.*)?)")


def _pieces_spans(text: str) -> dict[int, str]:
    """Line index -> the piece whose block it is in (four-space field lines only)."""
    owner: dict[int, str] = {}
    current = None
    for i, line in enumerate(text.splitlines()):
        if re.fullmatch(r"  ([a-z][a-z0-9-]*):\s*(#.*)?", line):
            current = line.split(":")[0].strip()
        elif line and not line.startswith(" ") and not line.startswith("#"):
            current = None
        elif current and line.startswith("    "):
            owner[i] = current
    return owner


def bump(text: str, pins: dict[str, Pin]) -> str:
    """``text`` with each pinned piece's version, commit, image and kernel values replaced."""
    manifest = parse_manifest(text)
    for name, pin in pins.items():
        if name in LIBRARY_PIECES and name in manifest["pieces"]:
            if pin.digest is not None or pin.commit is None:
                raise ProposeError(f"piece {name}: a library piece is pinned by commit and names no image")
            continue
        if not DIGEST.fullmatch(pin.digest or ""):
            raise ProposeError(f"piece {name}: {pin.digest!r} is not a sha256 digest; tags are never pinned")
        if name in NEVER_MOVED:
            raise ProposeError(f"piece {name}: never moved by this script")
        if name not in manifest["pieces"] or not org_repo(manifest["pieces"][name].get("image", "")):
            raise ProposeError(f"piece {name}: not an organization piece of release.yaml")
    owner = _pieces_spans(text)
    lines = text.split("\n")
    for i, line in enumerate(lines):
        name = owner.get(i)
        m = _LINE.fullmatch(line)
        if name not in pins or not m:
            continue
        pin, key = pins[name], m.group("key")
        value = {
            "version": pin.version,
            "commit": pin.commit,
            "image": _image_value(manifest, name, pin),
            "kernel": pin.kernel,
        }.get(key)
        if key == "commit" and value is None:
            raise ProposeError(f"piece {name}: pins a commit and no new commit was resolved")
        if value is not None:
            lines[i] = m.group("lead") + value + m.group("rest")
    new = "\n".join(lines)
    check_only_pins_changed(text, new)
    # A field line this rewrite could not read is skipped by the loop above, so prove every value
    # landed: otherwise a new version could sit beside the old digest.
    after = parse_manifest(new)["pieces"]
    for name, pin in pins.items():
        want = {"version": pin.version}
        if pin.digest is not None:
            want["image"] = _image_value(manifest, name, pin)
        if pin.commit is not None:
            want["commit"] = pin.commit
        if pin.kernel is not None:
            want["kernel"] = pin.kernel
        for key, value in want.items():
            if after[name].get(key) != value:
                raise ProposeError(f"piece {name}: {key} was not rewritten; is its line in the usual form?")
    return new


def _image_value(manifest: dict, name: str, pin: Pin) -> str | None:
    if pin.digest is None:
        return None
    return f"{REGISTRY}/{ORG}/{org_repo(manifest['pieces'][name]['image'])}@{pin.digest}"


# What each non-image pin value must look like: the same patterns ``resolve`` checks before
# writing. `kernel: none` never changes, so a changed kernel line must be `X.Y.Z+<commit>`.
_SHAPES = {"version": PINNED_VERSION, "commit": COMMIT, "kernel": KERNEL_PIN}


def check_only_pins_changed(old: str, new: str) -> None:
    """``ProposeError`` unless every difference is a pin value of an organization piece."""
    try:
        before, after = parse_manifest(old), parse_manifest(new)
    except ManifestError as e:
        raise ProposeError(f"release.yaml no longer parses: {e}") from e
    old_lines, new_lines = old.split("\n"), new.split("\n")
    if len(old_lines) != len(new_lines):
        raise ProposeError("the proposal added or removed lines")
    owner = _pieces_spans(old)
    changed: set[str] = set()
    for i, (a, b) in enumerate(zip(old_lines, new_lines), 1):
        if a == b:
            continue
        ra, rb = _RELEASE_LINE.fullmatch(a), _RELEASE_LINE.fullmatch(b)
        if ra and rb and ra.group("rest") == rb.group("rest"):
            if not PLATFORM_TAG.fullmatch(f"v{rb.group('value')}"):
                raise ProposeError(f"line {i}: release {rb.group('value')!r} is not YYYY.M.N")
            continue
        ma, mb = _LINE.fullmatch(a), _LINE.fullmatch(b)
        name = owner.get(i - 1)
        if not (ma and mb and name in before["pieces"]) or ma.group("lead") != mb.group("lead") or ma.group("rest") != mb.group("rest"):
            raise ProposeError(f"line {i}: changed outside a pin value: {a.strip()!r} -> {b.strip()!r}")
        if ma.group("key") not in PIN_FIELDS:
            raise ProposeError(f"line {i}: {ma.group('key')} is not a version or a digest")
        library = name == BOX_PIECE and name in LIBRARY_PIECES
        if name in NEVER_MOVED:
            raise ProposeError(f"line {i}: piece {name} is never moved by this script")
        if not (library or org_repo(before["pieces"][name].get("image", ""))):
            raise ProposeError(f"line {i}: piece {name} is not an organization piece")
        key, value = ma.group("key"), mb.group("value")
        if key == "image":
            if not ORG_IMAGE.fullmatch(value):
                raise ProposeError(f"line {i}: piece {name} would leave the organization registry")
            if ":" in value.split("@")[0].split("/")[-1]:
                raise ProposeError(f"line {i}: piece {name} names a tag; a proposal pins the digest only")
            if org_repo(value) != org_repo(before["pieces"][name]["image"]):
                raise ProposeError(f"line {i}: piece {name} would change image repository")
        elif key == "kernel" and ma.group("value") == "none":
            raise ProposeError(f"line {i}: piece {name} has no kernel; a proposal never adds one")
        elif not _SHAPES[key].fullmatch(value):
            raise ProposeError(f"line {i}: piece {name} {key} {value!r} is not the shape a proposal writes")
        changed.add(name)
    # A piece whose pins changed must still agree with itself: where its version carries a short
    # commit and it pins a commit, the one is the start of the other. A commit moved without its
    # version (2026-12-06: `version: 0.8.4+9e842e3` beside `commit: b17ad73...`) fails here.
    for name in sorted(changed):
        fields = after["pieces"][name]
        m = PINNED_VERSION.fullmatch(fields.get("version", ""))
        short = m.group("short") if m else None
        if "commit" in fields and short is None and m:
            raise ProposeError(f"piece {name}: pins commit {fields['commit'][:SHORT]} and its version "
                               f"{fields['version']} names no commit; it must be X.Y.Z+<short commit>")
        if short and "commit" in fields and not fields["commit"].startswith(short):
            raise ProposeError(f"piece {name}: version {fields['version']} names commit {short} and "
                               f"commit is {fields['commit']}")


# ------------------------------------------------------------------------- the real registry

ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # The bearer token goes to ghcr.io only; a redirect elsewhere is refused, not followed.
    def redirect_request(self, *a, **k):
        return None


class Ghcr:
    """Tags and digests from ghcr's registry API; labels and kernel from the pulled image."""

    def __init__(self, user: str, token: str):
        if not user or not token:
            raise ProposeError("GHCR_USER and GHCR_TOKEN are needed to read the registry")
        self._basic = base64.b64encode(f"{user}:{token}".encode()).decode()
        self._bearer: dict[str, str] = {}
        self._open = urllib.request.build_opener(_NoRedirect).open
        self._scanned: dict[tuple[str, str], tuple[dict, dict]] = {}

    def _token(self, repo: str) -> str:
        if repo not in self._bearer:
            scope = urllib.parse.quote(f"repository:{ORG}/{repo}:pull")
            req = urllib.request.Request(
                f"https://{REGISTRY}/token?service={REGISTRY}&scope={scope}",
                headers={"Authorization": f"Basic {self._basic}"},
            )
            try:
                with self._open(req, timeout=30) as r:
                    self._bearer[repo] = json.load(r)["token"]
            except (urllib.error.URLError, KeyError, ValueError) as e:
                raise ProposeError(f"{repo}: the registry refused a pull token ({type(e).__name__})") from None
        return self._bearer[repo]

    def _request(self, repo: str, path: str, method: str = "GET"):
        req = urllib.request.Request(
            f"https://{REGISTRY}/v2/{ORG}/{repo}/{path}",
            method=method,
            headers={"Authorization": f"Bearer {self._token(repo)}", "Accept": ACCEPT},
        )
        try:
            return self._open(req, timeout=30)
        except urllib.error.URLError as e:
            raise ProposeError(f"{repo}: {method} {path} failed ({e})") from None

    def tags(self, repo: str) -> list[str]:
        tags: list[str] = []
        path = "tags/list?n=1000"
        for _ in range(50):  # a bound, not a guess: 50,000 tags is far past any piece
            with self._request(repo, path) as r:
                tags += json.load(r).get("tags") or []
                link = r.headers.get("Link", "")
            m = re.search(r"<[^>]*/tags/list\?([^>]*)>", link)
            if not m:
                return tags
            path = "tags/list?" + m.group(1)
        raise ProposeError(f"{repo}: tag list did not end after 50 pages")

    def digest(self, repo: str, tag: str) -> str:
        with self._request(repo, f"manifests/{urllib.parse.quote(tag)}", "HEAD") as r:
            return r.headers.get("Docker-Content-Digest", "")

    def inspect(self, repo: str, digest: str) -> tuple[dict, str | None]:
        labels, dists = self._scan(repo, digest)
        return labels, _kernel_value(dists)

    def installed(self, repo: str, digest: str, distribution: str) -> tuple[str, str | None] | None:
        """``(version, git commit or None)`` of ``distribution`` installed in the image, or None."""
        return _one_distribution(self._scan(repo, digest)[1], distribution)

    def _scan(self, repo: str, digest: str) -> tuple[dict, dict]:
        """The image's labels and its installed `oaf-*` distributions, read once per image."""
        key = (repo, digest)
        if key in self._scanned:
            return self._scanned[key]
        self._scanned[key] = scan_image(repo, digest)
        return self._scanned[key]


def scan_image(repo: str, digest: str) -> tuple[dict, dict]:
    """``(labels, installed oaf-* distributions)`` of a pinned image, read from the image itself
    with docker alone (no registry credentials beyond docker's own)."""
    ref = f"{REGISTRY}/{ORG}/{repo}@{digest}"
    run = lambda *a: subprocess.run(a, capture_output=True, text=True, timeout=600)  # noqa: E731
    if run("docker", "pull", "--quiet", ref).returncode:
        raise ProposeError(f"{repo}: docker pull of {digest} failed")
    out = run("docker", "image", "inspect", "--format", "{{json .Config.Labels}}", ref)
    labels = json.loads(out.stdout or "null") or {} if out.returncode == 0 else {}
    out = run("docker", "image", "inspect", "--format", "{{json .Config.Env}}", ref)
    env = json.loads(out.stdout or "null") or [] if out.returncode == 0 else []
    # Created, never started: no code from the image runs. Files are copied out as tar.
    name = f"oaf-smoke-propose-{uuid.uuid4().hex[:12]}"
    if run("docker", "create", "--network", "none", "--name", name, ref).returncode:
        raise ProposeError(f"{repo}: docker create of {digest} failed")
    try:
        def copy_out(root: str) -> dict:
            with subprocess.Popen(
                ["docker", "cp", f"{name}:{root}", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ) as p:
                try:
                    return distributions_from_tar(p.stdout)
                finally:
                    p.stdout.close()
                    p.kill()

        dists = distributions_by_path(_lib_roots(env), copy_out)
    finally:
        run("docker", "rm", "--force", name)
    return labels, dists


def _lib_roots(env: list[str]) -> list[str]:
    """`<prefix>/lib` for each `<prefix>/bin` on the image's PATH, in PATH order: the first holds
    the packages of the python that the image would run (a venv's, before the system's)."""
    path = next((e[5:] for e in env if e.startswith("PATH=")), "")
    roots = []
    for entry in path.split(":"):
        if re.fullmatch(r"(/[A-Za-z0-9._-]+)+/bin", entry):
            root = entry[: -len("/bin")] + "/lib"
            if root not in roots:
                roots.append(root)
    return roots


_OAF_DIST_FILE = re.compile(
    r"(?P<dist>(?:^|.*/)(?P<name>oaf[_.-][A-Za-z0-9_.]*)-[^/]+\.dist-info)/(?P<file>METADATA|direct_url\.json)"
)


def _normal(name: str) -> str:
    """A distribution name as PEP 503 normalises it, `-` for every run of `-`, `_` and `.`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def distributions_from_tar(stream) -> dict[str, list[dict]]:
    """Every installed `oaf-*` distribution in a tar stream, by normalised name: one entry per
    installed copy, each ``{"version": str | None, "commit": str | None, "error": str | None}``.

    Read, never extracted to disk. A `direct_url.json` that is not a JSON object, or that names a
    git install without a full commit, is recorded as that copy's ``error``: a failure for whoever
    asks about that distribution, and nobody else.
    """
    copies: dict[str, dict] = {}
    try:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for member in tar:
                m = _OAF_DIST_FILE.fullmatch(member.name)
                if not (m and member.isfile() and member.size < 1 << 20):
                    continue
                entry = copies.setdefault(m.group("dist"), {
                    "name": _normal(m.group("name")), "version": None, "commit": None, "error": None,
                })
                text = tar.extractfile(member).read().decode("utf-8", "replace")
                if m.group("file") == "METADATA":
                    v = re.search(r"(?m)^Version: *(\S+) *$", text)
                    entry["version"] = v.group(1) if v else None
                    continue
                shown = entry["name"]
                try:
                    vcs = json.loads(text).get("vcs_info")
                except (ValueError, AttributeError):
                    entry["error"] = f"{shown}'s direct_url.json in the image is not a JSON object"
                    continue
                if vcs is not None:
                    commit = vcs.get("commit_id", "") if isinstance(vcs, dict) else ""
                    if COMMIT.fullmatch(commit if isinstance(commit, str) else ""):
                        entry["commit"] = commit
                    else:
                        entry["error"] = (f"{shown} was installed from version control, but its "
                                          "direct_url.json names no full commit")
    except tarfile.TarError:
        return {}
    out: dict[str, list[dict]] = {}
    for entry in copies.values():
        out.setdefault(entry.pop("name"), []).append(entry)
    return out


def distributions_by_path(roots: list[str], read) -> dict[str, list[dict]]:
    """Every root's `oaf-*` distributions merged in PATH order: each distribution is taken from the
    first root that holds it, the copy that root's python would import first, and later roots'
    copies of it are shadowed. ``read(root)`` returns that root's ``distributions_from_tar``.

    Every root is read. Stopping at the first root holding ANY oaf-* distribution would answer
    "not installed" for a distribution that lives only in a later root (oaf-api in a venv, its
    oaf-kernel in /usr/local), and the kernel value would go missing or wrong.
    """
    merged: dict[str, list[dict]] = {}
    for root in roots:
        for dist, copies in read(root).items():
            merged.setdefault(dist, copies)
    return merged


def _one_distribution(dists: dict, distribution: str) -> tuple[str, str | None] | None:
    """``(version, commit or None)`` of the one installed copy of ``distribution``, or None."""
    copies = dists.get(_normal(distribution), [])
    if len(copies) > 1:
        raise ProposeError(f"{len(copies)} installed copies of {_normal(distribution)} in the image")
    if not copies:
        return None
    if copies[0]["error"]:
        raise ProposeError(copies[0]["error"])
    return copies[0]["version"], copies[0]["commit"]


def _kernel_value(dists: dict) -> str | None:
    found = _one_distribution(dists, "oaf-kernel")
    if not found or not found[0]:
        return None
    version, commit = found
    return f"{version}+{commit}" if commit else version


def kernel_from_tar(stream) -> str | None:
    """The installed oaf-kernel in a tar stream, or None: its METADATA `Version:`, plus
    `+<commit>` when its `direct_url.json` records the git commit it was installed from.

    Two installed copies is a failure, not a choice, and so is a `direct_url.json` that names a
    git install without a full commit.
    """
    return _kernel_value(distributions_from_tar(stream))


# ------------------------------------------------------------------------------------- main

def main(argv: list[str]) -> int:
    allow_downgrade = argv[:1] == ["--allow-downgrade"]
    if allow_downgrade:
        argv = argv[1:]
    try:
        if argv[:1] == ["--next-release"] and len(argv) == 1:
            tags = subprocess.run(["git", "tag", "-l", "v*"], capture_output=True, text=True, check=True)
            print(next_release(datetime.date.today(), tags.stdout.split()))
            return 0
        if argv[:1] == ["--set-release"] and len(argv) == 3:
            path = Path(argv[2])
            path.write_text(set_release(path.read_text(), argv[1]))
            print(f"release: {argv[1]}")
            return 0
        if argv[:1] == ["--release-not-behind"] and len(argv) == 2:
            # Every platform tag HEAD contains, by number: `git describe` picks the nearest tag by
            # history, which need not be the highest.
            merged = subprocess.run(["git", "tag", "--merged", "HEAD", "-l", "v*"],
                                    capture_output=True, text=True, check=True).stdout.split()
            tag = highest_platform_tag(merged)
            if tag is None:
                raise ProposeError("no vYYYY.M.N tag reachable from HEAD: fetch the tags")
            why = release_behind(parse_manifest(Path(argv[1]).read_text())["release"], tag)
            if why:
                raise ProposeError(why)
            print(f"PASS release.yaml's release: is not behind {tag}")
            return 0
        if argv[:1] == ["--check"] and len(argv) == 3:
            check_only_pins_changed(Path(argv[1]).read_text(), Path(argv[2]).read_text())
            print("PASS release.yaml changes only versions and digests")
            return 0
        if not argv or argv[0].startswith("-"):
            print(__doc__.split("\n\n")[1], file=sys.stderr)
            return 2
        path = Path(argv[0])
        named = parse_named(argv[1:])
        text = path.read_text()
        reg = Ghcr(os.environ.get("GHCR_USER", ""), os.environ.get("GHCR_TOKEN", ""))
        pins = resolve(parse_manifest(text), reg, named, allow_downgrade)
        path.write_text(bump(text, pins))
        for name, pin in pins.items():
            print(f"{name}: {pin.version} {pin.digest or '(library, no image)'}"
                  + (f" commit {pin.commit}" if pin.commit else "")
                  + (f" kernel {pin.kernel}" if pin.kernel else "")
                  + (f" ({pin.source})" if pin.source else ""))
        if not pins:
            print("every piece is already at the version asked for")
        return 0
    # ValueError covers a registry answer that is not JSON; HTTPException a connection the registry
    # dropped mid-answer. Each is a FAIL line, never a traceback.
    except (ProposeError, ManifestError, OSError, subprocess.SubprocessError, ValueError,
            http.client.HTTPException) as e:
        why = str(e) if isinstance(e, (ProposeError, ManifestError)) else f"{type(e).__name__}: {e}"
        print(f"FAIL {why}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
