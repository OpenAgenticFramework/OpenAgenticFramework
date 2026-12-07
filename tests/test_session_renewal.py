# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The session renewal of OpenAgenticFramework#413, and the controls that it has not over-reached.

    python3 -I -m unittest discover -s tests        (or: uv run pytest tests -q)

A session access token lives `access_token_minutes` -- 1 to 15, default 15 (ADR 0009 amendment 6) --
and the phase 3 exit run takes longer than that, so the suite renews on a 401 and retries once. These
tests drive that path over a scripted HTTP layer, because the defect it fixes was invisible until a
live run happened to be slow: `test_phase4_setup.py` carried the comment "It expires in 15 minutes;
the suite is shorter", which was simply false.

What is pinned here is as much about what must NOT happen: no renewal for an API key, no renewal
without a refresh token, no second retry, and the original 401 returned when the renewal itself
fails. A retry loop on an auth failure would turn one bad credential into an unbounded one.
"""

import importlib.util
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The modules under test import `pytest` at module level, and CI's unit job is a bare
# `python3 -I -m unittest discover -s tests` with no pytest on the path. Skipping here was the first
# thing I wrote and it was wrong: these are the controls for a defect whose whole character was
# passing silently, so a skip would reproduce exactly that. A two-name stand-in is enough -- the
# modules use `pytest` for a fixture decorator and `skip`, neither of which runs while loading them.
try:  # pragma: no cover - whichever branch this takes, the tests below run
    import pytest  # noqa: F401
    _STUBBED = False
except ImportError:
    import types

    _stub = types.ModuleType("pytest")

    def _fixture(*args, **kwargs):
        if args and callable(args[0]):
            return args[0]
        return lambda fn: fn

    class _Skipped(Exception):
        pass

    _stub.fixture = _fixture
    _stub.skip = lambda *a, **k: (_ for _ in ()).throw(_Skipped(a[0] if a else "skipped"))
    _stub.raises = _fixture
    sys.modules["pytest"] = _stub
    _STUBBED = True


def _load(name: str, path: Path):
    sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "exit")]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    # Registered BEFORE it executes: `@dataclass` reads `sys.modules[cls.__module__].__dict__` while
    # the class body is being processed, and without this it raises on a None module.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


p4 = _load("p4_workflows_for_renewal", ROOT / "tests/integration/test_phase4_workflows.py")
exitmod = _load("assistant_exit_for_renewal", ROOT / "tests/exit/assistant/run_assistant_exit.py")


class _Resp(io.BytesIO):
    """Enough of an http.client.HTTPResponse for these call sites."""

    def __init__(self, status: int, body: object, cookies: tuple[str, ...] = ()) -> None:
        super().__init__(json.dumps(body).encode() if body is not None else b"")
        self.status = status
        self._cookies = cookies

    @property
    def headers(self):
        outer = self

        class _H:
            @staticmethod
            def get_all(name):
                return list(outer._cookies) if name == "Set-Cookie" else []

        return _H()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class _Wire:
    """A scripted urlopen. Records every request so a renewal cannot be inferred from a result."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.seen: list[tuple[str, str, str]] = []  # (method, path, cookie or bearer)
        #: Every request's headers. The first version of this class dropped them, which is why a
        #: renewal missing a header the server requires passed all 17 controls.
        self.headers: list[dict[str, str]] = []

    def __call__(self, req, timeout=None):
        path = req.full_url.split("example", 1)[-1]
        self.headers.append({k.lower(): v for k, v in req.header_items()})
        self.seen.append((req.get_method(), path,
                          req.get_header("Cookie") or req.get_header("Authorization") or ""))
        if not self.answers:
            raise AssertionError(f"the wire was asked for more than it was given: {req.full_url}")
        status, body, cookies = self.answers.pop(0)
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "", {},
                                         io.BytesIO(json.dumps(body).encode() if body else b""))
        return _Resp(status, body, cookies)

    @property
    def renewals(self) -> int:
        return sum(1 for m, path, _ in self.seen if path.endswith("/v1/auth/refresh"))


