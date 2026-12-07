# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Checks for the user help in docs/user and the screens' help links in docs/help (P3-16, audit G50).

Usage: python3 -I check_user_help.py [--root <repo root>] [--ui <oaf-ui checkout>]

The UI's empty states link to `helpUrl(<navigation id>)` in oaf-ui's `src/shell/help.ts`, which is
`<HELP_BASE>/<id>.md` with HELP_BASE pointing at this repository's `docs/help`. Each page there is a
short landing page for one navigation area that links to the pages in `docs/user/en` and
`docs/user/es`. The UI catalogue carries no help anchors of its own, so the link the UI builds is the
thing to check.

Checks, each printing one count line and `FAIL [<check>] ...` per problem:
  pages    the required pages exist in both languages, and en and es hold the same pages
  sections every page has the "what you can do here" and the limits section, in its language
  links    every relative link in docs/user and docs/help resolves to a file, and every #anchor to a
           heading of that file
  words    "tenant" is never used (say "workspace"; design 4), in either language
  topics   every help topic has its docs/help page, and that page links to its pages in en and es
  ui       (only with --ui) HELP_BASE points at docs/help; every navigation id and every literal
           helpUrl("...") argument is a covered topic or a listed deferral; every topic is a
           navigation id. With --ui and no readable UI files, this FAILS rather than skipping.

Exits 1 on any problem. A check that read nothing fails: an empty folder is not a pass.
"""
import argparse
import collections
import pathlib
import re
import sys

PAGES = ("workspace", "connections", "agents", "assistant", "knowledge", "tests", "runs", "templates", "buyers")
LANGS = ("en", "es")
SECTIONS = {
    "en": ("What you can do here", "Limits"),
    "es": ("Qué puedes hacer aquí", "Límites"),
}
# Help topic (an oaf-ui navigation id) -> the docs/user pages its landing page links to.
TOPICS = {
    "home": ("assistant", "workspace"),
    "agents": ("agents", "knowledge", "tests"),
    "connections": ("connections",),
    "settings": ("workspace",),
    "runs": ("runs",),
    "templates": ("templates",),
    "buyers": ("buyers",),
}
# Navigation ids whose help pages a later task writes. A new navigation id must land in TOPICS or
# here, so an area never links to a page nobody owns without this check saying so.
DEFERRED = {
    # The builder reference (expressions, node kinds, the code node) is in docs/builders, in
    # both languages. What is still owed here is the screen help for the workflows area.
    "workflows": "the workflow pages of the user help (the builder reference is in docs/builders)",
    "health": "operator guide",
    "telemetry": "operator guide",
    "maintenance": "operator guide",
    "run_limits": "operator guide",
    "chat_notifications": "operator guide",
    "trust_policy": "operator guide",
}
HELP_BASE = "https://github.com/OpenAgenticFramework/OpenAgenticFramework/blob/main/docs/help"
FORBIDDEN = re.compile(r"\b(tenants?|inquilinos?)\b", re.I)
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^```.*?^```", re.M | re.S)


def strip_code(text: str) -> str:
    """Drop fenced blocks and inline code: a link or word inside them is an example, not prose."""
    text = FENCE.sub("", text)
    return re.sub(r"`[^`\n]*`", "", text)


def slug(heading: str) -> str:
    """GitHub's heading anchor: lowercase, punctuation dropped (letters of any script kept)."""
    h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    h = re.sub(r"[^\w\- ]", "", h)
    return h.replace(" ", "-")


def anchors(text: str) -> set[str]:
    seen: collections.Counter = collections.Counter()
    out = set()
    for m in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", FENCE.sub("", text), re.M):
        s = slug(m.group(1))
        out.add(s if seen[s] == 0 else f"{s}-{seen[s]}")
        seen[s] += 1
    return out


