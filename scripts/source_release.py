# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Write the release file of a from-source build: every platform image this host built, by the
digest a local registry answered for it, and the signing root this host made.

Used by scripts/build_from_source.sh, which builds the images; see docs/operations/install.md,
"Build everything from source". Usage, from the repository root:

    python3 -I scripts/source_release.py --release release.yaml --out DIR \\
        --root sha256:<64 hex> --engines-descriptor PATH PIECE=IMAGE@REPO_DIR ...

``PIECE`` is a release piece, ``IMAGE`` the pinned reference the build pushed
(``<name>@sha256:<64 hex>``), and ``REPO_DIR`` the checkout it was built from. A library piece
(``box``) ships no image and is given as ``box=@REPO_DIR``. For each piece this reads, from the
checkout and never from the committed release:

* ``commit``: the checkout's ``HEAD``;
* ``version``: ``X.Y.Z+<first 7 hex of the commit>``, X.Y.Z from ``pyproject.toml`` or
  ``package.json``;
* ``kernel``: ``X.Y.Z+<commit>`` of the oaf-kernel ``uv.lock`` pins (``none`` without one).

Pieces this build does not make are copied from ``--release`` only when they are named in
``KEPT_UNBUILT`` (``postgres``, ``runner-check``, ``caddy``, pinned there by digest); any other
piece of that release that was not built is left out, so no PLATFORM image in the result is one
this host did not build. ``api`` keeps that release's ``entry_points``.

``postgres`` is ours now (``OpenAgenticFramework/oaf-postgres``) and is still kept rather than
built: this script builds the platform repositories and that one is not among them, so a
from-source install pulls the published database image. That is one organization image a
from-source build did not make, which is why the rule above is about platform images rather than
about the registry an image came from.

``DIR`` receives ``release.yaml`` and ``engines.json`` (the oaf-engines descriptor with the built
engine image's digest written in, as oaf-engines' images workflow writes it). The result is read
back with gen_compose.py's own loader before this exits 0, so a file it writes is one the
generator accepts. The committed release.yaml and compose.yaml are never written.
"""

import argparse
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_compose  # noqa: E402

#: Pieces copied from the committed release rather than built here, pinned there by digest.
#: `runner-check` and `caddy` are public third-party images. `postgres` is ours, built in
#: OpenAgenticFramework/oaf-postgres, and is kept for the same reason: this script builds the
#: platform repositories and oaf-postgres is not one of them.
KEPT_UNBUILT = ("postgres", "runner-check", "caddy")
#: Fields of the committed release kept for a built piece (everything else is read from source).
KEPT_FIELDS = ("entry_points",)


class SourceError(Exception):
    pass


def _commit(repo: Path) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    commit = out.stdout.strip()
    if out.returncode != 0 or not gen_compose.COMMIT.fullmatch(commit):
        raise SourceError(f"{repo}: not a git checkout with a commit ({out.stderr.strip()})")
    return commit


def _package_version(repo: Path) -> str:
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        return tomllib.loads(pyproject.read_text())["project"]["version"]
    package = repo / "package.json"
    if package.is_file():
        return json.loads(package.read_text())["version"]
    raise SourceError(f"{repo}: neither pyproject.toml nor package.json names a version")


def kernel_of(repo: Path) -> str:
    """``X.Y.Z+<commit>`` of the oaf-kernel the checkout's uv.lock pins, or ``none``."""
    lock = repo / "uv.lock"
    if not lock.is_file():
        return "none"
    found = [p for p in tomllib.loads(lock.read_text()).get("package", [])
             if p.get("name") == "oaf-kernel"]
    if not found:
        return "none"
    if len(found) != 1:
        raise SourceError(f"{lock}: {len(found)} oaf-kernel entries; expected one")
    git = found[0].get("source", {}).get("git", "")
    rev = git.rsplit("#", 1)[-1] if "#" in git else ""
    if not gen_compose.COMMIT.fullmatch(rev):
        raise SourceError(f"{lock}: oaf-kernel is not pinned to a git commit ({git!r})")
    return f"{found[0]['version']}+{rev}"


