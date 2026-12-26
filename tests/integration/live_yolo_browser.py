# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The browser test of *act without asking* (OpenAgenticFramework#572): an admin turns the setting
on, sees the banner, has the assistant build **and publish** an agent and a workflow with no card at
all, turns it off from the banner, and the cards come back.

Real UI actions only: no API calls, no approval through the API, no database edits (the one
exception is putting the setting back after a failure, which proves nothing: ``_write_off``). Runs inside the
pinned Playwright image (scripts/first_run.sh's PLAYWRIGHT_IMAGE) with ``--network host`` against an
install built by ``scripts/first_run.sh`` (KEEP=1) on the release under test, from another machine:

    docker run --rm -i --network host --user "$(id -u):$(id -g)" -e HOME=/tmp \\
      --cap-drop ALL --security-opt no-new-privileges \\
      --security-opt "seccomp=$PWD/e2e/first_run/no-network-events.seccomp.json" \\
      -v "$PWD/e2e/first_run:/e2e:ro" -v "$PWD/tests/integration:/live:ro" -w /tmp \\
      "$PLAYWRIGHT_IMAGE" sh -c 'python3 -m pip install -q --no-cache-dir --require-hashes \\
        --only-binary :all: --target /tmp/pkgs -r /e2e/requirements.txt >&2 </dev/null; \\
        exec python3 -I /live/live_yolo_browser.py' < cfg.json

``cfg.json`` holds ``ui``, ``email``, ``password``, ``otpauth`` (the admin's sign-in, never an
argument), and optionally ``stages``. The workspace needs a provider and an assistant model that can
use tools. It prints one JSON line: what each stage saw, or ``{"failed at": <stage>, ...}`` and exits
1, with the page's evidence on standard error.

``served``, ``sign_in``, ``appeared`` and ``evidence`` are copies of ``live_agent_browser.py``'s,
for the reason that file gives: its passes are proven against one tree.

**The setting is never left on.** ``turn_on`` records it before the click that does it, and every
exit path -- the failure handler and the ``finally`` that an interrupt also reaches -- calls
``leave_off``, which writes it off in a fresh session and reads it back. When the request that
turned it on was never seen answered, no read proves it will not land later: the run fails, saying
the workspace may still act without asking and has to be checked by hand. A stage that fails between
``turn on`` and ``turn off`` would otherwise leave a kept install acting unasked until somebody
noticed.

**Where the card is, since OpenAgenticFramework#591.** M15 section 3 *A first build, and building
without asking* made a first build ask nothing until its first publish, which keeps exactly one
card. So with the setting **off** the card arrives after a whole build, not before anything is made
(``cards_return`` is bounded by ``BUILD_S`` for that reason), and "no cards during the build" is no
longer evidence about this setting on its own -- publishing unasked is. The gate reads the rule that
answered each action off the run events to tell the two apart.
"""

from __future__ import annotations

import json
import re
import sys
import time
import traceback
from typing import Any

sys.path[:0] = ["/tmp/pkgs", "/e2e"]

from playwright.sync_api import Page, expect, sync_playwright  # noqa: E402
from totp import from_uri  # noqa: E402

STEP_MS = 30_000
#: How long the assistant may take to build and publish one agent or workflow unasked.
BUILD_S = 600
#: How often the builder is looked at while it works; each look counts approval cards.
POLL_S = 5
#: How long the builder's own pane may take to appear after "Start building". **Not a bound on any
#: card:** since OpenAgenticFramework#591 the one card of a first build arrives at the first
#: publish, so `cards_return` gives it `BUILD_S`, the same as a build.
FIRST_LOOK_MS = 120_000
#: The path of `getAssistantSettings` and `updateAssistantSettings`.
SETTINGS_PATH = "/v1/assistant/settings"

AGENT_BRIEF = (
    "Build an agent that greets a person by name in one friendly sentence. Use the default model, "
    "no tools. When it is ready, publish it."
)
WORKFLOW_BRIEF = (
    "Build a workflow started by hand that takes a name and returns a one-line greeting for it. "
    "Keep it to the fewest nodes. When it is ready, publish it."
)
AGAIN_BRIEF = "Build an agent that says hello. Use the default model, no tools. Then publish it."


def appeared(locator, ms: int = 5_000) -> bool:
    """Whether something turns up within ``ms`` (never "it does not exist")."""
    try:
        expect(locator.first).to_be_visible(timeout=ms)
        return True
    except AssertionError:
        return False


def served(page: Page, url: str, ready) -> None:
    """Open ``url`` and wait for the app to have rendered, reloading if it has not."""
    for _ in range(3):
        page.goto(url)
        if appeared(ready, 20_000):
            return
        page.reload()
    raise AssertionError(f"{url} served no application after 3 attempts")


def sign_in(page: Page, cfg: dict) -> None:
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


#: ``left_on``: whether this run **may have** turned the setting on and has not turned it off again.
#: Set before the click that turns it on, so ``main`` puts it back on every exit while this is set.
#: ``unanswered``: whether that request's answer was never seen (a timeout, an interrupt, a closed
#: page). It may then still land after anything written here, so ``left_on`` is never cleared.
STATE = {"left_on": False, "unanswered": False}


def _of_setting(response: Any, method: str) -> bool:
    """Whether ``response`` answers a ``method`` of the workspace's setting."""
    return (response.request.method == method
            and response.url.split("?")[0].endswith(SETTINGS_PATH))


def turn_on(page: Page, cfg: dict) -> dict:
    """Settings: the toggle, its confirmation, and the state it then shows."""
    page.goto(cfg["ui"] + "/settings")
    toggle = page.get_by_test_id("yolo-toggle")
    expect(toggle).to_be_visible()
    expect(toggle).to_be_enabled()
    expect(toggle).not_to_be_checked()  # off by default
    toggle.click()  # controlled: the dialog confirms before the box is checked
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    # Recorded **before** the click: the server can turn the setting on and the click still not
    # return (a timeout, an interrupt), and `leave_off` does nothing for a run that recorded nothing.
    # From here until its answer is seen, whether the request was sent at all is not known either.
    STATE["left_on"] = STATE["unanswered"] = True
    # Only a 2xx is its answer: any other status may be a proxy's, which says nothing about what the
    # server behind it did or is still doing.
    with page.expect_response(lambda r: _of_setting(r, "PUT") and r.ok, timeout=STEP_MS):
        dialog.get_by_role("button", name="Turn on").click()
    STATE["unanswered"] = False
    expect(dialog).to_have_count(0)
    expect(toggle).to_be_checked()
    # It is the workspace's setting, not this page's state: a reload still shows it on.
    page.reload()
    expect(page.get_by_test_id("yolo-toggle")).to_be_checked()
    return {"toggle": "on"}


def banner_on_home(page: Page, cfg: dict) -> dict:
    page.goto(cfg["ui"] + "/")
    banner = page.get_by_test_id("yolo-banner")
    expect(banner).to_be_visible()
    expect(banner.get_by_test_id("yolo-turn-off")).to_be_visible()
    return {"banner": banner.inner_text()[:200]}


def _cards(page: Page) -> int:
    return page.get_by_test_id("approval-card").count()


def _watch_unasked(page: Page, published, what: str) -> dict:
    """Wait for ``published`` while counting approval cards at every look. One card is a failure:
    with the setting on the assistant asks nobody. A page that does not live-update is reloaded
    every minute, so "no card" is never read off a stale page."""
    started = time.monotonic()
    looks = cards_seen = reloads = 0
    last_reload = started
    while time.monotonic() - started < BUILD_S:
        looks += 1
        cards_seen = max(cards_seen, _cards(page))
        if cards_seen:
            raise AssertionError(f"{what}: an approval card appeared with the setting on")
        if appeared(published, 1_000):
            # One more look after a reload: a card raised just before publish must not hide.
            page.reload()
            reloads += 1
            if _cards(page):
                raise AssertionError(f"{what}: an approval card was on the page after publishing")
            expect(page.get_by_test_id("yolo-banner")).to_be_visible()
            return {"published after s": round(time.monotonic() - started), "looks": looks,
                    "reloads": reloads, "cards": 0}
        if time.monotonic() - last_reload > 60:
            page.reload()
            reloads += 1
            last_reload = time.monotonic()
        time.sleep(POLL_S)
    raise AssertionError(f"{what}: not published within {BUILD_S}s ({looks} looks, no card seen)")


def build_agent_unasked(page: Page, cfg: dict) -> dict:
    page.goto(cfg["ui"] + "/agents/build")
    main = page.locator("#main")
    main.get_by_label("What should the agent do?").fill(cfg.get("agent_brief", AGENT_BRIEF))
    main.get_by_role("button", name="Start building").click()
    expect(page.get_by_role("region", name="The agent")).to_be_visible(timeout=FIRST_LOOK_MS)
    expect(page.get_by_test_id("yolo-banner")).to_be_visible()
    # The assistant has finished when the builder offers its next steps; the cards are counted
    # until then. Publication is then asserted **positively**, on the agent's own page.
    next_steps = page.get_by_role("navigation", name="Next steps")
    seen = _watch_unasked(page, next_steps, "agent")
    seen["builder url"] = page.url
    href = next_steps.get_by_role("link").first.get_attribute("href")
    if not href or not re.search(r"/agents/agt_[0-9a-f]+", href):
        raise AssertionError(f"agent: the next steps link to no agent ({href!r})")
    page.goto(cfg["ui"] + href)
    published = page.get_by_text(re.compile(r"is published as version \d+"))
    started = time.monotonic()
    while not appeared(published, 10_000):
        if time.monotonic() - started > 120:
            raise AssertionError("agent: its page never says it is published")
        page.reload()
    if _cards(page):
        raise AssertionError("agent: an approval card is on the agent's page")
    seen["agent page"] = published.first.inner_text()[:120]
    return seen


def build_workflow_unasked(page: Page, cfg: dict) -> dict:
    page.goto(cfg["ui"] + "/workflows/build")
    main = page.locator("#main")
    main.get_by_label("Describe the workflow in one sentence").fill(
        cfg.get("workflow_brief", WORKFLOW_BRIEF))
    main.get_by_role("button", name="Start building").click()
    published = page.get_by_text(
        re.compile(r"Published as version \d+|This workflow is published", re.I))
    seen = _watch_unasked(page, published, "workflow")
    seen["builder url"] = page.url
    return seen


def turn_off(page: Page, cfg: dict) -> dict:
    """One click on the banner's Turn off, and the banner goes everywhere."""
    page.goto(cfg["ui"] + "/")
    banner = page.get_by_test_id("yolo-banner")
    expect(banner).to_be_visible()
    banner.get_by_test_id("yolo-turn-off").click()
    expect(page.get_by_test_id("yolo-banner")).to_have_count(0)
    page.reload()
    expect(page.locator("#main")).to_be_visible()
    if appeared(page.get_by_test_id("yolo-banner"), 5_000):
        raise AssertionError("the banner came back after a reload: the setting is still on")
    page.goto(cfg["ui"] + "/settings")
    expect(page.get_by_test_id("yolo-toggle")).to_be_enabled()  # drawn unchecked until it is read
    expect(page.get_by_test_id("yolo-toggle")).not_to_be_checked()
    STATE["left_on"] = False
    return {"toggle": "off"}


def cards_return(page: Page, cfg: dict) -> dict:
    """With the setting off the assistant asks again -- **at the first publish**, which is where the
    one card now is.

    **This is bounded by a whole build, not by a first card.** Until
    OpenAgenticFramework#591 the assistant asked before it made anything, so a card arrived within
    a couple of minutes of "Start building" and `FIRST_CARD_MS` was the right bound. M15 section 3
    *A first build, and building without asking* changed that: in a `build_agent` conversation
    nothing asks until the first publish, which keeps **exactly one** card. So the card this stage
    waits for comes after the model has designed the agent, written the draft and test-run it --
    the same `BUILD_S` the unasked stages are given. Bounded the old way it fails every run, and
    fails saying "no approval card with the setting off", which reads as the product being broken
    rather than this file being a design change behind.

    **What this stage does not try to prove.** That the card is the *publish* card is checked by the
    gate, from `/v1/pending-actions`, where the action's `confirms.operation_id` says so exactly. It
    was first written here as "the agent's page does not say it is published" -- read on the
    **builder** page, where that sentence never appears either way, so it would have passed whatever
    the product did. An absence assertion is only worth anything where the presence is possible.
    """
    page.goto(cfg["ui"] + "/agents/build")
    main = page.locator("#main")
    main.get_by_label("What should the agent do?").fill(cfg.get("again_brief", AGAIN_BRIEF))
    main.get_by_role("button", name="Start building").click()
    pane = page.get_by_role("region", name="The agent")
    expect(pane).to_be_visible(timeout=FIRST_LOOK_MS)
    card = page.get_by_test_id("approval-card")
    started = last_reload = time.monotonic()
    looks = reloads = 0

    def returned() -> dict:
        if appeared(page.get_by_test_id("yolo-banner"), 2_000):
            raise AssertionError("the banner is shown with the setting off")
        return {"cards": card.count(), "banner": "absent", "builder url": page.url,
                "card after s": round(time.monotonic() - started), "looks": looks,
                "reloads": reloads}

    # The same cadence as `_watch_unasked`: look often, reload once a minute. The builder has been
    # measured not to live-update (live_agent_browser.py's note of 22 Nov), so "no card" is never
    # read off a page that was never redrawn -- and a reload per look would redraw a working
    # builder roughly ninety times for nothing.
    while time.monotonic() - started < BUILD_S:
        looks += 1
        if appeared(card, 1_000):
            return returned()
        if time.monotonic() - last_reload > 60:
            page.reload()
            reloads += 1
            last_reload = time.monotonic()
            expect(pane).to_be_visible(timeout=FIRST_LOOK_MS)
        time.sleep(POLL_S)
    # One last look at a page redrawn after the bound: the card may have come since the last reload.
    page.reload()
    reloads += 1
    expect(pane).to_be_visible(timeout=FIRST_LOOK_MS)
    if appeared(card, STEP_MS):
        return returned()
    raise AssertionError(
        f"no approval card with the setting off within {BUILD_S}s ({looks} looks, {reloads} "
        "reloads). With the setting off a first build asks nothing until the first publish, which "
        "keeps exactly one card (M15, OpenAgenticFramework#591); none arrived.")


STAGES: dict[str, Any] = {
    "turn on": turn_on,
    "banner on home": banner_on_home,
    "build an agent unasked": build_agent_unasked,
    "build a workflow unasked": build_workflow_unasked,
    "turn off": turn_off,
    "cards return": cards_return,
}


def _read_setting(page: Page, cfg: dict) -> tuple[Any, bool]:
    """What the **server** says the setting is, from the settings screen's own read of it, with the
    request that asked. Never the checkbox: it is drawn unchecked until that read has answered."""
    with page.expect_response(lambda r: r.ok and _of_setting(r, "GET"),
                              timeout=STEP_MS) as answer:
        page.goto(cfg["ui"] + "/settings")
    return answer.value.request, bool(answer.value.json()["act_without_asking"])


def _write_off(page: Page, read: Any) -> None:
    """Write *off*, whatever the setting is now: with the toggle this can only be said to a setting
    that reads on, and the case that matters is one that reads off and is about to be on. It is
    sent as the settings screen sends it, with the credential of that screen's own read."""
    answer = page.request.put(
        read.url, data={"act_without_asking": False}, timeout=STEP_MS,
        headers={"authorization": read.all_headers()["authorization"]})
    if not answer.ok:
        raise AssertionError(f"writing the setting off answered {answer.status}")


def _put_off(browser: Any, cfg: dict) -> str:
    """Write the setting off and read it back off, or raise. The page that turned it on is closed
    first, so that it sends nothing more."""
    for context in list(browser.contexts):
        try:
            context.close()
        except Exception as exc:  # noqa: BLE001 - a page that cannot be closed does not stop the write
            print(f"could not close a page: {type(exc).__name__}", file=sys.stderr, flush=True)
    page = browser.new_context().new_page()
    page.set_default_timeout(STEP_MS)
    sign_in(page, cfg)
    read, was_on = _read_setting(page, cfg)
    _write_off(page, read)
    if _read_setting(page, cfg)[1]:
        raise AssertionError("it reads on after being written off")
    return "turned off" if was_on else "was already off"


def leave_off(browser: Any, cfg: dict) -> str:
    """Leave the setting off, in a fresh session, when this run turned it on, or may have, and a
    stage failed before turning it off. Reports what it did; never raises. ``left_on`` is cleared
    only when that is certain, and while it is set ``main`` fails."""
    if not STATE["left_on"]:
        return "not needed"
    try:
        done = _put_off(browser, cfg)
        doubt = ("the request that turns it on was never seen answered and may still land"
                 if STATE["unanswered"] else None)
    except Exception as exc:  # noqa: BLE001 - reported, never masking the stage's own failure
        done, doubt = "not confirmed off", f"{type(exc).__name__}: {str(exc)[:200]}"
    if doubt is None:
        STATE["left_on"] = False
        return done
    failed = (f"{done}, BUT THE WORKSPACE MAY STILL ACT WITHOUT ASKING: {doubt}. "
              "Check the setting by hand.")
    print(f"\n!!! {failed}", file=sys.stderr, flush=True)
    return failed


def evidence(page: Page, cfg: dict) -> str:
    """What the page showed when a stage failed, with the secrets and any live code removed."""
    try:
        url = page.url
        text = page.inner_text("body")[:1500]
    except Exception as exc:  # noqa: BLE001 - the page may be gone; say so rather than raising
        return f"(no page to read: {type(exc).__name__})"
    for value in (cfg.get("password", ""), cfg.get("otpauth", "")):
        if value:
            text = text.replace(value, "[redacted]")
    text = re.sub(r"\b\d{6}\b", "[code]", text)
    return f"url={url}\n--- the page said ---\n{text}"


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    stages = cfg.get("stages") or list(STAGES)
    unknown = [s for s in stages if s not in STAGES]
    if unknown:
        print(f"unknown stage(s) {unknown}; this script knows {list(STAGES)}", file=sys.stderr)
        return 2
    done: dict[str, Any] = {}
    current = "sign in"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = None
        try:
            page = browser.new_context().new_page()
            page.set_default_timeout(STEP_MS)
            expect.set_options(timeout=STEP_MS)
            sign_in(page, cfg)
            for current in stages:
                done[current] = STAGES[current](page, cfg)
                print(f"stage done: {current}", file=sys.stderr, flush=True)
        except Exception:
            traceback.print_exc()
            if page is not None:
                print("\n=== evidence ===", file=sys.stderr)
                print(evidence(page, cfg), file=sys.stderr)
            print(json.dumps({"failed at": current, "stages done": done,
                              "setting": leave_off(browser, cfg)}))
            return 1
        finally:
            # Also on an exit this handler does not see (an interrupt): never left on.
            if STATE["left_on"]:
                print(f"setting: {leave_off(browser, cfg)}", file=sys.stderr)
            browser.close()
    if STATE["left_on"]:
        print(json.dumps({"failed at": "leaving the setting off", "stages done": done}))
        return 1
    print(json.dumps(done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
