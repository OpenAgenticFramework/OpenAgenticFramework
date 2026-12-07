# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Print phase 3's exit lines from the suite's junit record, one per check, `PASS`, `FAIL` or
`NOT RUN` (OpenAgenticFramework#79). Exit 1 on any `FAIL` or `NOT RUN`.

    python3 -I tests/exit/check_lines.py <junit.xml>

A check is `PASS` only when its test ran and passed. A skipped test, and a test missing from the
record, are `NOT RUN`: an exit line that did not run is not evidence, and it fails the run.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET

# Exit line -> the test in tests/integration/test_phase3_exit.py that proves it.
LINES = {
    "workspace_setup": "test_workspace_is_set_up",
    "connection_secret_never_readable": "test_connection_secret_never_readable",
    "agent_built_and_run_with_steps": "test_agent_built_and_run_with_steps",
    "knowledge_ingested_and_recalled": "test_knowledge_ingested_and_recalled",
    "exit_tool_through_connection_secret_in_no_log": "test_tool_through_connection_secret_in_no_log",
    "write_act_tool_waits_for_approval": "test_write_act_tool_waits_for_approval",
    "assistant_explains_a_failed_run": "test_assistant_explains_a_failed_run",
    "assistant_runs_a_package_tool": "test_assistant_runs_a_package_tool",
    "assistant_change_undone": "test_assistant_change_undone",
    "assistant_exit_three_sample_agents": "test_assistant_builds_the_three_sample_agents",
    # oaf-runner#5 (Review Focus 1 and 5).
    "revoked_oauth_connection_marked_and_alerted_once":
        "test_revoked_oauth_connection_mid_run_answers_409_marks_connection_and_alerts_once",
    "echoed_connection_secret_in_no_log": "test_echoed_connection_secret_absent_from_events_trace_output_and_logs",
    # Task 15 check 8: the orchestrator killed while a run waits on a tool approval; exactly one write.
    "orchestrator_killed_while_waiting_tool_runs_once":
        "test_orchestrator_killed_while_run_waits_on_approval_tool_runs_once",
}


def results(path: str) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for case in ET.parse(path).iter("testcase"):
        name = case.get("name", "")
        if case.find("failure") is not None or case.find("error") is not None:
            node = case.find("failure") if case.find("failure") is not None else case.find("error")
            out[name] = ("FAIL", (node.get("message") or "").splitlines()[0][:300] if node is not None else "")
        elif case.find("skipped") is not None:
            out[name] = ("NOT RUN", (case.find("skipped").get("message") or "")[:300])  # type: ignore[union-attr]
        else:
            out[name] = ("PASS", "")
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_lines.py <junit.xml>", file=sys.stderr)
        return 2
    try:
        got = results(argv[1])
    except (OSError, ET.ParseError) as exc:
        print(f"phase3: NOT RUN every line: no readable junit record ({type(exc).__name__})")
        return 1
    bad = 0
    for line, test in LINES.items():
        verdict, why = got.get(test, ("NOT RUN", "the test is not in the record"))
        bad += verdict != "PASS"
        print(f"EXIT-LINE {line}: {verdict}" + (f" -- {why}" if why else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
