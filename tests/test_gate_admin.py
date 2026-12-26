# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/gate_admin.py, the release gate's restore drill and upgrade lines (glue#146).

The docker side is proven by running the gate (see the pull request); these pin the decisions that
need no docker: which project may be torn down, how oaf_maint is read, which steps come up, where
M3's inputs are, and how oaf-admin's result becomes a line. Each planted violation must fail.

    python3 -I -m unittest discover -s tests -v
"""

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ga = _load("gate_admin")
SECRET = "A" * 21 + "_" + "b" * 21  # 43 characters of the token alphabet


class ProjectGuard(unittest.TestCase):
    def test_the_gates_own_names_are_accepted(self):
        for name in ("oaf-smoke-gate-123-drill", "oaf-smoke-gate-4001-2-upgrade", "oaf-smoke-exit1gate-77-drill"):
            self.assertTrue(ga.eval_project(name, [])[0], name)

    def test_a_kept_stack_is_refused(self):
        for name in ("oaf-smoke-s20", "oaf-smoke-s20-drill", "oaf-smoke-gate-1", "oaf-smoke-gate-x-drill",
                     "oaf-smoke-exit1-5-drill", "oaf-smoke-gate-1-drill-extra"):
            self.assertFalse(ga.eval_project(name, [])[0], name)

    def test_an_existing_project_is_refused(self):
        ok, why = ga.eval_project("oaf-smoke-gate-1-drill", ["volume x"])
        self.assertFalse(ok)
        self.assertIn("already has 1", why)

    def test_could_not_look_is_refused(self):
        self.assertFalse(ga.eval_project("oaf-smoke-gate-1-drill", None)[0])

    def test_a_refused_project_is_never_torn_down(self):
        stack = ga.Stack(Path("compose.yaml"), "oaf-smoke-s20", "")
        self.assertFalse(stack.owned)
        self.assertEqual(stack.teardown(), [])  # returns before any docker call


class MaintPassword(unittest.TestCase):
    LOG = f"oaf-migrate bootstrap: roles created\noaf_maint password (shown once, store it now):\n{SECRET}\ndone\n"

    def test_read_from_the_line_after_its_label(self):
        self.assertEqual(ga.parse_maint(self.LOG), SECRET)

    def test_no_label_or_two_labels_fail(self):
        with self.assertRaises(ga.GateError):
            ga.parse_maint("nothing here\n")
        with self.assertRaises(ga.GateError):
            ga.parse_maint(self.LOG + self.LOG)

    def test_a_malformed_value_fails_without_quoting_it(self):
        with self.assertRaises(ga.GateError) as caught:
            ga.parse_maint("oaf_maint password (shown once):\nshort-value\n")
        self.assertNotIn("short-value", str(caught.exception))


CONFIG = {
    "services": {
        "secrets-init": {"restart": "no", "network_mode": "none"},
        "postgres": {"image": "postgres:16@sha256:" + "1" * 64, "networks": {"internal": None}, "restart": "unless-stopped"},
        "bootstrap": {"restart": "no", "networks": {"internal": None}, "volumes": [
            {"type": "volume", "source": "pg-admin", "target": "/run/oaf/pg-admin/bootstrap-admin.password",
             "volume": {"subpath": "bootstrap-admin.password"}}]},
        "migrate-api": {"restart": "no", "networks": {"internal": None}},
        "pull-engines-minimal": {"restart": "no", "network_mode": "none"},
        "api": {"image": "ghcr.io/x/oaf-api@sha256:" + "2" * 64, "restart": "unless-stopped",
                "networks": {"internal": None, "edge": None},
                "environment": {"OAF_MASTER_KEY_DIR": "/run/oaf/master-keys",
                                "OAF_VAULT_SERVICE_PASSWORD_FILE": "/run/oaf/secrets/oaf_vault_service.password",
                                "OAF_DATABASE_HOST": "postgres", "OAF_DATABASE_PORT": "5432", "OAF_DATABASE_NAME": "oaf"},
                "volumes": [
                    {"type": "volume", "source": "oaf-master-keys", "target": "/run/oaf/master-keys"},
                    {"type": "volume", "source": "oaf-secrets", "target": "/run/oaf/secrets/oaf_vault_service.password",
                     "volume": {"subpath": "oaf_vault_service.password"}}]},
    },
    "volumes": {"oaf-master-keys": {"name": "p_oaf-master-keys"}, "oaf-secrets": {"name": "p_oaf-secrets"},
                "pg-admin": {"name": "p_pg-admin"}},
    "networks": {"internal": {"name": "p_internal"}, "edge": {"name": "p_edge"}},
}


class Layout(unittest.TestCase):
    def test_the_database_steps_come_up_and_nothing_else(self):
        self.assertEqual(ga.one_shots(CONFIG), ["bootstrap", "migrate-api"])

    def test_m3s_inputs_are_read_from_the_vault_service(self):
        got = ga.vault_layout(CONFIG)
        self.assertEqual(got["keys_volume"], "p_oaf-master-keys")
        self.assertEqual(got["secrets_volume"], "p_oaf-secrets")
        self.assertEqual(got["vault_pw_sub"], "oaf_vault_service.password")
        self.assertEqual(got["admin_volume"], "p_pg-admin")
        self.assertEqual(got["network"], "p_internal")
        self.assertEqual(got["db_service"], "postgres")
        self.assertTrue(got["api_image"].startswith("ghcr.io/x/oaf-api@"))

    def test_no_vault_service_fails(self):
        import copy
        broken = copy.deepcopy(CONFIG)
        del broken["services"]["api"]["environment"]["OAF_MASTER_KEY_DIR"]
        with self.assertRaises(ga.GateError):
            ga.vault_layout(broken)

    def test_a_key_directory_from_part_of_a_volume_fails(self):
        import copy
        broken = copy.deepcopy(CONFIG)
        broken["services"]["api"]["volumes"][0]["volume"] = {"subpath": "keys"}
        with self.assertRaises(ga.GateError):
            ga.vault_layout(broken)


class Outcome(unittest.TestCase):
    def test_exit_zero_with_the_success_line_passes(self):
        out, line = ga.admin_outcome("restore drill", 0, "restore drill passed: 40 table(s)\n", "",
                                     "restore drill passed", [], "")
        self.assertEqual(out, "PASS")
        self.assertIn("restore drill passed: 40", line)

    def test_exit_zero_without_the_success_line_fails(self):
        self.assertEqual(ga.admin_outcome("restore drill", 0, "", "", "restore drill passed", [], "")[0], "FAIL")

    def test_a_failure_names_the_reason(self):
        out, line = ga.admin_outcome("restore drill", 1, "", "oaf-admin restore-drill: 1 failure(s)\n  pg_restore exited 1\n",
                                     "restore drill passed", [], "")
        self.assertEqual(out, "FAIL")
        self.assertIn("pg_restore exited 1", line)

    def test_a_control_never_passes(self):
        out, line = ga.admin_outcome("restore drill", 0, "restore drill passed\n", "", "restore drill passed", [], "corrupt-dump")
        self.assertEqual(out, "FAIL")
        self.assertIn("control corrupt-dump", line)

    def test_a_secret_in_the_output_is_redacted(self):
        _, line = ga.admin_outcome("restore drill", 1, "", f"could not connect as {SECRET}\n",
                                   "restore drill passed", [SECRET], "")
        self.assertNotIn(SECRET, line)


class StandIn(unittest.TestCase):
    def test_the_password_travels_on_stdin_only(self):
        script = ga.stand_in("pg_dump", "/tmp/r", "postgres:16@sha256:" + "1" * 64, "oaf-smoke-gate-1-drill", "")
        self.assertIn('{ printf \'%s\\n\' "${PGPASSWORD-}"; cat; } | docker run', script)
        self.assertNotIn("-e PGPASSWORD", script)
        self.assertIn("oaf.gate.project=oaf-smoke-gate-1-drill", script)
        self.assertNotIn("head -c", script)

    def test_the_corrupt_dump_control_cuts_only_the_dump(self):
        dump = ga.stand_in("pg_dump", "/tmp/r", "pg", "p", "corrupt-dump")
        restore = ga.stand_in("pg_restore", "/tmp/r", "pg", "p", "corrupt-dump")
        self.assertIn("head -c 4096", dump)
        self.assertNotIn("head -c", restore)


class Gate(unittest.TestCase):
    """scripts/release_gate.sh no longer fails closed on an oaf-admin it does not drive."""

    def test_the_placeholder_fails_are_gone_and_both_lines_are_driven(self):
        text = (SCRIPTS / "release_gate.sh").read_text()
        self.assertNotIn("wire restore-drill into this gate", text)
        self.assertIn("gate_admin.py", text)
        self.assertIn('run_admin "restore drill" drill', text)
        self.assertIn('run_admin "upgrade from the previous release" upgrade', text)


class PreviousRelease(unittest.TestCase):
    """Which releases the gated one can be upgraded from (OpenAgenticFramework#215)."""

    def ok(self, theirs, current):
        self.assertIsNone(ga.why_not_previous("v1", theirs, current))

    def refused(self, theirs, current, why):
        self.assertIn(why, ga.why_not_previous("v1", theirs, current) or "accepted")

    def test_an_earlier_version_is_accepted(self):
        self.ok("0.6.0", "0.7.0")
        self.ok("0.7.3", "0.8.3+dde4e69")

    def test_the_same_xyz_is_accepted_whatever_the_commit(self):
        self.ok("0.8.7+abc7688", "0.8.7+167bffd")
        self.ok("0.8.7", "0.8.7+167bffd")
        self.ok("0.8.7+167bffd", "0.8.7+167bffd")

    def test_a_later_version_is_a_downgrade(self):
        self.refused("0.8.8+41bf291", "0.8.7+167bffd", "downgrade")

    def test_versions_compare_as_numbers_not_text(self):
        self.ok("0.9.0", "0.10.0")
        self.refused("0.10.0", "0.9.0", "downgrade")

    def test_what_cannot_be_read_is_refused_with_its_own_reason(self):
        self.refused(None, "0.7.0", "no readable release.yaml")
        self.refused("0.8.3+main", "0.8.3", "v1 pins oaf-api '0.8.3+main'")
        self.refused("0.8.3", "0.8.3+DDE4E69", "this release's oaf-api version")

    def test_the_gate_refuses_a_previous_ref_on_the_gated_commit_on_both_paths(self):
        text = (SCRIPTS / "release_gate.sh").read_text()
        check = text.index('if [ -n "$prev" ] && [ "$(git rev-parse -q --verify "$prev^{commit}"')
        self.assertGreater(check, text.index('gate_admin.py prev-release "$api_version"'))
        self.assertGreater(check, text.index('gate_admin.py check-prev "$prev" "$api_version"'))

    def test_the_gate_asks_gate_admin_for_the_previous_release(self):
        # One place decides (the newest release tag): the shell does not pick its own.
        text = (SCRIPTS / "release_gate.sh").read_text()
        self.assertIn('gate_admin.py prev-release "$api_version"', text)
        self.assertNotIn("git tag", text)



class UpgradeTarget(unittest.TestCase):
    """For an untagged api build the gate names the image's own version label to upgrade-check,
    once the image's revision label proves it is the pinned commit."""

    COMMIT = "d" * 40

    def inspect(self, labels):
        import json
        import subprocess
        out = json.dumps([{"Id": "sha256:" + "b" * 64, "Config": {"Labels": labels}}])
        return lambda argv, **kw: subprocess.CompletedProcess(argv, 0, out, "")

    def test_a_tagged_version_is_passed_through_without_looking(self):
        def no_docker(argv, **kw):
            raise AssertionError("a tagged pin needs no image inspection")
        orig, ga.run = ga.run, no_docker
        try:
            self.assertEqual(ga.upgrade_to("0.7.3", "img", None), "0.7.3")
        finally:
            ga.run = orig

    def test_a_build_takes_the_label_when_the_revision_is_the_commit(self):
        orig = ga.run
        ga.run = self.inspect({ga.VERSION_LABEL: "main", ga.REVISION_LABEL: self.COMMIT})
        try:
            self.assertEqual(ga.upgrade_to("0.8.3+ddddddd", "img", self.COMMIT), "main")
        finally:
            ga.run = orig

    def test_a_build_whose_revision_is_another_commit_is_refused(self):
        orig = ga.run
        ga.run = self.inspect({ga.VERSION_LABEL: "main", ga.REVISION_LABEL: "e" * 40})
        try:
            with self.assertRaisesRegex(ga.GateError, "not the pinned commit"):
                ga.upgrade_to("0.8.3+ddddddd", "img", self.COMMIT)
            with self.assertRaisesRegex(ga.GateError, "names no commit"):
                ga.upgrade_to("0.8.3+ddddddd", "img", None)
        finally:
            ga.run = orig

    def test_the_gate_hands_the_commit_to_the_upgrade(self):
        text = (SCRIPTS / "release_gate.sh").read_text()
        self.assertIn('${api_commit:+--commit "$api_commit"}', text)


class ReleaseTags(unittest.TestCase):
    """prev-release, check-prev and the line's names against a real git repository."""

    def setUp(self):
        import subprocess
        import tempfile
        self.sp = subprocess
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "scripts").mkdir()
        for f in ("gen_compose.py",):
            (self.root / "scripts" / f).write_text((SCRIPTS / f).read_text())
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.test")
        self.git("config", "user.name", "t")
        self.old_root = ga.ROOT
        ga.ROOT = self.root
        self.addCleanup(setattr, ga, "ROOT", self.old_root)
        self.addCleanup(self.tmp.cleanup)

    def git(self, *args):
        return self.sp.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout.strip()

    def pin(self, version):
        text = (ROOT / "release.yaml").read_text()
        import re
        text = re.sub(r"(\n  api:\n(?:    .*\n)*?    version: )[0-9A-Za-z.+]+", lambda m: m.group(1) + version, text, count=1)
        (self.root / "release.yaml").write_text(text)
        self.git("add", "release.yaml")
        self.git("commit", "-q", "--allow-empty", "-m", f"pin {version}")
        return self.git("rev-parse", "HEAD")

    def prev(self, current, ref=None):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ga.main(["check-prev", ref, current] if ref else ["prev-release", current])
        return rc, out.getvalue().strip()

    def test_the_last_release_wins_when_both_pin_the_same_xyz(self):
        # The fault: every 0.8.7 build counted as one version, so the gate went back to 0.7.3.
        self.pin("0.7.3")
        self.git("tag", "v2026.12.6")
        self.pin("0.8.7+aaaaaaa")
        self.git("tag", "v2026.12.36")
        self.pin("0.8.7+bbbbbbb")
        self.git("tag", "v2026.12.37")
        self.pin("0.8.7+ccccccc")
        self.assertEqual(self.prev("0.8.7+ccccccc"), (0, "v2026.12.37"))

    def test_the_same_holds_when_the_gated_commit_is_tagged(self):
        self.pin("0.8.7+aaaaaaa")
        self.git("tag", "v2026.12.36")
        self.pin("0.8.7+bbbbbbb")
        self.git("tag", "v2026.12.37")
        self.assertEqual(self.prev("0.8.7+bbbbbbb"), (0, "v2026.12.36"))

    def test_the_last_release_wins_even_with_the_very_same_build(self):
        self.pin("0.8.7+aaaaaaa")
        self.git("tag", "v2026.12.37")
        self.pin("0.8.8+bbbbbbb")
        self.git("tag", "v2026.12.38")
        self.pin("0.8.8+bbbbbbb")
        self.assertEqual(self.prev("0.8.8+bbbbbbb"), (0, "v2026.12.38"))

    def test_no_release_tag_is_refused_with_why(self):
        self.pin("0.6.0")
        self.pin("0.7.0")
        rc, out = self.prev("0.7.0")
        self.assertEqual(rc, 1)
        self.assertIn("no release tag (v20*) before HEAD", out)

    def test_only_the_gated_commits_own_tag_is_refused(self):
        self.pin("0.7.0")
        self.git("tag", "v2026.12.4")
        rc, out = self.prev("0.7.0")
        self.assertEqual(rc, 1)
        self.assertIn("no release tag (v20*) before HEAD", out)

    def test_a_newest_tag_that_cannot_be_used_is_not_passed_over(self):
        self.pin("0.6.0")
        self.git("tag", "v2026.12.3")
        self.pin("0.8.0")
        self.git("tag", "v2026.12.4")
        self.pin("0.7.0")
        rc, out = self.prev("0.7.0")
        self.assertEqual(rc, 1)
        self.assertIn("v2026.12.4 pins oaf-api 0.8.0, later than 0.7.0", out)
        (self.root / "release.yaml").write_text("not a manifest\n")
        self.git("commit", "-q", "-am", "broken")
        self.git("tag", "v2026.12.5")
        self.pin("0.9.0")
        rc, out = self.prev("0.9.0")
        self.assertEqual((rc, out), (1, "v2026.12.5 has no readable release.yaml"))

    def test_the_override_takes_an_older_tag_with_the_same_xyz(self):
        self.pin("0.8.7+aaaaaaa")
        self.git("tag", "v2026.12.36")
        self.pin("0.8.7+bbbbbbb")
        self.git("tag", "v2026.12.37")
        self.pin("0.8.7+ccccccc")
        self.assertEqual(self.prev("0.8.7+ccccccc", "v2026.12.36"), (0, "v2026.12.36"))
        rc, out = self.prev("0.8.7+ccccccc", "v2026.12.99")
        self.assertEqual((rc, out), (1, "v2026.12.99 has no readable release.yaml"))

    def test_the_line_names_both_releases_and_their_builds(self):
        self.pin("0.8.7+aaaaaaa")
        self.git("tag", "v2026.12.37")
        self.pin("0.8.7+bbbbbbb")
        import re
        release = re.search(r"^release: (\S+)", (ROOT / "release.yaml").read_text(), re.M).group(1)
        said = ga.releases_crossed("v2026.12.37", "0.8.7+bbbbbbb")
        self.assertEqual(said, f"v2026.12.37 with oaf-api 0.8.7+aaaaaaa to {release} at "
                               f"{self.git('rev-parse', '--short', 'HEAD')} with oaf-api 0.8.7+bbbbbbb")

    def test_the_line_says_when_the_api_build_is_the_same(self):
        self.pin("0.8.8+bbbbbbb")
        self.git("tag", "v2026.12.38")
        self.pin("0.8.8+bbbbbbb")
        self.assertIn("the same api build, so no api migration was crossed",
                      ga.releases_crossed("v2026.12.38", "0.8.8+bbbbbbb"))

    def test_the_newest_release_tag_wins_over_a_newer_untagged_pin(self):
        # The case that failed the gate: main's newest earlier pin was an untagged commit whose own
        # first run could not pass; the tagged release before it is what customers run.
        self.pin("0.6.0")
        self.git("tag", "v2026.12.4")
        self.pin("0.6.1")
        self.pin("0.7.0")
        rc, out = self.prev("0.7.0")
        self.assertEqual((rc, out), (0, "v2026.12.4"))

    def test_tags_sort_by_version_not_text(self):
        self.pin("0.5.0")
        self.git("tag", "-a", "-m", "r", "v2026.12.9")
        self.pin("0.6.0")
        self.git("tag", "-a", "-m", "r", "v2026.12.10")
        self.pin("0.7.0")
        self.assertEqual(self.prev("0.7.0"), (0, "v2026.12.10"))

    def test_a_tag_on_the_gated_commit_is_skipped(self):
        self.pin("0.6.0")
        self.git("tag", "v2026.12.4")
        self.pin("0.7.0")
        self.git("tag", "v2026.12.5")
        self.assertEqual(self.prev("0.7.0"), (0, "v2026.12.4"))

    def test_a_tag_not_before_head_does_not_count(self):
        self.pin("0.6.0")
        self.git("tag", "v2026.12.3")
        self.git("checkout", "-q", "-b", "side")
        self.pin("0.6.5")
        self.git("tag", "v2026.12.4")
        self.git("checkout", "-q", "main")
        self.pin("0.7.0")
        self.assertEqual(self.prev("0.7.0"), (0, "v2026.12.3"))


