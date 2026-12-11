# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The speed probe's timing math (scripts/speed_probe.py): run events in, table rows out.

    python3 -I -m unittest discover -s tests -v

Nothing here talks to a platform; the live run is the script itself.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import speed_probe as probe  # noqa: E402

CREATED = "2026-12-11T10:00:00.000Z"


def ev(at: float, kind: str, **payload) -> dict:
    """An event ``at`` seconds after CREATED."""
    m, s = divmod(at, 60)
    return {"type": kind, "time": f"2026-12-11T10:{int(m):02d}:{s:06.3f}Z", "payload": payload}


# Two messages: the first sent before the box is up, one model call, one tool, then the answer;
# the second picked up by the warm box and answered with no tool.
EVENTS = [
    ev(0.5, "run.run.queued"),
    ev(1.0, "run.input.received", seq=1),
    ev(3.0, "run.run.started"),
    ev(7.0, "run.engine.started"),
    ev(8.0, "run.input.accepted", seq=1),
    ev(8.5, "run.llm_call.started", step=1),
    ev(10.5, "run.llm_call.completed", latency_ms=1900),
    ev(11.0, "run.tool_call.started", tool_id="agents.list"),
    ev(11.25, "run.tool_call.completed", tool_id="agents.list"),
    ev(12.0, "run.llm_call.started", step=2),
    ev(15.0, "run.llm_call.completed"),
    ev(15.5, "run.output.produced"),
    ev(20.0, "run.input.received", seq=2),
    ev(20.75, "run.input.accepted", seq=2),
    ev(21.0, "run.llm_call.started", step=3),
    ev(23.0, "run.llm_call.completed"),
    ev(23.25, "run.output.produced"),
]


def table(rows: list[dict]) -> dict[tuple[str, str], float | None]:
    return {(r["phase"], r["step"]): r["seconds"] for r in rows}


class Analyse(unittest.TestCase):
    def test_every_span_from_the_events(self):
        got = table(probe.analyse(EVENTS, CREATED, [1, 2]))
        self.assertEqual(got, {
            ("start", "request -> run.run.queued"): 0.5,
            ("start", "run.run.queued -> run.run.started (box start)"): 2.5,
            ("start", "run.run.started -> run.engine.started (engine start)"): 4.0,
            ("message 1", "message input 1 received -> accepted (pickup)"): 7.0,
            ("message 1", "model call 1 (box timed 1.90)"): 2.0,
            ("message 1", "tool call 1 agents.list"): 0.25,
            ("message 1", "tool call 1 agents.list done -> next model call"): 0.75,
            ("message 1", "model call 2"): 3.0,
            ("message 1", "total: user send -> run.output.produced"): 14.5,
            ("message 2", "message input 2 received -> accepted (pickup)"): 0.75,
            ("message 2", "model call 3"): 2.0,
            ("message 2", "total: user send -> run.output.produced"): 3.25,
        })

    def test_rows_are_grouped_by_phase_and_events_may_arrive_out_of_order(self):
        rows = probe.analyse(list(reversed(EVENTS)), CREATED, [1, 2])
        phases = [r["phase"] for r in rows]
        self.assertEqual(phases, sorted(phases, key=lambda p: 0 if p == "start" else int(p.split()[-1])))
        self.assertEqual(table(rows)[("message 2", "total: user send -> run.output.produced")], 3.25)

    def test_a_card_answer_is_an_input_but_not_a_message(self):
        events = EVENTS[:12] + [ev(16.0, "run.input.received", seq=2), ev(16.5, "run.input.accepted", seq=2)]
        got = table(probe.analyse(events, CREATED, [1]))
        self.assertEqual(got[("message 1", "other input 2 received -> accepted (pickup)")], 0.5)
        self.assertNotIn(("message 2", "total: user send -> run.output.produced"), got)

    def test_an_unanswered_message_has_no_total_rather_than_a_wrong_one(self):
        got = table(probe.analyse(EVENTS[:14], CREATED, [1, 2]))
        self.assertEqual(got[("message 1", "total: user send -> run.output.produced")], 14.5)
        # Message 2 was taken but never answered: the earlier output must not be counted for it.
        self.assertIsNone(got[("message 2", "total: user send -> run.output.produced")])

    def test_render_and_json_carry_the_same_numbers(self):
        rows = probe.analyse(EVENTS, CREATED, [1, 2])
        text = probe.render(rows)
        self.assertIn("14.50", text)
        self.assertIn("3.25", text)
        self.assertEqual(json.loads(json.dumps(rows)), rows)


class Creds(unittest.TestCase):
    def test_labelled_and_bare_forms(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c"
            p.write_text("email: a@example.test\npassword: pw: with colon\n")
            self.assertEqual(probe.read_creds(str(p)), {"email": "a@example.test", "password": "pw: with colon"})
            p.write_text("a@example.test\nsecret\n")
            self.assertEqual(probe.read_creds(str(p)), {"email": "a@example.test", "password": "secret"})
            p.write_text("only one line\n")
            with self.assertRaises(probe.Fail):
                probe.read_creds(str(p))


if __name__ == "__main__":
    unittest.main()