def _platform(session: str = "sess-1", refresh: str = "ref-1"):
    return p4.Platform(api_url="https://example", ui_url="https://example-ui", project="proj",
                       compose=[], api_key="key-1", session=session, refresh_token=refresh)


OK = (200, {"ok": True}, ())
UNAUTH = (401, {"error": {"code": "auth.unauthenticated"}}, ())


def renewed(token="sess-2", cookie="__Secure-oaf_refresh=ref-2; Path=/v1/auth; HttpOnly"):
    return (200, {"access_token": token}, (cookie,))


class TheSuitesPlatform(unittest.TestCase):
    def drive(self, platform, wire, **kw):
        p4.urllib.request.urlopen = wire
        self.addCleanup(setattr, p4.urllib.request, "urlopen", p4.urllib.request.urlopen)
        return platform.api("GET", "/v1/me", **kw)

    def test_a_session_401_is_renewed_once_and_retried(self):
        p, wire = _platform(), _Wire(UNAUTH, renewed(), OK)
        status, _ = self.drive(p, wire, bearer="sess-1")
        self.assertEqual(status, 200)
        self.assertEqual(wire.renewals, 1)
        self.assertEqual(p.session, "sess-2", "the renewed token must replace the dead one")
        self.assertEqual(p.refreshes, 1)

    def test_the_rotated_cookie_replaces_the_one_just_used(self):
        """Reusing a spent refresh token is what revokes the family (ADR 0009 point 2)."""
        p, wire = _platform(), _Wire(UNAUTH, renewed(), OK)
        self.drive(p, wire, bearer="sess-1")
        self.assertEqual(p.refresh_token, "ref-2")

    def test_the_retry_carries_the_new_token_not_the_dead_one(self):
        p, wire = _platform(), _Wire(UNAUTH, renewed(), OK)
        self.drive(p, wire, bearer="sess-1")
        self.assertEqual(wire.seen[-1][2], "Bearer sess-2")

    def test_an_api_key_401_is_never_renewed(self):
        """The api_key does not expire; a renewal here would hide a real authorisation failure."""
        p, wire = _platform(), _Wire(UNAUTH)
        status, _ = self.drive(p, wire)  # no bearer: the api_key
        self.assertEqual(status, 401)
        self.assertEqual(wire.renewals, 0)
        self.assertEqual(p.refreshes, 0)

    def test_no_refresh_token_means_no_renewal(self):
        p, wire = _platform(refresh=""), _Wire(UNAUTH)
        status, _ = self.drive(p, wire, bearer="sess-1")
        self.assertEqual((status, wire.renewals), (401, 0))

    def test_a_401_that_is_not_an_expiry_still_fails_after_one_retry(self):
        """The control for the loop: renewal succeeds, the retry 401s, and that is the answer."""
        p, wire = _platform(), _Wire(UNAUTH, renewed(), UNAUTH)
        status, _ = self.drive(p, wire, bearer="sess-1")
        self.assertEqual(status, 401)
        self.assertEqual(wire.renewals, 1, "exactly one renewal, never a loop")

    def test_a_failed_renewal_returns_the_original_401(self):
        p, wire = _platform(), _Wire(UNAUTH, (400, {"error": {"code": "auth.invalid"}}, ()))
        status, _ = self.drive(p, wire, bearer="sess-1")
        self.assertEqual((status, p.refreshes), (401, 0))

    def test_a_renewal_answering_no_token_is_not_counted(self):
        p, wire = _platform(), _Wire(UNAUTH, (200, {"nothing": True}, ()))
        status, _ = self.drive(p, wire, bearer="sess-1")
        self.assertEqual((status, p.refreshes, p.session), (401, 0, "sess-1"))

    def test_a_non_401_is_untouched(self):
        for code in (200, 403, 404, 500):
            answer = (code, {"x": 1}, ())
            p, wire = _platform(), _Wire(answer)
            status, _ = self.drive(p, wire, bearer="sess-1")
            self.assertEqual((status, wire.renewals), (code, 0), f"status {code}")