class MaintenanceOverride(unittest.TestCase):
    """Review fix 2: Postgres is reached through the 127.0.0.1-only maintenance override."""

    def test_the_override_publishes_on_loopback_only(self):
        import json
        body = json.loads(ga.maintenance_override("postgres", ["internal"], 40123, "5432"))
        ports = body["services"]["postgres"]["ports"]
        self.assertEqual(ports, [{"target": 5432, "published": "40123", "host_ip": "127.0.0.1", "protocol": "tcp"}])
        # A service on an internal network alone gets no published port; the override adds one
        # non-internal network and keeps the service's own.
        self.assertEqual(set(body["services"]["postgres"]["networks"]), {"internal", ga.MAINT_NETWORK})
        self.assertIs(body["networks"][ga.MAINT_NETWORK]["internal"], False)

    def test_oaf_admin_connects_to_the_published_loopback_address(self):
        text = (SCRIPTS / "gate_admin.py").read_text()
        self.assertIn('"OAF_DATABASE_HOST=127.0.0.1"', text)
        self.assertIn("@127.0.0.1:{port}/", text)
        self.assertNotIn(".IPAddress", text)  # the container's network address is never used
        self.assertIn("stack.open_maintenance(", text)
        self.assertIn("stack.close_maintenance(", text)


