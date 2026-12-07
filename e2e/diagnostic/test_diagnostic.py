# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Phase 2 Task 11's smoke line: a diagnostic run on a clean install ends `succeeded`.

Run by `scripts/first_run.sh` with `OAF_FIRSTRUN_SUITE=diagnostic`, inside the pinned Playwright
image, on a fresh `docker compose up` of the generated `compose.yaml` plus the diag-sink
(tests/fixtures/diag-sink/). The setup is the first-run test's own drive, through step 6 (the
runner check), so the install it runs on is one a person could have set up. Then, as the operator:

1. admit the diag-sink's address through the operator egress allowlist, for this workspace and
   route kinds `key_test` (the provider's test) and `provider` (the run's call);
2. add an `openai_compatible` provider at the sink with its planted key, and pass its test;
3. start the built-in diagnostic run (M9 *The diagnostic task*, definition `diagnostic` version 1)
   with the actions `emit_log`, `brokered_call` and `succeed`, naming that provider;
4. read the run's events until it ends, at most 60 s, and require `succeeded`, the log line, the
   brokered call answered 200, and the call having reached the sink WITH the key -- which only the
   broker holds, so a keyed call at the sink is a call that went through the broker;
5. print the event latency p95: for each event, the time this client first read it minus the
   event's own `time`. Read by polling `listRunEvents` every 100 ms (this release's orchestrator
   serves no SSE stream yet), so each figure is an upper bound that includes up to one poll
   interval; the bound asserted is the plan's 1 s;
