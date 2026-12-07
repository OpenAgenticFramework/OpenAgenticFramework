# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the thin slice's model stub, tests/fixtures/llm-stub/stub.py. Run from the
repository root:

    python3 -I -m unittest discover -s tests -v

The stub is a test device, and a device that answers without its key, or answers the wrong turn,
would make the slice's E2E pass for a reason other than its name. So these hold it to the three
things the thin-slice plan asks of it: it requires the key, it echoes the user turn, and it fails on
demand; and to what slice 2's scripted tool mode adds (S18): the four tool steps in order under the
engine's wire names, a final answer read from the last tool result, a refusal when the request does
not offer the tool, and a hold that lasts until it is released.
"""

import importlib.util
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

STUB = Path(__file__).resolve().parent / "fixtures" / "llm-stub" / "stub.py"
_spec = importlib.util.spec_from_file_location("llm_stub", STUB)
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)

KEY = "sk-PLANTED-slice"


class _Server(unittest.TestCase):
    """A started stub and the calls the tests make; no tests of its own."""

    def start(self, hold_s: float = 0.0) -> str:
        server, self.counts = stub.serve("127.0.0.1", 0, KEY, hold_s, quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def setUp(self):
        self.base = self.start()

    def call(self, method: str, path: str, body: object = None, key: str | None = KEY,
             base: str | None = None) -> tuple[int, dict]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request((base or self.base) + path, data=data, method=method)
        if key is not None:
            req.add_header("Authorization", f"Bearer {key}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def chat(self, text: str = "What is 2+2?", model: str = "stub-1", **kw) -> tuple[int, dict]:
        return self.call("POST", "/v1/chat/completions", {
            "model": model,
            "messages": [{"role": "system", "content": "Answer briefly."},
                         {"role": "user", "content": text}]}, **kw)


class Stub(_Server):
    # ------------------------------------------------------------------------- it needs its key

    def test_every_model_route_refuses_a_missing_or_wrong_key(self):
        for key in (None, "", "sk-PLANTED-slic", "sk-PLANTED-slice-and-more", "sk-other"):
            with self.subTest(key=key):
                self.assertEqual(self.call("GET", "/v1/models", key=key)[0], 401)
                self.assertEqual(self.chat(key=key)[0], 401)
        # Each refusal counted, and nothing authorized: the counter is what an E2E reads.
        self.assertEqual(self.counts.snapshot(),
                         {"authorized": {"models": 0, "chat": 0},
                          "refused": {"models": 5, "chat": 5}, "steps": [], "holding": 0, "answering": 0})

    def test_the_right_key_is_answered_and_counted(self):
        self.assertEqual(self.call("GET", "/v1/models")[0], 200)
        self.assertEqual(self.chat()[0], 200)
        status, counts = self.call("GET", "/stub/requests", key=None)
        self.assertEqual(status, 200)
        self.assertEqual(counts, {"authorized": {"models": 1, "chat": 1},
                                  "refused": {"models": 0, "chat": 0}, "steps": [], "holding": 0, "answering": 0})
        # And the counter never repeats the key it compares against.
        self.assertNotIn(KEY, json.dumps(counts))

    def test_it_will_not_start_without_a_key(self):
        with self.assertRaises(ValueError):
            stub.serve("127.0.0.1", 0, "", 0)

    # --------------------------------------------------------------------- what it answers with

    def test_the_answer_echoes_the_last_user_turn(self):
        status, body = self.chat("What is 2+2?")
        self.assertEqual(status, 200)
        self.assertEqual(body["choices"][0]["message"],
                         {"role": "assistant", "content": "STUB-ANSWER: What is 2+2?"})
        self.assertEqual(body["choices"][0]["finish_reason"], "stop")
        self.assertIn("usage", body)
        # The LAST user turn, not the first and not the system prompt.
        status, body = self.call("POST", "/v1/chat/completions", {"model": "stub-1", "messages": [
            {"role": "user", "content": "first"}, {"role": "assistant", "content": "x"},
            {"role": "user", "content": [{"type": "text", "text": "sec"}, {"type": "text", "text": "ond"}]}]})
        # Answered with the last turn, and the earlier one named after it (S39).
        self.assertEqual(body["choices"][0]["message"]["content"], "STUB-ANSWER: second (earlier: first)")

    def test_the_model_list_offers_the_answering_and_the_failing_model(self):
        status, body = self.call("GET", "/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual([m["id"] for m in body["data"]],
                         ["stub-1", "stub-error", "stub-tools", "stub-tools-hold-first", "stub-tools-hold-last",
                          "stub-implementer", "stub-implementer-hold-last", "stub-reviewer",
                          "stub-reviewer-hold-last", "stub-assistant-tool"])

    # ------------------------------------------------------------ the chat it records (S39)

    def test_a_single_turn_is_answered_with_no_earlier_part(self):
        # The thin slice's and the first run's assertions read this exact text.
        self.assertEqual(self.chat("What is 2+2?")[1]["choices"][0]["message"]["content"],
                         "STUB-ANSWER: What is 2+2?")

    def test_a_follow_up_names_every_earlier_user_turn_and_no_assistant_turn(self):
        status, body = self.call("POST", "/v1/chat/completions", {"model": "stub-1", "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "My name is Ana"},
            {"role": "assistant", "content": "STUB-ANSWER: My name is Ana"},
            {"role": "user", "content": "I live in Lima"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "What is my name?"}]})
        self.assertEqual(status, 200)
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "STUB-ANSWER: What is my name? (earlier: My name is Ana | I live in Lima)")

    def test_it_records_each_answered_chat_request_in_order(self):
        self.chat("one")
        self.call("POST", "/v1/chat/completions", {"model": "stub-1", "messages": [
            {"role": "user", "content": "one"}, {"role": "assistant", "content": "STUB-ANSWER: one"},
            {"role": "user", "content": [{"type": "text", "text": "two"}]}]})
        status, body = self.call("GET", "/stub/chats", key=None)
        self.assertEqual(status, 200)
        self.assertEqual(body["chats"], [
            {"model": "stub-1", "messages": [{"role": "system", "text": "Answer briefly."},
                                             {"role": "user", "text": "one"}]},
            {"model": "stub-1", "messages": [{"role": "user", "text": "one"},
                                             {"role": "assistant", "text": "STUB-ANSWER: one"},
                                             {"role": "user", "text": "two"}]}])

    def test_a_refused_request_is_not_recorded(self):
        self.chat("secret question", key="sk-other")
        self.chat(model="stub-error")
        self.assertEqual(self.call("GET", "/stub/chats", key=None)[1], {"chats": []})

    def test_the_record_is_bounded_dropping_the_oldest(self):
        for i in range(stub.MAX_RECORDED + 3):
            self.counts.record("stub-1", [{"role": "user", "content": str(i)}])
        kept = self.counts.recorded()
        self.assertEqual(len(kept), stub.MAX_RECORDED)
        self.assertEqual(kept[0]["messages"][0]["text"], "3")

    def test_the_failing_model_answers_500(self):
        status, body = self.chat(model="stub-error")
        self.assertEqual(status, 500)
        self.assertEqual(body["error"]["type"], "server_error")

    def test_what_it_was_not_built_for_is_refused_not_guessed(self):
        self.assertEqual(self.chat(model="gpt-4")[0], 400)
        self.assertEqual(self.call("POST", "/v1/chat/completions",
                                   {"model": "stub-1", "messages": [{"role": "system", "content": "x"}]})[0], 400)
        self.assertEqual(self.call("POST", "/v1/chat/completions",
                                   {"model": "stub-1", "stream": True,
                                    "messages": [{"role": "user", "content": "x"}]})[0], 400)
        self.assertEqual(self.call("GET", "/v1/anything")[0], 404)

    def test_it_holds_the_answer_for_the_configured_time(self):
        # The demo looks inside the box while the run is running, so the hold has to be real.
        held = self.start(hold_s=0.5)
        began = time.monotonic()
        self.assertEqual(self.chat(base=held)[0], 200)
        self.assertGreaterEqual(time.monotonic() - began, 0.5)

    def test_a_plain_answer_is_counted_as_answering_only_while_it_is_held(self):
        # The workflow chaos suite strikes only once the counter says a model call is in flight.
        server, counts = stub.serve("127.0.0.1", 0, KEY, 1.0, quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        caller = threading.Thread(target=self.chat, kwargs={"base": base})
        caller.start()
        deadline = time.monotonic() + 5
        while counts.snapshot()["answering"] != 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(counts.snapshot()["answering"], 1)
        caller.join(10)
        self.assertEqual(counts.snapshot()["answering"], 0)
        self.assertEqual(counts.snapshot()["authorized"]["chat"], 1)



# The engine's wire names for the four built-in tools (oaf-engines `wire_name`: "." becomes "_").
WIRE_TOOLS = [{"type": "function", "function": {"name": n, "parameters": {"type": "object"}}}
              for n in ("files_list", "files_read", "files_write", "git_open_pull_request")]
PR_RESULT = json.dumps({"created": True, "number": 1, "url": "https://github.com/acme/demo/pull/1"})


class ToolMode(_Server):
    """Slice 2's scripted tool mode: one model call per step, chosen by the tool results so far."""

    def messages(self, results: list[str]) -> list[dict]:
        out = [{"role": "system", "content": "Edit the repository."},
               {"role": "user", "content": "Do the task."}]
        for i, content in enumerate(results):
            out.append({"role": "assistant", "content": None, "tool_calls": [
                {"id": f"call_{i}", "type": "function", "function": {"name": "x", "arguments": "{}"}}]})
            out.append({"role": "tool", "tool_call_id": f"call_{i}", "content": content})
        return out

    def step(self, results: list[str], model: str = "stub-tools", tools=WIRE_TOOLS,
             base: str | None = None) -> tuple[int, dict]:
        return self.call("POST", "/v1/chat/completions",
                         {"model": model, "messages": self.messages(results), "tools": tools}, base=base)

    def test_the_script_calls_the_four_tools_in_order_then_names_the_pull_request(self):
        results: list[str] = []
        calls = []
        for want_name in ("files_list", "files_read", "files_write", "git_open_pull_request"):
            status, body = self.step(results)
            self.assertEqual(status, 200, body)
            choice = body["choices"][0]
            self.assertEqual(choice["finish_reason"], "tool_calls")
            (call,) = choice["message"]["tool_calls"]
            self.assertEqual(call["type"], "function")
            self.assertEqual(call["function"]["name"], want_name)
            calls.append((want_name, json.loads(call["function"]["arguments"])))
            results.append(PR_RESULT if want_name == "git_open_pull_request" else "{}")
        self.assertEqual(calls[1][1], {"path": "README.md"})
        self.assertEqual(calls[2][1], {"path": "HELLO.md", "content": "hello\n"})
        self.assertEqual(calls[3][1]["title"], "Add HELLO.md")
        status, body = self.step(results)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["choices"][0]["finish_reason"], "stop")
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "Opened pull request #1: https://github.com/acme/demo/pull/1")
        self.assertEqual(self.counts.snapshot()["steps"], [0, 1, 2, 3, 4])

    def test_a_failed_pull_request_tool_is_named_in_the_answer(self):
        results = ["{}", "{}", "{}", json.dumps({"error": {"code": "git.push_failed", "message": "x"}})]
        status, body = self.step(results)
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "The pull request was not opened: git.push_failed")

    def test_a_step_whose_tool_the_request_does_not_offer_is_refused(self):
        # Dotted names are the tool ids, not the wire names: an engine that sent those has not
        # done the renaming the providers need, and the stub must not paper over it.
        dotted = [{"type": "function", "function": {"name": "files.list"}}]
        self.assertEqual(self.step([], tools=dotted)[0], 400)
        self.assertEqual(self.step([], tools=None)[0], 400)
        only_list = WIRE_TOOLS[:1]
        self.assertEqual(self.step([], tools=only_list)[0], 200)
        self.assertEqual(self.step(["{}"], tools=only_list)[0], 400)  # step 1 needs files_read
        # The final answer calls no tool, so it needs none offered.
        self.assertEqual(self.step(["{}"] * 3 + [PR_RESULT], tools=None)[0], 200)

    def test_tool_mode_requires_the_key_too(self):
        status, _ = self.call("POST", "/v1/chat/completions",
                              {"model": "stub-tools", "messages": self.messages([]), "tools": WIRE_TOOLS},
                              key="sk-other")
        self.assertEqual(status, 401)
        self.assertEqual(self.counts.snapshot()["steps"], [])

    def _held_step(self, model: str, results: list[str]) -> tuple[threading.Thread, list]:
        out: list = []
        thread = threading.Thread(target=lambda: out.append(self.step(results, model=model)), daemon=True)
        thread.start()
        return thread, out

    def _wait_holding(self, n: int) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.counts.snapshot()["holding"] == n:
                return
            time.sleep(0.02)
        self.fail(f"the stub is not holding {n} step(s): {self.counts.snapshot()}")

    def test_hold_first_holds_step_zero_until_released(self):
        thread, out = self._held_step("stub-tools-hold-first", [])
        self._wait_holding(1)
        time.sleep(0.2)
        self.assertEqual(out, [], "a held step answered before it was released")
        status, body = self.call("POST", "/stub/release", key=None)
        self.assertEqual((status, body), (200, {"released": 1}))
        thread.join(5)
        self.assertEqual(out[0][0], 200)
        self.assertEqual(self.counts.snapshot()["holding"], 0)
        # Only step 0 is held: step 1 answers at once.
        began = time.monotonic()
        self.assertEqual(self.step(["{}"], model="stub-tools-hold-first")[0], 200)
        self.assertLess(time.monotonic() - began, 2)

    def test_hold_last_holds_the_final_answer_and_not_the_tool_steps(self):
        for results in ([], ["{}"], ["{}"] * 2, ["{}"] * 3):
            began = time.monotonic()
            self.assertEqual(self.step(results, model="stub-tools-hold-last")[0], 200)
            self.assertLess(time.monotonic() - began, 2)
        thread, out = self._held_step("stub-tools-hold-last", ["{}"] * 3 + [PR_RESULT])
        self._wait_holding(1)
        self.assertEqual(out, [])
        self.call("POST", "/stub/release", key=None)
        thread.join(5)
        self.assertEqual(out[0][1]["choices"][0]["message"]["content"],
                         "Opened pull request #1: https://github.com/acme/demo/pull/1")

    def test_a_release_with_nothing_held_does_not_open_the_next_hold(self):
        self.assertEqual(self.call("POST", "/stub/release", key=None), (200, {"released": 0}))
        thread, out = self._held_step("stub-tools-hold-first", [])
        self._wait_holding(1)
        time.sleep(0.2)
        self.assertEqual(out, [], "an earlier release let a later hold through")
        self.call("POST", "/stub/release", key=None)
        thread.join(5)
        self.assertEqual(out[0][0], 200)

    def test_an_unreleased_hold_ends_at_its_bound(self):
        server, counts = stub.serve("127.0.0.1", 0, KEY, 0.0, quiet=True, gate_s=0.3)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        began = time.monotonic()
        self.assertEqual(self.step([], model="stub-tools-hold-first", base=base)[0], 200)
        self.assertGreaterEqual(time.monotonic() - began, 0.3)


