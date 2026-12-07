# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""An OpenAI-compatible model stub for the slices' smoke and E2E runs (S9, S18). Never part of the
install: `compose.yaml` beside this file is an overlay passed only by the scripts that use it.

    python3 -I stub.py        # settings from the environment, below

What it answers, and nothing else:

* ``GET /v1/models`` -- the model list M04 reads when the provider is tested (``openai_compatible``
  reads ``<base>/models``, ids from ``data[].id``): ``stub-1``, and ``stub-error`` for the failure
  variant.
* ``POST /v1/chat/completions`` -- a non-streaming chat completion whose answer is
  ``STUB-ANSWER: <the last user turn>``, followed by `` (earlier: <turn> | <turn>)`` naming every
  earlier user turn of the request when there is one (slice 3, S39: a follow-up whose request
  carries the conversation answers with what was said before, so "it remembered" shows on the
  screen as well as in the recorded request), after holding it ``OAF_STUB_HOLD_S`` seconds (3 by default,
  so a run is still running while the demo looks inside its box). Model ``stub-error`` answers 500
  instead: the plan's failure variant, which must surface as ``engine.llm_error``. A streaming
  request is refused 400 rather than answered in a shape nobody tested.
* **Scripted tool mode** (slice 2, S18): models ``stub-tools``, ``stub-tools-hold-first`` and
  ``stub-tools-hold-last`` answer like an agent that edits a repository, one model call per step,
  choosing the step by the number of ``role: tool`` results already in the request. This is the
  **implementer script**; slice 4 (S39) also names it ``stub-implementer`` and
  ``stub-implementer-hold-last``:

  ====  ==============================================================================
  0     a ``files_list`` tool call
  1     a ``files_read`` tool call for ``README.md`` (the clone is outside content, so the
        engine must mark it untrusted)
  2     a ``files_write`` tool call writing ``HELLO.md``
  3     a ``git_open_pull_request`` tool call
  4+    a final text answer naming the pull request from the last tool result, or the
        error it carried
  ====  ==============================================================================

  The names are the engine's wire names (the tool id with ``.`` replaced by ``_``), in OpenAI's
  ``tool_calls`` shape. A step is refused 400 when the request does not offer the tool the step
  calls: a stub that called a tool the engine never sent would pass a test of nothing.
  ``-hold-first`` holds step 0 (the box has cloned and not yet changed anything) and ``-hold-last``
  holds the script's final answer (here step 4: the pull request is open and the run is still
  running) until ``POST /stub/release``, or ``OAF_STUB_GATE_S`` seconds (90 by default), so an E2E
  can look inside the box, or try what the box must not be able to do, while the run is known to
  be in that state.
* **The reviewer script** (slice 4, S39): models ``stub-reviewer`` and ``stub-reviewer-hold-last``
  review the pull request the run's input names (``pull_request.number`` in the JSON block the
  minimal engine renders after the message; a request that names none is refused 400):

  ====  ==============================================================================
  0     a ``github_get_pull_request_files`` tool call for that number
  1     a ``github_post_pull_request_review`` tool call, verdict ``comment``, whose body
        names the files step 0 returned
  2+    a final text answer naming the posted review's verdict and link, or the error
  ====  ==============================================================================
* **The assistant script** (OpenAgenticFramework#401): model ``stub-assistant-tool`` answers like
  the meta assistant using one tool of its pinned ``oaf/assistant`` package:

  ====  ==============================================================================
  0     an ``agents_list`` tool call (``agents.list``, read-only, no arguments)
  1+    a final text answer, ``ASSISTANT-TOOL-RAN: `` and the count of agents the tool
        result listed, or ``ASSISTANT-TOOL-FAILED: `` and the error code it carried
  ====  ==============================================================================
* ``POST /stub/release`` -- releases every held step. No key: it is a control of the test, and it
  can only make a held answer arrive sooner.
* ``GET /stub/chats`` -- every chat request answered with ``stub-1`` (slice 3, S39), oldest first:
  its ``messages`` as ``[{role, text}]``, the text of each message's text parts. How the chat E2E
  shows the second run's model request carried the first turn. At most ``MAX_RECORDED`` are kept,
  the oldest dropped first. Request bodies carry no key, so nothing secret is recorded.
* ``GET /stub/requests`` -- how many model and chat requests carried the key and how many were
  refused, each per route. Per route because a refused model listing is expected: M4 vets a
  provider's address with the same request and no credential before it sends the key (oaf-api
  ``m04_providers/egress.py``), so every key test is one refused and one authorized listing. This is how a test shows the key reached the stub -- from the broker, which is the only
  thing that holds it -- without the stub ever repeating the key. It also lists the tool-mode
  steps answered, in order (``steps``), how many steps are being held right now
  (``holding``), and how many plain answers are inside their ``OAF_STUB_HOLD_S`` hold right now
  (``answering``).

