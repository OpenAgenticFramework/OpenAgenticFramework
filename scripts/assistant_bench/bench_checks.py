# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The benchmark's pass checks: pure functions over what the platform produced.

Every check reads an artefact the bench fetched from the API (a file's bytes, a webhook's answer, a
published graph) and never the assistant's own words. Each returns ``(passed, why)``; ``why`` says
what was found when it fails, and what was matched when it passes, so a report row is evidence.

Standard library only, like every script in this repository: tests/test_assistant_bench.py plants
one passing and one failing input per check.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlparse

Verdict = tuple[bool, str]


# ---------------------------------------------------------------------------- a page's table


class _TableReader(HTMLParser):
    """The rows of the first ``table.wikitable`` (or, failing that, the first table) in a page,
    each cell with its spans and its visible text. Nested tables are skipped (their rows belong to
    a cell), and so is text a reader does not see: ``<style>``, ``<script>``, footnote markers
    (``sup.reference``) and ``display:none`` sort keys."""

    HIDDEN = ("style", "script")

    def __init__(self, want_class: str | None) -> None:
        super().__init__(convert_charrefs=True)
        self.want_class = want_class
        self.depth = 0
        self.target: int | None = None
        self.done = False
        self.rows: list[dict] = []
        self.row: dict | None = None
        self.cell: dict | None = None
        self.hidden: list[str] = []  # the open tags whose text is not shown

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        a = dict(attrs)
        if tag == "table":
            classes = (a.get("class") or "").split()
            if self.target is None and (self.want_class is None or self.want_class in classes):
                self.target = self.depth + 1
            self.depth += 1
            return
        if self.target != self.depth:
            return
        style = (a.get("style") or "").replace(" ", "").lower()
        if self.hidden or tag in self.HIDDEN or "display:none" in style or \
                (tag == "sup" and "reference" in (a.get("class") or "").split()):
            if tag not in ("br", "img", "meta", "link", "wbr"):
                self.hidden.append(tag)
            return
        if tag == "tr":
            self.row = {"class": a.get("class") or "", "cells": []}
        elif tag in ("td", "th") and self.row is not None:
            self.cell = {"tag": tag, "colspan": _span(a.get("colspan")), "rowspan": _span(a.get("rowspan")),
                         "text": ""}
            self.row["cells"].append(self.cell)
        elif tag == "br" and self.cell is not None:
            self.cell["text"] += " "

    def handle_endtag(self, tag):
        if self.done:
            return
        if tag == "table":
            if self.target == self.depth:
                self.done = True
            self.depth -= 1
            return
        if self.target != self.depth:
            return
        if self.hidden:
            if self.hidden[-1] == tag:
                self.hidden.pop()
            return
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = self.cell = None

    def handle_data(self, data):
        if not self.done and self.cell is not None and not self.hidden and self.target == self.depth:
            self.cell["text"] += data


def _span(raw: str | None) -> int:
    try:
        return max(1, int(str(raw or "1").strip().rstrip(";")))
    except ValueError:
        return 1


def norm(text: object) -> str:
    """A cell's text compared loosely: footnote markers, punctuation, spacing and case dropped."""
    t = re.sub(r"\[[^\]]{1,12}\]", " ", str(text or "")).lower()
    t = re.sub(r"[\s\u00a0]+", " ", t)
    return " ".join(re.sub(r"[^0-9a-z ]+", "", t).split())


def _same(a: str, b: str) -> bool:
    a, b = norm(a), norm(b)
    return a == b or (len(a) >= 3 and len(b) >= 3 and (a in b or b in a))


