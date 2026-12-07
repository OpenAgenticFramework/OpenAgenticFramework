# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""oaf-kernel#185's done-when, end to end on the release's compose stack (restated on the issue):

  1. a box start mounts a pinned package -- its certificates and its archive fetched through the
     runner's internal operations (M05 `package_mounts`, M18 `get_installation_object_for_run`),
     each checked against its digest by the runner -- and
  2. a run asking for a package its version does not pin is refused, with the same answer whether
     or not that package exists.

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=packages`. It drives the same setup as the
first-run test to Home (that drive is where the operator's session, with a recent second factor,
comes from), admits the model stub and adds the provider as the agent slice does, and then:

  * `pkg_fixture.py` on the host signs two packages, `acme/echo` and `acme/other`, under a root made
    for this run, with the release's own api image (`sign_kit.py`);
  * the operator pins that root and approves publisher `acme` (M05's trust routes), uploads each
    package's archive, signature and certificate as M18 files and installs both
    (`installExtensionPackage`);
  * an agent pins `acme.echo` and is published: its frozen tool pin names `acme/echo` 1.0.0 and the
    identity digest the kit computed;
  * **line 1**: a run of it reaches `run.engine.started` -- its box started, which the runner refuses
    (`box.package_unavailable`) unless every pinned package was mounted with a certificate and every
    object matched its digest -- and `api-internal`'s own log records the runner's calls: at least
    one `package_mounts` and the archive, signature and certificate fetches, all 200. The release's
    engine image predates in-box package tools, so the engine itself then stops with
    `engine.setting_unsupported` naming `acme.echo`; that is the one ending accepted besides
    `succeeded`, and a box refusal is not;
  * **line 2**: with the run worker held stopped, a second run is queued and the fixture claims it
    inside the `runner` container and asks, as service `runner` under that run's credential, for
    the pinned package (answered: one mount with a certificate, archive readable), for `acme/other`
    (installed, not pinned) and for `acme/ghost` (never installed). The last two must get the same
    refusal from `package_mounts` (`package.not_found`) and the same from the archive fetch.
"""

from __future__ import annotations

import json
import os
import secrets
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import test_agent_slice
from flow import ABSENT, PINNED, UNPINNED, PackageFlow
from test_first_run import STEP_TIMEOUT_MS, _env

FIXTURE_DEADLINE_S = 240
# The release's engine at the version that takes tools (engines.json, minimal@0.2.0).
ENGINE = {"engine_id": "minimal", "version": "0.2.0"}
# The one ending besides `succeeded` line 1 accepts: the engine, after its box started, not having
# the package's tool (the pinned engine image predates in-box package tools).
ENGINE_WITHOUT_PACKAGE_TOOLS = "engine.setting_unsupported"


def _pin(pkg: dict) -> dict:
    return {"package": pkg["name"], "version": pkg["version"], "identity_digest": pkg["identity"]}


class Packages(test_agent_slice.AgentSlice):
    # Neither inherited test belongs to this suite (see AgentSlice for why discovery would run them).
    test_clean_install_reaches_home_through_setup_with_no_hand_edits = None
    test_slice_agent_run_answers_in_ui = None

    def setUp(self) -> None:
        super().setUp()
        self.xchg = Path(_env("OAF_PACKAGES_FIXTURE_DIR"))

    def _call(self, method: str, path: str, body: object | None = None,
              headers: dict[str, str] | None = None) -> tuple[int, object]:
        """`_api` with extra request headers (If-Match, Idempotency-Key)."""
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.bearer}")
        req.add_header("Origin", self.ui)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            raise AssertionError(f"{method} {path}: could not reach the API: {exc}") from None
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, raw[:200].decode("utf-8", "replace")

    def _fixture(self, op: str, **fields: object) -> dict:
        """One request to `pkg_fixture.py` on the host, answered within a deadline or a failure."""
        rid = secrets.token_hex(8)
        tmp = self.xchg / f"request-{rid}.tmp"
        tmp.write_text(json.dumps({"op": op, **fields}))
        tmp.rename(self.xchg / f"request-{rid}.json")
        answer = self.xchg / f"answer-{rid}.json"
        start = time.monotonic()
        for _ in range(int(FIXTURE_DEADLINE_S * 2) + 1):
            if answer.exists():
                result = json.loads(answer.read_text())
                answer.unlink()
                return result
            if time.monotonic() - start > FIXTURE_DEADLINE_S:
                break
            time.sleep(0.5)
        raise AssertionError(f"the packages fixture did not answer {op} within {FIXTURE_DEADLINE_S:g}s")

    def _admit_stub_and_add_provider(self) -> None:
        status, tenant = self._api("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
        status, current = self._api("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(current)}")
        entry = {"target": self.llm_host, "port": self.llm_port, "tenants": [tenant["id"]],
                 "route_kinds": ["key_test", "provider"],
                 "reason": "Packages E2E: the model stub for the run's call"}
        status, body = self._api("PUT", "/v1/operator/egress-allowlist",
                                 {"entries": [*current.get("entries", []), entry]})
        self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")
        status, provider = self._api("POST", "/v1/providers", {
            "kind": "openai_compatible", "name": "Stub", "base_url": f"{self.llm}/v1",
            "key": test_agent_slice.STUB_KEY})
        self.assertIn(status, (200, 201), f"POST /v1/providers: {status} {self._code(provider)}")
        status, body = self._api("POST", f"/v1/providers/{provider['id']}/test")
        self.assertEqual(status, 200, f"POST /v1/providers/<id>/test: {status} {self._code(body)}")

    def test_pinned_package_mounts_and_unpinned_is_refused(self) -> None:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(accept_downloads=True, locale="en-US")
                page = context.new_page()
                page.set_default_timeout(STEP_TIMEOUT_MS)
                expect.set_options(timeout=STEP_TIMEOUT_MS)
                page.on("request", self._watch_bearer)
                self._drive(page)  # setup, to Home, signed in with a fresh second factor
                with self.step(page, "admit the model stub and add the provider Stub"):
                    self._admit_stub_and_add_provider()
            finally:
                browser.close()

        self.assertEqual(self._fixture("ping"), {"ok": True}, "the packages fixture is not running")
        flow = PackageFlow(self._call, self._fixture, self.xchg, self.api,
                           lambda ok, message: self.assertTrue(ok, message))

        # --- two signed packages, trusted and installed ---------------------------------------
        built = flow.build()
        flow.trust(built["root_fingerprint"])
        agent = flow.create_agent()
        pinned = flow.install(built, PINNED["name"], agent["id"])
        unpinned = flow.install(built, UNPINNED["name"], agent["id"])
        for pkg in (pinned, unpinned):
            self.assertEqual(pkg["installed"].get("identity_digest"), pkg["identity"], pkg["installed"])

        # --- the agent pins acme.echo --------------------------------------------------------
        version = flow.publish(agent, flow.provider(), ENGINE)
        pins = [t["pin"] for t in version["definition"]["tools"]]
        self.assertEqual(pins, [{"package": PINNED["name"], "package_version": PINNED["version"],
                                 "tool_id": PINNED["tool"], "schema_version": 1,
                                 "identity_digest": pinned["identity"]}], pins)

        # --- line 1: the box starts with the package mounted ----------------------------------
        before = self._fixture("box_start_log")
        self.assertTrue(before.get("ok"), before)
        run_id = flow.start(agent["id"], version["version"])
        run = flow.wait(run_id)
        types = self._event_types(run_id)
        self.assertIn("run.run.started", types, (run.get("status_reason"), types))
        self.assertIn("run.engine.started", types, (run.get("status_reason"), types))
        self.assertTrue(run["status"] == "succeeded"
                        or run.get("status_reason") == ENGINE_WITHOUT_PACKAGE_TOOLS,
                        f"run {run_id} ended {run['status']} ({run.get('status_reason')})")
        after = self._fixture("box_start_log")
        self.assertTrue(after.get("ok"), after)
        grew = {k: after["counts"].get(k, 0) - before["counts"].get(k, 0) for k in after["counts"]}
        self.assertGreaterEqual(grew.get("package_mounts 200", 0), 1, grew)
        # The archive, its signature and its certificate, each read whole and digest-checked.
        self.assertGreaterEqual(grew.get("get_installation_object_for_run 200", 0), 3, grew)
        self.assertFalse([k for k, n in grew.items() if n and not k.endswith(" 200")], grew)
        print(f"packages: line 1 ok: run {run_id} started its box with {PINNED['name']} mounted "
              f"({grew}); the engine ended it {run['status']} ({run.get('status_reason')})")

        # --- line 2: a package the run does not pin is refused the same way -------------------
        held = self._fixture("pause_worker")
        self.assertTrue(held.get("ok"), held)
        try:
            queued = flow.start(agent["id"], version["version"])
            answer = self._fixture("refusal", run_id=queued, pinned=_pin(pinned),
                                   unpinned=_pin(unpinned), absent=ABSENT)
        finally:
            resumed = self._fixture("resume_worker")
        self.assertTrue(resumed.get("ok"), resumed)
        self.assertTrue(answer.get("ok"), answer)
        self.assertEqual(answer.get("claimed"), "the test's run", answer)
        # The control: the same call, the same credential, for the pinned package, is answered.
        self.assertEqual(answer["mounts_pinned"],
                         {"ok": True, "mounts": 1, "certificates": 1, "archive_is_identity": True}, answer)
        self.assertTrue(answer["archive_pinned"]["ok"], answer)
        # Each refusal is the listener's own (the client's ApiError, from a response the probe
        # recorded) with the expected code; anything else -- a transport fault, a parse error --
        # fails here. Then unpinned and absent are compared whole: status and the full error body,
        # less only the per-request fields the probe drops (`refusal_probe.PER_REQUEST`).
        for label, code, status in (("mounts", "package.not_found", 404),
                                    ("archive", "installation_object.not_pinned", 403)):
            for which in ("unpinned", "absent"):
                got = answer[f"{label}_{which}"]
                self.assertEqual((got.get("exception"), got.get("code"), got.get("status")),
                                 ("ApiError", code, status), (label, which, got))
                self.assertIsInstance(got.get("body"), dict, (label, which, got))
                self.assertEqual(got["body"].get("code"), code, (label, which, got))
            self.assertEqual(answer[f"{label}_absent"], answer[f"{label}_unpinned"], answer)
        print("packages: line 2 ok: unpinned and absent refused with identical responses "
              f"(package_mounts {answer['mounts_unpinned']['status']} "
              f"{sorted(answer['mounts_unpinned']['body'])}; archive "
              f"{answer['archive_unpinned']['status']})")


if __name__ == "__main__":
    unittest.main()
