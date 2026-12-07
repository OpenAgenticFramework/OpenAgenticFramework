# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The upgrade test's pure parts (scripts/upgrade_e2e.py, OpenAgenticFramework#607). The run itself is
heavy and runs by dispatch and nightly (.github/workflows/upgrade.yml)."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
_spec = importlib.util.spec_from_file_location("upgrade_e2e", ROOT / "scripts" / "upgrade_e2e.py")
up = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(up)

ROOT_FP = "sha256:" + "a" * 64


class Project(unittest.TestCase):
    def test_only_its_own_new_project_is_taken(self):
        up.check_project("oaf-smoke-upg-123", [])
        up.check_project("oaf-smoke-upg-123-2", [])
        for name in ("oaf-smoke-tester", "oaf-smoke-gate-1-upgrade", "oaf", "oaf-smoke-upg-x"):
            with self.subTest(name=name), self.assertRaises(up.NotRun):
                up.check_project(name, [])

    def test_a_project_that_exists_or_cannot_be_asked_about_is_refused(self):
        with self.assertRaisesRegex(up.NotRun, "already has 1"):
            up.check_project("oaf-smoke-upg-1", ["ps abc"])
        with self.assertRaisesRegex(up.NotRun, "could not ask"):
            up.check_project("oaf-smoke-upg-1", None)


class Covers(unittest.TestCase):
    def test_the_last_line_is_read(self):
        self.assertEqual(up.covers("box: a -> b\nengines-minimal: x -> y\ncovers: box, engines\n"),
                         {"box", "engines"})
        self.assertEqual(up.covers("covers: nothing\n"), set())

    def test_no_covers_line_is_not_a_verdict(self):
        for out in ("", "box: a -> b\n", "covers: box\nsomething after\n"):
            with self.subTest(out=out), self.assertRaises(up.NotRun):
                up.covers(out)


class Root(unittest.TestCase):
    def test_exactly_one_root_is_read_from_the_first_run(self):
        line = f"first-run: per-run platform root {ROOT_FP} (oaf/builtin and oaf/assistant signed with it)\n"
        self.assertEqual(up.fingerprint("x\n" + line + line), ROOT_FP)
        for out in ("", line + line.replace("a" * 64, "b" * 64)):
            with self.subTest(out=out[:20]), self.assertRaises(up.GateError):
                up.fingerprint(out)

    def test_the_release_names_the_root_once(self):
        text = "release: 0.1.0\nplatform_root_fingerprint: sha256:" + "0" * 64 + "\npieces: {}\n"
        self.assertIn(f"platform_root_fingerprint: {ROOT_FP}\n", up.release_with_root(text, ROOT_FP))
        with self.assertRaises(up.GateError):
            up.release_with_root("pieces: {}\n", ROOT_FP)

    def test_the_repository_release_takes_the_root(self):
        out = up.release_with_root((ROOT / "release.yaml").read_text(), ROOT_FP)
        self.assertEqual(out.count(ROOT_FP), 1)


class Answers(unittest.TestCase):
    def test_the_last_assistant_text_is_the_answer(self):
        page = {"items": [
            {"message": {"role": "user", "parts": [{"type": "text", "text": "hi"}]}},
            {"message": {"role": "assistant", "parts": [{"type": "text", "text": "ASSISTANT-TOOL-RAN: one"}]}},
            {"message": {"role": "assistant", "parts": [{"type": "tool", "text": "x"}]}},
        ]}
        self.assertEqual(up.assistant_answer(page), "ASSISTANT-TOOL-RAN: one")
        self.assertIsNone(up.assistant_answer({"items": [page["items"][0]]}))
        self.assertIsNone(up.assistant_answer({}))