def piece_fields(image: str, repo: Path) -> dict[str, str]:
    commit = _commit(repo)
    fields = {"version": f"{_package_version(repo)}+{commit[:7]}", "commit": commit}
    if image:
        fields["image"] = image
    fields["kernel"] = kernel_of(repo)
    return fields


def engines_descriptor(source_text: str, manifest: dict) -> str:
    """The descriptor with each built engine's digest written in; engines not built are dropped."""
    data = json.loads(source_text)
    digests = {
        engine_id: gen_compose._digest_of(manifest["pieces"][piece]["image"])
        for piece, engine_id in gen_compose.ENGINE_PIECES.items()
        if piece in manifest["pieces"]
    }
    data["engines"] = [
        {**e, "image_digest": digests[e["engine_id"]]}
        for e in data["engines"] if e.get("engine_id") in digests
    ]
    return json.dumps(data, indent=2) + "\n"


def render(manifest: dict) -> str:
    lines = [
        "# A from-source build (scripts/build_from_source.sh): every platform image was built on",
        "# this host from the commits below and pushed to a local registry; each digest is the one",
        "# that registry answered. platform_root_fingerprint is this host's own signing root.",
        "# Generated by scripts/source_release.py; not a published release.",
        f"release: {manifest['release']}",
    ]
    if "kernel_floor" in manifest:
        lines.append(f"kernel_floor: {manifest['kernel_floor']}")
    lines.append(f"platform_root_fingerprint: {manifest['platform_root_fingerprint']}")
    lines.append("pieces:")
    for name, fields in manifest["pieces"].items():
        lines.append(f"  {name}:")
        for key in ("version", "commit", "image", "kernel", "entry_points"):
            if key in fields:
                lines.append(f"    {key}: {fields[key]}")
    return "\n".join(lines) + "\n"


def build_manifest(committed: dict, root: str, built: dict[str, dict[str, str]]) -> dict:
    unknown = sorted(set(built) - set(committed["pieces"]))
    if unknown:
        raise SourceError(f"pieces the committed release does not have: {', '.join(unknown)}")
    pieces = {}
    for name, fields in committed["pieces"].items():
        if name in built:
            pieces[name] = {**built[name], **{k: fields[k] for k in KEPT_FIELDS if k in fields}}
        elif name in KEPT_UNBUILT:
            pieces[name] = dict(fields)
    manifest = {"release": f"{committed['release']}+source", "pieces": pieces,
                "platform_root_fingerprint": root}
    if "kernel_floor" in committed:
        manifest["kernel_floor"] = committed["kernel_floor"]
    return manifest


def _parse_built(specs: list[str]) -> dict[str, dict[str, str]]:
    built = {}
    for spec in specs:
        m = re.fullmatch(r"([a-z][a-z0-9-]*)=([^@]*(?:@sha256:[0-9a-f]{64})?)@(.+)", spec)
        if not m:
            raise SourceError(f"expected PIECE=IMAGE@REPO_DIR, got {spec!r}")
        name, image, repo = m.groups()
        if name in built:
            raise SourceError(f"piece {name} given twice")
        built[name] = piece_fields(image, Path(repo))
    return built


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--release", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--engines-descriptor", required=True)
    ap.add_argument("built", nargs="+")
    args = ap.parse_args(argv)
    try:
        if not gen_compose.FINGERPRINT.fullmatch(args.root):
            raise SourceError(f"--root {args.root!r} is not sha256:<64 hex>")
        committed = gen_compose.parse_manifest(Path(args.release).read_text())
        manifest = build_manifest(committed, args.root, _parse_built(args.built))
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "release.yaml").write_text(render(manifest))
        (out / gen_compose.ENGINES_FILE).write_text(
            engines_descriptor(Path(args.engines_descriptor).read_text(), manifest))
        gen_compose.load(str(out / "release.yaml"))
    except (SourceError, gen_compose.ManifestError, OSError, KeyError, ValueError) as exc:
        print(f"source_release: {exc}", file=sys.stderr)
        return 1
    print(out / "release.yaml")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