class CreatedProjects(unittest.TestCase):
    """Review fix 3: only projects this run created are recorded for the cleanup backstop."""

    def setUp(self):
        import os
        import tempfile
        fd, self.path = tempfile.mkstemp()
        os.close(fd)
        self._old = os.environ.get("OAF_GATE_CREATED")
        os.environ["OAF_GATE_CREATED"] = self.path

    def tearDown(self):
        import os
        os.unlink(self.path)
        if self._old is None:
            os.environ.pop("OAF_GATE_CREATED", None)
        else:
            os.environ["OAF_GATE_CREATED"] = self._old

    def test_a_refused_project_is_not_recorded(self):
        stack = ga.Stack(Path("compose.yaml"), "oaf-smoke-s20-drill", "")
        with self.assertRaises(ga.GateError):
            stack.up()
        self.assertEqual(Path(self.path).read_text(), "")

    def test_a_created_project_is_recorded(self):
        ga.record_created("oaf-smoke-gate-1-drill")
        self.assertEqual(Path(self.path).read_text(), "oaf-smoke-gate-1-drill\n")

    def test_up_records_only_after_the_guard(self):
        text = (SCRIPTS / "gate_admin.py").read_text()
        guard = text.index("ok, why = eval_project(self.project")
        self.assertGreater(text.index("record_created(self.project)"), guard)

    def test_a_valid_but_existing_project_is_not_recorded(self):
        real = ga.project_objects
        ga.project_objects = lambda _name: ["volume oaf-smoke-gate-1-drill_pgdata"]
        try:
            stack = ga.Stack(Path("compose.yaml"), "oaf-smoke-gate-1-drill", "")
            with self.assertRaises(ga.GateError) as caught:
                stack.up()
        finally:
            ga.project_objects = real
        self.assertIn("already has 1", str(caught.exception))
        self.assertFalse(stack.owned)
        self.assertEqual(Path(self.path).read_text(), "")