class Descriptors(unittest.TestCase):
    NEW, OLD = "img@sha256:" + "1" * 64, "img@sha256:" + "2" * 64

    def entry(self, image, **over):
        return {"engine_id": "minimal", "version": "0.4.0", "image_digest": image,
                "supported_settings": ["git"], **over}

    def test_readers_on_the_release_descriptor_and_admitted_agree(self):
        released = {"engines": [self.entry(self.NEW)]}
        held = {n: json.loads(json.dumps(released)) for n in up.DESCRIPTOR_READERS}
        self.assertEqual(up.disagreement(held, {self.NEW, "other"}, released), [])

    def test_the_607_shape_is_named(self):
        # The engines-only upgrade before #723: the runner admits the new image, a reader still
        # holds the old descriptor.
        released = {"engines": [self.entry(self.NEW)]}
        held = {"api": released, "orchestrator": {"engines": [self.entry(self.OLD)]},
                "orchestrator-worker": released}
        wrong = up.disagreement(held, {self.NEW}, released)
        self.assertEqual(len(wrong), 2, wrong)
        self.assertTrue(all(w.startswith("orchestrator ") for w in wrong), wrong)

    def test_same_images_with_an_earlier_entry_is_still_wrong(self):
        # Review round 1: comparing image sets alone passed a reader whose descriptor names the
        # same image with another version or other settings.
        released = {"engines": [self.entry(self.NEW)]}
        for other in ({"engines": [self.entry(self.NEW, version="0.3.0")]},
                      {"engines": [self.entry(self.NEW, supported_settings=[])]},
                      {"engines": [self.entry(self.NEW), self.entry(self.NEW, version="0.5.0")]}):
            with self.subTest(other=other):
                wrong = up.disagreement({"api": other}, {self.NEW}, released)
                self.assertEqual(wrong, ["api holds a descriptor other than the release's"])

    def test_descriptor_images_reads_every_entry(self):
        d = {"engines": [{"image_digest": self.NEW}, {"image_digest": self.NEW}, {"image_digest": self.OLD}]}
        self.assertEqual(up.descriptor_images(d), {self.NEW, self.OLD})


class TheAnswer(unittest.TestCase):
    def test_the_answer_must_be_the_listing_read_back(self):
        names = ["Weekly digest"]
        self.assertIsNone(up.answer_problem("ASSISTANT-TOOL-RAN: 1 agent(s): Weekly digest", names, True))
        self.assertIsNone(up.answer_problem("ASSISTANT-TOOL-RAN: 1 agent(s)", names, False))
        for answer in ("ASSISTANT-TOOL-RAN: 1 agent(s)", "ASSISTANT-TOOL-RAN: 0 agent(s)",
                       "ASSISTANT-TOOL-RAN: 1 agent(s): Other", "ASSISTANT-TOOL-RAN: anything",
                       "ASSISTANT-TOOL-FAILED: tool.not_found"):
            with self.subTest(answer=answer):
                self.assertIsNotNone(up.answer_problem(answer, names, True))

    def test_the_stub_answers_with_the_names(self):
        spec = importlib.util.spec_from_file_location("llm_stub", ROOT / "tests" / "fixtures" / "llm-stub" / "stub.py")
        stub = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stub)
        listing = json.dumps({"items": [{"name": "B"}, {"name": "A"}]})
        answer = stub.assistant_answer(listing)
        self.assertEqual(answer, "ASSISTANT-TOOL-RAN: 2 agent(s): A, B")
        self.assertIsNone(up.answer_problem(answer, ["A", "B"], True))


