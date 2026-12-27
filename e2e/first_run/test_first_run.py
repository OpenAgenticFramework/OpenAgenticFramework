# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Phase 1 exit check line 1: a clean install reaches Home through the setup screens with no hand
edits (glue#69, phase 1 plan Tasks 31 and 46).

Run by `scripts/first_run.sh` inside the pinned Playwright image, after that script has brought a
fresh `docker compose up` of the generated `compose.yaml` to health and read the setup link from
`first-boot`'s log. It pipes the link to this process's **stdin**; the link is a bearer value and is
never put in a file, an environment variable or a log.

A real browser then does what the person following the printed link does, against the real API:

  step 2  create the first admin, then enrol two-factor (the code computed from the secret the
          screen shows, RFC 6238, as an authenticator app would);
  step 3  download the sealed master-key backup and upload that same file back with its passphrase;
  step 4  connect an Ollama-kind provider: the job's provider stub, at an address the operator
          admits through `updateEgressAllowlist` (M10) with their own session, for this workspace
          and route kind `key_test` only;
  step 5  skip sign-in options (the only skippable step);
  step 6  run the isolation check (oaf-api#384, oaf-ui#70): the runner starts a test box and
          proves it reaches neither the database, this host nor another box. Setup cannot finish
          until it passes, so the stack's runner must pass it: Docker access through the socket's
          group, and the check image `pull-runner-check` put in the engine;
  finish  and land on Home, signed in, in the workspace just named;
  keep    only for an install kept for a person (`OAF_FIRSTRUN_KEEP=1`): remove the stub provider and
          its allowlist entry, and see Home ask for a provider.

Nothing is edited by hand and nothing is skipped: every environment value below is set by the
script, and a missing one fails the test rather than skipping it.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from totp import from_uri  # noqa: E402

from playwright.sync_api import Page, expect, sync_playwright  # noqa: E402

STEP_TIMEOUT_MS = 30_000
# Step 4 includes a live fetch through the runner's egress proxy.
PROVIDER_TIMEOUT_MS = 60_000
# Step 6 starts two containers and probes each guarantee with a bounded connect; the service waits
# up to two minutes for it (oaf-ui's RunnerStep), so the screen gets that and some room.
RUNNER_CHECK_TIMEOUT_MS = 180_000

ADMIN = {
    "name": "First Run",
    "email": "first-run@example.test",
    "password": "a long enough first password for CI",
    "workspace": "First Run Workspace",
}
STUB_PROVIDER = "First-run provider stub"
PASSPHRASE = "a long backup passphrase for the first run"


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise AssertionError(f"{name} is not set; run this through scripts/first_run.sh")
    return value


class FirstRun(unittest.TestCase):
    # Requests the browser gave up on during setup: path and reason. A blank page says nothing itself.
    # A default here because repo_slice's later tests skip setUp.
    _failed_requests: list[str] | tuple[str, ...] = ()

    def setUp(self) -> None:
        self.ui = _env("OAF_FIRSTRUN_UI_URL").rstrip("/")
        self.api = _env("OAF_FIRSTRUN_API_URL").rstrip("/")
        self.stub = _env("OAF_FIRSTRUN_STUB_URL").rstrip("/")
        stub = urlparse(self.stub)
        self.stub_host, self.stub_port = stub.hostname, stub.port
        if not self.stub_host or not self.stub_port:
            raise AssertionError("OAF_FIRSTRUN_STUB_URL must be http://<address>:<port>")
        self.link = sys.stdin.readline().strip()
        if not self.link:
            raise AssertionError("no setup link on stdin; scripts/first_run.sh pipes it from first-boot's log")
        # The access token the page itself uses, read from its own requests to the API, so the
        # operator calls below are made with the operator's session and nothing else.
        self.bearer: str | None = None
        self.where = "before the browser started"
        # Values that must never reach a failure message: the link's fragment (the setup token) and,
        # once shown, the two-factor secret.
        self._secrets: list[str] = [urlparse(self.link).fragment or self.link]
        self._failed_requests = []

    # ---------------------------------------------------------------- helpers

    def _watch_bearer(self, request) -> None:
        if not request.url.startswith(self.api):
            return
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            self.bearer = auth[len("Bearer ") :]

    def _watch_failure(self, request) -> None:
        self._failed_requests.append(f"{urlparse(request.url).path}: {request.failure}")

    @staticmethod
    def _keep_sign_in(otpauth_uri: str) -> None:
        """For a kept stack only (`OAF_FIRSTRUN_KEEP=1`): the admin's sign-in, for a person.

        Written to the directory first_run.sh mounts, as a 0600 file created exclusively. Nothing is
        written in any other run, and nothing here is ever printed.
        """
        keep = os.environ.get("OAF_FIRSTRUN_KEEP_DIR")
        if not keep:
            return
        secret = parse_qs(urlparse(otpauth_uri).query).get("secret", [""])[0]
        text = (
            f"email: {ADMIN['email']}\n"
            f"password: {ADMIN['password']}\n"
            f"two-factor secret (base32): {secret}\n"
            f"otpauth: {otpauth_uri}\n"
            "a code, now: python3 -c 'import base64,hmac,struct,time,sys;"
            "k=base64.b32decode(sys.argv[1].upper()+\"=\"*(-len(sys.argv[1])%8));"
            "h=hmac.digest(k,struct.pack(\">Q\",int(time.time())//30),\"sha1\");"
            "o=h[-1]&15;print(\"%06d\"%((struct.unpack(\">I\",h[o:o+4])[0]&0x7fffffff)%10**6))' "
            f"{secret}\n"
        )
        fd = os.open(os.path.join(keep, "admin.txt"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            out.write(text)

    def _api(self, method: str, path: str, body: object | None = None) -> tuple[int, object]:
        """One call to the API as the operator's session. Returns status and parsed body."""
        if self.bearer is None:
            raise AssertionError("the page has made no authenticated API call to borrow a session from")
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.bearer}")
        req.add_header("Origin", self.ui)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            raise AssertionError(f"{method} {path}: could not reach the API: {exc}") from None
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, raw[:200].decode("utf-8", "replace")

    @staticmethod
    def _code(body: object) -> str:
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            return str(body["error"].get("code"))
        return repr(body)[:200]

    @contextlib.contextmanager
    def step(self, page: Page, name: str):
        """Names the step a failure happened in, with what the page showed. Prints no secret: only
        the path (never the fragment), the wizard's current step and any alert text."""
        self.where = name
        try:
            yield
        except Exception as exc:
            shown = {"path": urlparse(page.url).path}
            with contextlib.suppress(Exception):
                shown["setup-step"] = page.get_by_test_id("setup-step").inner_text(timeout=1000)
            with contextlib.suppress(Exception):
                alerts = page.get_by_role("alert").all_inner_texts()
                if alerts:
                    shown["alerts"] = alerts
            with contextlib.suppress(Exception):
                headings = page.get_by_role("heading").all_inner_texts()
                shown["headings"] = headings[:5]
            if self._failed_requests:
                shown["failed requests"] = self._failed_requests[-5:]
            report = f"first run stopped at: {name}\n  page: {shown}\n  cause: {exc}"
            for secret in self._secrets:
                if secret:
                    report = report.replace(secret, "<redacted>")
            raise AssertionError(report) from None

    # ---------------------------------------------------------------- the test

    def test_clean_install_reaches_home_through_setup_with_no_hand_edits(self) -> None:
        printed = urlparse(self.link)
        self.assertEqual(printed.path, "/setup", "the printed link is not a /setup link")
        self.assertTrue(printed.fragment, "the printed link carries no fragment")
        # The link is opened exactly as printed, so its origin must already be the UI's: first-boot
        # is given OAF_UI_ORIGIN, which the job sets with its free port. A link naming any other
        # address is one a person could not open, and that is a failure, not something to repair.
        self.assertEqual(f"{printed.scheme}://{printed.netloc}", self.ui,
                         "the printed link does not name this install's UI")

        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(accept_downloads=True, locale="en-US")
                page = context.new_page()
                page.set_default_timeout(STEP_TIMEOUT_MS)
                # `expect` has its own default (5 s), separate from the page's.
                expect.set_options(timeout=STEP_TIMEOUT_MS)
                page.on("request", self._watch_bearer)
                self._drive(page)
                if os.environ.get("OAF_FIRSTRUN_KEEP_DIR"):
                    self._hand_over(page)
            finally:
                browser.close()

        # The server agrees: setup is closed, so the link is spent and nothing is left half done.
        status, body = self._api("GET", "/v1/setup")
        self.assertEqual(status, 200, f"GET /v1/setup: {status} {self._code(body)}")
        self.assertIs(body.get("open"), False, f"setup is still open after finish: {body}")

    def _hand_over(self, page: Page) -> None:
        """Remove what this check created and the person did not ask for: the stub provider and the
        allowlist entry that admits it (OpenAgenticFramework#28). Home must then offer the form for a
        first provider. The admin and the workspace stay: they are the sign-in handed over."""
        with self.step(page, "kept install: remove the check's stub provider"):
            status, body = self._api("GET", "/v1/providers?limit=100")
            self.assertEqual(status, 200, f"GET /v1/providers: {status} {self._code(body)}")
            for provider in body["items"]:
                if provider["name"] == STUB_PROVIDER:
                    status, gone = self._api("DELETE", f"/v1/providers/{provider['id']}")
                    self.assertEqual(status, 204, f"DELETE the stub provider: {status} {self._code(gone)}")
            status, body = self._api("GET", "/v1/providers?limit=100")
            self.assertEqual(status, 200, f"GET /v1/providers: {status} {self._code(body)}")
            self.assertEqual([p["name"] for p in body["items"]], [], "the kept install still has a provider")

        with self.step(page, "kept install: remove the stub's egress allowlist entry"):
            path = "/v1/operator/egress-allowlist"
            status, body = self._api("GET", path)
            self.assertEqual(status, 200, f"GET {path}: {status} {self._code(body)}")
            others = [e for e in body["entries"]
                      if (e.get("target"), e.get("port")) != (self.stub_host, self.stub_port)]
            status, body = self._api("PUT", path, {"entries": others})
            self.assertEqual(status, 200, f"PUT {path}: {status} {self._code(body)}")

        with self.step(page, "kept install: Home asks for a provider"):
            page.reload()
            expect(page.get_by_role("heading", name="Add a provider")).to_be_visible()

    def _drive(self, page: Page) -> None:
        page.on("requestfailed", self._watch_failure)
        with self.step(page, "open the printed setup link"):
            page.goto(self.link)
            expect(page.get_by_test_id("setup-step")).to_be_visible()
            # Step 1 is the server's own: first-boot recorded it before printing the link.
            expect(page.get_by_role("listitem").filter(has_text="Services are running")).to_contain_text("done")
            expect(page.get_by_role("heading", name="Create the first account")).to_be_visible()

        with self.step(page, "step 2: create the first admin"):
            page.get_by_label("Your name").fill(ADMIN["name"])
            page.get_by_label("Your email").fill(ADMIN["email"])
            # Exact: "Confirm password" also matches a plain "Password" (oaf-ui asks for it twice).
            page.get_by_label("Password", exact=True).fill(ADMIN["password"])
            page.get_by_label("Confirm password", exact=True).fill(ADMIN["password"])
            page.get_by_label("Workspace name").fill(ADMIN["workspace"])
            page.get_by_role("button", name="Create account and continue").click()
            expect(page.get_by_role("heading", name="Add two-factor verification")).to_be_visible()

        with self.step(page, "step 2: enrol two-factor"):
            uri = page.get_by_role("link", name="Open in an authenticator app").get_attribute("href")
            self.assertTrue(uri, "the two-factor screen offers no otpauth link")
            generator = from_uri(uri)
            secret = parse_qs(urlparse(uri).query).get("secret", [""])[0]
            self._secrets.append(secret)
            # The secret shown as text is the same one the link carries. Checked without naming it,
            # so a failure here cannot print it.
            self.assertTrue(secret and secret in page.inner_text("body"),
                            "the setup key shown on screen is not the one in the otpauth link")
            self._keep_sign_in(uri)
            page.get_by_label("Code from the app").fill(generator.fresh())
            page.get_by_role("button", name="Confirm and continue").click()
            expect(page.get_by_role("heading", name="Back up the master key")).to_be_visible()

        with self.step(page, "step 3: download and re-upload the sealed master-key backup"):
            expect(page.get_by_role("note")).to_contain_text("every stored secret is gone for good")
            page.get_by_label("Backup passphrase").fill(PASSPHRASE)
            with page.expect_download() as downloading:
                page.get_by_role("button", name="Download the backup").click()
            saved = downloading.value.path()
            self.assertTrue(saved and Path(saved).stat().st_size > 0, "the sealed backup downloaded empty")
            # The screen names the file the browser is saving (oaf-ui setup.master_key.downloaded).
            expect(page.get_by_text("is saving the backup as mk-")).to_be_visible()
            page.get_by_label("Upload the backup you saved").set_input_files(saved)
            expect(page.get_by_role("listitem").filter(has_text="Master key and backup")).to_contain_text("done")
            expect(page.get_by_role("heading", name="Connect your AI")).to_be_visible()

        with self.step(page, "step 4: admit the provider stub through the operator egress allowlist"):
            status, tenant = self._api("GET", "/v1/tenant")
            self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
            entry = {
                "target": self.stub_host,
                "port": self.stub_port,
                "tenants": [tenant["id"]],
                "route_kinds": ["key_test"],
                "reason": "First-run CI job: the provider stub for setup step 4",
            }
            status, body = self._api("PUT", "/v1/operator/egress-allowlist", {"entries": [entry]})
            self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")
            status, body = self._api("GET", "/v1/operator/egress-allowlist")
            self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(body)}")
            self.assertEqual(body.get("entries"), [entry], "the allowlist does not read back as written")

        with self.step(page, "step 4: connect the provider and pass its live test"):
            page.get_by_label("Name").fill(STUB_PROVIDER)
            page.get_by_label("Address").fill(self.stub)
            expect(page.get_by_text("This provider needs no key.")).to_be_visible()
            page.get_by_role("button", name="Connect and test").click()
            expect(page.get_by_role("heading", name="Sign-in options")).to_be_visible(timeout=PROVIDER_TIMEOUT_MS)

        with self.step(page, "step 5: skip sign-in options"):
            page.get_by_role("button", name="Skip for now").click()
            expect(page.get_by_role("heading", name="Check that runs are isolated")).to_be_visible()

        with self.step(page, "step 6: run the isolation check and see it pass"):
            # Started by a person, never on arrival (oaf-ui RunnerStep): nothing has run yet.
            page.get_by_role("button", name="Run the check", exact=True).click()
            expect(page.get_by_text("The isolation check passed")).to_be_visible(
                timeout=RUNNER_CHECK_TIMEOUT_MS)
            expect(page.get_by_role("listitem").filter(has_text="Isolation check")).to_contain_text("done")
            expect(page.get_by_test_id("setup-step")).to_have_text("Finish and go to Home")

        with self.step(page, "finish and land on Home"):
            page.get_by_role("button", name="Finish and go to Home").click()
            expect(page.get_by_role("navigation", name="Main")).to_be_visible()
            expect(page.get_by_role("heading", name="Home")).to_be_visible()
            self.assertEqual(urlparse(page.url).path, "/")
            self.assertEqual(urlparse(page.url).fragment, "", "the spent link is still in the address bar")
            expect(page.get_by_label("Workspace")).to_contain_text(ADMIN["workspace"])
        # Setup only: a later path in a suite built on this drive may carry a value to keep secret.
        page.remove_listener("requestfailed", self._watch_failure)


if __name__ == "__main__":
    unittest.main()