#: A stand-in `docker` that logs every call and answers `network ls --filter name=...` with an id,
#: and every other listing with nothing.
FAKE_DOCKER = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in *"network ls"*"name="*) echo net0123 ;; esac
exit 0
"""


class FakeDocker(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "docker").write_text(FAKE_DOCKER)
        (self.dir / "docker").chmod(0o755)
        self.log = self.dir / "docker.log"
        self.log.write_text("")
        self._env = {k: os.environ.get(k) for k in ("PATH", "FAKE_DOCKER_LOG")}
        os.environ["PATH"] = f"{self.dir}{os.pathsep}{os.environ.get('PATH', '')}"
        os.environ["FAKE_DOCKER_LOG"] = str(self.log)

    def tearDown(self):
        import os
        import shutil
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir, ignore_errors=True)

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines()


class Backstop(FakeDocker):
    """Review round 2: the workflow's backstop (scripts/gate_cleanup.sh), run for real."""

    def run_cleanup(self, recorded: list[str]):
        import subprocess
        created = self.dir / "created"
        created.write_text("".join(f"{p}\n" for p in recorded))
        done = subprocess.run([str(SCRIPTS / "gate_cleanup.sh"), "oaf-smoke-gate-1", str(created)],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done, created

    def test_a_foreign_name_in_the_record_is_never_torn_down(self):
        done, created = self.run_cleanup(["oaf-smoke-s20", "oaf-smoke-gate-1-drill"])
        self.assertFalse([c for c in self.calls() if "oaf-smoke-s20" in c], self.calls())
        self.assertIn("skipped oaf-smoke-s20", done.stdout)
        self.assertFalse(created.exists())

    def test_recorded_projects_are_torn_down_with_their_maintenance_network(self):
        self.run_cleanup(["oaf-smoke-gate-1-drill", "oaf-smoke-gate-1-upgrade"])
        calls = self.calls()
        for p in ("oaf-smoke-gate-1-drill", "oaf-smoke-gate-1-upgrade"):
            self.assertIn(f"compose -p {p} -f compose.yaml down -v --remove-orphans", calls)
            self.assertIn(f"network rm {p}_oaf-maintenance", calls)
        self.assertIn("compose -p oaf-smoke-gate-1 -f compose.yaml down -v --remove-orphans", calls)

    def test_nothing_recorded_tears_down_only_the_smoke_project(self):
        import subprocess
        subprocess.run([str(SCRIPTS / "gate_cleanup.sh"), "oaf-smoke-gate-1", str(self.dir / "absent")],
                       cwd=ROOT, check=True, capture_output=True, timeout=60)
        self.assertEqual(self.calls(), ["compose -p oaf-smoke-gate-1 -f compose.yaml down -v --remove-orphans"])

    def test_the_workflow_runs_this_script(self):
        wf = (ROOT / ".github" / "workflows" / "release-gate.yml").read_text()
        self.assertIn('scripts/gate_cleanup.sh "$OAF_SMOKE_PROJECT" "$RUNNER_TEMP/gate-created"', wf)
        self.assertIn('OAF_GATE_CREATED="$RUNNER_TEMP/gate-created"', wf)


class PreviousReleaseBuildsItsWorkflowBox(FakeDocker):
    """Release gate run 47272591085: the previous release's first run (a kept install, CI unset)
    builds the workflow box image with BuildKit's SSH mount, and the job-private DOCKER_CONFIG hid
    buildx, so it died on the legacy builder with only a URL to show. The gate names that before
    it spends a first run on it, and the workflow gives the job the host user's plugins."""

    FAKE_GIT = """#!/bin/sh
printf '%s|%s|%s\\n' "$*" "${SSH_AUTH_SOCK-}" "${GIT_SSH_COMMAND-}" >> "$FAKE_GIT_LOG"
case "${SSH_AUTH_SOCK-}|${GIT_SSH_COMMAND-}" in *"$FAKE_GIT_GOOD"*) exit 0 ;; esac
exit 128
"""

    def setUp(self):
        import os
        super().setUp()
        (self.dir / "git").write_text(self.FAKE_GIT)
        (self.dir / "git").chmod(0o755)
        self.git_log = self.dir / "git.log"
        self.git_log.write_text("")
        self.home = self.dir / "home"
        (self.home / ".ssh").mkdir(parents=True)
        self.key = self.home / ".ssh" / "id_ed25519"
        self.key.write_text("not a key\n")
        self._genv = {k: os.environ.get(k) for k in ("FAKE_GIT_LOG", "FAKE_GIT_GOOD")}
        os.environ["FAKE_GIT_LOG"] = str(self.git_log)
        os.environ["FAKE_GIT_GOOD"] = str(self.key)  # by default the key file reads oaf-kernel

    def tearDown(self):
        import os
        for k, v in self._genv.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def env(self, **extra) -> dict:
        import os
        env = {k: v for k, v in os.environ.items() if k != "SSH_AUTH_SOCK"}
        env["HOME"] = str(self.home)
        env.update(extra)
        return env

    def agent(self) -> str:
        import socket
        path = str(self.dir / "agent.sock")
        s = socket.socket(socket.AF_UNIX)
        s.bind(path)
        self.addCleanup(s.close)
        return path

    def tree(self, builds: bool) -> Path:
        tree = self.dir / ("builds" if builds else "older")
        (tree / "scripts").mkdir(parents=True)
        body = 'WF_MODE="${OAF_FIRSTRUN_WORKFLOW_BOX:-}"\n' if builds else "echo no box image\n"
        (tree / "scripts" / "first_run.sh").write_text(body)
        return tree

    def no_buildx(self):
        (self.dir / "docker").write_text(FAKE_DOCKER.replace(
            "exit 0", 'case "$*" in "buildx version") exit 1 ;; esac\nexit 0'))

    def test_a_release_that_builds_it_needs_buildx(self):
        import os
        self.no_buildx()
        env = self.env(DOCKER_CONFIG="/job/docker")
        with self.assertRaisesRegex(ga.GateError, r"needs docker buildx.*DOCKER_CONFIG=/job/docker.*cli-plugins"):
            ga.require_workflow_box_build(self.tree(True), env)
        self.assertIn("buildx version", self.calls())

    def test_with_buildx_it_passes(self):
        ga.require_workflow_box_build(self.tree(True), self.env())
        self.assertIn("buildx version", self.calls())

    def test_a_release_that_never_builds_it_is_not_asked(self):
        self.no_buildx()
        env = self.env()
        ga.require_workflow_box_build(self.tree(False), env)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.git_log.read_text(), "")
        self.assertNotIn("OAF_FIRSTRUN_BUILD_SSH", env)

    # Release gate run 47283740827: the runner's SSH_AUTH_SOCK is an agent holding no key. The
    # previous release's first run prefers that socket over ~/.ssh/id_ed25519, so its git fetch of
    # oaf-box worked (the host's ssh falls back to the key file) while BuildKit's SSH mount
    # forwarded only the empty agent, and `uv sync` could not read oaf-kernel.
    def test_an_agent_that_cannot_read_oaf_kernel_gives_way_to_the_key_file(self):
        env = self.env(SSH_AUTH_SOCK=self.agent())
        ga.require_workflow_box_build(self.tree(True), env)
        self.assertEqual(env["OAF_FIRSTRUN_BUILD_SSH"], str(self.key))
        tried = self.git_log.read_text().splitlines()
        self.assertEqual(len(tried), 2, tried)
        # The agent is asked as the build asks it: no key file of this host's own behind it.
        self.assertIn("IdentityFile=none", tried[0])
        self.assertIn("oaf-kernel", tried[0])
        self.assertIn(f"IdentitiesOnly=yes -i {self.key}", tried[1])

    def test_an_agent_that_reads_oaf_kernel_is_used(self):
        import os
        sock = self.agent()
        os.environ["FAKE_GIT_GOOD"] = sock
        env = self.env(SSH_AUTH_SOCK=sock)
        ga.require_workflow_box_build(self.tree(True), env)
        self.assertEqual(env["OAF_FIRSTRUN_BUILD_SSH"], sock)

    def test_the_gate_s_own_setting_comes_first(self):
        import os
        other = self.dir / "deploy_key"
        other.write_text("k\n")
        os.environ["FAKE_GIT_GOOD"] = str(other)
        env = self.env(SSH_AUTH_SOCK=self.agent())
        ga.require_workflow_box_build(self.tree(True), env, given=str(other))
        self.assertEqual(env["OAF_FIRSTRUN_BUILD_SSH"], str(other))
        self.assertEqual(len(self.git_log.read_text().splitlines()), 1)

    def test_nothing_that_reads_oaf_kernel_is_refused_by_name(self):
        import os
        os.environ["FAKE_GIT_GOOD"] = "nothing-matches-this"
        sock = self.agent()
        env = self.env(SSH_AUTH_SOCK=sock)
        with self.assertRaisesRegex(ga.GateError, rf"reads oaf-kernel.*{sock}.*{self.key}.*OAF_FIRSTRUN_BUILD_SSH"):
            ga.require_workflow_box_build(self.tree(True), env)
        self.assertNotIn("OAF_FIRSTRUN_BUILD_SSH", env)

    def test_the_gate_job_links_the_host_user_s_docker_plugins(self):
        wf = (ROOT / ".github" / "workflows" / "release-gate.yml").read_text()
        gate = wf.split("\n  gate:\n", 1)[1].split("\n  topology:\n", 1)[0]
        self.assertIn('ln -s "$HOME/.docker/cli-plugins" "$RUNNER_TEMP/docker/cli-plugins"', gate)
        self.assertLess(gate.index("cli-plugins"), gate.index("scripts/release_gate.sh"))


class FailedStepLogs(FakeDocker):
    """Release gate run 47304022939: `oaf-admin upgrade` failed at "migrate-api didn't complete
    successfully: exit 1" and the gate tore the install down with nothing of migrate-api's own
    output kept. The log of each one-shot that exited non-zero is printed first, secrets redacted."""

    PS = ('[{"Service":"migrate-api","State":"exited","ExitCode":1},'
          '{"Service":"bootstrap","State":"exited","ExitCode":0},'
          '{"Service":"api","State":"created","ExitCode":0}]')

    def setUp(self):
        super().setUp()
        (self.dir / "docker").write_text(FAKE_DOCKER.replace("exit 0", (
            'case "$*" in *" ps -a --format json"*) printf \'%s\\n\' "$FAKE_PS" ;; '
            '*" logs "*"migrate-api"*) printf \'alembic: running 0042\\npassword=%s\\nKeyError: x\\n\' "$FAKE_SECRET" ;; '
            "esac\nexit 0")))
        import os
        os.environ["FAKE_PS"] = self.PS
        os.environ["FAKE_SECRET"] = SECRET
        self.addCleanup(os.environ.pop, "FAKE_PS", None)
        self.addCleanup(os.environ.pop, "FAKE_SECRET", None)

    def test_release_gate_sh_shows_gate_admin_s_own_lines(self):
        # run_admin keeps only the result line of gate_admin's output; these lines must survive it.
        text = (SCRIPTS / "release_gate.sh").read_text()
        body = text.split("run_admin() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("grep '^gate-admin: ' \"$log\"", body)
        self.assertLess(body.index("grep '^gate-admin: '"), body.index('rm -f "$log"'))

    def test_the_failed_one_shot_s_log_is_kept_and_scrubbed(self):
        stack = ga.Stack(Path("compose.yaml"), "oaf-smoke-gate-1-upgrade", "")
        stack.secret_values.append(SECRET)
        got = ga.failed_one_shot_logs(stack)
        self.assertEqual(sorted(got), ["migrate-api"])
        self.assertIn("KeyError: x", got["migrate-api"])
        self.assertIn("alembic: running 0042", got["migrate-api"])
        self.assertNotIn(SECRET, got["migrate-api"])
        self.assertFalse([c for c in self.calls() if " logs " in f" {c} " and "bootstrap" in c], self.calls())


