# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The verdict of phase 3's check 8 (OpenAgenticFramework#79): did the approved write happen exactly
once across the orchestrator kill? A pure function of what the suite counted, so its failing cases
are unit-tested with no stack (tests/test_phase3_exit_tools.py).

The counts are of one run: completed ``git.open_pull_request`` calls in its events, pull request
lookups and creations at the GitHub stub, and pull requests from its branch. **The lookup is the
count a second run of the tool cannot avoid.** The tool makes itself safe to repeat: it lists the
branch's open pull requests first and returns an existing one without a POST (oaf-box
``tools/git.py``, step 1), so a duplicate leaves one creation and one pull request behind and only
the lookups (and, if the engine reports it, the completed calls) say two.
"""

from __future__ import annotations

TOOL = "git.open_pull_request"


def verdict(counts: dict[str, int], actions: list[tuple], action_id: str, writes: int = 1) -> str | None:
    """Why the write did not happen exactly ``writes`` time(s), or ``None`` when it did.

    ``actions`` is every pending action of the run as ``(id, kind, status, tool_id, spent)``: it must
    be exactly the one tool approval the run waited on, approved and spent -- a second approval, or
    an ``unknown_outcome`` the kill left behind, is as wrong as a second write.
    """
    expected = ("completed calls", "forge lookups", "forge creations", "pull requests")
    missing = [k for k in expected if k not in counts]
    if missing:
        return f"not counted: {missing}"
    wrong = {k: counts[k] for k in expected if counts[k] != writes}
    if wrong:
        return f"the approved write did not happen exactly {writes} time(s): {wrong} (all: {counts})"
    want = [(action_id, "tool_approval", "approved", TOOL, True)]
    if list(actions) != want:
        return f"the run's pending actions are {list(actions)}, not the one tool approval, approved and spent"
    return None