class WhatTheServerRequiresOfARenewal(unittest.TestCase):
    """ADR 0009 point 4: the endpoints that read the refresh cookie demand the configured UI origin
    AND the custom header `X-OAF-Auth: 1`, and refuse otherwise.

    Missing the header is the worst shape of defect available here: the renewal is refused, `_renew`
    swallows it, the dead session's 401 is handed back, and every control written against a fake wire
    that ignores headers still passes. These assert the request, not the answer.
    """

    def refresh_headers(self, wire):
        for sent, headers in zip(wire.seen, wire.headers):
            if sent[1].endswith("/v1/auth/refresh"):
                return headers
        raise AssertionError("no renewal was attempted")

    def test_the_suite_sends_the_origin_and_the_custom_header(self):
        p, wire = _platform(), _Wire(UNAUTH, renewed(), OK)
        p4.urllib.request.urlopen = wire
        self.addCleanup(setattr, p4.urllib.request, "urlopen", p4.urllib.request.urlopen)
        p.api("GET", "/v1/me", bearer="sess-1")
        headers = self.refresh_headers(wire)
        self.assertEqual(headers.get("X-oaf-auth".lower()), "1", "the renewal omits X-OAF-Auth: 1")
        self.assertEqual(headers.get("origin"), "https://example-ui")
        self.assertEqual(headers.get("cookie"), "__Secure-oaf_refresh=ref-1")

    def test_the_child_sends_the_origin_and_the_custom_header(self):
        a, wire = exitmod.Api("https://example", "https://example-ui", "sess-1", refresh="ref-1"), \
            _Wire(UNAUTH, renewed(), OK)
        exitmod.urllib.request.urlopen = wire
        self.addCleanup(setattr, exitmod.urllib.request, "urlopen", exitmod.urllib.request.urlopen)
        a.call("GET", "/v1/me")
        headers = self.refresh_headers(wire)
        self.assertEqual(headers.get("X-oaf-auth".lower()), "1", "the renewal omits X-OAF-Auth: 1")
        self.assertEqual(headers.get("origin"), "https://example-ui")


class AStaleCopyOfTheSessionStillRenews(unittest.TestCase):
    """A check binds `sess = session(p)` once and reuses it for a dozen calls.

    After the first renewal the platform's token has moved on, so every later call carries the
    PREVIOUS one. Gating renewal on `bearer == self.session` refused exactly those -- which is to say
    it refused renewal precisely when renewal was needed, while looking like a tight fence.
    """

    def drive(self, platform, wire, bearer):
        p4.urllib.request.urlopen = wire
        self.addCleanup(setattr, p4.urllib.request, "urlopen", p4.urllib.request.urlopen)
        return platform.api("GET", "/v1/me", bearer=bearer)

    def test_a_previous_token_is_renewed_not_refused(self):
        p = _platform(session="sess-2", refresh="ref-2")  # already renewed once
        status, _ = self.drive(p, _Wire(UNAUTH, renewed("sess-3", "__Secure-oaf_refresh=ref-3"), OK),
                               bearer="sess-1")  # a caller still holding the first one
        self.assertEqual(status, 200, "a stale session copy was refused a renewal")
        self.assertEqual(p.session, "sess-3")

    def test_the_api_key_is_still_never_renewed(self):
        """The one distinction the fence has to make, after widening it."""
        p, wire = _platform(), _Wire(UNAUTH)
        status, _ = self.drive(p, wire, bearer="key-1")
        self.assertEqual((status, wire.renewals, p.refreshes), (401, 0, 0))


