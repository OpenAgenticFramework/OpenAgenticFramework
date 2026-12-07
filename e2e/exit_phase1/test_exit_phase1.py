# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Phase 1 exit run, the lines a running install shows (glue#36; plan Task 33 checks 1-4).

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=exit_phase1` (which `tests/exit/phase1.sh`
sets), inside the pinned Playwright image, against a fresh `docker compose up` of the generated
compose.yaml plus the first-run provider stub and the model stub (tests/fixtures/llm-stub/). Like the
first-run test it reads the setup link from stdin and never writes it anywhere.

Setup is not a precondition this test may assume, so `ExitPhase1` IS a `FirstRun`: it drives the
setup screens to Home (line 1), and then, as that operator, over the public API:

  line 4  `exit_provider_key_added_tested_never_readable`: `POST /v1/providers` with a key returns
          `test.ok` (the model stub refuses any other key, and a provider given a wrong one is shown
          to test not ok), then every `GET` of the OpenAPI document, and the audit export, are read
          and scanned for the key: zero hits;
  line 3  `exit_publisher_creates_buyer_by_api`: the operator points the install's email delivery
          at the mail catcher (`configureEmailDelivery`, as an operator would at their own server),
          a person signs up as P and confirms the mailed link, the operator marks P's workspace a
          publisher, P's own API key calls `POST /v1/buyer-tenants`, the response carries the
          buyer's id and its admin key, and that key reads `GET /v1/tenant` as the buyer. P is not
          the operator's own workspace (an operator operation on its own workspace is refused, by
          design);
  line 2  the two tenants P and B, each holding a provider key of its own: every `GET` read as
          each, scanned for the other's ids and keys and the operator's provider key (zero hits),
          and each one's direct read of the other's provider refused;
  line 5  `exit_buyer_restored_mails_the_publisher`: the buyer's key invites a person, who signs up
          with the mailed invitation and confirms the mailed link; `e2e/exit_phase1/db_fixture.py`
          makes that membership the buyer's owner (no operation of the pinned api gives a buyer an
          owner: see that file); P deletes the buyer, the owner restores it through a restore
          session, and the `buyer_restored` mail reaches P's address at the catcher, once. That
          mail exists only if the event worker queued it and the API sent it.

Each line prints `EXIT-LINE PASS <n> <what>` or `EXIT-LINE FAIL <n> <why>` on stdout; a line that
could not run because an earlier one it needs failed prints `EXIT-LINE NOT RUN <n> <why>`.
`scripts/exit_checks.py markers` reads them, and a line that printed nothing is NOT RUN there.

Every scan carries a positive control on the same reads: the reader must find something it is
known to be there (the caller's own provider id). A scanner that read nothing would
otherwise report zero hits, which is what a pass looks like.

No secret value is ever printed: a failure names the operation and the kind of value found, never
the value.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import mail
import test_first_run
from scan import Scan, run_scan
from playwright.sync_api import expect, sync_playwright
from test_first_run import STEP_TIMEOUT_MS, _env

# The model stub's key: the run's own random value when phase1.sh set one, so a hit can only come
# from this run. tests/fixtures/llm-stub/compose.yaml reads the same variable.
STUB_KEY = os.environ.get("OAF_SLICE_STUB_KEY", "sk-PLANTED-slice")
READ_TIMEOUT_S = 10
# The scan must read at least this many GET operations, or it read too little to mean anything.
# Which operations it read, and why any was not, is scan.py's: an operation not read fails the line.
MIN_GETS_READ = 20
PUBLISHER = {"email": "publisher@example.test", "password": "a long enough publisher password",
             "name": "Exit Run Publisher"}
BUYER_OWNER = {"email": "buyer-owner@example.test", "password": "a long enough buyer owner password",
               "name": "Exit Run Buyer Owner"}
BUYER_NAME = "Exit Run Buyer"
# M13's buyer_restored template (oaf-api, templates/en/buyer_restored.txt), as the catcher shows it.
# Since oaf-api v0.7.1 (oaf-api#363) it is written to the publisher, under this subject; every
# count below matches on it, so a subject the pinned api does not send makes them all read zero.
RESTORED_SUBJECT = "One of your buyers has restored its workspace"
# The worker polls its emitters and the API's delivery pass runs about every 15 s.
RESTORED_DEADLINE_S = 180.0
# After the mail arrives, how long the run keeps looking for a second copy ("once"); and, after the
# deletion, how long it waits for a mail the deletion must NOT cause before restoring. Measured:
# the restore's mail arrived 12 s after the restore, so a deletion's would show inside this window.
ONCE_WINDOW_S = 30.0
FIXTURE_DEADLINE_S = 60.0


def _marker(outcome: str, line: int, detail: str) -> None:
    # On a line of its own: unittest's verbose "test_... ... " has no newline yet when this prints,
    # and scripts/exit_checks.py reads a marker only at the start of a line.
    print(f"\nEXIT-LINE {outcome} {line} {detail}".rstrip(), flush=True)


class Caller:
    """One credential against the API: a session bearer or an API key, both sent as Bearer."""

    def __init__(self, api: str, origin: str, bearer_fn, label: str) -> None:
        self.api, self.origin, self.bearer_fn, self.label = api, origin, bearer_fn, label

    def call(self, method: str, path: str, body: object | None = None) -> tuple[int, str, dict]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method)
        bearer = self.bearer_fn()
        if bearer is not None:
            req.add_header("Authorization", f"Bearer {bearer}")
        req.add_header("Origin", self.origin)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=READ_TIMEOUT_S) as resp:
                raw, status, headers = resp.read(), resp.status, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            raw, status, headers = exc.read(), exc.code, dict(exc.headers or {})
        except OSError as exc:
            # A stream that never ends, or a read that timed out: no body to scan. scan.py reports
            # it as unread, which fails the line; it is never clean.
            return -1, f"<unread: {type(exc).__name__}>", {}
        return status, raw.decode("utf-8", "replace"), headers

    def json(self, method: str, path: str, body: object | None = None) -> tuple[int, object]:
        status, text, _ = self.call(method, path, body)
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, text[:200]


def _code(body: object) -> str:
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return str(body["error"].get("code"))
    return repr(body)[:120]


class ExitPhase1(test_first_run.FirstRun):
    # The first-run test's own method is not this suite's (see test_agent_slice.py for why).
    test_clean_install_reaches_home_through_setup_with_no_hand_edits = None

    def setUp(self) -> None:
        super().setUp()
        self.llm = _env("OAF_SLICE_LLM_URL").rstrip("/")
        llm = urlparse(self.llm)
        self.llm_host, self.llm_port = llm.hostname, llm.port
        if not self.llm_host or not self.llm_port:
            raise AssertionError("OAF_SLICE_LLM_URL must be http://<address>:<port>")
        self.results: dict[int, tuple[str, str]] = {}
        self.document: dict | None = None
        self._planted: list[str] = []

    # ------------------------------------------------------------------ the record

    def _record(self, line: int, outcome: str, detail: str) -> None:
        for secret in [*self._secrets, STUB_KEY, *self._planted]:
            if secret:
                detail = detail.replace(secret, "<redacted>")
        self.results[line] = (outcome, detail)
        _marker(outcome, line, detail)

    def _plant_from(self, body: object, fields: tuple[str, ...]) -> None:
        """Every credential a response carries joins the redaction list at once."""
        if isinstance(body, dict):
            for f in fields:
                v = body.get(f)
                if isinstance(v, str) and v:
                    self._planted.append(v)

    def _line(self, line: int, name: str, fn) -> bool:
        try:
            detail = fn()
        except AssertionError as exc:
            self._record(line, "FAIL", f"{name}: {exc}")
            return False
        except Exception as exc:  # a crash is a failure of the line, named, never a pass
            self._record(line, "FAIL", f"{name}: {type(exc).__name__}: {exc}")
            return False
        self._record(line, "PASS", f"{name}: {detail}")
        return True

    # ------------------------------------------------------------------ the test

    def test_phase1_exit_lines(self) -> None:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(accept_downloads=True, locale="en-US")
                page = context.new_page()
                page.set_default_timeout(STEP_TIMEOUT_MS)
                expect.set_options(timeout=STEP_TIMEOUT_MS)
                page.on("request", self._watch_bearer)
                if not self._line(1, "exit_clean_install_reaches_home", lambda: self._line1(page)):
                    for n in (4, 3, 2, 5):
                        self._record(n, "NOT RUN", "line 1 failed: there is no signed-in operator to run it as")
                else:
                    self.session = Caller(self.api, self.ui, lambda: self.bearer, "operator session")
                    self.anonymous = Caller(self.api, self.ui, lambda: None, "no credential")
                    ok4 = self._line(4, "exit_provider_key_added_tested_never_readable", self._line4)
                    ok3 = self._line(3, "exit_publisher_creates_buyer_by_api", self._line3)
                    if ok3 and ok4:
                        self._line(2, "exit_neither_tenant_reads_the_other", self._line2)
                    else:
                        self._record(2, "NOT RUN", "needs line 3's two tenants and line 4's provider")
                    # Last: it deletes and restores the buyer, which revokes the buyer's keys.
                    if ok3:
                        self._line(5, "exit_buyer_restored_mails_the_publisher", self._line5)
                    else:
                        self._record(5, "NOT RUN", "needs line 3's publisher and buyer")
            finally:
                browser.close()
        bad = {n: r for n, r in self.results.items() if r[0] != "PASS"}
        self.assertFalse(bad, f"exit lines not passing: {sorted(bad)}")

    # ------------------------------------------------------------------ line 1

    def _line1(self, page) -> str:
        printed = urlparse(self.link)
        self.assertEqual(printed.path, "/setup", "the printed link is not a /setup link")
        self.assertEqual(f"{printed.scheme}://{printed.netloc}", self.ui, "the printed link does not name this install's UI")
        self._drive(page)
        status, body = self._api("GET", "/v1/setup")
        self.assertEqual(status, 200, f"GET /v1/setup: {status} {self._code(body)}")
        self.assertIs(body.get("open"), False, "setup is still open after finish")
        return "setup screens to Home, setup closed, no hand edits"

    # ------------------------------------------------------------------ line 4

    def _admit_llm_stub(self, tenants: list[str] | None = None, whose: str = "the operator") -> None:
        s = self.session
        status, current = s.json("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {_code(current)}")
        # Only the fields an entry is written with: what a read adds (ids, times) is not echoed back.
        fields = ("target", "port", "tenants", "route_kinds", "reason")
        entries = [{k: e[k] for k in fields if k in e} for e in current.get("entries", [])]
        wanted = tenants or [self.op_id]
        # One entry per target: an entry for the stub already there gains the tenants, rather than
        # a second entry for the same address and port.
        same = [e for e in entries if e.get("target") == self.llm_host and e.get("port") == self.llm_port
                and e.get("route_kinds") == ["key_test"]]
        if same:
            same[0]["tenants"] = [*same[0].get("tenants", []), *[t for t in wanted if t not in same[0].get("tenants", [])]]
        else:
            entries.append({"target": self.llm_host, "port": self.llm_port, "tenants": wanted, "route_kinds": ["key_test"],
                            "reason": f"Phase 1 exit run: the model stub for {whose}'s provider key test"})
        status, body = s.json("PUT", "/v1/operator/egress-allowlist", {"entries": entries})
        self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {_code(body)}")

    def _document(self) -> dict:
        if self.document is None:
            status, doc = self.session.json("GET", "/v1/openapi.json")
            self.assertEqual(status, 200, f"GET /v1/openapi.json: {status}")
            self.assertIsInstance(doc, dict)
            self.document = doc
        return self.document

    def _scan(self, caller: Caller, values: dict[str, str], empty: dict[str, tuple[str, int]] | None = None) -> Scan:
        return run_scan(self._document(), lambda path: caller.call("GET", path), values, empty)

    def _non_data_params(self, caller: Caller, values: dict[str, str], empty: dict[str, tuple[str, int]]) -> None:
        """Two path parameters no collection lists, filled from what the run observed:

        - `target_kind`/`target_id` (getResourceAccess): the shareable resources of phase 1 are agents
          and connections (oaf-api M06 and M05 register them). The first one the tenant holds is
          read; when listAgents and listConnections are both empty, the tenant holds none.
        - `provider` (handleProviderCallback, a sign-in redirect, never a data read): setup step 5
          skipped sign-in options, so no sign-in provider exists; the callback answers 502
          `auth.provider_error` for one that is not configured.
        """
        held = []
        for kind, path in (("agent", "/v1/agents"), ("connection", "/v1/connections")):
            status, page = caller.json("GET", path)
            items = page.get("items") if status == 200 and isinstance(page, dict) else None
            if status == 403 and _code(page).startswith("auth."):
                items = []  # this credential may not list them, so it holds none it can share
            self.assertIsInstance(items, list, f"GET {path}: {status} {_code(page)}")
            held += [(kind, i["id"]) for i in items if isinstance(i, dict) and i.get("id")]
        if held:
            values["target_kind"], values["target_id"] = held[0]
        else:
            values["target_kind"] = "agent"
            empty["target_id"] = ("the tenant holds no agent or connection, the shareable resources of phase 1", 404)
        empty["provider"] = ("setup step 5 skipped sign-in options, so no sign-in provider is configured", 502)
        # `record_id` (getMaintenanceRecord) comes only from listMaintenanceRecords, an operator
        # route. A caller it refuses has no record to name: declared so, after seeing the refusal,
        # and the GET is then probed with an absent id and must be refused the same way.
        status, page = caller.json("GET", "/v1/operator/maintenance")
        if status == 403 and _code(page).startswith("auth."):
            empty["record_id"] = (f"listMaintenanceRecords refuses {caller.label} ({_code(page)}), an operator route", 403)

    def _export(self, caller: Caller, values: dict[str, str], empty: dict[str, tuple[str, int]]) -> None:
        """An export of the caller's tenant, so getTenantExport reads a real one; or, when the API
        refuses to start one, the refusal recorded as why this tenant holds none (createTenantExport
        is the only way an export comes to exist)."""
        status, export = caller.json("POST", "/v1/tenant/exports", {})
        if 200 <= status < 300:
            # A created export with no id is a broken response, never "the tenant holds none".
            self.assertTrue(isinstance(export, dict) and export.get("id"),
                            f"createTenantExport answered {status} with no export id")
            values["export_id"] = export["id"]
        else:
            empty["export_id"] = (f"createTenantExport answered {status} {_code(export)}, so the tenant holds no export", status)

    def _covered(self, scan: Scan, who: str, may_be_refused: bool = False) -> None:
        """Every GET read, or the line fails naming the ones that were not. Only another tenant's
        scan may meet refusals; the operator's session is admitted everywhere or the line fails."""
        problems = scan.problems()
        if not may_be_refused:
            problems += [f"{op}: refused" for op in scan.refused]
        self.assertFalse(problems, f"{who}'s scan did not read every GET: " + "; ".join(problems))
        self.assertGreaterEqual(len(scan.read), MIN_GETS_READ, f"{who}'s scan read only {len(scan.read)} GET operations")

    def _line4(self) -> str:
        s = self.session
        status, tenant = s.json("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant: {status} {_code(tenant)}")
        self.op_id = tenant["id"]
        self._admit_llm_stub()

        # The control first: the stub refuses any key but its own, so a wrong key tests not ok. A
        # test that came back ok here would make the ok below prove nothing about the key.
        wrong = "sk-PLANTED-wrong-" + secrets.token_hex(8)
        self._planted.append(wrong)
        status, bad = s.json("POST", "/v1/providers", {"kind": "openai_compatible", "name": "Exit run wrong key",
                                                       "base_url": f"{self.llm}/v1", "key": wrong})
        self.assertEqual(status, 201, f"createProvider (wrong key): {status} {_code(bad)}")
        self.assertIs((bad.get("test") or {}).get("ok"), False, "a provider with a wrong key tested ok")
        status, _ = s.json("DELETE", f"/v1/providers/{bad['id']}")
        self.assertEqual(status, 204, f"deleteProvider (wrong key): {status}")

        status, prov = s.json("POST", "/v1/providers", {"kind": "openai_compatible", "name": "Exit run provider",
                                                        "base_url": f"{self.llm}/v1", "key": STUB_KEY})
        self.assertEqual(status, 201, f"createProvider: {status} {_code(prov)}")
        self.assertIs((prov.get("test") or {}).get("ok"), True,
                      f"createProvider's test is not ok: {(prov.get('test') or {}).get('error_code')}")
        self.assertIs(prov.get("has_key"), True)
        self.op_provider = prov["id"]
        self.assertNotIn(STUB_KEY, json.dumps(prov), "createProvider's own response carries the key")
        status, tested = s.json("POST", f"/v1/providers/{self.op_provider}/test")
        self.assertEqual((status, (tested or {}).get("ok")), (200, True), f"testProvider: {status} {_code(tested)}")

        self.op_values = {"provider_id": self.op_provider, "workspace_id": self.op_id, "tenant_id": self.op_id}
        self.op_empty: dict[str, tuple[str, int]] = {}
        self._non_data_params(s, self.op_values, self.op_empty)
        # Real values for more operations: a team and an export of this tenant, so their GETs read
        # rows rather than probing an empty collection. Neither is needed for the line; a refusal
        # only means those operations are probed absent, which the result lists.
        s.json("POST", "/v1/teams", {"name": "Exit run team"})
        self._export(s, self.op_values, self.op_empty)
        scan = self._scan(s, self.op_values, self.op_empty)
        self._covered(scan, "the operator")
        read = len(scan.read)
        for op in ("listProviders", "getProvider", "exportAuditEntries"):
            self.assertIn(op, scan.read, f"{op} was not read")
            self.assertEqual(scan.read[op][0], 200, f"{op} answered {scan.read[op][0]}")
        # Positive control: the reader sees what is there.
        self.assertTrue(scan.hits(self.op_provider), "the scan did not find the provider's own id anywhere")
        hits = scan.hits(STUB_KEY) + scan.hits(wrong)
        self.assertEqual(hits, [], f"a provider key is readable through: {sorted(set(hits))}")
        return (f"test.ok with the key, a wrong key tested not ok; every GET read ({read}, incl. the audit export), "
                f"0 carry either key; probed with an absent id because the tenant holds none: "
                f"{', '.join(scan.probed_absent) or 'none'}" + "".join(f" ({why})" for why, _ in self.op_empty.values()))

    # ------------------------------------------------------------------ line 3

    # ------------------------------------------------------------------ people, mail and sessions

    def _auth_call(self, method: str, path: str, body: object | None = None,
                   cookie: str | None = None) -> tuple[int, object, list[str]]:
        """A call to one of M01's cookie-guarded routes: `Origin` and `X-OAF-Auth: 1`, and the
        refresh cookie when given. Returns status, parsed body and every `Set-Cookie` value."""
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method)
        req.add_header("Origin", self.ui)
        req.add_header("X-OAF-Auth", "1")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req, timeout=READ_TIMEOUT_S) as resp:
                raw, status, cookies = resp.read(), resp.status, resp.headers.get_all("Set-Cookie") or []
        except urllib.error.HTTPError as exc:
            raw, status, cookies = exc.read(), exc.code, []
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw[:200].decode("utf-8", "replace")
        return status, parsed, cookies

    def _login(self, person: dict) -> tuple[str, str]:
        """A password sign-in: the access token and the refresh cookie (`name=value`), both planted
        for redaction at once."""
        status, body, cookies = self._auth_call("POST", "/v1/auth/login/password",
                                                {"email": person["email"], "password": person["password"]})
        self._plant_from(body, ("access_token",))
        self.assertEqual(status, 200, f"loginWithPassword as {person['email']}: {status} {_code(body)}")
        self.assertIsInstance(body, dict)
        self.assertNotIn("attempt_id", body, f"loginWithPassword as {person['email']} asked for a second factor")
        self.assertTrue(body.get("access_token"), "loginWithPassword returned no access token")
        pairs = [c.split(";", 1)[0].strip() for c in cookies]
        pairs = [c for c in pairs if "=" in c and c.split("=", 1)[1]]
        self.assertEqual(len(pairs), 1, f"loginWithPassword set {len(pairs)} cookie(s), not the one refresh cookie")
        self._planted.append(pairs[0].split("=", 1)[1])
        return body["access_token"], pairs[0]

    def _mail_url(self) -> str:
        return _env("OAF_FIRSTRUN_MAIL_URL")

    def _mail_token(self, to: str, page: str, deadline_s: float = 90.0) -> str:
        """The token of a mail to `to` whose link opens `page` (`/auth/verify-email`,
        `/auth/invitation`). Planted for redaction before it is returned; never printed."""
        link = re.compile(r"(?:https?://\S*?)?" + re.escape(page) + r"#token=([A-Za-z0-9_\-]+)")
        start, seen = time.monotonic(), 0
        for _ in range(int(deadline_s / 2) + 1):
            found = mail.messages_to(self._mail_url(), to)
            seen = len(found)
            for summary in found:
                m = link.search(mail.text_of(self._mail_url(), str(summary["ID"])))
                if m:
                    self._planted.append(m.group(1))
                    return m.group(1)
            if time.monotonic() - start > deadline_s:
                break
            time.sleep(2)
        raise AssertionError(f"no mail with a {page} link reached {to} within {deadline_s:g}s ({seen} message(s) to it)")

    def _restored_messages(self, to: str) -> list[dict]:
        return [m for m in mail.messages_to(self._mail_url(), to) if m.get("Subject") == RESTORED_SUBJECT]

    def _restored_mails(self, to: str) -> int:
        return len(self._restored_messages(to))

    def _sign_up(self, person: dict, invitation_token: str | None = None) -> dict:
        """Sign-up, then the mailed verification link confirmed: the confirmation's body."""
        body: dict = {"email": person["email"], "password": person["password"], "name": person["name"],
                      "language": "en"}
        if invitation_token:
            body["invitation_token"] = invitation_token
        status, answer = self.anonymous.json("POST", "/v1/auth/sign-up", body)
        self.assertEqual(status, 202, f"signUp as {person['email']}: {status} {_code(answer)}")
        verification = (answer or {}).get("verification")
        self.assertEqual(verification, "sent", f"signUp as {person['email']} answered verification={verification!r} "
                         "with email delivery configured")
        token = self._mail_token(person["email"], "/auth/verify-email")
        status, confirmed = self.anonymous.json("POST", "/v1/auth/email-verification", {"token": token})
        self.assertEqual(status, 200, f"confirmEmailVerification for {person['email']}: {status} {_code(confirmed)}")
        self.assertIsInstance(confirmed, dict)
        return confirmed

    def _fixture(self, op: str, **fields: str) -> dict:
        """One request to `db_fixture.py` on the host, answered within a deadline or a failure."""
        xchg = Path(_env("OAF_EXIT_FIXTURE_DIR"))
        rid = secrets.token_hex(8)
        tmp = xchg / f"request-{rid}.tmp"
        tmp.write_text(json.dumps({"op": op, **fields}))
        tmp.rename(xchg / f"request-{rid}.json")
        answer = xchg / f"answer-{rid}.json"
        start = time.monotonic()
        for _ in range(int(FIXTURE_DEADLINE_S * 2) + 1):
            if answer.exists():
                result = json.loads(answer.read_text())
                answer.unlink()
                return result
            if time.monotonic() - start > FIXTURE_DEADLINE_S:
                break
            time.sleep(0.5)
        raise AssertionError(f"the database fixture did not answer {op} within {FIXTURE_DEADLINE_S:g}s")

    # ------------------------------------------------------------------ line 3

    def _configure_mail(self) -> None:
        """The install's email delivery pointed at the catcher, by the operator over the API."""
        settings = mail.smtp_settings(_env("OAF_FIRSTRUN_MAIL_SMTP"))
        self._planted.append(str(settings["credential"]["password"]))  # type: ignore[index]
        status, body = self.session.json("PUT", "/v1/operator/email-delivery", settings)
        self.assertEqual(status, 200, f"configureEmailDelivery: {status} {_code(body)}")
        self.assertIs((body or {}).get("configured"), True, "email delivery is not configured after configureEmailDelivery")

    def _second_workspace(self) -> str:
        """P: a workspace that is not the operator's, by sign-up and the mailed link. Returns its
        id; P's session is `self.p_session`."""
        s = self.session
        if not getattr(self, "op_id", None):
            status, tenant = s.json("GET", "/v1/tenant")
            self.assertEqual(status, 200, f"GET /v1/tenant as the operator: {status} {_code(tenant)}")
            self.op_id = tenant["id"]
        self._configure_mail()
        status, body = s.json("PUT", "/v1/operator/sign-up-policy", {"signup_mode": "open", "signup_email_domains": []})
        self.assertEqual(status, 200, f"updateSignUpPolicy: {status} {_code(body)}")
        confirmed = self._sign_up(PUBLISHER)
        self.assertIsInstance(confirmed.get("workspace"), dict, "confirmEmailVerification made P no workspace")
        bearer, _ = self._login(PUBLISHER)
        self.p_session = Caller(self.api, self.ui, lambda: bearer, "P session")
        status, tenant = self.p_session.json("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant as P: {status} {_code(tenant)}")
        p_id = tenant["id"]
        self.assertNotEqual(p_id, self.op_id, "P's sign-in landed in the operator's workspace")
        status, marked = s.json("PUT", f"/v1/operator/workspaces/{p_id}/publisher-status", {"is_publisher": True})
        self.assertEqual(status, 200, f"setWorkspacePublisherStatus on P: {status} {_code(marked)}")
        return p_id

    def _line3(self) -> str:
        p_id = self._second_workspace()
        p = self.p_session
        status, tenant = p.json("GET", "/v1/tenant")
        self.assertEqual(tenant.get("id"), p_id, "P's session does not read P")
        self.assertIs(tenant.get("is_publisher"), True, "P does not read as a publisher after the operator marked it")
        self.p_id = p_id

        expires = (datetime.now(timezone.utc) + timedelta(days=7)).replace(microsecond=0).isoformat()
        status, key = p.json("POST", "/v1/api-keys", {"name": "Exit run publisher key", "role": "admin",
                                                       "expires_at": expires})
        # Planted for redaction before anything formats the response, whatever its status.
        self._plant_from(key, ("value",))
        self.assertEqual(status, 201, f"createApiKey as P: {status} {_code(key)}")
        self.p_key = key["value"]
        p_api = Caller(self.api, self.ui, lambda: self.p_key, "P api key")
        status, as_p = p_api.json("GET", "/v1/tenant")
        self.assertEqual((status, as_p.get("id") if isinstance(as_p, dict) else None), (200, self.p_id),
                         "P's API key does not read GET /v1/tenant as P")

        status, created = p_api.json("POST", "/v1/buyer-tenants", {"name": BUYER_NAME, "default_language": "en"})
        self._plant_from(created.get("api_key") if isinstance(created, dict) else None, ("value",))
        self.assertEqual(status, 200, f"createBuyerTenant with P's API key: {status} {_code(created)}")
        buyer, bkey = created.get("tenant") or {}, created.get("api_key") or {}
        self.b_id = buyer.get("id", "")
        self.assertTrue(self.b_id.startswith("ten_"), "the response carries no buyer id")
        self.assertEqual(buyer.get("kind"), "buyer", "the created tenant is not a buyer")
        self.assertEqual(bkey.get("role"), "admin", "the buyer's first key is not admin")
        self.assertTrue(bkey.get("value"), "the response carries no buyer key value")
        self.b_key = bkey["value"]

        self.buyer = Caller(self.api, self.ui, lambda: self.b_key, "buyer api key")
        status, as_b = self.buyer.json("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant with the buyer key: {status} {_code(as_b)}")
        self.assertEqual(as_b.get("id"), self.b_id, "the buyer key does not read as the buyer")
        self.assertEqual(as_b.get("kind"), "buyer")
        self.assertIs(as_b.get("has_parent"), True, "the buyer does not know it has a parent")
        self.assertNotIn(self.p_id, json.dumps(as_b), "the buyer's own tenant read names its publisher's id")

        status, page = p_api.json("GET", "/v1/buyer-tenants")
        ids = [b.get("id") for b in (page or {}).get("items", [])] if status == 200 else []
        self.assertIn(self.b_id, ids, f"P's listBuyerTenants does not show the buyer ({status})")
        return (f"P {self.p_id} signed up through the mailed link and was marked publisher; P's API key created "
                f"buyer {self.b_id}; its admin key reads GET /v1/tenant as the buyer")

    # ------------------------------------------------------------------ line 2

    def _line2(self) -> str:
        b, p = self.buyer, self.p_session
        # The model stub admitted for P and the buyer too: a provider whose base URL the egress
        # check refuses is not stored at all (502 provider.unreachable).
        self._admit_llm_stub([self.p_id, self.b_id], "P and the buyer")
        # Each one's own provider key: stored whether or not its test passes (createProvider is 201
        # either way; the stub refuses every key but the operator's), so it is a secret that tenant
        # holds and the other must never read.
        held = {}
        for who, caller, tag in (("P", p, "publisher"), ("the buyer", b, "buyer")):
            value = f"sk-PLANTED-{tag}-" + secrets.token_hex(12)
            self._planted.append(value)
            status, prov = caller.json("POST", "/v1/providers", {"kind": "openai_compatible",
                                                                 "name": f"Exit run {tag} provider",
                                                                 "base_url": f"{self.llm}/v1", "key": value})
            self.assertEqual(status, 201, f"createProvider as {who}: {status} {_code(prov)}")
            held[who] = (prov["id"], value)
        p_provider, p_key_value = held["P"]
        b_provider, b_key_value = held["the buyer"]

        for caller, other in ((b, p_provider), (p, b_provider), (b, self.op_provider), (p, self.op_provider)):
            status, _ = caller.json("GET", f"/v1/providers/{other}")
            self.assertIn(status, (403, 404), f"{caller.label} reads another tenant's provider: {status}")

        scans = {}
        for who, caller, tenant, provider in (("the buyer", b, self.b_id, b_provider), ("P", p, self.p_id, p_provider)):
            values = {"provider_id": provider, "workspace_id": tenant, "tenant_id": tenant}
            empty: dict[str, tuple[str, int]] = {}
            self._non_data_params(caller, values, empty)
            self._export(caller, values, empty)
            scan = self._scan(caller, values, empty)
            # Neither is the operator: the operator's routes refuse both, and a refusal reads nothing.
            self._covered(scan, who, may_be_refused=True)
            self.assertTrue(scan.hits(provider), f"{who}'s scan did not find its own provider's id")
            scans[who] = scan
        b_scan, p_scan = scans["the buyer"], scans["P"]

        leaks = []
        for label, needle in (("P's tenant id", self.p_id), ("P's provider id", p_provider),
                              ("P's provider key", p_key_value), ("P's API key", self.p_key),
                              ("the operator's provider key", STUB_KEY)):
            leaks += [f"the buyer reads {label} through {op}" for op in b_scan.hits(needle)]
        # P is the buyer's publisher, so it may name the buyer's tenant; never the buyer's provider,
        # its key or its API key.
        for label, needle in (("the buyer's provider id", b_provider), ("the buyer's provider key", b_key_value),
                              ("the buyer's API key", self.b_key), ("the operator's provider key", STUB_KEY)):
            leaks += [f"P reads {label} through {op}" for op in p_scan.hits(needle)]
        self.assertEqual(leaks, [], "; ".join(leaks))
        return (f"P {self.p_id} and buyer {self.b_id}: {len(p_scan.read)} + {len(b_scan.read)} GET operations read, "
                "0 carry the other's ids or keys or the operator's key; each one's direct read of the other's "
                "provider refused")

    # ------------------------------------------------------------------ line 5

    def _line5(self) -> str:
        to = PUBLISHER["email"]
        self.assertEqual(self._restored_mails(to), 0, "a buyer_restored mail reached P before any restore")
        # The buyer's member, through the API: invited by the buyer's key, signed up with the mailed
        # invitation, the mailed link confirmed.
        status, inv = self.buyer.json("POST", "/v1/invitations", {"email": BUYER_OWNER["email"], "role": "admin"})
        self.assertEqual(status, 201, f"createInvitation with the buyer key: {status} {_code(inv)}")
        self.assertIsNone(inv.get("link"), "createInvitation returned the link: the invitation was not mailed")
        invitation = self._mail_token(BUYER_OWNER["email"], "/auth/invitation")
        confirmed = self._sign_up(BUYER_OWNER, invitation_token=invitation)
        self.assertIsNone(confirmed.get("workspace"), "the invited sign-up made a personal workspace")
        self.assertFalse(confirmed.get("invitation_error"),
                         f"the invitation was refused at confirmation: {confirmed.get('invitation_error')}")

        # The one step outside the API (db_fixture.py says why): that membership becomes the owner.
        self.assertEqual(self._fixture("ping"), {"ok": True}, "the database fixture is not answering")
        promoted = self._fixture("promote_owner", tenant_id=self.b_id, email=BUYER_OWNER["email"])
        self.assertTrue(promoted.get("ok"), f"the database fixture: {promoted.get('error')}")
        membership = "mbr_" + str(promoted["membership_uuid"]).replace("-", "")

        bearer, cookie = self._login(BUYER_OWNER)
        owner = Caller(self.api, self.ui, lambda: bearer, "buyer owner session")
        status, page = owner.json("GET", "/v1/me/memberships")
        self.assertEqual(status, 200, f"listMyMemberships as the buyer's owner: {status} {_code(page)}")
        mine = [(m.get("membership_id"), m.get("workspace_name"), m.get("role")) for m in (page or {}).get("items", [])]
        self.assertIn((membership, BUYER_NAME, "owner"), mine, "the buyer's owner does not hold the promoted membership")

        status, state = self.p_session.json("DELETE", f"/v1/buyer-tenants/{self.b_id}")
        self.assertEqual((status, (state or {}).get("state")), (200, "deleted"),
                         f"deleteBuyerTenant as P: {status} {_code(state)}")
        # The deletion must cause no buyer_restored mail: waited out, then checked, right before
        # the restore, so the one counted below can only be the restore's.
        time.sleep(ONCE_WINDOW_S)
        self.assertEqual(self._restored_mails(to), 0, "a buyer_restored mail reached P after the deletion, before any restore")
        status, restore, _ = self._auth_call("POST", "/v1/auth/restore-session", {"membership_id": membership},
                                             cookie=cookie)
        self._plant_from(restore, ("access_token",))
        self.assertEqual(status, 200, f"createRestoreSession as the buyer's owner: {status} {_code(restore)}")
        restorer = Caller(self.api, self.ui, lambda: restore["access_token"], "restore session")
        status, state = restorer.json("POST", "/v1/tenant/restoration")
        self.assertEqual((status, (state or {}).get("state")), (200, "active"),
                         f"restoreCurrentTenant: {status} {_code(state)}")
        restored_at = time.monotonic()

        # The mail: queued only by the event worker's buyer_restored consumer, sent only by the API.
        got, waited = 0, 0.0
        for _ in range(int(RESTORED_DEADLINE_S / 3) + 1):
            got = self._restored_mails(to)
            waited = time.monotonic() - restored_at
            if got or waited > RESTORED_DEADLINE_S:
                break
            time.sleep(3)
        self.assertGreaterEqual(got, 1, f"no buyer_restored mail reached P within {RESTORED_DEADLINE_S:g}s of the restore")
        time.sleep(ONCE_WINDOW_S)
        restored = self._restored_messages(to)
        self.assertEqual(len(restored), 1, f"P received {len(restored)} buyer_restored mails after the restore, not one")
        self.assertEqual(self._restored_mails(BUYER_OWNER["email"]), 0, "the buyer's owner was sent the publisher's mail")
        # The mail must say which buyer: P may publish to many.
        body = mail.text_of(self._mail_url(), str(restored[0]["ID"]))
        self.assertTrue(self.b_id in body or BUYER_NAME in body,
                        f"the buyer_restored mail does not name the buyer: neither its name nor its id is in the body "
                        f"({len(body)} characters; an unfilled {{link}} placeholder {'is' if '{link}' in body else 'is not'} in it)")
        return (f"buyer {self.b_id} deleted by P and restored by its owner's restore session; one buyer_restored mail "
                f"reached P's address at the catcher {waited:.0f}s later (worker, outbox, SMTP) naming the buyer, none after "
                "the deletion alone, none to the buyer's owner; the owner's role set by the database fixture, the one step "
                "outside the API")


if __name__ == "__main__":
    unittest.main()