class Teardown(unittest.TestCase):
    """Review round 1: a run whose first run died before writing its teardown script, or before the
    upgrade set its compose files, still removes the project -- containers, networks and volumes --
    by name, and never needs a compose file to do it. Round 2: every step is best effort, and the
    private directory (the root key) goes whatever happened before it."""

    def run_teardown(self, *, files, fail_on=None, owned=True):
        calls = []

        def fake_sh(argv, *, timeout, env=None, cwd=None):
            calls.append(argv)
            if fail_on and fail_on(argv):
                raise up.GateError(f"{argv[1]} ran past {timeout}s")
            out = ""
            if argv[:3] == ["docker", "ps", "-aq"]:
                out = "c1\n"
            elif argv[:4] == ["docker", "network", "ls", "-q"]:
                out = "n1\n"
            elif argv[:4] == ["docker", "volume", "ls", "-q"]:
                out = "v1\n"
            return subprocess.CompletedProcess(argv, 0, out, "")

        run = up.Upgrade("oaf-smoke-upg-9", "349a1f4")
        run.owned, run.files = owned, files
        tmp = tempfile.mkdtemp()
        run.priv = Path(tmp) / "oaf-upg-oaf-smoke-upg-9"
        (run.priv / "key").mkdir(parents=True)
        (run.priv / "key" / "root.pem").write_text("planted")
        run.made_priv = True
        saved = up.sh, up.project_objects
        up.sh, up.project_objects = fake_sh, lambda project: []
        try:
            left = run.teardown()
        finally:
            up.sh, up.project_objects = saved
        return calls, left, run

    def test_an_early_failure_removes_the_project_by_name(self):
        calls, left, run = self.run_teardown(files=[])
        self.assertEqual(left, [])
        self.assertFalse(run.priv.exists())
        flat = [" ".join(c) for c in calls]
        for what in ("docker ps -aq --filter label=com.docker.compose.project=oaf-smoke-upg-9",
                     "docker volume ls -q --filter label=com.docker.compose.project=oaf-smoke-upg-9",
                     "docker network ls -q --filter label=com.docker.compose.project=oaf-smoke-upg-9",
                     "docker ps -aq --filter label=org.openagenticframework.install=oaf-smoke-upg-9",
                     "docker rm -fv c1", "docker volume rm v1", "docker network rm n1"):
            self.assertIn(what, flat)
        # No `docker compose ... down` without the files that describe the project.
        self.assertFalse([c for c in calls if c[:2] == ["docker", "compose"]], calls)

    def test_after_the_upgrade_the_compose_files_go_down_first_with_their_volumes(self):
        calls, left, _ = self.run_teardown(files=["-f", "/x/compose.new.yaml"])
        compose = [c for c in calls if c[:2] == ["docker", "compose"]]
        self.assertEqual(len(compose), 1, compose)
        self.assertEqual(compose[0][:7], ["docker", "compose", "-p", "oaf-smoke-upg-9", "--project-directory",
                                          str(up.ROOT), "-f"])
        self.assertIn("down", compose[0])
        self.assertIn("-v", compose[0])

    def test_a_step_that_fails_is_reported_and_the_rest_still_run(self):
        # compose down runs past its bound, and so does listing the compose label's containers:
        # the networks, the volumes and the boxes are still removed, and the key directory goes.
        calls, left, run = self.run_teardown(
            files=["-f", "/x/compose.new.yaml"],
            fail_on=lambda a: a[:2] == ["docker", "compose"]
            or a == ["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=oaf-smoke-upg-9"])
        self.assertEqual(len(left), 2, left)
        self.assertTrue(left[0].startswith("compose down: GateError"), left)
        flat = [" ".join(c) for c in calls]
        self.assertIn("docker volume rm v1", flat)
        self.assertIn("docker network rm n1", flat)
        self.assertIn("docker ps -aq --filter label=org.openagenticframework.install=oaf-smoke-upg-9", flat)
        self.assertFalse(run.priv.exists())

    def test_the_key_directory_goes_even_when_everything_else_raises(self):
        calls, left, run = self.run_teardown(files=[], fail_on=lambda a: True)
        self.assertTrue(left)
        self.assertFalse(run.priv.exists())

    def test_nothing_is_removed_for_a_project_this_run_did_not_take(self):
        calls, left, run = self.run_teardown(files=[], owned=False)
        self.assertEqual(calls, [])
        self.assertFalse(run.priv.exists())  # made by this run (made_priv), so still its own to remove


