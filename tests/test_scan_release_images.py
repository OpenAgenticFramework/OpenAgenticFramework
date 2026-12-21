# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The image scan's two numbers that decide something: what it writes, and what it counts.

The script is run by a person, so most of it is reporting. These cover the two places where being
wrong is silent rather than visible:

- **what `--write-baseline` is allowed to write.** The baseline file is REPLACED, not merged, so a
  baseline written from a run that looked at a subset of the release drops every other piece's
  allowance and the ratchet stops holding them -- while the run exits 0 and prints
  `baseline written to ...`. Measured before the guard existed: `--only busybox --write-baseline`
  wrote `{}` over a twelve-piece baseline and exited 0;
- **that FIXABLE does not depend on the order the scanner emitted its records.** One advisory is
  reported against several packages in one image and those records disagree about whether a fix is
  published -- on caddy:2.10-alpine, CVE-2026-116587 is unfixed against go-jose/v3 and fixed in
  4.1.6 against go-jose/v4. Keyed by advisory id with the last write winning, the headline number
  moved with the order.

Both refusal tests carry the positive control beside them: a guard that refuses everything passes a
test that only ever asserts refusal, and that is the shape this repository keeps finding.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


scan = _load("scan_release_images")

# Two pieces sharing nothing, plus a third that will report no package database, so the fixtures
# exercise the same three outcomes a real release has.
RELEASE = {
    "pieces.api": "ghcr.io/x/oaf-api@sha256:" + "a" * 64,
    "pieces.ui": "ghcr.io/x/oaf-ui@sha256:" + "b" * 64,
    "pieces.runner-check": "busybox:1.36@sha256:" + "c" * 64,
}
BY_IMAGE = {image: [where] for where, image in RELEASE.items()}


def _finding(fixed: str) -> dict:
    return {"severity": "HIGH", "package": "p", "fixed_version": fixed}