class TheGraceThatReturnsNoCookie(unittest.TestCase):
    """ADR 0009 point 2: within a 10-second grace the previous token buys one access token and
    **no new cookie**. So the token just used is spent, and a second use revokes the family."""

    def test_an_access_token_with_no_rotated_cookie_stops_further_renewal(self):
        p, wire = _platform(), _Wire(UNAUTH, (200, {"access_token": "sess-2"}, ()), OK)
        p4.urllib.request.urlopen = wire
        self.addCleanup(setattr, p4.urllib.request, "urlopen", p4.urllib.request.urlopen)
        status, _ = p.api("GET", "/v1/me", bearer="sess-1")
        self.assertEqual(status, 200, "the grace's access token should still be used")
        self.assertEqual(p.session, "sess-2")
        self.assertEqual(p.refresh_token, "", "a spent refresh token was kept and will revoke the family")

    def test_the_child_does_the_same(self):
        a, wire = exitmod.Api("https://example", "https://example-ui", "sess-1", refresh="ref-1"), \
            _Wire(UNAUTH, (200, {"access_token": "sess-2"}, ()), OK)
        exitmod.urllib.request.urlopen = wire
        self.addCleanup(setattr, exitmod.urllib.request, "urlopen", exitmod.urllib.request.urlopen)
        a.call("GET", "/v1/me")
        self.assertEqual((a._key, a._refresh), ("sess-2", ""))


class TheAssistantExitScript(unittest.TestCase):
    """The same path in the longest step of the run, which is a separate process."""

    def drive(self, api, wire):
        exitmod.urllib.request.urlopen = wire
        self.addCleanup(setattr, exitmod.urllib.request, "urlopen",
                        exitmod.urllib.request.urlopen)
        return api.call("GET", "/v1/me")

    def api(self, refresh="ref-1"):
        return exitmod.Api("https://example", "https://example-ui", "sess-1", refresh=refresh)

    def test_a_session_401_is_renewed_once_and_retried(self):
        a, wire = self.api(), _Wire(UNAUTH, renewed(), OK)
        self.assertEqual(self.drive(a, wire)[0], 200)
        self.assertEqual((wire.renewals, a.refreshes), (1, 1))

    def test_without_a_refresh_token_it_does_not_try(self):
        a, wire = self.api(refresh=""), _Wire(UNAUTH)
        self.assertEqual((self.drive(a, wire)[0], wire.renewals), (401, 0))

    def test_a_401_that_is_not_an_expiry_still_fails_after_one_retry(self):
        a, wire = self.api(), _Wire(UNAUTH, renewed(), UNAUTH)
        self.assertEqual(self.drive(a, wire)[0], 401)
        self.assertEqual(wire.renewals, 1)

    def test_the_retry_carries_the_new_token_not_the_dead_one(self):
        """Deleting `self._key = token` left every control green: the fake wire answered 200
        whatever the Authorization said, so nothing checked the one thing renewal is for."""
        a, wire = self.api(), _Wire(UNAUTH, renewed(), OK)
        self.drive(a, wire)
        self.assertEqual(wire.seen[-1][2], "Bearer sess-2")

    def test_the_rotated_cookie_is_kept(self):
        a, wire = self.api(), _Wire(UNAUTH, renewed(), OK)
        self.drive(a, wire)
        self.assertEqual(a._refresh, "ref-2")


