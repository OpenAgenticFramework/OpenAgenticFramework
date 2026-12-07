# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for slice 2's GitHub stub, tests/fixtures/github-stub/stub.py (S18). Run from the
repository root:

    python3 -I -m unittest discover -s tests -v

The stub is a test device whose counter is evidence: the E2E reads it to show the token reached
the forge, in the right form for each surface, from the broker and nothing else. So a stub that
answered without the token, or took the token in the other surface's form, would let the E2E pass
for a reason other than its name. Two layers:

* ``Wrapper`` -- the token check, the routing and the counters, against a stand-in forge that
  records what reached it. Always runs.
* ``WithTheKernelFake`` -- the stub around the kernel's real ``FakeGitHub`` with a real ``git``:
  clone, push, a pull request, and the forge's own refusals. Runs when the fake can be loaded
  (``OAF_FAKE_GITHUB_PATH`` names oaf-kernel's ``src/oaf_kernel/testing/fake_github.py``, or
  ``oaf_kernel`` is installed) and ``git`` is on ``PATH``; otherwise it is reported skipped with the
  reason, never passed.
"""

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

STUB = Path(__file__).resolve().parent / "fixtures" / "github-stub" / "stub.py"
_spec = importlib.util.spec_from_file_location("github_stub", STUB)
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)

TOKEN = "ghp-PLANTED-slice2"
DRIVER_TOKEN = "ghp-PLANTED-driver"
DRIVER_BEARER = f"Bearer {DRIVER_TOKEN}"
BASIC = "Basic " + base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
BEARER = f"Bearer {TOKEN}"


class _Response:
    def __init__(self, status: int, body: bytes = b"", headers: tuple = ()):
        self.status, self.body, self.headers = status, body, headers


class StandIn:
    """Records every request that reached the forge; answers 200 with a small JSON body."""

    root = "/nonexistent"

    def __init__(self):
        self.seen: list[tuple[str, str, bytes]] = []

    def handle(self, method, target, headers, body=b""):
        self.seen.append((method, target, body))
        return _Response(200, b'{"ok": true}', (("content-type", "application/json"),))


def _start(fake, token: str = TOKEN, **kw) -> tuple[str, "stub.Counts", object]:
    server, counts = stub.serve("127.0.0.1", 0, token, fake, quiet=True, **kw)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"127.0.0.1:{server.server_address[1]}", counts, (server, thread)


def _stop(handle) -> None:
    server, thread = handle
    server.shutdown()
    server.server_close()
    thread.join(5)


def _call(base: str, method: str, path: str, auth: str | None = None, body: bytes | None = None,
          scheme: str = "http", context=None) -> tuple[int, bytes]:
    req = urllib.request.Request(f"{scheme}://{base}{path}", data=body, method=method)
    if auth is not None:
        req.add_header("Authorization", auth)
    try:
        with urllib.request.urlopen(req, timeout=10, context=context) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.fake = StandIn()
        self.base, self.counts, handle = _start(self.fake)
        self.addCleanup(_stop, handle)

    def test_each_surface_takes_only_its_own_form_of_the_token(self):
        cases = [
            ("GET", "/repos/acme/demo/pulls?head=acme:x&state=open", "api_pulls_list", BEARER),
            ("POST", "/repos/acme/demo/pulls", "api_pulls_create", BEARER),
            ("GET", "/repos/acme/demo", "api_repo", BEARER),
            ("GET", "/acme/demo.git/info/refs?service=git-upload-pack", "git_info_refs", BASIC),
            ("POST", "/acme/demo.git/git-upload-pack", "git_upload_pack", BASIC),
            ("POST", "/acme/demo.git/git-receive-pack", "git_receive_pack", BASIC),
        ]
        wrong = ["", f"token {TOKEN}", TOKEN, "Bearer ghp-WRONG", f"Bearer {TOKEN} ",
                 "Basic " + base64.b64encode(f"x-access-token:{TOKEN}x".encode()).decode(),
                 "Basic " + base64.b64encode(f"oauth2:{TOKEN}".encode()).decode()]
        for method, path, route, right in cases:
            other = BASIC if right == BEARER else BEARER
            for auth in [*wrong, other]:
                with self.subTest(route=route, auth=auth[:12]):
                    before = len(self.fake.seen)
                    self.assertEqual(_call(self.base, method, path, auth or None, b"" if method == "POST" else None)[0], 401)
                    self.assertEqual(len(self.fake.seen), before, "a refused request reached the forge")
            self.assertEqual(_call(self.base, method, path, right, b"x" if method == "POST" else None)[0], 200)
        snap = self.counts.snapshot()
        for _, _, route, _ in cases:
            self.assertEqual(snap["authorized"][route], 1, (route, snap))
            self.assertEqual(snap["refused"][route], len(wrong) + 1, (route, snap))
        self.assertEqual(len(self.fake.seen), len(cases))

    def test_a_git_refusal_asks_for_basic_like_github(self):
        req = urllib.request.Request(f"http://{self.base}/acme/demo.git/info/refs?service=git-upload-pack")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(caught.exception.code, 401)
        self.assertEqual(caught.exception.headers["WWW-Authenticate"], 'Basic realm="GitHub"')

    def test_an_api_path_outside_the_subset_is_counted_as_other_api(self):
        status, _ = _call(self.base, "PATCH", "/repos/acme/demo/git/refs/heads/main", BEARER, b"{}")
        self.assertEqual(status, 200)  # the stand-in answers; the real fake answers 404
        self.assertEqual(self.counts.snapshot()["authorized"]["api_other"], 1)

    def test_the_counter_needs_no_token_and_never_repeats_it(self):
        _call(self.base, "GET", "/repos/acme/demo", BEARER)
        status, body = _call(self.base, "GET", "/stub/requests")
        self.assertEqual(status, 200)
        snap = json.loads(body)
        self.assertEqual(set(snap), {"authorized", "driver", "refused", "echoed"})
        self.assertEqual(set(snap["authorized"]), set(stub.ROUTES))
        self.assertNotIn(TOKEN, body.decode())
        self.assertNotIn(BASIC.split()[1], body.decode())

    def test_the_body_reaches_the_forge_whole_chunked_or_not(self):
        payload = b"0" * 70_000
        _call(self.base, "POST", "/acme/demo.git/git-receive-pack", BASIC, payload)
        self.assertEqual(self.fake.seen[-1][2], payload)
        # Chunked, the way git sends a push above http.postBuffer.
        import http.client
        host, port = self.base.split(":")
        conn = http.client.HTTPConnection(host, int(port), timeout=10)
        conn.putrequest("POST", "/acme/demo.git/git-receive-pack")
        conn.putheader("Authorization", BASIC)
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        for piece in (b"abc", b"defgh", b""):
            conn.send(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()
        self.assertEqual(self.fake.seen[-1][2], b"abcdefgh")

    def test_it_will_not_start_without_a_token_or_with_half_a_tls_pair(self):
        with self.assertRaises(ValueError):
            stub.serve("127.0.0.1", 0, "", StandIn())
        with self.assertRaises(ValueError):
            stub.serve("127.0.0.1", 0, TOKEN, StandIn(), cert="/x.pem")

    def test_route_of(self):
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo"), ("api_repo", "api"))
        self.assertEqual(stub.route_of("DELETE", "/repos/acme/demo"), ("api_other", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/pulls"), ("api_pulls_list", "api"))
        self.assertEqual(stub.route_of("POST", "/repos/acme/demo/pulls"), ("api_pulls_create", "api"))
        self.assertEqual(stub.route_of("PATCH", "/repos/acme/demo/git/refs/heads/main"), ("api_other", "api"))
        self.assertEqual(stub.route_of("GET", "/acme/demo.git/info/refs"), ("git_info_refs", "git"))
        self.assertEqual(stub.route_of("GET", "/acme/demo.git/HEAD"), ("other", None))
        self.assertEqual(stub.route_of("GET", "/"), ("other", None))
        # Slice 4 (S39).
        self.assertEqual(stub.route_of("GET", "/user"), ("api_user", "api"))
        self.assertEqual(stub.route_of("POST", "/user"), ("api_other", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/pulls/3"), ("api_pull", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/pulls/3/files"), ("api_pull_files", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/pulls/3/reviews"), ("api_reviews_list", "api"))
        self.assertEqual(stub.route_of("POST", "/repos/acme/demo/pulls/3/reviews"), ("api_reviews_create", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/pulls/03"), ("api_other", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/pulls/3/comments"), ("api_other", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/issues/101/events"), ("api_issues", "api"))
        self.assertEqual(stub.route_of("PATCH", "/repos/acme/demo/issues/comments/1"), ("api_issues", "api"))
        self.assertEqual(stub.route_of("GET", "/repos/acme/demo/collaborators/x/permission"),
                         ("api_collaborators", "api"))


class DriverToken(unittest.TestCase):
    """Slice 4 (S39): the driver's own token, counted apart from the box's."""

    def setUp(self):
        self.fake = StandIn()
        server, self.counts = stub.serve("127.0.0.1", 0, TOKEN, self.fake, quiet=True,
                                         driver_token=DRIVER_TOKEN)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.base = f"127.0.0.1:{server.server_address[1]}"
        self.addCleanup(_stop, (server, thread))

    def test_the_driver_token_is_counted_as_the_drivers_and_never_as_the_boxs(self):
        self.assertEqual(_call(self.base, "GET", "/repos/acme/demo", DRIVER_BEARER)[0], 200)
        self.assertEqual(_call(self.base, "GET", "/repos/acme/demo", BEARER)[0], 200)
        snap = self.counts.snapshot()
        self.assertEqual((snap["driver"]["api_repo"], snap["authorized"]["api_repo"]), (1, 1))

    def test_the_driver_token_is_refused_on_the_git_surface(self):
        basic = "Basic " + base64.b64encode(f"x-access-token:{DRIVER_TOKEN}".encode()).decode()
        for auth in (DRIVER_BEARER, basic):
            self.assertEqual(_call(self.base, "GET", "/acme/demo.git/info/refs?service=git-upload-pack", auth)[0], 401)
        self.assertEqual(self.counts.snapshot()["refused"]["git_info_refs"], 2)
        self.assertEqual(self.fake.seen, [])

    def test_the_two_tokens_must_differ(self):
        with self.assertRaises(ValueError):
            stub.serve("127.0.0.1", 0, TOKEN, StandIn(), driver_token=TOKEN)

    def test_collaborators_parse_strictly(self):
        self.assertEqual(stub.parse_collaborators("a:write, b:read,"), {"a": "write", "b": "read"})
        for bad in ("a", "a:owner", ":write"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                stub.parse_collaborators(bad)


def _load_kernel_fake():
    path = os.environ.get("OAF_FAKE_GITHUB_PATH")
    try:
        return stub.load_fake_github(path), None
    except (RuntimeError, OSError, SyntaxError) as exc:
        return None, f"the kernel's FakeGitHub is not loadable here ({exc}); set OAF_FAKE_GITHUB_PATH"


FAKE_MODULE, WHY_NOT = _load_kernel_fake()
if FAKE_MODULE is not None and shutil.which("git") is None:
    FAKE_MODULE, WHY_NOT = None, "git is not on PATH"


@unittest.skipIf(FAKE_MODULE is None, WHY_NOT or "")
class WithTheKernelFake(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="github-stub-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = stub.seeded_fake(FAKE_MODULE, TOKEN, self.tmp / "forge")
        self.base, self.counts, handle = _start(self.fake)
        self.addCleanup(_stop, handle)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                    "GIT_COMMITTER_EMAIL": "t@t"}

    def git(self, *args, auth: str = BASIC, cwd=None) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-c", f"http.extraHeader=Authorization: {auth}", *args],
                              cwd=cwd, env=self.env, capture_output=True, text=True, timeout=60)

    def state(self) -> dict:
        return json.loads(_call(self.base, "GET", "/stub/state")[1])

    def test_clone_push_and_a_pull_request_through_the_stub(self):
        work = self.tmp / "work"
        r = self.git("clone", "--depth", "50", "--branch", "main", f"http://{self.base}/acme/demo.git", str(work))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((work / "README.md").is_file())
        main_sha = self.state()["branches"]["main"]
        (work / "HELLO.md").write_text("hello\n")
        subprocess.run(["git", "checkout", "-q", "-b", "oaf/run-abcdefgh"], cwd=work, env=self.env, check=True)
        subprocess.run(["git", "add", "HELLO.md"], cwd=work, env=self.env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "hello"], cwd=work, env=self.env, check=True)
        r = self.git("push", "origin", "oaf/run-abcdefgh", cwd=work)
        self.assertEqual(r.returncode, 0, r.stderr)
        status, body = _call(self.base, "POST", "/repos/acme/demo/pulls", BEARER, json.dumps(
            {"title": "Add HELLO.md", "head": "acme:oaf/run-abcdefgh", "base": "main"}).encode())
        self.assertEqual(status, 201, body)
        st = self.state()
        self.assertEqual(st["branches"]["main"], main_sha)
        (pr,) = st["pulls"]
        self.assertEqual((pr["head"]["ref"], pr["base"]["ref"], pr["state"]), ("oaf/run-abcdefgh", "main", "open"))
        self.assertEqual(pr["files"], [["A", "HELLO.md"]])
        status, body = _call(self.base, "GET", "/repos/acme/demo/pulls?head=acme:oaf/run-abcdefgh&state=open", BEARER)
        self.assertEqual([p["number"] for p in json.loads(body)], [pr["number"]])
        snap = self.counts.snapshot()
        self.assertGreaterEqual(snap["authorized"]["git_receive_pack"], 1)
        self.assertEqual(snap["authorized"]["api_pulls_create"], 1)
        self.assertEqual(sum(snap["refused"].values()), 0, snap)

    def test_a_wrong_token_fails_the_clone_and_is_counted(self):
        wrong = "Basic " + base64.b64encode(b"x-access-token:ghp-WRONG-slice2").decode()
        r = self.git("clone", f"http://{self.base}/acme/demo.git", str(self.tmp / "nope"), auth=wrong)
        # git then asks for a user name (the 401 carries `WWW-Authenticate: Basic`), which prompts
        # are off for, so the clone fails either way; the counter is what shows why.
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "nope" / "README.md").exists())
        snap = self.counts.snapshot()
        self.assertGreaterEqual(snap["refused"]["git_info_refs"], 1)
        self.assertEqual(snap["authorized"]["git_info_refs"], 0)

    def test_the_forge_itself_refuses_a_deletion_and_a_non_fast_forward(self):
        # The broker refuses these first in the E2E; this is the second line, the fake's own
        # receive.denyDeletes and receive.denyNonFastForwards, measured through the stub.
        work = self.tmp / "w2"
        self.assertEqual(self.git("clone", f"http://{self.base}/acme/demo.git", str(work)).returncode, 0)
        before = self.state()["branches"]
        r = self.git("push", "origin", ":refs/heads/main", cwd=work)
        self.assertNotEqual(r.returncode, 0)
        subprocess.run(["git", "commit", "-q", "--amend", "-m", "rewritten"], cwd=work, env=self.env, check=True)
        r = self.git("push", "--force", "origin", "HEAD:refs/heads/main", cwd=work)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.state()["branches"], before)

    def test_another_repository_is_not_found(self):
        status, _ = _call(self.base, "GET", "/repos/acme/other", BEARER)
        self.assertEqual(status, 404)
        r = self.git("clone", f"http://{self.base}/acme/other.git", str(self.tmp / "o"))
        self.assertNotEqual(r.returncode, 0)

    @unittest.skipIf(shutil.which("openssl") is None, "openssl is not on PATH; the TLS case needs a certificate")
    def test_tls_with_a_certificate_for_both_github_names(self):
        import ssl
        key, cert = self.tmp / "k.pem", self.tmp / "c.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=github-stub", "-addext",
                        "subjectAltName=DNS:api.github.com,DNS:github.com,IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        base, _, handle = _start(self.fake, cert=str(cert), key=str(key))
        self.addCleanup(_stop, handle)
        context = ssl.create_default_context(cafile=str(cert))
        status, body = _call(base, "GET", "/repos/acme/demo", BEARER, scheme="https", context=context)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["full_name"], "acme/demo")
        with self.assertRaises(urllib.error.URLError):
            _call(base, "GET", "/repos/acme/demo", BEARER, scheme="https",
                  context=ssl.create_default_context())


@unittest.skipIf(FAKE_MODULE is None, WHY_NOT or "")
class IssueSurface(unittest.TestCase):
    """Slice 4 (S39): what the factory driver reads and writes, through the stub around the
    kernel's fake, and read by the driver's own GitHub client (factory/driver/clients.py)."""

    def setUp(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from factory.driver.clients import GitHub
        self.tmp = Path(tempfile.mkdtemp(prefix="github-stub-issues-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = stub.seeded_fake(FAKE_MODULE, TOKEN, self.tmp / "forge", DRIVER_TOKEN)
        self.issues = stub.Issues(self.fake, stub.REPOSITORY, {"maint": "write", "reader": "read"})
        server, self.counts = stub.serve("127.0.0.1", 0, TOKEN, self.fake, quiet=True,
                                         issues=self.issues, driver_token=DRIVER_TOKEN)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(_stop, (server, thread))
        self.base = f"127.0.0.1:{server.server_address[1]}"
        self.gh = GitHub(f"http://{self.base}", DRIVER_TOKEN, stub.REPOSITORY, 10)

    def control(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        status, raw = _call(self.base, method, path, None, None if body is None else json.dumps(body).encode())
        return status, json.loads(raw)

    def test_an_issue_labelled_by_a_maintainer_is_listed_with_its_event(self):
        status, made = self.control("POST", "/stub/issues", {"title": "Add HELLO.md", "body": "b", "author": "someone"})
        self.assertEqual(status, 201)
        number = made["number"]
        self.assertEqual(number, stub.FIRST_ISSUE)
        self.assertEqual(self.gh.open_issues_labelled("oaf:build"), [])
        self.assertEqual(self.control("POST", f"/stub/issues/{number}/labels", {"label": "oaf:build", "actor": "maint"})[0], 200)
        (issue,) = self.gh.open_issues_labelled("oaf:build")
        self.assertEqual((issue["number"], issue["title"], issue["labels"]), (number, "Add HELLO.md", [{"name": "oaf:build"}]))
        self.assertNotIn("pull_request", issue)
        (event,) = self.gh.issue_events(number)
        self.assertEqual((event["event"], event["actor"]["login"], event["label"]["name"]), ("labeled", "maint", "oaf:build"))
        self.assertEqual(self.gh.permission("maint"), "write")
        self.assertEqual(self.gh.permission("reader"), "read")
        self.assertEqual(self.gh.login(), stub.DRIVER_LOGIN)

    def test_an_unknown_collaborator_is_404_like_github(self):
        from factory.driver.web import HttpError
        with self.assertRaises(HttpError) as caught:
            self.gh.permission("stranger")
        self.assertEqual(caught.exception.status, 404)

    def test_the_drivers_label_swap_and_comments_are_recorded_as_its_own(self):
        number = self.issues.add_issue("t", "b", "someone")
        self.issues.apply_label(number, "oaf:build", "maint")
        cid = self.gh.add_comment(number, "claim v1")
        self.gh.edit_comment(cid, "claim v2")
        self.gh.add_labels(number, ["oaf:building"])
        self.gh.remove_label(number, "oaf:build")
        self.gh.remove_label(number, "oaf:build")  # already absent: 404, which the client accepts
        (comment,) = self.gh.comments(number)
        self.assertEqual((comment["id"], comment["body"], comment["user"]["login"]), (cid, "claim v2", stub.DRIVER_LOGIN))
        events = [(e["event"], e["label"]["name"], e["actor"]["login"]) for e in self.gh.issue_events(number)]
        self.assertEqual(events, [("labeled", "oaf:build", "maint"), ("labeled", "oaf:building", stub.DRIVER_LOGIN),
                                  ("unlabeled", "oaf:build", stub.DRIVER_LOGIN)])
        view = self.control("GET", f"/stub/issues/{number}")[1]
        self.assertEqual(view["labels"], ["oaf:building"])
        # The control view uses the API's shapes, which the factory E2E reads.
        self.assertEqual(view["events"], self.gh.issue_events(number))
        self.assertEqual(view["comments"], self.gh.comments(number))
        snap = self.counts.snapshot()
        self.assertGreaterEqual(snap["driver"]["api_issues"], 7)
        self.assertEqual(snap["authorized"]["api_issues"], 0)

    def test_every_page_is_followed_through_the_link_header(self):
        number = self.issues.add_issue("t", "b", "someone")
        for i in range(130):  # two pages at the client's per_page=100
            self.issues.apply_label(number, f"l{i}", "maint")
        self.assertEqual(len(self.gh.issue_events(number)), 130)
        status, raw = _call(self.base, "GET", f"/repos/acme/demo/issues/{number}/events?per_page=100", DRIVER_BEARER)
        self.assertEqual(len(json.loads(raw)), 100)
        req = urllib.request.Request(f"http://{self.base}/repos/acme/demo/issues/{number}/events?per_page=100")
        req.add_header("Authorization", DRIVER_BEARER)
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertIn(f'<http://{self.base}/repos/acme/demo/issues/{number}/events?', resp.headers["Link"])
            self.assertIn('page=2', resp.headers["Link"])

    def test_a_pull_request_reads_back_with_its_repositories(self):
        number = self.fake.add_pull_request(stub.REPOSITORY, author="oaf-fake-bot")
        pr = self.gh.pull_request(number)
        self.assertEqual((pr["head"]["repo"]["full_name"], pr["base"]["repo"]["full_name"], pr["state"]),
                         (stub.REPOSITORY, stub.REPOSITORY, "open"))
        status, raw = _call(self.base, "GET", "/stub/pulls/999/reviews")
        self.assertEqual(status, 404)
        self.assertEqual(self.control("GET", f"/stub/pulls/{number}/reviews"), (200, []))

    def test_the_box_token_reaches_reviews_and_the_driver_token_is_counted_apart(self):
        number = self.fake.add_pull_request(stub.REPOSITORY, author="oaf-fake-bot")
        status, raw = _call(self.base, "POST", f"/repos/acme/demo/pulls/{number}/reviews", BEARER,
                            json.dumps({"event": "COMMENT", "body": "Verdict: comment"}).encode())
        self.assertEqual(status, 200, raw)
        (review,) = self.control("GET", f"/stub/pulls/{number}/reviews")[1]
        self.assertEqual((review["state"], review["user"]["login"]), ("COMMENTED", "oaf-fake-bot"))
        snap = self.counts.snapshot()
        self.assertEqual((snap["authorized"]["api_reviews_create"], snap["driver"]["api_reviews_create"]), (1, 0))

    def test_controls_refuse_what_they_cannot_read(self):
        self.assertEqual(self.control("POST", "/stub/issues", {"title": "", "author": "a"})[0], 422)
        self.assertEqual(self.control("POST", "/stub/issues/999/labels", {"label": "x", "actor": "a"})[0], 404)
        self.assertEqual(self.control("GET", "/stub/issues/999")[0], 404)


if __name__ == "__main__":
    unittest.main()


CLIENT_ID, CLIENT_SECRET = "oaf-e2e-oauth-client", "oauth-PLANTED-client-secret"


def _form(**fields: str) -> bytes:
    return urllib.parse.urlencode(fields).encode()


class OAuthProvider(unittest.TestCase):
    """Phase 3 (oaf-runner#5 item 1): the ``github_oauth`` provider the revoked-connection check
    needs. Its counters are the check's evidence that the broker asked for exactly one refresh, so
    each must move only for what its name says."""

    def setUp(self):
        self.fake = StandIn()
        self.oauth = stub.OAuth(CLIENT_ID, CLIENT_SECRET)
        self.base, self.counts, handle = _start(self.fake, oauth=self.oauth)
        self.addCleanup(_stop, handle)

    def _token(self, **fields: str) -> tuple[int, dict]:
        status, body = _call(self.base, "POST", stub.OAUTH_TOKEN_PATH, None,
                             _form(client_id=CLIENT_ID, client_secret=CLIENT_SECRET, **fields))
        return status, json.loads(body)

    def _oauth(self) -> dict:
        return json.loads(_call(self.base, "GET", "/stub/oauth")[1])

    def test_a_code_exchange_then_a_refresh_rotate_the_tokens(self):
        status, first = self._token(grant_type="authorization_code", code="c1", redirect_uri="x")
        self.assertEqual(status, 200)
        self.assertTrue(first["access_token"].startswith(stub.OAUTH_ACCESS_PREFIX))
        self.assertTrue(first["refresh_token"].startswith(stub.OAUTH_REFRESH_PREFIX))
        self.assertEqual(_call(self.base, "GET", "/user", f"Bearer {first['access_token']}")[0], 200)
        status, second = self._token(grant_type="refresh_token", refresh_token=first["refresh_token"])
        self.assertEqual(status, 200)
        self.assertNotEqual(second["access_token"], first["access_token"])
        # The used refresh token is rotated away.
        self.assertEqual(self._token(grant_type="refresh_token", refresh_token=first["refresh_token"])[0], 400)
        snap = self._oauth()
        self.assertEqual((snap["exchanged"], snap["refreshed"], snap["token_refused"], snap["api_ok"]), (1, 1, 1, 1))
        self.assertEqual(self.fake.seen, [], "an OAuth request reached the forge")

    def test_a_wrong_client_secret_or_an_empty_code_is_refused(self):
        status, body = _call(self.base, "POST", stub.OAUTH_TOKEN_PATH, None,
                             _form(client_id=CLIENT_ID, client_secret="nope", grant_type="authorization_code", code="c"))
        self.assertEqual(status, 401)
        self.assertEqual(self._token(grant_type="authorization_code", code="")[0], 400)
        self.assertEqual(self._token(grant_type="refresh_token", refresh_token="ghr-PLANTED-oauth-x")[0], 400)
        snap = self._oauth()
        self.assertEqual((snap["exchanged"], snap["refreshed"], snap["token_refused"]), (0, 0, 3))
        self.assertNotIn(CLIENT_SECRET.encode(), body)

    def test_after_revoke_every_access_token_earlier_or_later_is_refused(self):
        _, first = self._token(grant_type="authorization_code", code="c1")
        self.assertEqual(_call(self.base, "POST", "/stub/oauth/revoke", None, b"")[0], 200)
        self.assertEqual(_call(self.base, "GET", "/user", f"Bearer {first['access_token']}")[0], 401)
        status, second = self._token(grant_type="refresh_token", refresh_token=first["refresh_token"])
        self.assertEqual(status, 200, "the token endpoint still mints after a revoke")
        self.assertEqual(_call(self.base, "GET", "/user", f"Bearer {second['access_token']}")[0], 401)
        snap = self._oauth()
        self.assertEqual((snap["api_ok"], snap["api_refused"], snap["revoked"]), (0, 2, True))
        self.assertNotIn(first["access_token"], json.dumps(snap))

    def test_an_unknown_oauth_shaped_token_and_the_box_token_are_not_the_providers(self):
        self.assertEqual(_call(self.base, "GET", "/user", "Bearer gho-PLANTED-oauth-never-issued")[0], 401)
        self.assertEqual(_call(self.base, "GET", "/user", BEARER)[0], 200)  # the stand-in forge answers
        snap = self._oauth()
        self.assertEqual((snap["api_ok"], snap["api_refused"]), (0, 0))

    def test_no_provider_without_both_client_values(self):
        for args in (("", CLIENT_SECRET), (CLIENT_ID, "")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                stub.OAuth(*args)
        base, _, handle = _start(StandIn())
        self.addCleanup(_stop, handle)
        # Without a provider nothing mints: the token path is just another request to the forge.
        _, body = _call(base, "POST", stub.OAUTH_TOKEN_PATH, None,
                        _form(client_id=CLIENT_ID, client_secret=CLIENT_SECRET, grant_type="authorization_code", code="c"))
        self.assertNotIn(b"access_token", body)


class EchoMode(unittest.TestCase):
    """Phase 3 (oaf-runner#5 item 2): an upstream that echoes the credential it was sent. The
    end-to-end check is worthless unless the echo really carries the token, so that is pinned here."""

    def setUp(self):
        self.fake = StandIn()
        self.base, self.counts, handle = _start(self.fake, driver_token=DRIVER_TOKEN)
        self.addCleanup(_stop, handle)

    def _echo(self, on: object) -> int:
        return _call(self.base, "POST", "/stub/echo", None, json.dumps({"on": on}).encode())[0]

    def test_the_box_tokens_api_answers_carry_the_token_while_on(self):
        self.assertEqual(self._echo(True), 200)
        status, body = _call(self.base, "GET", "/repos/acme/demo/pulls?state=open", BEARER)
        self.assertEqual(status, 400)
        self.assertIn(TOKEN.encode(), body)
        self.assertEqual(self.fake.seen, [], "an echoed request reached the forge")
        # git and the driver are not echoed.
        self.assertEqual(_call(self.base, "GET", "/acme/demo.git/info/refs?service=git-upload-pack", BASIC)[0], 200)
        self.assertEqual(_call(self.base, "GET", "/repos/acme/demo", DRIVER_BEARER)[0], 200)
        snap = json.loads(_call(self.base, "GET", "/stub/requests")[1])
        self.assertEqual(snap["echoed"], 1)
        self.assertEqual(snap["authorized"]["api_pulls_list"], 1)
        self.assertEqual(self._echo(False), 200)
        self.assertEqual(_call(self.base, "GET", "/repos/acme/demo", BEARER)[0], 200)

    def test_a_refused_token_is_never_echoed_and_the_control_wants_a_boolean(self):
        self._echo(True)
        status, body = _call(self.base, "GET", "/repos/acme/demo", "Bearer ghp-WRONG")
        self.assertEqual(status, 401)
        self.assertNotIn(b"ghp-WRONG", body)
        self.assertEqual(self._echo("yes"), 400)
        self.assertEqual(json.loads(_call(self.base, "GET", "/stub/requests")[1])["echoed"], 0)
