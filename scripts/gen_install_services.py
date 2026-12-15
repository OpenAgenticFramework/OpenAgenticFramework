# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The list of what `docker compose up -d` starts, for docs/operations/install.md (glue#798).

Usage:

    python3 -I scripts/gen_install_services.py                 # print the block
    python3 -I scripts/gen_install_services.py --write         # rewrite it in install.md
    python3 -I scripts/gen_install_services.py --check         # exit 1 if install.md differs

install.md's "Start it" list was written by hand and fell behind compose.yaml: it said three
migrations when there were four, and left out five pull jobs and five services. The block between
the two markers in install.md is now this script's output, and tests/test_install_services.py
fails when it and the committed compose.yaml disagree.

Every service in compose.yaml lands in exactly one group, read from the service's own keys rather
than from a list kept here:

* `restart: "no"` is a one-shot job; among those, a `migrate-` name is a migration and a `pull-`
  name is an image pull (gen_compose.py's naming);
* `restart: unless-stopped` is a service;
* either one, when it carries `profiles:`, is listed apart: a plain `docker compose up -d` does
  not start it.

Anything this cannot classify -- a service with no `restart`, another restart policy, a line it
cannot read -- is an error, not a guess. Standard library only, like the other scripts here.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "compose.yaml"
INSTALL = ROOT / "docs" / "operations" / "install.md"

BEGIN = "<!-- BEGIN compose services: generated from compose.yaml by scripts/gen_install_services.py; do not edit by hand -->"
END = "<!-- END compose services -->"

_KEY = re.compile(r"^  ([A-Za-z0-9_][A-Za-z0-9_.-]*):\s*$")
_RESTART = re.compile(r"^    restart:\s*(.+?)\s*$")
_PROFILES = re.compile(r"^    profiles:\s*\[([^\]]*)\]\s*$")
_IMAGE = re.compile(r"^    image:\s*(\S+)\s*$")

_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
          8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen",
          14: "fourteen", 15: "fifteen", 16: "sixteen", 17: "seventeen", 18: "eighteen",
          19: "nineteen", 20: "twenty"}


def parse(text: str) -> list[dict]:
    """compose.yaml's services in file order: name, restart, profiles, image."""
    lines = text.splitlines()
    try:
        start = lines.index("services:")
    except ValueError:
        raise SystemExit("compose.yaml has no top-level `services:`") from None
    out: list[dict] = []
    for raw in lines[start + 1:]:
        if raw and not raw[0].isspace() and not raw.startswith("#"):
            break  # the next top-level key
        if raw.startswith("  ") and not raw.startswith("   "):
            stripped = raw.strip()
            if stripped.startswith("#"):
                continue
            m = _KEY.match(raw)
            if not m:
                raise SystemExit(f"compose.yaml: cannot read this as a service key: {raw!r}")
            out.append({"name": m.group(1), "restart": None, "profiles": [], "image": None})
            continue
        if not out:
            continue
        for pattern, field in ((_RESTART, "restart"), (_IMAGE, "image")):
            m = pattern.match(raw)
            if m:
                if out[-1][field] is not None:
                    raise SystemExit(f"compose.yaml: {out[-1]['name']} has two `{field}:` lines")
                out[-1][field] = m.group(1)
        m = _PROFILES.match(raw)
        if m:
            out[-1]["profiles"] = [p.strip() for p in m.group(1).split(",") if p.strip()]
        elif raw.startswith("    profiles:"):
            raise SystemExit(f"compose.yaml: cannot read {out[-1]['name']}'s profiles: {raw!r}")
    if not out:
        raise SystemExit("compose.yaml: no services found")
    return out


def classify(services: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {"setup": [], "migrate": [], "pull": [], "service": [],
                                     "profile": []}
    for s in services:
        restart = s["restart"]
        if restart in ('"no"', "'no'"):
            if s["profiles"]:
                # Not run by a plain `up -d` (an opt-in pull, see gen_compose.OPTIONAL_ENGINE_PROFILES), so it is
                # listed with the other profiled services rather than counted as a job.
                groups["profile"].append(s)
            elif s["name"].startswith("migrate-"):
                groups["migrate"].append(s)
            elif s["name"].startswith("pull-"):
                groups["pull"].append(s)
            else:
                groups["setup"].append(s)
        elif restart == "unless-stopped":
            groups["profile" if s["profiles"] else "service"].append(s)
        else:
            raise SystemExit(f"compose.yaml: {s['name']} has restart {restart!r}; "
                             "install.md groups only \"no\" and unless-stopped")
    return groups


def _names(group: list[dict]) -> str:
    return ", ".join(f"`{s['name']}`" for s in group)


def _count(n: int, noun: str = "") -> str:
    word = _WORDS.get(n, str(n))
    return f"{word} {noun}{'' if n == 1 else 's'}" if noun else word


def render(text: str) -> str:
    services = parse(text)
    g = classify(services)
    default = [s for s in services if not s["profiles"]]
    missing = [s["name"] for s in default if not s["image"]]
    if missing:
        raise SystemExit(f"compose.yaml: no `image:` for {missing}")
    images = len({s["image"] for s in default})
    jobs = len(g["setup"]) + len(g["migrate"]) + len(g["pull"])
    lines = [
        BEGIN,
        f"- **{_count(jobs, 'one-shot job').capitalize()}**, which run once and exit "
        "(`docker compose ps -a` shows each `Exited (0)`):",
        f"  - setup: {_names(g['setup'])};",
        f"  - {_count(len(g['migrate']), 'migration')}: {_names(g['migrate'])};",
        f"  - {_count(len(g['pull']), 'image pull')}, each fetching an image the runner starts boxes from "
        f"and checking that it starts: {_names(g['pull'])}.",
        f"- **{_count(len(g['service']), 'service').capitalize()}**, which keep running: "
        f"{_names(g['service'])}.",
    ]
    if g["profile"]:
        # Compose starts a service when ANY of its profiles is enabled, so each profile is its own
        # `--profile` flag, offered as alternatives; a comma inside one flag is not a profile name.
        lines.append("- **Not started by a plain `docker compose up -d`**, only when you enable one of "
                     "its profiles: "
                     + ", ".join(f"`{s['name']}` ("
                                 + " or ".join(f"`--profile {p}`" for p in s["profiles"]) + ")"
                                 for s in g["profile"]) + ".")
    lines += ["", f"Between them they use {_count(images)} distinct images, all pulled on the first "
                  "`docker compose up -d`.", END]
    return "\n".join(lines)


def splice(doc: str, block: str) -> str:
    if doc.count(BEGIN) != 1 or doc.count(END) != 1:
        raise SystemExit(f"{INSTALL.name}: expected exactly one BEGIN and one END marker")
    head, rest = doc.split(BEGIN)
    _, tail = rest.split(END)
    return head + block + tail


def current_block(doc: str) -> str:
    if doc.count(BEGIN) != 1 or doc.count(END) != 1:
        raise SystemExit(f"{INSTALL.name}: expected exactly one BEGIN and one END marker")
    return BEGIN + doc.split(BEGIN)[1].split(END)[0] + END


def main(argv: list[str]) -> int:
    block = render(COMPOSE.read_text())
    if not argv:
        print(block)
        return 0
    doc = INSTALL.read_text()
    if argv == ["--write"]:
        INSTALL.write_text(splice(doc, block))
        return 0
    if argv == ["--check"]:
        if current_block(doc) != block:
            print(f"{INSTALL} is out of date with compose.yaml; run "
                  "python3 -I scripts/gen_install_services.py --write", file=sys.stderr)
            return 1
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