class OneChainOneHolder(unittest.TestCase):
    """The refresh chain must never have two holders (ADR 0009 point 2).

    A refresh token used after its successor was issued **revokes the whole family**, with only a
    10-second grace that issues no new cookie. The parent captures the cookie and the long assistant
    subprocess is given a copy, so once the child renews, the parent's copy is spent -- and the
    parent's next renewal would kill the session for every check after it. That is strictly worse
    than the 401 this whole mechanism exists to avoid, which is why the child hands back what it
    ends up holding.
    """

    def test_the_child_hands_back_the_token_it_ended_with(self):
        a, wire = exitmod.Api("https://example", "https://example-ui", "sess-1", refresh="ref-1"), \
            _Wire(UNAUTH, renewed(), OK)
        exitmod.urllib.request.urlopen = wire
        self.addCleanup(setattr, exitmod.urllib.request, "urlopen", exitmod.urllib.request.urlopen)
        a.call("GET", "/v1/me")
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "refresh"
            exitmod.os.environ["OAF_SESSION_REFRESH_OUT"] = str(out)
            self.addCleanup(exitmod.os.environ.pop, "OAF_SESSION_REFRESH_OUT", None)
            exitmod._hand_back(a)
            self.assertTrue(out.exists(), "the child wrote nothing back")
            self.assertEqual(out.read_text(), "ref-2", "the child handed back a token it no longer holds")
            self.assertEqual(out.stat().st_mode & 0o777, 0o600, "the handback file is not 0600")

    def test_a_child_that_never_renewed_hands_nothing_back(self):
        """Nothing to hand back, and the parent's own token is still current -- leave it alone."""
        a = exitmod.Api("https://example", "https://example-ui", "sess-1", refresh="ref-1")
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "refresh"
            exitmod.os.environ["OAF_SESSION_REFRESH_OUT"] = str(out)
            self.addCleanup(exitmod.os.environ.pop, "OAF_SESSION_REFRESH_OUT", None)
            exitmod._hand_back(a)
            self.assertFalse(out.exists(), "a child that renewed nothing must write nothing")

    def test_the_handback_is_wired_into_the_parent_and_the_child(self):
        """The mechanism is only worth anything if both halves are actually connected."""
        parent = (ROOT / "tests/integration/test_phase3_exit.py").read_text(encoding="utf-8")
        self.assertIn("OAF_SESSION_REFRESH_OUT", parent, "the parent passes the child no handback path")
        self.assertIn("p.refresh_token = handed", parent, "the parent never reads the handback")
        child = (ROOT / "tests/exit/assistant/run_assistant_exit.py").read_text(encoding="utf-8")
        self.assertIn("atexit.register(_hand_back", child, "the child hands back on no exit path")

    def test_the_parent_removes_the_handback_file_and_its_directory(self):
        parent = (ROOT / "tests/integration/test_phase3_exit.py").read_text(encoding="utf-8")
        self.assertIn("os.rmdir(path)", parent, "the handback directory is left behind")


class TheChildsBoundSitsInsideTheSuites(unittest.TestCase):
    """A bound longer than the one containing it can never fire, so the slow thing never reports.

    Measured: the child was bounded at 3600s inside a suite bounded at 2400s. A run whose three-agent
    build was still going at 30 minutes was killed with the suite, its captured output went with it,
    and `check_lines.py` found no junit record and called every line NOT RUN. The run therefore said
    nothing at all about what had been slow, which is the one thing it needed to say.
    """

    def test_the_child_is_bounded_below_the_suites_budget(self):
        text = (ROOT / "tests/integration/test_phase3_exit.py").read_text(encoding="utf-8")
        self.assertNotIn("timeout=3600", text,
                         "the child is bounded by a constant again, not by the suite's budget")
        self.assertIn('int(os.environ.get("OAF_P3_TIMEOUT_S"', text)
        self.assertIn("budget - 300", text, "no margin left for the suite to report the child's output")

    def test_a_child_that_overruns_is_reported_not_swallowed(self):
        text = (ROOT / "tests/integration/test_phase3_exit.py").read_text(encoding="utf-8")
        self.assertIn("subprocess.TimeoutExpired", text, "an overrunning child is not caught")
        self.assertIn("did not finish within", text, "the overrun does not name its own bound")
        self.assertIn("raise OAF_P3_TIMEOUT_S", text, "the message does not say how to give it more time")