def page_table(html: str) -> dict:
    """The page's main table (the first ``wikitable``; the first table of any class when the page
    has none) as a grid: ``header`` (the last header row's texts), ``rows`` (each data row's texts)
    and ``cols``. Header rows are the leading rows of ``th`` cells only; a data row has at least one
    ``td``; a ``sortbottom`` footer is not data. A colspan repeats its text across the columns it
    covers and a rowspan carries it down, so every row is as wide as the table."""
    reader = _TableReader("wikitable")
    reader.feed(html)
    if reader.target is None:
        reader = _TableReader(None)
        reader.feed(html)
    rows = reader.rows
    if not rows:
        raise ValueError("the page has no table with rows")
    carried: dict[int, list] = {}  # column -> [rows still covered, text]
    grid = []
    for row in rows:
        out: dict[int, str] = {}
        col = 0
        for cell in row["cells"]:
            while col in carried:
                out[col] = carried[col][1]
                col += 1
            text = " ".join(cell["text"].split())
            for k in range(cell["colspan"]):
                out[col + k] = text
                if cell["rowspan"] > 1:
                    carried[col + k] = [cell["rowspan"], text]
            col += cell["colspan"]
        for c, (_, text) in carried.items():
            out.setdefault(c, text)
        grid.append([out.get(i, "") for i in range(max(out) + 1)] if out else [])
        carried = {c: [n - 1, t] for c, (n, t) in carried.items() if n - 1 > 0}
    header = 0
    while header < len(rows) and rows[header]["cells"] and all(c["tag"] == "th" for c in rows[header]["cells"]):
        header += 1
    data = [g for r, g in zip(rows[header:], grid[header:])
            if any(c["tag"] == "td" for c in r["cells"]) and "sortbottom" not in r["class"].split()]
    cols = max((len(g) for g in grid), default=0)
    return {"header": grid[header - 1] if header else [], "rows": data, "cols": cols}


def page_table_shape(html: str) -> tuple[int, int]:
    """``(data rows, columns)`` of the page's main table (``page_table``)."""
    t = page_table(html)
    return len(t["rows"]), t["cols"]


def csv_shape(raw: bytes) -> tuple[int, int]:
    """``(data rows, columns)`` of a CSV with a header row: blank lines ignored, columns the
    header's width (or the widest row, if a data row is wider)."""
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if not rows:
        return 0, 0
    return len(rows) - 1, max(len(r) for r in rows)


def csv_rows(raw: bytes) -> list[list[str]]:
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]


def _row_matches(page_row: list[str], csv_row: list[str], share: float) -> bool:
    cells = [(i, v) for i, v in enumerate(page_row) if norm(v)]
    if not cells:
        return True
    key, value = cells[0]  # the row's first named cell (its name: "Brown University") must match
    if key >= len(csv_row) or not _same(value, csv_row[key]):
        return False
    hits = sum(1 for i, v in cells if i < len(csv_row) and _same(v, csv_row[i]))
    return hits >= share * len(cells)


def _header_matches(page_header: list[str], csv_header: list[str], share: float) -> bool:
    """The header's names in place: a name a colspan repeats over several columns ("Place" over
    city and state) counts once, matched by any CSV header cell in those columns, since splitting
    a spanned heading into its parts is a fair CSV."""
    runs: list[tuple[str, list[int]]] = []
    for i, name in enumerate(page_header):
        if runs and runs[-1][0] == name:
            runs[-1][1].append(i)
        else:
            runs.append((name, [i]))
    named = [(n, cols) for n, cols in runs if norm(n)]
    if not named:
        return True
    hits = sum(1 for n, cols in named if any(i < len(csv_header) and _same(n, csv_header[i]) for i in cols))
    return hits >= share * len(named)


