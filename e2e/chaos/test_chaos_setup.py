# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The chaos suite's install: the diagnostic suite's setup, then a handoff to the suite on the host.

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=chaos`, inside the pinned Playwright image.
The chaos suite itself (tests/chaos/) runs on the host, because it kills containers; this part does
what only a browser can, on an install a person could have set up:

1. the first-run drive through step 6 (the runner check), signed in as the first admin;
2. the diag-sink admitted through the operator egress allowlist and an `openai_compatible`
   provider at it with its planted key, tested (the diagnostic suite's `_provider`);
3. an API key for the suite (role `admin`, expiring in one day), because the session borrowed
   from the page lasts 15 minutes and the suite runs for longer than that. Only a session mints a
   key (ADR 0014), which is why it is minted here;
4. the handoff: `{api_key, provider_id}` written to `$OAF_CHAOS_HANDOFF_DIR/handoff.json`, a file
   created exclusively with mode 0600 in the 0700 directory first_run.sh made for this run alone.
   The suite reads it once and deletes it; first_run.sh removes the directory on every exit path.
   The key is a credential of a throwaway install that is torn down with it, and it is never
   printed.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

# Module imports, not class imports: a TestCase bound in this module's namespace would be
# discovered and run here as well.
import test_diagnostic
from test_first_run import STEP_TIMEOUT_MS, _env

from playwright.sync_api import expect, sync_playwright


class ChaosSetup(test_diagnostic.Diagnostic):
    # Not this suite's: discovery would otherwise run the inherited tests here as well.
    test_clean_install_reaches_home_through_setup_with_no_hand_edits = None
    test_diagnostic_run_succeeds = None

    def test_chaos_install_handed_off(self) -> None:
        handoff_dir = _env("OAF_CHAOS_HANDOFF_DIR")
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(accept_downloads=True, locale="en-US")
                page = context.new_page()
                page.set_default_timeout(STEP_TIMEOUT_MS)
                expect.set_options(timeout=STEP_TIMEOUT_MS)
                page.on("request", self._watch_bearer)
                self._drive(page)  # setup through step 6, to Home, signed in
            finally:
                browser.close()

        provider_id = self._provider()
        expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        status, created = self._api("POST", "/v1/api-keys",
                                    {"name": "chaos suite", "role": "admin", "expires_at": expires})
        # A 201 body holds the key, so only an error body's code is ever quoted.
        self.assertEqual(status, 201, f"POST /v1/api-keys: {status} "
                                      f"{self._code(created) if status >= 400 else ''}")
        value = created.get("value") if isinstance(created, dict) else None
        self.assertTrue(isinstance(value, str) and value, "the created API key shows no value")
        self._secrets.append(value)
        fd = os.open(os.path.join(handoff_dir, "handoff.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            json.dump({"api_key": value, "provider_id": provider_id}, out)
        print("chaos setup: install ready, provider tested, API key handed to the suite", flush=True)
