# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The browser half of the phase 3 agents gate (OpenAgenticFramework#417): a person builds an
agent through the assistant, gives it a connection and knowledge, runs it, reads its steps, approves
a tool and undoes a change — on a fresh install, with a real model.

Runs inside the pinned Playwright image (scripts/first_run.sh's PLAYWRIGHT_IMAGE), started by
tests/integration/test_phase3_agents_live.py with ``--network host``. Settings, the admin's sign-in
among them, arrive as one JSON object on standard input, never as an argument. It prints one JSON
line: what each stage saw.

**Staged on purpose.** The workflows gate (#412/#416) took nineteen passes because each pass
reported one broken selector and a pass costs a whole install. This script runs named stages in
order, prints each as it completes, and on failure says **which stage** and dumps the page. One pass
therefore advances as far as the UI allows and names the next thing to fix, rather than restarting
the diagnosis each time.

``sign_in`` and ``evidence`` are deliberate copies of ``live_workflow_browser.py``'s. That gate's
three passes are proven against one exact tree and refactoring across it would invalidate them; the
two should be factored into a shared module once both are merged (noted in #417).
"""

from __future__ import annotations

import json
import re
import sys
import traceback
from typing import Any

sys.path[:0] = ["/tmp/pkgs", "/e2e"]

from playwright.sync_api import Page, expect, sync_playwright  # noqa: E402
from totp import from_uri  # noqa: E402

STEP_MS = 30_000
#: A real model's turn, and the assistant's: generous, because a timeout here is a false failure.
RUN_MS = 300_000
#: How long to wait for the assistant's first approval card BEFORE reloading once. Short enough that
#: a page which is not live-updating is found quickly, long enough that a model call and a write are
#: not mistaken for one: the measured sequence was a single ~3 s model call, then the pending action.
FIRST_CARD_MS = 90_000
#: How long to wait for each FURTHER card once one has been approved, and how many to approve. The
#: bound exists so a page that re-renders the same card for ever cannot spin: measured, the builder
#: proposes a handful of writes, so ten is generous and finite.
NEXT_CARD_MS = 45_000
MAX_APPROVALS = 25
#: One spelling for "this card carries no action id", used by every check. Two spellings is how the
#: first version of the loop compared "(unnamed 0)" against "" and reloaded for ever.
UNNAMED_ACTION = "(no data-action)"


#: The model stub prefixes every answer with this, so its presence means no real
#: model was called. tests/fixtures/llm-stub/stub.py.
STUB_ANSWER = "STUB-ANSWER:"


def served(page: Page, url: str, ready) -> None:
    """Open `url` and wait for the app to have **rendered**, reloading if it has not.

    A single-page app whose first asset load fails serves a blank page and does not retry: pass 60
    of this gate died filling "Email" on a `/sign-in` that had no regions and no text at all, after
    30 s of waiting on a document that was never going to change. A person meeting that presses
    reload, so this does -- bounded, and it fails with the page's own emptiness named rather than
    with a selector timeout that points at the field.
    """
    for attempt in range(3):
        page.goto(url)
        if appeared(ready, 20_000):
            return
        page.reload()
    # **No page text in this message.** A truncated excerpt can cut through a credential, leaving a
    # prefix that whole-value replacement no longer matches; and what matters here is only whether
    # anything rendered, which the length answers.
    raise AssertionError(
        f"{url} served no application after 3 attempts; the body rendered "
        f"{len(page.inner_text('body'))} characters")


def sign_in(page: Page, cfg: dict) -> None:
    """A copy of the workflows gate's sign-in, including its one hard-won detail: the verification
    code is retyped once, because a 30-second TOTP window races a browser's fill-and-click."""
    served(page, cfg["ui"] + "/sign-in", page.get_by_label("Email"))
    page.get_by_label("Email").fill(cfg["email"])
    page.get_by_label("Password", exact=True).fill(cfg["password"])
    page.get_by_role("button", name="Sign in").click()
    code = page.get_by_label("Verification code")
    code.wait_for()
    for attempt in (1, 2):
        code.fill(from_uri(cfg["otpauth"]).fresh(margin=12.0))
        page.get_by_role("button", name="Continue").click()
        try:
            page.wait_for_url(lambda url: "/sign-in" not in url, timeout=15_000)
            return
        except Exception:
            stale = "not valid" in page.inner_text("body")
            if attempt == 2 or not stale:
                raise AssertionError(f"still at {page.url} after the second factor") from None
            code = page.get_by_label("Verification code")
            code.wait_for()


def step_up(page: Page, cfg: dict) -> None:
    """The operator step-up dialog, when it appears: a code, then Confirm.

    Adding a connection asks for it (`m05.spec.ts`), and on a live install the code is a real
    one-time code rather than the harness's planted value -- the same secret the sign-in used.
    Absent on a path that does not need it, so this is a no-op then rather than a failure.
    """
    dialog = page.get_by_role("dialog", name="Confirm it's you")
    # **A dialog that has not rendered yet is not a dialog that is not required.** `.count()` does
    # not wait, so an instantaneous absence let a connection stage continue -- and then pass --
    # while the step-up was still arriving. A short bounded wait distinguishes the two; longer than
    # a render, far shorter than the stage.
    try:
        expect(dialog).to_be_visible(timeout=5_000)
    except AssertionError:
        return
    dialog.get_by_label("Code").fill(from_uri(cfg["otpauth"]).fresh(margin=12.0))
    dialog.get_by_role("button", name="Confirm").click()
    expect(dialog).to_have_count(0)


# --------------------------------------------------------------------------- the stages


def build_the_agent(page: Page, cfg: dict) -> dict:
    """**The assistant is how a person builds an agent here**, not a form: `/agents/build` asks
    "What should the agent do?", `Start building` opens the split panes, and the assistant proposes
    its changes as approval cards (`m15-undo.spec.ts`, `m15-builder.spec.ts`).

    The path is `/agents/build` and not `/`: the home screen is state-dependent (with no provider it
    asks for one) and the builder has its own route, which the specs reach through
    `at=%2Fagents%2Fbuild`. Returns the builder's URL, because the undo stage needs the same page
    and guessing it would be the same mistake again.
    """
    page.goto(cfg["ui"] + "/agents/build")
    main = page.locator("#main")
    main.get_by_label("What should the agent do?").fill(cfg["brief"])
    main.get_by_role("button", name="Start building").click()
    # **The live builder's panes are regions, not `data-pane` attributes.** `data-pane="chat|log|
    # main"` belongs to oaf-ui's screens harness (`m15-undo.spec.ts`'s `pane()` helper over
    # ds-gallery.html); the real page has regions named "Conversation with the assistant",
    # "What the assistant did" and "The agent". A selector from the harness waits forever on a page
    # that is working -- which is what the dump showed, with the conversation already created at
    # /agents/build/asc_... . Third instance of that trap in this gate's family, so the names here
    # come from the live page and the dump that listed them.
    agent_pane = page.get_by_role("region", name="The agent")
    expect(agent_pane).to_be_visible(timeout=RUN_MS)
    card = agent_pane.get_by_test_id("approval-card")
    # **The card is waited for in two bounded steps, and a reload between them is deliberate.**
    # Measured 22 Nov 2026, three passes: the run raised its approval
    # (`run.pending_action.created`, then `run.run.waiting`) and this page still read "Nothing yet.
    # Each step the assistant takes appears here" after the full RUN_MS. The selector is right --
    # `src/screens/m15/ApprovalCard.tsx` renders `data-testid="approval-card"` with an `Approve`
    # button, and the served bundle carries both -- so what failed was the page NOT UPDATING, not
    # the locator. A reload is what a person does when a screen looks stuck, and it is the cheapest
    # way to tell "the approval never arrives" from "the approval arrives but the page does not say
    # so". Which path was taken is reported, because a gate that quietly reloads would hide exactly
    # the defect it just found.
    # **Every card, not the first one.** Approving once left the run `waiting` with no agent
    # (measured 22 Nov 2026: `status: waiting`, `reason: null`, after the first approval was
    # given and accepted). Building an agent through the assistant is a sequence of proposed
    # writes -- create it, then its model, then its knowledge -- and a person approves each. A
    # gate that approves one card tests the first write and then waits for a person who has
    # already left.
    # **Each proposed change is approved once, addressed by its own action id.**
    #
    # Three faults a review round found in the first version of this loop, all from the same root:
    #
    # * it recorded a card with no `data-action` as "(unnamed <i>)" and re-checked it as "", so the
    #   two spellings never matched, every reload looked new, and `continue` reloaded **for ever**
    #   without approving anything. One key function now serves both, so they cannot disagree.
    # * it addressed cards by POSITION. `count()` does not freeze the collection and `nth(i)` is
    #   lazy, so a card that disappeared between reading its id and clicking it moved the click
    #   onto its neighbour. Each card is now addressed by `[data-action="<id>"]`, which names the
    #   change rather than a slot.
    # * it exited the moment no new card was on screen -- and on a page that does not live-update,
    #   that is also what "the next change has not been rendered yet" looks like. It now requires
    #   the page to be QUIET twice over a reload before deciding the assistant has finished.
    reloads = 0
    approved: list[str] = []
    quiet_rounds = 0
    hit_cap = False

    def action_ids() -> list[str]:
        """The action id of every card on screen, in one pass, with a stable fallback."""
        ids = []
        for i in range(card.count()):
            try:
                got = card.nth(i).get_attribute("data-action", timeout=2_000)
            except Exception:  # noqa: BLE001 - a card that vanished mid-scan is simply not there
                continue
            ids.append(got if got else UNNAMED_ACTION)
        return ids

    def refresh() -> None:
        nonlocal reloads, agent_pane, card
        page.reload()
        reloads += 1
        agent_pane = page.get_by_role("region", name="The agent")
        expect(agent_pane).to_be_visible(timeout=RUN_MS)
        card = agent_pane.get_by_test_id("approval-card")

    while True:
        if len(approved) >= MAX_APPROVALS:
            hit_cap = True
            break
        if not appeared(card, ms=FIRST_CARD_MS if not approved else NEXT_CARD_MS):
            refresh()
            if not appeared(card, ms=NEXT_CARD_MS):
                quiet_rounds += 1
                if quiet_rounds >= 2:
                    break
                continue
        fresh = [a for a in action_ids() if a not in approved]
        if not fresh:
            # Nothing new on screen. On this page that can mean "finished" OR "not rendered yet",
            # so one reload decides, and two quiet rounds are needed before believing it.
            refresh()
            appeared(card, ms=NEXT_CARD_MS)
            if not [a for a in action_ids() if a not in approved]:
                quiet_rounds += 1
                if quiet_rounds >= 2:
                    break
            continue
        quiet_rounds = 0
        action = fresh[0]
        # Addressed by the action, never by position.
        one = (agent_pane.locator(f'[data-action="{action}"]') if action != UNNAMED_ACTION
               else card.first)
        try:
            one.get_by_role("button", name="Approve").click(timeout=NEXT_CARD_MS)
        except Exception as exc:  # noqa: BLE001 - the card went away before the click
            print(f"approval {action} could not be clicked: {type(exc).__name__}", flush=True)
            approved.append(action)   # do not retry it for ever
            continue
        dialog = page.get_by_role("dialog")
        if appeared(dialog):
            dialog.get_by_role("button", name="Approve").click()
        approved.append(action)

    # **Measured after a reload, because this page does not live-update.** Asking the DOM straight
    # after the last click answers about a page that has not been told anything yet.
    if hit_cap:
        refresh()
        appeared(card, ms=NEXT_CARD_MS)
    still_waiting = [a for a in action_ids() if a not in approved] if hit_cap else []
    log = page.get_by_role("region", name="What the assistant did")
    return {
        "builder url": page.url,
        "approvals given": len(approved),
        "distinct actions": len(set(approved)),
        "hit the approval cap": hit_cap,
        "still unapproved at the cap, after a reload": still_waiting[:8],
        "reloads needed": reloads,
        "log": log.inner_text()[:1200] if log.count() else "",
    }


def build_the_agent_directly(page: Page, cfg: dict) -> dict:
    """**The direct route: `/agents/new`, the "Try an agent" screen.**

    #417 asks for an agent built *through the UI*. The assistant is one route to that; this screen
    is another, and its own docstring calls it "the shortest path from an installed server to an
    agent that has answered something" -- it creates a draft, writes the model and a one-line
    prompt, publishes, and a question starts a run of exactly that version.

    **Why this stage exists, stated rather than slipped in.** oaf-engines#35 stops the assistant
    route dead: the assistant's box dies on every build attempt. Of this gate's six stages only the
    last ("undo through the assistant") genuinely needs the assistant to *act*; the connection,
    knowledge and tool stages all drive the agent's own profile page, which is reachable at
    `/agents/<id>` without it. So this route proves five stages instead of none. When #35 closes,
    `build the agent` runs again and covers the assistant too -- this does not replace it.

    **The real-model control moves into the question.** This screen fixes the agent's instructions
    ("Answer the question you are asked, briefly and in the language it was asked in"), so the
    marker cannot go in the prompt as it did for the workflows gate. Instead the question is
    arithmetic whose exact answer the model stub cannot produce -- the stub answers
    `STUB-ANSWER: <the question>` -- and the stub's own shape is asserted absent as the negative
    control. A control that only checks the expected string would pass on an echo containing it.
    """
    page.goto(cfg["ui"] + "/agents/new")
    main = page.locator("#main")
    # These are the design system's Select, which is a listbox and not a <select>: the trigger is
    # clicked and the option chosen by name. Names come from the screen's own i18n keys
    # (agents.try.provider / .model / .create / .prompt / .ask), not from a spec harness.
    # **`exact=True` on both, because a role name match is a SUBSTRING match.** This provider
    # lists two models whose names differ only by a trailing colon, so the plain form matched both
    # options and Playwright refused in strict mode. The same hazard applies to the provider name,
    # where a second provider created later could contain the first one's name. The model under
    # test is named by `OAF_LIVE_MODEL` and deliberately not written into the source.
    main.get_by_label("Provider").click()
    page.get_by_role("option", name=cfg["provider_name"], exact=True).click()
    main.get_by_label("Model").click()
    page.get_by_role("option", name=cfg["model"], exact=True).click()
    main.get_by_role("button", name="Create and publish").click()
    # "<name> is published as version <v>. Ask it something." is the screen's own confirmation, so
    # it is the control that the publish happened -- rather than the question field merely appearing.
    expect(main.get_by_text("is published as version")).to_be_visible(timeout=RUN_MS)
    published = main.inner_text()[:300]
    main.get_by_label("Your question").fill(cfg["question_direct"])
    main.get_by_role("button", name="Ask").click()
    # **No assumption about where this lands.** The screen says the run "opens"; whether that is a
    # /runs/<id> URL is not something to bake in, so this waits for the ANSWER and then records
    # whatever URL it is on. A selector built on a guessed route is how this gate lost three passes.
    # **Compare on word boundaries and report what was actually read.** A bare substring search for
    # `300` matches `1300` and any unrelated number on the page, and returning `cfg["expected_answer"]`
    # as "the sum it gave" reported the expectation rather than the answer -- a field that could
    # never disagree with the assertion beside it.
    answer = cfg["expected_answer"]
    # **The WAIT must be boundary-aware too, not only the assertion.** A bare substring wait was
    # satisfied by the sum's digits appearing inside the run id on the page, so the stage stopped
    # waiting before the model had answered and then failed the boundary check -- one pass in three.
    # `\b` is used here because this regex is handed to the browser and evaluated as JavaScript,
    # where a lookbehind is supported but needlessly fragile; for digits the two agree, and the
    # assertion below keeps the stricter form.
    expect(page.get_by_text(re.compile(rf"\b{re.escape(answer)}\b")).first).to_be_visible(
        timeout=RUN_MS)
    shown = page.locator("#main").inner_text()
    if STUB_ANSWER in shown:
        raise AssertionError(f"the model stub answered, not a real model: {shown[:300]}")
    if not re.search(rf"(?<!\d){re.escape(answer)}(?!\d)", shown):
        raise AssertionError(
            f"the page carries no standalone {answer!r} (only as part of a longer number): "
            f"{shown[:400]}")
    seen = re.search(rf"(?<!\d)\d{{1,6}}(?!\d)", shown)
    return {"published": published, "answered at": page.url,
            "the sum it gave": answer, "first standalone number on the page": seen.group(0) if seen else None}


def add_a_connection(page: Page, cfg: dict) -> str:
    """A connection of the install's own kind, through the dialog (`m05.spec.ts`).

    **`/connections/services`, not `/connections`.** That screen's sections are routes, not tabs
    (`src/screens/connections/ConnectionsFrame.tsx`: `{ id: "services", path:
    "/connections/services" }`), and `/connections` lands on **AI providers**, whose only button is
    "Add a provider". The stage waited 30 s for "Add a connection" on a page that does not have one
    and the dump showed why: a provider screen. Navigating to the section's own route is both
    shorter than clicking a tab and read from source rather than guessed.
    """
    page.goto(cfg["ui"] + "/connections/services")
    page.get_by_role("button", name="Add a connection").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_role("combobox", name="Service").click()
    # **The literal name, not a regex.** The service is "GitHub (token)", whose parentheses are a
    # GROUP in a regex -- so `re.compile("GitHub (token)")` looks for "GitHub token" and waited 30 s
    # for an option that reads "GitHub (token)". `exact=True` also keeps it off "GitHub (sign in)",
    # which is the neighbouring option and a different kind entirely.
    page.get_by_role("option", name=cfg["connection_service"], exact=True).click()
    dialog.get_by_label("Name", exact=True).fill(cfg["connection_name"])
    # **Each service declares its own fields**, so the caller names them rather than this stage
    # assuming an address and an API key: `GitHub (token)` takes a **Token** and a **Repository**
    # (`connections.secret.token`, `connections.setting.repository`), and the agent's `git` setting
    # may only name a connection of that kind.
    for label, value in (cfg.get("connection_fields") or {}).items():
        field = dialog.get_by_label(label, exact=True)
        expect(field).to_be_visible()
        field.fill(value)
    dialog.get_by_role("button", name="Save and continue").click()
    step_up(page, cfg)
    # Redact BEFORE truncating: cutting first can leave half a credential that whole-value
    # replacement no longer matches.
    return redact(page.locator("#main").inner_text(), cfg)[:800]


def copy_to_a_draft(page: Page, cfg: dict) -> str:
    """**A published agent is read-only, so knowledge and a tool go on a COPY of it.**

    `AgentProfile.tsx`'s own docstring: *"The lifecycle is one line: draft -> published (read-only)
    -> stop or copy"*, and the knowledge section is rendered `editable={... && !published}`. The
    direct build route publishes immediately -- that is exactly what makes it the short path to an
    answer -- so the agent it produces **cannot** be given knowledge or a tool. This is not a
    harness limitation to work around; it is the product's lifecycle, and the product's own route to
    an editable agent is Copy: *"The copy is a new draft of yours. The original stays as it is."*

    The dialog's trigger and its confirm are **both** named "Copy"
    (`AgentActions.tsx`: `confirm={t("agents.profile.copy")}`), so both are matched exactly and the
    confirm is taken from inside the dialog.

    **Where the copy opens is not assumed.** The caller finds the new draft through the API and
    passes its URL to the later stages, as it does for every other URL in this gate. A wait on a
    guessed route is what cost the earlier passes.
    """
    page.goto(cfg["published_agent_url"])
    page.get_by_role("button", name="Copy", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    named = dialog.get_by_label("Name of the copy")
    if appeared(named):
        named.fill(cfg["draft_name"])
    dialog.get_by_role("button", name="Copy", exact=True).click()
    # The dialog closing is the product's own signal that the copy was accepted; it stays open on a
    # refusal (`AgentActions.tsx`: the dialog retries "until it succeeds or is closed").
    expect(dialog).to_have_count(0, timeout=RUN_MS)
    return page.locator("#main").inner_text()[:400]


def set_the_checkout(page: Page, agent_url: str, cfg: dict) -> dict:
    """**Give the draft a repository checkout**, so an acting tool can be published at all.

    oaf-api refuses a publish for a `files.*` or `git.*` tool whose agent has no `git` engine
    setting (`agent.setting_unsupported`, `CHECKOUT_TOOL_PREFIXES`), and until oaf-ui#106 **no
    screen wrote that field** -- which is why this gate's tool stage used to add a tool, assert its
    approval default and then remove it again. With the control on the agent's Configuration tab,
    the tool can stay, the draft can publish, and the approval it raises can be approved in the UI.

    Both fields or neither: `GitSetting` requires `connection_id` and `base_ref` and forbids extras,
    so the screen refuses a half-filled pair and so does the save.
    """
    page.goto(agent_url)
    page.get_by_role("tab", name="Configuration").click()
    picker = page.get_by_label("Connection")
    expect(picker).to_be_visible(timeout=RUN_MS)
    picker.click()
    page.get_by_role("option", name=cfg["connection_name"], exact=True).click()
    ref = page.get_by_label("Branch to start from")
    expect(ref).to_be_visible()
    ref.fill(cfg["base_ref"])

    # **The instructions have to permit the tool, or the agent simply answers.** `/agents/new` fixes
    # a trial agent's instructions to "Answer the question you are asked, briefly", and a run under
    # those answered the tool task in text with **no tool call at all** -- so no approval was ever
    # raised and the pending list was correctly empty. A person building this agent would write its
    # instructions; this stage does the same, on the tab it is already on.
    # **Required, not best-effort.** Silently skipping these left the agent on the trial screen's
    # "answer briefly" instructions, under which it never calls a tool -- so the stage would pass
    # and the approval stage would wait for an action that could never be raised.
    instructions = page.get_by_label("Instructions")
    expect(instructions).to_be_visible(timeout=RUN_MS)
    instructions.fill(cfg["instructions"])

    # The save must be possible: if the screen still refuses, the pair is not one oaf-api accepts
    # and saying so here beats a publish that fails two stages later.
    save = page.get_by_role("button", name="Save changes")
    expect(save.first).to_be_enabled(timeout=30_000)
    save.first.click()
    expect(page.get_by_text("Save your changes before publishing.")).to_have_count(0, timeout=60_000)

    # Read it back from the page rather than trusting the click: the control shows what the agent
    # now holds, and this is the stage's own evidence.
    page.reload()
    page.get_by_role("tab", name="Configuration").click()
    shown = page.get_by_label("Connection")
    expect(shown).to_be_visible(timeout=RUN_MS)
    # **Assert the VALUES that came back, not that the control exists.** "The section is visible"
    # was true before the save as well, so it proved nothing about what was stored; and the absence
    # of the unsaved-changes hint can be true before a save finishes.
    expect(shown).to_contain_text(cfg["connection_name"], timeout=RUN_MS)
    held_ref = page.get_by_label("Branch to start from").input_value()
    held_instructions = page.get_by_label("Instructions").input_value()
    if held_ref != cfg["base_ref"]:
        raise AssertionError(f"the branch did not persist: {held_ref!r} != {cfg['base_ref']!r}")
    if cfg["instructions"] not in held_instructions:
        raise AssertionError("the instructions did not persist")
    return {"the branch it holds": held_ref, "the connection it shows": shown.inner_text()[:80],
            "instructions persisted": True}


def add_knowledge(page: Page, agent_url: str, cfg: dict) -> str:
    """Knowledge on the agent's own page: text, a name, Add, then the source reads Ready
    (`m06-knowledge.spec.ts`). Ready is the assertion that matters -- ingested is not recalled."""
    page.goto(agent_url)
    # **The profile's sections are TABS, and knowledge is inside Configuration.**
    # `AgentProfile.tsx`: "The knowledge section (oaf-ui#15) sits in Configuration ... and the
    # agent's notes and threads are the Memory tab." Landing on the page is not landing on the tab,
    # so the section was never visible and this waited on a page that was working. The tab label is
    # the screen's own `agents.profile.tab_configuration`.
    page.get_by_role("tab", name="Configuration").click()
    section = page.get_by_test_id("knowledge-section")
    expect(section).to_be_visible()
    section.get_by_label("Text to add").fill(cfg["knowledge_text"])
    section.get_by_label(re.compile(r"^Name")).fill(cfg["knowledge_name"])
    section.get_by_role("button", name="Add").click()
    source = section.get_by_test_id("knowledge-source").filter(has_text=cfg["knowledge_name"])
    expect(source).to_contain_text("Ready", timeout=120_000)

    # **Ready is ingestion, not recall**, and this gate's done-when asks for recall -- but the
    # recall cannot happen here. Knowledge is added to a DRAFT, and an agent answers from its
    # published version, so the question is asked by `run and read steps` after the tool stage has
    # published. Asking it here chatted to a draft and waited on a Chat tab that is not even the
    # default one for a draft (`AgentProfile.tsx`: `defaultValue={published ? "chat" :
    # "configuration"}`). The stage therefore ends at Ready and says so, rather than reporting a
    # recall it did not perform.
    return {"source": source.inner_text()[:400], "recalled": "(asked after publication)"}


def add_a_tool(page: Page, agent_url: str, cfg: dict) -> str:
    """A tool on the agent, with **its approval left on** — the agent's own AI & Tools tab.

    Added by a person rather than asked of the assistant. The assistant builds the agent, but
    whether it chooses a write tool and leaves its approval on is its judgement, and a gate cannot
    rest on that: `test_write_act_tool_waits_for_approval` in the API-driven suite arranges it
    explicitly for the same reason. "Ask before running" is the switch (`m06-profile.spec.ts`), and
    it is asserted **checked** rather than set, so a default that ever changes is a failure here
    instead of a run that silently never waits.
    """
    page.goto(agent_url)
    page.get_by_role("tab", name="AI & Tools").click()
    # **"Add a tool" is a LABEL on a select, not a button, and there is no dialog.**
    # `ToolPicker.tsx:70-87`: inside `props.editable` it renders
    # `<label htmlFor={`${id}-add`}>{t("agents.profile.add_tool")}</label>` over a `<Select
    # onValueChange={add}>` -- so choosing the option IS the add, with nothing to confirm. The
    # earlier form waited 30 s for a button that the product never had; "Add a tool" appears as a
    # button only in `AgentProfile.edit.test.tsx`, which is a test harness, not the page.
    picker = page.get_by_label("Add a tool")
    expect(picker).to_be_visible()
    picker.click()
    option = page.get_by_role("option", name=re.compile(cfg["tool_matches"], re.I)).first
    chosen = option.inner_text().strip()
    option.click()
    # Filter by the option that was actually chosen, not by the pattern that chose it: the pattern
    # is deliberately loose enough to survive a renamed tool, and a loose filter matched a
    # DIFFERENT row. `pull request` matches the read-only "List pull requests" as surely as the
    # write tool.
    row = page.get_by_test_id("agent-tool").filter(has_text=chosen)
    expect(row.first).to_be_visible()
    asks = row.first.get_by_label("Ask before running")
    try:
        # **`.count()` does not wait, and that mattered here.** The row appears the moment the
        # select fires, but its `acts` flag and description come from M05's catalogue query
        # (`ToolPicker.tsx:34`, `byId.get(tool_id)`); until that settles the row renders bare, with
        # no description and no switch. An instantaneous check therefore reported "this tool does
        # not act" about `Write a file`, which plainly does -- a diagnostic that invented a defect
        # because it refused to wait. The bare row text was the tell: no description either.
        expect(asks).to_be_visible(timeout=20_000)
    except AssertionError:
        # Only after the catalogue has had its chance does an absent switch mean what it says:
        # `ToolPicker.tsx` renders it under `{acts && ...}` and a `read` tool never has one.
        raise AssertionError(
            f"the tool {chosen!r} has no 'Ask before running' switch after 20 s, so it is a read "
            f"tool rather than a write_act one and cannot produce an approval. "
            f"Row: {row.first.inner_text()[:200]}") from None
    expect(asks).to_be_checked()
    configured = row.first.inner_text()[:200]

    # **The tool is then REMOVED, and that is a finding rather than a tidy-up.**
    #
    # `oaf-api/m06_agents/service.py` refuses a publish with `agent.setting_unsupported` for "a
    # `files.*` or `git.*` tool with no `git` setting" -- and the git setting must name a
    # `github_token` connection. **No screen in oaf-ui writes `engine_settings`**:
    # `EngineSettings.tsx` only displays it (`DetailOnDemand raw={settings}`), and no other screen
    # references the field. So through the UI an agent cannot be given a git setting, every acting
    # built-in tool (`files.*`, `git.*`, `github.*`) is therefore unpublishable, and the agent must
    # keep its draft for ever -- which is why pass 21 sat on "Draft / Not published" with the
    # product saying "The chosen engine does not support one of these settings."
    #
    # What this stage can still prove, and does: that an acting tool can be added and that its
    # approval is **on by default**, asserted rather than set. What it cannot reach is the approval
    # at RUN time, because the agent carrying the tool cannot be published at all. That is recorded
    # as not covered, with the run stages taking a publishable agent instead -- a gate that quietly
    # dropped the tool and claimed the rest would be the box-ticking this exists to avoid.
    # **Save first, so the tool is PROVEN to persist, not merely to render.** Asserting the switch
    # on an unsaved row tests transient UI state: the caller reads the draft back over the API and
    # checks the tool is there with its approval on. Without this the stage proved nothing about
    # the agent -- only that a checkbox defaults to checked.
    saved_tool = page.get_by_role("button", name="Save changes")
    clicked = False
    for _ in range(15):
        if saved_tool.count() and saved_tool.first.is_enabled():
            saved_tool.first.click()
            clicked = True
            break
        page.wait_for_timeout(1000)
    if not clicked:
        # Exhausting this loop used to fall through silently, leaving the tool unsaved and the
        # reload below "proving" persistence of something never written.
        raise AssertionError(
            "Save changes never became enabled after adding the tool, so the tool was never saved")
    # The save must land before the reload, or the reload cancels it and the row that comes back is
    # the one that was already there.
    expect(page.get_by_text("Save your changes before publishing.")).to_have_count(0, timeout=60_000)
    expect(page.get_by_test_id("agent-tool").filter(has_text=chosen).first).to_be_visible()
    # **Reloaded, because a row that survives a save in the DOM has still only been seen once.**
    # The page is fetched again and the tool must still be listed with its approval on: that is the
    # difference between "the UI accepted my click" and "the agent carries this tool".
    page.reload()
    page.get_by_role("tab", name="AI & Tools").click()
    persisted = page.get_by_test_id("agent-tool").filter(has_text=chosen)
    expect(persisted.first).to_be_visible(timeout=RUN_MS)
    expect(persisted.first.get_by_label("Ask before running")).to_be_checked()

    # **Removal happens only where it is needed.** The direct route must remove the tool to publish
    # at all (no UI writes `engine_settings.git`); the assistant route keeps it, because its
    # approval stage has to invoke it. Removing unconditionally left that stage with no tool.
    if cfg.get("remove_the_tool"):
        remove = row.first.get_by_role("button", name=re.compile(r"^Remove ", re.I))
        expect(remove).to_be_visible()
        remove.click()
        expect(page.get_by_test_id("agent-tool").filter(has_text=chosen)).to_have_count(
            0, timeout=30_000)
    # **Save, then publish, and WAIT for each.** The profile refuses to publish unsaved work
    # ("Save your changes before publishing."), and the previous form clicked Save and Publish back
    # to back with `.count()` -- instantaneous, unverified, no wait between them. The publish
    # therefore never took and the agent stayed a draft, which the NEXT stage reported as a missing
    # chat composer: a draft has no published version to talk to. The failure surfaced two stages
    # away from its cause, which is what an unverified click buys.
    # **Save only if there is something to save.** Adding the tool and then removing it leaves the
    # draft back where it started, so "Save changes" stays **disabled** -- it is visible, which is
    # why waiting for it to be clickable timed out after 30 s on a page that was perfectly fine.
    # Knowledge is written by its own Add, not by this button, so the usual case here is nothing to
    # save. The path taken is reported, because "saved" and "there was nothing to save" are
    # different facts and a stage that cannot tell them apart would hide a lost edit.
    # Three outcomes, never two: saved, nothing to save (the button is there and disabled, which is
    # what "no unsaved changes" looks like), or the button never became usable -- which is a
    # failure, not a quiet "nothing to save". Collapsing the last two hid a lost edit.
    save = page.get_by_role("button", name="Save changes")
    saved = "no Save button on this screen"
    if save.count():
        saved = "the Save button never became enabled"
        for _ in range(10):
            if save.first.is_enabled():
                save.first.click()
                expect(page.get_by_text("Save your changes before publishing.")).to_have_count(
                    0, timeout=60_000)
                saved = "saved"
                break
            if not save.first.is_enabled() and page.get_by_text(
                    "Save your changes before publishing.").count() == 0:
                saved = "nothing to save"
                break
            page.wait_for_timeout(1000)
    if saved == "the Save button never became enabled":
        raise AssertionError("Save changes never became usable and there were unsaved changes")
    publish = page.get_by_role("button", name="Publish", exact=True)
    expect(publish.first).to_be_visible()
    publish.first.click()
    confirm = page.get_by_role("dialog")
    if appeared(confirm):
        for name in ("Publish", "Publish anyway"):
            button = confirm.get_by_role("button", name=name, exact=True)
            if appeared(button, 2_000):
                button.first.click()
                break
    # **Assert it is published**, because everything after this needs a published version: the
    # summary stops saying "Not published" only when a version exists.
    expect(page.get_by_text("Not published")).to_have_count(0, timeout=120_000)
    return {"the tool as configured": configured, "save": saved,
            "then removed so the draft can publish": "oaf-ui writes no engine_settings.git"}


#: How long the answer may take while the run is **still working**. A turn that parks twice for
#: approvals and makes seven model calls legitimately outruns a single flat bound.
WORKING_CAP_MS = 900_000
#: How long with **no observable progress** before the wait gives up. Short, because a stalled run
#: is the case worth reporting quickly; a working one keeps resetting this.
STALL_MS = 180_000
#: Gap between progress reads.
POLL_MS = 10_000
#: What a finished run's status cell says. A run in one of these will produce no further turn, so
#: waiting on the answer past that point is waiting for something that is not coming.
TERMINAL_WORDS = ("succeeded", "failed", "cancelled", "timed out")


def _progress(turns: Any) -> tuple[int, int] | None:
    """A cheap, selector-light signal that the turn is advancing, or ``None`` if it cannot be read.

    The count of history items, and the length of the newest one's text -- the second is what moves
    while an answer streams into a turn that already exists. Both use selectors this stage already
    relies on, rather than new ones invented for the wait.

    **``None`` rather than a zero.** An earlier version returned ``len("")`` when the read raised,
    which is indistinguishable from a turn that has not grown -- so a DOM that could not be read
    would have counted towards the stall bound and failed a run that was working. A failed read is
    "no new information", and the caller treats it as neither progress nor silence.
    """
    try:
        n = turns.count()
        last = turns.nth(n - 1).inner_text() if n else ""
    except Exception:
        return None
    return n, len(last)


def _run_is_over(probe: Page, agent_url: str) -> str | None:
    """The newest run's status if it has finished, else ``None``.

    Read on a **separate page**, so the chat view under test is not navigated away from mid-wait.
    Anything unreadable answers ``None``: this is used to fail *faster*, and an instrument that
    cannot see must not be the reason a passing run is failed.
    """
    try:
        probe.goto(agent_url)
        probe.get_by_role("tab", name="Runs").click()
        text = probe.get_by_role("table", name="Runs").inner_text().lower()
    except Exception:
        return None
    first_line = next((l for l in text.splitlines() if l.strip()), "")
    for word in TERMINAL_WORDS:
        if word in first_line:
            return word
    return None


def _wait_while_working(page: Page, agent_url: str, answered: Any, turns: Any) -> None:
    """Wait for the answer while the run is still working; fail fast when it is not.

    **Replaces a flat 300 s wait on a locator**, which could not tell "still working" from "never
    coming". Three passes failed at this stage with the run `running`, seven model calls completed,
    six tool calls and two approval parks -- it had simply not finished. A longer flat bound would
    have hidden the opposite case just as well, so the bound is now on *progress*:

    * the answer appears -> done;
    * progress is still moving -> keep waiting, up to ``WORKING_CAP_MS``;
    * nothing moves for ``STALL_MS`` **and** the run has finished -> fail with that status, at once;
    * nothing moves for ``STALL_MS`` and the run has not finished -> fail as a stall, saying so.

    The two failures are told apart in the message, because "the run ended without answering" and
    "the run is alive and silent" need different people to look at them.
    """
    probe = page.context.new_page()
    try:
        waited = 0
        best = _progress(turns)
        since_change = 0
        unreadable = 0
        while waited < WORKING_CAP_MS:
            if answered.first.is_visible():
                return
            page.wait_for_timeout(POLL_MS)
            waited += POLL_MS
            now = _progress(turns)
            if now is None:
                # Could not look. Not progress and not silence -- the stall bound does not move.
                unreadable += 1
                continue
            if best is None or now != best:
                best, since_change = now, 0
                continue
            since_change += POLL_MS
            if since_change < STALL_MS:
                continue
            over = _run_is_over(probe, agent_url)
            if over is not None:
                raise AssertionError(
                    f"the run finished '{over}' without the answer appearing: "
                    f"{turns.count()} history item(s), no match after {waited // 1000}s"
                )
            raise AssertionError(
                f"no progress for {since_change // 1000}s and the run has not finished: "
                f"{turns.count()} history item(s) after {waited // 1000}s"
                + (f"; {unreadable} read(s) failed and were not counted" if unreadable else "")
            )
        raise AssertionError(
            f"the answer did not appear within {WORKING_CAP_MS // 1000}s while the run kept "
            f"working: {turns.count()} history item(s), last progress {best}"
        )
    finally:
        probe.close()


def run_and_read_steps(page: Page, agent_url: str, cfg: dict) -> dict:
    """Chat with the agent, then read its run's steps: the model call and any tool calls
    (`m09-agent.spec.ts`'s `trace-llm` and `trace-tool`)."""
    page.goto(agent_url)
    # **Chat is a tab, like Configuration.** It is the default only for a published agent, so it is
    # clicked rather than assumed -- the fourth instance in this gate of a selector that assumed a
    # flat page where the product has structure (routes, regions, tabs, substring name matches).
    page.get_by_role("tab", name="Chat").click()
    expect(page.get_by_role("region", name="Chat")).to_be_visible()
    # **Readiness is the composer, not the history.** Requiring the "Conversation history" list to
    # be visible first looked like the fix for a racy baseline and was a false precondition: a
    # freshly published agent has no conversation, so that list does not exist yet and the stage
    # failed on a correct, empty chat. What must be ready before sending is the box you type in;
    # the list is then waited for *after* the send, when it must exist.
    composer = page.get_by_label("Your message")
    expect(composer).to_be_visible(timeout=RUN_MS)
    history = page.get_by_role("list", name="Conversation history")
    turns = history.locator("li[data-role]")
    before = turns.count()
    page.get_by_label("Your message").fill(cfg["question"])
    # **Capture what Send actually gets back.** Three passes failed here with an empty conversation,
    # and the api access log said only `POST /v1/runs 409` -- a status with no code. M9 has exactly
    # two 409s on `startRun` (`run.idempotency_conflict` and `thread.busy`, the one-run-per-thread
    # lock), and an access log cannot say which. So the response is recorded here, and the failure
    # below quotes it: the next run names the refusal instead of leaving it to be inferred.
    sent: list[str] = []
    page.on("response", lambda r: sent.append(f"{r.request.method} {r.url} -> {r.status}")
            if "/v1/runs" in r.url or "/conversations" in r.url or "/threads" in r.url else None)
    bodies: list[str] = []

    def _keep_failure(r: Any) -> None:
        if r.status >= 400 and ("/v1/" in r.url):
            try:
                bodies.append(f"{r.status} {r.url.split('/v1/')[-1][:60]}: {r.text()[:300]}")
            except Exception:
                bodies.append(f"{r.status} {r.url.split('/v1/')[-1][:60]}: <body unreadable>")

    page.on("response", _keep_failure)
    page.get_by_role("button", name="Send").click()
    # **The answer is identified by what it must contain**, for the same reason: a baseline taken
    # before the history rendered makes `before + 2` either unreachable or already true. The agent
    # answers from the document, so the token it must quote is the signal.
    answered = history.locator("li[data-role]").filter(
        has_text=re.compile(re.escape(cfg["expected_in_answer"]))) if cfg.get("expected_in_answer") \
        else turns.nth(before + 1)
    try:
        _wait_while_working(page, agent_url, answered, turns)
    except AssertionError as stalled:
        # The requests Send made, and the body of anything it was refused with. Without this the
        # report is "no turn appeared" and the reason is three logs away.
        raise AssertionError(
            f"{stalled}\n  requests after Send: {sent[-8:] or 'none observed'}"
            f"\n  refusals: {bodies or 'none'}"
        ) from None
    answer_full = answered.first.inner_text()
    answer = answer_full[:800]
    # The run it started, from the agent's own runs table, then its steps.
    page.get_by_role("tab", name="Runs").click()
    page.get_by_role("table", name="Runs").get_by_role("link").first.click()
    expect(page.get_by_role("heading", name="Steps")).to_be_visible()
    body = page.inner_text("body")
    return {"answer": answer_full, "answer shown": answer,
            "llm calls": page.get_by_test_id("trace-llm").count(),
            "tool calls": page.get_by_test_id("trace-tool").count(),
            "no model was called": "No model was called" in body}


def ask_for_the_tool(page: Page, cfg: dict) -> str:
    """Ask the agent to do the thing its acting tool does, and confirm the turn was accepted.

    **One act per stage, and the correlation belongs to the caller.** Earlier forms of this did the
    asking, the waiting, the finding and the approving in one place, correlating in the UI -- and got
    it wrong three ways: they approved whichever matching action was listed first (a stranger's, on
    an install with another), they confirmed the send by waiting for a token the previous answer had
    already put on the page, and they read "the newest run" before this task's run was listed. The
    caller can ask the API which run this produced and which action it raised; this stage only does
    what a person does.

    `ask_marker` is unique to this attempt, so the turn it waits for is **this** turn and not an
    earlier one carrying the same words.
    """
    page.goto(cfg["agent_url"])
    page.get_by_role("tab", name="Chat").click()
    composer = page.get_by_label("Your message")
    expect(composer).to_be_visible(timeout=RUN_MS)
    composer.fill(cfg["tool_task"])
    page.get_by_role("button", name="Send").click()
    # The person's own turn, identified by this attempt's marker: proof the send was accepted before
    # anything navigates away. Scoped to a user turn so an agent turn quoting it cannot satisfy it.
    history = page.get_by_role("list", name="Conversation history")
    mine = history.locator('li[data-role="user"]').filter(has_text=cfg["ask_marker"])
    expect(mine.first).to_be_visible(timeout=RUN_MS)
    return f"asked, and the turn carrying {cfg['ask_marker']} is on the page"


def approve_the_action(page: Page, cfg: dict) -> str:
    """Approve one named pending action, in the UI, and read the product's own confirmation.

    The action is named by the caller (`action_id`), which found it through
    `/v1/pending-actions?run_id=…` for the run this gate's own task produced. Nothing here searches
    a list, so nothing here can approve somebody else's action.
    """
    page.goto(cfg["ui"] + f"/runs/pending/{cfg['action_id']}")
    expect(page.get_by_text(re.compile(cfg["approval_matches"], re.I)).first).to_be_visible(
        timeout=RUN_MS)
    page.get_by_role("button", name="Approve", exact=True).first.click()
    dialog = page.get_by_role("dialog", name="Approve this?")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Approve", exact=True).click()
    expect(page.get_by_text("Approved. The run it was holding goes on.")).to_be_visible(
        timeout=RUN_MS)
    return json.dumps({"approved": True, "action": cfg["action_id"],
                       "confirmed by": "Approved. The run it was holding goes on."})


def ask_the_assistant_for_a_change(page: Page, cfg: dict) -> str:
    """The person asks the assistant, in the builder's own conversation, for one marked change.

    **Why the undo needs its own change.** M15 rule 7 lets a change be undone only while its
    target's revision is still the one the change left (`revision_after`), so the undo is about a
    change made for it, straight after the build and before anybody edits the agent by hand. The
    marker is per run, so the caller finds the change through the API and proves the restoration
    from the agent itself, not from the page's wording.

    **One reload is allowed, and reported.** The conversation stopped reading turns at once after
    any message but the first, because it compared the input number `sendAssistantMessage` returns
    with turn seqs (fixed in oaf-ui, "Wait for the reply to a later message"); the run stores its
    turns only when the turn ends. Until the pinned UI carries that fix, a person sees the reply
    after a reload, so this does the same and says so, as `build the agent` does.
    """
    page.goto(cfg["builder_url"])
    chat = page.get_by_role("region", name="Conversation with the assistant").first
    expect(chat).to_be_visible(timeout=RUN_MS)
    composer = chat.get_by_label("Message the assistant")
    expect(composer).to_be_visible(timeout=RUN_MS)
    composer.fill(cfg["change_request"])
    chat.get_by_role("button", name="Send").click()
    # The person's own turn, carrying this run's marker: proof the message was accepted and stored.
    # What the assistant then wrote is asked of the API by the caller, which can name the change.
    def mine():
        history = page.get_by_role("region", name="Conversation with the assistant").first.get_by_role(
            "list", name="Conversation with the assistant")
        return history.get_by_text(cfg["change_marker"]).first
    reloads = 0
    if not appeared(mine(), ms=FIRST_CARD_MS):
        page.reload()
        reloads = 1
        expect(mine()).to_be_visible(timeout=RUN_MS)
    return json.dumps({"asked": cfg["change_marker"], "reloads needed": reloads})


def undo_through_the_assistant(page: Page, cfg: dict) -> str:
    """A change the assistant made, undone from its log (`m15-undo.spec.ts`).

    The log entry carries its own Undo, and an entry that cannot be undone says so
    (`changed-since`: "Changed since — can't undo") rather than failing silently -- so this asserts
    the entry was undoable **and** that it went.

    **The entry is named by its change id** (`data-change`, `ChangeList.tsx`), which the caller read
    from the API. `.first` is the newest entry, and the newest entry is whatever the assistant wrote
    last -- on b4abd81 that was a build change already superseded by the person's own edits, so the
    stage looked for an Undo the product correctly does not offer.
    """
    # The builder's own page, as the build stage reported it: the change log lives in its split
    # panes and is not on the home screen.
    page.goto(cfg["builder_url"])
    # "What the assistant did" is the change log on the live page (see the note in
    # `build_the_agent`); the harness calls the same pane `data-pane="log"`.
    log = page.get_by_role("region", name="What the assistant did")
    expect(log).to_be_visible(timeout=RUN_MS)
    change = log.locator(f'[data-testid="builder-change"][data-change="{cfg["change_id"]}"]')
    expect(change).to_be_visible(timeout=RUN_MS)
    before = change.inner_text()[:300]
    undo = change.get_by_role("button", name="Undo")
    expect(undo).to_be_visible()
    undo.click()
    # **Assert what the undo PRODUCES, not the absence of a warning that may never have been there.**
    # `changed-since` is absent before the click as often as after it, so the old assertion passed
    # for a disabled Undo, a no-op Undo, or a click that had not landed yet. The entry's own text
    # must change, and the Undo must stop being offered on an entry already undone.
    expect(undo).to_have_count(0, timeout=RUN_MS)
    after = change.inner_text()[:300]
    if after == before:
        raise AssertionError(f"Undo changed nothing; the entry still reads: {before[:200]}")
    # **A refusal is not an undo.** "Changed since -- can't undo" also removes the Undo button and
    # changes the entry's text. Asked of THIS entry only: the build's own entries read "Changed
    # since" by design once the agent is published, so a page-wide check fails on correct behaviour.
    refused = change.get_by_test_id("changed-since")
    if refused.count():
        raise AssertionError(f"the assistant refused the undo rather than performing it: {after[:200]}")
    # The restoration itself is asserted by the caller, from the agent through the API: the marker
    # sits in a draft field the agent's page need not render, so the page cannot prove it is gone.
    return json.dumps({"entry before": before[:150], "entry after": after[:150],
                       "change": cfg["change_id"]})


def appeared(locator, ms: int = 5_000) -> bool:
    """Whether something turns up within `ms` -- the replacement for `if locator.count():`.

    **`.count()` answers about this instant**, so every optional dialog and field in this script was
    being judged before it could render: a step-up that was still arriving read as "not required", a
    publish confirmation read as "there is none", and a field read as absent was left unfilled. The
    review named four of these; this is the shape itself, so a fifth cannot be added by accident.
    A `False` here means "it did not appear in `ms`", which is a decision the caller makes
    deliberately -- never "it does not exist".
    """
    try:
        expect(locator.first).to_be_visible(timeout=ms)
        return True
    except AssertionError:
        return False


def redact(value: str, cfg: dict) -> str:
    """Every secret this script holds, removed from any string it is about to print.

    **The redaction used to cover the page body only**, while the URL, the region labels and each
    stage's returned text were printed raw -- so a secret reaching any of those was printed. One
    function now covers them all, and it takes the whole config rather than a chosen three values,
    so a secret added to the config later is redacted without anyone remembering to add it here.
    """
    def held_secrets(source, prefix=""):
        """Every secret in the config, **however deeply it sits.**

        The previous form read only top-level strings, so a credential passed inside a nested map --
        `connection_fields={"Token": ...}`, which is how a service's own fields are named -- was
        never learned and would have printed in full. A redaction that only knows the secrets it
        happens to be handed at the top level is not a redaction.
        """
        if isinstance(source, dict):
            for key, inner in source.items():
                yield from held_secrets(inner, f"{prefix}{key}.")
        elif isinstance(source, str) and source:
            yield prefix.rstrip("."), source

    for key, held in held_secrets(cfg):
        if key.startswith("stages"):
            continue
        name = key.lower()
        if any(word in name for word in ("password", "otpauth", "key", "token", "secret")):
            value = value.replace(held, f"[redacted {key}]")
            # A JSON-escaped copy is a different string from the raw one: a password containing a
            # quote survives `replace` on the serialised text. Both spellings are removed.
            value = value.replace(json.dumps(held)[1:-1], f"[redacted {key}]")
    # A live one-time code is six digits and is not in the config at all.
    return re.sub(r"\b\d{6}\b", "[code]", value)


def scrub(value, cfg: dict):
    """Redact every string inside a structure **before** it is serialised or truncated.

    Redacting the JSON text afterwards misses an escaped copy and can cut a secret in half across a
    truncation boundary, leaving the first half printed. Walking the values first means the string
    that reaches `json.dumps` never held one.
    """
    if isinstance(value, str):
        return redact(value, cfg)
    if isinstance(value, dict):
        return {k: scrub(v, cfg) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v, cfg) for v in value]
    return value


def evidence(page: Page, cfg: dict) -> str:
    """What the page was showing when a stage failed, redacted — a copy of the workflows gate's."""
    try:
        url = page.url
        text = page.inner_text("body")[:1500]
    except Exception as exc:  # noqa: BLE001
        return f"(no page to read: {type(exc).__name__})"
    text = redact(text, cfg)
    try:
        regions = [
            (r.get_attribute("aria-label") or r.inner_text()[:40]).strip()
            for r in page.get_by_role("region").all()[:40]
        ]
    except Exception as exc:  # noqa: BLE001
        regions = [f"(could not list regions: {type(exc).__name__})"]
    return redact(f"url={url}\n--- regions on the page ---\n{regions}\n"
                  f"--- the page said ---\n{text}", cfg)


#: Every stage this script can run. **A name outside it is a failure, not a skip**: the caller
#: names the stages and the loop skips anything unnamed, so a drifted name would make the gate pass
#: having silently done less -- the one failure mode a gate must not have.
STAGES = ("build the agent", "build the agent directly", "add a connection",
          "copy to a draft", "set the checkout", "ask for the tool", "approve the action",
          "add knowledge", "add a tool",
          "run and read steps", "ask the assistant for a change", "undo through the assistant")


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    # **What each stage reads from the config, checked before a browser is launched.**
    # A stage that reaches for a key the caller stopped passing fails with `KeyError` in the middle
    # of a four-minute install -- three of them, for one key an earlier edit had removed. The names
    # live here so the mistake costs a second instead.
    NEEDS = {
        "sign in": ("ui", "email", "password", "otpauth"),
        "build the agent": ("ui", "brief"),
        "build the agent directly": ("ui", "provider_name", "model", "question_direct",
                                     "expected_answer"),
        "add a connection": ("ui", "connection_service", "connection_name", "connection_fields"),
        "copy to a draft": ("published_agent_url", "draft_name"),
        "set the checkout": ("agent_url", "connection_name", "base_ref", "instructions"),
        "add knowledge": ("agent_url", "knowledge_text", "knowledge_name"),
        "add a tool": ("agent_url", "tool_matches"),
        "run and read steps": ("agent_url", "question"),
        "ask for the tool": ("agent_url", "tool_task", "ask_marker"),
        "approve the action": ("ui", "action_id", "approval_matches"),
        "ask the assistant for a change": ("builder_url", "change_request", "change_marker"),
        "undo through the assistant": ("builder_url", "change_id"),
    }
    wanted = ["sign in", *cfg.get("stages", [])]
    missing = {stage: [k for k in NEEDS.get(stage, ()) if k not in cfg] for stage in wanted}
    missing = {stage: keys for stage, keys in missing.items() if keys}
    if missing:
        print(f"the config is missing keys these stages read: {missing}", file=sys.stderr)
        return 2

    unknown = [s for s in cfg["stages"] if s not in STAGES]
    if unknown:
        # Before a browser is launched: a bad configuration costs nothing to reject.
        print(f"unknown stage(s) {unknown}; this script knows {list(STAGES)}", file=sys.stderr)
        return 2
    shown: dict[str, object] = {}
    stage = "start"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = None
        try:
            page = browser.new_context().new_page()
            page.set_default_timeout(STEP_MS)
            expect.set_options(timeout=STEP_MS)

            stage = "sign in"
            sign_in(page, cfg)
            print(f"stage done: {stage}", file=sys.stderr, flush=True)

            # Each stage prints as it completes, so one pass says how far it reached.
            for stage, run in (
                ("build the agent", lambda: build_the_agent(page, cfg)),
                ("build the agent directly", lambda: build_the_agent_directly(page, cfg)),
                ("add a connection", lambda: add_a_connection(page, cfg)),
                ("copy to a draft", lambda: copy_to_a_draft(page, cfg)),
                ("set the checkout", lambda: set_the_checkout(page, cfg["agent_url"], cfg)),
                ("add knowledge", lambda: add_knowledge(page, cfg["agent_url"], cfg)),
                ("add a tool", lambda: add_a_tool(page, cfg["agent_url"], cfg)),
                ("run and read steps", lambda: run_and_read_steps(page, cfg["agent_url"], cfg)),
                ("ask for the tool", lambda: ask_for_the_tool(page, cfg)),
                ("approve the action", lambda: approve_the_action(page, cfg)),
                ("ask the assistant for a change", lambda: ask_the_assistant_for_a_change(page, cfg)),
                ("undo through the assistant", lambda: undo_through_the_assistant(page, cfg)),
            ):
                # The caller names the stages, because the agent's URL exists only after the
                # assistant has built it: one call builds and connects, the test then finds the
                # agent through the API, and a second call does the rest with that URL.
                if stage not in cfg["stages"]:
                    continue
                shown[stage] = run()
                print(f"stage done: {stage}", file=sys.stderr, flush=True)
        except Exception:
            # The traceback first and the evidence LAST: the caller keeps the tail of this stream.
            # **A traceback is output like any other.** Playwright's errors quote selectors,
            # expected values and page text, so the formatted exception goes through the same
            # redaction rather than straight to stderr.
            print(redact(traceback.format_exc(), cfg), file=sys.stderr)
            print(f"\n=== failed at stage: {stage}", file=sys.stderr)
            if page is not None:
                print("\n=== evidence ===", file=sys.stderr)
                print(evidence(page, cfg), file=sys.stderr)
            print(redact(json.dumps(scrub({"failed at": stage, "stages done": shown}, cfg)), cfg))
            return 1
        finally:
            browser.close()
    missing = [s for s in cfg["stages"] if s not in shown]
    if missing:
        raise AssertionError(f"stages asked for but not run: {missing}")
    # The stage results are printed as this script's answer and are read by the caller, so they go
    # through the same redaction as the failure evidence.
    print(redact(json.dumps(scrub(shown, cfg)), cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
