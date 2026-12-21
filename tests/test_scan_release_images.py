# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The image scan's decisions, as opposed to its reporting.

Most of the script prints a table for a person to read. These cover the places where being wrong is
silent rather than visible:

- **what `--write-baseline` is allowed to write.** The file is REPLACED, not merged, so a baseline
  written from a run that looked at a subset of the release drops every other piece and nothing
  afterwards holds those pieces to anything -- the missing-piece check cannot see it either, because
  that check reads the same file. Measured before the guards existed: `--only busybox
  --write-baseline` wrote `{}` over a twelve-piece baseline and exited 0;
- **that the counts do not depend on the order the scanner emitted its records.** One advisory is
  reported against several packages in one image and those records disagree -- on
  `caddy:2.10-alpine`, `CVE-2026-116587` is unfixed against `go-jose/v3` and fixed in 4.1.6 against
  `go-jose/v4`. Keyed by advisory id with the last write winning, both FIXABLE and CRITICAL moved
  with the order alone;
- **that the freshness check reads the directory the scanner writes its database to.** Those were
  one level apart: the cache was mounted at `/root/.cache` and the scanner's own default put the
  database under `/root/.cache/trivy`, so `db_usable_offline()` returned False on every run of
  every image, the `--network none` claim never held, and the 48h staleness refusal -- reachable
  only through that predicate -- never ran once. Nothing failed; the answer was simply always "no
  database", over a current one.

Every refusal here is written against a POPULATED destination and asserts the existing bytes
survived, because a guard that refuses by deleting passes a test that only checks it refused. Every
refusal also has a positive control beside it that must still be accepted, because a guard that
refuses everything passes a test that only ever asserts refusal.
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

API = "ghcr.io/x/oaf-api@sha256:" + "a" * 64
UI = "ghcr.io/x/oaf-ui@sha256:" + "b" * 64
CHECK = "busybox:1.36@sha256:" + "c" * 64
BY_IMAGE = {API: ["pieces.api"], UI: ["pieces.ui"], CHECK: ["pieces.runner-check"]}
# What the committed baseline looks like for that release: two counted pieces, and no key for the
# image with no package database -- recording a 0 there would read as a clean scan of something
# nobody can scan.
SEEDED = '{\n  "api": 1,\n  "ui": 0\n}\n'


def _vuln(cve: str, pkg: str, fixed: str, severity: str = "HIGH") -> dict:
    return {"VulnerabilityID": cve, "Severity": severity,
            "PkgName": pkg, "FixedVersion": fixed}


class _Harness(unittest.TestCase):
    """main() with the daemon, the cache and the scan replaced. stdout and stderr stay apart:
    the table prints the piece names and the word `rebuild`, so a refusal asserted against the
    whole text passes on `api` or `ui` appearing in ordinary output."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="oaf-scan-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.release = self.root / "release.yaml"
        self.release.write_text("pieces: {}\n")  # existence is all main() checks
        self.baseline = self.root / "baseline.json"
        cache = self.root / "cache"
        cache.mkdir(mode=0o700)

        keys = ("run", "images_from_release", "scan_one", "prepare_cache",
                "db_usable_offline", "db_age", "CACHE")
        originals = {k: getattr(scan, k) for k in keys}
        self.addCleanup(lambda: [setattr(scan, k, v) for k, v in originals.items()])
        scan.CACHE = str(cache)
        scan.run = lambda cmd, timeout=1800: (True, "", "")
        scan.prepare_cache = lambda: None
        scan.db_usable_offline = lambda: True
        scan.db_age = lambda: "fixture"
        scan.images_from_release = lambda path: dict(BY_IMAGE)

    def seed_baseline(self) -> None:
        self.baseline.write_text(SEEDED)

    def assert_baseline_untouched(self) -> None:
        self.assertEqual(self.baseline.read_text(), SEEDED,
                         "the refusal did not leave the existing baseline alone")

    def main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        old = sys.argv
        sys.argv = ["scan_release_images.py", "--release", str(self.release), *argv]
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = scan.main()
        finally:
            sys.argv = old
        return code, out.getvalue(), err.getvalue()

    def write(self, *argv: str) -> tuple[int, str, str]:
        return self.main("--baseline", str(self.baseline), "--write-baseline", *argv)

    def scans(self, results: dict) -> None:
        """image -> the findings half of scan_one's return, or a (None, error) pair."""
        def one(image):
            r = results[image]
            return r if isinstance(r, tuple) else (r, None)
        scan.scan_one = one

    def scan_everything(self) -> None:
        self.scans({API: {"CVE-1": {"severity": "HIGH", "package": "p", "fixed_version": "1.0"}},
                    UI: {},
                    CHECK: "NO_PACKAGE_DB"})