class PreviousReleaseAsItsCustomersRunIt(FakeDocker):
    """Release gate run 47304022939: the previous release's first run signed oaf/builtin and
    oaf/assistant with a per-run root and stored them -- packages no install of that release has,
    since it pinned no platform root (all zeros: nothing installed). oaf/builtin there was a build
    from before oaf-box recorded its released tool descriptors (released.json), with http.get and
    web.fetch at schema version 1 carrying descriptors oaf-box later changed in place, so this
    release's install refused it (package.manifest_invalid) and migrate-api exited 1. The previous
    release is brought up on its own platform root, as its customers run it."""

    def tree(self, text: str) -> Path:
        tree = self.dir / "prev"
        (tree / "scripts").mkdir(parents=True)
        (tree / "scripts" / "first_run.sh").write_text(text)
        return tree

    def test_a_release_with_the_option_runs_on_its_own_root(self):
        tree = self.tree('PLATFORM_ROOT_MODE="${OAF_FIRSTRUN_PLATFORM_ROOT:-dev}"\n'
                         'WF_MODE="${OAF_FIRSTRUN_WORKFLOW_BOX:-}"\n')
        env = ga.previous_first_run_env(tree, {"PATH": "/bin", "CI": "true", "OAF_X": "1",
                                               "SSH_AUTH_SOCK": "/nowhere"}, "oaf-smoke-gate-1-upgrade")
        self.assertEqual(env["OAF_FIRSTRUN_PLATFORM_ROOT"], "release")
        self.assertEqual(env["OAF_FIRSTRUN_KEEP"], "1")
        self.assertEqual(env["OAF_FIRSTRUN_PROJECT"], "oaf-smoke-gate-1-upgrade")
        self.assertNotIn("CI", env)
        self.assertNotIn("OAF_X", env)
        # Its own root builds no workflow box image: nothing to ask buildx or an SSH key for.
        self.assertEqual(self.calls(), [])
        self.assertNotIn("OAF_FIRSTRUN_BUILD_SSH", env)

    def test_a_release_without_the_option_installed_no_package_anyway(self):
        tree = self.tree("echo first run\n")
        env = ga.previous_first_run_env(tree, {"PATH": "/bin"}, "oaf-smoke-gate-1-upgrade")
        self.assertNotIn("OAF_FIRSTRUN_PLATFORM_ROOT", env)
        self.assertEqual(self.calls(), [])

    def test_the_setup_uses_it(self):
        import inspect
        src = inspect.getsource(ga.Stack.finish_previous_setup)
        self.assertIn("previous_first_run_env(", src)
        self.assertNotIn("require_workflow_box_build(", src)


class TeardownNetwork(FakeDocker):
    """Review round 2: gate_admin's own teardown removes the maintenance network by name."""

    def test_teardown_removes_the_maintenance_network(self):
        stack = ga.Stack(Path("compose.yaml"), "oaf-smoke-gate-1-drill", "")
        stack.owned = True
        self.assertEqual(stack.teardown(), [])
        self.assertIn("network rm oaf-smoke-gate-1-drill_oaf-maintenance", self.calls())



#: A stand-in `docker` for the new release's bootstrap: `compose ... config` answers with the compose
#: file named by $FAKE_CONFIG, `compose ... run` exits $FAKE_RUN_RC after printing $FAKE_RUN_ERR.
FAKE_DOCKER_BOOTSTRAP = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
  *" config --format json"*) cat "$FAKE_CONFIG" ;;
  *" run "*) printf '%s\\n' "${FAKE_RUN_ERR-}" >&2; exit "${FAKE_RUN_RC:-0}" ;;
esac
exit 0
"""

IMG = "ghcr.io/openagenticframework/oaf-api@sha256:" + "1" * 64


class NewBootstrap(FakeDocker):
    """oaf-api#364: on a pre-0.7.0 install, upgrade-check refuses until the NEW release's bootstrap
    has run there. The gate runs it from the new compose file, on the previous project, as the
    operator does."""

    def setUp(self):
        import json
        import os
        super().setUp()
        (self.dir / "docker").write_text(FAKE_DOCKER_BOOTSTRAP)
        self.new = self.dir / "compose.new.yaml"
        self.config = self.dir / "config.json"
        self.config.write_text(json.dumps({"services": {"bootstrap": {"image": IMG}}}))
        for k in ("FAKE_CONFIG", "FAKE_RUN_RC", "FAKE_RUN_ERR"):
            self._env[k] = os.environ.get(k)
        os.environ["FAKE_CONFIG"] = str(self.config)
        os.environ.pop("FAKE_RUN_RC", None)
        os.environ.pop("FAKE_RUN_ERR", None)
        self.stack = ga.Stack(Path("compose.prev.yaml"), "oaf-smoke-gate-1-upgrade", "")
        self.stack.owned = True

    def test_it_runs_the_new_files_bootstrap_on_the_previous_project_without_its_deps(self):
        self.stack.run_new_bootstrap(self.new, IMG)
        runs = [c for c in self.calls() if " run " in c]
        self.assertEqual(runs, [f"compose -p oaf-smoke-gate-1-upgrade -f {self.new} run --rm --no-deps -T "
                                "--label oaf.gate.project=oaf-smoke-gate-1-upgrade bootstrap"])

    def test_a_bootstrap_of_another_image_is_refused_and_never_run(self):
        with self.assertRaises(ga.GateError) as caught:
            self.stack.run_new_bootstrap(self.new, IMG.replace("1" * 64, "2" * 64))
        self.assertIn("not the api image being gated", str(caught.exception))
        self.assertFalse([c for c in self.calls() if " run " in c])

    def test_a_file_without_bootstrap_is_refused(self):
        self.config.write_text('{"services": {"postgres": {"image": "postgres"}}}')
        with self.assertRaises(ga.GateError) as caught:
            self.stack.run_new_bootstrap(self.new, IMG)
        self.assertIn("no bootstrap service", str(caught.exception))

    def test_a_failed_bootstrap_fails_without_quoting_a_password(self):
        # The stack's environment was taken when it was made: set the stand-in's answers there.
        self.stack.env["FAKE_RUN_RC"] = "3"
        self.stack.env["FAKE_RUN_ERR"] = f"made oaf_maint:\n{SECRET}\nERROR: could not grant"
        with self.assertRaises(ga.GateError) as caught:
            self.stack.run_new_bootstrap(self.new, IMG)
        why = str(caught.exception)
        self.assertIn("exited 3", why)
        self.assertIn("could not grant", why)
        self.assertNotIn(SECRET, why)

    def test_the_teardown_downs_the_new_file_as_well(self):
        self.stack.run_new_bootstrap(self.new, IMG)
        self.stack.teardown()
        self.assertIn(f"compose -p oaf-smoke-gate-1-upgrade -f {self.new} down -v --remove-orphans", self.calls())

    def test_the_teardown_downs_the_new_file_even_when_bootstrap_was_refused(self):
        with self.assertRaises(ga.GateError):
            self.stack.run_new_bootstrap(self.new, "another-image")
        self.stack.teardown()
        self.assertIn(f"compose -p oaf-smoke-gate-1-upgrade -f {self.new} down -v --remove-orphans", self.calls())

    def test_the_gate_passes_this_releases_compose_file(self):
        text = (SCRIPTS / "release_gate.sh").read_text()
        call = text[text.index('run_admin "upgrade from the previous release" upgrade'):]
        call = call[:call.index("\nfi")]
        self.assertIn("--new-compose compose.yaml", call)


#: A stand-in `docker` for the network move before the new bootstrap (glue#329): `network inspect`
#: prints the file $FAKE_IPAM (absent: no such network), and `compose ... up` replaces it with
#: $FAKE_IPAM_AFTER when that is set, as Compose recreating the network would.
FAKE_DOCKER_MOVE = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
  *" config --format json"*) cat "$FAKE_CONFIG" ;;
  "network inspect"*) [ -f "$FAKE_IPAM" ] || exit 1; cat "$FAKE_IPAM" ;;
  *" up "*) [ -z "${FAKE_IPAM_AFTER-}" ] || cp "$FAKE_IPAM_AFTER" "$FAKE_IPAM" ;;
esac
exit 0
"""

OLD_IPAM = '[{"Subnet":"172.28.6.0/24","Gateway":"172.28.6.1"}]'
NEW_IPAM = '[{"Subnet":"172.28.6.0/24","IPRange":"172.28.6.128/25","Gateway":"172.28.6.128"}]'


def _cfg(ip_range: str | None = "172.28.6.128/25", **extra) -> dict:
    pool = {"subnet": "172.28.6.0/24"}
    if ip_range:
        pool["ip_range"] = ip_range
    nets = {"internal": {"name": "p_internal", "internal": True, "ipam": {"config": [pool]}}}
    nets.update(extra)
    return {"networks": nets}


class NetworksToMove(unittest.TestCase):
    """glue#329: which networks the new file would make Compose recreate beneath the install."""

    def test_a_range_the_live_network_lacks_is_a_move(self):
        live = {"p_internal": [{"Subnet": "172.28.6.0/24", "Gateway": "172.28.6.1"}]}
        self.assertEqual(ga.networks_to_move(_cfg(), live), ["p_internal"])

    def test_the_same_settings_are_no_move_whatever_gateway_docker_picked(self):
        live = {"p_internal": [{"Subnet": "172.28.6.0/24", "IPRange": "172.28.6.128/25", "Gateway": "172.28.6.128"}]}
        self.assertEqual(ga.networks_to_move(_cfg(), live), [])

    def test_a_range_the_new_file_drops_is_a_move_too(self):
        live = {"p_internal": [{"Subnet": "172.28.6.0/24", "IPRange": "172.28.6.128/25"}]}
        self.assertEqual(ga.networks_to_move(_cfg(ip_range=None), live), ["p_internal"])

    def test_another_subnet_is_a_move(self):
        live = {"p_internal": [{"Subnet": "172.28.8.0/24", "IPRange": "172.28.6.128/25"}]}
        self.assertEqual(ga.networks_to_move(_cfg(), live), ["p_internal"])

    def test_an_absent_network_and_an_external_one_are_not_moves(self):
        cfg = _cfg(ext={"name": "shared", "external": True, "ipam": {"config": [{"subnet": "10.0.0.0/24"}]}})
        self.assertEqual(ga.networks_to_move(cfg, {"p_internal": None, "shared": []}), [])

    def test_a_network_without_address_settings_is_never_a_move(self):
        cfg = {"networks": {"edge": {"name": "p_edge"}}}
        self.assertEqual(ga.networks_to_move(cfg, {"p_edge": [{"Subnet": "172.18.0.0/16"}]}), [])


