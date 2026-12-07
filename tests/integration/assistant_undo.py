# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The phase 3 exit's undo line: the assistant makes one change for it, and that change is undone.

**Why the line makes its own change.** M15 rule 7 lets a change be undone only while its target's
revision is still the one the change left (`revision_after`). The check used to undo whichever
change in the log was still undoable, relying on the assistant exit test before it -- but every
agent that test builds is **published**, which moves the agent past each build change and makes it
read-only (`agent.published_read_only`), so the log held only superseded changes and the line was
NOT RUN on every exit run (glue 1ac02ae and every run before it). The phase 3 agents gate met the
same rule and settled it the same way (glue#479).

So: a fresh draft, a `change_agent` conversation about it, one marked change asked of the
assistant, the change that put the marker there named through the API, undone, and the agent read
back without the marker. It needs a real assistant model: the stub's scripts make no draft edit.
The assistant exit test sets the tenant's assistant default to the live model; when it has not
(no `OAF_LIVE_KEY`, or that test stopped before), the line is NOT RUN and says which.

No platform import here, so the unit tests drive it against a fake (tests/test_phase3_undo_line.py).
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from typing import Any

UNDO_BOUND_S = 300
POLL_S = 10


class NotRun(Exception):
    """The line cannot run on this stack; the message says why."""


def undo_an_assistant_change(
    p: Any,
    bearer: str,
    *,
    stub_provider_id: str,
    bound_s: float = UNDO_BOUND_S,
    poll_s: float = POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Ask the assistant for one marked draft change, undo exactly that change, prove it is gone.

    Answers the change, its conversation and the assistant's run id (for the caller to settle).
    Raises `NotRun` when no live assistant model is set, `AssertionError` on a real failure."""
    defaults = p.ok("GET", "/v1/model-defaults")
    ref = (defaults or {}).get("assistant_model") or {}
    if not ref.get("provider_id") or ref.get("provider_id") == stub_provider_id:
        raise NotRun(
            "NOT RUN: the tenant's assistant model is not a live one "
            f"({ref.get('model_name')!r} on {ref.get('provider_id')!r}); the assistant exit test "
            "sets it when OAF_LIVE_KEY is set, and the undo needs the assistant to edit a draft")

    marker = f"undocheck{uuid.uuid4().hex[:8]}"
    created = p.ok("POST", "/v1/agents", {"name": f"Phase 3 undo {uuid.uuid4().hex[:6]}"}, expect=(200, 201),
                   bearer=bearer)
    agent_id = created["id"]
    # Creating a draft may give its creator the edit lock; the assistant takes it for the person.
    p.api("DELETE", f"/v1/agents/{agent_id}/lock", bearer=bearer)

    def agent_text() -> str:
        return json.dumps(p.ok("GET", f"/v1/agents/{agent_id}", bearer=bearer))

    assert marker not in agent_text(), f"the marker {marker} is on agent {agent_id} already"
    conv = p.ok("POST", "/v1/assistant/conversations", {"mode": "change_agent", "target_id": agent_id},
                expect=(200, 201), bearer=bearer)
    conv_id = conv["id"]
    status, sent = p.api("POST", f"/v1/assistant/conversations/{conv_id}/messages", {
        "text": ("Please add this exact sentence to the end of the agent's guidelines, and change "
                 f"nothing else: \"Undo check {marker}.\" Do not publish and do not test it.")},
        bearer=bearer)
    assert status in (200, 202), f"sendAssistantMessage: {status} {p.code(sent)}"
    run_id = conv.get("run_id") or (sent.get("run_id") if isinstance(sent, dict) else None)

    def changes() -> list[dict]:
        return p.ok("GET", f"/v1/assistant/changes?conversation_id={conv_id}&limit=100",
                    bearer=bearer).get("items", [])

    # The newest undoable draft write of THIS agent, once the agent holds the marker and the
    # change has stopped moving: the assistant may lock, read and write in any order, and may split
    # the request over several writes.
    target: dict = {}
    seen: list[dict] = []
    last_id, stable = "", 0
    deadline = now() + bound_s
    while now() < deadline:
        seen = changes()
        undoable = [c for c in seen if c.get("undoable") is True and c.get("state") == "applied"
                    and c.get("target_id") == agent_id
                    and c.get("operation_id") == "updateAgentDraft"]
        newest = max(undoable, key=lambda c: str(c.get("created_at")), default={})
        if newest and marker in agent_text() and str(newest.get("id")) == last_id:
            stable += 1
            if stable >= 2:
                target = newest
                break
        else:
            stable = 0
        last_id = str(newest.get("id", "")) if newest else ""
        sleep(poll_s)
    assert target, (
        f"the assistant made no undoable change carrying {marker} on agent {agent_id} within "
        f"{bound_s:.0f} s (conversation {conv_id}, run {run_id}): changes "
        f"{[(c.get('operation_id'), c.get('state'), c.get('undoable')) for c in seen]}, "
        f"marker on the agent: {marker in agent_text()}")

    if not run_id:
        run_id = p.ok("GET", f"/v1/assistant/conversations/{conv_id}", bearer=bearer).get("run_id")
    status, body = p.api("POST", f"/v1/assistant/changes/{target['id']}/undo", {}, bearer=bearer)
    assert status == 200, f"undoAssistantChange {target['id']}: {status} {p.code(body)}"
    state = {str(c.get("id")): c.get("state") for c in changes()}.get(str(target["id"]))
    assert state == "undone", f"change {target['id']} reads {state!r} after its undo"
    assert marker not in agent_text(), (
        f"change {target['id']} was undone but agent {agent_id} still holds {marker}")
    return {"change": target, "conversation_id": conv_id, "run_id": run_id, "agent_id": agent_id,
            "marker": marker}
