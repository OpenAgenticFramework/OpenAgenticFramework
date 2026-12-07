# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The benchmark's report: one row per task, a total score, as JSON and as markdown.

Pure: nothing here talks to the platform, so tests/test_assistant_bench.py covers it whole.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

#: The columns of the markdown table, in order, with the row key each one reads.
COLUMNS = (
    ("task", "id"), ("kind", "kind"), ("result", "result"), ("turns", "assistant_turns"),
    ("messages", "messages_sent"), ("test runs", "test_runs"), ("approvals", "approvals"),
    ("build s", "build_s"), ("wall s", "wall_s"), ("tokens in/out", "tokens"), ("cost $", "cost_usd"),
)


@dataclass
class Row:
    """One task's outcome. ``passed`` is the check's verdict, never the assistant's own words."""

    id: str
    kind: str
    title: str
    passed: bool = False
    #: ``PASS``, ``FAIL`` or ``NOT RUN`` (a precondition did not hold, e.g. no key or no install).
    result: str = "NOT RUN"
    #: Which stage failed (``setup``, ``build``, ``exercise``, ``check``) and why, in one line.
    reason: str = ""
    assistant_turns: int = 0
    messages_sent: int = 0
    test_runs: int = 0
    approvals: int = 0
    build_s: float = 0.0
    wall_s: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    conversation_id: str = ""
    target_id: str = ""
    evidence: dict = field(default_factory=dict)

    def finish(self, passed: bool, reason: str = "") -> "Row":
        self.passed = passed
        self.result = "PASS" if passed else "FAIL"
        self.reason = "" if passed else reason
        return self


def _cell(row: dict, key: str) -> str:
    if key == "tokens":
        i, o = row.get("input_tokens"), row.get("output_tokens")
        return "n/a" if i is None and o is None else f"{i if i is not None else '?'}/{o if o is not None else '?'}"
    value = row.get(key)
    if value is None:
        return "n/a"
    if key == "cost_usd":
        return f"{value:.4f}"
    if isinstance(value, float):
        return f"{value:.0f}"
    return str(value).replace("|", "\\|")


def summary(rows: list[Row]) -> dict:
    """The total score and the sums a reader wants beside it. A task that did not run counts
    against the score: a bench that could not run a task has not shown the assistant can do it."""
    total = len(rows)
    passed = sum(1 for r in rows if r.passed)
    costs = [r.cost_usd for r in rows if r.cost_usd is not None]
    ins = [r.input_tokens for r in rows if r.input_tokens is not None]
    outs = [r.output_tokens for r in rows if r.output_tokens is not None]
    return {
        "passed": passed,
        "total": total,
        "score": f"{passed}/{total}",
        "score_pct": round(100.0 * passed / total, 1) if total else 0.0,
        "not_run": sum(1 for r in rows if r.result == "NOT RUN"),
        "wall_s": round(sum(r.wall_s for r in rows), 1),
        "approvals": sum(r.approvals for r in rows),
        "test_runs": sum(r.test_runs for r in rows),
        "assistant_turns": sum(r.assistant_turns for r in rows),
        "input_tokens": sum(ins) if ins else None,
        "output_tokens": sum(outs) if outs else None,
        "cost_usd": round(sum(costs), 4) if costs else None,
        "cost_tasks_measured": len(costs),
    }


def to_json(rows: list[Row], meta: dict) -> str:
    return json.dumps({"meta": meta, "summary": summary(rows), "tasks": [asdict(r) for r in rows]},
                      indent=2, sort_keys=False, default=str)


def to_markdown(rows: list[Row], meta: dict) -> str:
    s = summary(rows)
    lines = [
        "# Assistant benchmark",
        "",
        f"**Score: {s['score']}** ({s['score_pct']}%)"
        + (f", {s['not_run']} not run" if s["not_run"] else "")
        + f". Model `{meta.get('model', '?')}` on `{meta.get('provider', '?')}`, glue `{meta.get('glue_sha', '?')}`,"
        + f" {s['wall_s']:.0f} s in all.",
        "",
        "Cost: " + (f"${s['cost_usd']:.4f} over {s['cost_tasks_measured']} task(s) measured"
                    if s["cost_usd"] is not None else "not readable")
        + (f"; tokens in/out {s['input_tokens']}/{s['output_tokens']}" if s["input_tokens"] is not None else "")
        + ".",
        "",
        "| " + " | ".join(c for c, _ in COLUMNS) + " |",
        "|" + "|".join("---" for _ in COLUMNS) + "|",
    ]
    for r in rows:
        d = asdict(r)
        lines.append("| " + " | ".join(_cell(d, k) for _, k in COLUMNS) + " |")
    failing = [r for r in rows if not r.passed]
    if failing:
        lines += ["", "## Why each failing task failed", ""]
        for r in failing:
            lines.append(f"- **{r.id}** ({r.result}): {r.reason or 'no reason recorded'}")
    if meta.get("notes"):
        lines += ["", "## Notes", ""] + [f"- {n}" for n in meta["notes"]]
    return "\n".join(lines) + "\n"


def redact(text: str, secrets: list[str]) -> str:
    """Every secret value replaced, longest first (a secret that contains another must go whole)."""
    for s in sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True):
        text = text.replace(s, "[redacted]")
    return text
