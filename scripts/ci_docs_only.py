# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Decide whether a change is documentation-only, so CI can skip the heavy compose jobs (#351).

Usage:
    python3 -I scripts/ci_docs_only.py <base> <head>

Prints one line per changed path (`light` or `heavy`, with the reason), then `docs_only=true` or
`docs_only=false`, and appends the same `docs_only=` line to $GITHUB_OUTPUT when it is set. It
always exits 0: the answer is the output, and any doubt is `false`.

A path is light by EXTENSION: a `*.md` file, or a `*.svg` or `*.png` file under `docs/`, and none
of the paths below. Any other file type is heavy wherever it is, including under `docs/` (a YAML,
JSON or script there may be something a check or the install reads). A change is
documentation-only when it has at least one path and every path is light.

**Which copy of this script runs.** CI never runs the pull request's own copy: the `changes` job
takes this file from the trusted base revision (`git show <base>:scripts/ci_docs_only.py`), so a
pull request cannot edit the classifier to skip its own heavy jobs. A base with no copy of the
script answers `false`.

**Fail safe toward running.** Every way of not knowing answers `false`, which runs the heavy jobs:
an all-zero base (a new branch or a first push), a base or head git cannot find, a failed diff, an
empty diff, and any exception. A wrong `false` costs one heavy run; a wrong `true` merges an
untested change.

What stays heavy although it is documentation, and why -- every entry is a path that a check in
this repository reads, found by searching scripts/ and tests/ for `docs`:

- `docs/overview/README.md` -- the walkthrough, check 8 of check_contracts.py.
- `docs/operations/` -- exit_checks.py (operator guide), check_dashboards.py, and the release
  manifest unit tests (runner-check.md).

Deliberately LIGHT although checks read them: `docs/architecture/contracts/` and
`docs/architecture/rulings.md`. They are read only by the contract checks (check_contracts.py,
plant_faults.py, check_dashboards.py) and the unit suite, which are light jobs and always run, and
by nothing the four compose jobs start. So a contract-only pull request skips the compose jobs and
is still fully checked (#351, maintainers' ruling).

And a `*.md` outside `docs/` stays heavy under `.github/`, `scripts/`, `tests/`, `e2e/` and
`factory/`, where a markdown file may be a fixture, a template or something a script reads.

Paths and extensions are compared case-sensitively and a `.MD` or `.PNG` file is heavy: git paths are case-sensitive and
an unexpected spelling is a reason to run, not to skip. Renames are split into their two paths
(`--no-renames`), so moving a heavy file into `docs/` is still heavy.
"""

import os
import re
import subprocess
import sys

HEAVY_DOCS = (
    "docs/overview/README.md",
    "docs/operations/",
)

DOCS_IMAGE_EXTS = (".svg", ".png")

HEAVY_MD_DIRS = (".github/", "scripts/", "tests/", "e2e/", "factory/")

_ZERO = re.compile(r"^0+$")
_SHA = re.compile(r"^[0-9a-f]{7,64}$")


def classify(path: str) -> tuple[bool, str]:
    """(light, reason) for one changed path."""
    for heavy in HEAVY_DOCS:
        if path == heavy or (heavy.endswith("/") and path.startswith(heavy)):
            return False, f"read by a check ({heavy})"
    if path.startswith("docs/") and path.endswith(DOCS_IMAGE_EXTS):
        return True, "image under docs/"
    if path.endswith(".md"):
        for heavy in HEAVY_MD_DIRS:
            if path.startswith(heavy):
                return False, f"markdown under {heavy}"
        return True, "markdown file"
    return False, "not documentation"


def decide(paths: list[str]) -> tuple[bool, list[str]]:
    """(docs_only, report lines). An empty change is not documentation-only."""
    if not paths:
        return False, ["heavy  <no changed paths: cannot tell, so run>"]
    lines, light_all = [], True
    for path in paths:
        light, reason = classify(path)
        light_all = light_all and light
        lines.append(f"{'light' if light else 'heavy'}  {path}  ({reason})")
    return light_all, lines


def changed_paths(base: str, head: str) -> list[str] | None:
    """The paths changed from the merge base of base and head to head, or None when git cannot say."""
    if not (_SHA.match(base) and _SHA.match(head)) or _ZERO.match(base):
        return None
    r = subprocess.run(["git", "diff", "--no-renames", "--name-only", "-z", f"{base}...{head}"],
                       capture_output=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr.decode(errors="replace"))
        return None
    return [p for p in r.stdout.decode(errors="replace").split("\0") if p]


def main(argv: list[str]) -> int:
    docs_only = False
    try:
        if len(argv) != 3:
            print("usage: ci_docs_only.py <base> <head>", file=sys.stderr)
            print("heavy  <bad arguments: cannot tell, so run>")
        else:
            paths = changed_paths(argv[1], argv[2])
            if paths is None:
                print(f"heavy  <no usable range {argv[1]!r}...{argv[2]!r}: cannot tell, so run>")
            else:
                docs_only, lines = decide(paths)
                print("\n".join(lines))
    except Exception as exc:  # any doubt runs the heavy jobs
        print(f"heavy  <error: {exc!r}: cannot tell, so run>")
        docs_only = False
    line = f"docs_only={'true' if docs_only else 'false'}"
    print(line)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
