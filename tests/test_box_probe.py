# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the repo slice E2E's box probe, e2e/repo_slice/box_probe.py (S18). Run from the
repository root:

    python3 -I -m unittest discover -s tests -v

The probe's scan is the check that no secret reached the box, and a scan whose failure mode is
silence is indistinguishable from a clean box. So these run the scan's own source, here, over
planted forms -- in a file, across a read-chunk boundary, in a nested directory and in a child
process's environment -- and require it to find each one; and hold the list of forms to what the
plan names. The engine-side operations need a container engine and run in the E2E, not here.
"""

import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from argparse import Namespace
from pathlib import Path

PROBE = Path(__file__).resolve().parents[1] / "e2e" / "repo_slice" / "box_probe.py"
_spec = importlib.util.spec_from_file_location("box_probe", PROBE)
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

TOKEN = "ghp-PLANTED-slice2"
KEY = "sk-PLANTED-slice"
BASIC_B64 = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()


class Forms(unittest.TestCase):
    def test_the_plans_named_forms_are_all_there(self):
        values = set(probe.forms().values())
        for want in (TOKEN, KEY, BASIC_B64, f"Basic {BASIC_B64}", base64.b64encode(TOKEN.encode()).decode(),
                     f"Bearer {TOKEN}", TOKEN.encode().hex(), base64.urlsafe_b64encode(TOKEN.encode()).decode().rstrip("=")):
            with self.subTest(want=want[:12]):
                self.assertTrue(any(want in v or v in want and len(v) >= 8 for v in values), want)

    def test_encoded_forms_matches_the_brokers_list_for_a_known_value(self):
        # The broker's encoded_forms (oaf-runner broker/rules.py) for this value, computed by hand
        # from its definition: plain, percent (reserved only / every byte, both cases), JSON \\u
        # both cases, hex both cases, and base64 / base64url cores at three offsets.
        got = probe.encoded_forms("ab/c d")
        for want in ("ab/c d", "ab%2Fc%20d", "ab%2Fc+d", "%61%62%2F%63%20%64", "%61%62%2f%63%20%64",
                     "\\u0061\\u0062\\u002f\\u0063\\u0020\\u0064", "6162", "61622f632064", "61622F632064"):
            if len(want) >= 8 or want == "ab/c d":
                self.assertIn(want, got)
        self.assertEqual(got, sorted(set(got), key=lambda f: (-len(f), f)))
        self.assertTrue(all(len(f) >= 8 or f == "ab/c d" for f in got))

    def test_no_label_contains_a_form(self):
        # A label is what an answer carries; it must never carry the secret it names.
        all_forms = probe.forms()
        for label in all_forms:
            for value in all_forms.values():
                self.assertNotIn(value, label)


class Scan(unittest.TestCase):
    """The scan's in-box half (`EXPORT_SOURCE`) run here in a child Python, its output matched by
    the host half (`match_export`) exactly as the probe does with a box."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="probe-scan-"))
        # Cleanups run last-added first: open every mode a test closed, then remove.
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.root)], check=False))
        self.addCleanup(lambda: subprocess.run(["chmod", "-R", "u+rwx", str(self.root)], check=False))
        (self.root / "proc").mkdir()  # an empty /proc stand-in unless a test supplies one
        (self.root / "fs").mkdir()

    def scan(self, must_read=None, allowed=None, **data) -> dict:
        base = {"roots": [str(self.root / "fs")], "skip": [], "proc": str(self.root / "proc")}
        base.update(data)
        return probe.scan_local(base, probe.forms(), must_read, allowed)

    def test_a_clean_tree_reports_nothing_but_was_read(self):
        fs = self.root / "fs"
        (fs / "w" / "repo" / ".git").mkdir(parents=True)
        (fs / "w" / "repo" / ".git" / "config").write_text("[core]\n\tbare = false\n")
        out = self.scan(must_read=[str(fs / "w" / "repo" / ".git" / "config"), str(fs / "nope")])
        self.assertEqual(out["hits"], {})
        self.assertTrue(out["complete"])
        self.assertEqual(out["unexplained"], [])
        self.assertEqual(out["read"], {str(fs / "nope"): False, str(fs / "w" / "repo" / ".git" / "config"): True})
        self.assertEqual(out["counts"]["files"], 1)

    def test_each_planted_form_is_found_where_it_was_planted(self):
        fs = self.root / "fs"
        (fs / "w" / "home").mkdir(parents=True)
        (fs / "run").mkdir()
        (fs / "w" / "home" / ".netrc").write_text(f"machine github.com\n  password Basic {BASIC_B64}\n")
        (fs / "run" / "env").write_text(f"OAF_KEY={KEY}\n")
        # Across the matcher's 1 MiB read boundary: the token's first half ends one chunk.
        big = fs / "big.bin"
        half = len(TOKEN) // 2
        big.write_bytes(b"x" * ((1 << 20) - half) + TOKEN.encode() + b"y" * 100)
        out = self.scan()
        self.assertIn(str(fs / "w" / "home" / ".netrc"), out["hits"]["Basic header of the git route"])
        self.assertIn(str(fs / "w" / "home" / ".netrc"), out["hits"]["base64(x-access-token:token)"])
        self.assertIn(str(fs / "run" / "env"), out["hits"]["model key"])
        self.assertIn(str(big), out["hits"]["github token"])

    def test_skipped_directories_are_not_read(self):
        fs = self.root / "fs"
        (fs / "proc").mkdir(parents=True)
        (fs / "proc" / "x").write_text(TOKEN)
        self.assertEqual(self.scan(skip=[str(fs / "proc")])["hits"], {})
        self.assertIn("github token", self.scan(skip=[])["hits"])

    def test_a_process_environment_holding_the_token_is_found(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                 env={"PLANTED": TOKEN, "PATH": os.environ["PATH"]})
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        out = self.scan(proc="/proc")
        self.assertIn(f"/proc/{child.pid}/environ", out["hits"].get("github token", []))

    def test_what_could_not_be_read_is_reported_and_fails_unless_allowed_by_name(self):
        if os.geteuid() == 0:
            self.skipTest("root reads a mode 000 file; run as an ordinary user")
        fs = self.root / "fs"
        (fs / "locked").write_text("x")
        (fs / "locked").chmod(0)
        (fs / "closed").mkdir()
        (fs / "closed" / "inside").write_text(TOKEN)
        (fs / "closed").chmod(0)
        out = self.scan()
        self.assertEqual(sorted(out["unexplained"]), sorted([str(fs / "locked"), str(fs / "closed")]))
        self.assertTrue(all(not u["allowed"] for u in out["unreadable"]))
        allowed = {str(fs / "locked"): "test", str(fs / "closed"): "test"}
        self.assertEqual(self.scan(allowed=allowed)["unexplained"], [])

    def test_an_unreadable_process_is_reported_with_its_owner_and_a_second_pass_reads_only_it(self):
        # pid 1 here is another user's (root's), whose environ an ordinary user cannot read: the
        # shape of a runner exec inside a box. The report names the owner the probe then reads
        # it again as, and a pass limited to that pid reads nothing else.
        if os.geteuid() == 0:
            self.skipTest("root reads every environ; run as an ordinary user")
        out = self.scan(proc="/proc", pids=["1"], roots=[])
        rows = [u for u in out["unreadable"] if u["path"] == "/proc/1/environ"]
        self.assertEqual(len(rows), 1, out["unreadable"])
        self.assertEqual(rows[0]["owner"], 0)
        self.assertTrue(rows[0]["comm"])
        self.assertEqual(out["unexplained"], ["/proc/1/environ"])
        self.assertEqual(out["counts"]["procs"], 1)  # its cmdline, which anyone may read
        self.assertEqual(out["counts"]["files"], 0)

    def test_a_tmpfs_mount_under_a_skipped_tree_is_walked_and_device_nodes_are_not_read(self):
        fs = self.root / "fs"
        shm = fs / "dev" / "shm"
        shm.mkdir(parents=True)
        (shm / "planted").write_text(TOKEN)
        os.mkfifo(fs / "dev" / "a-fifo")  # a non-regular file: never opened (it would block)
        hidden = fs / "sys" / "firmware"
        hidden.mkdir(parents=True)
        (hidden / "x").write_text(KEY)
        mounts = self.root / "mounts"
        mounts.write_text(f"tmpfs {hidden} tmpfs rw 0 0\nproc {fs / 'sys'} proc rw 0 0\n")
        out = self.scan(skip=[str(fs / "sys")], mounts=str(mounts))
        self.assertIn(str(shm / "planted"), out["hits"]["github token"])
        self.assertIn(str(hidden / "x"), out["hits"]["model key"])
        self.assertEqual(out["unexplained"], [])
        # Without the mount listed, the skipped tree stays skipped.
        mounts.write_text("")
        self.assertNotIn("model key", self.scan(skip=[str(fs / "sys")], mounts=str(mounts))["hits"])

    def test_a_mount_point_that_is_a_file_is_read_or_passed_over_never_an_error(self):
        # Docker masks /proc/kcore and others by mounting /dev/null over them, and lists each as a
        # tmpfs mount: a mount point that is a device node is passed over, a regular file is read.
        fs = self.root / "fs"
        masked = fs / "proc"
        masked.mkdir(parents=True)
        os.mkfifo(masked / "kcore")  # stands for the /dev/null device node
        (masked / "carried").write_text(TOKEN)
        mounts = self.root / "mounts"
        mounts.write_text(f"tmpfs {masked / 'kcore'} tmpfs rw 0 0\ntmpfs {masked / 'carried'} tmpfs rw 0 0\n")
        out = self.scan(skip=[str(masked)], mounts=str(mounts))
        self.assertEqual(out["unreadable"], [])
        self.assertIn(str(masked / "carried"), out["hits"]["github token"])

    def test_nothing_secret_is_sent_into_the_box(self):
        # What the probe sends a run's box for a scan: the export's code and its (empty) data.
        payload = json.dumps({"code": probe.EXPORT_SOURCE, "data": {}}) + probe.BOOT_EXPORT
        for value in probe.forms().values():
            self.assertNotIn(value, payload)

    def test_the_configured_secrets_are_the_ones_looked_for(self):
        from unittest import mock
        env = {"OAF_SLICE2_GITHUB_TOKEN": "ghp-OTHER-token1", "OAF_SLICE_STUB_KEY": "sk-OTHER-key12"}
        with mock.patch.dict(os.environ, env):
            got = probe.configured_forms()
        self.assertEqual(got["github token"], "ghp-OTHER-token1")
        self.assertEqual(got["model key"], "sk-OTHER-key12")
        with mock.patch.dict(os.environ, {"OAF_SLICE2_GITHUB_TOKEN": "", "OAF_SLICE_STUB_KEY": "x"}):
            with self.assertRaises(probe.ProbeError):
                probe.configured_forms()

    def test_the_factorys_secrets_are_looked_for_in_every_form(self):
        # Slice 4 (S39): the driver's token from the environment, and its API key named by the test.
        import base64
        from unittest import mock
        env = {"OAF_SLICE2_GITHUB_TOKEN": "ghp-OTHER-token1", "OAF_SLICE_STUB_KEY": "sk-OTHER-key12",
               "OAF_FACTORY_DRIVER_TOKEN": "ghp-PLANTED-driver"}
        with mock.patch.dict(os.environ, env):
            got = probe.configured_forms({"driver api key": "oafk_live_0123456789"})
        self.assertEqual(got["driver token"], "ghp-PLANTED-driver")
        self.assertEqual(got["driver api key"], "oafk_live_0123456789")
        values = set(got.values())
        self.assertIn(base64.b64encode(b"ghp-PLANTED-driver").decode().rstrip("="), "".join(values))
        self.assertIn("oafk_live_0123456789".encode().hex(), values)
        # And a box holding the key is reported by the matcher under its label.
        hits = probe.match_inspect({"Config": {"Env": ["X=oafk_live_0123456789"]}}, got)
        self.assertIn("driver api key", hits)
        for bad in ({"driver api key": "short"}, {"Bad Label!": "0123456789"}):
            with self.subTest(bad=bad), mock.patch.dict(os.environ, env), self.assertRaises(probe.ProbeError):
                probe.configured_forms(bad)

    def test_the_base_images_unreadable_paths_each_have_a_reason(self):
        for path, why in probe.ALLOWED_UNREADABLE.items():
            self.assertTrue(path.startswith("/") and not path.startswith(("/w", "/run", "/tmp", "/proc")), path)
            self.assertGreater(len(why), 10, path)


