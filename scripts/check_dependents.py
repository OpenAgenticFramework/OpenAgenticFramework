# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The kernel's dependents list equals the release (ADR 0021 point 6). Usage:

    python3 -I scripts/check_dependents.py release.yaml <oaf-kernel checkout>

`oaf-kernel`'s `dependents.yaml` names every repository whose contract tests a kernel change runs.
This check fails unless **every** repository behind a piece of `release.yaml` that carries an
`oaf-kernel` version is in that list: a released piece built against the kernel that the kernel
would not test.

**It does not require the converse, and that is deliberate** (OpenAgenticFramework#261).
`dependents.yaml` may name a repository that no released piece is built from, because a repository
pins the kernel -- and so needs its contract tests run before a kernel tag -- from the moment it
depends on it, which can be long before it ships anything. The two files answer two different
questions: the kernel's list is *does this repository pin the kernel*, and `release.yaml` is *does
this repository ship a released piece*. `oaf-box` is the first repository to satisfy the first and
not the second, and an equality check made that state illegal when it is simply early.

What the one-directional rule gives up, rather than waving it past: a repository listed with no
released piece is no longer an error, at the cost of one contract run at tag time for something that
ships nothing. Requiring equality cost either a red `main` or deleting a true entry from the
kernel's list -- which would lose exactly the gate coverage that list exists to provide.

A piece's repository is read from its image, `ghcr.io/openagenticframework/<repository>@sha256:...`,
except for the images a repository publishes under another name, which `IMAGE_REPOSITORY` lists,
and a library piece (no image; `gen_compose.LIBRARY_PIECES`), whose repository that map names.
A piece that carries a kernel version but whose image is not an organization image fails: its
repository cannot be named, so it cannot be compared. Pieces with `kernel: none` are not counted.

Anything the check cannot read (a missing file, a line outside the schema) is a failure, never a
pass. Standard library only, so it runs with a bare `python3 -I`.
"""

import re
import sys
from pathlib import Path

# -I leaves the script's own directory off sys.path; the manifest parser lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import LIBRARY_PIECES, ManifestError, parse_manifest  # noqa: E402

ORG_IMAGE = re.compile(
    r"ghcr\.io/openagenticframework/(?P<repo>[a-z0-9][a-z0-9._-]*)(:[^@]+)?@sha256:[0-9a-f]{64}"
)
# Images whose name is not their repository's. oaf-engines publishes one image per engine,
# `oaf-engines-<engine>` (its images.yml), so the box image of the minimal engine comes from the
# repository `oaf-engines`, and that is the name dependents.yaml would carry. Written out, one
# image per line: a pattern would also rename an image nobody has decided about.
IMAGE_REPOSITORY = {
    "oaf-engines-minimal": "oaf-engines",
    "oaf-engines-engine-a": "oaf-engines",
    "oaf-box-diagnostic": "oaf-box",
    # oaf-box's workflow box image, published by its release workflow (box-workflow piece).
    "oaf-workflow": "oaf-box",
}
# The schema oaf-kernel's tests/test_dependents.py enforces: {dependents: [{repo, workflow}]}.
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
WORKFLOW_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.ya?ml")


class CheckError(Exception):
    """An input could not be read as its schema says; the message names where."""


def _strip_comment(line: str) -> str:
    m = re.search(r"(^|\s)#", line)
    return (line[: m.start()] if m else line).rstrip()


def parse_dependents(text: str) -> list[str]:
    """The repositories of a `dependents.yaml`, in file order, or ``CheckError``.

    Accepts only the block form the kernel's file uses: a `dependents:` line, then entries of
    exactly `- repo: <name>` and `workflow: <file>`, plain scalars, indented two and four spaces.
    """
    repos: list[str] = []
    seen_top = False
    entry: dict[str, str] | None = None

    def close(n: int) -> None:
        if entry is not None and set(entry) != {"repo", "workflow"}:
            raise CheckError(f"line {n}: entry {entry!r} needs exactly repo and workflow")

    for n, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw:
            raise CheckError(f"line {n}: tab character")
        line = _strip_comment(raw)
        if not line.strip():
            continue
        if line == "dependents:":
            if seen_top:
                raise CheckError(f"line {n}: dependents given twice")
            seen_top = True
            continue
        if not seen_top:
            raise CheckError(f"line {n}: expected 'dependents:', got {raw.strip()!r}")
        m = re.fullmatch(r"(  - |    )([a-z]+): ([^\s'\"\[\]{}&*!|>]+)", line)
        if not m:
            raise CheckError(f"line {n}: not an entry line of the schema: {raw.strip()!r}")
        lead, key, value = m.groups()
        if lead == "  - ":
            close(n)
            entry = {}
        elif entry is None:
            raise CheckError(f"line {n}: field outside an entry")
        if key in entry:
            raise CheckError(f"line {n}: {key} given twice in one entry")
        if key == "repo":
            if not REPO_NAME.fullmatch(value):
                raise CheckError(f"line {n}: bad repository name {value!r}")
            repos.append(value)
        elif key == "workflow":
            if not WORKFLOW_FILE.fullmatch(value):
                raise CheckError(f"line {n}: bad workflow file name {value!r}")
        else:
            raise CheckError(f"line {n}: unknown field {key!r}")
        entry[key] = value
    close(len(text.splitlines()))
    if not seen_top:
        raise CheckError("no 'dependents:' line")
    if not repos:
        raise CheckError("the dependents list is empty")
    repeated = sorted({r for r in repos if repos.count(r) > 1})
    if repeated:
        raise CheckError(f"repository listed more than once: {', '.join(repeated)}")
    return repos


def release_repositories(manifest: dict) -> dict[str, list[str]]:
    """``{repository: [pieces]}`` for the pieces that carry a kernel version, or ``CheckError``."""
    repos: dict[str, list[str]] = {}
    for name, piece in sorted(manifest["pieces"].items()):
        if piece["kernel"] == "none":
            continue
        if name in LIBRARY_PIECES:
            # A library ships no image; its repository is named where the piece is declared.
            repos.setdefault(LIBRARY_PIECES[name], []).append(name)
            continue
        m = ORG_IMAGE.fullmatch(piece["image"])
        if not m:
            raise CheckError(
                f"piece {name} carries oaf-kernel {piece['kernel']} but its image "
                f"{piece['image']!r} is not ghcr.io/openagenticframework/<repository>; "
                "its repository cannot be named"
            )
        repo = IMAGE_REPOSITORY.get(m.group("repo"), m.group("repo"))
        repos.setdefault(repo, []).append(name)
    return repos


def compare(released: dict[str, list[str]], listed: list[str]) -> list[str]:
    """One failure line per released repository absent from ``listed``; empty when none is.

    **One direction only** -- see the module docstring. A repository in ``listed`` that no released
    piece is built from is legal, and is reported by name in ``main``'s pass line rather than
    passing in silence: the relaxation should be visible to whoever reads a green check.
    """
    return [
        f"{repo} (piece {', '.join(released[repo])}) carries an oaf-kernel version in "
        "release.yaml but is missing from dependents.yaml"
        for repo in sorted(set(released) - set(listed))
    ]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_dependents.py release.yaml <oaf-kernel checkout>", file=sys.stderr)
        return 2
    release_path, kernel_dir = Path(argv[0]), Path(argv[1])
    dependents_path = kernel_dir / "dependents.yaml"
    try:
        released = release_repositories(parse_manifest(release_path.read_text()))
    except (ManifestError, CheckError, OSError) as exc:
        print(f"FAIL {release_path}: {exc}")
        return 1
    # Equality used to make this unreachable: with no kernel piece, every listed repository was an
    # extra and the check failed. One-directional, an empty `released` compares against nothing and
    # passes vacuously -- a check that examined no pieces reads exactly like a check that examined
    # them all and was satisfied. The install is built on the kernel, so zero such pieces is a
    # manifest fault, not a quiet success.
    if not released:
        print(
            f"FAIL {release_path}: no piece carries an oaf-kernel version, so this check compared "
            "nothing; the install is built on the kernel and at least one piece must carry it"
        )
        return 1
    try:
        listed = parse_dependents(dependents_path.read_text())
    except (CheckError, OSError) as exc:
        print(f"FAIL {dependents_path}: {exc}")
        return 1
    failures = compare(released, listed)
    for f in failures:
        print(f"FAIL {f}")
    if failures:
        return 1
    # The listed-but-unreleased repositories are named, not merely tolerated. A reader of a green
    # check should be able to see which repositories are in that state, and the planted control in
    # ci.yml asserts this line -- a check that returned 0 while skipping the comparison entirely
    # would otherwise satisfy it.
    early = sorted(set(listed) - set(released))
    line = (
        "PASS every kernel piece of release.yaml has its repository in dependents.yaml: "
        f"{', '.join(sorted(released))}"
    )
    if early:
        line += f"; also listed, with no released piece: {', '.join(early)}"
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
