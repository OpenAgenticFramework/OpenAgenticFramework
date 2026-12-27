# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The oaf-kernel each pinned image installs is the one release.yaml declares. Usage:

    python3 -I scripts/check_image_kernels.py release.yaml      (needs docker and the pinned images)

``gen_compose.check_kernel_floor`` compares the declared ``kernel:`` with ``kernel_floor`` and never
opens an image, so a release that declares a kernel its image does not contain passes it. This
reads the version (and the git commit) installed in the image, with the reader propose_release.py
uses: the image is pulled and its files copied out, and its code never runs. It fails when the
image's kernel

- is older than ``kernel_floor``;
- is not the declared one: another commit, or, where no commit is declared, another version;
- cannot be read. That is a failure, never a pass.

With the same commit on both sides only the floor is compared: the tag part of ``X.Y.Z+<commit>``
is the highest tag that commit descends from, which can differ from the version the tree declares,
and check_kernel_major.py verifies it against the kernel's history.

A library piece (``box``) has no image, so its declared kernel is not checked here and the output
says so. ``kernel: none`` pieces are not read.
"""

import subprocess
import sys
from pathlib import Path

# -I leaves the script's own directory off sys.path; both imports live beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import ManifestError, _version_tuple, kernel_rev, kernel_tag, parse_manifest  # noqa: E402
from propose_release import VERSION, ProposeError, _kernel_value, org_repo, scan_image  # noqa: E402


def image_kernel(image: str) -> str | None:
    """``X.Y.Z`` or ``X.Y.Z+<commit>`` as installed in the pinned image, or None."""
    repo = org_repo(image)
    if not repo:
        raise ProposeError(f"{image} is not one of this organization's images")
    return _kernel_value(scan_image(repo, image.rsplit("@", 1)[1])[1])


def judge(name: str, declared: str, found: str | None, floor: str | None) -> list[str]:
    """What is wrong with the kernel ``found`` in the image of piece ``name``."""
    if not found or not VERSION.fullmatch(kernel_tag(found)):
        return [f"{name}: could not read an oaf-kernel version from the image (read {found!r}); "
                f"release.yaml declares {declared}"]
    failures = []
    if floor and _version_tuple(kernel_tag(found)) < _version_tuple(floor):
        failures.append(f"{name}: the image installs oaf-kernel {found}, older than kernel_floor {floor}; "
                        f"release.yaml declares {declared}")
    rev = kernel_rev(declared)
    same = kernel_rev(found) == rev if rev else kernel_tag(found) == declared
    if not same:
        failures.append(f"{name}: release.yaml declares oaf-kernel {declared}, the image installs {found}")
    return failures


def check(manifest: dict, read=image_kernel) -> tuple[list[str], list[str]]:
    """``(failures, notes)``; ``read(image)`` gives the kernel installed in it."""
    failures, notes, checked = [], [], 0
    for name, piece in manifest["pieces"].items():
        declared = piece["kernel"]
        if declared == "none":
            continue
        if not piece.get("image"):
            notes.append(f"NOT CHECKED {name}: it has no image; its kernel {declared} is only declared")
            continue
        checked += 1
        try:
            found = read(piece["image"])
        except (ProposeError, OSError, subprocess.SubprocessError, ValueError) as exc:
            failures.append(f"{name}: could not read the oaf-kernel in the image ({exc}); "
                            f"release.yaml declares {declared}")
            continue
        failures += judge(name, declared, found, manifest.get("kernel_floor"))
    if not checked:
        failures.append("no piece has both an image and an oaf-kernel version: nothing was checked")
    return failures, notes


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: check_image_kernels.py release.yaml", file=sys.stderr)
        return 2
    try:
        manifest = parse_manifest(Path(argv[0]).read_text())
    except (ManifestError, OSError) as exc:
        print(f"FAIL {argv[0]}: {exc}")
        return 1
    failures, notes = check(manifest)
    for line in notes:
        print(line)
    for f in failures:
        print(f"FAIL {f}")
    if not failures:
        print("PASS every pinned image installs the oaf-kernel release.yaml declares for it")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
