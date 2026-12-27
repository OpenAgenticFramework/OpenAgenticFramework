# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""One oaf-kernel major per release (ADR 0021 point 2). Usage:

    python3 -I scripts/check_kernel_major.py release.yaml [<oaf-kernel checkout>]

Fails when the pieces that carry a kernel version were built against different majors; warns when
only the minors differ, and when pieces of one minor were built against different kernel trees.
Pieces with ``kernel: none`` have no kernel dependency and are not counted. A manifest in which no
piece names a kernel fails too: there would be nothing to check.

A piece's ``kernel:`` is ``X.Y.Z`` (built against the tag vX.Y.Z) or ``X.Y.Z+<commit>`` (built
against that commit, whose highest ancestor tag is vX.Y.Z; OpenAgenticFramework#201). Majors and
minors are read from the tag part. Without a checkout that part is taken on trust, and the check
cannot tell whether it is true.

**With a checkout** (full history and tags, as the CI `dependents` job fetches it) every value is
verified against the kernel's git history, so a recorded kernel can be false and is caught:

- ``X.Y.Z``: the tag ``vX.Y.Z`` exists, by that exact name.
- ``X.Y.Z+<commit>``: the object is a commit (not a tag object naming one), ``vX.Y.Z`` is an ancestor of it (or is it), and no tag
  with a higher version is also an ancestor. A tag part that is too low (a newer tag is already
  in the tree) or too high (the commit predates it) fails.

What it still cannot verify, and why: that a bare ``X.Y.Z`` image was built exactly at the tag and
not at a later commit that still declares that version. Only the image knows; the propose-release
workflow reads the commit from the image (``direct_url.json``) and writes the rev form.