**It requires its key.** Every request but the counter needs ``Authorization: Bearer <key>``, the
key from ``OAF_STUB_KEY``, compared in constant time; anything else is 401 and counted as refused.
A stub that answered without the key would pass a test whose whole point is that the broker added
it. With no ``OAF_STUB_KEY`` it refuses to start: an empty key would be one that everything holds.

Standard library only, so it runs in a bare pinned Python image and under ``python3 -I`` in the
unit tests.
"""

from __future__ import annotations

import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWER_PREFIX = "STUB-ANSWER: "
EARLIER_PREFIX = " (earlier: "
# Tool mode's models, each to its script and what it holds: a step index, LAST (the script's final
# answer, and any call after it), or None for no hold.
LAST = "last"
IMPLEMENTER, REVIEWER, ASSISTANT = "implementer", "reviewer", "assistant"
TOOL_MODELS = {
    "stub-tools": (IMPLEMENTER, None),
    "stub-tools-hold-first": (IMPLEMENTER, 0),
    "stub-tools-hold-last": (IMPLEMENTER, LAST),
    "stub-implementer": (IMPLEMENTER, None),
    "stub-implementer-hold-last": (IMPLEMENTER, LAST),
    "stub-reviewer": (REVIEWER, None),
    "stub-reviewer-hold-last": (REVIEWER, LAST),
    "stub-assistant-tool": (ASSISTANT, None),
}
# The index of each script's final answer.
FINAL_STEP = {IMPLEMENTER: 4, REVIEWER: 2, ASSISTANT: 1}
MODELS = ("stub-1", "stub-error", *TOOL_MODELS)
# The chat requests ``GET /stub/chats`` keeps, newest last.
MAX_RECORDED = 200
ERROR_MODEL = "stub-error"
# What tool mode writes, and the file it reads: the seeded repository's one file (github-stub).
HELLO_PATH = "HELLO.md"
HELLO_TEXT = "hello\n"
READ_PATH = "README.md"
PR_TITLE = "Add HELLO.md"
PR_ANSWER_PREFIX = "Opened pull request "
PR_FAILED_PREFIX = "The pull request was not opened: "
# The reviewer script's verdict and its answers.
REVIEW_VERDICT = "comment"
REVIEW_ANSWER_PREFIX = "Posted review "
REVIEW_FAILED_PREFIX = "The review was not posted: "
# The assistant script's tool and its answers.
ASSISTANT_TOOL = "agents_list"
ASSISTANT_RAN_PREFIX = "ASSISTANT-TOOL-RAN: "
ASSISTANT_FAILED_PREFIX = "ASSISTANT-TOOL-FAILED: "
# A request body above this is refused before it is read: the stub never needs more, and an unbounded
# read is how a test fixture becomes the thing that hangs a job.
MAX_BODY = 1_048_576


class Counts:
    """What the stub was asked, shared by every handler thread; and the gate held steps wait on."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.authorized = {"models": 0, "chat": 0}
        self.refused = {"models": 0, "chat": 0}
        self.steps: list[int] = []
        self.chats: list[dict] = []
        self.holding = 0
        # Plain answers inside their ``OAF_STUB_HOLD_S`` hold right now: how the workflow chaos
        # suite knows an agent node's model call is in flight before it strikes.
        self.answering = 0
        self._release = threading.Event()

    def hit(self, what: str, authorized: bool) -> None:
        with self._lock:
            (self.authorized if authorized else self.refused)[what] += 1

    def step(self, index: int) -> None:
        with self._lock:
            self.steps.append(index)

    def record(self, model: str, messages: object) -> None:
        with self._lock:
            self.chats.append({"model": model, "messages": message_texts(messages)})
            del self.chats[:-MAX_RECORDED]

    def recorded(self) -> list[dict]:
        with self._lock:
            return [dict(c) for c in self.chats]

    def hold(self, gate_s: float) -> bool:
        """Wait for ``release`` or ``gate_s`` seconds; ``True`` when released. The event is cleared
        when the last held step leaves, so a release frees the steps held now and not later ones."""
        with self._lock:
            self.holding += 1
        try:
            return self._release.wait(gate_s)
        finally:
            with self._lock:
                self.holding -= 1
                if self.holding == 0:
                    self._release.clear()

    def release(self) -> int:
        with self._lock:
            held = self.holding
            if held:
                self._release.set()
            return held

    def answering_now(self, delta: int) -> None:
        with self._lock:
            self.answering += delta

    def snapshot(self) -> dict:
        with self._lock:
            return {"authorized": dict(self.authorized), "refused": dict(self.refused),
                    "steps": list(self.steps), "holding": self.holding, "answering": self.answering}


