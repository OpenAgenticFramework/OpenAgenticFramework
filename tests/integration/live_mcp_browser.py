# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The browser half of the live MCP tool check (tests/integration/test_mcp_tool_live.py): a person
adds their own MCP server on the MCP servers screen, and later reads the run that used its tool.

Runs inside the pinned Playwright image, started by the test with ``--network host``. Settings, the
admin's sign-in among them, arrive as one JSON object on standard input, never as an argument. It
prints one JSON line: what each stage saw, or ``{"failed at": ..., "stages done": ...}`` and exit 1.

``sign_in``, ``step_up``, ``appeared`` and ``redact`` are the agents gate's
(``live_agent_browser.py``), imported rather than copied: that file is mounted beside this one.

Stages, in the order asked:

* ``add the MCP server`` -- ``/connections/mcp``, "Add an MCP server", the name, the address and the
  tool to admit as a read, "Add and import"; then the server's tool list must show the tool as
  "Only reads". The screen's strings are oaf-ui's ``connections.mcp.*`` (``McpServers.tsx``).
* ``read the run`` -- ``/runs/<id>``: the page text, for the test to look for the tool's call in.
"""

from __future__ import annotations

import json
import re
import sys
import traceback

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/live"]

from playwright.sync_api import Page, expect, sync_playwright  # noqa: E402

from live_agent_browser import appeared, redact, sign_in, step_up  # noqa: E402

STEP_MS = 30_000
#: The import fetches the server's listing through the egress proxy before the dialog closes.
IMPORT_MS = 120_000

STAGES = ("add the MCP server", "read the run")


def add_the_mcp_server(page: Page, cfg: dict) -> dict:
    page.goto(cfg["ui"] + "/connections/mcp")
    page.get_by_role("button", name="Add an MCP server").first.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_label("Name", exact=True).fill(cfg["server_name"])
    dialog.get_by_label("Address", exact=True).fill(cfg["server_url"])
    dialog.get_by_label("Tools that only read").fill(cfg["read_tool"])
    dialog.get_by_role("button", name="Add and import").click()
    step_up(page, cfg)
    # The dialog closes on success and stays open with the error on a refusal: wait for either, and
    # report the dialog's own words when it stayed.
    try:
        expect(page.get_by_role("dialog")).to_have_count(0, timeout=IMPORT_MS)
    except AssertionError:
        still = page.get_by_role("dialog")
        words = still.first.inner_text()[:600] if still.count() else ""
        raise AssertionError(f"the add dialog did not close; it reads: {words!r}") from None
    tools = page.get_by_role("list", name=f"Tools from {cfg['server_name']}")
    expect(tools).to_be_visible(timeout=STEP_MS)
    row = tools.get_by_role("listitem").filter(has_text=cfg["read_tool"])
    expect(row.first).to_be_visible(timeout=STEP_MS)
    expect(row.first).to_contain_text("Only reads")
    return {"tool row": row.first.inner_text()[:200],
            "screen": redact(page.locator("#main").inner_text(), cfg)[:600]}


def read_the_run(page: Page, cfg: dict) -> dict:
    page.goto(cfg["ui"] + f"/runs/{cfg['run_id']}")
    main = page.locator("#main")
    expect(main).to_be_visible(timeout=STEP_MS)
    # The run view loads its steps after the frame: wait for the tool's name, bounded, and hand
    # the page back either way -- the test decides what its absence means.
    wanted = re.compile(re.escape(cfg["read_tool"]))
    seen = appeared(page.get_by_text(wanted).first, 30_000)
    return {"tool named on the page": seen,
            "page": redact(main.inner_text(), cfg)[:3000]}


def main() -> int:
    cfg = json.load(sys.stdin)
    unknown = [s for s in cfg.get("stages", []) if s not in STAGES]
    if unknown:
        print(f"unknown stage(s) {unknown}; this script knows {list(STAGES)}", file=sys.stderr)
        print(json.dumps({"failed at": "config", "stages done": {}}))
        return 1
    shown: dict = {}
    stage = "sign in"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(STEP_MS)
        try:
            sign_in(page, cfg)
            shown["sign in"] = page.url
            for stage in cfg["stages"]:
                if stage == "add the MCP server":
                    shown[stage] = add_the_mcp_server(page, cfg)
                elif stage == "read the run":
                    shown[stage] = read_the_run(page, cfg)
                print(f"stage done: {stage}", file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001 - every failure is reported with its stage, then exit 1
            body = ""
            try:
                body = redact(page.locator("body").inner_text(), cfg)[:2000]
            except Exception:  # noqa: BLE001
                pass
            print(redact(traceback.format_exc(), cfg), file=sys.stderr)
            print(f"page at the failure ({page.url}):\n{body}", file=sys.stderr)
            print(json.dumps({"failed at": stage, "stages done": shown}))
            return 1
        finally:
            browser.close()
    print(json.dumps(shown))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
