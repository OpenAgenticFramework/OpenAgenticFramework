# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/check_upgrade_pins.py (OpenAgenticFramework#607, ruling U6-6).

Run from the repository root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)
"""

import contextlib
import hashlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("check_upgrade_pins", SCRIPTS / "check_upgrade_pins.py")
up = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(up)


def _hex(seed: str) -> str:
    """One seed character -> a stable lowercase-hex string. Pins must be in the manifest's own
    accepted forms, or the generator's parser refuses the fixture rather than the pin."""
    return hashlib.sha256(seed.encode()).hexdigest()


def digest(seed: str) -> str:
    return "sha256:" + _hex(seed)


def commit(seed: str) -> str:
    return _hex(seed)[:40]


def release(*, box: str = "a", minimal: str = "b", opencode: str = "c", api: str = "d",
            workflow: str | None = "e", diagnostic: str = "f") -> str:
    """A manifest in the shape release.yaml has, with each pin driven by one seed character."""
    text = (
        "release: 0.1.0\n"
        "kernel_floor: 0.7.0\n"
        "pieces:\n"
        "  postgres:\n    version: 16.4\n"
        f"    image: docker.io/library/postgres@{digest('0')}\n    kernel: none\n"
        f"  api:\n    version: 0.8.4+{commit(api)[:7]}\n    commit: {commit(api)}\n"
        f"    image: ghcr.io/openagenticframework/oaf-api@{digest(api)}\n    kernel: 0.8.0\n"
        f"  ui:\n    version: 0.1.0\n"
        f"    image: ghcr.io/openagenticframework/oaf-ui@{digest('1')}\n    kernel: none\n"
        f"  engines-minimal:\n    version: 0.4.0+{commit(minimal)[:7]}\n    commit: {commit(minimal)}\n"
        f"    image: ghcr.io/openagenticframework/oaf-engines-minimal@{digest(minimal)}\n    kernel: 0.8.0\n"
        f"  engines-opencode:\n    version: 0.1.0+{commit(opencode)[:7]}\n    commit: {commit(opencode)}\n"
        f"    image: ghcr.io/openagenticframework/oaf-engines-opencode@{digest(opencode)}\n    kernel: 0.8.0\n"
        f"  box-diagnostic:\n    version: 0.1.0\n"
        f"    image: ghcr.io/openagenticframework/oaf-box-diagnostic@{digest(diagnostic)}\n    kernel: 0.8.0\n"
        f"  box:\n    version: 0.1.0+{commit(box)[:7]}\n    commit: {commit(box)}\n    kernel: 0.8.0\n"
    )
    if workflow is not None:
        text += (f"  box-workflow:\n    version: 0.1.0\n"
                 f"    image: ghcr.io/openagenticframework/oaf-box-workflow@{digest(workflow)}\n"
                 f"    kernel: 0.8.0\n")
    return text


