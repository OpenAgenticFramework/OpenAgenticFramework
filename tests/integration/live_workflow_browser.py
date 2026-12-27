# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The browser half of the phase 4 workflows gate (OpenAgenticFramework#412): a person builds,
publishes, runs and approves a workflow whose agent step answers from a **real** model.

Runs inside the pinned Playwright image (scripts/first_run.sh's PLAYWRIGHT_IMAGE), started by
tests/integration/test_phase4_workflows_live.py with ``--network host`` so the browser reaches the
throwaway stack's UI on 127.0.0.1. Its settings, the admin's sign-in among them, arrive as one JSON
object on standard input, never as an argument or an environment variable. It prints one JSON line.

It asserts only what the page must show. The live test checks the run, its steps and its output
through the API afterwards, because a green page and a correct run are two different claims.

Two steps, chosen by ``step``:

``build``   sign in, make a workflow in the builder, add webhook -> agent -> approval ->
            respond_webhook from the palette, open the steps outline and connect them in it,
            publish it with a reason (it has no passing test, and cannot have one: its approval
            waits for a person). Prints the workflow's id and the node ids the builder gave each
            step.
``approve`` sign in, open the run, read the agent step's answer off the page, follow the waiting
            step to its approval, approve it, and watch the run reach ``succeeded``.

Mounts: e2e/first_run at /e2e (totp.py) and this directory at /live, as the S40 live run does.
"""

from __future__ import annotations

import json
import re
import sys
import traceback

sys.path[:0] = ["/tmp/pkgs", "/e2e"]

from playwright.sync_api import Page, expect, sync_playwright  # noqa: E402
from totp import from_uri  # noqa: E402

STEP_MS = 30_000
#: A real model's turn, and then the run's own wait: generous, because a timeout here is a false
#: failure of the gate and a slow answer is not a defect.
RUN_MS = 300_000
#: The Publish button and its reason form: ``data-testid`` in oaf-ui's
#: ``src/screens/m08/TestsPanel.tsx`` (``PublishWithTests``).
PUBLISH_TEST_ID = "publish-with-tests"


def sign_in(page: Page, cfg: dict) -> None:
    page.goto(cfg["ui"] + "/sign-in")
    page.get_by_label("Email").fill(cfg["email"])
    page.get_by_label("Password", exact=True).fill(cfg["password"])
    page.get_by_role("button", name="Sign in").click()
    code = page.get_by_label("Verification code")
    code.wait_for()
    # **The code is retyped once if the window turns under us.** A TOTP code lives 30 seconds and
    # `fresh()` waits only when under five remain, but the gap between generating it and the server
    # checking it is a fill, a click, a request and a validation -- several seconds on a fresh
    # install's first render. Measured over four passes: two sign-ins succeeded and two answered
    # "That code is not valid. Try again.", which is a window-boundary race, not a credential
    # fault. A wider margin makes it rare; retyping makes it a non-event, and retyping is what a
    # person does. Bounded at two attempts, so a genuinely wrong code still fails.
    for attempt in (1, 2):
        code.fill(from_uri(cfg["otpauth"]).fresh(margin=12.0))
        page.get_by_role("button", name="Continue").click()
        try:
            page.wait_for_url(lambda url: "/sign-in" not in url, timeout=15_000)
            break
        except Exception:
            stale = "not valid" in page.inner_text("body")
            if attempt == 2 or not stale:
                # Which half failed matters: still on /sign-in means the credentials or the code
                # were refused; anywhere else means something that is not a sign-in problem.
                raise AssertionError(
                    f"still at {page.url} after the second factor"
                    f"{' (the code was refused twice)' if stale else ''}"
                ) from None
            code = page.get_by_label("Verification code")
            code.wait_for()


def build(page: Page, cfg: dict) -> dict:
    """What a builder does by hand, in the order the builder's own suite does it."""
    page.goto(cfg["ui"] + "/workflows")
    page.get_by_role("button", name="New workflow").click()
    name = cfg["workflow_name"]
    # **New workflow opens a dialog**: a name, then Create. The first form of this filled the name
    # and waited for the editor's heading without pressing anything, so it timed out on a page that
    # was working perfectly -- the dialog was sitting there with its Create button, which is what
    # the failure dump showed ("Give it a name. You add its steps in the editor. / Name / Cancel /
    # Create"). Scoped to the dialog so the fields are the dialog's, not the page behind it.
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_label("Name").fill(name)
    dialog.get_by_role("button", name="Create").click()
    expect(page.get_by_role("heading", level=1, name=re.compile(re.escape(name)))).to_be_visible()

    palette = page.get_by_role("navigation", name="Add a step")
    panel = page.get_by_test_id("node-panel")

    palette.get_by_role("button", name="Add Webhook").click()
    expect(panel.get_by_role("heading", name="webhook (Webhook)")).to_be_visible()
    panel.get_by_label("When to answer").select_option(label="With the workflow's result")
    # **A key in a header, chosen explicitly.** The setting is optional, and leaving it unset gave a
    # published trigger whose rotated secret was not a header key: the call answered
    # `401 webhook.unauthenticated`, "The webhook signature or key is missing or wrong" -- with the
    # key in the header the API-driven suite uses. A caller that holds a key and a trigger that
    # wants a signature is a real misconfiguration a person can make in this panel, which is why
    # the gate picks the mode rather than relying on a default.
    panel.get_by_label("How callers prove who they are").select_option(label="A key in a header")

    palette.get_by_role("button", name="Add Agent", exact=True).click()
    expect(panel.get_by_role("heading", name="published (Agent)")).to_be_visible()
    panel.get_by_label("Agent", exact=True).fill(cfg["agent_id"])

    palette.get_by_role("button", name="Add Approval").click()
    panel.get_by_label("Subject").fill(cfg["approval_subject"])

    palette.get_by_role("button", name="Add Respond to webhook").click()

    # **The outline is behind a button** (oaf-ui#170): the workflow page starts with it closed and
    # draws nothing of it until "Show steps as a list" is pressed, so its region and its connect
    # forms do not exist before that. The choice is kept in the browser's storage, and this is a
    # fresh browser context, so it is always closed here. The v2026.12.2 exit run timed out on the
    # first connect form for exactly this (OpenAgenticFramework#794): the evidence dump listed no
    # `Outline of ...` region and showed the button.
    page.get_by_role("button", name="Show steps as a list").click()
    outline = page.get_by_role("region", name=f"Outline of {name}")
    expect(outline).to_be_visible()

    def connect(frm: str, port: str | None, to: str) -> None:
        form = outline.get_by_role("form", name=f"Connect {frm} to another step")
        if port:
            form.get_by_label("From output").select_option(label=port)
        form.get_by_label("To input").select_option(label=f"{to}: main")
        form.get_by_role("button", name=f"Connect {frm}").click()

    # **The reply comes before the approval, not after it.** The webhook answers
    # `with_result`, so M11 waits for the run's result and hands it to the caller; a
    # `respond_webhook` placed after a `human.approval` makes that caller wait for a person, and the
    # wait ends in `ReadTimeout` -> `503 platform.unavailable` with no clue in the response. That is
    # what the first form of this graph did, and the triggers log said so in one line: "trigger
    # response wait ended: ReadTimeout". M09 P4S-26 is the rule it was ignoring -- the run
    # continues after responding -- and the API-driven suite's graph is wired this way for exactly
    # that reason.
    connect("webhook", None, "published")
    connect("published", None, "respond_webhook")
    connect("respond_webhook", None, "approval")
    expect(page.locator(".react-flow__edge")).to_have_count(3)

    # **The agent's message comes from the connection, and a connection with no mapping passes
    # nothing.** `agent.published` takes only `agent_id` and `thread_key` (its settings schema), so
    # there is nowhere else to put the task. An unmapped edge published fine, started a child run,
    # and the child died with `engine.gave_up` -- "the run input carried no message and no other
    # value" (oaf-engines minimal/engine.py). The parent then failed `run.child_failed`, four
    # layers from the cause.
    #
    # Typed rather than picked: "Pick a field" offers the fields of a **sample**, and a workflow
    # that has never run has none ("Run the workflow once, or pin a sample, to pick from real
    # fields"). A builder's other option is an empty field with a value, which is this, and the
    # value is a quoted string because the field holds an expression.
    page.get_by_role(
        "button", name="Open connection webhook (main) to published (main)"
    ).first.click()
    mapping = page.get_by_test_id("mapping-panel")
    expect(mapping).to_be_visible()
    mapping.get_by_role("button", name="Add an empty field").click()
    # By role, not by label: `get_by_label("Field name")` also matches the completions listbox
    # labelled "Field names" and fails strict mode on two elements. The row opens with the name
    # "field"; renaming it is what makes the value's label "Value of task", so the value is
    # located by a pattern rather than by that exact name -- which would depend on when the
    # rename commits.
    mapping.get_by_role("textbox", name="Field name").fill("task")
    # The expression input is a `<textarea role="combobox">` with a real `<label for>`
    # (ExpressionBox.tsx), so it is **not** a textbox to Playwright and a textbox locator can never
    # match it, however the name is spelled. Located by its own role.
    mapping.get_by_role("combobox", name=re.compile(r"^Value of ")).fill('"' + cfg["task"] + '"')
    mapping.get_by_role("button", name="Close the connection panel").click()
    expect(page.get_by_test_id("save-status")).to_have_attribute("data-status", "saved")
    expect(page.get_by_test_id("save-status")).to_have_attribute("data-status", "saved")

    # **Publish sits with the page's actions** (#643), not under the Tests panel, so it is found by
    # its own component rather than by the panel it used to live in.
    #
    # **And a draft with no passing test is refused** (#628, oaf-ui#158): publishing needs a passing
    # test of what is on screen, or a person's reason. This graph cannot have a passing test run --
    # its approval step waits for a person, so a test run of it never completes -- which is the case
    # the reason exists for. The refusal opens the reason form in place of the button; the reason
    # is kept in the audit log with the version.
    publish = page.get_by_test_id(PUBLISH_TEST_ID)
    publish.get_by_role("button", name="Publish", exact=True).click()
    publish.get_by_label("Why publish without a passing test?").fill(
        "Phase 4 exit gate: the workflow waits on a person's approval, so a test run of it cannot "
        "complete; the gate runs and approves it next."
    )
    publish.get_by_role("button", name="Publish anyway").click()
    # Published is read-only, which is the page saying the publish landed rather than a toast.
    expect(page.get_by_text("This workflow is published", exact=False)).to_be_visible()
    return {"url": page.url, "nodes": ["webhook", "published", "approval", "respond_webhook"]}


def approve(page: Page, cfg: dict) -> dict:
    """The run as a person sees it: the agent's answer, the waiting step, the approval, the end.

    **A step's panel exists only once the step is opened.** The run view's regions are
    "About this run", "Steps" (a Drawing and a List tab), "Steps of <workflow>", "Files" and
    "Notifications" -- there is no `Step <id>` region until the outline's "Open step <id>" is
    pressed. An earlier form of this waited five minutes for `Step published` on a page that was
    showing the run correctly, because that name came from another suite's screens harness rather
    than from this view. The evidence dump listed the real regions and settled it.
    """
    page.goto(f"{cfg['ui']}/runs/{cfg['run_id']}")
    expect(page.get_by_role("heading", name="Steps", exact=True)).to_be_visible()
    # The list of steps, where each one can be opened by name (the builder's own pattern).
    page.get_by_role("button", name="List", exact=True).click()
    # **"Outline of <workflow>" on the List tab; "Steps of <workflow>" is the Drawing tab's.** The
    # two are different regions and only one is mounted at a time, so a name taken from the wrong
    # tab is invisible rather than wrong -- which is how the previous form timed out after clicking
    # to the very tab it needed. `m09-workflow-run.spec.ts` and `m08.spec.ts` both use
    # `^Outline of` after pressing List, and the failure dump listed `Steps of …` from the Drawing
    # tab, which is what made the pair visible.
    outline = page.get_by_role("region", name=re.compile(r"^Outline of "))
    expect(outline).to_be_visible()

    outline.get_by_role("button", name="Open step published").click()
    agent = page.get_by_role("region", name="Step published")
    agent.wait_for(timeout=RUN_MS)
    answer = agent.inner_text()

    outline.get_by_role("button", name="Open step approval").click()
    waiting = page.get_by_role("region", name="Step approval")
    waiting.wait_for(timeout=RUN_MS)
    link = waiting.get_by_test_id("node-pending-action")
    link.wait_for(timeout=RUN_MS)
    link.click()

    heading = page.get_by_role("heading", level=1)
    expect(heading).to_be_visible()
    asked = heading.inner_text()
    page.get_by_role("button", name="Approve").click()
    dialog = page.get_by_role("dialog")
    if dialog.count():
        dialog.get_by_role("button", name="Approve").click()
    expect(page.get_by_role("button", name="Approve")).to_have_count(0)

    page.goto(f"{cfg['ui']}/runs/{cfg['run_id']}")
    status = page.get_by_test_id("run-status")
    expect(status).to_have_attribute("data-run-status", "succeeded", timeout=RUN_MS)
    states = {}
    for node in cfg["nodes"]:
        frame = page.get_by_test_id("run-canvas").locator(f'[data-node="{node}"][data-state]')
        states[node] = frame.get_attribute("data-state")

    # **The model's answer is on the CHILD run's page, not in the parent's step panel.** An
    # `agent.published` node starts a child run and waits for it, so the parent's step reads
    # "Tokens: No model was called" -- which is true of that step and says nothing about the agent.
    # The child's page is the agent run view, with its trace, its tokens and its answer; it is
    # where a person reads what the model said.
    child = ""
    if cfg.get("child_run_id"):
        page.goto(f"{cfg['ui']}/runs/{cfg['child_run_id']}")
        expect(page.get_by_test_id("run-status")).to_be_visible(timeout=RUN_MS)
        child = page.inner_text("body")[:4000]
    return {"agent step": answer, "asked": asked, "states": states, "child page": child}


def evidence(page: Page, cfg: dict) -> str:
    """What the page was showing when a step failed, redacted.

    A Playwright timeout says only what it waited for, which cannot distinguish refused credentials
    from a moved field from a region that does not exist on this view. One pass of this gate costs a
    whole install, so the failure has to carry its own evidence.

    **This function was deleted once, by a patch that replaced everything between `approve` and
    `main` while `evidence` sat between them** -- and the next pass reported
    `NameError: name 'evidence' is not defined` instead of the regions it was meant to print. The
    diagnostic is the part most worth not breaking, because its absence is only discovered by the
    failure it was supposed to explain.

    Secrets go before anything is printed: the password, the two-factor URI, and any six-digit run
    (a live code).
    """
    try:
        url = page.url
        text = page.inner_text("body")[:1500]
    except Exception as exc:  # noqa: BLE001 - the page may be gone; say so rather than raising
        return f"(no page to read: {type(exc).__name__})"
    for value in (cfg.get("password", ""), cfg.get("otpauth", "")):
        if value:
            text = text.replace(value, "[redacted]")
    text = re.sub(r"\b\d{6}\b", "[code]", text)
    # The accessible names of every region, because "region X not found" is answerable only by
    # knowing which regions exist -- and a name guessed from another suite's harness is exactly
    # what put this gate here, twice.
    try:
        regions = [
            (r.get_attribute("aria-label") or r.inner_text()[:40]).strip()
            for r in page.get_by_role("region").all()[:40]
        ]
    except Exception as exc:  # noqa: BLE001 - the page may be gone
        regions = [f"(could not list regions: {type(exc).__name__})"]
    return (f"url={url}\n--- regions on the page ---\n{regions}\n"
            f"--- the page said ---\n{text}")


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = None
        try:
            page = browser.new_context().new_page()
            page.set_default_timeout(STEP_MS)
            expect.set_options(timeout=STEP_MS)
            sign_in(page, cfg)
            shown = build(page, cfg) if cfg["step"] == "build" else approve(page, cfg)
        except Exception:
            # **The traceback first, the evidence last.** The caller keeps the *tail* of this
            # stream (`err[-4000:]`), and a Playwright traceback is long enough to push a dump off
            # the front -- which is how pass 14's `url=` line and its region list were lost while
            # the page text survived. Printed here rather than re-raised so the order is ours.
            traceback.print_exc()
            if page is not None:
                print("\n=== evidence ===", file=sys.stderr)
                print(evidence(page, cfg), file=sys.stderr)
            return 1
        finally:
            browser.close()
    print(json.dumps(shown))
    return 0


if __name__ == "__main__":
    sys.exit(main())
