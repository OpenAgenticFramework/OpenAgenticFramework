"""`./oaf coding-tool add|list|remove`, against a fake `docker` on PATH.

The fake runs the container-side Python for real (with the install folder and the scratch folder
mapped to the paths `./oaf` mounts them at), answers the tool image's flags with fixed text, and
logs every call. `FAKE_FAIL` names a substring: a call whose arguments hold it exits 1.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIGEST = "ab" * 32

FAKE_DOCKER = r'''
import json, os, subprocess, sys
args = sys.argv[1:]
log = os.path.join(os.environ["FAKE_DOCKER_DIR"], "calls.log")
with open(log, "a") as out:
    out.write(json.dumps(args) + "\n")
fail = os.environ.get("FAKE_FAIL")
if fail and fail in " ".join(args):
    sys.exit(1)
DIGEST = "''' + DIGEST + r'''"
if args[:1] == ["run"]:
    mounts, workdir, entry, rest, i = {}, None, None, [], 1
    while i < len(args):
        a = args[i]
        if a in ("-v", "--volume"):
            host, inner = args[i + 1].split(":")[:2]
            mounts[inner] = host
            i += 2
        elif a == "-w":
            workdir = args[i + 1]
            i += 2
        elif a == "--entrypoint":
            entry = args[i + 1]
            i += 2
        elif a in ("--network", "--tmpfs", "-e", "--name", "-p", "--restart", "--user"):
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            rest = args[i + 1:]
            break
    def host(path):
        for inner, outer in sorted(mounts.items(), key=lambda kv: -len(kv[0])):
            if path == inner or path.startswith(inner + "/"):
                return outer + path[len(inner):]
        return path
    if entry == "cat":
        print("FROM ${BASE_IMAGE}")
    elif entry and entry.endswith("python3"):
        done = subprocess.run([sys.executable, *[host(a) for a in rest]],
                              cwd=host(workdir) if workdir else None)
        sys.exit(done.returncode)
    elif "--print-coding-tool" in rest:
        name = rest[rest.index("--print-coding-tool") + 1]
        print(f"name: {name}\nversion: 0.30.0\npackage: \"@x/{name}\"\nprotocol: openai_chat")
    elif "--check-coding-tool" in rest:
        print("ok edits_a_file")
    elif "--print-coding-tool-descriptor" in rest:
        name = os.environ.get("FAKE_TOOL", "qwen-code")
        print(json.dumps({
            "engine_id": "engine_a." + name.replace("-", "_"), "version": "0.30.0",
            "image_digest": "sha256:unset-written-by-the-images-workflow",
            "optional_events": [], "can_resume": False, "supported_settings": [],
            "supported_provider_protocols": ["openai_chat"], "needs_workspace": True,
            "needs_git_checkout": False}))
elif args[:1] == ["inspect"] and "--format" in args:
    ref = args[-1].split(":")
    print(f"{ref[0]}:{ref[1].split('/')[0]}/{ref[1].split('/', 1)[1]}@sha256:{DIGEST}"
          if len(ref) > 2 else f"{args[-1]}@sha256:{DIGEST}")
'''


class Install:
    """A release install folder (release.yaml, engines.json, compose.yaml, scripts, ./oaf)."""

    def __init__(self, tmp: Path) -> None:
        self.dir = tmp / "install"
        self.dir.mkdir()
        for name in ("release.yaml", "engines.json", "compose.yaml", "oaf"):
            shutil.copy2(ROOT / name, self.dir / name)
        (self.dir / "scripts").mkdir()
        for name in ("gen_compose.py", "coding_tool.py"):
            shutil.copy2(ROOT / "scripts" / name, self.dir / "scripts" / name)
        (self.dir / ".env").write_text("OAF_HTTP_PORT=8080\n")
        self.bin = tmp / "bin"
        self.bin.mkdir()
        fake = self.bin / "docker"
        fake.write_text(f"#!{sys.executable}\n{FAKE_DOCKER}")
        fake.chmod(0o755)
        self.logdir = tmp

    def oaf(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        environ = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.logdir),
            "FAKE_DOCKER_DIR": str(self.logdir),
            "TMPDIR": str(self.logdir),
            **env,
        }
        return subprocess.run(
            [str(self.dir / "oaf"), *args], cwd=cwd or self.dir, env=environ,
            capture_output=True, text=True, timeout=120,
        )

    def calls(self) -> list[list[str]]:
        log = self.logdir / "calls.log"
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    def ups(self) -> list[list[str]]:
        return [c for c in self.calls() if c[:3] == ["compose", "up", "-d"]]

    def files(self) -> dict[str, bytes | None]:
        return {
            name: (self.dir / name).read_bytes() if (self.dir / name).exists() else None
            for name in ("coding-tools.json", "compose.local.yaml", ".env")
        }

    def reset_log(self) -> None:
        (self.logdir / "calls.log").unlink(missing_ok=True)


class OafCodingToolTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.install = Install(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def add(self, *extra: str, **env: str) -> subprocess.CompletedProcess:
        return self.install.oaf("coding-tool", "add", "qwen-code", *extra, **env)

    def test_add_writes_files_and_brings_the_stack_up(self) -> None:
        done = self.add()
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        files = self.install.files()
        tools = json.loads(files["coding-tools.json"])["tools"]
        self.assertEqual([(t["name"], t["descriptor"]["version"]) for t in tools],
                         [("qwen-code", "0.30.0")])
        self.assertRegex(tools[0]["image"],
                         rf"^localhost:5055/oaf-coding-tool-qwen-code@sha256:{DIGEST}$")
        self.assertIn(b"pull-coding-tool-qwen-code-0-30-0:", files["compose.local.yaml"])
        self.assertIn(b"COMPOSE_FILE=compose.local.yaml\n", files[".env"])
        self.assertIn(b"OAF_HTTP_PORT=8080\n", files[".env"])
        calls = self.install.calls()
        self.assertEqual(calls[-1][:3], ["compose", "up", "-d"])
        # The helper runs as this user: the scratch folder is 0700 and its files 0600.
        pythons = [c for c in calls if "--entrypoint" in c and c[c.index("--entrypoint") + 1].endswith("python3")]
        self.assertTrue(pythons)
        for c in pythons:
            self.assertEqual(c[c.index("--user") + 1], f"{os.getuid()}:{os.getgid()}")
        check = next(c for c in calls if "--check-coding-tool" in c)
        self.assertNotIn("none", check)
        self.assertIn("--read-only", check)

    def test_a_failed_check_changes_nothing(self) -> None:
        before = self.install.files()
        done = self.add(FAKE_FAIL="--check-coding-tool")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.install.files(), before)
        self.assertEqual(self.install.ups(), [])
        self.assertIn("nothing was added", done.stderr)

    def test_a_failed_build_changes_nothing(self) -> None:
        before = self.install.files()
        done = self.add(FAKE_FAIL="build")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.install.files(), before)
        self.assertEqual(self.install.ups(), [])

    def test_a_failed_up_puts_the_old_files_back(self) -> None:
        before = self.install.files()
        done = self.add(FAKE_FAIL="compose up")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.install.files(), before)
        self.assertIn("put back", done.stderr)

    def test_adding_the_same_version_twice_is_a_no_op(self) -> None:
        self.assertEqual(self.add().returncode, 0)
        before = self.install.files()
        self.install.reset_log()
        done = self.add()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("already added", done.stdout)
        self.assertEqual(self.install.files(), before)
        self.assertEqual([c for c in self.install.calls() if c[:1] == ["build"]], [])
        self.assertEqual(self.install.ups(), [])

    def test_list_shows_the_added_tool(self) -> None:
        self.assertEqual(self.add().returncode, 0)
        done = self.install.oaf("coding-tool", "list")
        self.assertEqual(done.returncode, 0)
        self.assertRegex(done.stdout, r"^qwen-code 0\.30\.0 engine_a\.qwen_code localhost:5055/")

    def test_remove_last_tool_restores_plain_compose(self) -> None:
        before = self.install.files()
        self.assertEqual(self.add().returncode, 0)
        done = self.install.oaf("coding-tool", "remove", "qwen-code")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.install.files(), before)
        self.assertEqual(self.install.calls()[-1][:3], ["compose", "up", "-d"])

    def test_remove_of_a_tool_not_added_is_refused(self) -> None:
        done = self.install.oaf("coding-tool", "remove", "qwen-code")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("not added", done.stderr)
        self.assertEqual(self.install.ups(), [])

    def test_a_compose_file_set_by_hand_is_refused_not_overwritten(self) -> None:
        (self.install.dir / ".env").write_text("COMPOSE_FILE=compose.2026.12.22.yaml\n")
        before = self.install.files()
        done = self.add()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("COMPOSE_FILE", done.stderr)
        self.assertEqual(self.install.files(), before)
        self.assertEqual(self.install.ups(), [])

    def test_remove_with_an_empty_version_is_refused(self) -> None:
        self.assertEqual(self.add().returncode, 0)
        before = self.install.files()
        done = self.install.oaf("coding-tool", "remove", "qwen-code@")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.install.files(), before)

    def test_refuses_outside_the_install_folder(self) -> None:
        elsewhere = Path(self._tmp.name) / "elsewhere"
        elsewhere.mkdir()
        done = self.install.oaf("coding-tool", "list", cwd=elsewhere)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("compose.yaml", done.stderr)
        self.assertEqual(self.install.calls(), [])


class OafUpgradeTest(unittest.TestCase):
    """`upgrade --to TAG` rebuilds every added tool on TAG's engine-a and writes only new files."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.install = Install(Path(self._tmp.name))
        d = self.install.dir
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(d)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "release.yaml", "engines.json", "compose.yaml", "oaf",
                        "scripts"], check=True)
        subprocess.run([*git, "commit", "-qm", "base"], check=True)
        self.old = Path(ROOT / "release.yaml").read_text()
        old_digest = next(x for x in self.old.split("oaf-engines-opencode@sha256:")[1:])[:64]
        self.new_digest = "9" * 64
        for name in ("release.yaml", "engines.json"):
            text = (d / name).read_text().replace(old_digest, self.new_digest)
            (d / name).write_text(text)
        subprocess.run([*git, "commit", "-qam", "next"], check=True)
        subprocess.run([*git, "tag", "v2099.1.1"], check=True)
        subprocess.run([*git, "checkout", "-q", "HEAD~1"], check=True)
        for name in ("release.yaml", "engines.json"):
            self.assertNotIn(self.new_digest, (d / name).read_text())
        done = self.install.oaf("coding-tool", "add", "qwen-code")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.install.reset_log()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_upgrade_rebuilds_every_tool_on_the_new_engine_a(self) -> None:
        done = self.install.oaf("coding-tool", "upgrade", "--to", "v2099.1.1")
        self.assertEqual(done.returncode, 0, done.stderr)
        builds = [c for c in self.install.calls() if c[:1] == ["build"]]
        self.assertEqual(len(builds), 1)
        self.assertTrue(any(self.new_digest in a for a in builds[0]), builds[0])
        compose = (self.install.dir / "compose.2099.1.1.yaml").read_text()
        self.assertIn("pull-coding-tool-qwen-code-0-30-0:", compose)
        self.assertIn(self.new_digest, compose)
        tools = json.loads((self.install.dir / "coding-tools.2099.1.1.json").read_text())
        self.assertTrue(tools["tools"][0]["built_on"].endswith(self.new_digest))

    def test_upgrade_writes_only_the_new_compose(self) -> None:
        before = self.install.files()
        done = self.install.oaf("coding-tool", "upgrade", "--to", "v2099.1.1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.install.files(), before)
        self.assertEqual(self.install.ups(), [])
        self.assertIn("oaf-admin upgrade", done.stdout)


if __name__ == "__main__":
    unittest.main()