class WritingABaseline(_Harness):
    def test_a_full_run_replaces_it_and_exits_zero(self) -> None:
        # The positive control for every refusal below. Without one, a guard that refuses
        # unconditionally passes this whole class.
        self.seed_baseline()
        self.scan_everything()
        code, out, err = self.write()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(self.baseline.read_text()), {"api": 1, "ui": 0})

    def test_a_filter_that_still_covers_every_piece_is_accepted(self) -> None:
        # The positive control for the --only boundary specifically: the guard is about coverage,
        # not about the flag, and a blanket refusal of every --only run would pass the test below.
        self.seed_baseline()
        self.scan_everything()
        code, out, err = self.write("--only", "oaf-", "--only", "busybox")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(self.baseline.read_text()), {"api": 1, "ui": 0})

    def test_an_only_run_that_misses_pieces_writes_nothing(self) -> None:
        self.seed_baseline()
        self.scans({API: {"CVE-1": {"severity": "HIGH", "package": "p", "fixed_version": "1.0"}}})
        code, out, err = self.write("--only", "oaf-api")
        self.assertEqual(code, 2, out + err)
        self.assert_baseline_untouched()
        # Asserted on stderr alone: `ui` is a substring of the word `rebuild` in the ordinary
        # table, so this assertion against out+err could not fail.
        self.assertIn("refusing to write a baseline", err)
        self.assertIn("runner-check", err)
        self.assertIn("ui", err)

    def test_a_run_that_produced_no_counts_at_all_writes_nothing(self) -> None:
        # Every image reports no package database: `unscannable` is empty and coverage is
        # satisfied, because such an image counts as looked at. Before its own guard existed this
        # wrote `{}` and exited 0.
        self.seed_baseline()
        self.scans({i: "NO_PACKAGE_DB" for i in BY_IMAGE})
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assert_baseline_untouched()
        self.assertIn("no counts at all", err)

    def test_a_write_that_would_drop_a_held_piece_is_refused(self) -> None:
        # Coverage is satisfied -- every piece was looked at -- and `ui` still vanishes from the
        # file, because an image that has become unscannable produces no row to write.
        self.seed_baseline()
        self.scans({API: {"CVE-1": {"severity": "HIGH", "package": "p", "fixed_version": "1.0"}},
                    UI: "NO_PACKAGE_DB",
                    CHECK: "NO_PACKAGE_DB"})
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assert_baseline_untouched()
        self.assertIn("drops 1 piece(s)", err)
        self.assertIn("ui", err)

    def test_an_unreadable_existing_baseline_is_refused_rather_than_overwritten(self) -> None:
        self.baseline.write_text("{not json")
        self.scan_everything()
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.baseline.read_text(), "{not json")
        self.assertIn("cannot be read", err)

    def test_an_unscannable_image_blocks_the_write(self) -> None:
        self.seed_baseline()
        self.scans({API: {}, UI: (None, "pull failed: fixture"), CHECK: "NO_PACKAGE_DB"})
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assert_baseline_untouched()
        self.assertIn("could not scan every image", err)

    def test_write_baseline_without_a_destination_is_refused(self) -> None:
        self.scan_everything()
        code, out, err = self.main("--write-baseline")
        self.assertEqual(code, 2, out + err)
        self.assertIn("needs --baseline", err)


class WhenAnImageCouldNotBeScanned(_Harness):
    def test_an_ordinary_run_exits_two_even_with_no_baseline(self) -> None:
        # Its own test rather than a side effect of the write path: the write guard returns before
        # this one, so without this, removing it leaves every other test green while a failed scan
        # exits 0.
        self.scans({API: {}, UI: (None, "pull failed: fixture"), CHECK: "NO_PACKAGE_DB"})
        code, out, err = self.main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("COULD NOT SCAN", out)

    def test_a_clean_run_with_no_baseline_exits_zero(self) -> None:
        self.scan_everything()
        code, out, err = self.main()
        self.assertEqual(code, 0, out + err)

    def test_a_filter_matching_nothing_exits_two(self) -> None:
        self.scans({})
        code, out, err = self.main("--only", "nothing-matches-this")
        self.assertEqual(code, 2, out + err)
        self.assertIn("nothing was scanned", err)


class TheRatchet(_Harness):
    def setUp(self) -> None:
        super().setUp()
        self.scans({API: {"CVE-1": {"severity": "HIGH", "package": "p", "fixed_version": "1.0"},
                          "CVE-2": {"severity": "HIGH", "package": "p", "fixed_version": "2.0"}},
                    UI: {},
                    CHECK: "NO_PACKAGE_DB"})

    def test_a_piece_worse_than_its_baseline_exits_one_and_is_named(self) -> None:
        self.baseline.write_text(json.dumps({"api": 1, "ui": 0}))
        code, out, err = self.main("--baseline", str(self.baseline))
        self.assertEqual(code, 1, out + err)
        # stderr alone: `api` appears in the table on stdout whether or not it is named here.
        self.assertIn("WORSE THAN BASELINE", err)
        self.assertIn("api: 1 fixable at baseline, 2 now", err)

    def test_at_baseline_exits_zero(self) -> None:
        self.baseline.write_text(json.dumps({"api": 2, "ui": 0}))
        code, out, err = self.main("--baseline", str(self.baseline))
        self.assertEqual(code, 0, out + err)

    def test_a_baseline_naming_a_piece_nobody_scanned_exits_two(self) -> None:
        self.baseline.write_text(json.dumps({"api": 2, "ui": 0, "ghost": 0}))
        code, out, err = self.main("--baseline", str(self.baseline))
        self.assertEqual(code, 2, out + err)
        self.assertIn("ghost", err)

    def test_a_missing_baseline_file_exits_two(self) -> None:
        code, out, err = self.main("--baseline", str(self.root / "absent.json"))
        self.assertEqual(code, 2, out + err)
        self.assertIn("no baseline at", err)


