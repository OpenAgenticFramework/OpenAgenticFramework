# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The signed platform packages, the pinned oaf-box commit and the platform root agree
(OpenAgenticFramework#731). Usage:

    python3 -I scripts/check_platform_packages.py release.yaml
    python3 -I scripts/check_platform_packages.py release.yaml --api-image <ref>   (controls only)

An installation has a working assistant only when four facts agree, and until this check nothing
compared them: a release in which they disagreed was green at every gate and failed on the
operator's first message (``CodeMismatch``, 2 Dec 2026).

1. the oaf-box commit the packages were **signed from**;
2. the oaf-box commit the box **runs**: ``release.yaml``'s ``box`` piece, which the engine image
   installs;
3. whether the pinned **oaf-api image carries** the package files, at
   ``/usr/share/oaf/platform-packages/`` (oaf-api's Dockerfile, ``COPY platform-packages/``), where
   the migrate step's ``oaf-platform-install`` reads them;
4. the root they were **signed with**, against ``release.yaml``'s ``platform_root_fingerprint``.

Three rules, each printed on its own line as ``PASS rule N ...`` or ``FAIL rule N ...``:

* **rule 1** -- a set ``platform_root_fingerprint`` needs the image to carry both ``oaf/builtin``
  and ``oaf/assistant``. A real root with no package files gives an installation a config that
  looks right and an assistant that stays ``platform.unavailable``.
* **rule 2** -- every package the image carries has the identity the pinned ``box`` commit produces
  for that package, version and architecture. The engines-minimal image (the image the assistant's
  box starts from) must install exactly the ``box`` commit, and the identities are built **by that
  image's own** ``oaf_box.builtin.build``, so what is compared is what the box will run.
* **rule 3** -- every package the image carries is certified by the root ``release.yaml`` pins,
  and **verifies** against it with the installer's own verifier, run in the pinned api image.

Before any rule, each mount must be one the installer would accept as itself: the kernel's
``safe_extract`` under its ``DEFAULT_LIMITS`` (entry count, sizes, ratio, read from the kernel in
the image, never copied here) opens it, its archive's identity is its directory's name and the
identity its signature names, and the verifier agrees on that identity. A mount that fails any of
these is a ``FAIL image package`` line of its own, and rules 2 and 3 do not count it.

**What an identity digest covers, which is why no key is needed for rule 2.** ``identity_digest``
(oaf-kernel ``packages/identity.py``, ADR 0002 rule 1) is SHA-256 over the sorted list of
``(path, owner-executable bit, SHA-256 of the file)`` of the package tree: ``oaf-extension.json``
(with the version, the architecture and its ABI tag filled in) and the one wheel under ``wheels/``.
The signature and certificate are written **beside** the archive, not into it, and are made after
the identity is computed (oaf-box ``build.write_mount``), so neither the root, the publisher key nor
the signing time enters the identity. Signing the same tree with any root gives the same digest;
this check builds the tree and digests it, and signs nothing. The version is the one the shipped
package's manifest states. Since oaf-box#127 that is the source manifest's own version: the release
workflow signs each package at it and refuses one ``released.json`` does not record, and the tag
names the release only.

**What rule 3 reads and runs.** Each ``*.cert`` is a DSSE envelope whose payload names
``root_public_key``; its fingerprint (ADR 0018: ``sha256:`` + hex SHA-256 of the 32 raw bytes) is
the root the package was signed under, which is what the FAIL line names. The signatures themselves
are verified by ``VERIFIER`` inside the pinned api image: the installer's ``platform_mounts`` and
``_envelopes``, the kernel's ``safe_extract`` and ``verify_package``, against a trust root pinning
the release's fingerprint with publisher ``oaf`` approved -- the migrate step's policy, less the
stored revocation list (no database here) and the platform version check. While the fingerprint is
unset, each mount is verified against the one root its certificate names: no root is pinned, but a
deleted, corrupted or forged signature still fails.

**Today's main pins an all-zero fingerprint** (no platform root exists yet, glue#77), and the
installer then installs nothing, deliberately (oaf-api ``platform_install.py``, ``UNSET_ROOT``). That
is consistent, not broken, so rules 1 and 3 print ``PASS ... not applicable`` naming why. Rule 2 still
applies to any package the image carries; on an image carrying none it says it compared nothing.
A PASS there is evidence that nothing disagrees, **never** that the assistant works.

**Exit status.** 0 every rule passed; 1 a rule failed (``FAIL``); 2 the check could not look
(``NOT RUN <why>``: no docker, an image that would not pull, a manifest it cannot read). ``NOT RUN``
fails like ``FAIL``. ``--api-image`` replaces only the api image, for the planted controls of
``scripts/check_platform_packages.sh``; the gate's real run never passes it.

Standard library only, plus ``docker``. The api image's directory is copied out of a created,
never-started container for the reads here; the verifier and the producer run in the api and engines
images with no network, a read-only root, no capabilities and a private ``/tmp``.
"""

import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import unicodedata
import zlib
from dataclasses import dataclass, field
from pathlib import Path

# -I leaves the script's own directory off sys.path; the manifest parser lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import ManifestError, parse_manifest  # noqa: E402

#: Where the api image carries the signed mounts (oaf-api Dockerfile; OAF_PLATFORM_PACKAGES_DIR).
PACKAGES_DIR = "/usr/share/oaf/platform-packages"
#: oaf-api's ``UNSET_ROOT``: the placeholder that makes the installer skip.
UNSET_ROOT = "sha256:" + "0" * 64
#: The platform packages, the only names ``oaf-platform-install`` accepts.
PLATFORM_PACKAGES = ("oaf/assistant", "oaf/builtin")
PLATFORM_PUBLISHER = "oaf"
#: The image the assistant's box starts from (check_upgrade_pins.MUST_NAME) and the oaf-box build.
ENGINE_PIECE = "engines-minimal"
BOX_PIECE = "box"
API_PIECE = "api"
MANIFEST_FILE = "oaf-extension.json"
PACKAGE_PAYLOAD_TYPE = "application/vnd.openagenticframework.extension-identity.v1+json"
CERTIFICATE_PAYLOAD_TYPE = (
    "application/vnd.openagenticframework.publisher-key-certificate.v1+json"
)
_HEX64 = re.compile(r"[0-9a-f]{64}")
_FINGERPRINT = re.compile(r"sha256:[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
#: No envelope is read past this size (oaf-kernel ``ENVELOPE_MAX_BYTES``).
_ENVELOPE_MAX = 1 << 20
#: Seconds for a pull plus create, a copy, or the producer run.
DOCKER_TIMEOUT = 900

#: Runs inside the engines image, on stdin, with ``python -I -``: which oaf-box commit the image
#: installed (pip's ``direct_url.json``) and the identity its build tool gives each request.
PRODUCER = r"""
import json, sys, tempfile
from importlib.metadata import distribution
from pathlib import Path
from oaf_box.builtin.build import SPECS, build_tree
from oaf_kernel.packages import identity_digest
out = {"commit": None, "identities": {}}
try:
    url = json.loads(distribution("oaf-box").read_text("direct_url.json") or "{}")
    out["commit"] = (url.get("vcs_info") or {}).get("commit_id")
except Exception as exc:
    out["commit_error"] = type(exc).__name__
by_name = {spec.name: spec for spec in SPECS.values()}
for name, version, arch in json.loads(sys.argv[1]):
    with tempfile.TemporaryDirectory() as work:
        tree = build_tree(Path(work) / "tree", arch=arch, version=version, spec=by_name[name])
        out["identities"][f"{name} {version} {arch}"] = identity_digest(tree)
print(json.dumps(out))
"""


#: Runs inside the pinned **api** image, on stdin, with ``python -I -``: the installer's own code
#: (oaf-api ``platform_install``: ``platform_mounts``, ``_envelopes``, the platform-package names)
#: and the kernel's ``safe_extract`` under its ``DEFAULT_LIMITS`` and ``verify_package``, against a
#: trust root pinning the given root with publisher ``oaf`` approved, as the migrate step builds it.
#: Not reproduced: the stored revocation list (there is no database here) and the platform version
#: check. ``stage`` says which step refused: ``extract`` or ``verify``.
VERIFIER = r"""
import json, sys, tempfile
from pathlib import Path
from oaf_api.m05_tools.platform_install import PLATFORM_PACKAGES, _envelopes, platform_mounts
from oaf_kernel.contracts.m05_tools import PLATFORM_PUBLISHER, ApprovedPublisher, TrustRoot
from oaf_kernel.errors import ApiError
from oaf_kernel.packages import safe_extract, verify_package
from oaf_kernel.packages.extract import DEFAULT_LIMITS
roots = json.loads(sys.argv[1])
base = Path(sys.argv[2])
out = {}
def why(exc):
    return getattr(exc, "code", None) or type(exc).__name__
for mount in platform_mounts(base):
    rel = str(mount.relative_to(base))
    root = roots.get(rel) or roots.get("*")
    with tempfile.TemporaryDirectory() as work:
        try:
            tree = safe_extract(mount / "package.oafx", Path(work) / "tree", limits=DEFAULT_LIMITS)
        except Exception as exc:
            out[rel] = {"ok": False, "stage": "extract", "code": why(exc)}
            continue
        try:
            if not root:
                raise ValueError("no root to verify against")
            policy = TrustRoot(
                pinned_roots=frozenset({root}),
                approved_publishers=frozenset(
                    {ApprovedPublisher(publisher=PLATFORM_PUBLISHER, root_fingerprint=root)}),
            )
            v = verify_package(tree, _envelopes(mount, "*.sig"), _envelopes(mount, "*.cert"), policy)
            if v.manifest.name not in PLATFORM_PACKAGES or v.signer.root_fingerprint != root:
                raise ApiError("package.manifest_invalid", status=400)
        except Exception as exc:
            out[rel] = {"ok": False, "stage": "verify", "code": why(exc), "root": root}
            continue
    out[rel] = {"ok": True, "identity": v.identity, "root": root}
print(json.dumps(out))
"""


class NotRun(Exception):
    """The check could not look; the message says what it could not do."""


@dataclass
class Shipped:
    """One signed mount the api image carries, as read from its files."""

    mount: str
    #: The mount's directory relative to ``PACKAGES_DIR``, as the installer's ``platform_mounts``
    #: walks it; the key the image's verifier answers under.
    path: str = ""
    name: str = ""
    version: str = ""
    arch: str = ""
    identity: str = ""
    roots: set[str] = field(default_factory=set)
    #: Why this mount cannot be trusted to say what it is; empty when it is self-consistent.
    faults: list[str] = field(default_factory=list)


@dataclass
class Produced:
    """What the engines image's oaf-box build gives: its commit and each requested identity."""

    commit: str | None
    identities: dict[str, str]


# ------------------------------------------------------------------------------ reading a mount


def entries_digest(entries: list[tuple[str, str, str]]) -> str:
    """oaf-kernel ``entries_digest``: SHA-256 over the compact JSON array of the sorted
    ``[path, "x"|"-", hex]`` entries, UTF-8, non-ASCII written as itself."""
    ordered = sorted(entries, key=lambda e: e[0].encode("utf-8"))
    body = json.dumps([list(e) for e in ordered], ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def _check_path(path: str) -> None:
    segments = path.split("/")
    if (not path or path.startswith("/") or "\\" in path or "\x00" in path
            or unicodedata.normalize("NFC", path) != path
            or any(s in ("", ".", "..") for s in segments)):
        raise ValueError("an archive entry has a path the kernel refuses")


def archive_tree(raw: bytes) -> dict[str, tuple[bool, bytes]]:
    """``{path: (owner-executable, bytes)}`` of a ``.oafx`` archive (plain or gzip tar, the two the
    kernel's extractor opens), or ``ValueError``. Refused, as the extractor refuses them: any entry
    but a directory or a plain regular file (links, devices, FIFOs, contiguous or sparse files), a
    path that is absolute, not NFC, or has an empty, ``.`` or ``..`` segment, setuid/setgid/sticky,
    a repeated path, and a file that is another entry's parent directory. **Not** mirrored: the
    extractor's size and count limits; a package over them passes here and fails at install."""
    files: dict[str, tuple[bool, bytes]] = {}
    dirs: set[str] = set()
    mode = "r:gz" if raw[:2] == b"\x1f\x8b" else "r:"
    with tarfile.open(fileobj=io.BytesIO(raw), mode=mode) as tar:
        for member in tar:
            path = member.name.rstrip("/") if member.isdir() else member.name
            _check_path(path)
            if member.isdir():
                dirs.add(path)
                continue
            if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
                raise ValueError("an archive entry is not a regular file")
            if member.mode & 0o7000:
                raise ValueError("an archive entry is setuid, setgid or sticky")
            if path in files:
                raise ValueError("an archive repeats a path")
            data = tar.extractfile(member)
            files[path] = (bool(member.mode & 0o100), data.read() if data else b"")
    parents = {"/".join(p.split("/")[:i]) for p in [*files, *dirs]
               for i in range(1, p.count("/") + 1)}
    if parents & set(files):
        raise ValueError("an archive file is also another entry's directory")
    return files


def tree_identity(files: dict[str, tuple[bool, bytes]]) -> str:
    return entries_digest(
        [(p, "x" if x else "-", hashlib.sha256(b).hexdigest()) for p, (x, b) in files.items()]
    )


def _envelope(raw: bytes, payload_type: str) -> tuple[dict, list[str]]:
    """``(payload object, key ids)`` of a DSSE envelope of ``payload_type``; ``ValueError``."""
    if len(raw) > _ENVELOPE_MAX:
        raise ValueError("an envelope is larger than the verifier reads")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or set(data) != {"payloadType", "payload", "signatures"}:
        raise ValueError("not a DSSE envelope")
    if data["payloadType"] != payload_type:
        raise ValueError(f"an envelope of type {data['payloadType']!r}")
    sigs = data["signatures"]
    if not isinstance(sigs, list) or not sigs:
        raise ValueError("an envelope with no signature")
    keyids = []
    for s in sigs:
        if not isinstance(s, dict) or not isinstance(s.get("keyid"), str):
            raise ValueError("a DSSE signature without a key id")
        keyids.append(s["keyid"])
    payload = json.loads(base64.b64decode(data["payload"], validate=True).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("an envelope payload that is not an object")
    return payload, keyids


def read_mount(mount: str, files: dict[str, bytes]) -> Shipped:
    """One mount (``<identity hex>/package.oafx`` with ``*.sig`` and ``*.cert``) from its files,
    with every disagreement inside it recorded in ``faults``."""
    out = Shipped(mount=mount)
    if not _HEX64.fullmatch(mount):
        out.faults.append("its directory is not named for an identity (64 hex)")
    try:
        tree = archive_tree(files["package.oafx"])
        out.identity = tree_identity(tree)
        manifest = json.loads(tree[MANIFEST_FILE][1].decode("utf-8"))
        out.name, out.version = str(manifest["name"]), str(manifest["version"])
        arches = manifest["architectures"]
        if not isinstance(arches, list) or len(arches) != 1:
            raise ValueError("a manifest naming other than one architecture")
        out.arch = str(arches[0])
    except KeyError as exc:
        out.faults.append(f"its archive lacks {exc.args[0]}")
        return out
    except (ValueError, tarfile.TarError, UnicodeError, EOFError, OSError, zlib.error) as exc:
        # OSError covers gzip.BadGzipFile: a corrupt stream is a fault of the mount, not a crash.
        out.faults.append(f"its archive cannot be read: {exc}")
        return out
    if out.name not in PLATFORM_PACKAGES:
        out.faults.append(f"it holds {out.name!r}, not a platform package")
    if out.identity.removeprefix("sha256:") != mount:
        out.faults.append(f"its archive's identity is {out.identity}, not its directory's name")
    sigs = sorted(n for n in files if n.endswith(".sig"))
    certs = sorted(n for n in files if n.endswith(".cert"))
    if not sigs or not certs:
        out.faults.append("it carries no signature or no certificate")
    cert_keys: set[str] = set()
    for name in certs:
        try:
            payload, keyids = _envelope(files[name], CERTIFICATE_PAYLOAD_TYPE)
            key = base64.b64decode(payload["root_public_key"], validate=True)
            if len(key) != 32:
                raise ValueError("a root public key that is not 32 bytes")
        except (ValueError, KeyError, TypeError, UnicodeError) as exc:
            out.faults.append(f"{name} cannot be read: {exc}")
            continue
        root = "sha256:" + hashlib.sha256(key).hexdigest()
        if keyids != [root]:
            out.faults.append(f"{name} names root {root} but is keyed {', '.join(keyids)}")
        if payload.get("publisher") != PLATFORM_PUBLISHER:
            out.faults.append(f"{name} certifies publisher {payload.get('publisher')!r}")
        out.roots.add(root)
        cert_keys.add(str(payload.get("key_id")))
    for name in sigs:
        try:
            payload, keyids = _envelope(files[name], PACKAGE_PAYLOAD_TYPE)
        except (ValueError, TypeError, UnicodeError) as exc:
            out.faults.append(f"{name} cannot be read: {exc}")
            continue
        said = (payload.get("identity"), payload.get("package"), payload.get("version"))
        if said != (out.identity, out.name, out.version):
            out.faults.append(
                f"{name} signs {said[1]} {said[2]} {said[0]}, not the archive's "
                f"{out.name} {out.version} {out.identity}"
            )
        if not set(keyids) <= cert_keys:
            out.faults.append(f"{name} is keyed {', '.join(keyids)}, which no certificate names")
    return out


def split_mounts(tar_bytes: bytes) -> dict[str, dict[str, bytes]]:
    """``{mount path: {file: bytes}}`` from ``docker cp``'s tar of the packages directory. Every
    ``package.oafx`` is a mount, at whatever depth (``platform_mounts`` uses ``rglob``), keyed by
    its directory's whole path, so two mounts with one directory name stay two. A regular file that
    belongs to no mount is ignored, as the installer ignores it (the ``.gitkeep`` of an empty
    build). Any entry but a directory or a plain regular file -- a symlink, a hard link -- is
    ``NotRun``: the installer would read through it and this check would not."""
    by_dir: dict[str, dict[str, bytes]] = {}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tar:
        for m in tar:
            if m.isdir():
                continue
            if m.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
                raise NotRun(f"the image's packages directory holds a link or special file "
                             f"({m.name}); this check reads regular files only")
            parent, _, base = m.name.rpartition("/")
            data = tar.extractfile(m)
            by_dir.setdefault(parent, {})[base] = data.read() if data else b""
    return {parent: files for parent, files in by_dir.items() if "package.oafx" in files}


# ------------------------------------------------------------------------------- the verdict


def short(commit: str) -> str:
    return commit[:7]


def evaluate(fingerprint: str, box_commit: str, shipped: list[Shipped],
             produced: Produced | None, verified: dict[str, dict] | None = None) -> list[str]:
    """Every line of the verdict: the faults of the mounts themselves, then one line per rule.
    ``produced`` and ``verified`` (the image verifier's answer per mount path) are ``None`` only
    when ``shipped`` is empty (nothing to compare)."""
    lines: list[str] = []
    unset = fingerprint == UNSET_ROOT
    verified = verified or {}
    #: Mounts the installer's verifier refused at the signature step, for rule 3.
    unverified: dict[str, str] = {}
    for s in shipped:
        answer = verified.get(s.path)
        if not isinstance(answer, dict):
            s.faults.append("the api image's verifier gave no answer for it")
        elif answer.get("stage") == "extract":
            s.faults.append(f"the installer's extractor refuses it ({answer.get('code')}), under "
                            "the kernel's DEFAULT_LIMITS")
        elif not answer.get("ok"):
            if unset:
                s.faults.append(f"its signature does not verify against the root its certificate "
                                f"names ({answer.get('code')})")
            else:
                unverified[s.path] = str(answer.get("code"))
        elif answer.get("identity") != s.identity:
            s.faults.append(f"the verifier's identity {answer.get('identity')} is not the "
                            f"archive's {s.identity}")
    for path in sorted(set(verified) - {s.path for s in shipped}):
        lines.append(f"FAIL image package {path[:12]}: the verifier found a mount this check "
                     "did not read")
    for s in shipped:
        for fault in s.faults:
            lines.append(f"FAIL image package {s.mount[:12]}: {fault}")
    names = sorted(s.name for s in shipped if s.name)
    repeated = sorted({n for n in names if names.count(n) > 1})
    for n in repeated:
        lines.append(f"FAIL image package {n}: the image carries it more than once")
    carried = ", ".join(f"{s.name} {s.version}" for s in sorted(shipped, key=lambda s: s.name))

    # Rule 1.
    if unset:
        lines.append("PASS rule 1: not applicable, platform_root_fingerprint is unset (all zeros), "
                     "so the installer installs nothing by design")
    else:
        missing = [p for p in PLATFORM_PACKAGES if p not in names]
        if len(missing) == len(PLATFORM_PACKAGES):
            lines.append(f"FAIL rule 1: platform_root_fingerprint is set ({fingerprint}) but the "
                         f"pinned oaf-api image carries no platform package under {PACKAGES_DIR}/; "
                         "the installer would install nothing and the assistant stays "
                         "platform.unavailable")
        elif missing:
            lines.append(f"FAIL rule 1: platform_root_fingerprint is set but the pinned oaf-api "
                         f"image carries no {', '.join(missing)} (it carries {carried})")
        else:
            lines.append(f"PASS rule 1: the fingerprint is set and the image carries {carried}")

    # Rule 2.
    if not shipped:
        lines.append("PASS rule 2: compared nothing, the pinned oaf-api image carries no platform "
                     "package")
    elif produced is None:
        lines.append("FAIL rule 2: the image carries packages and no identity was produced")
    elif produced.commit != box_commit:
        lines.append(f"FAIL rule 2: the engines-minimal image installs oaf-box "
                     f"{produced.commit or 'at an unknown commit'}, but release.yaml pins box "
                     f"{box_commit}; the box would not run the pinned code")
    else:
        bad, good = [], []
        for s in sorted(shipped, key=lambda s: s.name):
            if not s.identity or not s.name or s.faults:
                continue  # already a FAIL above; its identity says nothing
            want = produced.identities.get(f"{s.name} {s.version} {s.arch}")
            if want != s.identity:
                bad.append(f"{s.name} {s.version}: the image ships {s.identity} but box "
                           f"{short(box_commit)} produces {want or 'nothing'}")
            else:
                good.append(f"{s.name} {s.version} {s.identity}")
        if bad:
            lines.append("FAIL rule 2: " + "; ".join(bad)
                         + " (the box refuses a package that is not its own code: CodeMismatch)")
        elif good:
            lines.append(f"PASS rule 2: each identity is what box {short(box_commit)} produces: "
                         + "; ".join(good))
        else:
            lines.append("FAIL rule 2: no image package could be read, so nothing was compared")

    # Rule 3.
    if unset:
        roots = sorted({r for s in shipped for r in s.roots})
        lines.append("PASS rule 3: not applicable, platform_root_fingerprint is unset"
                     + (f" (the image's packages are signed by {', '.join(roots)})" if roots else ""))
    elif not shipped:
        # Rule 1 has already failed this case; failing it twice would make rule 1's planted
        # control unable to show that it, and only it, caught the fault.
        lines.append("PASS rule 3: compared nothing, the image carries no certificate to read "
                     "(rule 1 decides this case)")
    else:
        bad = []
        for s in sorted(shipped, key=lambda s: s.name):
            label = s.name or s.mount[:12]
            if s.roots != {fingerprint}:
                bad.append(f"{label} is signed by {', '.join(sorted(s.roots)) or 'no readable root'}")
            elif s.path in unverified:
                bad.append(f"{label} names the pinned root but does not verify against it with the "
                           f"installer's verifier ({unverified[s.path]})")
        if bad:
            lines.append(f"FAIL rule 3: release.yaml pins root {fingerprint}, but "
                         + "; ".join(bad))
        else:
            lines.append(f"PASS rule 3: every package verifies, with the installer's verifier, "
                         f"against the pinned root {fingerprint}")
    return lines


# ------------------------------------------------------------------------------- docker reads


def _docker(args: list[str], *, stdin: bytes | None = None) -> bytes:
    try:
        done = subprocess.run(["docker", *args], input=stdin, capture_output=True,
                              timeout=DOCKER_TIMEOUT, check=False)
    except FileNotFoundError:
        raise NotRun("docker not found") from None
    except subprocess.TimeoutExpired:
        raise NotRun(f"docker {args[0]} did not finish within {DOCKER_TIMEOUT}s") from None
    if done.returncode != 0:
        err = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise NotRun(f"docker {args[0]} exited {done.returncode}: {err[-1] if err else ''}")
    return done.stdout


def read_image_packages(image: str) -> list[Shipped]:
    """The mounts under ``PACKAGES_DIR`` of ``image``, copied out of a created container that is
    never started, then removed."""
    cid = _docker(["create", "--network", "none", image]).decode().strip()
    try:
        raw = _docker(["cp", f"{cid}:{PACKAGES_DIR}", "-"])
    finally:
        try:
            _docker(["rm", "-f", cid])
        except NotRun:
            pass
    try:
        mounts = split_mounts(raw)
    except tarfile.TarError as exc:
        raise NotRun(f"the packages directory's copy is not a tar archive: {exc}") from None
    out = []
    for key, files in sorted(mounts.items()):
        shipped = read_mount(key.rsplit("/", 1)[-1], files)
        # docker cp names the copied directory itself first: platform-packages/<path>.
        shipped.path = key.split("/", 1)[1] if "/" in key else "."
        out.append(shipped)
    return out


def verify(api_image: str, fingerprint: str, shipped: list[Shipped]) -> dict[str, dict]:
    """The installer's verdict on each mount, from inside the pinned api image (``VERIFIER``),
    against the pinned root -- or, while the fingerprint is unset, against the one root each
    mount's certificate names, which still proves its signatures are intact."""
    if fingerprint != UNSET_ROOT:
        roots = {"*": fingerprint}
    else:
        roots = {s.path: next(iter(s.roots)) for s in shipped if len(s.roots) == 1}
    out = _docker(["run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges:true",
                   "--tmpfs", "/tmp:rw,nosuid,nodev,size=1100m", "--entrypoint", "python",
                   api_image, "-I", "-", json.dumps(roots), PACKAGES_DIR],
                  stdin=VERIFIER.encode())
    try:
        data = json.loads(out.decode("utf-8").strip().splitlines()[-1])
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data
    except (ValueError, IndexError) as exc:
        raise NotRun(f"the api image's verifier printed no verdict: {exc}") from None


def produce(engine_image: str, shipped: list[Shipped]) -> Produced:
    """The identities the engines image's oaf-box build gives for each shipped package."""
    want = sorted({(s.name, s.version, s.arch) for s in shipped
                   if s.name in PLATFORM_PACKAGES and s.version and s.arch})
    out = _docker(["run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges:true",
                   "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m", "--entrypoint", "python",
                   engine_image, "-I", "-", json.dumps(want)], stdin=PRODUCER.encode())
    try:
        data = json.loads(out.decode("utf-8").strip().splitlines()[-1])
        commit = data.get("commit")
        if commit is not None and not _COMMIT.fullmatch(str(commit)):
            commit = None
        return Produced(commit, {str(k): str(v) for k, v in data["identities"].items()})
    except (ValueError, KeyError, IndexError, AttributeError) as exc:
        raise NotRun(f"the engines image's producer printed no identities: {exc}") from None


# ------------------------------------------------------------------------------------- main


def pins(manifest: dict) -> tuple[str, str, str, str]:
    """``(fingerprint, api image, engines image, box commit)``, or ``NotRun`` naming the gap."""
    pieces = manifest.get("pieces") or {}
    fingerprint = manifest.get("platform_root_fingerprint")
    gaps = []
    if not fingerprint or not _FINGERPRINT.fullmatch(fingerprint):
        gaps.append("no platform_root_fingerprint")
    for piece, fieldname in ((API_PIECE, "image"), (ENGINE_PIECE, "image"), (BOX_PIECE, "commit")):
        if not pieces.get(piece, {}).get(fieldname):
            gaps.append(f"no {piece} {fieldname}")
    if gaps:
        raise NotRun(f"release.yaml names {', '.join(gaps)}")
    return (fingerprint, pieces[API_PIECE]["image"], pieces[ENGINE_PIECE]["image"],
            pieces[BOX_PIECE]["commit"])


def main(argv: list[str]) -> int:
    api_override = None
    if len(argv) == 3 and argv[1] == "--api-image":
        api_override = argv[2]
        argv = argv[:1]
    if len(argv) != 1:
        print("usage: check_platform_packages.py release.yaml [--api-image <ref>]",
              file=sys.stderr)
        return 2
    try:
        manifest = parse_manifest(Path(argv[0]).read_text())
        fingerprint, api_image, engine_image, box_commit = pins(manifest)
        api_image = api_override or api_image
        shipped = read_image_packages(api_image)
        produced = produce(engine_image, shipped) if shipped else None
        verified = verify(api_image, fingerprint, shipped) if shipped else None
    except (ManifestError, OSError) as exc:
        print(f"NOT RUN {argv[0]}: {exc}")
        return 2
    except NotRun as exc:
        print(f"NOT RUN {exc}")
        return 2
    lines = evaluate(fingerprint, box_commit, shipped, produced, verified)
    print(f"api image {api_image}; box {box_commit}; engines {engine_image.rsplit('@', 1)[-1][:19]}...")
    for line in lines:
        print(line)
    failed = [ln for ln in lines if not ln.startswith("PASS ")]
    if failed:
        print(f"FAIL platform packages: {len(failed)} line(s) above failed")
        return 1
    print("PASS platform packages: the image's packages, the box pin and the root agree")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