class InternalRange(unittest.TestCase):
    """glue#329: the range a previous release's kept settings lack, derived as subnets.sh does."""

    def test_the_upper_half(self):
        self.assertEqual(ga.upper_half("172.28.5.0/24"), "172.28.5.128/25")
        self.assertEqual(ga.upper_half("172.28.0.0/24"), "172.28.0.128/25")

    def test_it_is_supplied_from_the_subnet_when_absent(self):
        env = {"OAF_INTERNAL_SUBNET": "172.28.12.0/24"}
        ga.supply_ip_range(env, ["172.28.12.10", "172.28.12.11"])
        self.assertEqual(env["OAF_INTERNAL_IP_RANGE"], "172.28.12.128/25")

    def test_a_range_already_set_is_kept(self):
        env = {"OAF_INTERNAL_SUBNET": "172.28.12.0/24", "OAF_INTERNAL_IP_RANGE": "172.28.12.192/26"}
        ga.supply_ip_range(env, ["172.28.12.200"])
        self.assertEqual(env["OAF_INTERNAL_IP_RANGE"], "172.28.12.192/26")

    def test_a_fixed_address_in_the_upper_half_gets_the_lower_half(self):
        # A runner the operator moved to .200: the upper half would let Docker hand .200 out.
        env = {"OAF_INTERNAL_SUBNET": "172.28.5.0/24"}
        ga.supply_ip_range(env, ["172.28.5.200"])
        self.assertEqual(env["OAF_INTERNAL_IP_RANGE"], "172.28.5.0/25")

    def test_fixed_addresses_in_both_halves_are_refused_naming_the_setting(self):
        env = {"OAF_INTERNAL_SUBNET": "172.28.5.0/24"}
        with self.assertRaises(ga.GateError) as caught:
            ga.supply_ip_range(env, ["172.28.5.11", "172.28.5.200"])
        self.assertIn("set OAF_INTERNAL_IP_RANGE", str(caught.exception))
        self.assertNotIn("OAF_INTERNAL_IP_RANGE", env)

    def test_fixed_addresses_are_read_from_every_service_on_the_network(self):
        cfg = {"services": {
            "runner": {"networks": {"internal": {"ipv4_address": "172.28.5.10"}, "edge": None}},
            "broker": {"networks": {"internal": {"ipv4_address": "172.28.5.11"}}},
            "stub": {"networks": {"internal": {"ipv4_address": "172.28.5.200"}}},
            "api": {"networks": {"internal": None}},
            "ui": {"networks": ["edge"]},
        }}
        self.assertEqual(ga.fixed_addresses(cfg), ["172.28.5.10", "172.28.5.11", "172.28.5.200"])

    def test_a_new_file_with_a_fixed_address_inside_its_range_is_a_conflict(self):
        cfg = _cfg()
        cfg["services"] = {"runner": {"networks": {"internal": {"ipv4_address": "172.28.6.200"}}},
                           "broker": {"networks": {"internal": {"ipv4_address": "172.28.6.11"}}}}
        self.assertEqual(ga.range_conflicts(cfg), ["172.28.6.200 (in internal's ip_range 172.28.6.128/25)"])
        cfg["services"]["runner"]["networks"]["internal"]["ipv4_address"] = "172.28.6.10"
        self.assertEqual(ga.range_conflicts(cfg), [])

    def test_it_matches_subnets_sh(self):
        import subprocess
        done = subprocess.run(["bash", "-c", '. scripts/lib/subnets.sh && pick_subnets && '
                               'printf "%s %s" "$OAF_INTERNAL_SUBNET" "$OAF_INTERNAL_IP_RANGE"'],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            self.skipTest(f"pick_subnets could not run here: {done.stderr.strip()[-200:]}")
        subnet, rng = done.stdout.split()
        self.assertEqual(ga.upper_half(subnet), rng)


class NetworkMoveBeforeBootstrap(FakeDocker):
    """glue#329: when the new file changes `internal`'s address settings, the previous install is
    taken down (never -v) and bootstrap's dependencies started from the new file BEFORE the
    bootstrap run, so `run --no-deps` never recreates the network beneath a running database."""

    def setUp(self):
        import json
        import os
        super().setUp()
        (self.dir / "docker").write_text(FAKE_DOCKER_MOVE)
        self.new = self.dir / "compose.new.yaml"
        cfg = _cfg()
        cfg["services"] = {"bootstrap": {"image": IMG, "depends_on": {"postgres": {"condition": "service_healthy"}}}}
        (self.dir / "config.json").write_text(json.dumps(cfg))
        self.ipam = self.dir / "ipam.json"
        self.after = self.dir / "ipam-after.json"
        self.after.write_text(NEW_IPAM)
        for k in ("FAKE_CONFIG", "FAKE_IPAM", "FAKE_IPAM_AFTER"):
            self._env[k] = os.environ.get(k)
        os.environ["FAKE_CONFIG"] = str(self.dir / "config.json")
        os.environ["FAKE_IPAM"] = str(self.ipam)
        os.environ.pop("FAKE_IPAM_AFTER", None)
        self.stack = ga.Stack(Path("compose.prev.yaml"), "oaf-smoke-gate-1-upgrade", "")
        self.stack.owned = True
        self.stack.env["FAKE_IPAM_AFTER"] = str(self.after)

    def compose_calls(self) -> list[str]:
        return [c for c in self.calls() if c.startswith("compose") and " config " not in c]

    def test_a_changed_range_takes_the_install_down_and_starts_the_deps_from_the_new_file_first(self):
        self.ipam.write_text(OLD_IPAM)
        self.stack.run_new_bootstrap(self.new, IMG)
        p = "compose -p oaf-smoke-gate-1-upgrade"
        self.assertEqual(self.compose_calls(), [
            f"{p} -f compose.prev.yaml down --remove-orphans",
            f"{p} -f {self.new} up -d --no-deps --wait postgres",
            f"{p} -f {self.new} run --rm --no-deps -T --label oaf.gate.project=oaf-smoke-gate-1-upgrade bootstrap",
        ])

    def test_the_move_never_removes_a_volume(self):
        self.ipam.write_text(OLD_IPAM)
        self.stack.run_new_bootstrap(self.new, IMG)
        downs = [c for c in self.compose_calls() if " down" in c]
        self.assertTrue(downs)
        self.assertFalse([c for c in downs if " -v" in c], downs)

    def test_unchanged_settings_leave_the_install_running(self):
        self.ipam.write_text(NEW_IPAM)
        self.stack.run_new_bootstrap(self.new, IMG)
        self.assertEqual([c for c in self.compose_calls() if " run " not in c], [])

    def test_after_a_move_the_database_is_started_from_the_new_file_only(self):
        # Measured on Compose 2.40: a network recreated beneath a running container comes back
        # without the container's service name, so the maintenance override from the previous
        # file (which changes the network back) left `postgres` unreachable to the new release.
        import tempfile
        self.ipam.write_text(OLD_IPAM)
        self.stack.run_new_bootstrap(self.new, IMG)
        self.assertEqual(self.stack.db_compose, self.new)
        self.stack.config = {"services": {"postgres": {"networks": {"internal": {}}}}}
        self.stack.private = Path(tempfile.mkdtemp(dir=self.dir))
        self.stack._wait_healthy = lambda service: None
        self.stack._published = lambda service: ("pg", [{"HostIp": "127.0.0.1"}])
        self.stack.open_maintenance("postgres", "5432")
        self.stack._published = lambda service: ("pg", [])
        self.stack.close_maintenance("postgres")
        ups = [c for c in self.compose_calls() if " up -d --no-deps postgres" in c]
        self.assertEqual(len(ups), 2, ups)
        self.assertFalse([c for c in ups if "compose.prev.yaml" in c], ups)
        self.assertTrue(all(f"-f {self.new}" in c for c in ups), ups)

    def test_without_a_move_the_maintenance_override_uses_the_previous_file(self):
        import tempfile
        self.ipam.write_text(NEW_IPAM)
        self.stack.run_new_bootstrap(self.new, IMG)
        self.assertIsNone(self.stack.db_compose)
        self.stack.config = {"services": {"postgres": {"networks": {"internal": {}}}}}
        self.stack.private = Path(tempfile.mkdtemp(dir=self.dir))
        self.stack._wait_healthy = lambda service: None
        self.stack._published = lambda service: ("pg", [{"HostIp": "127.0.0.1"}])
        self.stack.open_maintenance("postgres", "5432")
        ups = [c for c in self.compose_calls() if " up -d --no-deps postgres" in c]
        self.assertEqual(len(ups), 1, ups)
        self.assertIn("-f compose.prev.yaml", ups[0])

    def test_a_fixed_address_inside_the_new_range_refuses_before_anything_changes(self):
        import json
        self.ipam.write_text(OLD_IPAM)
        cfg = json.loads((self.dir / "config.json").read_text())
        cfg["services"]["runner"] = {"networks": {"internal": {"ipv4_address": "172.28.6.200"}}}
        (self.dir / "config.json").write_text(json.dumps(cfg))
        with self.assertRaises(ga.GateError) as caught:
            self.stack.run_new_bootstrap(self.new, IMG)
        self.assertIn("set OAF_INTERNAL_IP_RANGE", str(caught.exception))
        self.assertEqual(self.compose_calls(), [])

    def test_a_network_still_unmoved_after_the_up_fails_before_bootstrap(self):
        self.ipam.write_text(OLD_IPAM)
        self.stack.env.pop("FAKE_IPAM_AFTER")
        with self.assertRaises(ga.GateError) as caught:
            self.stack.run_new_bootstrap(self.new, IMG)
        self.assertIn("still has the previous release's address settings", str(caught.exception))
        self.assertFalse([c for c in self.compose_calls() if " run " in c])


class UpgradeOrder(unittest.TestCase):
    """The order of main(): the previous release set up to Home by its own first run, then the new
    release's bootstrap, upgrade-check, the upgrade, and the webhook into a run; the drill never
    runs bootstrap; a failed step stops the line before the next, and teardown always runs."""

    def setUp(self):
        import os
        import signal
        self.events: list[str] = []
        self.fail_bootstrap = False
        self.fail_upgrade = False
        events, test = self.events, self

        class FakeStack:
            def __init__(self, compose, project, control):
                self.compose, self.project, self.control = compose, project, control
                self.secret_values = []

            def up(self):
                events.append(f"up {self.compose}")
                return {}

            def finish_previous_setup(self, prev_ref):
                events.append(f"first run {prev_ref}")
                return {}, {"email": "e", "password": "p", "otpauth": "o"}, "phrase"

            def maint_password(self):
                events.append("maint")
                return SECRET

            def run_new_bootstrap(self, compose, image):
                events.append(f"bootstrap {compose} {image}")
                if test.fail_bootstrap:
                    raise ga.GateError("the new release's bootstrap on the previous install exited 1: x")

            def make_private(self):
                events.append("private")
                return Path("/nonexistent/private")

            def open_maintenance(self, service, port):
                events.append("open")
                return "pg", 5555

            def close_maintenance(self, service):
                events.append("close")

            def teardown(self):
                events.append("teardown")
                return []

        def fake_admin(stack, layout, image, root, port, maint, passphrase, argv):
            events.append(f"oaf-admin {argv[0]}")
            out = {"upgrade-check": "upgrade check to 0.7.1 passed", "restore-drill": "restore drill passed"}[argv[0]]
            import subprocess
            return subprocess.CompletedProcess(argv, 0, out + "\n", "")

        def fake_upgrade(stack, layout, ns, root, port, maint, passphrase):
            events.append("oaf-admin upgrade")
            import subprocess
            if test.fail_upgrade:
                return subprocess.CompletedProcess([], 1, "", "upgrade.start_failed\n")
            return subprocess.CompletedProcess([], 0, "upgraded to 0.7.1\n", "")

        def fake_webhook(stack, admin):
            events.append("webhook")
            return "header-key webhook trigger t started run r, which succeeded"

        # The secret assignments release of the database before the upgrade, then after it.
        test.assignments = [1, 2]

        def fake_probe(stack, db_service):
            events.append(f"assignments {db_service}")
            return test.assignments.pop(0)

        layout = {"api_image": "prev-api", "network": "n", "secrets_volume": "s", "db_service": "postgres",
                  "db_port": "5432"}
        self._saved = {k: getattr(ga, k) for k in ("Stack", "vault_layout", "seed_vault", "copy_operator_files",
                                                    "oaf_admin", "upgrade_and_start",
                                                    "webhook_after_upgrade", "probe_assignments",
                                                    "failed_one_shot_logs")}
        ga.Stack = FakeStack
        ga.vault_layout = lambda _cfg: layout
        ga.seed_vault = lambda *a: events.append("seed")
        ga.copy_operator_files = lambda *a: events.append("copy")
        ga.oaf_admin = fake_admin
        ga.upgrade_and_start = fake_upgrade
        ga.webhook_after_upgrade = fake_webhook
        ga.probe_assignments = fake_probe

        def fake_logs(stack):
            events.append("failed logs")
            return {"migrate-api": "alembic: 0042; KeyError: x"}

        ga.failed_one_shot_logs = fake_logs
        self._signals = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        self._cwd = os.getcwd()
        os.environ.pop("OAF_GATE_CONTROL", None)

    def tearDown(self):
        import os
        import signal
        for k, v in self._saved.items():
            setattr(ga, k, v)
        for s, h in self._signals.items():
            signal.signal(s, h)
        os.chdir(self._cwd)

    def upgrade(self) -> int:
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ga.main(["upgrade", "--api-image", IMG, "--to", "0.7.1", "--prev-compose", "/p/compose.yaml",
                          "--prev-ref", "abc", "--new-compose", "/n/compose.yaml",
                          "--project", "oaf-smoke-gate-1-upgrade"])
        self.out = out.getvalue()
        return rc

    def test_bootstrap_runs_between_the_previous_install_and_upgrade_check(self):
        self.assertEqual(self.upgrade(), 0, self.out)
        self.assertEqual(self.events, ["first run abc", "maint", "assignments postgres",
                                       f"bootstrap /n/compose.yaml {IMG}",
                                       "private", "copy", "open", "oaf-admin upgrade-check",
                                       "oaf-admin upgrade", "webhook", "assignments postgres", "close",
                                       "teardown"])
        self.assertTrue(self.out.startswith("PASS upgrade"), self.out)
        self.assertIn("upgraded to 0.7.1", self.out)
        self.assertIn("which succeeded", self.out)
        self.assertTrue(self.out.rstrip().endswith("; secret assignments schema release 1 -> release 2"), self.out)

    def test_an_upgrade_that_lands_on_an_earlier_assignments_release_fails(self):
        # OpenAgenticFramework#671 (M05 item 9): read from both databases, never assumed.
        self.assignments = [2, 1]
        self.assertEqual(self.upgrade(), 1, self.out)
        self.assertTrue(self.out.startswith("FAIL upgrade"), self.out)
        self.assertIn("secret assignments went back from release 2 to release 1", self.out)
        self.assertEqual(self.events[-1], "teardown")

    def test_a_failed_upgrade_fails_the_line_and_fires_no_webhook(self):
        self.fail_upgrade = True
        self.assertEqual(self.upgrade(), 1)
        self.assertNotIn("webhook", self.events)
        self.assertEqual(self.events[-1], "teardown")
        self.assertIn("upgrade.start_failed", self.out)
        # The failed step's own log, read while its container still exists.
        self.assertLess(self.events.index("failed logs"), self.events.index("teardown"))
        self.assertIn("gate-admin: upgrade: migrate-api exited non-zero; the end of its log: "
                      "alembic: 0042; KeyError: x", self.out)

    def test_the_upgrade_seeds_nothing_the_first_run_made_the_key(self):
        self.upgrade()
        self.assertNotIn("seed", self.events)

    def test_the_drill_never_runs_bootstrap(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ga.main(["drill", "--api-image", IMG, "--compose", "compose.yaml",
                          "--project", "oaf-smoke-gate-1-drill"])
        self.assertEqual(rc, 0)
        self.assertFalse([e for e in self.events if e.startswith("bootstrap")], self.events)
        self.assertIn("oaf-admin restore-drill", self.events)

    def test_a_failed_bootstrap_fails_the_line_before_upgrade_check_and_still_tears_down(self):
        self.fail_bootstrap = True
        self.assertEqual(self.upgrade(), 1)
        self.assertNotIn("oaf-admin upgrade-check", self.events)
        self.assertEqual(self.events[-1], "teardown")
        self.assertRegex(self.out, r"^FAIL upgrade from the previous release \(abc with .* with oaf-api 0\.7\.1\): "
                                   r"the new release's bootstrap")

    def test_new_compose_is_required(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ga.main(["upgrade", "--api-image", IMG, "--to", "0.7.1", "--prev-compose", "p", "--prev-ref", "abc",
                     "--project", "oaf-smoke-gate-1-upgrade"])


class UpgradeHelpers(unittest.TestCase):
    """The pure readers the upgrade line uses on the kept first run."""

    def test_stack_env_keeps_only_oaf_settings(self):
        text = ("# Settings of the kept stack p\nexport OAF_API_PORT=41234\n"
                "export OAF_INTERNAL_SUBNET=172.28.4.0/24\nexport PATH=/evil\n")
        self.assertEqual(ga.read_stack_env(text),
                         {"OAF_API_PORT": "41234", "OAF_INTERNAL_SUBNET": "172.28.4.0/24"})

    def test_admin_needs_all_three_fields(self):
        good = "email: a@b\npassword: pw words\ntwo-factor secret (base32): X\notpauth: otpauth://totp/x?secret=X\n"
        self.assertEqual(ga.read_admin(good)["password"], "pw words")
        with self.assertRaises(ga.GateError):
            ga.read_admin("email: a@b\npassword: pw\n")

    def test_the_passphrase_is_the_first_run_constant(self):
        self.assertEqual(ga.first_run_passphrase('X = 1\nPASSPHRASE = "a long phrase"\n'), "a long phrase")
        with self.assertRaises(ga.GateError):
            ga.first_run_passphrase("PASS = 1\n")

    def test_non_api_services_are_every_other_image_but_the_database(self):
        config = {"services": {"api": {"image": "A"}, "worker": {"image": "A"}, "postgres": {"image": "P"},
                               "secrets-init": {"image": "P"}, "triggers": {"image": "T"}, "ui": {"image": "U"}}}
        self.assertEqual(ga.non_api_services(config, "A", "postgres"), ["secrets-init", "triggers", "ui"])


class StderrExcerpt(unittest.TestCase):
    """glue#783 item 2: a GateError kept `stderr.strip()[-300:]`, and Compose's "didn't complete
    successfully" sentence is long and repeats, so the tail was four copies of a line that does not
    say why and the cause printed before it was cut off by construction."""

    CAUSE = 'migrate-api: psycopg.errors.UndefinedColumn: column "owner_id" does not exist'
    # A short project name: a run of 43 token characters, as the real one has, is redacted as a
    # possible generated password (MAINT_SECRET), which is the scrub this keeps, not a cut.
    REPEATED = ('Container oaf-smoke-gate-1-upgrade-migrate-api-1  service "migrate-api" '
                "didn't complete successfully: exit 1")

    def long_stderr(self, secret: str = "") -> str:
        progress = [f"Container oaf-smoke-gate-1-upgrade-step{n}-1  Started {secret}" for n in range(40)]
        return "\n".join([self.CAUSE, *progress, *[self.REPEATED] * 12]) + "\n"

    def test_the_cause_at_the_head_survives_a_long_repeated_tail(self):
        text = self.long_stderr()
        self.assertGreater(len(text), 3000)  # the premise: far over what a FAIL line keeps
        got = ga.stderr_excerpt(text)
        self.assertIn(self.CAUSE, got)
        self.assertIn(self.REPEATED, got)  # the tail is kept too
        self.assertLess(len(got), 1200)
        self.assertRegex(got, r"\[\d+ characters cut\]")  # and the cut is stated

    def test_a_repeated_line_is_said_once_with_its_count(self):
        got = ga.stderr_excerpt("\n".join([self.REPEATED] * 4))
        self.assertEqual(got, f"{self.REPEATED} [x4]")

    def test_short_stderr_is_kept_whole(self):
        self.assertEqual(ga.stderr_excerpt("  first\n\nsecond line\n"), "first; second line")
        self.assertEqual(ga.stderr_excerpt(""), "no output")

    def test_secrets_are_scrubbed_before_the_cut_so_none_is_kept_in_part(self):
        known = "s3cret-value-of-the-run"
        got = ga.stderr_excerpt(self.long_stderr(SECRET) + known, [known])
        self.assertNotIn(known, got)
        self.assertNotIn(SECRET[:20], got)
        self.assertNotIn(SECRET[-20:], got)
        self.assertIn("<redacted>", got)

    def test_a_failed_command_s_gate_error_carries_the_head(self):
        import os
        # From the environment, not the argv: the message names the argv, so a cause on it would pass.
        script = "import os, sys; sys.stderr.write(os.environ['GATE_STDERR']); sys.exit(3)"
        env = {**os.environ, "GATE_STDERR": self.long_stderr()}
        with self.assertRaises(ga.GateError) as caught:
            ga.run([sys.executable, "-c", script], check=True, env=env)
        self.assertIn("exited 3", str(caught.exception))
        self.assertIn(self.CAUSE, str(caught.exception))

    def test_no_gate_error_keeps_only_the_tail_of_stderr(self):
        import re
        text = (SCRIPTS / "gate_admin.py").read_text()
        self.assertEqual(re.findall(r"\.strip\(\)\[-\d+:\]", text), [])


if __name__ == "__main__":
    unittest.main()


FAKE_DOCKER_PSQL = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
  *" exec -T "*"psql"*) printf '%s\\n' "${FAKE_PSQL_OUT-}"; exit "${FAKE_PSQL_RC:-0}" ;;
esac
exit 0
"""


class AssignmentsRelease(unittest.TestCase):
    """OpenAgenticFramework#671 (M05 item 9): the upgrade line names which release of secret
    assignments the pair crossed, read from each database's schema, and an upgrade that lands on an
    earlier one than it started from is a FAIL."""

    def test_every_pair_is_named_and_only_a_step_back_fails(self):
        self.assertEqual(ga.assignments_crossed(0, 0), "secret assignments schema before release 1 -> before release 1")
        self.assertEqual(ga.assignments_crossed(1, 1), "secret assignments schema release 1 -> release 1")
        self.assertEqual(ga.assignments_crossed(1, 2), "secret assignments schema release 1 -> release 2")
        self.assertEqual(ga.assignments_crossed(0, 1), "secret assignments schema before release 1 -> release 1")
        # Only what was read from the two schemas: nothing about containers it did not watch.
        self.assertEqual(ga.assignments_crossed(0, 2), "secret assignments schema before release 1 -> release 2")
        for before, after in ((1, 0), (2, 1), (2, 0)):
            with self.assertRaises(ga.GateError) as refused:
                ga.assignments_crossed(before, after)
            self.assertIn("went back", str(refused.exception))

    def test_only_0_1_or_2_is_an_answer(self):
        for answer, release in (("0\n", 0), ("1", 1), (" 2 \n", 2)):
            self.assertEqual(ga.assignments_release(answer), release)
        for bad in ("", "3", "-1", "release 2", "1\n2"):
            with self.assertRaises(ga.GateError):
                ga.assignments_release(bad)
        with self.assertRaises(ga.GateError) as missing:
            ga.assignments_release("missing\n")
        self.assertIn("cannot read the secret assignments release", str(missing.exception))

    def test_the_probe_reads_the_three_states_of_the_schema(self):
        # The probe is the one statement that decides; a planted reordering or a dropped branch
        # changes which of these it names.
        probe = ga.ASSIGNMENTS_PROBE
        self.assertIn("WHEN to_regclass('m05_tools.connections') IS NULL THEN 'missing'", probe)
        self.assertIn("column_name = 'assignment_required') THEN '0'", probe)
        self.assertIn(
            "WHERE conrelid = to_regclass('m05_tools.connections') "
            "AND conname = 'connections_no_assignment_required_in_release_1') THEN '1' ELSE '2' END",
            probe,
        )


class ProbeAssignments(unittest.TestCase):
    """The probe asks the stack's Postgres over its own socket, and a failure is a FAIL."""

    def setUp(self):
        import os
        import tempfile
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "docker").write_text(FAKE_DOCKER_PSQL)
        (self.dir / "docker").chmod(0o755)
        self.log = self.dir / "docker.log"
        self.log.write_text("")
        self._env = {k: os.environ.get(k) for k in ("PATH", "FAKE_DOCKER_LOG", "FAKE_PSQL_OUT", "FAKE_PSQL_RC")}
        os.environ["PATH"] = f"{self.dir}{os.pathsep}{os.environ.get('PATH', '')}"
        os.environ["FAKE_DOCKER_LOG"] = str(self.log)

    def tearDown(self):
        import os
        import shutil
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_it_asks_the_database_service_as_the_superuser_and_reads_the_answer(self):
        import os
        os.environ["FAKE_PSQL_OUT"] = "1"
        stack = ga.Stack(Path("compose.yaml"), "oaf-smoke-s20-upgrade", "")
        self.assertEqual(ga.probe_assignments(stack, "postgres"), 1)
        [call] = [c for c in self.log.read_text().splitlines() if " exec " in c]
        self.assertIn("-p oaf-smoke-s20-upgrade", call)
        self.assertIn("exec -T postgres psql -U postgres -d oaf -Atc", call)

    def test_a_probe_that_fails_or_answers_nothing_is_a_fail(self):
        import os
        stack = ga.Stack(Path("compose.yaml"), "oaf-smoke-s20-upgrade", "")
        os.environ["FAKE_PSQL_OUT"], os.environ["FAKE_PSQL_RC"] = "", "2"
        with self.assertRaises(ga.GateError):
            ga.probe_assignments(stack, "postgres")
        os.environ["FAKE_PSQL_OUT"], os.environ["FAKE_PSQL_RC"] = "", "0"
        with self.assertRaises(ga.GateError):
            ga.probe_assignments(stack, "postgres")
