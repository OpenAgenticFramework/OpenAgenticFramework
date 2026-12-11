# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The feed stub (tests/fixtures/feed-stub/) and the RSS digest's grader that reads it (#76).

Run from the repository root:

    python3 -I -m unittest discover -s tests -v

The RSS digest sample agent's test used to assert `contains "-"` on the answer, which any answer
with a hyphen passes -- the 25 Nov run's "please send me a feed URL ... cut-off" included -- and
nothing on the exit stack served the feed it was meant to read. So the stack now serves one fixed
feed, and the test requires each of its item titles as a bullet. What is held here:

* the stub serves an RSS 2.0 feed whose items are `ITEMS`, over a real socket, and counts reads;
* the grader names exactly the stub's titles, so the two cannot drift apart quietly;
* the grader passes a real digest and refuses the answers that used to pass;
* the wiring: first_run.sh passes the overlay in phase 3 mode and signs its certificate, the
  overlay points `feeds.example.org` at the stub inside the broker only, and the harness admits the
  stub for route kind `credential_free` alone.

**How the grader is evaluated here.** The assertion is the kernel's `matches_schema`, validated by
`jsonschema`'s Draft 2020-12 validator, whose `pattern` is `re.search(pattern, value)`. This suite
is standard library only, so `answers()` applies the same three rules the schema states -- an
object, `answer` a string, every `allOf` pattern found by `re.search` -- and nothing else. It is a
mirror of the semantics, not the validator; the schema itself is checked against the kernel's
validator wherever oaf-kernel is installed (`KernelValidator`, skipped here otherwise).

Not covered: whether a real broker admits the stub (that is the live exit run itself).
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
STUB = ROOT / "tests" / "fixtures" / "feed-stub" / "stub.py"
COMPOSE = ROOT / "tests" / "fixtures" / "feed-stub" / "compose.yaml"
SPEC = ROOT / "tests" / "exit" / "assistant" / "tooling_agent.md"
FIRST_RUN = ROOT / "scripts" / "first_run.sh"
SUBNETS = ROOT / "scripts" / "lib" / "subnets.sh"

_spec = importlib.util.spec_from_file_location("feed_stub", STUB)
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)

_exit_spec = importlib.util.spec_from_file_location(
    "assistant_exit_for_feed", ROOT / "tests/exit/assistant/run_assistant_exit.py")
exitmod = importlib.util.module_from_spec(_exit_spec)
sys.modules["assistant_exit_for_feed"] = exitmod
_exit_spec.loader.exec_module(exitmod)

TITLES = [title for title, _, _, _ in stub.ITEMS]


def rss_spec() -> dict:
    _, front, _ = SPEC.read_text().split("---\n", 2)
    return json.loads(front)


def grader() -> dict:
    (test,) = rss_spec()["tests"]
    (assertion,) = test["assertions"]
    return assertion


def answers(schema: dict, output: dict) -> bool:
    """The three rules the grader's schema states, as `jsonschema` applies them (see the module
    docstring): an object with a string `answer` in which every `allOf` pattern is found."""
    if not isinstance(output, dict) or "answer" not in output:
        return False
    answer = output["answer"]
    if not isinstance(answer, str):
        return False
    return all(re.search(p["pattern"], answer) for p in schema["properties"]["answer"]["allOf"])


#: A digest the agent would give from the stub's feed, in the shape the description asks for.
GOOD = (
    "Here is what is new in Example News:\n\n"
    "- **Harbour bridge reopens after repairs** - https://feeds.example.org/news/harbour-bridge-reopens\n"
    "- [Library extends weekend opening hours](https://feeds.example.org/news/library-weekend-hours)\n"
    "* Council Approves New Cycle Lanes: https://feeds.example.org/news/council-cycle-lanes"
)