class AHangMustDiagnoseItself(unittest.TestCase):
    """A 58-minute wedge in this lane was investigated through container logs and `docker inspect`,
    and then the stack was torn down -- which destroyed the one thing that would have answered it in
    a single call. `GET /v1/runs/<parent>/events` carries `run.child.started` with a `child_run_id`:
    present means the child exists and did not resolve, absent means it was never created and the
    parent is waiting for input nothing will send. Two different problems, one API call apart.
    """

    def test_the_child_names_its_conversation_and_run(self):
        child = (ROOT / "tests/exit/assistant/run_assistant_exit.py").read_text(encoding="utf-8")
        self.assertIn("def announce(", child, "the child names no ids, so a hang leaves nothing to ask about")
        self.assertIn("conversation {cid} run {run_id", child)
        self.assertIn("announce(person, conv[\"id\"]", child, "announce is defined but never called")

    def test_the_parent_explains_the_runs_the_child_named(self):
        parent = (ROOT / "tests/integration/test_phase3_exit.py").read_text(encoding="utf-8")
        self.assertIn("_explain(p, rid)", parent, "the overrun path explains nothing")
        self.assertIn('re.findall(r"run_[0-9a-z]{20,}"', parent, "no run ids are scraped from the output")

    def test_explain_walks_children_and_prints_no_payload(self):
        """The helper this leans on must stay child-walking and payload-free."""
        p4text = (ROOT / "tests/integration/test_phase4_workflows.py").read_text(encoding="utf-8")
        self.assertIn("child_run_id", p4text, "_explain no longer follows children")
        self.assertIn("an event payload carries no credential", p4text,
                      "_explain's payload restraint is no longer stated")


class TheseControlsActuallyRan(unittest.TestCase):
    """The negative control for this file: it must not be able to skip itself into a pass."""

    def test_the_modules_under_test_were_really_loaded(self):
        self.assertTrue(hasattr(p4, "Platform"), "the phase 4 module did not load")
        self.assertTrue(hasattr(exitmod, "Api"), "the assistant exit script did not load")
        self.assertTrue(callable(getattr(p4.Platform, "_renew", None)), "Platform has no _renew")


class TheCommentThatWasTheDefect(unittest.TestCase):
    def test_the_false_assumption_is_no_longer_stated_as_current(self):
        """"It expires in 15 minutes; the suite is shorter" was the defect, written as a belief.

        Quoting it as history is right -- the next reader should know what was believed and why it
        was wrong -- so this does not ban the words. It bans them being stated as true: wherever the
        sentence appears, the text just before it must mark it as past.
        """
        text = (ROOT / "e2e/phase4/test_phase4_setup.py").read_text(encoding="utf-8")
        phrase = "the suite is shorter"
        at = text.find(phrase)
        while at != -1:
            before = text[max(0, at - 160):at]
            self.assertIn("used to read", before,
                          f"{phrase!r} at offset {at} is stated as current, not as history")
            at = text.find(phrase, at + 1)

    def test_no_flat_fifteen_minute_claim_survives_anywhere_in_the_setup(self):
        """The wider class of the same mistake, found in the same file at a second place.

        15 is `access_token_minutes`'s default and its maximum, never a fixed value: an installation
        may set it to 1. Any sentence that states a flat 15-minute life is wrong even where nothing
        currently breaks, so the file must name the setting wherever it names the number.
        """
        text = (ROOT / "e2e/phase4/test_phase4_setup.py").read_text(encoding="utf-8")
        for claim in ("lasts 15 minutes", "expires in 15 minutes", "for 15 minutes"):
            at = text.find(claim)
            while at != -1:
                near = text[max(0, at - 240):at + 240]
                # Allowed two ways: the setting is named beside the number, or the sentence is
                # quoted as something that used to be believed (which the fix's comment does).
                self.assertTrue("access_token_minutes" in near or "used to read" in near,
                                f"{claim!r} at offset {at} states a flat lifetime without naming "
                                f"the setting or marking itself as history")
                at = text.find(claim, at + 1)

    def test_the_setup_hands_the_refresh_token_over(self):
        text = (ROOT / "e2e/phase4/test_phase4_setup.py").read_text(encoding="utf-8")
        self.assertIn('handoff["refresh_token"]', text)
        self.assertIn("__Secure-oaf_refresh", text)