def _text(content: object) -> str | None:
    """A message's text: the bare string, or its ``text`` parts joined; ``None`` for anything else."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [p.get("text") for p in content
                 if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)]
        return "".join(texts) if texts else None
    return None


def message_texts(messages: object) -> list[dict]:
    """``[{role, text}]`` for every message, as ``GET /stub/chats`` records them."""
    if not isinstance(messages, list):
        return []
    return [{"role": m.get("role"), "text": _text(m.get("content"))}
            for m in messages if isinstance(m, dict)]


def earlier_user_turns(messages: object) -> list[str]:
    """The text of every ``role: user`` message before the last one, oldest first."""
    if not isinstance(messages, list):
        return []
    users = [_text(m.get("content")) for m in messages if isinstance(m, dict) and m.get("role") == "user"]
    return [u for u in users[:-1] if isinstance(u, str)]


def plain_answer(messages: object, turn: str) -> str:
    """``STUB-ANSWER: <turn>``, plus the earlier user turns when the request carries any."""
    earlier = earlier_user_turns(messages)
    suffix = EARLIER_PREFIX + " | ".join(earlier) + ")" if earlier else ""
    return ANSWER_PREFIX + turn + suffix


def pull_request_number(turn: str) -> int | None:
    """``pull_request.number`` from the JSON block the minimal engine renders after the message
    (oaf-engines ``prompt.build_user_turn``: the message, a blank line, then every other input key
    as one JSON object), or ``None`` when the turn names none."""
    start = turn.rfind("\n\n{")
    block = turn[start + 2:] if start >= 0 else turn
    try:
        data = json.loads(block)
    except ValueError:
        return None
    pr = data.get("pull_request") if isinstance(data, dict) else None
    number = pr.get("number") if isinstance(pr, dict) else None
    return number if isinstance(number, int) and not isinstance(number, bool) and number > 0 else None


def last_user_turn(messages: object) -> str | None:
    """The text of the last ``role: user`` message, or ``None`` when there is no such text.

    Content is a string or a list of typed parts (the kernel's ``openai_chat`` encoder sends the bare
    string for a text-only message, parts otherwise); only ``text`` parts are read.
    """
    if not isinstance(messages, list):
        return None
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            texts = [p.get("text") for p in content
                     if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)]
            return "".join(texts) if texts else None
        return None
    return None


def tool_results(messages: object) -> list[str]:
    """The ``content`` of every ``role: tool`` message, in order (the kernel's ``openai_chat``
    encoder sends one per result, keyed by ``tool_call_id``)."""
    if not isinstance(messages, list):
        return []
    return [m.get("content") if isinstance(m.get("content"), str) else ""
            for m in messages if isinstance(m, dict) and m.get("role") == "tool"]


def offered_tools(tools: object) -> set[str]:
    """The function names the request offers, from OpenAI's ``tools`` list."""
    if not isinstance(tools, list):
        return set()
    names = set()
    for tool in tools:
        if isinstance(tool, dict) and tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            name = tool["function"].get("name")
            if isinstance(name, str):
                names.add(name)
    return names


def script_step(index: int, results: list[str], script: str = IMPLEMENTER,
                number: int | None = None) -> tuple[str | None, dict | None, str | None]:
    """Step ``index`` of a script: ``(tool name, arguments, None)`` for a tool call, or
    ``(None, None, answer)`` for the final text. ``number`` is the reviewer's pull request."""
    if script == REVIEWER:
        return reviewer_step(index, results, number)
    if script == ASSISTANT:
        if index == 0:
            return ASSISTANT_TOOL, {}, None
        return None, None, assistant_answer(results[-1] if results else "")
    if index == 0:
        return "files_list", {}, None
    if index == 1:
        return "files_read", {"path": READ_PATH}, None
    if index == 2:
        return "files_write", {"path": HELLO_PATH, "content": HELLO_TEXT}, None
    if index == 3:
        return "git_open_pull_request", {
            "title": PR_TITLE, "body": "Adds HELLO.md, which says hello."}, None
    return None, None, final_answer(results[-1] if results else "")