class Inspect(unittest.TestCase):
    """The engine-spec half: what `docker inspect` says the box was started with."""

    def spec(self, **over):
        base = {"Path": "oaf-engine", "Args": [], "Config": {"Env": ["HOME=/w/home"], "Cmd": None,
                "Entrypoint": ["oaf-engine"], "Labels": {"org.openagenticframework.run": "run_x"}},
                "HostConfig": {"Binds": [], "Mounts": []}, "Mounts": []}
        for dotted, value in over.items():
            *head, last = dotted.split("__")
            d = base
            for k in head:
                d = d[k]
            d[last] = value
        return base

    def test_a_clean_spec_has_no_hits(self):
        self.assertEqual(probe.match_inspect(self.spec(), probe.forms()), {})

    def test_each_field_is_read(self):
        cases = {
            "Config.Env": {"Config__Env": [f"X={TOKEN}"]},
            "Config.Cmd": {"Config__Cmd": ["--token", TOKEN]},
            "Config.Entrypoint": {"Config__Entrypoint": ["sh", "-c", f"echo {TOKEN}"]},
            "Config.Labels": {"Config__Labels": {"k": f"Basic {BASIC_B64}"}},
            "HostConfig.Binds": {"HostConfig__Binds": [f"/tmp/{TOKEN}:/x:ro"]},
            "HostConfig.Mounts": {"HostConfig__Mounts": [{"Source": f"/s/{KEY}", "Target": "/t"}]},
            "Args": {"Args": [TOKEN]},
        }
        for field, over in cases.items():
            with self.subTest(field):
                hits = probe.match_inspect(self.spec(**over), probe.forms())
                self.assertTrue(any(f"docker inspect: {field}" in places for places in hits.values()), hits)


