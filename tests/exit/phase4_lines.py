# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""One verdict for a set of tests in a junit record, for tests/exit/phase4.sh's exit lines
(OpenAgenticFramework#85).

    python3 -I tests/exit/phase4_lines.py <junit.xml> <test name>...

Prints `PASS`, `FAIL -- <test>: <why>` or `NOT RUN -- <test>: <why>` and exits 0 for PASS only.
Every named test must be in the record and have passed. A skipped test and a test missing from the
record are `NOT RUN`, which fails like `FAIL`: an exit line whose test did not run is not evidence.
A `FAIL` anywhere wins over a `NOT RUN`, so the line names the worse thing first.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET


def results(path: str) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for case in ET.parse(path).iter("testcase"):
        name = case.get("name", "")
        bad = case.find("failure")
        if bad is None:
            bad = case.find("error")
        if bad is not None:
            why = (bad.get("message") or "").splitlines()
            out[name] = ("FAIL", why[0][:300] if why else "")
        elif case.find("skipped") is not None:
            out[name] = ("NOT RUN", (case.find("skipped").get("message") or "")[:300])  # type: ignore[union-attr]
        else:
            out[name] = ("PASS", "")
    return out


def verdict(got: dict[str, tuple[str, str]], tests: list[str]) -> str:
    worst = ""
    for test in tests:
        state, why = got.get(test, ("NOT RUN", "the test is not in the record"))
        if state == "FAIL":
            return f"FAIL -- {test}: {why}"
        if state == "NOT RUN" and not worst:
            worst = f"NOT RUN -- {test}: {why}"
    return worst or "PASS"


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: phase4_lines.py <junit.xml> <test name>...", file=sys.stderr)
        return 2
    try:
        got = results(argv[1])
    except (OSError, ET.ParseError) as exc:
        print(f"NOT RUN -- no readable junit record ({type(exc).__name__})")
        return 1
    line = verdict(got, argv[2:])
    print(line)
    return 0 if line == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