def reviewer_step(index: int, results: list[str],
                  number: int | None) -> tuple[str | None, dict | None, str | None]:
    if index == 0:
        return "github_get_pull_request_files", {"number": number}, None
    if index == 1:
        return "github_post_pull_request_review", {
            "number": number, "verdict": REVIEW_VERDICT, "body": review_body(results[0])}, None
    return None, None, review_answer(results[-1] if results else "")


def review_body(files_result: str) -> str:
    """The review's text: the changed files step 0 listed, by name."""
    try:
        body = json.loads(files_result)
    except ValueError:
        body = None
    files = body.get("files") if isinstance(body, dict) else None
    names = [f.get("filename") for f in files or [] if isinstance(f, dict) and isinstance(f.get("filename"), str)]
    if not names:
        return "Read the pull request; it lists no changed files."
    return f"Read {len(names)} changed file(s): {', '.join(names)}. Nothing to add."


def review_answer(last_result: str) -> str:
    """The review tool's result read back: its verdict and link, or its error code."""
    try:
        body = json.loads(last_result)
    except ValueError:
        body = None
    if isinstance(body, dict) and isinstance(body.get("html_url"), str) and isinstance(body.get("verdict"), str):
        return f"{REVIEW_ANSWER_PREFIX}({body['verdict']}): {body['html_url']}"
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return REVIEW_FAILED_PREFIX + str(body["error"].get("code"))
    return REVIEW_FAILED_PREFIX + "no review in the last tool result"


def assistant_answer(last_result: str) -> str:
    """``agents.list``'s result read back: how many agents it listed, or its error code."""
    try:
        body = json.loads(last_result)
    except ValueError:
        body = None
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return ASSISTANT_FAILED_PREFIX + str(body["error"].get("code"))
    items = body.get("items") if isinstance(body, dict) else None
    if isinstance(items, list):
        # The names too, so a reader can tell the listing was the install's own and not just a
        # count (the upgrade test checks the agent its first run published, OpenAgenticFramework#607).
        names = sorted(str(i.get("name")) for i in items if isinstance(i, dict) and i.get("name"))
        return f"{ASSISTANT_RAN_PREFIX}{len(items)} agent(s)" + (f": {', '.join(names)}" if names else "")
    return ASSISTANT_FAILED_PREFIX + "no agent list in the tool result"


def final_answer(last_result: str) -> str:
    """The last tool result (the pull request tool's) read back: its link, or its error code."""
    try:
        body = json.loads(last_result)
    except ValueError:
        body = None
    if isinstance(body, dict) and isinstance(body.get("url"), str) and isinstance(body.get("number"), int):
        return f"{PR_ANSWER_PREFIX}#{body['number']}: {body['url']}"
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return PR_FAILED_PREFIX + str(body["error"].get("code"))
    return PR_FAILED_PREFIX + "no pull request in the last tool result"