class Changes(unittest.TestCase):
    def test_an_identical_pair_changes_nothing_and_covers_nothing(self):
        found = up.changes(up.read(release()), up.read(release()))
        self.assertEqual(found, [])
        self.assertEqual(up.covers(found), set())

    def test_a_new_oaf_box_commit_is_a_box_change(self):
        found = up.changes(up.read(release(box="a")), up.read(release(box="z")))
        self.assertEqual({c.piece for c in found}, {"box"})
        self.assertIn("commit", {c.field for c in found})
        self.assertEqual(up.covers(found), {"box"})

    def test_a_new_engines_minimal_image_is_an_engines_change(self):
        found = up.changes(up.read(release(minimal="b")), up.read(release(minimal="z")))
        self.assertEqual(up.covers(found), {"engines"})

    def test_opencode_counts_as_an_engines_change_too(self):
        found = up.changes(up.read(release(opencode="c")), up.read(release(opencode="z")))
        self.assertEqual(up.covers(found), {"engines"})

    def test_a_new_workflow_box_image_is_a_box_image_change(self):
        found = up.changes(up.read(release(workflow="e")), up.read(release(workflow="z")))
        self.assertEqual(up.covers(found), {"box-image"})

    def test_a_new_api_image_alone_covers_nothing_the_assistant_depends_on(self):
        found = up.changes(up.read(release(api="d")), up.read(release(api="z")))
        self.assertEqual({c.piece for c in found}, {"api"})
        self.assertEqual(up.covers(found), set())

    def test_a_box_version_bump_without_a_new_commit_is_not_a_box_change(self):
        # The identity of an oaf-box build is its commit; `version` carries the short form of it.
        old = release(box="a")
        new = old.replace(f"    version: 0.1.0+{commit('a')[:7]}\n",
                          f"    version: 0.1.1+{commit('a')[:7]}\n")
        self.assertNotEqual(old, new)
        found = up.changes(up.read(old), up.read(new))
        self.assertEqual([(c.piece, c.field) for c in found], [("box", "version")])
        self.assertEqual(up.covers(found), set())

    def test_the_27_nov_pair_covers_box_and_engines(self):
        found = up.changes(up.read(release(box="a", minimal="b")),
                           up.read(release(box="z", minimal="y")))
        self.assertEqual(up.covers(found), {"box", "engines"})

    def test_a_piece_that_appears_is_a_change_of_its_own(self):
        found = up.changes(up.read(release(workflow=None)), up.read(release()))
        self.assertEqual({c.piece for c in found}, {"box-workflow"})
        self.assertIn(("box-workflow", "image", None), [(c.piece, c.field, c.old) for c in found])
        self.assertEqual(up.covers(found), {"box-image"})

    def test_a_piece_that_disappears_is_a_change_of_its_own(self):
        found = up.changes(up.read(release()), up.read(release(workflow=None)))
        self.assertEqual({c.piece for c in found}, {"box-workflow"})
        self.assertIn(("box-workflow", "image", None), [(c.piece, c.field, c.new) for c in found])
        self.assertEqual(up.covers(found), {"box-image"})

    def test_the_runner_check_image_is_not_a_box_the_assistant_runs(self):
        # busybox, pulled for setup step 6 and deliberately kept out of the allowlist
        # (scripts/gen_compose.py, RUNNER_CHECK_PIECE), so a change to it proves nothing here.
        self.assertNotIn("runner-check", up.BOX_IMAGE_PIECES)
        self.assertNotIn("runner-check", up.ENGINE_PIECES)

    def test_every_piece_name_it_watches_is_a_piece_name_the_generator_knows(self):
        import gen_compose
        known = set(gen_compose.KNOWN_PIECES) | set(gen_compose.LIBRARY_PIECES)
        self.assertTrue(up.ENGINE_PIECES | up.BOX_IMAGE_PIECES | {up.BOX_LIBRARY_PIECE} <= known)


def last(done: subprocess.CompletedProcess) -> str:
    """The verdict is the last line; the change list comes before it."""
    return done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""


