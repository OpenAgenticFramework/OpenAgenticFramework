# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The thin slice's glue check (S9; plan 2026-11-08-thin-slice.md, section 1): a published agent
answers a prompt in one sealed box, through the broker, and the answer shows in the UI.

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=agent_slice`, inside the pinned Playwright
image, against a fresh `docker compose up` of the generated compose.yaml plus two test overlays: the
first-run provider stub and the model stub (tests/fixtures/llm-stub/). Like the first-run test it
reads the setup link from stdin and never writes it anywhere.

It reuses the first-run test whole for the part they share. Setup is not a precondition this test
may assume: a clean install reaches Home through the setup screens, and the two-factor secret that
lets the browser sign in exists only inside that drive. So `AgentSlice` IS a `FirstRun`, drives the
same screens to Home, and then does what the demo does:

  1. admit the model stub through the operator egress allowlist, for route kinds `key_test` (its
     model list) and `provider` (the run's call through the broker), alongside the first-run
     stub's entry, since the allowlist is written whole;
  2. add the provider "Stub" (`openai_compatible`, key `sk-PLANTED-slice`) and pass its live test;
  3. as a person would on the redesigned UI (oaf-ui, glue#161): Settings > Models, "New agents use"
     stub-1 (Stub); on `/agents`, New agent, Blank, Create draft; on the agent page, Edit >
     Configuration, write its Instructions (a blank draft has none, and gets no system turn), then
     Edit > AI & Tools, turn on "Remember earlier turns of a conversation" (the switch lives there,
     beside the engine that has to declare it, not in the Memory section, which lists notes and
     threads); Publish -- version 1, with both, as the API then reads it;
  4. in the Chat panel, ask "What is 2+2?" and follow "Open the run" while the turn is in flight, to
     `/runs/run_...` without a reload;
  5. watch the badge reach succeeded in the same document, every state it showed (the chat turn's
     badge, then the run page's) in lifecycle order (the UI shows the status each poll returns, so a
     run claimed before the first poll never shows queued: the badge is not where the order is
     proved); the run is of Published v1;
  6. read `STUB-ANSWER: What is 2+2?` in the Answer section and Preparing, Thinking and Answered in
     its Steps;
  7. reload and read the same final state;
  8. and outside the browser: the run reads `succeeded` through the API, its stored lifecycle
     events are queued, started and succeeded in that order, and the stub counted the chat call as
     carrying its key -- which only the broker could have added.

Then slice 3's chat (S39; plan 2026-11-12-slices-3-4.md, section 1, the slice 3 demo):

  9. the run page links to its agent; its Chat opens on the conversation the first question
     started (a published version without conversation memory has no conversations to pick);
 10. after New chat, "My name is Ana", then "What is my name?": both answers appear, and the
     second names the first turn, because the model stub answers with every earlier user turn of
     the request it got;
 11. the stub's record of the requests (`GET /stub/chats`) is the evidence, not the screen: the
     second chat request carries the first turn and its answer, between the system turn and the new
     question, and the first carried no earlier turn;
 12. a reload shows both turns again (the history is the API's, not the page's);
 13. the agent's two chat runs carry one thread, and the Runs list shows both, newest first, with
     the agent's name.

Then one assistant conversation (3 Dec 2026, glue#751/#752): the assistant's model set to the stub's
``stub-assistant-tool``, one message, and its run must reach a model call and answer with
``agents.list``'s result. A run that ends first (``engine_spec_invalid`` at its claim, say) fails it.

The demo's other outside-the-browser checks (no key anywhere in the box, nothing labelled with the
run left behind, the box's broker token refused afterwards) need the container engine, which this
process does not have; they belong to the driver script and are not claimed here.
"""

from __future__ import annotations

import json
import os
import re
import time
import unittest
import urllib.error
import urllib.request
from urllib.parse import urlparse

from playwright.sync_api import Page, expect, sync_playwright

import test_first_run
from test_first_run import STEP_TIMEOUT_MS, _env

# The model stub's planted key (tests/fixtures/llm-stub/compose.yaml). Not a secret: it exists to be
# looked for, and found only where the broker holds it.
STUB_KEY = os.environ.get("OAF_SLICE_STUB_KEY", "sk-PLANTED-slice")
QUESTION = "What is 2+2?"
ANSWER = "STUB-ANSWER: What is 2+2?"
# The plan's bound: Queued to Succeeded within 60 s, and the stub holds its answer 3 s of that.
RUN_TIMEOUT_MS = 60_000
# The badge's states, in lifecycle order. Any subset may be seen at a one-second poll; none may be
# seen out of this order, and the last must be succeeded.
BADGE_ORDER = ["queued", "starting", "running", "succeeded"]
# The run's own lifecycle events (M09 section 4): the ordered record the badge is only a view of.
# `run.run.starting` and `run.run.generation_assigned` are written between queued and started and
# are allowed, not required: the second only when a release generation is assigned to the run.
LIFECYCLE_OPTIONAL = {"run.run.starting", "run.run.generation_assigned"}
LIFECYCLE_REQUIRED = ["run.run.queued", "run.run.started", "run.run.succeeded"]
# How long a succeeded chat run's turns may take to appear in its thread.
APPEND_TIMEOUT_S = 30
# Slice 3's chat (S39): two turns of one conversation.
FIRST_TURN = "My name is Ana"
SECOND_TURN = "What is my name?"
FIRST_ANSWER = f"STUB-ANSWER: {FIRST_TURN}"
# The stub names every earlier user turn of the request (tests/fixtures/llm-stub/stub.py).
SECOND_ANSWER = f"STUB-ANSWER: {SECOND_TURN} (earlier: {FIRST_TURN})"
# The assistant's turn (3 Dec 2026): the model stub's assistant script calls agents.list and
# answers with this prefix (tests/fixtures/llm-stub/stub.py), within the upgrade test's bound.
ASSISTANT_MODEL = "stub-assistant-tool"
ASSISTANT_PREFIX = "ASSISTANT-TOOL-RAN: "
ASSISTANT_TIMEOUT_S = 300
RUN_TERMINAL = ("succeeded", "failed", "cancelled", "timed_out")
# The agent the slice makes through the New agent dialog, and the draft setting that gives it
# conversation memory (oaf-ui EngineSettings.tsx, `agents.profile.conversation_memory`).
AGENT_NAME = "Slice agent"
MEMORY_SWITCH = "Remember earlier turns of a conversation"
INSTRUCTIONS = "Answer the question you are asked."
# The run page's Steps for a run that called its model once and answered (oaf-ui runSteps.ts).
RUN_STEPS = ("Preparing", "Thinking", "Answered")


def _assistant_text(turns: object) -> str | None:
    """The last assistant turn's text in a page of a conversation's turns, or None."""
    answer = None
    for turn in turns.get("items", []) if isinstance(turns, dict) else []:
        msg = turn.get("message") or {}
        if msg.get("role") == "assistant":
            text = " ".join(p.get("text", "") for p in msg.get("parts", []) if p.get("type") == "text")
            answer = text or answer
    return answer


# By module, not `from test_first_run import FirstRun`: a test class bound at this module's top
# level is collected by discovery as this module's own, so the first-run test ran here too, on a
# second read of a setup link that stdin had already given up (measured on the runner host).
class AgentSlice(test_first_run.FirstRun):
    # The first-run test's own method is not this suite's: without this, discovery would run it
    # here as well, on a second install, under this file's name.
    test_clean_install_reaches_home_through_setup_with_no_hand_edits = None

    def setUp(self) -> None:
        super().setUp()
        self.llm = _env("OAF_SLICE_LLM_URL").rstrip("/")
        llm = urlparse(self.llm)
        self.llm_host, self.llm_port = llm.hostname, llm.port
        if not self.llm_host or not self.llm_port:
            raise AssertionError("OAF_SLICE_LLM_URL must be http://<address>:<port>")

    def _stub_counts(self) -> dict:
        try:
            with urllib.request.urlopen(self.llm + "/stub/requests", timeout=10) as resp:
                return json.loads(resp.read())
        except (OSError, ValueError) as exc:
            raise AssertionError(f"could not read the model stub's counter: {exc}") from None

    def test_slice_agent_run_answers_in_ui(self) -> None:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(accept_downloads=True, locale="en-US")
                page = context.new_page()
                page.set_default_timeout(STEP_TIMEOUT_MS)
                expect.set_options(timeout=STEP_TIMEOUT_MS)
                page.on("request", self._watch_bearer)
                self._drive(page)  # setup, to Home, signed in
                run_id, created = self._ask(page)
                agent_id, chat_runs = self._chat(page, run_id, created)
            finally:
                browser.close()

        with self.subTest("the API agrees"):
            status, run = self._api("GET", f"/v1/runs/{run_id}")
            self.assertEqual(status, 200, f"GET /v1/runs/{run_id}: {status} {self._code(run)}")
            self.assertEqual(run.get("status"), "succeeded", run)
        with self.subTest("the stored events are in lifecycle order"):
            lifecycle = [t for t in self._event_types(run_id) if t.startswith("run.run.")]
            self.assertEqual([t for t in lifecycle if t not in LIFECYCLE_OPTIONAL],
                             LIFECYCLE_REQUIRED, lifecycle)
        with self.subTest("the key reached the stub"):
            counts = self._stub_counts()
            # At least one chat call carried the key, and no chat call reached the stub without it:
            # a refused chat would be a call that came from somewhere other than the broker.
            self.assertGreaterEqual(counts["authorized"]["chat"], 1, counts)
            self.assertEqual(counts["refused"]["chat"], 0, counts)
            # Refused listings are M4's address vetting: before each key test it sends the same
            # request with no credential (oaf-api m04_providers/egress.py), so there is at most one
            # per keyed listing. More would be a listing that lost its key.
            self.assertLessEqual(counts["refused"]["models"], counts["authorized"]["models"], counts)
        with self.subTest("the second chat request carried the first turn"):
            chats = self._stub_chats()
            # The first question's run and the two chat turns, in that order, and nothing else.
            self.assertEqual(len(chats), 3, chats)
            first, second = chats[1]["messages"], chats[2]["messages"]
            self.assertEqual([m["role"] for m in first], ["system", "user"], first)
            self.assertEqual(first[-1]["text"], FIRST_TURN)
            self.assertEqual([m["role"] for m in second], ["system", "user", "assistant", "user"], second)
            self.assertEqual([m["text"] for m in second[1:]], [FIRST_TURN, FIRST_ANSWER, SECOND_TURN])
        with self.subTest("both chat runs are one thread of the agent"):
            threads = set()
            for chat_run in chat_runs:
                status, body = self._api("GET", f"/v1/runs/{chat_run}")
                self.assertEqual(status, 200, f"GET /v1/runs/{chat_run}: {status} {self._code(body)}")
                self.assertEqual((body.get("status"), body["definition"]["id"]), ("succeeded", agent_id), body)
                threads.add(body.get("thread_id"))
            self.assertEqual(len(threads), 1, threads)
            self.assertIsNotNone(next(iter(threads)))
        # Last, so the stub's chat record above is the agent's alone.
        with self.subTest("one assistant conversation reaches its model"):
            self._assistant_turn()

    def _assistant_turn(self) -> None:
        """One assistant conversation on the model stub must reach a model call and answer (3 Dec
        2026). Every gate was green while every assistant run ended ``engine_spec_invalid`` at its
        claim -- the orchestrator's kernel refused a tool the api served (glue#751, glue#752) --
        because none of them started an assistant turn. This one does, on the per-run platform root
        first_run.sh signs oaf/assistant with, so the box loads the release's own package.

        The stub's ``stub-assistant-tool`` script calls ``agents.list`` and answers with its result,
        so what is required is the artefact only a working turn produces: the stub's count of keyed
        chat calls goes up, and the conversation's assistant turn carries the stub's answer. A run
        that ends before either fails here naming its status and reason."""
        status, page = self._api("GET", "/v1/providers")
        self.assertEqual(status, 200, f"GET /v1/providers: {status} {self._code(page)}")
        stub = [p for p in page.get("items", []) if p.get("name") == "Stub"]
        self.assertEqual(len(stub), 1, [p.get("name") for p in page.get("items", [])])
        status, body = self._api("PUT", "/v1/model-defaults", {
            "assistant_model": {"provider_id": stub[0]["id"], "model_name": ASSISTANT_MODEL},
            "fallback_order": []})
        self.assertEqual(status, 200, f"PUT /v1/model-defaults: {status} {self._code(body)}")
        before = self._stub_counts()["authorized"]["chat"]
        status, conv = self._api("POST", "/v1/assistant/conversations", {"mode": "build_agent"})
        self.assertIn(status, (200, 201), f"POST /v1/assistant/conversations: {status} {self._code(conv)}")
        status, body = self._api("POST", f"/v1/assistant/conversations/{conv['id']}/messages",
                                 {"text": "Which agents do I have?"})
        self.assertIn(status, (200, 201, 202), f"POST .../messages: {status} {self._code(body)}")
        run_id, run, calls, answer = conv.get("run_id"), {}, 0, None
        deadline = time.monotonic() + ASSISTANT_TIMEOUT_S
        while time.monotonic() < deadline:
            if not run_id:
                status, body = self._api("GET", f"/v1/assistant/conversations/{conv['id']}")
                self.assertEqual(status, 200, f"GET conversation: {status} {self._code(body)}")
                run_id = body.get("run_id")
            if run_id:
                status, run = self._api("GET", f"/v1/runs/{run_id}")
                self.assertEqual(status, 200, f"GET /v1/runs/{run_id}: {status} {self._code(run)}")
            calls = self._stub_counts()["authorized"]["chat"] - before
            status, turns = self._api("GET", f"/v1/assistant/conversations/{conv['id']}/turns?limit=200")
            self.assertEqual(status, 200, f"GET turns: {status} {self._code(turns)}")
            answer = _assistant_text(turns)
            if calls >= 1 and answer and answer.startswith(ASSISTANT_PREFIX):
                return
            # A failed start ends the run: stop there. A run that ended well may still be appending
            # its turns, so it is given the rest of the bound.
            if run.get("status") in RUN_TERMINAL and run.get("status") != "succeeded":
                break
            time.sleep(2)
        self.fail(f"the assistant conversation {conv['id']} did not reach its model: run {run_id} "
                  f"{run.get('status')} ({run.get('status_reason')}), {calls} model call(s), "
                  f"answer {str(answer)[:120]!r} after at most {ASSISTANT_TIMEOUT_S}s")

    def _stub_chats(self) -> list[dict]:
        try:
            with urllib.request.urlopen(self.llm + "/stub/chats", timeout=10) as resp:
                return json.loads(resp.read())["chats"]
        except (OSError, ValueError, KeyError) as exc:
            raise AssertionError(f"could not read the model stub's chat record: {exc}") from None

    def _agent_runs(self, agent_id: str) -> list[dict]:
        """Every run of the agent through the API, newest first, page by page."""
        runs: list[dict] = []
        cursor = None
        for _ in range(20):
            path = f"/v1/runs?agent_id={agent_id}&limit=100" + (f"&cursor={cursor}" if cursor else "")
            status, page = self._api("GET", path)
            self.assertEqual(status, 200, f"GET {path}: {status} {self._code(page)}")
            runs.extend(page.get("items", []))
            cursor = page.get("next_cursor")
            if not cursor:
                return runs
        raise AssertionError(f"agent {agent_id}: more than 20 pages of runs")

    def _new_run(self, agent_id: str, seen: set[str]) -> dict:
        """The agent's one run not in ``seen``, read whole once it is terminal."""
        deadline = time.monotonic() + RUN_TIMEOUT_MS / 1000
        while time.monotonic() < deadline:
            new = [r["id"] for r in self._agent_runs(agent_id) if r["id"] not in seen]
            self.assertLessEqual(len(new), 1, f"more than one new run: {new}")
            if new:
                status, run = self._api("GET", f"/v1/runs/{new[0]}")
                self.assertEqual(status, 200, f"GET /v1/runs/{new[0]}: {status} {self._code(run)}")
                if run.get("status") in ("succeeded", "failed", "cancelled", "timed_out"):
                    return run
            time.sleep(1)
        raise AssertionError(f"no new run of agent {agent_id} ended within {RUN_TIMEOUT_MS // 1000}s")

    def _thread_messages(self, thread_id: str) -> list[dict]:
        items: list[dict] = []
        cursor = None
        for _ in range(20):
            path = f"/v1/threads/{thread_id}/messages?limit=100" + (f"&cursor={cursor}" if cursor else "")
            status, page = self._api("GET", path)
            self.assertEqual(status, 200, f"GET {path}: {status} {self._code(page)}")
            items.extend(page.get("items", []))
            cursor = page.get("next_cursor")
            if not cursor:
                return items
        raise AssertionError(f"thread {thread_id}: more than 20 pages of messages")

    def _chat(self, page: Page, try_run: str, created: str) -> tuple[str, list[str]]:
        """Slice 3: the agent page, two turns that remember, a reload, and the runs list. Returns
        the agent and its two chat runs, the first turn's first."""
        chat = page.get_by_role("region", name="Chat")
        turns = chat.get_by_role("list", name="Conversation history").locator("li[data-role]")

        with self.step(page, "the run page links to its agent, which keeps conversations"):
            page.get_by_test_id("run-agent-link").click()
            expect(chat).to_be_visible()
            path = urlparse(page.url).path
            self.assertRegex(path, r"^/agents/[A-Za-z0-9_-]+$")
            agent_id = path.rsplit("/", 1)[1]
            self.assertEqual(agent_id, created)
            # The conversation picker is the published Chat that keeps threads; a version without
            # conversation memory gets the one-message-one-run chat instead, with no picker.
            expect(chat.get_by_role("combobox", name="Conversation", exact=True)).to_be_visible()
            # It opens on the newest conversation, the one the first question started.
            expect(turns).to_have_count(2)
            expect(turns.nth(1)).to_contain_text(ANSWER)

        with self.step(page, "start a new chat"):
            # The two turns are a conversation of their own, so the model's record of them carries
            # nothing of the first question.
            chat.get_by_role("button", name="New chat", exact=True).click()
            expect(turns).to_have_count(0)

        seen = {try_run}
        for n, (question, answer) in enumerate(((FIRST_TURN, FIRST_ANSWER), (SECOND_TURN, SECOND_ANSWER)), 1):
            with self.step(page, f"chat turn {n}: {question}"):
                chat.get_by_label("Your message").fill(question)
                chat.get_by_role("button", name="Send", exact=True).click()
                # The API's account first, so a failure says which layer lost the turn: the run,
                # the request the model got, the thread's stored messages, or the screen.
                run = self._new_run(agent_id, seen)
                seen.add(run["id"])
                self.assertEqual(run["status"], "succeeded", run.get("status_reason"))
                self.assertEqual((run.get("output") or {}).get("answer"), answer)
                last = self._stub_chats()[-1]["messages"]
                self.assertEqual([m["text"] for m in last[1:]],
                                 {1: [FIRST_TURN], 2: [FIRST_TURN, FIRST_ANSWER, SECOND_TURN]}[n],
                                 f"the model request of turn {n}")
                thread_id = run.get("thread_id")
                self.assertIsNotNone(thread_id, "the chat run carries no thread")
                # The append follows the run's terminal state (M09: succeeded is written with the
                # append pending, then M06.append_turns), so the stored turns may trail the status
                # by a moment; waited for, bounded.
                want = [("user", FIRST_TURN), ("assistant", FIRST_ANSWER),
                        ("user", SECOND_TURN), ("assistant", SECOND_ANSWER)][:2 * n]
                deadline = time.monotonic() + APPEND_TIMEOUT_S
                while True:
                    stored = [(m["role"], m["text"]) for m in self._thread_messages(thread_id)]
                    if stored == want or time.monotonic() > deadline:
                        break
                    time.sleep(0.5)
                self.assertEqual(stored, want, f"thread {thread_id} after turn {n}, through listThreadMessages")
                expect(turns).to_have_count(2 * n, timeout=RUN_TIMEOUT_MS)
                expect(turns.nth(2 * n - 1)).to_contain_text(answer)

        with self.step(page, "reload, and read both turns again"):
            page.reload()
            expect(turns).to_have_count(4)
            expect(turns).to_have_text([re.compile(re.escape(x)) for x in
                                        (FIRST_TURN, FIRST_ANSWER, SECOND_TURN, SECOND_ANSWER)])

        with self.step(page, "the runs list shows both chat runs"):
            # The agent's runs but the first question's, each read whole to tell the turns apart (a
            # run's summary in the list carries no input).
            ids = [r["id"] for r in self._agent_runs(agent_id) if r["id"] != try_run]
            self.assertEqual(len(ids), 2, ids)
            by_turn = {}
            for rid in ids:
                status, body = self._api("GET", f"/v1/runs/{rid}")
                self.assertEqual(status, 200, f"GET /v1/runs/{rid}: {status} {self._code(body)}")
                by_turn[(body.get("input") or {}).get("message")] = rid
            self.assertEqual(set(by_turn), {FIRST_TURN, SECOND_TURN}, by_turn)
            chat_runs = [by_turn[FIRST_TURN], by_turn[SECOND_TURN]]
            page.goto(self.ui + "/runs")
            table = page.get_by_role("table", name="Runs")
            for chat_run in chat_runs:
                expect(table.locator(f'a[href="/runs/{chat_run}"]')).to_have_count(1)
            # Newest first: the second turn's run is listed above the first's.
            hrefs = table.locator('a[href^="/runs/run_"]').evaluate_all("els => els.map(e => e.getAttribute('href'))")
            listed = [h.rsplit("/", 1)[1] for h in hrefs]
            self.assertLess(listed.index(chat_runs[1]), listed.index(chat_runs[0]), listed)
            # Each chat run's own row names the agent by its name, resolved through getAgent.
            status, agent = self._api("GET", f"/v1/agents/{agent_id}")
            self.assertEqual(status, 200, f"GET /v1/agents/{agent_id}: {status} {self._code(agent)}")
            self.assertNotEqual(agent["name"], agent_id)
            for chat_run in chat_runs:
                row = table.get_by_role("row").filter(has=page.locator(f'a[href="/runs/{chat_run}"]'))
                expect(row).to_have_count(1)
                expect(row.get_by_test_id("run-agent")).to_have_text(agent["name"])
        return agent_id, chat_runs

    def _event_types(self, run_id: str) -> list[str]:
        """Every stored event's type for the run, in stream order, page by page."""
        types: list[str] = []
        after = None
        for _ in range(50):  # bounded: a slice run writes a handful of events
            path = f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else "")
            status, batch = self._api("GET", path)
            self.assertEqual(status, 200, f"GET {path}: {status} {self._code(batch)}")
            items = batch.get("items", [])
            if not items:
                return types
            types.extend(item["type"] for item in items)
            after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
        raise AssertionError(f"run {run_id}: more than 50 pages of events")

    def _open_section(self, page: Page, name: str) -> None:
        """Open a panel tab ("Chat", "Runs", ...) or an Edit section ("Configuration", "AI & Tools").

        The agent page's Edit sections are a LIST OF BUTTONS, not a row of tabs (oaf-ui#357,
        design agent-detail-4): the panel's tabs are Chat, Edit, Runs and Versions, and what used
        to be a tab per section is now a row inside Edit that pushes the section into the panel.
        A section already pushed covers the list, so moving between two sections goes Back through
        "Sections" first. This mirrors `openSection` in oaf-ui's `src/screens/m06/agentPageTest.ts`;
        keep the two in step.
        """
        # The panel's views first: until they are drawn, a view's tab and the Edit list are both missing.
        page.get_by_role("tab").first.wait_for()
        tab = page.get_by_role("tab", name=name, exact=True)
        if tab.count():
            tab.click()
            return
        pushed = page.get_by_role("region", name=name)
        if pushed.count() and pushed.first.is_visible():
            return
        sections = lambda: page.get_by_role("list", name="Edit sections")
        back = lambda: page.get_by_role("button", name="Sections", exact=True)
        if not sections().count():
            (back() if back().count() else page.get_by_role("tab", name="Edit", exact=True)).click()
        if not sections().count():
            back().click()
        sections().get_by_role("button", name=name, exact=True).click()
        expect(page.get_by_role("region", name=name)).to_be_visible()

    def _ask(self, page: Page) -> tuple[str, str]:
        with self.step(page, "admit the model stub through the operator egress allowlist"):
            status, tenant = self._api("GET", "/v1/tenant")
            self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
            status, current = self._api("GET", "/v1/operator/egress-allowlist")
            self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(current)}")
            entry = {
                "target": self.llm_host,
                "port": self.llm_port,
                "tenants": [tenant["id"]],
                "route_kinds": ["key_test", "provider"],
                "reason": "Agent slice E2E: the model stub for the run's call",
            }
            entries = [*current.get("entries", []), entry]
            status, body = self._api("PUT", "/v1/operator/egress-allowlist", {"entries": entries})
            self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")

        with self.step(page, "add the provider Stub and pass its live test"):
            status, provider = self._api("POST", "/v1/providers", {
                "kind": "openai_compatible", "name": "Stub",
                "base_url": f"{self.llm}/v1", "key": STUB_KEY})
            self.assertIn(status, (200, 201), f"POST /v1/providers: {status} {self._code(provider)}")
            status, body = self._api("POST", f"/v1/providers/{provider['id']}/test")
            self.assertEqual(status, 200, f"POST /v1/providers/<id>/test: {status} {self._code(body)}")

        with self.step(page, "Settings: new agents use stub-1"):
            # Opened by address: the provider was added through the API after this document loaded,
            # and a fresh load is what makes the select read the model list again.
            page.goto(self.ui + "/settings/models")
            new_agents = page.get_by_role("combobox", name="New agents use")
            new_agents.click()
            page.get_by_role("option", name="stub-1 (Stub)", exact=True).click()
            expect(page.get_by_test_id("models-save-status")).to_have_attribute("data-state", "saved")
            expect(new_agents).to_contain_text("stub-1 (Stub)")

        with self.step(page, "New agent: a blank draft"):
            page.goto(self.ui + "/agents")
            page.get_by_role("main").get_by_role("button", name="New agent", exact=True).click()
            dialog = page.get_by_role("dialog", name="New agent")
            dialog.get_by_role("textbox", name=re.compile(r"^Name")).fill(AGENT_NAME)
            dialog.get_by_role("radio", name="Blank", exact=True).check()
            # The draft starts on the workspace's default, the model just chosen in Settings.
            expect(dialog).to_contain_text("default model (stub-1)")
            dialog.get_by_role("button", name="Create draft").click()
            expect(page).to_have_url(re.compile(r"/agents/[A-Za-z0-9_-]+\?tab=edit"))
            agent_id = urlparse(page.url).path.rsplit("/", 1)[1]

        with self.step(page, "Edit: instructions, and conversation memory on"):
            # A blank draft has no prompt, and an agent with none is sent no system turn (oaf-engines
            # minimal/prompt.py): the stub's record below reads the system turn first.
            self._open_section(page, "Configuration")
            page.get_by_role("textbox", name="Instructions", exact=True).fill(INSTRUCTIONS)
            self._open_section(page, "AI & Tools")
            remember = page.get_by_label(MEMORY_SWITCH)
            expect(remember).not_to_be_checked()
            remember.check()

        with self.step(page, "publish version 1"):
            # Publish waits, disabled, while the change above is still being saved.
            page.get_by_role("button", name="Publish", exact=True).click()
            confirm = page.get_by_role("dialog", name=f"Publish {AGENT_NAME}")
            confirm.get_by_role("button", name="Publish", exact=True).click()
            expect(confirm).to_be_hidden()
            expect(page.get_by_text("Published v1", exact=True).first).to_be_visible()
            # What was published, by the API: version 1, stub-1, with conversation memory.
            status, agent = self._api("GET", f"/v1/agents/{agent_id}")
            self.assertEqual(status, 200, f"GET /v1/agents/{agent_id}: {status} {self._code(agent)}")
            self.assertEqual((agent.get("state"), agent.get("current_version")), ("published", 1), agent)
            status, version = self._api("GET", f"/v1/agents/{agent_id}/versions/1")
            self.assertEqual(status, 200, f"GET /v1/agents/{agent_id}/versions/1: {status} {self._code(version)}")
            definition = version.get("definition") or {}
            self.assertEqual(((definition.get("model") or {}).get("model") or {}).get("model_name"), "stub-1", definition)
            self.assertIs((definition.get("memory") or {}).get("conversation"), True, definition)
            self.assertEqual((definition.get("configuration") or {}).get("prompt"), INSTRUCTIONS, definition)

        with self.step(page, "ask in Chat, and open the run without a reload"):
            # Recorded in the page, for the reason oaf-ui's own runs.spec.ts gives: asserting each
            # state in turn passes whenever a state has already gone by, and a reload would take
            # this array with it, so its contents also prove the document was never replaced. The
            # chat turn's badge is read while the agent page is shown, the run page's after.
            page.evaluate("""() => {
              const seen = [];
              window.__runStates = seen;
              const record = () => {
                const holder = location.pathname.startsWith("/runs/")
                  ? document.querySelector('[data-testid="run-status"]')
                  : document.querySelector('[data-testid="chat-in-flight"] [data-run-status]');
                const state = holder && holder.getAttribute("data-run-status");
                if (state && seen[seen.length - 1] !== state) seen.push(state);
              };
              new MutationObserver(record).observe(document.body,
                {subtree: true, childList: true, attributes: true, characterData: true});
            }""")
            chat = page.get_by_role("region", name="Chat")
            chat.get_by_label("Your message").fill(QUESTION)
            chat.get_by_role("button", name="Send", exact=True).click()
            # The link is the in-flight turn's: the model stub holds its answer 3 s, so it is there.
            chat.get_by_role("link", name="Open the run").click()
            expect(page).to_have_url(re.compile(r"/runs/run_[A-Za-z0-9_-]+$"))
            # The heading names what ran; the question is the header's Input row (oaf-ui#280).
            expect(page.get_by_test_id("run-heading")).to_contain_text(AGENT_NAME)
            expect(page.get_by_test_id("run-io-input-value")).to_have_text(QUESTION)
            path = urlparse(page.url).path
            self.assertRegex(path, r"^/runs/run_[A-Za-z0-9_-]+$")
            run_id = path.rsplit("/", 1)[1]

        with self.step(page, "watch the run answer"):
            answer = page.get_by_role("region", name="Answer")
            expect(answer).to_contain_text(ANSWER, timeout=RUN_TIMEOUT_MS)
            expect(page.get_by_test_id("run-status")).to_have_attribute(
                "data-run-status", "succeeded", timeout=RUN_TIMEOUT_MS)
            states = page.evaluate("() => window.__runStates")
            # In this document, ending at succeeded, and never out of lifecycle order. Which
            # earlier states show depends on when the polls land; the order is asserted on the
            # stored events after the browser closes.
            self.assertTrue(states and states[-1] == "succeeded", states)
            self.assertTrue(all(s in BADGE_ORDER for s in states), states)
            self.assertEqual(states, sorted(states, key=BADGE_ORDER.index), states)
            # The published version answered, not the draft.
            expect(page.get_by_test_id("run-version")).to_have_text("Published v1")
            steps = page.get_by_role("list", name="Steps")
            for step in RUN_STEPS:
                expect(steps).to_contain_text(step)

        with self.step(page, "reload, and read the same final state"):
            page.reload()
            expect(page.get_by_test_id("run-status")).to_have_attribute("data-run-status", "succeeded")
            expect(page.get_by_role("region", name="Answer")).to_contain_text(ANSWER)
        return run_id, agent_id


if __name__ == "__main__":
    unittest.main()
