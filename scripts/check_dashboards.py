#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Every metric an example dashboard queries must be one of M13's metric names.

    python3 -I scripts/check_dashboards.py [DASHBOARD_DIR]

DASHBOARD_DIR defaults to docs/operations/dashboards. The list of names is M13 section 8, *Metric
names* (the kernel's METRIC_NAMES). The dashboards query Prometheus, which sees each OpenTelemetry name
after the collector's default translation: dots become underscores, the unit is appended (ms ->
_milliseconds, s -> _seconds, bytes -> _bytes) unless the name already ends with it, a counter gains
_total and a histogram is read as _bucket, _sum and _count. A dashboard name is allowed only if it is
one of those translations, so a gauge read as _total, or a counter read without it, fails too.

Fails closed: a short or unreadable metric table, a kind it does not know, a panel with no query, a
query that is not PromQL, a `__name__` matcher (which hides the name), and an empty directory are all
problems. Standard library only.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
M13 = ROOT / "docs" / "architecture" / "contracts" / "M13-observability.md"
DEFAULT_DIR = ROOT / "docs" / "operations" / "dashboards"

# The table had 28 rows when this was written; a parse that finds far fewer is a broken parse.
MIN_METRICS = 25
KINDS = {"counter", "gauge", "histogram"}
UNIT_SUFFIX = {"": "", "ms": "milliseconds", "s": "seconds", "bytes": "bytes"}

# PromQL words that are not metric names. Anything else bare in an expression is a metric name.
PROMQL_WORDS = {
    # aggregations and their modifiers
    "sum", "min", "max", "avg", "count", "stddev", "stdvar", "topk", "bottomk", "quantile",
    "count_values", "group", "by", "without", "on", "ignoring", "group_left", "group_right",
    "bool", "offset", "and", "or", "unless", "atan2",
    # functions
    "abs", "absent", "absent_over_time", "ceil", "changes", "clamp", "clamp_max", "clamp_min",
    "day_of_month", "day_of_week", "days_in_month", "delta", "deriv", "exp", "floor",
    "histogram_quantile", "holt_winters", "hour", "idelta", "increase", "irate", "label_join",
    "label_replace", "ln", "log2", "log10", "minute", "month", "predict_linear", "rate", "resets",
    "round", "scalar", "sgn", "sort", "sort_desc", "sqrt", "time", "timestamp", "vector", "year",
    "avg_over_time", "min_over_time", "max_over_time", "sum_over_time", "count_over_time",
    "quantile_over_time", "stddev_over_time", "stdvar_over_time", "last_over_time",
    "present_over_time", "inf", "nan",
    # Grafana's templating helpers
    "label_values", "label_names", "metrics", "query_result",
}


class CheckError(Exception):
    pass


def read_metrics(text: str) -> dict[str, tuple[str, str]]:
    """M13's metric table as {otel name: (kind, unit)}."""
    m = re.search(r"^### Metric names\b.*$", text, re.M)
    if not m:
        raise CheckError("M13 has no '### Metric names' section")
    section = re.split(r"^#{1,3} ", text[m.end():], maxsplit=1, flags=re.M)[0]
    metrics: dict[str, tuple[str, str]] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or not re.fullmatch(r"`oaf\.[a-z0-9_.]+`", cells[0]):
            continue
        name = cells[0].strip("`")
        kind, _, unit = (p.strip() for p in cells[1].partition(","))
        if kind not in KINDS:
            raise CheckError(f"M13 metric {name}: unknown kind {kind!r}")
        if unit not in UNIT_SUFFIX:
            raise CheckError(f"M13 metric {name}: unknown unit {unit!r}")
        if name in metrics:
            raise CheckError(f"M13 metric {name} is listed twice")
        metrics[name] = (kind, unit)
    if len(metrics) < MIN_METRICS:
        raise CheckError(f"read {len(metrics)} metrics from M13, expected at least {MIN_METRICS}")
    return metrics