class Take(unittest.TestCase):
    """Round 2: the claim is written only once the project, its keep directory and its private
    directory are known to be this run's own, and a private directory that already existed is
    never removed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.created = self.tmp / "created"
        self.saved = dict(up.os.environ)
        up.os.environ["OAF_UPGRADE_TMP"] = str(self.tmp)
        up.os.environ["OAF_UPGRADE_CREATED"] = str(self.created)

    def tearDown(self):
        up.os.environ.clear()
        up.os.environ.update(self.saved)

    def make(self):
        run = up.Upgrade("oaf-smoke-upg-77", "349a1f4")
        run.keep_dir = self.tmp / "keep"
        return run

    def test_the_private_directory_is_named_for_the_project(self):
        self.assertEqual(up.private_dir("oaf-smoke-upg-77"), self.tmp / "oaf-upg-oaf-smoke-upg-77")

    def test_a_clean_take_claims_and_makes_a_private_directory(self):
        run = self.make()
        run.take()
        self.assertEqual(self.created.read_text(), "oaf-smoke-upg-77\n")
        self.assertTrue(run.owned and run.made_priv)
        self.assertEqual(run.priv.stat().st_mode & 0o777, 0o700)

    def test_an_existing_keep_directory_is_refused_before_the_claim(self):
        run = self.make()
        run.keep_dir.mkdir()
        with self.assertRaisesRegex(up.NotRun, "already exists"):
            run.take()
        self.assertFalse(self.created.exists())
        self.assertFalse(run.owned)

    def test_an_existing_private_directory_is_refused_and_left_alone(self):
        run = self.make()
        run.priv.mkdir()
        (run.priv / "theirs").write_text("x")
        with self.assertRaisesRegex(up.NotRun, "already exists"):
            run.take()
        self.assertFalse(self.created.exists())
        run.teardown()
        self.assertTrue((run.priv / "theirs").exists())


class Claim(unittest.TestCase):
    def test_the_claim_is_written_only_where_asked(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "created"
            saved = dict(up.os.environ)
            try:
                up.os.environ["OAF_UPGRADE_CREATED"] = str(path)
                up.claim("oaf-smoke-upg-1")
            finally:
                up.os.environ.clear()
                up.os.environ.update(saved)
            self.assertEqual(path.read_text(), "oaf-smoke-upg-1\n")

    def test_the_workflow_cleans_up_only_a_claimed_project(self):
        text = (ROOT / ".github" / "workflows" / "upgrade.yml").read_text()
        self.assertIn('OAF_UPGRADE_CREATED="$RUNNER_TEMP/upgrade-created" python3 -I scripts/upgrade_e2e.py', text)
        # Set from RUNNER_TEMP in a step, never `${{ runner.temp }}` in job-level `env`: that
        # context does not exist there and GitHub refuses to parse the file
        # (OpenAgenticFramework#760). This assertion used to pin the unparseable form.
        self.assertIn('echo "OAF_UPGRADE_TMP=$RUNNER_TEMP" >> "$GITHUB_ENV"', text)
        cleanup = text[text.index("Remove the upgrade test's stack"):]
        guard = cleanup.index('if grep -qxF "$p" "$RUNNER_TEMP/upgrade-created"')
        # Every removal sits after the guard and before its `else`.
        for what in ("docker rm -f", "docker network rm", "docker volume rm",
                     'rm -rf "$HOME/.oaf-firstrun/$p" "${OAF_UPGRADE_TMP:-$RUNNER_TEMP}/oaf-upg-$p"'):
            at = cleanup.index(what)
            self.assertTrue(guard < at < cleanup.index("        else"), what)


class Patch(unittest.TestCase):
    def test_the_patch_is_exactly_what_first_run_already_carries(self):
        # The patch gives an older release's first_run.sh the root-key option. It must be this
        # checkout's own change, or the old release would be signed by different code: so it must
        # reverse-apply to this first_run.sh, and first_run.sh must name the option.
        self.assertIn(up.KEY_OPTION, (ROOT / "scripts" / "first_run.sh").read_text())
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "scripts").mkdir()
            (Path(d) / "scripts" / "first_run.sh").write_bytes((ROOT / "scripts" / "first_run.sh").read_bytes())
            done = subprocess.run(["git", "apply", "--reverse", "--check", str(up.PATCH)], cwd=d,
                                  capture_output=True, text=True, check=False)
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_option_refuses_a_key_file_it_should_not_read(self):
        script = (ROOT / "scripts" / "first_run.sh").read_text()
        self.assertIn('[ -f "$k" ] && [ ! -L "$k" ] && [ -O "$k" ] && [ "$(stat -c %a "$k")" = 600 ]', script)
        self.assertIn('ROOT_KEY_ARGS=(-v "$k:/run/oaf-root/key.pem:ro")', script)


class SignInAcrossSteps(unittest.TestCase):
    """Nightly run 47347488727: `data kept` signed the admin in, `a new conversation answers` signed
    in again a fraction of a second later with the same TOTP code, and oaf-api refused the replay
    (a code for a step at or before `last_used_step`, oaf_api/m01_identity/totp.py). Each refusal
    counts as a wrong code; the retry every 3 s reached five inside the step and locked the admin's
    codes for 15 minutes, past the 180 s the harness waits. The fake below keeps the server's rules:
    the +-1 step window, the replay guard, five wrong codes refuse every code."""

    SECRET = "JBSWY3DPEHPK3PXP"
    EPOCH = 1_800_000_010  # 1_800_000_000 is a period boundary (divisible by 30)

    def _install(self):
        import totp
        # A fixed epoch, 10 s into a period: the run does not depend on when it is run.
        clock = types.SimpleNamespace(now=float(self.EPOCH))
        clock.time = lambda: clock.now
        clock.monotonic = lambda: clock.now
        clock.sleep = lambda s: setattr(clock, "now", clock.now + max(0.0, s))
        gen = totp.from_uri(f"otpauth://totp/OAF:admin?secret={self.SECRET}")
        server = types.SimpleNamespace(last_used=None, wrong=0, refused=0, presented=[], admitted=[])

        class FakeApi(up.Api):
            def __init__(self, port, ui_port):
                super().__init__(port, ui_port)
                self.clock, self.sleep = clock.time, clock.sleep

            def call(self, method, path, body=None, headers=None, auth=True):
                if path == "/v1/auth/login/password":
                    return 200, {"attempt_id": "att_1"}
                if path == "/v1/auth/login/second-factor":
                    now_step = int(clock.now) // 30
                    matched = [s for s in (now_step - 1, now_step, now_step + 1) if gen.at(s * 30) == body["code"]]
                    server.presented.append(body["code"])
                    if (server.wrong >= 5 or not matched
                            or (server.last_used is not None and any(s <= server.last_used for s in matched))):
                        server.wrong += 1
                        server.refused += 1
                        return 401, {"error": {"code": "auth.second_factor_invalid"}}
                    server.last_used, server.wrong = matched[-1], 0
                    server.admitted.append(matched[-1])
                    return 200, {"access_token": "tok"}
                return 200, {"id": "x"}

        run = up.Upgrade("oaf-smoke-upg-1", "349a1f4")
        run.env = {"OAF_API_PORT": "1", "OAF_UI_PORT": "2"}
        run.admin = {"email": "a@example.com", "password": "p",
                     "otpauth": f"otpauth://totp/OAF:admin?secret={self.SECRET}"}
        run.agent, run.conversation = "agt_1", "asc_1"
        saved = (up.Api, up.time)
        up.Api, up.time = FakeApi, clock
        self.addCleanup(lambda: (setattr(up, "Api", saved[0]), setattr(up, "time", saved[1])))
        return run, server

    def test_the_next_step_signs_in_after_data_kept_without_replaying_its_code(self):
        run, server = self._install()
        self.assertIn("the admin signed in", run.data_kept())
        api = run.api()  # what `a new conversation answers` does first
        self.assertEqual(api.bearer, "tok")
        self.assertEqual(server.refused, 0, f"a code was refused: {server.presented}")
        self.assertEqual(len(server.presented), 2)
        self.assertEqual(len(server.admitted), 2)
        self.assertLess(server.admitted[0], server.admitted[1], "the second sign-in reused the first one's period")

    def test_every_step_after_the_upgrade_signs_in(self):
        run, server = self._install()
        for _ in range(4):  # data kept, a new conversation, the agent run, the old conversation
            run.api()
        self.assertEqual(server.refused, 0, f"a code was refused: {server.presented}")
        self.assertEqual(len(server.presented), 4)
        self.assertEqual(len(server.admitted), 4)
        self.assertEqual(server.admitted, sorted(set(server.admitted)), "a period was presented twice")


if __name__ == "__main__":
    unittest.main()