def check_csv_matches_table(raw: bytes, name: str, table: dict, share: float = 0.8) -> Verdict:
    """The owner's case 1: a .csv whose data rows and columns are the page table's, whose header
    names are the table's (``share`` of the named columns, in place), and whose rows hold the
    table's first, middle and last rows (``share`` of each row's non-empty cells, in place; text
    compared without footnotes, punctuation, spacing or case), its first named cell always."""
    rows, cols = len(table["rows"]), table["cols"]
    if not name.lower().endswith(".csv"):
        return False, f"the file is {name!r}, not a .csv"
    got_rows, got_cols = csv_shape(raw)
    if (got_rows, got_cols) != (rows, cols):
        return False, (f"{name} has {got_rows} data row(s) x {got_cols} column(s); the page's table has "
                       f"{rows} x {cols}")
    parsed = csv_rows(raw)
    header, body = parsed[0], parsed[1:]
    if table["header"] and not _header_matches(table["header"], header, share):
        return False, f"{name}'s header {header[:6]} is not the table's {table['header'][:6]}"
    picks = sorted({0, rows // 2, rows - 1}) if rows else []
    for k in picks:
        want = table["rows"][k]
        if not any(_row_matches(want, r, share) for r in body):
            return False, f"{name} holds no row matching the table's row {k + 1}: {want[:5]}"
    return True, f"{name}: {got_rows} x {got_cols}, header and rows {[k + 1 for k in picks]} as the page's table"


# ---------------------------------------------------------------------------- feeds to one JSON file


def _items_of(doc: object) -> list | None:
    """The item list of a JSON export: the document itself, or the one list value of an object
    (``{"items": [...]}``, ``{"stories": [...]}``), or None."""
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        lists = [v for v in doc.values() if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)]
        if len(lists) == 1:
            return lists[0]
    return None


def _host(url: object) -> str:
    try:
        host = urlparse(str(url)).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def _source_of(item: dict, feeds: dict[str, set[str]]) -> str | None:
    """Which feed an item came from: its ``link`` host among a feed's known hosts, or its
    ``source`` naming the feed (by key, by host or by feed address)."""
    link = _host(item.get("link"))
    for name, hosts in feeds.items():
        if link and any(link == h or link.endswith("." + h) for h in hosts):
            return name
    source = str(item.get("source") or "").lower()
    for name, hosts in feeds.items():
        if source and (name.lower() in source or any(h in source for h in hosts)):
            return name
    return None


def check_feed_export(files: list[tuple[str, bytes]], feeds: dict[str, set[str]],
                      fields: tuple[str, ...] = ("title", "link", "source", "topic"),
                      topics: set[str] | None = None) -> Verdict:
    """The owner's case 2: ONE JSON file holding items from every feed, each with every field, and
    (``topics``) every item's topic one of the categories asked for (case ignored).

    ``files`` is every file the exercised run produced; exactly one must be JSON with items."""
    exports = []
    for name, raw in files:
        try:
            items = _items_of(json.loads(raw.decode("utf-8-sig")))
        except (ValueError, UnicodeDecodeError):
            continue
        if items:
            exports.append((name, items))
    if len(exports) != 1:
        return False, (f"{len(exports)} JSON file(s) with items among {len(files)} file(s) "
                       f"({', '.join(n for n, _ in files) or 'none'}); one is asked for")
    name, items = exports[0]
    missing = [i for i, it in enumerate(items)
               if not isinstance(it, dict) or any(not str(it.get(f) or "").strip() for f in fields)]
    if missing:
        sample = items[missing[0]]
        return False, (f"{name}: {len(missing)} of {len(items)} item(s) lack one of {list(fields)} "
                       f"(first: {json.dumps(sample)[:160]})")
    if topics:
        allowed = {t.lower() for t in topics}
        off = [it.get("topic") for it in items if str(it.get("topic")).strip().lower() not in allowed]
        if off:
            return False, (f"{name}: {len(off)} of {len(items)} item(s) have a topic outside {sorted(topics)} "
                           f"(first: {str(off[0])[:40]!r})")
    seen = {_source_of(it, feeds) for it in items}
    absent = sorted(set(feeds) - seen)
    if absent:
        return False, f"{name}: {len(items)} item(s), none from {absent}"
    return True, f"{name}: {len(items)} item(s) from all {len(feeds)} feeds, each with {', '.join(fields)}"


# ---------------------------------------------------------------------------- documents


BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S")


def check_summary_doc(name: str, raw: bytes, min_bullets: int, max_bullets: int,
                      must_mention: tuple[str, ...]) -> Verdict:
    """A short summary document: a text or markdown file with a bounded number of bullet points
    that mentions the page's subject."""
    if not re.search(r"\.(md|markdown|txt)$", name, re.I):
        return False, f"the file is {name!r}, not a markdown or text document"
    text = raw.decode("utf-8", errors="replace")
    bullets = [ln for ln in text.splitlines() if BULLET.match(ln)]
    if not min_bullets <= len(bullets) <= max_bullets:
        return False, f"{name} has {len(bullets)} bullet point(s), not {min_bullets} to {max_bullets}"
    lower = text.lower()
    named = [m for m in must_mention if m.lower() in lower]
    if not named:
        return False, f"{name} mentions none of {list(must_mention)}"
    return True, f"{name}: {len(bullets)} bullet point(s), mentions {named[0]}"


def check_links_doc(name: str, raw: bytes, min_links: int, not_hosts: tuple[str, ...] = ()) -> Verdict:
    """A digest document: at least ``min_links`` distinct web links in it, not counting links to
    ``not_hosts`` (a Hacker News item carries its story's link AND its comments' link on
    news.ycombinator.com, so three stories would otherwise count as six)."""
    text = raw.decode("utf-8", errors="replace")
    links = {u for u in re.findall(r"https?://[^\s)\]>\"']+", text)
             if not any(_host(u) == h or _host(u).endswith("." + h) for h in not_hosts)}
    if len(links) < min_links:
        return False, f"{name} holds {len(links)} distinct story link(s), not at least {min_links}"
    return True, f"{name}: {len(links)} distinct story link(s)"


# ---------------------------------------------------------------------------- webhook answers


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").strip().lstrip("$"))
    except ValueError:
        return None


def _answer_object(body: object) -> dict | None:
    """The JSON object a webhook answered, unwrapped from one level of ``{"body": ...}`` /
    ``{"output": ...}`` / a JSON string, which is how a respond node may pass it through."""
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            return None
    if isinstance(body, dict):
        for key in ("body", "output", "result"):
            inner = body.get(key)
            if isinstance(inner, (dict, str)) and not ({"total", "count", "people", "sentiment"} & set(body)):
                got = _answer_object(inner)
                if got is not None:
                    return got
        return body
    return None


def order_totals(order: dict) -> tuple[float, int]:
    items = order["items"]
    return round(sum(i["qty"] * i["price"] for i in items), 2), len(items)


def check_order_answer(status: int, body: object, order: dict) -> Verdict:
    """Webhook -> transform -> respond: the answer holds the order's total and item count."""
    want_total, want_count = order_totals(order)
    if status != 200:
        return False, f"the webhook answered {status}, not 200"
    obj = _answer_object(body)
    if obj is None:
        return False, f"the answer is not a JSON object: {str(body)[:160]}"
    total, count = _number(obj.get("total")), _number(obj.get("count"))
    if total is None or abs(total - want_total) > 0.005 or count is None or int(count) != want_count:
        return False, (f"the answer is total={obj.get('total')!r} count={obj.get('count')!r}; "
                       f"the order's are {want_total} and {want_count}")
    return True, f"total {want_total} and count {want_count}, as computed"


def ages(people: list[dict], today: date) -> list[tuple[str, int]]:
    """Each person's age in whole years on ``today``, oldest first."""
    out = []
    for p in people:
        born = date.fromisoformat(p["birth_date"])
        years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        out.append((p["name"], years))
    return sorted(out, key=lambda t: -t[1])


def check_ages_answer(status: int, body: object, people: list[dict], today: date) -> Verdict:
    """A code step's transform: every person's age, oldest first. A day either side of ``today``
    is accepted for each age (the run may cross midnight in another time zone)."""
    if status != 200:
        return False, f"the webhook answered {status}, not 200"
    obj = _answer_object(body)
    listed = obj.get("people") if isinstance(obj, dict) else None
    if listed is None and isinstance(body, list):
        listed = body
    if not isinstance(listed, list) or not all(isinstance(p, dict) for p in listed):
        return False, f"the answer holds no list of people: {str(body)[:160]}"
    want = ages(people, today)
    got = [(str(p.get("name")), _number(p.get("age"))) for p in listed]
    if [n for n, _ in got] != [n for n, _ in want]:
        return False, f"the order is {[n for n, _ in got]}, not oldest first {[n for n, _ in want]}"
    for (name, age), (_, years) in zip(got, want):
        if age is None or abs(age - years) > 1:
            return False, f"{name}'s age is {age!r}, not {years}"
    return True, f"{len(want)} ages, oldest first"


def check_sentiment_answer(status: int, body: object, expected: str) -> Verdict:
    if status != 200:
        return False, f"the webhook answered {status}, not 200"
    obj = _answer_object(body)
    value = str((obj or {}).get("sentiment") or "")
    if expected.lower() not in value.lower():
        return False, f"the answer's sentiment is {value[:80]!r}, not {expected!r}"
    return True, f"sentiment {value[:40]!r}"


# ---------------------------------------------------------------------------- JSON records


def check_json_record(name: str, raw: bytes, expected: dict[str, object]) -> Verdict:
    """A JSON file holding a record with these values (strings compared without case or spacing;
    numbers to the cent). The record may be the document or its one item."""
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return False, f"{name} is not JSON"
    if isinstance(doc, list) and len(doc) == 1:
        doc = doc[0]
    if not isinstance(doc, dict):
        items = _items_of(doc)
        doc = items[0] if items and len(items) == 1 else None
    if not isinstance(doc, dict):
        return False, f"{name} holds no single record: {str(doc)[:160]}"
    flat = _flatten(doc)
    wrong = []
    for key, want in expected.items():
        got = flat.get(key.lower())
        if isinstance(want, (int, float)) and not isinstance(want, bool):
            n = _number(got)
            if n is None or abs(n - float(want)) > 0.005:
                wrong.append(f"{key}={got!r} (want {want})")
        elif re.sub(r"\s+", "", str(got or "")).lower() != re.sub(r"\s+", "", str(want)).lower():
            wrong.append(f"{key}={got!r} (want {want!r})")
    if wrong:
        return False, f"{name}: {'; '.join(wrong)}"
    return True, f"{name}: {', '.join(expected)} as expected"


def _flatten(doc: dict, out: dict | None = None) -> dict:
    """Keys lower-cased, nested objects merged up (a record may nest under ``"expense"``); the
    first value seen for a key wins."""
    out = {} if out is None else out
    for k, v in doc.items():
        if isinstance(v, dict):
            _flatten(v, out)
        else:
            out.setdefault(str(k).lower(), v)
    return out


def check_category_record(name: str, raw: bytes, categories: set[str], want: str | None = None) -> Verdict:
    """A classification record: a ``category`` (or ``label``/``topic``) among ``categories``, and
    ``want`` when the input was unambiguous."""
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return False, f"{name} is not JSON"
    records = _items_of(doc) or ([doc] if isinstance(doc, dict) else [])
    if not records:
        return False, f"{name} holds no record"
    flat = _flatten(records[-1])
    value = next((str(flat[k]) for k in ("category", "label", "topic", "class") if flat.get(k)), "")
    if value.strip().lower() not in {c.lower() for c in categories}:
        return False, f"{name}: category {value[:40]!r} is not one of {sorted(categories)}"
    if want and value.strip().lower() != want.lower():
        return False, f"{name}: category {value!r}, the input was plainly {want!r}"
    return True, f"{name}: category {value!r}"


# ---------------------------------------------------------------------------- the published graph


def kinds(graph: dict) -> list[str]:
    out = []
    for n in graph.get("nodes") or []:
        k = n.get("kind")
        out.append(str(k.get("slug") if isinstance(k, dict) else k or ""))
    return out


def nodes_of(graph: dict, slug: str) -> list[dict]:
    return [n for n, k in zip(graph.get("nodes") or [], kinds(graph)) if k == slug]


def connected_in_order(graph: dict, slugs: list[str]) -> bool:
    """Whether the graph has a path through a node of each kind in ``slugs``, in that order."""
    kind = dict(zip((n.get("id") for n in graph.get("nodes") or []), kinds(graph)))
    nexts: dict[str, set[str]] = {}
    for e in graph.get("edges") or []:
        nexts.setdefault(e.get("from_node"), set()).add(e.get("to_node"))

    def reaches(start: str, slug: str) -> set[str]:
        seen, todo, found = {start}, [start], set()
        while todo:
            for n in nexts.get(todo.pop(), ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
                    if kind.get(n) == slug:
                        found.add(n)
        return found

    frontier = {n for n, k in kind.items() if k == slugs[0]}
    for slug in slugs[1:]:
        frontier = set().union(*(reaches(n, slug) for n in frontier)) if frontier else set()
    return bool(frontier)


def check_graph(graph: dict, need: list[str], order: list[str] | None = None,
                any_of: list[list[str]] | None = None) -> Verdict:
    """The published graph has a node of every kind in ``need``, at least one kind of each group in
    ``any_of``, and a path through ``order``."""
    have = set(kinds(graph))
    missing = [k for k in need if k not in have]
    for group in any_of or []:
        if not have & set(group):
            missing.append(" or ".join(group))
    if missing:
        return False, f"the published graph lacks {missing} (has {sorted(have)})"
    if order and not connected_in_order(graph, order):
        return False, f"the published graph has no path {' -> '.join(order)}"
    return True, f"graph has {sorted(have)}"


def cron_fields(spec: object) -> list[str] | None:
    """The five fields of a schedule, from a cron string or a settings object holding one."""
    if isinstance(spec, dict):
        for key in ("cron", "expression", "schedule", "cron_expression"):
            if isinstance(spec.get(key), str):
                return cron_fields(spec[key])
        return None
    parts = str(spec or "").split()
    return parts if len(parts) == 5 else None


def check_hourly(spec: object) -> Verdict:
    """Every hour, in any of M11's three schedule spellings (``cron``, ``every_minutes``,
    ``daily_at``; oaf-kernel ``ScheduleSpec``), or a watcher's ``interval_s`` of 3600."""
    if isinstance(spec, dict):
        if _number(spec.get("every_minutes")) is not None:
            ok = _number(spec["every_minutes"]) == 60
            return ok, f"every_minutes {spec['every_minutes']}" + ("" if ok else ", not 60")
        if _number(spec.get("interval_s")) is not None:
            ok = _number(spec["interval_s"]) == 3600
            return ok, f"interval_s {spec['interval_s']}" + ("" if ok else ", not 3600")
        if spec.get("daily_at"):
            return False, f"daily_at {spec['daily_at']}, not every hour"
    f = cron_fields(spec)
    if not f:
        return False, f"no schedule readable in {json.dumps(spec)[:160]}"
    ok = f[0].isdigit() and int(f[0]) < 60 and f[1] in ("*", "*/1") and f[2:] == ["*", "*", "*"]
    return ok, f"cron {' '.join(f)}" + ("" if ok else ", not once an hour")


UTC_NAMES = {"utc", "etc/utc", "gmt", "etc/gmt", "z", "zulu", "universal"}


def check_daily_at(spec: object, hour: int, minute: int = 0) -> Verdict:
    """Every day (weekends too) at ``hour:minute`` UTC, as ``daily_at "HH:MM"`` or a daily cron;
    a ``time_zone`` other than UTC moves the time, so it fails."""
    if isinstance(spec, dict) and spec.get("time_zone") and str(spec["time_zone"]).strip().lower() not in UTC_NAMES:
        return False, f"time zone {spec['time_zone']}, not UTC"
    want = f"{hour:02d}:{minute:02d}"
    if isinstance(spec, dict) and spec.get("daily_at"):
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(spec["daily_at"]).strip())
        ok = bool(m) and (int(m.group(1)), int(m.group(2))) == (hour, minute)
        return ok, f"daily_at {spec['daily_at']}" + ("" if ok else f", not {want}")
    f = cron_fields(spec)
    if not f:
        return False, f"no schedule readable in {json.dumps(spec)[:160]}"
    ok = f[0].isdigit() and f[1].isdigit() and (int(f[1]), int(f[0])) == (hour, minute) and f[2:] == ["*", "*", "*"]
    return ok, f"cron {' '.join(f)}" + ("" if ok else f", not daily at {want}")


# ---------------------------------------------------------------------------- an agent's answer


def answer_text(output: object) -> str:
    """An agent run's answer as text: ``output.answer``, or ``output.data`` as JSON."""
    if isinstance(output, dict):
        if isinstance(output.get("answer"), str):
            return output["answer"]
        if output.get("data") is not None:
            return json.dumps(output["data"])
    return json.dumps(output) if output is not None else ""


def extract_json(text: str) -> object | None:
    """The first JSON object in a text (bare, or in a fenced block), or None."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            if depth == 0:
                candidates.append(text[start:i + 1])
                break
        start = text.find("{", start + 1)
    for c in candidates:
        try:
            return json.loads(c)
        except ValueError:
            continue
    return None


def check_invoice_answer(output: object, expected: dict[str, object]) -> Verdict:
    """The invoice's fields read back from an agent's answer (a JSON object in it)."""
    doc = output.get("data") if isinstance(output, dict) and isinstance(output.get("data"), dict) else None
    if doc is None:
        doc = extract_json(answer_text(output))
    if not isinstance(doc, dict):
        return False, f"the answer holds no JSON object: {answer_text(output)[:160]!r}"
    return check_json_record("the answer", json.dumps(doc).encode(), expected)


TEMPERATURE = re.compile(r"(-?\d+(?:[.,]\d+)?)\s*(?:°\s*C|ºC|degrees? (?:Celsius|C)\b|C\b)", re.I)


def check_temperature_answer(output: object, actual_c: float | None, tolerance: float) -> Verdict:
    """A temperature in °C in the answer, within ``tolerance`` of what the bench read from the
    same public source a minute apart (None: the source did not answer, so only the shape counts)."""
    text = answer_text(output)
    found = TEMPERATURE.search(text)
    if not found:
        return False, f"no temperature in °C in the answer: {text[:160]!r}"
    value = float(found.group(1).replace(",", "."))
    if actual_c is not None and abs(value - actual_c) > tolerance:
        return False, f"the answer says {value} °C; the source says {actual_c} °C"
    return True, f"{value} °C" + (f" (source {actual_c} °C)" if actual_c is not None else "")


def tool_calls(events: list[dict]) -> list[str]:
    """The tools a run called and completed, in order, from its ``run.tool_call.completed`` events."""
    return [str((e.get("payload") or {}).get("tool_id") or "?") for e in events
            if e.get("type") == "run.tool_call.completed"]


def check_multi_step(events: list[dict], minimum: int) -> Verdict:
    calls = tool_calls(events)
    if len(calls) < minimum:
        return False, f"the run made {len(calls)} tool call(s) ({calls}), not at least {minimum}"
    return True, f"{len(calls)} tool call(s): {calls[:6]}"


def check_branch(produced_with: dict[str, str], produced_without: dict[str, str], slugs_by_node: dict[str, str],
                 notify_kinds: set[str]) -> Verdict:
    """A keyword filter: a notifying node produced for the matching item, and none for the other."""
    notify = [n for n, k in slugs_by_node.items() if k in notify_kinds]
    if not notify:
        return False, f"no notifying node ({sorted(notify_kinds)}) in the published graph"
    hit = [n for n in notify if produced_with.get(n) == "produced"]
    miss = [n for n in notify if produced_without.get(n) == "produced"]
    if not hit:
        return False, (f"for an item that matches, node(s) {notify} did not send "
                       f"({ {n: produced_with.get(n, 'no step') for n in notify} })")
    if miss:
        return False, f"for an item that does not match, node(s) {miss} sent anyway"
    return True, f"{hit[0]} sent for the matching item and not for the other"


def make_pdf(lines: list[str]) -> bytes:
    """A one-page PDF holding ``lines`` as real text (Helvetica, no compression), with a correct
    cross-reference table, so any PDF reader extracts the words."""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    text = "BT /F1 12 Tf 72 720 Td 16 TL " + " ".join(f"({esc(ln)}) Tj T*" for ln in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text.encode('latin-1'))} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
