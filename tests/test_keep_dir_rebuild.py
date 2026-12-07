# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A kept install rebuilt under the same project name gets past writing admin.txt (glue#543).

teardown.sh removes the stack and leaves ``~/.oaf-firstrun/<project>/`` behind, and the browser
suite creates ``admin.txt`` there with ``O_EXCL``. A second kept run under the same name therefore
failed minutes in, after setup had succeeded, with ``File exists: '/keep/admin.txt'``.

These tests RUN the script's own keep-directory block -- cut from ``first_run.sh`` at its real
boundaries, not re-typed here -- under a throwaway ``HOME``, then make the exclusive create the
suite makes. Against the script before the fix the planted ``admin.txt`` is still in place and that
create raises ``FileExistsError``, which is the failure the issue measured.
"""

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "first_run.sh"
PROJECT = "oaf-smoke-keep543-test"


def _keep_prefix() -> str:
    """``fail``, ``write_teardown`` and the keep block, exactly as the script has them."""
    text = SCRIPT.read_text()
    fail = next(line for line in text.splitlines() if line.startswith("fail() {"))
    start = text.index("write_teardown() {")
    writer = text[start : text.index("\n}\n", start) + 3]
    block_start = text.index('KEEP="${OAF_FIRSTRUN_KEEP:-0}"')
    block = text[block_start : text.index("\ncleanup() {", block_start)]
    return "\n".join(["set -u", fail, writer, block, ""])


class KeepDirRebuild(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="keep543-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.home)], check=False)
        self.keep = self.home / ".oaf-firstrun" / PROJECT

    def _run(self, keep: str = "1") -> subprocess.CompletedProcess:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home),
               "PROJECT": PROJECT, "OAF_FIRSTRUN_KEEP": keep}
        script = f'PROJECT="$PROJECT"\n{_keep_prefix()}'
        return subprocess.run(["bash", "-c", script], env=env, text=True, capture_output=True,
                              timeout=30)

    def _write_admin_like_the_suite(self) -> None:
        # The same open e2e/first_run/test_first_run.py makes.
        fd = os.open(self.keep / "admin.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            out.write("new sign-in\n")

    def _old_dirs(self) -> list[Path]:
        return sorted(self.keep.parent.glob(f"{PROJECT}.old.*"))

    def test_a_rebuild_over_a_left_keep_dir_gets_past_admin_txt(self) -> None:
        # What teardown.sh leaves behind, as the issue lists it.
        self.keep.mkdir(parents=True)
        for name, body in [("admin.txt", "old sign-in\n"), ("compose.args", "-f\ncompose.yaml\n"),
                           ("stack.env", "X=1\n"), ("teardown.sh", "#!/bin/bash\n")]:
            (self.keep / name).write_text(body)
        done = self._run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self._write_admin_like_the_suite()  # raised FileExistsError before the fix
        self.assertEqual((self.keep / "admin.txt").read_text(), "new sign-in\n")
        self.assertTrue((self.keep / "teardown.sh").is_file())
        self.assertEqual(self.keep.stat().st_mode & 0o777, 0o700)

    def test_the_old_sign_in_is_moved_aside_not_deleted(self) -> None:
        self.keep.mkdir(parents=True)
        (self.keep / "admin.txt").write_text("old sign-in\n")
        done = self._run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        old = self._old_dirs()
        self.assertEqual(len(old), 1, old)
        self.assertRegex(old[0].name, rf"^{PROJECT}\.old\.\d+$")
        self.assertEqual((old[0] / "admin.txt").read_text(), "old sign-in\n")
        self.assertIn(str(old[0]), done.stdout)

    def test_an_existing_target_fails_instead_of_nesting(self) -> None:
        self.keep.mkdir(parents=True)
        (self.keep / "admin.txt").write_text("old sign-in\n")
        # A bare `mv dir existing-dir` would move the keep dir INTO it and carry on. Plant every
        # epoch this run could pick so the collision is certain.
        now = int(time.time())
        for t in range(now - 1, now + 30):
            (self.keep.parent / f"{PROJECT}.old.{t}").mkdir()
        done = self._run()
        self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("already exists", done.stdout)
        self.assertEqual((self.keep / "admin.txt").read_text(), "old sign-in\n")

    def test_a_first_run_moves_nothing(self) -> None:
        done = self._run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self._old_dirs(), [])
        self.assertTrue((self.keep / "teardown.sh").is_file())
        self._write_admin_like_the_suite()

    def test_a_run_that_does_not_keep_leaves_the_dir_alone(self) -> None:
        self.keep.mkdir(parents=True)
        (self.keep / "admin.txt").write_text("old sign-in\n")
        done = self._run(keep="0")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self._old_dirs(), [])
        self.assertEqual((self.keep / "admin.txt").read_text(), "old sign-in\n")


if __name__ == "__main__":
    unittest.main()