if __name__ == "__main__":
    unittest.main()


class TidyingMustNotHideADefect(unittest.TestCase):
    """`settle` leaves no run occupying the driver, and refuses to do it quietly over a dead box.

    A run left non-terminal starves everything queued behind it, which is how a later check comes to
    sit at `queued -> input.received -> (nothing)` (OpenAgenticFramework#420). Cancelling is the
    hygiene. But oaf-engines#35 is a box that exits 70 on `run.inputs_not_read` and may leave its run
    non-terminal, and a cancel would turn this suite green while that fault stayed — so the dead-box
    case is raised, not tidied away.
    """

    def source(self) -> str:
        return (ROOT / "tests/integration/test_phase3_exit.py").read_text(encoding="utf-8")

    def test_the_package_tool_check_settles_its_run(self):
        text = self.source()
        self.assertIn("settle(platform, run_id)", text,
                      "the package-tool check still leaves its run occupying the driver")

    def test_settle_looks_at_the_boxes_before_cancelling(self):
        text = self.source()
        at_boxes = text.index("dead = [(n, s) for n, s in boxes")
        at_cancel = text.index('p.api("POST", f"/v1/runs/{run_id}/cancel"')
        self.assertLess(at_boxes, at_cancel,
                        "settle cancels before looking at the boxes, so a dead box goes unreported")

    def test_a_dead_box_under_a_live_run_is_raised_not_printed(self):
        text = self.source()
        self.assertIn("assert not dead,", text, "a dead box under a non-terminal run is not asserted")
        self.assertIn("oaf-engines#35", text, "the assertion does not name what it is evidence of")

    def test_the_three_agent_check_lists_standing_boxes_first(self):
        """Inside the check's own body, not merely somewhere in the file.

        My first version of this compared against the first `run_assistant_exit.py` in the file,
        which is in its module docstring 500 lines earlier — so it failed on correct code. A
        position assertion has to be anchored to the region it is about.
        """
        text = self.source()
        start = text.index("def test_assistant_builds_the_three_sample_agents(")
        body = text[start:text.index("\ndef ", start + 1)]
        at_list = body.index("boxes up before the three-agent check")
        at_launch = body.index("subprocess.run([sys.executable")
        self.assertLess(at_list, at_launch, "the boxes are listed after the child is launched")


class TheRevokedCheckAssertsTheContract(unittest.TestCase):
    """oaf-runner#89: one `M05.request_token_refresh` per connection per run is the contract; one
    call at the token endpoint is one branch's mechanism.

    `refreshed` retries once (a provider call, two upstream 401s); `failed` and `already_asked`
    answer 409 with none. The check asserted `== 1` and failed on a run where every contract fact
    held, because it measured the mechanism.
    """

    def source(self) -> str:
        return (ROOT / "tests/integration/test_phase3_exit.py").read_text(encoding="utf-8")

    def test_the_refresh_count_is_bounded_not_pinned(self):
        text = self.source()
        self.assertNotIn('refreshed"] - before["refreshed"] == 1', text,
                         "the check still pins the provider-call count of one branch")
        self.assertIn("assert refreshes <= 1", text, "the per-run budget is no longer asserted")

    def test_the_branch_that_happened_is_reported(self):
        text = self.source()
        self.assertIn("refresh(es) and", text, "the run does not say which branch it took")


