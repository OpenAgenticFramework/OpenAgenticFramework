# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The phase 3 exit's undo line makes its own change and undoes exactly that one.

On every exit run up to glue 1ac02ae the line was NOT RUN: it undid whichever change in the log was
still undoable, and the log the assistant exit test leaves holds only changes its publishes
superseded (M15 rule 7). These drive ``assistant_undo`` against a fake M06/M15 that applies that
rule, so nothing here needs a stack or a key.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "integration"))
from assistant_undo import NotRun, undo_an_assistant_change  # noqa: E402

STUB = "prv_stub"
LIVE = "prv_live"


class FakeStack:
    """Agents with revisions, a change log whose entries are undoable only while their agent is
    still at ``revision_after``, and an assistant that, sent a message in a ``change_agent``
    conversation, appends the quoted sentence to the agent's guidelines and records the change."""

    def __init__(self, assistant_provider: str = LIVE, *, assistant_acts: bool = True,
                 undo_restores: bool = True) -> None:
        self.assistant_provider = assistant_provider
        self.assistant_acts = assistant_acts
        self.undo_restores = undo_restores
        self.agents: dict[str, dict] = {}
        self.convs: dict[str, dict] = {}
        self.changes: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        # What the assistant exit test leaves: a published agent whose build change is superseded.
        self.agents["agt_built"] = {"id": "agt_built", "revision": 6, "guidelines": ""}
        self.changes.append({"id": "ach_old", "conversation_id": "asc_build", "target_id": "agt_built",
                             "operation_id": "updateAgentDraft", "revision_after": 2,
                             "state": "applied", "created_at": "2026-11-26T03:00:00"})

    def code(self, body):
        return (body or {}).get("code")

    def _view(self, c: dict) -> dict:
        agent = self.agents[c["target_id"]]
        return {**c, "undoable": c["state"] == "applied" and agent["revision"] == c["revision_after"]}

    def ok(self, method, path, body=None, expect=(200,), bearer=None):
        status, out = self.api(method, path, body, bearer=bearer)
        assert status in ((expect,) if isinstance(expect, int) else expect), (method, path, status)
        return out

    def api(self, method, path, body=None, bearer=None):
        self.calls.append((method, path))
        route, _, query = path.partition("?")
        if route == "/v1/model-defaults":
            return 200, {"assistant_model": {"provider_id": self.assistant_provider, "model_name": "m"}}
        if method == "POST" and route == "/v1/agents":
            aid = f"agt_{len(self.agents)}"
            self.agents[aid] = {"id": aid, "revision": 1, "guidelines": "", "name": body["name"]}
            return 201, dict(self.agents[aid])
        if route.startswith("/v1/agents/") and route.endswith("/lock"):
            return 204, None
        if method == "GET" and route.startswith("/v1/agents/"):
            return 200, dict(self.agents[route.rsplit("/", 1)[1]])
        if method == "POST" and route == "/v1/assistant/conversations":
            cid = f"asc_{len(self.convs)}"
            self.convs[cid] = {"id": cid, "mode": body["mode"], "target_id": body["target_id"],
                               "run_id": f"run_{cid}"}
            return 201, dict(self.convs[cid])
        if method == "GET" and route.startswith("/v1/assistant/conversations/"):
            return 200, dict(self.convs[route.rsplit("/", 1)[1]])
        if method == "POST" and route.endswith("/messages"):
            cid = route.split("/")[4]
            conv = self.convs[cid]
            if self.assistant_acts and conv["mode"] == "change_agent":
                agent = self.agents[conv["target_id"]]
                sentence = body["text"].split('"')[1]
                agent["before"] = agent["guidelines"]
                agent["guidelines"] += sentence
                agent["revision"] += 1
                self.changes.append({"id": f"ach_{len(self.changes)}", "conversation_id": cid,
                                     "target_id": agent["id"], "operation_id": "updateAgentDraft",
                                     "revision_after": agent["revision"], "state": "applied",
                                     "created_at": "2026-11-26T04:00:00"})
            return 202, {"seq": 1}
        if method == "GET" and route == "/v1/assistant/changes":
            want = dict(kv.split("=", 1) for kv in query.split("&") if kv)
            rows = [c for c in self.changes
                    if "conversation_id" not in want or c["conversation_id"] == want["conversation_id"]]
            return 200, {"items": [self._view(c) for c in rows]}
        if method == "POST" and route.endswith("/undo"):
            cid = route.split("/")[4]
            change = next(c for c in self.changes if c["id"] == cid)
            if not self._view(change)["undoable"]:
                return 409, {"code": "assistant.change_superseded"}
            change["state"] = "undone"
            agent = self.agents[change["target_id"]]
            if self.undo_restores:
                agent["guidelines"] = agent.pop("before", "")
            agent["revision"] += 1
            return 200, self._view(change)
        raise AssertionError(f"unexpected call {method} {path}")


def run(stack: FakeStack) -> dict:
    return undo_an_assistant_change(stack, "sess", stub_provider_id=STUB, bound_s=100, poll_s=1,
                                    sleep=lambda s: None, now=_clock())


def _clock():
    t = [0.0]

    def now() -> float:
        t[0] += 1
        return t[0]
    return now


class UndoLineTests(unittest.TestCase):
    def test_it_undoes_a_change_it_made_itself(self):
        """**The NOT RUN on every exit run.** The only change in the log before the line runs is a
        superseded build change; the line must not depend on it and must not skip."""
        stack = FakeStack()
        self.assertFalse(any(stack._view(c)["undoable"] for c in stack.changes))
        done = run(stack)
        self.assertEqual(done["change"]["state"], "applied")
        undone = [c for c in stack.changes if c["state"] == "undone"]
        self.assertEqual([c["id"] for c in undone], [done["change"]["id"]])
        self.assertNotEqual(done["change"]["id"], "ach_old")
        self.assertNotIn(done["marker"], json.dumps(stack.agents[done["agent_id"]]))
        self.assertTrue(any(m == "POST" and p == "/v1/assistant/conversations" for m, p in stack.calls))

    def test_a_stub_assistant_model_is_not_run(self):
        with self.assertRaises(NotRun) as said:
            run(FakeStack(assistant_provider=STUB))
        self.assertIn("NOT RUN", str(said.exception))

    def test_an_assistant_that_changes_nothing_fails(self):
        with self.assertRaises(AssertionError) as said:
            run(FakeStack(assistant_acts=False))
        self.assertIn("no undoable change", str(said.exception))

    def test_an_undo_that_leaves_the_marker_fails(self):
        with self.assertRaises(AssertionError) as said:
            run(FakeStack(undo_restores=False))
        self.assertIn("still holds", str(said.exception))

    def test_the_exit_check_calls_it(self):
        body = (ROOT / "tests/integration/test_phase3_exit.py").read_text()
        at = body.index("def test_assistant_change_undone(")
        self.assertIn("undo_an_assistant_change(p, session(p)", body[at:at + 1200])


if __name__ == "__main__":
    unittest.main()