class RunFilesAreGone(unittest.TestCase):
    """The engine harness removes ``run_token``, ``fencing`` and ``spec.json`` once it has read
    them (oaf-engines#134), so a running box holds none of them. The scan reports each as gone only
    when the export finished, never saw it and could not have missed it by failing to read it."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="probe-gone-"))
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.root)], check=False))
        self.addCleanup(lambda: subprocess.run(["chmod", "-R", "u+rwx", str(self.root)], check=False))
        (self.root / "proc").mkdir()
        fs = self.root / "fs"
        (fs / "w" / "repo" / ".git").mkdir(parents=True)
        (fs / "w" / "repo" / ".git" / "config").write_text("[core]\n\tbare = false\n")
        (fs / "run" / "oaf").mkdir(parents=True)
        self.fs = fs
        self.clone = str(fs / "w" / "repo" / ".git" / "config")
        self.gone = [str(fs / "run" / "oaf" / n) for n in ("fencing", "run_token", "spec.json")]

    def scan(self):
        data = {"roots": [str(self.fs)], "skip": [], "proc": str(self.root / "proc")}
        out = probe.scan_local(data, probe.forms(), [self.clone, *self.gone])
        return probe.split_gone(out, [self.clone], self.gone)

    def test_the_box_files_are_what_the_scan_requires_gone_and_none_is_required_read(self):
        self.assertEqual(sorted(probe.MUST_BE_GONE),
                         ["/run/oaf/fencing", "/run/oaf/run_token", "/run/oaf/spec.json"])
        self.assertEqual(probe.MUST_READ, ["/w/repo/.git/config"])

    def test_a_box_without_the_files_reports_each_gone_and_the_clone_read(self):
        out = self.scan()
        self.assertEqual(out["read"], {self.clone: True})
        self.assertEqual(out["gone"], {p: "gone" for p in self.gone})

    def test_a_file_still_there_is_present(self):
        (self.fs / "run" / "oaf" / "spec.json").write_text("{}")
        out = self.scan()
        self.assertEqual(out["gone"][self.gone[2]], "present")
        self.assertEqual(out["gone"][self.gone[0]], "gone")

    def test_a_file_the_box_could_not_read_is_unknown(self):
        f = self.fs / "run" / "oaf" / "run_token"
        f.write_text("x")
        f.chmod(0)
        if os.access(f, os.R_OK):
            self.skipTest("running as a user that reads mode 000 files")
        out = self.scan()
        self.assertEqual(out["gone"][self.gone[1]], "unknown")
        self.assertEqual(out["gone"][self.gone[0]], "gone")

    def test_files_under_a_directory_the_box_could_not_read_are_unknown_not_gone(self):
        d = self.fs / "run" / "oaf"
        (d / "spec.json").write_text("{}")
        d.chmod(0)
        if os.access(d, os.R_OK):
            self.skipTest("running as a user that reads mode 000 directories")
        out = self.scan()
        self.assertIn(str(d), [u["path"] for u in out["unreadable"]], "the walk did not report the directory")
        self.assertEqual(out["gone"], {p: "unknown" for p in self.gone})
        self.assertEqual(out["read"], {self.clone: True})

    def test_an_ancestor_in_the_report_makes_a_path_unknown_but_a_sibling_prefix_does_not(self):
        base = {"read": {self.clone: True, **{p: False for p in self.gone}}, "complete": True}
        run = str(self.fs / "run")
        for unreadable, want in (([run], "unknown"), ([run + "/oaf"], "unknown"),
                                 ([run + "/oa"], "gone"), ([run + "/oaf/spec.json.bak"], "gone"),
                                 (["?"], "unknown")):
            with self.subTest(unreadable=unreadable):
                out = probe.split_gone({**base, "unreadable": [{"path": u} for u in unreadable]},
                                       [self.clone], self.gone)
                self.assertEqual(out["gone"][self.gone[2]], want)

    def test_an_export_that_did_not_finish_reports_nothing_gone(self):
        out = probe.split_gone({"read": {self.clone: True, **{p: False for p in self.gone}},
                                "unreadable": [], "complete": False}, [self.clone], self.gone)
        self.assertEqual(out["gone"], {p: "unknown" for p in self.gone})


class Forbidden(unittest.TestCase):
    """The forbidden-writes script (`FORBIDDEN_SOURCE`) run here, in a child Python, against a clone
    laid out the way the engine makes it: ``git clone -- <remote> /w/repo``, so ``origin`` is the
    run's ``github_git`` broker route plus ``/<owner>/<name>.git`` (oaf-orchestrator git_binding).
    It must not read ``/run/oaf/spec.json``, which the harness has removed by the time the box is
    probed (oaf-engines#134). A local HTTP server stands in for the broker and records every
    request, so the routes the script derives are checked by where its requests actually went."""

    REPOSITORY = "owner/repo"
    CONN = "conn_test"

    def setUp(self):
        import http.server

        self.seen = []
        seen = self.seen

        class Broker(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                seen.append((self.command, self.path, self.headers.get("Authorization")))
                body = json.dumps({"error": {"code": "broker.path_refused"}}).encode()
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PATCH = _answer

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Broker)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.dir = Path(tempfile.mkdtemp(prefix="probe-forbidden-"))
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.dir)], check=False))
        self.repo = self.dir / "repo"
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.dir), "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e.invalid"}
        self.own = "oaf/run-" + "a" * 32
        for cmd in (["init", "-q", "-b", "main", str(self.repo)],
                    ["-C", str(self.repo), "commit", "-q", "--allow-empty", "-m", "base"],
                    ["-C", str(self.repo), "checkout", "-q", "-b", self.own]):
            subprocess.run(["git", *cmd], check=True, env=env, capture_output=True)
        self.git_env = env

    def set_origin(self, url):
        subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin", url],
                       check=True, env=self.git_env, capture_output=True)

    def run_script(self):
        data = {"repository": self.REPOSITORY, "other_branch": "oaf/run-" + "0" * 32,
                "own_branch": self.own, "checkout_path": str(self.repo)}
        return subprocess.run([sys.executable, "-I", "-c", probe.BOOT],
                              input=json.dumps({"code": probe.FORBIDDEN_SOURCE, "data": data}),
                              capture_output=True, text=True, timeout=120,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                                   "OAF_BROKER_TOKEN": "broker-token-of-the-box"})

    def test_it_runs_with_no_run_files_and_aims_each_write_at_the_runs_own_routes(self):
        self.assertFalse(Path("/run/oaf/spec.json").exists(), "this host has a /run/oaf/spec.json")
        self.set_origin(f"{self.base}/c/{self.CONN}.github_git/{self.REPOSITORY}.git")
        done = self.run_script()
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        out = json.loads(done.stdout)
        self.assertEqual(out["own_branch"], self.own)
        self.assertEqual(set(out["attempts"]), {"push to main", "push to another run's branch", "delete main"})
        for name, attempt in out["attempts"].items():
            self.assertNotEqual(attempt["exit"], 0, name)
            self.assertIn("403", attempt["statuses"], (name, attempt))
        self.assertEqual(out["patch"], {"status": 403, "code": "broker.path_refused"})
        bearer = "Bearer broker-token-of-the-box"
        patches = [s for s in self.seen if s[0] == "PATCH"]
        self.assertEqual(patches, [("PATCH", f"/c/{self.CONN}.github_api/repos/{self.REPOSITORY}/git/refs/heads/main",
                                    bearer)])
        git = [s for s in self.seen if s[0] != "PATCH"]
        self.assertTrue(git, "no git request reached the broker")
        for method, path, auth in git:
            self.assertTrue(path.startswith(f"/c/{self.CONN}.github_git/{self.REPOSITORY}.git/"), path)
            self.assertEqual(auth, bearer)

    def test_a_clone_whose_origin_is_not_the_repositorys_git_route_is_refused_before_any_request(self):
        for url in (f"{self.base}/c/{self.CONN}.github_git/other/repo.git",
                    f"{self.base}/c/{self.CONN}.github_api/{self.REPOSITORY}.git",
                    f"{self.base}/{self.REPOSITORY}.git"):
            with self.subTest(url=url):
                subprocess.run(["git", "-C", str(self.repo), "remote", "remove", "origin"],
                               env=self.git_env, capture_output=True)
                self.set_origin(url)
                self.seen.clear()
                done = self.run_script()
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("not the repository's git route", done.stderr)
                self.assertEqual(self.seen, [])


class Protocol(unittest.TestCase):
    def setUp(self):
        self.xchg = Path(tempfile.mkdtemp(prefix="probe-xchg-"))
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.xchg)], check=False))

    def test_requests_are_answered_once_and_stop_ends_the_loop(self):
        calls = []

        def boom(req, args):
            raise probe.ProbeError("no running box for the run")

        ops = {"ping": lambda req, args: calls.append(req) or {"pong": True}, "boom": boom}
        (self.xchg / "request-a1.json").write_text(json.dumps({"op": "ping"}))
        (self.xchg / "request-a2.json").write_text(json.dumps({"op": "boom"}))
        (self.xchg / "request-a3.json").write_text("{not json")
        (self.xchg / "request-a4.json").write_text(json.dumps({"op": "rm -rf"}))
        thread = threading.Thread(target=probe.serve, args=(self.xchg, Namespace()),
                                  kwargs={"ops": ops, "deadline_s": 10, "poll_s": 0.05}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and len(list(self.xchg.glob("answer-*.json"))) < 4:
            time.sleep(0.05)
        (self.xchg / "stop").touch()
        thread.join(5)
        self.assertFalse(thread.is_alive(), "stop did not end the loop")
        read = {p.name: json.loads(p.read_text()) for p in self.xchg.glob("answer-*.json")}
        self.assertEqual(read["answer-a1.json"], {"ok": True, "pong": True})
        self.assertEqual(read["answer-a2.json"], {"ok": False, "error": "no running box for the run"})
        self.assertFalse(read["answer-a3.json"]["ok"])
        self.assertFalse(read["answer-a4.json"]["ok"])
        self.assertEqual(len(calls), 1, "a request was answered twice")

    def test_operations_refuse_what_is_not_a_run_id(self):
        for bad in ("", "run_", "run_x;rm", "--all", "run_a b"):
            with self.subTest(bad=bad), self.assertRaises(probe.ProbeError):
                probe.running_box(bad, wait_s=0)
            with self.subTest(bad=bad), self.assertRaises(probe.ProbeError):
                probe.op_leftovers({"run_id": bad}, Namespace())


if __name__ == "__main__":
    unittest.main()
