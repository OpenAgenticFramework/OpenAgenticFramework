# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""What an upgrade from one release manifest to another actually crosses. Usage:

    python3 -I scripts/check_upgrade_pins.py FROM.yaml TO.yaml
    python3 -I scripts/check_upgrade_pins.py FROM.yaml TO.yaml --require box-and-engines
    python3 -I scripts/check_upgrade_pins.py FROM.yaml TO.yaml --require engines-only

An upgrade is only interesting to the assistant when it changes one of three things
(OpenAgenticFramework#607, ruling U6-6):

* **box** — the ``box`` piece's commit. That is the oaf-box build the engine image installs, and so
  the build that made the stored ``oaf/assistant`` package. A new one refuses the old package at
  box start (``CodeMismatch``), which is what happened to the beta tester on 27 Nov 2026.
* **engines** — an ``engines-*`` piece's image digest: the image a run's box is started from, named
  by the release's ``engines.json`` and admitted by the runner's ``OAF_ALLOWED_BOX_IMAGES``. A new
  one is what raised ``box.image_not_allowed`` in the second 27 Nov measurement.
* **box-image** — ``box-diagnostic``, ``box-ingestion`` or ``box-workflow``: the other box images,
  each pinned by digest, in the allowlist, and named to the orchestrator.

Everything else a release changes (the api image, the ui, postgres) is reported and covers none of
them: it cannot move the stored package or the image a box starts from.

``runner-check`` is deliberately out of all three. It is busybox, pulled for setup step 6, and the
one box image kept OUT of the allowlist (``scripts/gen_compose.py``, ``RUNNER_CHECK_PIECE``), so no
run can ask for it and a change to it proves nothing about an upgrade.

**Why the gate needs this.** The release gate upgrades from the previous release (the newest commit
on main pinning another oaf-api version), and whether that pair happens to change a box or an engine
image is luck. Without this line "the upgrade passed" reads as "the upgrade across a box change
passed", which is the reading that let OpenAgenticFramework#607 ship. With no ``--require`` it never
fails on what the pair covers: it prints it, including ``covers: nothing``, so the gate's output says
which question the run answered. ``--require`` is for the gate run that forces the change.

**What it cannot compare is a FAIL, never "unchanged" or "changed"** (``uncomparable``): a manifest, on
either side or both, without the ``box`` or the ``engines-minimal`` piece, or with a watched piece that
does not give the field that decides it. The other watched pieces may be absent, by the generator's own
rule (``KNOWN_PIECES``: a piece is emitted only when release.yaml pins it): a release without one runs no
such image and its runner admits none, which is a fact about it. So absent on both sides is no change,
and on one side it is a change. ``box`` has no such rule: it is recorded, not emitted, and a manifest
that leaves it out still runs whatever oaf-box its engine image installs.

The manifests are read with the generator's own ``parse_manifest``, so there is one reader of
``release.yaml`` in this repository and an older manifest is read exactly as the release that wrote
it wrote it. Anything it cannot read is a FAIL, never a pass. Standard library only.
"""

import re
import sys
from pathlib import Path

# -I leaves the script's own directory off sys.path; the manifest parser lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import BOX_IMAGE_PIECES as _BOX_IMAGE_PIECES  # noqa: E402
from gen_compose import ENGINE_PIECES as _ENGINE_PIECES  # noqa: E402
from gen_compose import RUNNER_CHECK_PIECE, ManifestError, parse_manifest  # noqa: E402

#: The engine pieces, by name. Read from the generator so the two can never name different sets.
ENGINE_PIECES = set(_ENGINE_PIECES)
#: The other box images, which is every non-engine box image except the runner check's.
BOX_IMAGE_PIECES = set(_BOX_IMAGE_PIECES) - {RUNNER_CHECK_PIECE}
#: oaf-box: the library the engine image installs, and the build that made `oaf/assistant`.
BOX_LIBRARY_PIECE = "box"

#: Piece -> the one field whose change moves what a box loads or starts. A piece's other fields
#: change with it and are reported, but only these decide what the pair covers.
COVERING_FIELD = {
    **{name: "image" for name in ENGINE_PIECES | BOX_IMAGE_PIECES},
    BOX_LIBRARY_PIECE: "commit",
}
#: The watched pieces a manifest must name for a pair to be compared (module docstring): the oaf-box
#: build, and the engine image that installs it, which the assistant and quick agents run on.
MUST_NAME = (BOX_LIBRARY_PIECE, "engines-minimal")
#: Covering field -> what it covers.
COVERS = (
    [(name, "engines") for name in ENGINE_PIECES]
    + [(name, "box-image") for name in BOX_IMAGE_PIECES]
    + [(BOX_LIBRARY_PIECE, "box")]
)
#: An image's identity is its digest; a reference without one names no image to compare.
_DIGEST_PINNED = re.compile(r"@sha256:[0-9a-f]{64}$")
REQUIREMENTS = ("box-and-engines", "engines-only")


class Change:
    """One field of one piece, as the two manifests give it. ``None`` is "the piece had none"."""

    __slots__ = ("piece", "field", "old", "new")

    def __init__(self, piece: str, field: str, old: str | None, new: str | None) -> None:
        self.piece, self.field, self.old, self.new = piece, field, old, new

    def __repr__(self) -> str:
        return f"Change({self.piece!r}, {self.field!r}, {self.old!r}, {self.new!r})"

    def short(self) -> str:
        def s(v: str | None) -> str:
            if v is None:
                return "none"
            # An image: its digest, shortened to the length a person compares by eye. Anything
            # else (a version, a commit) is printed as it stands, so no two values look equal.
            return f"{v.rsplit('@', 1)[-1][:19]}..." if "@" in v else v[:48]
        return f"{self.piece}: {self.field} {s(self.old)} -> {s(self.new)}"


def read(text: str) -> dict[str, dict[str, str]]:
    """The manifest's pieces, or ``ManifestError``."""
    return parse_manifest(text)["pieces"]


def changes(old: dict[str, dict[str, str]], new: dict[str, dict[str, str]]) -> list[Change]:
    """Every field that differs, in piece then field order. A piece on one side only differs in
    every field it has: a release that stops pinning a box image changes what the install runs as
    much as one that repins it."""
    out = []
    for piece in sorted(set(old) | set(new)):
        a, b = old.get(piece, {}), new.get(piece, {})
        for field in sorted(set(a) | set(b)):
            if a.get(field) != b.get(field):
                out.append(Change(piece, field, a.get(field), b.get(field)))
    return out


def uncomparable(pieces: dict[str, dict[str, str]]) -> list[str]:
    """Why this manifest cannot be compared, one reason per watched piece; empty when it can."""
    why = [f"it names no {name} piece" for name in MUST_NAME if name not in pieces]
    for name, field in sorted(COVERING_FIELD.items()):
        if name not in pieces:
            continue
        value = pieces[name].get(field) or ""
        if field == "image" and not _DIGEST_PINNED.search(value):
            why.append(f"its {name} piece has no image digest")
        elif not value:
            why.append(f"its {name} piece has no {field}")
    return why


def covers(found: list[Change]) -> set[str]:
    """What this pair of manifests puts an upgrade across: any of ``box``, ``engines``,
    ``box-image``."""
    moved = {(c.piece, c.field) for c in found}
    return {what for piece, what in COVERS if (piece, COVERING_FIELD[piece]) in moved}


def verdict(found: list[Change], require: str | None) -> tuple[bool, str]:
    """``(passed, the line's text)`` of a pair that can be compared (``uncomparable``). With no
    requirement it always passes and says what it saw."""
    got = covers(found)
    if require is None:
        return True, f"covers: {', '.join(sorted(got)) if got else 'nothing'}"
    if require == "box-and-engines":
        names = {"box": "no new oaf-box commit", "engines": "no engines image changed"}
        missing = [names[w] for w in ("box", "engines") if w not in got]
        if missing:
            return False, ("the upgrade crosses neither a changed box nor a changed engines image"
                           if len(missing) == 2 else
                           f"the upgrade crosses {', '.join(sorted(got))} only: {missing[0]}")
        return True, "the upgrade crosses a changed box and a changed engines image"
    # engines-only
    if "engines" not in got:
        return False, "the upgrade crosses no change of an engines image"
    if "box" in got:
        return False, "the upgrade also crosses a new oaf-box commit, so it is not engines-only"
    return True, "the upgrade crosses a changed engines image with oaf-box unchanged"


def main(argv: list[str]) -> int:
    require = None
    paths = []
    i = 0
    while i < len(argv):
        if argv[i] == "--require":
            if i + 1 >= len(argv) or argv[i + 1] not in REQUIREMENTS:
                print(f"usage: check_upgrade_pins.py FROM.yaml TO.yaml "
                      f"[--require {'|'.join(REQUIREMENTS)}]", file=sys.stderr)
                return 2
            require = argv[i + 1]
            i += 2
            continue
        paths.append(argv[i])
        i += 1
    if len(paths) != 2:
        print(f"usage: check_upgrade_pins.py FROM.yaml TO.yaml "
              f"[--require {'|'.join(REQUIREMENTS)}]", file=sys.stderr)
        return 2
    sides = []
    for p in paths:
        try:
            sides.append(read(Path(p).read_text()))
        except (ManifestError, OSError) as exc:
            print(f"FAIL {p}: {exc}")
            return 1
    unknown = [f"{p}: {why}" for p, side in zip(paths, sides) for why in uncomparable(side)]
    if unknown:
        print(f"FAIL cannot compare: {'; '.join(unknown)}")
        return 1
    found = changes(*sides)
    passed, line = verdict(found, require)
    for c in found:
        print(c.short())
    if require is None:
        print(line)
    else:
        print(f"{'PASS' if passed else 'FAIL'} {line}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
