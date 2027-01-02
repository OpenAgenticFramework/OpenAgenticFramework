# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians
"""scripts/scheduled_backup.sh (#260): a whole backup that leaves the install's containers alone.

A stand-in ``docker`` answers for the install and writes down every call. ``oaf-admin`` and ``aws``
are stand-ins too, so this shows what the script asks for and cleans up, not that a dump is good.
"""

import os
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "scheduled_backup.sh"

DOCKER = r"""#!/bin/sh
echo "$*" | tr '\n' ' ' >> "$T/docker.calls"; echo >> "$T/docker.calls"
env | grep -c 's3cret' >> "$T/docker.saw_password"
case "$1 $2" in
  "compose ps") cat "$T/container" ;;
  "inspect "*)
    [ -e "$T/inspect_fails" ] && exit 1
    case "$*" in
      *compose.project*) echo proj ;;
      *Config.Image*) echo pg-image ;;
      *IPAddress*) echo "$ADDRESS" ;;
    esac ;;
  "run --rm")
    [ -e "$T/copy_fails" ] && exit 1
    for a in "$@"; do case $a in *:/out) out=${a%:/out} ;; esac; done
    # The container's own script, on this host: its two fixed folders become these.
    while [ "$1" != -c ]; do shift; done
    exec sh -c "$(echo "$2" | sed "s#/out/#$out/#g; s#/src/#$T/src/#g")" sh "$4" ;;
esac
"""

ADMIN = r"""#!/bin/sh
env | grep '^OAF_' | sort > "$T/admin.env"
ls "$OAF_MASTER_KEY_DIR" > "$T/admin.keys"
stat -c %a "$(dirname "$OAF_MASTER_KEY_DIR")" > "$T/admin.mode"
[ -e "$T/admin_hangs" ] && { echo $$ > "$T/admin.started"; exec sleep 30; }
[ -e "$T/stubborn_hangs" ] && { trap '' TERM; echo $$ > "$T/stubborn.started"; while :; do sleep 1; done; }
[ -e "$T/admin_fails" ] && exit 9
mkdir -p "$3"; echo {} > "$3/manifest.json"; echo rows > "$3/postgres.dump"
"""

# The copy can hang, and giving the files away is only written down: a test is not root.
CP = r"""#!/bin/sh
[ -e "$T/copy_hangs" ] && { echo $$ > "$T/copy.started"; exec sleep 30; }
exec /bin/cp "$@"
"""

CHOWN = r"""#!/bin/sh
echo "$*" >> "$T/chown.calls"
"""

AWS = r"""#!/bin/sh
[ "$2" = ls ] && { echo "d t 1 run/manifest.json"; echo "d t 1 run/postgres.dump"; }
exit 0
"""