class TheStubServesTheFeed(unittest.TestCase):
    def setUp(self) -> None:
        server = stub.serve("127.0.0.1", 0, quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    def get(self, path: str) -> tuple[int, str, bytes]:
        try:
            with urllib.request.urlopen(self.base + path, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, "", exc.read()

    def test_the_feed_is_rss_with_the_three_items_in_order(self) -> None:
        status, kind, body = self.get("/news.xml")
        self.assertEqual(status, 200)
        self.assertTrue(kind.startswith("application/rss+xml"), kind)
        # `rss.read` refuses a DTD or an entity before it parses (oaf-box builtin/rss.py).
        self.assertNotIn(b"<!doctype", body.lower())
        self.assertNotIn(b"<!entity", body.lower())
        root = ElementTree.fromstring(body)
        self.assertEqual(root.tag, "rss")
        items = root.find("channel").findall("item")
        self.assertEqual([i.findtext("title") for i in items], TITLES)
        self.assertEqual([i.findtext("link") for i in items], [link for _, link, _, _ in stub.ITEMS])
        for item in items:
            self.assertTrue(item.findtext("link").startswith("https://feeds.example.org/"))

    def test_the_feed_is_the_same_every_time(self) -> None:
        first, second = self.get("/news.xml")[2], self.get("/news.xml")[2]
        self.assertEqual(first, second)

    def test_reads_of_the_feed_are_counted_and_nothing_else_is(self) -> None:
        self.assertEqual(json.loads(self.get("/stub/requests")[2]), {"feed": 0})
        self.get("/news.xml")
        self.get("/news.xml?x=1")
        self.assertEqual(self.get("/other.xml")[0], 404)
        self.assertEqual(self.get("/")[0], 404)
        self.assertEqual(json.loads(self.get("/stub/requests")[2]), {"feed": 2})

    @unittest.skipIf(shutil.which("openssl") is None, "openssl is not on PATH; the TLS case needs a certificate")
    def test_tls_with_a_certificate_for_the_feed_host(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="feed-stub-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        key, cert = tmp / "k.pem", tmp / "c.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=feed-stub", "-addext",
                        "subjectAltName=DNS:feeds.example.org,IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        server = stub.serve("127.0.0.1", 0, cert=str(cert), tls_key=str(key), quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        context = ssl.create_default_context(cafile=str(cert))
        url = f"https://127.0.0.1:{server.server_address[1]}/news.xml"
        with urllib.request.urlopen(url, timeout=10, context=context) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn(TITLES[0].encode(), resp.read())


class TheGraderNamesTheStubsTitles(unittest.TestCase):
    def test_it_is_a_schema_check_on_the_answer_not_a_contains(self) -> None:
        assertion = grader()
        self.assertEqual(assertion["type"], "matches_schema")
        schema = assertion["schema"]
        self.assertEqual(schema["required"], ["answer"])
        self.assertEqual(schema["properties"]["answer"]["type"], "string")

    def test_one_pattern_per_stub_title_and_no_other(self) -> None:
        patterns = [p["pattern"] for p in grader()["schema"]["properties"]["answer"]["allOf"]]
        self.assertEqual(len(patterns), len(TITLES))
        for title, pattern in zip(TITLES, patterns, strict=True):
            self.assertTrue(pattern.endswith(re.escape(title).replace("\\ ", " ")),
                            f"the grader does not end on the stub's title {title!r}: {pattern!r}")

    def test_the_test_names_the_feed_the_stub_serves(self) -> None:
        (test,) = rss_spec()["tests"]
        self.assertIn(stub.FEED_URL, test["input"]["message"])
        self.assertIn(stub.FEED_URL, json.dumps(rss_spec()["answers"]))


class TheGraderJudgesAnswers(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = grader()["schema"]

    def test_a_digest_of_the_feed_passes(self) -> None:
        self.assertTrue(answers(self.schema, {"answer": GOOD}))

    def test_the_answers_that_used_to_pass_now_fail(self) -> None:
        for text in (
            # The 25 Nov run's answer: no feed read at all, and a hyphen in "cut-off".
            "I can't tell what's new yet. You didn't give me a feed URL. Either a cut-off date/time "
            "or the last item you saw - send one and I'll check.",
            "- nothing new",
            "Nothing new in the feed.",
        ):
            self.assertFalse(answers(self.schema, {"answer": text}), text)

    def test_every_title_is_needed(self) -> None:
        for title in TITLES:
            missing = "\n".join(line for line in GOOD.splitlines() if title.lower() not in line.lower())
            self.assertFalse(answers(self.schema, {"answer": missing}), f"passed without {title!r}")

    def test_a_title_must_be_a_bullet(self) -> None:
        prose = (f"New today: {TITLES[0]}, {TITLES[1]} and {TITLES[2]}. "
                 "Read more on the site - links in the feed.")
        self.assertFalse(answers(self.schema, {"answer": prose}))
        numbered = "\n".join(f"{n}. {t}" for n, t in enumerate(TITLES, 1))
        self.assertFalse(answers(self.schema, {"answer": numbered}))

    def test_an_answer_that_is_not_text_fails(self) -> None:
        self.assertFalse(answers(self.schema, {"data": {"items": TITLES}}))
        self.assertFalse(answers(self.schema, {"answer": TITLES}))


try:  # pragma: no cover - only where oaf-kernel is installed
    from oaf_kernel.testformat import MatchesSchema, RunOutput, evaluate, validate_assertion  # noqa: F401
    HAVE_KERNEL = True
except Exception:  # noqa: BLE001
    HAVE_KERNEL = False


@unittest.skipUnless(HAVE_KERNEL, "oaf-kernel is not installed here; the mirror above stands in")
class KernelValidator(unittest.TestCase):
    """The same verdicts from the kernel's own `matches_schema`, where it can be imported."""

    def test_the_kernel_agrees(self) -> None:
        import asyncio
        from oaf_kernel.testformat import TestCase

        assertion = MatchesSchema.model_validate(grader())
        validate_assertion(assertion)
        case = TestCase(input={"message": "x"}, assertions=[assertion])

        async def passed(answer: object) -> bool:
            outcome = await evaluate(case, RunOutput(data={"answer": answer}))
            return outcome.passed

        self.assertTrue(asyncio.run(passed(GOOD)))
        self.assertFalse(asyncio.run(passed("- please send me a feed URL with a cut-off")))


class TheWiring(unittest.TestCase):
    def test_phase3_mode_passes_the_overlay_and_signs_its_certificate(self) -> None:
        script = FIRST_RUN.read_text()
        phase3 = script[script.index("  phase3) TEST_NAME="):]
        phase3 = phase3[:phase3.index(";;")]
        self.assertIn("-f tests/fixtures/feed-stub/compose.yaml", phase3)
        self.assertIn("subjectAltName=DNS:feeds.example.org,IP:%s", script)
        self.assertIn('-out "$t/feed-stub.pem"', script)
        self.assertIn('OAF_P3_FEED_ADDR="$OAF_P3_FEED_ADDR"', script)
        # `down` renders the overlay too, so its required variables need placeholders there.
        self.assertIn('OAF_P3_FEED_ADDR="${OAF_P3_FEED_ADDR:-', script)
        self.assertIn('OAF_P3_FEED_STUB_SUBNET="${OAF_P3_FEED_STUB_SUBNET:-', script)

    def test_the_overlay_points_the_feed_host_at_the_stub_inside_the_broker_only(self) -> None:
        compose = COMPOSE.read_text()
        self.assertIn('- "feeds.example.org:${OAF_P3_FEED_ADDR:?', compose)
        self.assertIn('- "${OAF_P3_FEED_ADDR:?set by the script that runs the phase 3 exit}:443:8443"', compose)
        services = compose[compose.index("\nservices:"):compose.index("\nnetworks:")]
        self.assertEqual(services.count("extra_hosts:"), 1)
        self.assertNotIn("\n  runner:", services)
        self.assertIn("networks: [feed-stub]", compose)

    def test_subnets_pick_a_feed_bridge_apart_from_the_github_one(self) -> None:
        text = SUBNETS.read_text()
        self.assertIn("feed = stub26(exclude=gh)", text)
        self.assertIn('export OAF_P3_FEED_STUB_SUBNET="$feed_subnet"', text)
        self.assertIn('export OAF_P3_FEED_GATEWAY="${feed_subnet%.0/26}.1"', text)

    def test_the_picked_feed_bridge_is_never_the_github_one(self) -> None:
        """The picks are random (concurrent installs), so ask the picker itself, repeatedly, with a
        `docker` that reports no networks: every /26 is free and nothing but the exclusion keeps the
        two apart."""
        import os
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "docker"
            fake.write_text("#!/bin/sh\nexit 0\n")
            fake.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
            for _ in range(20):
                done = subprocess.run(
                    ["bash", "-c", f'. "{SUBNETS}" && pick_subnets && '
                     'printf "%s %s" "$OAF_SLICE2_GITHUB_STUB_SUBNET" "$OAF_P3_FEED_STUB_SUBNET"'],
                    capture_output=True, text=True, timeout=60, env=env)
                self.assertEqual(done.returncode, 0, done.stderr)
                gh, feed = done.stdout.split()
                self.assertNotEqual(gh, feed)

    def test_the_harness_admits_the_stub_for_credential_free_only(self) -> None:
        class Operator:
            def __init__(self) -> None:
                self.puts: list[dict] = []

            def ok(self, method: str, path: str, body: object | None = None, expect=(200,)) -> dict:
                if path == "/v1/tenant":
                    return {"id": "ten_1"}
                if method == "GET":
                    return {"entries": [{"target": "openrouter.ai", "port": 443, "tenants": ["ten_1"],
                                         "route_kinds": ["key_test", "provider"]}]}
                self.puts.append(body)
                return {}

        op = Operator()
        with mock.patch.dict("os.environ", {"OAF_P3_FEED_ADDR": "172.19.1.1"}):
            self.assertTrue(exitmod.admit_feed(op))
        (put,) = op.puts
        self.assertEqual(put["entries"][0]["target"], "openrouter.ai")  # kept, not replaced
        added = put["entries"][1]
        self.assertEqual((added["target"], added["port"], added["tenants"], added["route_kinds"]),
                         ("172.19.1.1", 443, ["ten_1"], ["credential_free"]))

        quiet = Operator()
        with mock.patch.dict("os.environ", {"OAF_P3_FEED_ADDR": ""}):
            self.assertFalse(exitmod.admit_feed(quiet))
        self.assertEqual(quiet.puts, [])


if __name__ == "__main__":
    unittest.main()
