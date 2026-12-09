# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The browser half of S40's live run (tests/integration/test_factory_live.py): two chat turns on an
agent's page, the second needing the first, then a reload.

Runs inside the pinned Playwright image (scripts/first_run.sh's PLAYWRIGHT_IMAGE), started by the live
test with ``--network host`` so the browser reaches the kept stack's UI and API on 127.0.0.1. Its
settings, including the admin's sign-in, arrive as one JSON object on standard input, never as an
argument or an environment variable. It prints one JSON line: the turns the page showed after each
send and after the reload. It asserts only what the page must show; the live test checks the runs and
the thread through the API.

Mounts: e2e/first_run at /e2e (totp.py) and this directory at /live. The hash-pinned packages are
installed to /tmp/pkgs first, as first_run.sh does.
"""

from __future__ import annotations

import json
import sys

sys.path[:0] = ["/tmp/pkgs", "/e2e"]

from playwright.sync_api import expect, sync_playwright  # noqa: E402
from totp import from_uri  # noqa: E402

STEP_MS = 30_000
TURN_MS = 240_000


def main() -> int:
    cfg = json.loads(sys.stdin.read())
    ui, agent_id, questions = cfg["ui"], cfg["agent_id"], cfg["questions"]
    shown: dict[str, list[str]] = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_context().new_page()
            page.set_default_timeout(STEP_MS)
            expect.set_options(timeout=STEP_MS)

            page.goto(ui + "/sign-in")
            page.get_by_label("Email").fill(cfg["email"])
            page.get_by_label("Password", exact=True).fill(cfg["password"])
            page.get_by_role("button", name="Sign in").click()
            code = page.get_by_label("Verification code")
            code.wait_for()
            code.fill(from_uri(cfg["otpauth"]).fresh())
            page.get_by_role("button", name="Continue").click()
            page.wait_for_url(lambda url: "/sign-in" not in url)

            page.goto(f"{ui}/agents/{agent_id}")
            expect(page.get_by_role("region", name="Chat")).to_be_visible()
            expect(page.get_by_test_id("agent-memory")).to_have_text("On")
            turns = page.get_by_role("list", name="Conversation history").locator("li[data-role]")
            for n, question in enumerate(questions, 1):
                page.get_by_label("Your message").fill(question)
                page.get_by_role("button", name="Send").click()
                expect(turns).to_have_count(2 * n, timeout=TURN_MS)
                expect(turns.nth(2 * n - 2)).to_contain_text(question)
                shown[f"turn {n}"] = turns.all_inner_texts()

            page.reload()
            expect(turns).to_have_count(2 * len(questions))
            shown["after reload"] = turns.all_inner_texts()
        finally:
            browser.close()
    print(json.dumps(shown), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