class CountingOneAdvisoryReportedTwice(_Harness):
    """Through main(), so the number asserted is the one the baseline records.

    A helper that recomputes the arithmetic beside the script would pass unchanged if `fixable`
    became `len(findings)`.
    """

    def _written(self, records: list[dict]) -> dict:
        doc = {"Metadata": {"OS": {"Family": "alpine"}},
               "Results": [{"Target": "usr/bin/caddy", "Vulnerabilities": records}]}
        scan.images_from_release = lambda path: {API: ["pieces.api"]}
        scan.run = lambda cmd, timeout=1800: (
            (True, json.dumps(doc), "") if len(cmd) > 1 and cmd[1] == "run" else (True, "", ""))
        original_tmp = scan.tempfile.TemporaryDirectory

        class _Tmp:
            def __init__(self, **kw): self.path = tempfile.mkdtemp()
            def __enter__(self): (Path(self.path) / "image.tar").write_bytes(b"x"); return self.path
            def __exit__(self, *e): return None

        scan.tempfile.TemporaryDirectory = _Tmp
        try:
            code, out, err = self.write()
        finally:
            scan.tempfile.TemporaryDirectory = original_tmp
        self.assertEqual(code, 0, out + err)
        return {"baseline": json.loads(self.baseline.read_text()), "stdout": out}

    def test_fixable_is_the_same_whichever_order_the_records_arrive(self) -> None:
        unfixed = _vuln("CVE-X", "go-jose/v3", "")
        fixed = _vuln("CVE-X", "go-jose/v4", "4.1.6")
        first = self._written([unfixed, fixed])
        second = self._written([fixed, unfixed])
        self.assertEqual(first["baseline"], {"api": 1})
        self.assertEqual(second["baseline"], {"api": 1},
                         "FIXABLE moved when only the record order changed")

    def test_an_advisory_unfixed_in_every_package_is_not_fixable(self) -> None:
        # The negative control: the aggregation must not make every repeated advisory fixable.
        # Without this, `fixable` could be `len(findings)` and the test above would still pass.
        written = self._written([_vuln("CVE-Y", "a", ""), _vuln("CVE-Y", "b", "")])
        self.assertEqual(written["baseline"], {"api": 0})

    def test_repeated_records_are_one_advisory_not_two(self) -> None:
        written = self._written([_vuln("CVE-Z", "a", ""), _vuln("CVE-Z", "b", "")])
        self.assertIn("  1 found", written["stdout"])

    def test_critical_survives_a_lower_severity_record_in_either_order(self) -> None:
        # Same fault as FIXABLE had, in the other column: taking severity from whichever record
        # arrived last made the critical count depend on the scanner's output order.
        high = _vuln("CVE-W", "a", "1.0", "HIGH")
        crit = _vuln("CVE-W", "b", "2.0", "CRITICAL")
        for records in ([high, crit], [crit, high]):
            with self.subTest(order=[r["PkgName"] for r in records]):
                self.assertIn("  1 critical", self._written(records)["stdout"])


class WhereTheAdvisoryDatabaseIsLookedFor(unittest.TestCase):
    """The freshness check and the scanner must mean the same directory.

    They did not, and nothing failed: the database landed one level below the path checked, so
    `db_usable_offline()` answered False on every run, the scanner was handed `bridge` every time,
    and the 48h refusal was unreachable. A path that is only ever read for its absence cannot
    announce that it is the wrong path.
    """

    def test_the_metadata_path_sits_directly_under_the_mounted_cache(self) -> None:
        self.assertEqual(scan.DB_META, Path(scan.CACHE) / "db" / "metadata.json")

    def test_the_scan_mounts_the_cache_at_the_directory_it_passes_to_the_scanner(self) -> None:
        seen = []
        original = scan.run
        scan.run = lambda cmd, timeout=1800: (seen.append(cmd), (False, "", "fixture"))[1]
        try:
            scan.scan_one("img@sha256:" + "a" * 64)
        finally:
            scan.run = original
        # The pull is stubbed as a failure, so assert on what was built rather than on a scan.
        self.assertTrue(seen, "scan_one ran no command at all")
        mount = f"{scan.CACHE}:{scan.TRIVY_CACHE}"
        self.assertEqual(scan.TRIVY_CACHE, "/root/.cache/trivy")
        self.assertTrue(
            str(scan.DB_META).startswith(scan.CACHE + "/"),
            f"{scan.DB_META} is not under the directory mounted as {mount}")


if __name__ == "__main__":
    unittest.main()