def prometheus_names(metrics: dict[str, tuple[str, str]]) -> set[str]:
    names: set[str] = set()
    for otel, (kind, unit) in metrics.items():
        base = otel.replace(".", "_")
        suffix = UNIT_SUFFIX[unit]
        if suffix and not base.endswith("_" + suffix):
            base += "_" + suffix
        if kind == "counter":
            names.add(base + "_total")
        elif kind == "gauge":
            names.add(base)
        else:
            names.update(base + s for s in ("_bucket", "_sum", "_count"))
    return names


_GROUPING = re.compile(r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)")


def metrics_in(expr: str) -> set[str]:
    """The metric names a PromQL expression reads."""
    if "__name__" in expr:
        raise CheckError(f"a __name__ matcher hides the metric name: {expr}")
    s = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`', " ", expr)  # strings
    s = re.sub(r"\{[^}]*\}", " ", s)          # label matchers
    s = re.sub(r"\[[^\]]*\]", " ", s)         # ranges and subqueries
    s = _GROUPING.sub(" ", s)                 # grouping label lists
    s = re.sub(r"\$\{?\w+\}?", " ", s)        # Grafana variables
    s = re.sub(r"\b\d+(?:\.\d+)?(?:e[+-]?\d+)?[smhdwy]?\b", " ", s)  # numbers, durations
    found = set()
    for word in re.findall(r"[A-Za-z_:][A-Za-z0-9_:]*", s):
        if word.lower() not in PROMQL_WORDS:
            found.add(word)
    return found


def walk_panels(panels: list) -> list:
    out = []
    for p in panels:
        out.append(p)
        out.extend(walk_panels(p.get("panels", [])))
    return out


def check_dashboard(dash: dict, allowed: set[str]) -> set[str]:
    """The names a dashboard uses; raises CheckError listing every problem."""
    problems: list[str] = []
    used: set[str] = set()
    exprs: list[tuple[str, str]] = []
    panels = walk_panels(dash.get("panels", []))
    if not panels:
        problems.append("no panels")
    for p in panels:
        if p.get("type") == "row":
            continue
        where = f"panel {p.get('title', '?')!r}"
        targets = p.get("targets") or []
        if not targets:
            problems.append(f"{where}: no query")
        for t in targets:
            expr = t.get("expr")
            if not isinstance(expr, str) or not expr.strip():
                problems.append(f"{where}: a query with no PromQL expr")
                continue
            exprs.append((where, expr))
    for v in (dash.get("templating") or {}).get("list", []):
        if v.get("type") == "query":
            q = v.get("query")
            q = q.get("query") if isinstance(q, dict) else q
            if isinstance(q, str) and q.strip():
                exprs.append((f"variable {v.get('name', '?')!r}", q))
    for where, expr in exprs:
        try:
            names = metrics_in(expr)
        except CheckError as e:
            problems.append(f"{where}: {e}")
            continue
        if not names:
            problems.append(f"{where}: reads no metric: {expr}")
        for n in sorted(names - allowed):
            problems.append(f"{where}: {n} is not an M13 metric name")
        used |= names & allowed
    if problems:
        raise CheckError("; ".join(problems))
    return used


def main(argv: list[str]) -> int:
    directory = Path(argv[1]) if len(argv) > 1 else DEFAULT_DIR
    try:
        allowed = prometheus_names(read_metrics(M13.read_text()))
    except CheckError as e:
        print(f"FAIL {e}")
        return 1
    files = sorted(directory.glob("*.json"))
    if not files:
        print(f"FAIL no dashboard JSON in {directory}")
        return 1
    problems = 0
    for path in files:
        try:
            used = check_dashboard(json.loads(path.read_text()), allowed)
        except (CheckError, json.JSONDecodeError) as e:
            problems += 1
            print(f"FAIL {path.name}: {e}")
            continue
        print(f"PASS {path.name}: {len(used)} metric names, all in M13")
    print(f"dashboards: {len(files)} files, {problems} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