Anything git cannot answer (a path that is not the top level of its own repository, a shallow
clone, an unknown commit) is a failure, never a pass. Standard library and the ``git`` binary only.
"""

import re
import subprocess
import sys
from pathlib import Path

# -I leaves the script's own directory off sys.path; the manifest parser lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import ManifestError, kernel_rev, kernel_tag, parse_manifest  # noqa: E402

TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")

#: Kernel files that pieces exchange over the wire, and the pieces on each side. Each listed piece
#: must be built against the same text of the file: one that only the producer knows lets it send
#: a value the others refuse. v2026.12.7 shipped the api and runner on a kernel with the keyless
#: provider route (injection kind "none", oaf-kernel#24) and the orchestrator on one without, so
#: every agent on an Ollama provider failed ``engine_spec_invalid`` at its claim.
SHARED_CONTRACTS = {
    "src/oaf_kernel/contracts/m04_providers.py": ("api", "runner", "orchestrator"),
    # OpenAgenticFramework#31: a workflow box refuses every step of an orchestrator whose
    # StepAssignment does not name the connection.
    "src/oaf_kernel/contracts/m09_orchestrator.py": ("orchestrator", "box-workflow"),
}


def _kernels(manifest: dict) -> dict[str, str]:
    return {
        name: piece["kernel"]
        for name, piece in manifest["pieces"].items()
        if piece["kernel"] != "none"
    }


def check(manifest: dict) -> tuple[list[str], list[str]]:
    """``(failures, warnings)``."""
    kernels = _kernels(manifest)
    if not kernels:
        return ["no piece names an oaf-kernel version"], []
    tags = {n: kernel_tag(k) for n, k in kernels.items()}
    majors = {t.split(".")[0] for t in tags.values()}
    minors = {".".join(t.split(".")[:2]) for t in tags.values()}
    listing = ", ".join(f"{n}={k}" for n, k in sorted(kernels.items()))
    if len(majors) > 1:
        return [f"pieces built against different oaf-kernel majors: {listing}"], []
    if len(minors) > 1:
        return [], [f"pieces built against different oaf-kernel minors: {listing}"]
    if len(set(kernels.values())) > 1:
        return [], [f"pieces built against different oaf-kernel trees of one minor: {listing}"]
    return [], []


class GitError(Exception):
    """git could not answer; the message says what was asked."""


def _git(checkout: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", "-C", str(checkout), *args], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"git {' '.join(args)}: {exc}") from exc


def _is_ancestor(checkout: Path, older: str, newer: str) -> bool:
    r = _git(checkout, "merge-base", "--is-ancestor", older, newer)
    if r.returncode not in (0, 1):
        raise GitError(f"git merge-base {older} {newer}: {r.stderr.strip()}")
    return r.returncode == 0


def verify(manifest: dict, checkout: Path) -> list[str]:
    """Failures from checking every kernel value against an oaf-kernel checkout."""
    # git searches parent directories, so a missing or empty checkout inside another repository
    # would silently answer from that repository's history. The checkout must be its own top level.
    r = _git(checkout, "rev-parse", "--show-toplevel")
    if r.returncode != 0 or Path(r.stdout.strip()).resolve() != checkout.resolve():
        raise GitError(f"kernel checkout missing: {checkout} is not the top level of a git repository")
    r = _git(checkout, "rev-parse", "--is-shallow-repository")
    if r.returncode != 0:
        raise GitError(f"{checkout} is not a git repository: {r.stderr.strip()}")
    if r.stdout.strip() != "false":
        raise GitError(f"{checkout} is a shallow clone; ancestry needs the full history and tags")
    r = _git(checkout, "tag", "-l", "v*")
    if r.returncode != 0:
        raise GitError(f"git tag -l: {r.stderr.strip()}")
    versions = {
        tuple(int(g) for g in m.groups()): t
        for t in r.stdout.split()
        if (m := TAG.fullmatch(t))
    }
    if not versions:
        raise GitError(f"{checkout} has no vX.Y.Z tags; fetch them before checking")
    names = set(versions.values())
    failures = []
    for name, value in sorted(_kernels(manifest).items()):
        tag = "v" + kernel_tag(value)
        key = tuple(int(p) for p in kernel_tag(value).split("."))
        # The exact tag name as written, never a numeric equivalent of it.
        if tag not in names:
            failures.append(f"{name}: kernel {value} names {tag}, which is not an oaf-kernel tag")
            continue
        rev = kernel_rev(value)
        if rev is None:
            continue
        # The object itself must be a commit: `^{commit}` would peel an annotated tag's id to the
        # commit it names, letting a tag object stand in for the commit the image was built at.
        if _git(checkout, "cat-file", "-t", rev).stdout.strip() != "commit":
            failures.append(f"{name}: kernel {value}: {rev} is not a commit in oaf-kernel")
            continue
        if not _is_ancestor(checkout, tag, rev):
            failures.append(f"{name}: kernel {value}: {rev} does not descend from {tag}")
            continue
        newer = sorted(t for k, t in versions.items() if k > key and _is_ancestor(checkout, t, rev))
        if newer:
            failures.append(
                f"{name}: kernel {value}: {rev} also descends from {', '.join(newer)}; "
                f"the tag part must be the highest tag it descends from"
            )
    return failures + _shared_contract_failures(manifest, checkout)


def _shared_contract_failures(manifest: dict, checkout: Path) -> list[str]:
    """Pieces that exchange one kernel file must see the same text of it (SHARED_CONTRACTS).

    Compared only when two or more of the pieces carry a kernel. A kernel without the file counts
    as one more text, and when none of them has it the check fails: a renamed file must not turn
    this into a guard that compares nothing."""
    kernels = _kernels(manifest)
    failures = []
    for path, pieces in SHARED_CONTRACTS.items():
        present = [n for n in pieces if n in kernels]
        if len(present) < 2:
            continue
        blobs: dict[str, list[str]] = {}
        for name in present:
            tree = kernel_rev(kernels[name]) or "v" + kernel_tag(kernels[name])
            r = _git(checkout, "rev-parse", "--verify", "--quiet", f"{tree}:{path}")
            blobs.setdefault(r.stdout.strip() if r.returncode == 0 else "", []).append(name)
        if list(blobs) == [""]:
            failures.append(f"no kernel of {', '.join(present)} has {path}; update SHARED_CONTRACTS")
        elif len(blobs) > 1:
            groups = "; ".join(
                ", ".join(f"{n}={kernels[n]}" for n in names)
                + (" (without the file)" if blob == "" else "")
                for blob, names in blobs.items()
            )
            failures.append(
                f"pieces that exchange {path} were built against different texts of it: {groups}"
            )
    return failures


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2):
        print("usage: check_kernel_major.py release.yaml [<oaf-kernel checkout>]", file=sys.stderr)
        return 2
    try:
        manifest = parse_manifest(Path(argv[0]).read_text())
    except (ManifestError, OSError) as exc:
        print(f"FAIL {argv[0]}: {exc}")
        return 1
    failures, warnings = check(manifest)
    if len(argv) == 2:
        try:
            failures += verify(manifest, Path(argv[1]))
        except GitError as exc:
            failures.append(f"cannot verify the kernel values against {argv[1]}: {exc}")
    for w in warnings:
        print(f"WARN {w}")
    for f in failures:
        print(f"FAIL {f}")
    if not failures:
        print("PASS one oaf-kernel major across the release"
              + (", every kernel value verified against oaf-kernel's history" if len(argv) == 2 else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