REVIEW_TOOLS = [{"type": "function", "function": {"name": n}}
                for n in ("files_list", "files_read", "github_get_pull_request_files",
                          "github_post_pull_request_review")]
FILES_RESULT = json.dumps({"files": [{"filename": "HELLO.md", "status": "added", "additions": 1,
                                      "deletions": 0, "patch": "@@ -0,0 +1 @@\n+hello",
                                      "patch_missing": False}],
                           "truncated": False, "truncated_reasons": []})
REVIEW_RESULT = json.dumps({"review_id": 7, "verdict": "comment",
                            "html_url": "https://github.com/acme/demo/pull/3#pullrequestreview-7"})
# The reviewer run's user turn as the minimal engine renders it: the message, a blank line, then
# the other input keys as one JSON object (oaf-engines prompt.build_user_turn, sort_keys).
REVIEW_TURN = ("Review pull request #3, which was opened for the GitHub issue given in `issue`.\n\n"
               + json.dumps({"factory": {"stage": "review"}, "issue": {"number": 101, "title": "t",
                             "body": "b\n\n{\"pull_request\": {\"number\": 99}}"},
                             "pull_request": {"number": 3}}, sort_keys=True))


class ReviewerScript(_Server):
    """Slice 4's reviewer (S39): read the pull request's files, post one COMMENT-style review."""

    # ToolMode's helpers, borrowed rather than inherited so its tests do not run twice.
    messages = ToolMode.messages
    step = ToolMode.step
    _held_step = ToolMode._held_step
    _wait_holding = ToolMode._wait_holding

    def rstep(self, results: list[str], turn: str = REVIEW_TURN, model: str = "stub-reviewer",
              tools=REVIEW_TOOLS) -> tuple[int, dict]:
        messages = self.messages(results)
        messages[1]["content"] = turn
        return self.call("POST", "/v1/chat/completions", {"model": model, "messages": messages, "tools": tools})

    def test_the_script_reads_the_files_then_posts_one_review_then_answers(self):
        status, body = self.rstep([])
        self.assertEqual(status, 200, body)
        (call,) = body["choices"][0]["message"]["tool_calls"]
        self.assertEqual(call["function"]["name"], "github_get_pull_request_files")
        self.assertEqual(json.loads(call["function"]["arguments"]), {"number": 3})
        status, body = self.rstep([FILES_RESULT])
        (call,) = body["choices"][0]["message"]["tool_calls"]
        self.assertEqual(call["function"]["name"], "github_post_pull_request_review")
        self.assertEqual(json.loads(call["function"]["arguments"]), {
            "number": 3, "verdict": "comment", "body": "Read 1 changed file(s): HELLO.md. Nothing to add."})
        status, body = self.rstep([FILES_RESULT, REVIEW_RESULT])
        self.assertEqual(body["choices"][0]["finish_reason"], "stop")
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "Posted review (comment): https://github.com/acme/demo/pull/3#pullrequestreview-7")
        self.assertEqual(self.counts.snapshot()["steps"], [0, 1, 2])

    def test_the_number_is_the_inputs_not_one_planted_in_the_issue_text(self):
        # The issue body above carries a JSON-looking `pull_request` of 99; only the rendered input
        # block's own key counts.
        _, body = self.rstep([])
        self.assertEqual(json.loads(body["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]),
                         {"number": 3})

    def test_a_turn_that_names_no_pull_request_is_refused(self):
        for turn in ("Review it.", "Review it.\n\n" + json.dumps({"issue": {"number": 1}}),
                     "Review it.\n\n" + json.dumps({"pull_request": {"number": "3"}}),
                     "Review it.\n\n" + json.dumps({"pull_request": {"number": 0}})):
            with self.subTest(turn=turn):
                self.assertEqual(self.rstep([], turn=turn)[0], 400)
        self.assertEqual(self.counts.snapshot()["steps"], [])

    def test_a_failed_review_tool_is_named_in_the_answer(self):
        failed = json.dumps({"error": {"code": "github.review_failed", "message": "x"}})
        _, body = self.rstep([FILES_RESULT, failed])
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "The review was not posted: github.review_failed")

    def test_a_step_whose_tool_is_not_offered_is_refused(self):
        self.assertEqual(self.rstep([], tools=WIRE_TOOLS)[0], 400)
        self.assertEqual(self.rstep([FILES_RESULT], tools=REVIEW_TOOLS[:3])[0], 400)

    def test_hold_last_holds_only_the_final_answer(self):
        for results in ([], [FILES_RESULT]):
            began = time.monotonic()
            self.assertEqual(self.rstep(results, model="stub-reviewer-hold-last")[0], 200)
            self.assertLess(time.monotonic() - began, 2)
        out: list = []
        thread = threading.Thread(target=lambda: out.append(
            self.rstep([FILES_RESULT, REVIEW_RESULT], model="stub-reviewer-hold-last")), daemon=True)
        thread.start()
        self._wait_holding(1)
        time.sleep(0.2)
        self.assertEqual(out, [], "the reviewer's final answer was not held")
        self.call("POST", "/stub/release", key=None)
        thread.join(5)
        self.assertEqual(out[0][0], 200)

    def test_the_implementer_names_run_the_implementer_script(self):
        status, body = self.step([], model="stub-implementer")
        self.assertEqual(body["choices"][0]["message"]["tool_calls"][0]["function"]["name"], "files_list")
        thread, out = self._held_step("stub-implementer-hold-last", ["{}"] * 3 + [PR_RESULT])
        self._wait_holding(1)
        self.assertEqual(out, [])
        self.call("POST", "/stub/release", key=None)
        thread.join(5)
        self.assertEqual(out[0][1]["choices"][0]["message"]["content"],
                         "Opened pull request #1: https://github.com/acme/demo/pull/1")


class AssistantScript(_Server):
    """The meta assistant's one package tool (OpenAgenticFramework#401): ``agents_list``, then an
    answer that reads its result back."""

    messages = ToolMode.messages
    step = ToolMode.step
    TOOLS = [{"type": "function", "function": {"name": "agents_list"}},
             {"type": "function", "function": {"name": "runs_get"}}]

    def test_it_calls_agents_list_then_counts_what_it_listed(self):
        status, body = self.step([], model="stub-assistant-tool", tools=self.TOOLS)
        self.assertEqual(status, 200, body)
        (call,) = body["choices"][0]["message"]["tool_calls"]
        self.assertEqual((call["function"]["name"], json.loads(call["function"]["arguments"])),
                         ("agents_list", {}))
        listed = json.dumps({"items": [{"id": "agt_1"}, {"id": "agt_2"}], "next_cursor": None})
        status, body = self.step([listed], model="stub-assistant-tool", tools=self.TOOLS)
        self.assertEqual(body["choices"][0]["finish_reason"], "stop")
        self.assertEqual(body["choices"][0]["message"]["content"], "ASSISTANT-TOOL-RAN: 2 agent(s)")

    def test_a_failed_tool_is_named_and_an_unoffered_tool_is_refused(self):
        failed = json.dumps({"error": {"code": "platform.unavailable", "message": "x"}})
        status, body = self.step([failed], model="stub-assistant-tool", tools=self.TOOLS)
        self.assertEqual(body["choices"][0]["message"]["content"],
                         "ASSISTANT-TOOL-FAILED: platform.unavailable")
        # An assistant run whose box offered no package tool must not look like one that ran it.
        self.assertEqual(self.step([], model="stub-assistant-tool", tools=self.TOOLS[1:])[0], 400)
        self.assertEqual(self.step([], model="stub-assistant-tool", tools=None)[0], 400)


if __name__ == "__main__":
    unittest.main()
