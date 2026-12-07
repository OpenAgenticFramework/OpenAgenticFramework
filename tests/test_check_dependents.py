# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/check_dependents.py (ADR 0021 point 6). Run from the repository root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)
"""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("check_dependents", SCRIPTS / "check_dependents.py")
dep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dep)

D = "sha256:" + "b" * 64


def release(*kernel_pieces: tuple[str, str], extra: str = "") -> str:
    text = f"release: unreleased\npieces:\n  postgres:\n    version: 16\n    image: postgres:16@{D}\n    kernel: none\n"
    for piece, repo in kernel_pieces:
        text += (
            f"  {piece}:\n    version: 0.0.1\n"
            f"    image: ghcr.io/openagenticframework/{repo}@{D}\n    kernel: 0.2.0\n"
        )
    text += f"  ui:\n    version: 0.0.1\n    image: ghcr.io/openagenticframework/oaf-ui@{D}\n    kernel: none\n"
    return text + extra


def dependents(*repos: str) -> str:
    text = "# comment line\ndependents:\n"
    for r in repos:
        text += f"  - repo: {r}\n    workflow: kernel-contract.yml\n"
    return text


def run(release_text: str, dependents_text: str | None) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        rel = Path(tmp) / "release.yaml"
        rel.write_text(release_text)
        kernel = Path(tmp) / "kernel"
        kernel.mkdir()
        if dependents_text is not None:
            (kernel / "dependents.yaml").write_text(dependents_text)
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPTS / "check_dependents.py"), str(rel), str(kernel)],
            capture_output=True, text=True,
        )


class CheckDependents(unittest.TestCase):
    def test_check_dependents_passes_when_equal(self):
        r = run(release(("api", "oaf-api"), ("runner", "oaf-runner")), dependents("oaf-api", "oaf-runner"))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("PASS", r.stdout)

    def test_check_dependents_fails_on_missing_repo(self):
        # The plan's planted control: oaf-runner removed from dependents.yaml.
        r = run(release(("api", "oaf-api"), ("runner", "oaf-runner")), dependents("oaf-api"))
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"FAIL oaf-runner \(piece runner\) .* missing from dependents\.yaml")

    def test_a_listed_repository_with_no_released_piece_is_allowed(self):
        # The control for the relaxation of OpenAgenticFramework#261: a repository pins the kernel
        # from the moment it depends on it, which can be long before it ships a piece (oaf-box).
        # The pass line must NAME it -- asserting only the exit code would be satisfied by a check
        # that skipped the comparison altogether.
        r = run(release(("api", "oaf-api")), dependents("oaf-api", "oaf-runner"))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertRegex(r.stdout, r"^PASS .*no released piece: .*oaf-runner")

    def test_pieces_without_a_kernel_are_not_counted(self):
        # oaf-ui is in release.yaml with `kernel: none`, and is NOT listed in dependents.yaml. If a
        # `kernel: none` piece were counted as released, oaf-ui would be reported missing and this
        # would fail. Proved from the enforced direction, since the other one no longer fails.
        r = run(release(("api", "oaf-api")), dependents("oaf-api"))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("oaf-ui", r.stdout)

    def test_two_pieces_from_one_repository_count_once(self):
        r = run(release(("api", "oaf-api"), ("worker", "oaf-api")), dependents("oaf-api"))
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_an_engine_image_counts_as_its_repository(self):
        # oaf-engines publishes `oaf-engines-minimal`; the repository the kernel would list is
        # `oaf-engines`, and a check reading the image name would ask for a repository that does
        # not exist.
        rel = release(("api", "oaf-api"), ("engines-minimal", "oaf-engines-minimal"))
        r = run(rel, dependents("oaf-api", "oaf-engines"))
        self.assertEqual(r.returncode, 0, r.stdout)
        r = run(rel, dependents("oaf-api"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL oaf-engines (piece engines-minimal)", r.stdout)

    def test_a_library_piece_counts_as_its_repository(self):
        # oaf-box ships no image (gen_compose.LIBRARY_PIECES); its piece names the repository the
        # kernel lists: listed and pinned passes, pinned and not listed fails (the enforced
        # direction; a listed repository with no piece is legal since OpenAgenticFramework#261).
        extra = f"  box:\n    version: 0.1.0\n    commit: {'c' * 40}\n    kernel: 0.2.0\n"
        rel = release(("api", "oaf-api"), extra=extra)
        r = run(rel, dependents("oaf-api", "oaf-box"))
        self.assertEqual(r.returncode, 0, r.stdout)
        r = run(rel, dependents("oaf-api"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL oaf-box (piece box)", r.stdout)

    def test_missing_dependents_file_fails_closed(self):
        r = run(release(("api", "oaf-api")), None)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL", r.stdout)
        self.assertNotIn("PASS", r.stdout)

    def test_unreadable_release_fails_closed(self):
        r = run("pieces: [api]\n", dependents("oaf-api"))
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("PASS", r.stdout)

    def test_kernel_piece_with_a_foreign_image_fails(self):
        extra = f"  toolbox:\n    version: 1\n    image: docker.io/someone/box@{D}\n    kernel: 0.2.0\n"
        r = run(release(("api", "oaf-api"), extra=extra), dependents("oaf-api"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot be named", r.stdout)

    def test_no_kernel_piece_at_all_fails_rather_than_comparing_nothing(self):
        # Equality used to catch this as "oaf-api is an extra". One-directional, an empty released
        # set would compare against nothing and pass -- indistinguishable from a satisfied check.
        r = run(release(), dependents("oaf-api"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("compared nothing", r.stdout)
        self.assertNotIn("PASS", r.stdout)

    def test_usage_error_is_not_a_pass(self):
        r = subprocess.run([sys.executable, "-I", str(SCRIPTS / "check_dependents.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


class ParseDependents(unittest.TestCase):
    def test_reads_the_kernel_layout(self):
        self.assertEqual(dep.parse_dependents(dependents("oaf-api", "oaf-runner")), ["oaf-api", "oaf-runner"])

    def test_refuses_what_it_cannot_read(self):
        bad = {
            "empty list": "dependents:\n",
            "no top key": "  - repo: oaf-api\n    workflow: kernel-contract.yml\n",
            "repeated repo": dependents("oaf-api", "oaf-api"),
            "missing workflow": "dependents:\n  - repo: oaf-api\n",
            "unknown field": "dependents:\n  - repo: oaf-api\n    workflow: k.yml\n    branch: main\n",
            "flow style": "dependents: [oaf-api]\n",
            "quoted value": "dependents:\n  - repo: 'oaf-api'\n    workflow: k.yml\n",
            "other top key": dependents("oaf-api") + "extra:\n",
            "tab": "dependents:\n\t- repo: oaf-api\n",
            "field twice": "dependents:\n  - repo: oaf-api\n    repo: oaf-box\n    workflow: k.yml\n",
        }
        for why, text in bad.items():
            with self.subTest(why):
                with self.assertRaises(dep.CheckError):
                    dep.parse_dependents(text)

    def test_the_kernel_file_on_main_shape_parses(self):
        # The layout of oaf-kernel's dependents.yaml as merged in oaf-kernel#46.
        text = (
            "# Every repository that pins oaf-kernel today (ADR 0021 points 6 and 7).\n#\n"
            "dependents:\n  - repo: oaf-api\n    workflow: kernel-contract.yml\n"
        )
        self.assertEqual(dep.parse_dependents(text), ["oaf-api"])


if __name__ == "__main__":
    unittest.main()