class _Harness(unittest.TestCase):
    """Runs main() with the daemon, the cache and the scan itself replaced."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="oaf-scan-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.release = self.root / "release.yaml"
        self.release.write_text("pieces: {}\n")  # existence is all main() checks
        self.baseline = self.root / "baseline.json"
        cache = self.root / "cache"
        cache.mkdir(mode=0o700)

        originals = {k: getattr(scan, k) for k in
                     ("run", "images_from_release", "scan_one", "prepare_cache",
                      "db_usable_offline", "db_age", "CACHE")}
        self.addCleanup(lambda: [setattr(scan, k, v) for k, v in originals.items()])
        scan.CACHE = str(cache)
        scan.run = lambda cmd, timeout=1800: (True, "", "")
        scan.prepare_cache = lambda: None
        scan.db_usable_offline = lambda: True
        scan.db_age = lambda: "fixture"
        scan.images_from_release = lambda path: dict(BY_IMAGE)

    def main(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        old = sys.argv
        sys.argv = ["scan_release_images.py", "--release", str(self.release), *argv]
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = scan.main()
        finally:
            sys.argv = old
        return code, out.getvalue() + err.getvalue()

    def scans(self, results: dict) -> None:
        """results maps image -> whatever scan_one should return as its findings half."""
        scan.scan_one = lambda image: (results[image], None)


class WritingABaseline(_Harness):
    def test_a_full_run_writes_every_piece_and_exits_zero(self) -> None:
        # The positive control. Without it, the three refusals below all pass on a guard that
        # refuses unconditionally, which is the failure this repository keeps meeting.
        self.scans({RELEASE["pieces.api"]: {"CVE-1": _finding("1.0")},
                    RELEASE["pieces.ui"]: {},
                    RELEASE["pieces.runner-check"]: "NO_PACKAGE_DB"})
        code, text = self.main("--baseline", str(self.baseline), "--write-baseline")
        self.assertEqual(code, 0, text)
        # runner-check is absent on purpose: a piece with no package database never produces a
        # count, and recording a 0 for it would read as a clean scan of something never scanned.
        self.assertEqual(json.loads(self.baseline.read_text()), {"api": 1, "ui": 0})

    def test_an_only_run_writes_nothing_and_exits_two(self) -> None:
        self.scans({RELEASE["pieces.api"]: {"CVE-1": _finding("1.0")}})
        code, text = self.main("--baseline", str(self.baseline), "--write-baseline",
                               "--only", "oaf-api")
        self.assertEqual(code, 2, text)
        self.assertFalse(self.baseline.exists(), "a partial run left a baseline behind")
        self.assertIn("refusing to write a baseline", text)
        # Naming them is the point: "incomplete" sends somebody looking, a list is the diagnosis.
        self.assertIn("runner-check", text)
        self.assertIn("ui", text)

    def test_a_run_that_scanned_nothing_at_all_writes_nothing(self) -> None:
        # The measured case: every image reports no package database, `unscannable` is empty, and
        # before the guard this wrote `{}` and exited 0.
        self.scans({i: "NO_PACKAGE_DB" for i in BY_IMAGE})
        code, text = self.main("--baseline", str(self.baseline), "--write-baseline")
        self.assertEqual(code, 2, text)
        self.assertFalse(self.baseline.exists())

    def test_an_unscannable_image_still_blocks_the_write(self) -> None:
        scan.scan_one = lambda image: (
            (None, "pull failed: fixture") if image == RELEASE["pieces.ui"]
            else ({}, None) if image == RELEASE["pieces.api"]
            else ("NO_PACKAGE_DB", None))
        code, text = self.main("--baseline", str(self.baseline), "--write-baseline")
        self.assertEqual(code, 2, text)
        self.assertFalse(self.baseline.exists())
        self.assertIn("could not scan every image", text)


class TheRatchet(_Harness):
    def setUp(self) -> None:
        super().setUp()
        self.scans({RELEASE["pieces.api"]: {"CVE-1": _finding("1.0"), "CVE-2": _finding("2.0")},
                    RELEASE["pieces.ui"]: {},
                    RELEASE["pieces.runner-check"]: "NO_PACKAGE_DB"})

    def test_a_piece_worse_than_its_baseline_exits_one_and_is_named(self) -> None:
        self.baseline.write_text(json.dumps({"api": 1, "ui": 0}))
        code, text = self.main("--baseline", str(self.baseline))
        self.assertEqual(code, 1, text)
        self.assertIn("WORSE THAN BASELINE", text)
        self.assertIn("api", text)

    def test_at_baseline_exits_zero(self) -> None:
        self.baseline.write_text(json.dumps({"api": 2, "ui": 0}))
        code, text = self.main("--baseline", str(self.baseline))
        self.assertEqual(code, 0, text)

    def test_a_baseline_naming_a_piece_nobody_scanned_exits_two(self) -> None:
        self.baseline.write_text(json.dumps({"api": 2, "ui": 0, "ghost": 0}))
        code, text = self.main("--baseline", str(self.baseline))
        self.assertEqual(code, 2, text)
        self.assertIn("ghost", text)


class CountingOneAdvisoryReportedTwice(unittest.TestCase):
    """scan_one's own arithmetic, with the scanner's JSON handed to it directly."""

    def _fixable(self, records: list[dict]) -> int:
        doc = {"Metadata": {"OS": {"Family": "alpine"}},
               "Results": [{"Target": "usr/bin/caddy", "Vulnerabilities": records}]}
        original = scan.run
        scan.run = lambda cmd, timeout=1800: (
            (True, json.dumps(doc), "") if cmd[0] == "docker" and cmd[1] == "run"
            else (True, "", ""))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                # docker save is stubbed, so the emptiness check needs a file to find.
                original_tmpdir = scan.tempfile.TemporaryDirectory
                scan.tempfile.TemporaryDirectory = lambda **kw: _FakeTmp(tmp)
                try:
                    (Path(tmp) / "image.tar").write_bytes(b"x")
                    findings, error = scan.scan_one("img@sha256:" + "a" * 64)
                finally:
                    scan.tempfile.TemporaryDirectory = original_tmpdir
        finally:
            scan.run = original
        self.assertIsNone(error)
        return sum(1 for f in findings.values() if f["fixed_version"])

    def test_the_count_is_the_same_whichever_order_the_records_arrive(self) -> None:
        unfixed = {"VulnerabilityID": "CVE-X", "Severity": "HIGH",
                   "PkgName": "go-jose/v3", "FixedVersion": ""}
        fixed = {"VulnerabilityID": "CVE-X", "Severity": "HIGH",
                 "PkgName": "go-jose/v4", "FixedVersion": "4.1.6"}
        self.assertEqual(self._fixable([unfixed, fixed]), 1)
        self.assertEqual(self._fixable([fixed, unfixed]), 1,
                         "FIXABLE moved when only the record order changed")

    def test_an_advisory_with_no_fix_anywhere_is_not_counted_as_fixable(self) -> None:
        # The negative control for the test above: the aggregation must not turn every repeated
        # advisory into a fixable one.
        a = {"VulnerabilityID": "CVE-Y", "Severity": "HIGH", "PkgName": "a", "FixedVersion": ""}
        b = {"VulnerabilityID": "CVE-Y", "Severity": "HIGH", "PkgName": "b", "FixedVersion": ""}
        self.assertEqual(self._fixable([a, b]), 0)


class _FakeTmp:
    def __init__(self, path: str) -> None:
        self.path = path

    def __enter__(self) -> str:
        return self.path

    def __exit__(self, *exc: object) -> None:
        return None


if __name__ == "__main__":
    unittest.main()