class Require(unittest.TestCase):
    def run_cli(self, frm: str, to: str, *args: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "from.yaml", Path(d) / "to.yaml"
            a.write_text(frm)
            b.write_text(to)
            return subprocess.run([sys.executable, "-I", str(SCRIPTS / "check_upgrade_pins.py"),
                                   str(a), str(b), *args],
                                  capture_output=True, text=True, timeout=60)

    def test_with_no_require_it_reports_what_changed_and_exits_zero(self):
        done = self.run_cli(release(box="a"), release(box="z"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("covers: box", done.stdout)
        self.assertIn("box: commit", done.stdout)

    def test_with_no_require_a_pair_that_covers_nothing_says_so_and_still_exits_zero(self):
        done = self.run_cli(release(), release(api="z"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("covers: nothing", done.stdout)

    def test_box_and_engines_passes_only_when_both_changed(self):
        done = self.run_cli(release(box="a", minimal="b"), release(box="z", minimal="y"),
                            "--require", "box-and-engines")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(last(done).startswith("PASS "), done.stdout)

    def test_box_and_engines_fails_when_only_the_box_changed(self):
        done = self.run_cli(release(box="a"), release(box="z"), "--require", "box-and-engines")
        self.assertEqual(done.returncode, 1)
        self.assertTrue(last(done).startswith("FAIL "), done.stdout)
        self.assertIn("no engines image", done.stdout)

    def test_engines_only_passes_with_the_box_unchanged(self):
        done = self.run_cli(release(minimal="b"), release(minimal="z"), "--require", "engines-only")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(last(done).startswith("PASS "), done.stdout)

    def test_engines_only_fails_when_the_box_changed_too(self):
        done = self.run_cli(release(box="a", minimal="b"), release(box="z", minimal="y"),
                            "--require", "engines-only")
        self.assertEqual(done.returncode, 1)
        self.assertTrue(last(done).startswith("FAIL "), done.stdout)
        self.assertIn("box", done.stdout)

    def test_engines_only_fails_when_no_engines_image_changed(self):
        done = self.run_cli(release(), release(api="z"), "--require", "engines-only")
        self.assertEqual(done.returncode, 1)
        self.assertIn("no change of an engines image", done.stdout)

    def test_a_commit_is_printed_whole_so_two_pins_never_look_equal(self):
        # Two oaf-box commits can share a long prefix; a truncated pair would read as no change.
        done = self.run_cli(release(box="a"), release(box="z"))
        self.assertIn(commit("a"), done.stdout)
        self.assertIn(commit("z"), done.stdout)

    def test_a_manifest_it_cannot_read_is_a_failure_never_a_pass(self):
        done = self.run_cli("release: 0.1.0\npieces:\n  api:\n    nonsense: yes\n", release())
        self.assertEqual(done.returncode, 1)
        self.assertTrue(last(done).startswith("FAIL "), done.stdout)

    def test_a_missing_file_is_a_failure_never_a_pass(self):
        done = subprocess.run([sys.executable, "-I", str(SCRIPTS / "check_upgrade_pins.py"),
                               "/nonexistent/from.yaml", "/nonexistent/to.yaml"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(last(done).startswith("FAIL "), done.stdout)

    def test_an_unknown_require_is_a_usage_error(self):
        done = self.run_cli(release(), release(), "--require", "whatever")
        self.assertEqual(done.returncode, 2)


def without(text: str, piece: str, field: str | None = None) -> str:
    """The manifest without one piece, or without one field of it."""
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        if not line.startswith("    "):
            inside = line == f"  {piece}:\n"
            if inside and field is None:
                continue
        elif inside and (field is None or line.startswith(f"    {field}:")):
            continue
        out.append(line)
    assert "".join(out) != text
    return "".join(out)


class CannotCompare(unittest.TestCase):
    """What a manifest does not say is unknown: never "unchanged", never "changed"."""

    OTHERS = ("engines-opencode", "box-diagnostic", "box-workflow")

    def run_cli(self, frm: str, to: str, *args: str) -> subprocess.CompletedProcess:
        return Require.run_cli(self, frm, to, *args)

    def assert_unknown(self, done, *says):
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertTrue(last(done).startswith("FAIL "), done.stdout)
        self.assertNotIn("covers:", done.stdout)
        for text in says:
            self.assertIn(text, last(done))

    def test_a_required_piece_missing_on_one_side_is_unknown(self):
        for piece in ("box", "engines-minimal"):
            for old, new in ((without(release(), piece), release()),
                             (release(), without(release(), piece))):
                with self.subTest(piece=piece, old_has=f"  {piece}:" in old):
                    self.assert_unknown(self.run_cli(old, new), "cannot compare",
                                        f"it names no {piece} piece")

    def test_a_required_piece_missing_on_both_sides_is_unknown(self):
        for piece in ("box", "engines-minimal"):
            with self.subTest(piece=piece):
                text = without(release(), piece)
                done = self.run_cli(text, text)
                self.assert_unknown(done, "cannot compare")
                self.assertEqual(last(done).count(f"it names no {piece} piece"), 2)

    def test_a_missing_box_fails_a_requirement_too(self):
        old = without(release(minimal="b"), "box")
        for require in up.REQUIREMENTS:
            with self.subTest(require=require):
                done = self.run_cli(old, without(release(minimal="z"), "box"), "--require", require)
                self.assert_unknown(done, "cannot compare")

    def test_a_watched_piece_without_its_field_in_the_file_is_unknown(self):
        # The manifest parser refuses these itself; what matters here is the exit and the line.
        for piece, field in (("box", "commit"), *((p, "image") for p in ("engines-minimal",
                                                                        *self.OTHERS))):
            for old, new in ((without(release(), piece, field), release()),
                             (release(), without(release(), piece, field)),
                             (without(release(), piece, field),) * 2):
                with self.subTest(piece=piece):
                    self.assert_unknown(self.run_cli(old, new), piece)

    def test_a_watched_piece_without_its_field_is_unknown_whoever_read_it(self):
        # Not only the parser's to refuse: the comparison must not read "no value" as a value.
        whole = up.read(release())
        for piece, field in up.COVERING_FIELD.items():
            if piece not in whole:
                continue
            bad = {**whole, piece: {k: v for k, v in whole[piece].items() if k != field}}
            for sides in ((bad, whole), (whole, bad), (bad, bad)):
                with self.subTest(piece=piece), tempfile.TemporaryDirectory() as d:
                    paths = [str(Path(d) / "a"), str(Path(d) / "b")]
                    for path in paths:
                        Path(path).write_text("")
                    out = io.StringIO()
                    with (mock.patch.object(up, "read", side_effect=list(sides)),
                          contextlib.redirect_stdout(out)):
                        self.assertEqual(up.main(paths), 1, out.getvalue())
                    self.assertIn(f"its {piece} piece has no", out.getvalue())
                    self.assertNotIn("covers:", out.getvalue())

    def test_an_image_with_no_digest_is_unknown(self):
        bad = {**up.read(release()), "engines-minimal": {"image": "ghcr.io/x/engines:latest"}}
        self.assertEqual(up.uncomparable(bad), ["its engines-minimal piece has no image digest"])

    def test_the_other_images_may_be_absent_by_the_generators_rule(self):
        # "A piece is emitted only when release.yaml pins it": no pin, no such image, which is known.
        for piece in self.OTHERS:
            what = "engines" if piece.startswith("engines-") else "box-image"
            with self.subTest(piece=piece):
                absent = without(release(), piece)
                self.assertEqual(last(self.run_cli(absent, release())), f"covers: {what}")
                self.assertEqual(last(self.run_cli(release(), absent)), f"covers: {what}")
                self.assertEqual(last(self.run_cli(absent, absent)), "covers: nothing")


class TheGateLine(unittest.TestCase):
    """The release gate's upgrade line says what the pair it ran actually crossed, so a PASS can
    no longer be read as "the upgrade across a box change passed" (ruling U6-6)."""

    def setUp(self):
        self.text = (SCRIPTS / "release_gate.sh").read_text()

    def test_the_gate_compares_the_previous_releases_pins_with_this_script(self):
        self.assertIn('git show "$prev:release.yaml"', self.text)
        self.assertIn('python3 -I scripts/check_upgrade_pins.py "$prev_release" release.yaml',
                      self.text)

    def test_what_it_found_is_appended_to_the_upgrade_line_and_is_no_line_of_its_own(self):
        self.assertIn('record "$line${extra:+; $extra}"', self.text)
        self.assertIn('extra="$pins_text"', self.text)
        # A line of its own would fail the gate a second time for an upgrade that already failed,
        # and would have to PASS on a pair that changes neither, which proves nothing.
        self.assertNotIn("upgrade coverage", self.text)

    def test_it_sets_a_variable_instead_of_printing(self):
        # `extra=$(pins)` would run it in a subshell, so the temporary manifest it makes would be
        # invisible to the trap that removes it.
        self.assertNotIn("extra=$(pins)", self.text)
        self.assertIn("pins_text=", self.text)

    def test_the_text_is_cleared_before_the_next_recorded_line(self):
        upgrade = self.text.index('run_admin "upgrade from the previous release"')
        self.assertIn('extra=""', self.text[upgrade:upgrade + 400])

    def test_the_temporary_manifest_is_removed_on_the_interrupt_path_too(self):
        self.assertEqual(self.text.count('[ -z "$prev_release" ] || rm -f "$prev_release"'), 2)
        stop = self.text.index("stop_admin() {")
        self.assertIn('rm -f "$prev_release"', self.text[stop:self.text.index("exit 130")])


#: Stand-ins for what the gate drives; each is written into a throwaway checkout, so the gate's own
#: shell runs for real and nothing else does.
FAKE_GATE_ADMIN = """import os, sys
if sys.argv[1] == "prev-release":
    if os.environ["FAKE_PREV"]:
        print(os.environ["FAKE_PREV"])
    else:
        print("main pins no earlier oaf-api"); sys.exit(1)
elif sys.argv[1] == "check-prev":
    if os.environ["FAKE_REFUSE"]:
        print(os.environ["FAKE_REFUSE"]); sys.exit(1)
elif sys.argv[1] == "drill":
    print("PASS restore drill")
else:
    open(os.environ["FAKE_LOG"], "a").write(" ".join(sys.argv) + "\\n")
    print("PASS upgrade from the previous release")
"""


class TheGateRun(unittest.TestCase):
    """The gate's own script, run over stand-ins: an upgrade whose coverage is unknown is NOT RUN
    and fails the gate, never a PASS with a remark."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        scripts = self.root / "scripts"
        scripts.mkdir(parents=True)
        for name in ("release_gate.sh", "check_upgrade_pins.py", "gen_compose.py"):
            shutil.copy(SCRIPTS / name, scripts / name)
        shutil.copy(ROOT / "engines.json", self.root / "engines.json")  # read beside the manifest
        (scripts / "gate_admin.py").write_text(FAKE_GATE_ADMIN)
        for name in ("check_kernel_major.py", "check_image_kernels.py"):
            (scripts / name).write_text("")
        for name in ("check_compose_drift.sh", "check_platform_packages.sh", "smoke.sh", "first_run.sh"):
            (scripts / name).write_text("#!/bin/sh\nexit 0\n")
            (scripts / name).chmod(0o755)
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        docker = self.bin / "docker"
        docker.write_text("#!/bin/sh\necho '{restore-drill,upgrade-check}'\n")
        docker.chmod(0o755)
        self.log = Path(self.tmp.name) / "log"
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.email=t@example.test", "-c", "user.name=t", *args],
                              cwd=self.root, check=True, capture_output=True, text=True,
                              timeout=60).stdout.strip()

    def gate(self, previous: str | None, *, prev: bool = True, override: str = "", refuse: str = ""):
        """Run the gate on a release whose previous one has ``previous`` as its release.yaml."""
        (self.root / "compose.yaml").write_text("services: {}\n")
        if previous is not None:
            (self.root / "release.yaml").write_text(previous)
        self.git("add", ".")
        self.git("commit", "-qm", "previous")
        ref = self.git("rev-parse", "HEAD")
        # gen_compose --images reads the whole manifest; the repository's own is one it accepts.
        (self.root / "release.yaml").write_text((ROOT / "release.yaml").read_text())
        self.git("add", ".")
        self.git("commit", "-qm", "this release", "--allow-empty")
        env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "TMPDIR": self.tmp.name,
               "FAKE_PREV": ref if prev else "", "FAKE_LOG": str(self.log)}
        for name in ("OAF_GATE_PREV_REF", "OAF_SMOKE_EXTRA_COMPOSE"):
            env.pop(name, None)
        env["FAKE_REFUSE"] = refuse
        if override:
            env["OAF_GATE_PREV_REF"] = override
        done = subprocess.run(["bash", "scripts/release_gate.sh"], cwd=self.root, env=env,
                              capture_output=True, text=True, timeout=120)
        lines = [x for x in done.stdout.splitlines() if "upgrade from the previous release" in x]
        self.assertTrue(lines, done.stdout + done.stderr)
        return done, lines[-1]

    def assert_not_run(self, done, line):
        self.assertTrue(line.startswith("NOT RUN upgrade from the previous release ("), line)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual(done.stdout.splitlines()[-1], "release gate: FAIL")
        self.assertFalse(self.log.exists(), "the upgrade ran")

    def test_a_known_coverage_passes_and_is_on_the_line(self):
        done, line = self.gate((ROOT / "release.yaml").read_text())
        self.assertEqual(line, "PASS upgrade from the previous release; covers: nothing")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(self.log.exists())

    def test_a_failing_platform_packages_check_fails_the_gate(self):
        # OpenAgenticFramework#731: the gate records the platform packages check and depends on
        # it. Proved from the failing side; the passing side is the test above.
        stub = self.root / "scripts" / "check_platform_packages.sh"
        stub.write_text("#!/bin/sh\necho 'FAIL rule 2: planted'\nexit 1\n")
        done, _ = self.gate((ROOT / "release.yaml").read_text())
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("FAIL rule 2: planted", done.stdout)
        self.assertIn("FAIL platform-packages (the lines above say which rule or control)",
                      done.stdout.split("--- release gate")[-1])
        self.assertEqual(done.stdout.splitlines()[-1], "release gate: FAIL")

    def test_a_previous_release_with_no_manifest_is_not_run_and_fails_the_gate(self):
        done, line = self.gate(None)
        self.assert_not_run(done, line)
        self.assertIn("coverage unknown", line)
        self.assertIn("has no release.yaml", line)

    def test_a_manifest_that_cannot_be_compared_is_not_run_and_fails_the_gate(self):
        done, line = self.gate("release: 0.1.0\npieces:\n  api:\n    nonsense: yes\n")
        self.assert_not_run(done, line)
        self.assertIn("could not be compared", line)

    def test_a_previous_release_with_no_box_piece_is_not_run_and_fails_the_gate(self):
        done, line = self.gate(without((ROOT / "release.yaml").read_text(), "box"))
        self.assert_not_run(done, line)
        self.assertIn("could not be compared", line)

    def test_a_checker_that_prints_no_verdict_is_not_run_and_fails_the_gate(self):
        (self.root / "scripts" / "check_upgrade_pins.py").write_text("")
        done, line = self.gate((ROOT / "release.yaml").read_text())
        self.assert_not_run(done, line)
        self.assertIn("could not be compared", line)

    def test_no_previous_release_keeps_its_own_reason(self):
        done, line = self.gate((ROOT / "release.yaml").read_text(), prev=False)
        self.assert_not_run(done, line)
        self.assertIn("main pins no earlier oaf-api", line)
        self.assertNotIn("coverage", line)

    def test_the_override_is_the_ref_the_upgrade_starts_from(self):
        done, line = self.gate((ROOT / "release.yaml").read_text(), prev=False, override="HEAD~1")
        self.assertEqual(line, "PASS upgrade from the previous release; covers: nothing")
        self.assertIn("--prev-ref HEAD~1 ", self.log.read_text())

    def test_a_refused_override_is_not_run_and_never_falls_back_to_the_tag(self):
        done, line = self.gate((ROOT / "release.yaml").read_text(), override="HEAD~1", refuse="planted reason")
        self.assert_not_run(done, line)
        self.assertIn("OAF_GATE_PREV_REF: planted reason", line)

    def test_an_override_on_the_gated_commit_is_not_run(self):
        done, line = self.gate((ROOT / "release.yaml").read_text(), override="HEAD")
        self.assert_not_run(done, line)
        self.assertIn("HEAD is the commit being gated", line)


class AgainstTheRepository(unittest.TestCase):
    def test_it_reads_this_repositorys_own_release_manifest(self):
        pieces = up.read((ROOT / "release.yaml").read_text())
        self.assertIn("box", pieces)
        self.assertIn("engines-minimal", pieces)
        self.assertEqual(up.changes(pieces, pieces), [])


if __name__ == "__main__":
    unittest.main()