def make_handler(key: str, hold_s: float, counts: Counts,
                 quiet: bool = False, gate_s: float = 90.0) -> type[BaseHTTPRequestHandler]:
    expected = f"Bearer {key}".encode()

    class Stub(BaseHTTPRequestHandler):
        server_version = "oaf-llm-stub"

        def log_message(self, fmt: str, *args: object) -> None:
            # The request line only: never a header, so the key is never logged.
            if not quiet:
                sys.stderr.write(f"llm-stub: {self.command} {self.path.split('?', 1)[0]}\n")

        def _send(self, status: int, body: dict) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _error(self, status: int, message: str, kind: str) -> None:
            # OpenAI's error envelope, so a client reading one reads this.
            self._send(status, {"error": {"message": message, "type": kind}})

        def _authorized(self, what: str) -> bool:
            got = self.headers.get("Authorization", "").encode()
            if hmac.compare_digest(got, expected):
                counts.hit(what, True)
                return True
            counts.hit(what, False)
            self._error(401, "missing or wrong key", "invalid_request_error")
            return False

        def do_GET(self) -> None:  # noqa: N802 - the stdlib's name
            path = self.path.split("?", 1)[0]
            if path == "/stub/requests":
                self._send(200, counts.snapshot())
            elif path == "/stub/chats":
                self._send(200, {"chats": counts.recorded()})
            elif path == "/v1/models":
                if self._authorized("models"):
                    self._send(200, {"object": "list", "data": [
                        {"id": m, "object": "model", "created": 0, "owned_by": "oaf-stub"}
                        for m in MODELS]})
            else:
                self._error(404, "not a route of this stub", "not_found")

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] == "/stub/release":
                self._send(200, {"released": counts.release()})
                return
            if self.path.split("?", 1)[0] != "/v1/chat/completions":
                self._error(404, "not a route of this stub", "not_found")
                return
            # The key before the body: a refused request is answered without reading what it sent.
            if not self._authorized("chat"):
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._error(411, "a Content-Length is required", "invalid_request_error")
                return
            if not 0 <= length <= MAX_BODY:
                self._error(413, "request body too large", "invalid_request_error")
                return
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                self._error(400, "the body is not JSON", "invalid_request_error")
                return
            if not isinstance(body, dict):
                self._error(400, "the body is not a JSON object", "invalid_request_error")
                return
            if body.get("stream"):
                self._error(400, "this stub does not stream", "invalid_request_error")
                return
            model = body.get("model")
            turn = last_user_turn(body.get("messages"))
            if model not in MODELS or turn is None:
                self._error(400, "need a stub model and a user turn", "invalid_request_error")
                return
            if model in TOOL_MODELS:
                self._tool_step(model, body, turn)
                return
            counts.answering_now(1)
            try:
                time.sleep(hold_s)
            finally:
                counts.answering_now(-1)
            if model == ERROR_MODEL:
                self._error(500, "the stub was asked to fail", "server_error")
                return
            counts.record(model, body.get("messages"))
            answer = plain_answer(body.get("messages"), turn)
            self._send(200, {
                "id": "chatcmpl-stub",
                "object": "chat.completion",
                "created": 0,
                "model": model,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": answer}}],
                "usage": {"prompt_tokens": len(turn.split()), "completion_tokens": len(turn.split()) + 1,
                          "total_tokens": 2 * len(turn.split()) + 1},
            })

        def _tool_step(self, model: str, body: dict, turn: str) -> None:
            results = tool_results(body.get("messages"))
            index = len(results)
            script, held_at = TOOL_MODELS[model]
            number = None
            if script == REVIEWER:
                number = pull_request_number(turn)
                if number is None:
                    self._error(400, "the request names no pull_request.number to review",
                                "invalid_request_error")
                    return
            name, arguments, answer = script_step(index, results, script, number)
            if name is not None and name not in offered_tools(body.get("tools")):
                self._error(400, f"the request offers no tool {name}", "invalid_request_error")
                return
            if held_at == LAST:
                held = index >= FINAL_STEP[script]
            else:
                held = held_at is not None and index == held_at
            if held:
                counts.hold(gate_s)
            else:
                time.sleep(hold_s)
            counts.step(index)
            if name is not None:
                message = {"role": "assistant", "content": None, "tool_calls": [{
                    "id": f"call_{index}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)}}]}
                finish = "tool_calls"
            else:
                message = {"role": "assistant", "content": answer}
                finish = "stop"
            self._send(200, {
                "id": f"chatcmpl-stub-{index}",
                "object": "chat.completion",
                "created": 0,
                "model": model,
                "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            })

    return Stub


def serve(host: str, port: int, key: str, hold_s: float,
          quiet: bool = False, gate_s: float = 90.0) -> tuple[ThreadingHTTPServer, Counts]:
    """A started-but-not-serving server and its counters; the caller runs ``serve_forever``."""
    if not key:
        raise ValueError("OAF_STUB_KEY is empty; a stub that requires no key proves nothing")
    counts = Counts()
    server = ThreadingHTTPServer((host, port), make_handler(key, hold_s, counts, quiet, gate_s))
    # A held step must not keep the process from exiting.
    server.daemon_threads = True
    return server, counts


def main() -> int:
    key = os.environ.get("OAF_STUB_KEY", "")
    try:
        server, _ = serve(os.environ.get("OAF_STUB_HOST", "0.0.0.0"),
                          int(os.environ.get("OAF_STUB_PORT", "8000")),
                          key, float(os.environ.get("OAF_STUB_HOLD_S", "3")),
                          gate_s=float(os.environ.get("OAF_STUB_GATE_S", "90")))
    except ValueError as exc:
        print(f"llm-stub: refusing to start: {exc}", file=sys.stderr)
        return 78
    print(f"llm-stub: listening on {server.server_address[0]}:{server.server_address[1]}", file=sys.stderr)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