def headings(text: str) -> set[str]:
    return {m.group(1).strip() for m in re.finditer(r"^##\s+(.+?)\s*$", FENCE.sub("", text), re.M)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", type=pathlib.Path)
    ap.add_argument("--ui", type=pathlib.Path)
    a = ap.parse_args(argv)
    user, help_dir = a.root / "docs" / "user", a.root / "docs" / "help"
    fails: dict[str, list[str]] = collections.defaultdict(list)

    # ---- pages
    have = {lang: {p.stem for p in (user / lang).glob("*.md")} for lang in LANGS}
    for lang in LANGS:
        for p in PAGES:
            if p not in have[lang]:
                fails["pages"].append(f"docs/user/{lang}/{p}.md is missing")
    for p in sorted(have["en"] ^ have["es"]):
        fails["pages"].append(f"{p}.md is in only one language")
    if not (user / "README.md").is_file():
        fails["pages"].append("docs/user/README.md is missing")
    n_pages = len(have["en"]) + len(have["es"])
    if n_pages == 0:
        fails["pages"].append("no pages read under docs/user/{en,es}")
    print(f"pages: {n_pages} pages, {len(fails['pages'])} problems")

    # ---- sections
    for lang in LANGS:
        for stem in sorted(have[lang]):
            got = headings((user / lang / f"{stem}.md").read_text())
            for want in SECTIONS[lang]:
                if want not in got:
                    fails["sections"].append(f"docs/user/{lang}/{stem}.md has no '## {want}'")
    print(f"sections: {n_pages} pages, {len(fails['sections'])} problems")

    # ---- links and words, over every markdown file of both folders
    files = sorted(user.rglob("*.md")) + sorted(help_dir.glob("*.md"))
    n_links = 0
    for f in files:
        rel = f.relative_to(a.root)
        text = f.read_text()
        prose = strip_code(text)
        for i, line in enumerate(prose.splitlines(), 1):
            for m in FORBIDDEN.finditer(line):
                fails["words"].append(f"{rel}:{i} uses '{m.group(0)}'; say workspace / espacio de trabajo")
        for target in LINK.findall(prose):
            if re.match(r"[a-z]+:", target):
                continue
            n_links += 1
            path, _, frag = target.partition("#")
            dest = (f.parent / path).resolve() if path else f.resolve()
            if not dest.exists():
                fails["links"].append(f"{rel} -> {target}: no such file")
                continue
            if frag and (dest.is_dir() or frag not in anchors(dest.read_text())):
                fails["links"].append(f"{rel} -> {target}: no heading with that anchor")
    if n_links == 0:
        fails["links"].append("no links read in docs/user or docs/help")
    print(f"links: {len(files)} files, {n_links} links, {len(fails['links'])} problems")
    print(f"words: {len(files)} files, {len(fails['words'])} problems")

    # ---- topics
    for topic, pages in TOPICS.items():
        f = help_dir / f"{topic}.md"
        if not f.is_file():
            fails["topics"].append(f"docs/help/{topic}.md is missing")
            continue
        targets = {t.partition("#")[0] for t in LINK.findall(strip_code(f.read_text()))}
        for lang in LANGS:
            for p in pages:
                if f"../user/{lang}/{p}.md" not in targets:
                    fails["topics"].append(f"docs/help/{topic}.md does not link ../user/{lang}/{p}.md")
    for f in sorted(help_dir.glob("*.md")):
        if f.stem not in TOPICS:
            fails["topics"].append(f"docs/help/{f.name} is not a help topic this check knows")
    print(f"topics: {len(TOPICS)} topics, {len(fails['topics'])} problems")

    # ---- ui
    if a.ui is not None:
        help_ts, nav_ts, src = a.ui / "src/shell/help.ts", a.ui / "src/shell/nav.ts", a.ui / "src"
        if not (help_ts.is_file() and nav_ts.is_file()):
            fails["ui"].append(f"{help_ts} or {nav_ts} cannot be read")
            ids: set[str] = set()
        else:
            base = re.search(r'HELP_BASE\s*=\s*"([^"]+)"', help_ts.read_text())
            if not base or base.group(1).rstrip("/") != HELP_BASE:
                fails["ui"].append(f"help.ts HELP_BASE is {base.group(1) if base else 'not found'}, not {HELP_BASE}")
            if "${HELP_BASE}/${topic}.md" not in help_ts.read_text():
                fails["ui"].append("help.ts no longer builds <HELP_BASE>/<topic>.md")
            union = re.search(r"id:\s*((?:\"\w+\"\s*\|?\s*)+);", nav_ts.read_text())
            ids = set(re.findall(r'"(\w+)"', union.group(1))) if union else set()
            if not ids:
                fails["ui"].append("no navigation ids read from nav.ts")
        called = set()
        for f in src.rglob("*.ts*"):
            if ".test." in f.name:
                continue
            called |= set(re.findall(r'helpUrl\(\s*"(\w+)"\s*\)', f.read_text()))
        for t in sorted(ids | called):
            if t not in TOPICS and t not in DEFERRED:
                fails["ui"].append(f"help topic '{t}' has neither a docs/help page nor a listed deferral")
        for t in sorted(TOPICS):
            if ids and t not in ids:
                fails["ui"].append(f"help topic '{t}' is not a navigation id any more")
        print(f"ui: {len(ids)} navigation ids, {len(called)} literal helpUrl topics, {len(fails['ui'])} problems")

    for check, items in fails.items():
        for item in items:
            print(f"FAIL [{check}] {item}")
    return 1 if any(fails.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
