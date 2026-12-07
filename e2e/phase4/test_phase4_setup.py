# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The phase 4 workflow suite's install: the first-run drive, the model stub as a provider, then a
handoff to the suite on the host (tests/integration/test_phase4_workflows.py).

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=phase4`, inside the pinned Playwright image.
The suite itself runs on the host, because it restarts platform containers while a run waits; this
part does what only a browser can, on an install a person could have set up:

1. the first-run drive through step 6 (the runner check), signed in as the first admin;
2. the model stub (tests/fixtures/llm-stub/) admitted through the operator egress allowlist for
   route kinds `key_test` and `provider`, and an `openai_compatible` provider at it with its
   planted key, tested: the workflow's quick agent answers through it;
3. an API key for the suite (role `admin`, expiring in one day), because the session borrowed from
   the page lasts `access_token_minutes` -- 1 to 15, default 15 (ADR 0009 amendment 6), so 15 is the
   most it can be and not what it is -- and the suite restarts the API under it. Only a session mints
   a key (ADR 0014), which is why it is minted here. **This setup is short enough to finish inside
   that window; the suite it hands off to is not**, which is why the handoff now carries the refresh
   token as well (OpenAgenticFramework#413);
4. the workspace's Mattermost adapter at the Mattermost stub (tests/fixtures/mattermost-stub/,
   https with this run's CA), admitted through the egress allowlist for route kinds `key_test`
   and `chat_delivery`; then the admin's own Mattermost channel, verified with the six-digit code
   M13 posts to the stub, read back from the stub -- so M13 sends the approval's link to that
   chat (oaf-api#516). Channels are a member's own and admit a session only, which is why this is
   done here;
5. phase 4 only: the operator's inbound mail domain set to the test domain (`PUT
   /v1/operator/inbound-email`, an operator's session only), so the suite's inbound-email line can
   send to a trigger's `<local>@in.<domain>` address through the `triggers-smtp` listener;
6. the handoff: `{api_key, provider_id, user_id, mm_username, mail_domain}` (the admin, the approval's recipient: `getMe`
   answers a session only) written to `$OAF_P4_HANDOFF_DIR/handoff.json`, a file
   created exclusively with mode 0600 in the 0700 directory first_run.sh made for this run alone.
   The suite reads it once and deletes it; first_run.sh removes the directory on every exit path.
   The key is a credential of a throwaway install torn down with it, and it is never printed.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

# Module imports, not class imports: a TestCase bound in this module's namespace would be
# discovered and run here as well.
import test_diagnostic
from test_first_run import STEP_TIMEOUT_MS, _env

from playwright.sync_api import expect, sync_playwright

# The model stub's planted key (tests/fixtures/llm-stub/compose.yaml). Not a secret: it exists to be
# looked for, and found only where the broker holds it.
STUB_KEY = os.environ.get("OAF_SLICE_STUB_KEY", "sk-PLANTED-slice")


MM_USERNAME = "first-run"
# The inbound mail domain of the test stack. The hosted inbox's domain and MX are a maintainers'
# decision not yet taken (D5, OpenAgenticFramework#47); `.test` is reserved and never resolves.
MAIL_DOMAIN = "oaf-e2e.test"
MM_TOKEN = os.environ.get("OAF_P4_MM_TOKEN", "")


def mm_posts(url: str, ca: str) -> list[dict]:
    """Every post the Mattermost stub recorded, oldest first. The planted bot token is its key."""
    req = urllib.request.Request(url.rstrip("/") + "/stub/posts")
    req.add_header("Authorization", f"Bearer {MM_TOKEN}")
    with urllib.request.urlopen(req, timeout=10, context=ssl.create_default_context(cafile=ca)) as resp:
        return list(json.load(resp).get("posts") or [])


class Phase4Setup(test_diagnostic.Diagnostic):
    # Not this suite's: discovery would otherwise run the inherited tests here as well.
    test_clean_install_reaches_home_through_setup_with_no_hand_edits = None
    test_diagnostic_run_succeeds = None

    #: The refresh token that renews the admin's session (OpenAgenticFramework#413). Empty until
    #: ``_capture_refresh`` reads it, and empty is survivable: the suite then behaves as it did
    #: before, failing 401 past the token's life, rather than failing here for a different reason.
    refresh_token: str = ""

    def _capture_refresh(self, context) -> None:
        """Read ``__Secure-oaf_refresh`` from the browser context, before the browser is closed.

        It is an ``HttpOnly`` cookie (ADR 0009 point 2), so no page script can reach it, but the
        automation context can -- which is the whole reason the renewal can be handed to a suite that
        has no password and no two-factor secret. It never reaches a log: it goes into ``_secrets``,
        so the redactor covers it, and from here only into the 0600 handoff.
        """
        try:
            cookies = context.cookies()
        except Exception as exc:  # noqa: BLE001 - a capture failure must not fail the setup
            print(f"phase 3 setup: could not read the refresh cookie ({type(exc).__name__}); "
                  f"the suite will not be able to renew its session", flush=True)
            return
        for cookie in cookies:
            if cookie.get("name") == "__Secure-oaf_refresh" and cookie.get("value"):
                self.refresh_token = str(cookie["value"])
                self._secrets.append(self.refresh_token)
                print("phase 3 setup: the session's refresh token captured for the suite", flush=True)
                return
        names = sorted({str(c.get("name")) for c in cookies})
        print(f"phase 3 setup: no __Secure-oaf_refresh cookie after sign-in (saw {names}); "
              f"the suite will not be able to renew its session", flush=True)

    def _stub_provider(self) -> str:
        llm = _env("OAF_SLICE_LLM_URL").rstrip("/")
        parsed = urlparse(llm)
        if not parsed.hostname or not parsed.port:
            raise AssertionError("OAF_SLICE_LLM_URL must be http://<address>:<port>")
        status, tenant = self._api("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
        status, current = self._api("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(current)}")
        entry = {
            "target": parsed.hostname,
            "port": parsed.port,
            "tenants": [tenant["id"]],
            "route_kinds": ["key_test", "provider"],
            "reason": "Phase 4 workflow suite: the model stub the quick agent answers through",
        }
        status, body = self._api("PUT", "/v1/operator/egress-allowlist",
                                 {"entries": [*current.get("entries", []), entry]})
        self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")
        status, provider = self._api("POST", "/v1/providers", {
            "kind": "openai_compatible", "name": "Stub", "base_url": f"{llm}/v1", "key": STUB_KEY})
        self.assertIn(status, (200, 201), f"POST /v1/providers: {status} {self._code(provider)}")
        status, body = self._api("POST", f"/v1/providers/{provider['id']}/test")
        self.assertEqual(status, 200, f"POST /v1/providers/<id>/test: {status} {self._code(body)}")
        return provider["id"]

    def _mattermost(self) -> None:
        url, ca = _env("OAF_P4_MM_URL").rstrip("/"), _env("OAF_P4_MM_CA")
        self.assertTrue(MM_TOKEN, "OAF_P4_MM_TOKEN is not set")
        self._secrets.append(MM_TOKEN)
        host, port = re.fullmatch(r"https://([0-9.]+):([0-9]+)", url).groups()  # type: ignore[union-attr]
        status, tenant = self._api("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
        status, current = self._api("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(current)}")
        entry = {"target": host, "port": int(port), "tenants": [tenant["id"]],
                 "route_kinds": ["key_test", "chat_delivery"],
                 "reason": "Phase 4 workflow suite: the Mattermost stub M13 posts to"}
        status, body = self._api("PUT", "/v1/operator/egress-allowlist",
                                 {"entries": [*current.get("entries", []), entry]})
        self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")
        status, body = self._api("PUT", "/v1/settings/notifications/mattermost",
                                 {"server_url": url, "bot_token": MM_TOKEN})
        self.assertEqual(status, 200, f"configureMattermostAdapter: {status} {self._code(body)}")
        self.assertIs((body or {}).get("configured"), True, "the Mattermost adapter is not configured")
        before = len(mm_posts(url, ca))
        status, channel = self._api("POST", "/v1/me/notification-channels",
                                    {"kind": "mattermost", "address": MM_USERNAME})
        self.assertIn(status, (200, 201), f"addMyNotificationChannel: {status} {self._code(channel)}")
        code = None
        for _ in range(30):
            posts = [p for p in mm_posts(url, ca)[before:] if p.get("username") == MM_USERNAME]
            found = [m for p in posts for m in re.findall(r"\b(\d{6})\b", p.get("message", ""))]
            if found:
                code = found[-1]
                break
            time.sleep(1)
        self.assertIsNotNone(code, "M13 posted no six-digit code to the stub for the new channel")
        status, verified = self._api("POST", f"/v1/me/notification-channels/{channel['id']}/verify",
                                     {"code": code})
        self.assertEqual(status, 200, f"verifyMyNotificationChannel: {status} {self._code(verified)}")
        status, page = self._api("GET", "/v1/me/notification-channels")
        self.assertEqual(status, 200, f"listMyNotificationChannels: {status} {self._code(page)}")
        mine = [c for c in page.get("items", []) if c.get("id") == channel["id"]]
        self.assertTrue(mine and mine[0].get("verified_at"), "the channel does not read back as verified")
        print("phase 4 setup: Mattermost adapter configured, the admin's channel verified", flush=True)

    def _inbound_email(self) -> str:
        """The operator's mail domain (oaf-triggers#38, forwarded by oaf-api#545): until it is set
        the listener refuses every recipient, and an email trigger shows no address."""
        status, body = self._api("PUT", "/v1/operator/inbound-email", {"mail_domain": MAIL_DOMAIN})
        self.assertEqual(status, 200, f"PUT /v1/operator/inbound-email: {status} {self._code(body)}")
        self.assertEqual((body or {}).get("mail_domain"), MAIL_DOMAIN, "the mail domain did not read back")
        print(f"phase 4 setup: inbound mail domain set to {MAIL_DOMAIN}", flush=True)
        return MAIL_DOMAIN

    def _github_stub(self) -> None:
        """Phase 3's exit run only (OAF_FIRSTRUN_SUITE=phase3): the GitHub stub, port 443 on the
        host's private address, admitted for route kind `connection` -- the github_token
        connection's routes reach it through the broker (tests/fixtures/github-stub/) -- and
        `oauth`, the github_oauth connection's code exchange and refresh through the runner."""
        addr = _env("OAF_SLICE2_GITHUB_ADDR")
        status, tenant = self._api("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
        status, current = self._api("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(current)}")
        entry = {"target": addr, "port": 443, "tenants": [tenant["id"]], "route_kinds": ["connection", "key_test"],
                 "reason": "Phase 3 exit run: the GitHub stub (api.github.com and github.com in the broker)"}
        # The OAuth code exchange carries no tenant (M10 `oauth_exchange`), and only an `all`
        # entry admits a request with no tenant; the stub is a test device, so all tenants.
        oauth = {"target": addr, "port": 443, "tenants": "all", "route_kinds": ["oauth"],
                 "reason": "Phase 3 exit run: the GitHub stub's OAuth token endpoint (github.com in the runner)"}
        status, body = self._api("PUT", "/v1/operator/egress-allowlist",
                                 {"entries": [*current.get("entries", []), entry, oauth]})
        self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")
        print("phase 3 setup: the GitHub stub admitted for route kind connection", flush=True)

    def test_phase4_install_handed_off(self) -> None:
        handoff_dir = _env("OAF_P4_HANDOFF_DIR")
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(accept_downloads=True, locale="en-US")
                page = context.new_page()
                page.set_default_timeout(STEP_TIMEOUT_MS)
                expect.set_options(timeout=STEP_TIMEOUT_MS)
                page.on("request", self._watch_bearer)
                self._drive(page)  # setup through step 6, to Home, signed in
                self._capture_refresh(context)
            finally:
                browser.close()

        provider_id = self._stub_provider()
        self._mattermost()
        if os.environ.get("OAF_FIRSTRUN_SUITE") == "phase3":
            self._github_stub()
        mail_domain = self._inbound_email() if os.environ.get("OAF_FIRSTRUN_SUITE") == "phase4" else ""
        # The admin's own user id, the approval's recipient: `getMe` answers a session only.
        status, me = self._api("GET", "/v1/me")
        self.assertEqual(status, 200, f"GET /v1/me: {status} {self._code(me)}")
        user_id = me.get("user_id") if isinstance(me, dict) else None
        self.assertTrue(isinstance(user_id, str) and user_id.startswith("usr_"), "GET /v1/me names no user")
        expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        status, created = self._api("POST", "/v1/api-keys",
                                    {"name": "phase 4 workflow suite", "role": "admin", "expires_at": expires})
        # A 201 body holds the key, so only an error body's code is ever quoted.
        self.assertEqual(status, 201, f"POST /v1/api-keys: {status} "
                                      f"{self._code(created) if status >= 400 else ''}")
        value = created.get("value") if isinstance(created, dict) else None
        self.assertTrue(isinstance(value, str) and value, "the created API key shows no value")
        self._secrets.append(value)
        fd = os.open(os.path.join(handoff_dir, "handoff.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            handoff = {"api_key": value, "provider_id": provider_id, "user_id": user_id,
                       "mm_username": MM_USERNAME, "mail_domain": mail_domain}
            # Phase 3 only: the admin's session too, for what admits a person and not a key (an
            # agent's edit lock, the assistant).
            #
            # The refresh token goes with it (OpenAgenticFramework#413). This used to read "It
            # expires in 15 minutes; the suite is shorter", and that was simply untrue: the suite
            # takes over twenty minutes, so every check past the cut-off failed
            # `401 auth.unauthenticated` and which ones failed depended only on how slow the run
            # was. An access token lives `access_token_minutes`, 1 to 15, default 15 (ADR 0009
            # amendment 6), so there is no run length that is safely under it either.
            #
            # It is a second secret in this file. The file is already 0600, already holds this
            # bearer and the API key, and the suite deletes it the moment it reads it, so the
            # handling is the same -- but it is one more thing to never print, and it is in
            # `_secrets` so the redactor covers it.
            if os.environ.get("OAF_FIRSTRUN_SUITE") == "phase3":
                handoff["session"] = self.bearer
                handoff["refresh_token"] = self.refresh_token
            json.dump(handoff, out)
        print("phase 4 setup: install ready, model stub provider tested, API key handed to the suite", flush=True)