class ScheduledBackup(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        (self.t / "bin").mkdir()
        (self.t / "home").mkdir()
        (self.t / "container").write_text("abc123\n")
        for name in ("keys/k", "files/f", "secrets/oaf_vault_service.password"):
            (self.t / "src" / name).parent.mkdir(parents=True)
            (self.t / "src" / name).write_text("x\n")
        for name, body in (("docker", DOCKER), ("oaf-admin", ADMIN), ("aws", AWS),
                           ("cp", CP), ("chown", CHOWN)):
            path = self.t / "bin" / name
            path.write_text(body)
            path.chmod(0o755)
        self.env = {
            "PATH": f"{self.t}/bin:/usr/bin:/bin", "HOME": str(self.t / "home"), "T": str(self.t),
            "ADDRESS": "127.0.0.1", "OAF_MAINT_PASSWORD": "s3cret-_pw",
            "OAF_BACKUP_SPACES_BUCKET": "s3://bucket", "OAF_BACKUP_STAMP": "run",
            "OAF_BACKUP_LOCAL_DIR": str(self.t / "staging"),
        }

    def postgres(self) -> None:
        """Something on port 5432 of an address of this host's that nothing else uses."""
        for last in range(2, 250):
            listener = socket.socket()
            try:
                listener.bind((f"127.9.60.{last}", 5432))
            except OSError:
                listener.close()
                continue
            listener.listen()
            self.addCleanup(listener.close)
            self.env["ADDRESS"] = f"127.9.60.{last}"
            return
        self.fail("no free loopback address")

    def run_script(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(SCRIPT)], env=self.env, cwd=self.t, text=True,
                              capture_output=True, timeout=60)

    def calls(self) -> list[str]:
        path = self.t / "docker.calls"
        return path.read_text().splitlines() if path.exists() else []

    def assert_closed(self) -> None:
        self.assertEqual(list((self.t / "home").iterdir()), [], "the copied keys were left behind")

    def test_a_backup_changes_no_container_of_the_install(self) -> None:
        self.postgres()
        done = self.run_script()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("backup complete: s3://bucket/run", done.stdout)
        # Every docker call, by its verb: it reads, and runs one container of its own, with no
        # network, which the install does not know.
        verbs = [" ".join(c.split()[:2]) for c in self.calls()]
        self.assertEqual(verbs, ["compose ps", "inspect abc123", "inspect abc123", "inspect abc123",
                                 "run --rm"])
        copy = self.calls()[-1]
        self.assertIn("--network none", copy)
        for volume in ("master-keys", "secrets", "files"):
            self.assertRegex(copy, rf"proj_oaf-{volume}:/src/\w+:ro")
        self.assert_closed()

    def test_the_command_is_given_the_session_and_nobody_else_the_password(self) -> None:
        self.postgres()
        self.assertEqual(self.run_script().returncode, 0)
        seen = dict(line.split("=", 1) for line in (self.t / "admin.env").read_text().splitlines())
        address = self.env["ADDRESS"]
        self.assertEqual(seen["OAF_MAINT_URL"], f"postgresql://oaf_maint:s3cret-_pw@{address}:5432/oaf")
        self.assertEqual((seen["OAF_DATABASE_HOST"], seen["OAF_DATABASE_PORT"]), (address, "5432"))
        self.assertEqual((self.t / "admin.keys").read_text(), "k\n")
        self.assertEqual((self.t / "admin.mode").read_text(), "700\n")
        self.assertEqual(set((self.t / "docker.saw_password").read_text().split()), {"0"})
        self.assertNotIn("s3cret", "\n".join(self.calls()))

    def test_a_failed_backup_fails_and_still_closes_the_session(self) -> None:
        self.postgres()
        (self.t / "admin_fails").touch()
        done = self.run_script()
        self.assertEqual(done.returncode, 1)
        self.assertIn("backup.command_failed", done.stderr)
        self.assert_closed()

    def test_a_stopped_backup_still_closes_the_session(self) -> None:
        """The signal goes to the script alone, as ``kill <pid>`` sends it, with its command hung."""
        self.postgres()
        # The last one ignores the signal, so it is killed after a while, and a second signal that
        # arrives meanwhile must not end the cleaning up.
        for step in ("copy", "admin", "stubborn"):
            with self.subTest(step):
                for hang in self.t.glob("*_hangs"):
                    hang.unlink()
                (self.t / f"{step}_hangs").touch()
                (self.t / "chown.calls").unlink(missing_ok=True)
                self.stop_during(self.t / f"{step}.started")
                # Also when the copy was cut short, or its files would stay root's.
                self.assertIn(f"{os.getuid()}:{os.getgid()}", (self.t / "chown.calls").read_text())

    def stop_during(self, started: Path) -> None:
        with subprocess.Popen([str(SCRIPT)], env=self.env, cwd=self.t, start_new_session=True,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as running:
            for _ in range(200):
                if started.exists() and started.read_text():
                    break
                time.sleep(0.05)
            self.assertEqual(len(list((self.t / "home").iterdir())), 1)  # the control: it was open
            running.terminate()
            time.sleep(0.5)
            running.terminate()
            running.wait(timeout=20)  # the command would hang for longer
        self.assertEqual(running.returncode, 143)
        pid = int(started.read_text())
        with self.assertRaises(ProcessLookupError, msg="the command was left running"):
            os.kill(pid, 0)
        self.assert_closed()

    def refused(self, code: str) -> None:
        done = self.run_script()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f"backup refused: {code}:", done.stderr)
        self.assertFalse((self.t / "admin.env").exists(), "the backup ran anyway")
        self.assert_closed()

    def test_each_refusal_says_which_check_failed(self) -> None:
        with self.subTest("unreachable"):  # nothing listens there, and no key was copied
            self.env["ADDRESS"] = "127.9.61.1"
            self.refused("backup.postgres_not_reachable")
            self.assertFalse([c for c in self.calls() if c.startswith("run")])
        self.postgres()
        with self.subTest("copy"):
            (self.t / "copy_fails").touch()
            self.refused("backup.session_copy_failed")
        with self.subTest("went away"):
            (self.t / "inspect_fails").touch()
            self.refused("backup.postgres_not_running")
        with self.subTest("not running"):
            (self.t / "container").write_text("")
            self.refused("backup.postgres_not_running")
        with self.subTest("password"):
            self.env["OAF_MAINT_PASSWORD"] = "pw@elsewhere/"
            self.refused("backup.maint_password_unusable")
            self.env["OAF_MAINT_PASSWORD"] = ""
            self.refused("backup.maint_password_not_set")


if __name__ == "__main__":
    unittest.main()