6. create a header-key webhook trigger on the diagnostic target (M11; oaf-triggers behind the
   gateway's `/v1/triggers`), and POST to its `/v1/hooks/<token>` address with no platform
   credential: first with a wrong key and with none, each 401 `webhook.unauthenticated` and no
   run, then with the key shown once at creation, 202 with the run id; that run must end
   `succeeded`. A triggered diagnostic run takes no script from the firing (M9 *The diagnostic
   task*), so it needs no provider;
7. the same with a signing-secret webhook (the `oaf` profile: `OAF-Webhook-Timestamp`,
   `OAF-Webhook-Signature: v1=<hex HMAC-SHA256 of v1:<timestamp>:<delivery key>:<body>>`, checked
   by M3 by the secret's handle): a wrong signature is 401 and a signed call without a delivery
   key is 400, each with no firing; the signed call with its delivery key is 202, and its run
   ends `succeeded`.

The webhooks' key and secret and their address tokens are secrets: none is printed, and no failure
message below quotes a response that could hold one.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import statistics
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import urlparse

import test_first_run
from test_first_run import STEP_TIMEOUT_MS, _env

from playwright.sync_api import expect, sync_playwright

SINK_KEY = os.environ.get("OAF_DIAG_SINK_KEY", "sk-PLANTED-diag")
DIAGNOSTIC = {"kind": "diagnostic", "id": "diagnostic", "version": 1}
LOG_LINE = "diagnostic smoke: the box speaks"
RUN_TIMEOUT_S = 60
POLL_S = 0.1
LATENCY_P95_BOUND_S = 1.0
TERMINAL = ("succeeded", "failed", "cancelled", "timed_out")
# oaf-triggers' header-key header (`oaf_triggers.webhooks.signature.HEADER_KEY`).
HOOK_KEY_HEADER = "OAF-Webhook-Key"


class Diagnostic(test_first_run.FirstRun):
    # Not this suite's: without this, discovery would run the first-run test here as well.
    test_clean_install_reaches_home_through_setup_with_no_hand_edits = None

    def setUp(self) -> None:
        super().setUp()
        self.sink = _env("OAF_DIAG_SINK_URL").rstrip("/")
        sink = urlparse(self.sink)
        self.sink_host, self.sink_port = sink.hostname, sink.port
        if not self.sink_host or not self.sink_port:
            raise AssertionError("OAF_DIAG_SINK_URL must be http://<address>:<port>")

    def _sink_counts(self) -> dict:
        try:
            with urllib.request.urlopen(self.sink + "/sink/requests", timeout=10) as resp:
                return json.loads(resp.read())
        except (OSError, ValueError) as exc:
            raise AssertionError(f"could not read the diag-sink's counter: {exc}") from None

    def test_diagnostic_run_succeeds(self) -> None:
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
        before = self._sink_counts()
        run_id = self._start(provider_id)
        events, seen_at = self._follow(run_id)

        status, run = self._api("GET", f"/v1/runs/{run_id}")
        self.assertEqual(status, 200, f"GET /v1/runs/{run_id}: {status} {self._code(run)}")
        types = [e["type"] for e in events]
        # On a failure, what the run itself says about why: the terminal event's payload and the
        # run's error, both codes and messages from the platform (no secret is in either).
        ended = [e.get("payload") for e in events if e["type"].startswith("run.run.")][-1:]
        self.assertEqual(run.get("status"), "succeeded",
                         f"run {run_id} ended {run.get('status')}: {types}; terminal payload {ended}; "
                         f"error {run.get('error')!r}")
        lines = [e.get("payload", {}).get("line", "") for e in events if e["type"] == "run.log.appended"]
        self.assertIn(LOG_LINE, lines, lines)
        self.assertTrue(any(line.startswith("brokered_call GET /models: HTTP 200") for line in lines), lines)
        after = self._sink_counts()
        self.assertEqual(after["authorized"]["models"] - before["authorized"]["models"], 1, (before, after))
        self.assertEqual(after["refused"]["models"], before["refused"]["models"], (before, after))

        latencies = [seen_at[e["id"]] - datetime.fromisoformat(e["time"]).timestamp() for e in events]
        p95 = statistics.quantiles(latencies, n=20, method="inclusive")[-1] if len(latencies) > 1 else latencies[0]
        print(f"diagnostic: run {run_id} succeeded with {len(events)} event(s); "
              f"event latency p95 {p95:.3f} s (max {max(latencies):.3f} s, polled every {POLL_S:g} s)", flush=True)
        self.assertLessEqual(p95, LATENCY_P95_BOUND_S, latencies)

        self._webhook_run()

    def _hook(self, path: str, key: str | None, body: dict,
              headers: dict[str, str] | None = None, raw: bytes | None = None) -> tuple[int, object]:
        """One webhook delivery, as an outside sender makes it: no platform credential at all."""
        data = raw if raw is not None else json.dumps(body).encode()
        req = urllib.request.Request(self.api + path, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        if key is not None:
            req.add_header(HOOK_KEY_HEADER, key)
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            raise AssertionError(f"POST /v1/hooks/<token>: could not reach the API: "
                                 f"{type(exc).__name__}") from None
        try:
            return status, json.loads(raw) if raw else {}
        except ValueError:
            return status, {}

    def _create_webhook(self, auth_mode: str) -> tuple[str, str, str]:
        """A webhook trigger on the diagnostic target: its id, its secret and its hook path."""
        status, created = self._api("POST", "/v1/triggers", {
            "target": DIAGNOSTIC, "webhook": {"auth_mode": auth_mode}})
        # A 201 body holds the secret, so only an error body's code is ever quoted.
        self.assertEqual(status, 201, f"POST /v1/triggers ({auth_mode} webhook): {status} "
                                      f"{self._code(created) if status >= 400 else ''}")
        trigger = created.get("trigger") or {}
        secret = created.get("secret")
        path = urlparse(trigger.get("url") or "").path
        self.assertTrue(isinstance(secret, str) and secret,
                        f"the created {auth_mode} webhook trigger shows no secret")
        self.assertTrue(path.startswith("/v1/hooks/") and len(path) > len("/v1/hooks/"),
                        f"the created {auth_mode} webhook's url is not a /v1/hooks/<token> address")
        self._secrets.extend([secret, path.rsplit("/", 1)[-1]])
        return trigger["id"], secret, path

    def _firings(self, trigger_id: str) -> int:
        status, firings = self._api("GET", f"/v1/triggers/{trigger_id}/firings")
        self.assertEqual(status, 200, f"GET /v1/triggers/<id>/firings: {status} {self._code(firings)}")
        return len(firings.get("items", []))

    def _webhook_run(self) -> None:
        trigger_id, key, path = self._create_webhook("header_key")
        fired_before = self._firings(trigger_id)
        for name, wrong in (("a wrong key", key[::-1]), ("no key", None)):
            status, body = self._hook(path, wrong, {"case": name})
            self.assertEqual((status, self._code(body)), (401, "webhook.unauthenticated"),
                             f"POST /v1/hooks/<token> with {name}")
        self.assertEqual(self._firings(trigger_id), fired_before,
                         "a refused webhook delivery recorded a firing")
        status, accepted = self._hook(path, key, {"smoke": "header-key webhook"})
        self.assertEqual(status, 202, f"POST /v1/hooks/<token> with the key: {status} "
                                      f"{self._code(accepted)}")
        self._triggered_run_succeeds("header-key", trigger_id, accepted)
        self._signed_webhook_run()

    def _signed_webhook_run(self) -> None:
        trigger_id, secret, path = self._create_webhook("signature")
        fired_before = self._firings(trigger_id)
        raw = json.dumps({"smoke": "signing-secret webhook"}).encode()
        delivery = f"smoke-{int(time.time() * 1000)}"

        def signed(key: str | None, body: bytes, mac_key: str) -> dict[str, str]:
            stamp = str(int(time.time()))
            message = b"v1:" + stamp.encode() + b":" + (key or "").encode() + b":" + body
            mac = hmac.new(mac_key.encode(), message, hashlib.sha256).hexdigest()
            headers = {"OAF-Webhook-Timestamp": stamp, "OAF-Webhook-Signature": f"v1={mac}"}
            if key is not None:
                headers["Idempotency-Key"] = key
            return headers

        status, body = self._hook(path, None, {}, signed(delivery, raw, secret[::-1]), raw)
        self.assertEqual((status, self._code(body)), (401, "webhook.unauthenticated"),
                         "POST /v1/hooks/<token> with a wrong signature")
        status, body = self._hook(path, None, {}, signed(None, raw, secret), raw)
        self.assertEqual((status, self._code(body)), (400, "request.validation"),
                         "POST /v1/hooks/<token> signed but with no delivery key")
        self.assertEqual(self._firings(trigger_id), fired_before,
                         "a refused signed delivery recorded a firing")
        status, accepted = self._hook(path, None, {}, signed(delivery, raw, secret), raw)
        self.assertEqual(status, 202, f"POST /v1/hooks/<token> signed: {status} "
                                      f"{self._code(accepted)}")
        self._triggered_run_succeeds("signing-secret", trigger_id, accepted)

    def _triggered_run_succeeds(self, kind: str, trigger_id: str, accepted: dict) -> None:
        run_id = accepted.get("run_id")
        self.assertTrue(run_id and accepted.get("status_url") == f"/v1/runs/{run_id}",
                        f"the 202 names no run: {sorted(accepted)}")
        events, _ = self._follow(run_id)
        status, run = self._api("GET", f"/v1/runs/{run_id}")
        self.assertEqual(status, 200, f"GET /v1/runs/{run_id}: {status} {self._code(run)}")
        types = [e["type"] for e in events]
        ended = [e.get("payload") for e in events if e["type"].startswith("run.run.")][-1:]
        self.assertEqual(run.get("status"), "succeeded",
                         f"{kind} webhook run {run_id} ended {run.get('status')}: {types}; terminal "
                         f"payload {ended}; error {run.get('error')!r}")
        print(f"diagnostic: {kind} webhook trigger {trigger_id} started run {run_id}, which "
              f"succeeded with {len(events)} event(s)", flush=True)

    def _provider(self) -> str:
        status, tenant = self._api("GET", "/v1/tenant")
        self.assertEqual(status, 200, f"GET /v1/tenant: {status} {self._code(tenant)}")
        status, current = self._api("GET", "/v1/operator/egress-allowlist")
        self.assertEqual(status, 200, f"GET /v1/operator/egress-allowlist: {status} {self._code(current)}")
        entry = {
            "target": self.sink_host,
            "port": self.sink_port,
            "tenants": [tenant["id"]],
            "route_kinds": ["key_test", "provider"],
            "reason": "Diagnostic smoke: the diag-sink for the run's brokered call",
        }
        status, body = self._api("PUT", "/v1/operator/egress-allowlist",
                                 {"entries": [*current.get("entries", []), entry]})
        self.assertEqual(status, 200, f"PUT /v1/operator/egress-allowlist: {status} {self._code(body)}")
        status, provider = self._api("POST", "/v1/providers", {
            "kind": "openai_compatible", "name": "Diag sink",
            "base_url": f"{self.sink}/v1", "key": SINK_KEY})
        self.assertIn(status, (200, 201), f"POST /v1/providers: {status} {self._code(provider)}")
        status, body = self._api("POST", f"/v1/providers/{provider['id']}/test")
        self.assertEqual(status, 200, f"POST /v1/providers/<id>/test: {status} {self._code(body)}")
        return provider["id"]

    def _start(self, provider_id: str) -> str:
        status, run = self._api("POST", "/v1/runs", {
            "definition": DIAGNOSTIC,
            "input": {
                "actions": [{"kind": "emit_log", "line": LOG_LINE}, {"kind": "brokered_call"},
                            {"kind": "succeed"}],
                "provider_id": provider_id,
            },
        })
        self.assertEqual(status, 201, f"POST /v1/runs (diagnostic): {status} {self._code(run)}")
        return run["id"]

    def _follow(self, run_id: str) -> tuple[list[dict], dict[str, float]]:
        """Every event of the run, in stream order, until a terminal one, and when each was read."""
        events: list[dict] = []
        seen_at: dict[str, float] = {}
        after = None
        deadline = time.monotonic() + RUN_TIMEOUT_S
        while time.monotonic() < deadline:
            path = f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else "")
            status, batch = self._api("GET", path)
            now = time.time()
            self.assertEqual(status, 200, f"GET {path}: {status} {self._code(batch)}")
            items = batch.get("items", [])
            for item in items:
                seen_at.setdefault(item["id"], now)
            events.extend(items)
            if items:
                after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
            if any(e["type"] in {f"run.run.{t}" for t in TERMINAL} for e in items):
                return events, seen_at
            if not items:
                time.sleep(POLL_S)
        raise AssertionError(f"run {run_id} did not end within {RUN_TIMEOUT_S}s: {[e['type'] for e in events]}")


if __name__ == "__main__":
    unittest.main()