class TheChildWatchesRunStatus(unittest.TestCase):
    """A run that has failed can never publish, and waiting out the bound hides why.

    `run.run.failed` with `reason=box_exited` was in the trail while the harness waited 1200 s for a
    publish — so the platform answered in seconds and the harness asked the wrong question. A
    **succeeded** run is ordinary between turns and must not trip this.
    """

    def source(self) -> str:
        return (ROOT / "tests/exit/assistant/run_assistant_exit.py").read_text(encoding="utf-8")

    def body(self) -> str:
        """``converse``'s own body, so a match cannot come from another function or the module
        docstring -- which is 500 lines up and has burned this suite before."""
        text = self.source()
        at = text.index("def converse(")
        return text[at:text.index("\ndef ", at + 1)]

    def test_the_build_loop_reads_the_runs_status(self):
        self.assertIn('call("GET", f"/v1/runs/{current}")', self.body(),
                      "the build loop never reads the run's status")

    def test_the_terminal_check_actually_raises(self):
        """Tied to the ``raise``, not merely to the tuple: an inert state check proves nothing.

        The reviewed version matched the tuple anywhere in the file, so a commented-out or dead
        check would have satisfied it.
        """
        body = self.body()
        at = body.index('("failed", "cancelled", "timed_out")')
        after = body[at:at + 700]
        self.assertIn("raise RuntimeError", after,
                      "the terminal-state check does not lead to a raise")

    def test_a_succeeded_run_does_not_abort_the_wait(self):
        body = self.body()
        self.assertIn('("failed", "cancelled", "timed_out")', body,
                      "the abort does not name the terminal states it acts on")
        self.assertNotIn("state in TERMINAL:", body,
                         "a succeeded run between turns would abort the build")

    def test_a_publish_is_read_before_the_runs_status(self):
        """A publish that already happened must win over a run that has since failed.

        The conversation's ``run_id`` is whichever run is current, not necessarily the turn that
        published, so reading the run first can abort on finished work.
        """
        body = self.body()
        self.assertLess(body.index("built_agent(person, cid)"),
                        body.index('"/v1/assistant/conversations/{cid}"'),
                        "the run's status is read before the published agent")

    def test_the_abort_does_not_overclaim_which_run_it_saw(self):
        """It says "the run this conversation is on", because that is all the id establishes."""
        body = self.body()
        self.assertIn("the run this conversation is on", body)
        self.assertNotIn("no publish was ever coming", body,
                         "the message claims more than the run id establishes")


class TheHarnessAnswersEveryKindOfApproval(unittest.TestCase):
    """A write/act call parks the run and asks a person; the harness must answer that too.

    `assistant_change` was enough by accident. An assistant run could not be put waiting at all
    (oaf-orchestrator#127), so a `tool_approval` question was never reached. With #129 the run does
    park: measured one `tool_approval` open, the run `waiting`, and nothing in the harness looking
    for it -- so the run sat until its bound expired and the failure read as a timeout.
    """

    def body(self) -> str:
        text = (ROOT / "tests/exit/assistant/run_assistant_exit.py").read_text(encoding="utf-8")
        at = text.index("def converse(")
        return text[at : text.index("\ndef ", at + 1)]

    def test_both_kinds_are_asked_for(self):
        body = self.body()
        self.assertIn('"assistant_change", "tool_approval"', body,
                      "the approval loop does not ask for both kinds")

    def test_the_kinds_are_iterated_not_hard_coded_into_one_query(self):
        """One query per kind, so adding a kind is one list entry rather than a second block."""
        body = self.body()
        self.assertIn('f"/v1/pending-actions?kind={kind}&status=open"', body)
        self.assertNotIn("?kind=assistant_change&status=open", body,
                         "the single-kind query is still there")

    def test_an_unanswered_action_is_what_gets_approved(self):
        body = self.body()
        at = body.index('"assistant_change", "tool_approval"')
        after = body[at : at + 600]
        self.assertIn('action.get("answered_at") is None', after)
        self.assertIn("/approve", after)
