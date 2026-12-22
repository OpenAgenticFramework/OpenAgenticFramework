# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The image scan's decisions, as opposed to its reporting.

Most of the script prints a table for a person to read. These cover the places where being wrong is
silent rather than visible, and each one is written against the mutation that would otherwise
survive:

- **what `--write-baseline` is allowed to write.** The file is REPLACED, not merged, so a baseline
  from a run that looked at a subset drops every other piece and nothing afterwards holds them --
  the missing-piece check cannot see it either, because that check reads the same file. Measured
  before the guards existed: `--only busybox --write-baseline` wrote `{}` over a twelve-piece
  baseline and exited 0;
- **that a piece the scanner cannot understand is recorded as `null` rather than omitted.** Counting
  it as looked-at and leaving it out is how such an image vanishes from the baseline during an
  otherwise complete write;
- **that the baseline cannot be loosened by accident.** A higher count refuses, and a value that is
  not a count refuses -- `1e999` is valid JSON that decodes to infinity, and every comparison
  against infinity is false;
- **that the counts do not depend on the order the scanner emitted its records.** On
  `caddy:2.10-alpine`, `CVE-2026-116587` is unfixed against `go-jose/v3` and fixed in 4.1.6 against
  `go-jose/v4`; keyed by advisory id with the last write winning, both FIXABLE and CRITICAL moved
  with the order alone;
- **that the freshness check reads the directory the scanner writes its database to.** Those were
  one level apart and nothing failed: the predicate answered False on every run, `--network none`
  never held, and the 48h refusal was unreachable.

Two notes on how these are written, both paid for by a round that found the first version wanting:

**A positive control must change something.** The earlier replacement control seeded
`{"api": 1, "ui": 0}` and asserted the file equalled `{"api": 1, "ui": 0}` -- so "return 0 without
writing when the destination exists" passed it. Controls here start from a DIFFERENT allowance.

**A test of wiring must reach the wiring.** The earlier cache-mount test stubbed `docker pull` as a
failure, so `scan_one` returned before the `docker run` argv was ever built; its real assertion read
a constant. Deleting the `-v` line or `--cache-dir` entirely passed the suite. The scan here runs
through to the scanner and asserts on the argv that was actually constructed.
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
# A DIFFERENT shape from what a full run produces, so a control that asserts the file changed can
# fail. `runner-check` is null because a static image has no package database to count.
SEEDED = json.dumps({"api": 7, "ui": 4, "runner-check": None}, indent=2, sort_keys=True) + "\n"
FULL_RUN = {"api": 1, "ui": 0, "runner-check": None}


def _vuln(cve: str, pkg: str, fixed: str, severity: str = "HIGH") -> dict:
    return {"VulnerabilityID": cve, "Severity": severity, "PkgName": pkg, "FixedVersion": fixed}


def _found(fixed: str = "", severity: str = "HIGH") -> dict:
    return {"severity": severity, "package": "p", "fixed_version": fixed}


class _Harness(unittest.TestCase):
    """main() with the daemon, the cache and the scan replaced.

    stdout and stderr stay apart: the ordinary table prints every piece name and the word
    `rebuild`, so `assertIn("ui", out + err)` could not fail -- `ui` is inside `rebuild`.
    """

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
        pass
        scan.run = lambda cmd, timeout=1800: (True, "", "")
        scan.prepare_cache = lambda: None
        scan.db_usable_offline = lambda: True
        scan.db_age = lambda: "fixture"
        scan.images_from_release = lambda path: dict(BY_IMAGE)

    def seed(self, doc=None) -> None:
        self.baseline.write_text(SEEDED if doc is None else json.dumps(doc, indent=2) + "\n")

    def assert_untouched(self) -> None:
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

    def compare(self, *argv: str) -> tuple[int, str, str]:
        return self.main("--baseline", str(self.baseline), *argv)

    def scans(self, results: dict) -> None:
        def one(image):
            r = results[image]
            return r if isinstance(r, tuple) else (r, None)
        scan.scan_one = one

    def scan_everything(self) -> None:
        self.scans({API: {"CVE-1": _found("1.0")}, UI: {}, CHECK: "NO_PACKAGE_DB"})


class WritingABaseline(_Harness):
    def test_a_full_run_replaces_the_file_and_exits_zero(self) -> None:
        # The positive control, and it must CHANGE the file: seeded 7/4, a full run writes 1/0.
        # "exit 0 without writing when the destination exists" passed the earlier version of this.
        self.seed()
        self.scan_everything()
        code, out, err = self.write("--allow-worse")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(self.baseline.read_text()), FULL_RUN)

    def test_a_filter_that_still_covers_every_piece_is_accepted(self) -> None:
        # The positive control for the --only boundary: the guard is about coverage, not the flag,
        # so a blanket refusal of every --only run would pass the refusal test below.
        self.seed()
        self.scan_everything()
        code, out, err = self.write("--only", "oaf-", "--only", "busybox", "--allow-worse")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(self.baseline.read_text()), FULL_RUN)

    def test_a_piece_with_no_package_database_is_recorded_as_null(self) -> None:
        # Not omitted. Omitting it is how an image the scanner cannot understand leaves the
        # baseline during a complete write: coverage satisfied, key gone, nothing says it exists.
        self.scan_everything()
        code, out, err = self.write()
        self.assertEqual(code, 0, out + err)
        self.assertIn("runner-check", json.loads(self.baseline.read_text()))
        self.assertIsNone(json.loads(self.baseline.read_text())["runner-check"])

    def test_an_only_run_that_misses_pieces_writes_nothing(self) -> None:
        self.seed()
        self.scans({API: {"CVE-1": _found("1.0")}})
        code, out, err = self.write("--only", "oaf-api")
        self.assertEqual(code, 2, out + err)
        self.assert_untouched()
        self.assertIn("refusing to write a baseline", err)
        self.assertIn("runner-check", err)
        self.assertIn("ui", err)

    def test_an_only_run_with_no_baseline_yet_writes_nothing(self) -> None:
        # The coverage guard's own case. With a file already there the dropped-piece guard would
        # refuse this too, so the test above passes with coverage removed -- it is the FIRST write
        # that coverage alone protects, and a partial first baseline has nothing to be compared
        # against afterwards.
        self.scans({API: {"CVE-1": _found("1.0")}})
        code, out, err = self.write("--only", "oaf-api")
        self.assertEqual(code, 2, out + err)
        self.assertFalse(self.baseline.exists(), "a partial first baseline was written")
        self.assertIn("produced nothing for", err)

    def test_a_run_that_produced_no_counts_at_all_writes_nothing(self) -> None:
        self.seed()
        self.scans({i: "NO_PACKAGE_DB" for i in BY_IMAGE})
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assert_untouched()
        self.assertIn("no counts at all", err)

    def test_a_write_that_would_drop_a_held_piece_is_refused(self) -> None:
        self.seed({"api": 7, "ui": 4, "runner-check": None, "gone": 2})
        self.scan_everything()
        code, out, err = self.write("--allow-worse")
        self.assertEqual(code, 2, out + err)
        self.assertIn("drops 1 piece(s)", err)
        self.assertIn("gone", err)

    def test_a_piece_that_had_a_count_and_is_now_unscannable_is_refused(self) -> None:
        # Coverage is satisfied -- every piece produced something -- and `ui` would silently turn
        # from a count into null, which is a loss of coverage rather than a new baseline.
        self.seed()
        self.scans({API: {"CVE-1": _found("1.0")}, UI: "NO_PACKAGE_DB", CHECK: "NO_PACKAGE_DB"})
        code, out, err = self.write("--allow-worse")
        self.assertEqual(code, 2, out + err)
        self.assert_untouched()
        self.assertIn("had a count and this run", err)
        self.assertIn("ui", err)

    def test_a_write_that_raises_an_allowance_is_refused_and_names_it(self) -> None:
        self.seed({"api": 0, "ui": 0, "runner-check": None})
        self.scan_everything()                       # api comes back at 1
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assertIn("refusing to raise the allowance", err)
        self.assertIn("api: 0 fixable at baseline, 1 now", err)
        self.assertEqual(json.loads(self.baseline.read_text())["api"], 0)

    def test_allow_worse_accepts_a_raised_allowance(self) -> None:
        # The positive control for the guard above: without it, a blanket refusal of every write
        # over an existing file passes.
        self.seed({"api": 0, "ui": 0, "runner-check": None})
        self.scan_everything()
        code, out, err = self.write("--allow-worse")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(self.baseline.read_text())["api"], 1)

    def test_a_lowered_count_needs_no_flag(self) -> None:
        self.seed()                                  # api 7
        self.scan_everything()                       # api 1
        code, out, err = self.write()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(self.baseline.read_text())["api"], 1)

    def test_an_untrustworthy_existing_baseline_is_not_overwritten(self) -> None:
        self.baseline.write_text("{not json")
        self.scan_everything()
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.baseline.read_text(), "{not json")
        self.assertIn("cannot be trusted", err)

    def test_an_unscannable_image_blocks_the_write(self) -> None:
        self.seed()
        self.scans({API: {}, UI: (None, "pull failed: fixture"), CHECK: "NO_PACKAGE_DB"})
        code, out, err = self.write()
        self.assertEqual(code, 2, out + err)
        self.assert_untouched()
        self.assertIn("could not scan every image", err)

    def test_a_write_is_refused_while_another_run_holds_the_lock(self) -> None:
        # Read, validate and replace are three operations. Two concurrent writes both read the
        # same allowance and the later replace wins, which can raise an allowance with neither run
        # passing --allow-worse. A unique temporary stops them sharing a temporary file; it does
        # not make the ratchet atomic.
        import fcntl
        self.seed()
        self.scan_everything()
        lock = self.baseline.with_name(self.baseline.name + ".lock")
        with open(lock, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, out, err = self.write("--allow-worse")
        self.assertEqual(code, 2, out + err)
        self.assertIn("another run holds", err)
        self.assert_untouched()

    def test_a_write_succeeds_once_the_lock_is_free(self) -> None:
        # The positive control: without it, refusing every write passes the test above.
        self.seed()
        self.scan_everything()
        code, out, err = self.write("--allow-worse")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(self.baseline.read_text()), FULL_RUN)

    def test_write_baseline_without_a_destination_is_refused(self) -> None:
        self.scan_everything()
        code, out, err = self.main("--write-baseline")
        self.assertEqual(code, 2, out + err)
        self.assertIn("needs --baseline", err)

    def test_no_temporary_file_is_left_beside_the_baseline(self) -> None:
        self.scan_everything()
        code, out, err = self.write()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if ".tmp" in p.name), [])

    def test_the_write_does_not_follow_a_symlink_planted_at_the_temporary_path(self) -> None:
        # A fixed `.tmp` beside the target is a predictable path in a directory the operator does
        # not necessarily own alone, and two runs in one checkout would also collide on it. The
        # name is unpredictable and created O_EXCL, so a planted file is untouched.
        victim = self.root / "victim"
        victim.write_text("do not overwrite me\n")
        planted = self.baseline.with_name(self.baseline.name + ".tmp")
        planted.symlink_to(victim)
        self.scan_everything()
        code, out, err = self.write()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(victim.read_text(), "do not overwrite me\n")
        self.assertEqual(json.loads(self.baseline.read_text()), FULL_RUN)


class ABaselineValueThatIsNotACount(_Harness):
    """Checked before anything is compared against it, in both directions.

    `json.loads` accepts `NaN` and `Infinity`, and plain `1e999` decodes to `inf` without any
    extension. An integer compares false against those, so the run reports nothing worse.
    """

    def setUp(self) -> None:
        super().setUp()
        self.scans({API: {"CVE-1": _found("1.0"), "CVE-2": _found("2.0")},
                    UI: {}, CHECK: "NO_PACKAGE_DB"})

    def _refused(self, body: str) -> tuple[int, str]:
        """Assert the refusal came from the VALIDATOR, not from some other guard.

        The earlier fixtures left `runner-check` out, so every one of them exited 2 because that
        piece was not in the baseline -- the unrelated not-held check -- and passed unchanged with
        the whole validation guard deleted. Measured: `{"api": NaN, "ui": 0}` gave
        `1 piece(s) are not in the baseline at all ... runner-check`. Every fixture here is
        otherwise complete and valid, so the only thing left to object to is the value.
        """
        self.baseline.write_text(body)
        code, out, err = self.compare()
        self.assertIn("cannot be trusted", err,
                      f"exit {code} came from something other than the validator: {err}")
        return code, err

    def test_an_infinite_allowance_is_refused_rather_than_passing_everything(self) -> None:
        code, err = self._refused('{"api": 1e999, "ui": 0, "runner-check": null}')
        self.assertEqual(code, 2)
        self.assertIn("cannot be trusted", err)
        self.assertNotIn("no image is worse", err)

    def test_nan_is_refused(self) -> None:
        self.assertEqual(self._refused('{"api": NaN, "ui": 0, "runner-check": null}')[0], 2)

    def test_a_boolean_is_refused(self) -> None:
        # True is an int in Python, so this is excluded by name, not by type.
        self.assertEqual(self._refused('{"api": true, "ui": 0, "runner-check": null}')[0], 2)

    def test_a_negative_count_is_refused(self) -> None:
        self.assertEqual(self._refused('{"api": -1, "ui": 0, "runner-check": null}')[0], 2)

    def test_a_string_count_is_refused(self) -> None:
        self.assertEqual(self._refused('{"api": "2", "ui": 0, "runner-check": null}')[0], 2)

    def test_a_list_instead_of_an_object_is_refused(self) -> None:
        self.assertEqual(self._refused('["api"]')[0], 2)

    def test_a_key_given_twice_is_refused(self) -> None:
        # JSON decodes a duplicate key to its LAST value, so the first is never validated and
        # never compared against. Measured: this document passed with exit 0, the -1 unseen.
        code, err = self._refused(
            '{"api": -1, "api": 100, "ui": 0, "runner-check": null}')
        self.assertEqual(code, 2)
        self.assertIn("more than once", err)

    def test_a_valid_baseline_is_accepted(self) -> None:
        # The positive control: the validator must not simply refuse everything.
        self.baseline.write_text('{"api": 2, "ui": 0, "runner-check": null}')
        code, out, err = self.compare()
        self.assertEqual(code, 0, out + err)
        self.assertIn("no image is worse", out)


class TheRatchet(_Harness):
    def setUp(self) -> None:
        super().setUp()
        self.scans({API: {"CVE-1": _found("1.0"), "CVE-2": _found("2.0")},
                    UI: {}, CHECK: "NO_PACKAGE_DB"})

    def test_a_piece_worse_than_its_baseline_exits_one_and_is_named(self) -> None:
        self.seed({"api": 1, "ui": 0, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 1, out + err)
        self.assertIn("WORSE THAN BASELINE", err)
        self.assertIn("api: 1 fixable at baseline, 2 now", err)

    def test_at_baseline_exits_zero(self) -> None:
        self.seed({"api": 2, "ui": 0, "runner-check": None})
        self.assertEqual(self.compare()[0], 0)

    def test_strictly_below_baseline_exits_zero(self) -> None:
        # Without this, `>` changed to `!=` passes: an improvement would be reported as worse.
        self.seed({"api": 5, "ui": 3, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 0, out + err)
        self.assertIn("no image is worse", out)

    def test_a_baseline_naming_a_piece_nobody_scanned_exits_two(self) -> None:
        self.seed({"api": 2, "ui": 0, "runner-check": None, "ghost": 0})
        code, out, err = self.compare()
        self.assertEqual(code, 2, out + err)
        self.assertIn("ghost", err)

    def test_a_piece_with_no_allowance_at_all_is_reported(self) -> None:
        self.seed({"api": 2, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 2, out + err)
        self.assertIn("not in the baseline at all", err)
        self.assertIn("ui", err)

    def test_a_regression_is_named_even_when_a_piece_is_also_missing(self) -> None:
        # Both diagnostics, then the exit status. Returning at the first problem meant a run with
        # a missing piece reported only that and never the regression it had already computed.
        self.seed({"api": 1, "ui": 0, "runner-check": None, "ghost": 0})
        code, out, err = self.compare()
        self.assertEqual(code, 2, out + err)
        self.assertIn("api: 1 fixable at baseline, 2 now", err)
        self.assertIn("ghost", err)

    def test_a_piece_recorded_as_unscannable_that_now_counts_is_reported(self) -> None:
        self.seed({"api": None, "ui": 0, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 2, out + err)
        self.assertIn("as unscannable that this run", err)
        self.assertIn("api", err)

    def test_a_piece_with_a_counted_allowance_that_became_unscannable_exits_two(self) -> None:
        # The write path refuses to turn a count into null. Nothing refused it here, so a piece
        # with an allowance of 3 that the scanner can no longer parse at all passed as "not worse"
        # and the run printed that nothing was wrong. Measured before this guard: EXIT=0, empty
        # stderr, "no image is worse than its baseline" on stdout.
        self.scans({API: {"CVE-1": _found("1.0")}, UI: "NO_PACKAGE_DB", CHECK: "NO_PACKAGE_DB"})
        self.seed({"api": 2, "ui": 3, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 2, out + err)
        self.assertIn("could not scan", err)
        self.assertIn("ui", err)
        self.assertNotIn("no image is worse", out)

    def test_an_unscannable_piece_absent_from_the_baseline_exits_two(self) -> None:
        # Computed from the rows alone, a piece that is both unscannable and unmentioned is held
        # by nothing and reported by nothing. Measured before this guard: EXIT=0.
        self.scans({API: {"CVE-1": _found("1.0")}, UI: "NO_PACKAGE_DB", CHECK: "NO_PACKAGE_DB"})
        self.seed({"api": 2, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 2, out + err)
        self.assertIn("not in the baseline at all", err)
        self.assertIn("ui", err)

    def test_a_piece_recorded_as_null_may_stay_unscannable(self) -> None:
        # The positive control for both guards above: a baseline that says the scanner cannot
        # speak about this piece, and a run where it still cannot, is the healthy case. Without
        # this, failing on every uncountable piece passes both tests.
        self.scans({API: {"CVE-1": _found("1.0")}, UI: "NO_PACKAGE_DB", CHECK: "NO_PACKAGE_DB"})
        self.seed({"api": 2, "ui": None, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 0, out + err)
        self.assertIn("no image is worse", out)

    def test_a_filtered_comparison_that_skipped_a_pinned_piece_exits_two(self) -> None:
        # The write path refuses a run that did not look at everything; the comparison path did
        # not. Measured before this guard: --only over a release pinning api, ui and runner-check,
        # against a baseline holding only api, exited 0 and printed "no image is worse than its
        # baseline" while ui was never scanned.
        self.scans({API: {}})
        self.seed({"api": 5})
        code, out, err = self.main("--baseline", str(self.baseline), "--only", "oaf-api")
        self.assertEqual(code, 2, out + err)
        self.assertIn("produced nothing for", err)
        self.assertIn("ui", err)
        self.assertNotIn("no image is worse", out)

    def test_a_run_that_counted_nothing_at_all_is_not_a_result(self) -> None:
        # Every image with no package database is the signature of a broken scanner or a wrong
        # argument, not of a clean release. Measured before this guard: exit 0.
        self.scans({i: "NO_PACKAGE_DB" for i in BY_IMAGE})
        self.seed({"api": 2, "ui": 0, "runner-check": None})
        code, out, err = self.compare()
        self.assertEqual(code, 2, out + err)
        self.assertIn("no image produced a count", err)

    def test_a_run_that_counted_nothing_fails_with_no_baseline_either(self) -> None:
        self.scans({i: "NO_PACKAGE_DB" for i in BY_IMAGE})
        code, out, err = self.main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("no image produced a count", err)

    def test_a_missing_baseline_file_exits_two(self) -> None:
        code, out, err = self.main("--baseline", str(self.root / "absent.json"))
        self.assertEqual(code, 2, out + err)
        self.assertIn("no baseline at", err)

    def test_with_no_baseline_a_count_fails_nothing_but_a_failed_scan_still_does(self) -> None:
        self.assertEqual(self.main()[0], 0)
        self.scans({API: {}, UI: (None, "pull failed: fixture"), CHECK: "NO_PACKAGE_DB"})
        code, out, err = self.main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("COULD NOT SCAN", out)


class RefusingToRunAtAll(_Harness):
    def test_no_docker_daemon_exits_two(self) -> None:
        scan.run = lambda cmd, timeout=1800: (False, "", "no daemon")
        self.scan_everything()
        code, out, err = self.main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("nothing was scanned", err)

    def test_an_untrusted_cache_exits_two_before_scanning(self) -> None:
        scan.prepare_cache = lambda: "it is world-writable"
        called = []
        scan.scan_one = lambda image: called.append(image) or ({}, None)
        code, out, err = self.main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("refusing to run", err)
        self.assertEqual(called, [], "it scanned despite refusing to run")

    def test_a_filter_matching_nothing_exits_two(self) -> None:
        self.scans({})
        code, out, err = self.main("--only", "nothing-matches-this")
        self.assertEqual(code, 2, out + err)
        self.assertIn("nothing was scanned", err)

    def test_two_pieces_sharing_a_last_path_segment_are_refused(self) -> None:
        # The baseline is keyed by the last segment, so `pieces.api` and `other.api` would collapse
        # into one key: a filtered write satisfies coverage for both and an unfiltered one keeps
        # whichever was processed last. It does not arise in today's release.yaml, which is exactly
        # why nothing would notice when it started to.
        scan.images_from_release = lambda path: {API: ["pieces.api", "other.api"], UI: ["pieces.ui"]}
        called = []
        scan.scan_one = lambda image: called.append(image) or ({}, None)
        code, out, err = self.main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("not unique", err)
        self.assertIn("api", err)
        self.assertEqual(called, [], "it scanned despite refusing to run")

    def test_distinct_last_segments_are_accepted(self) -> None:
        # The negative control: refusing whenever a piece appears under two parents would pass the
        # test above, and so would refusing every release.
        scan.images_from_release = lambda path: {API: ["pieces.api", "other.gateway"]}
        scan.scan_one = lambda image: ({"CVE-1": _found("1.0")}, None)
        code, out, err = self.main()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("not unique", err)

    def test_an_absent_release_file_exits_two(self) -> None:
        self.release.unlink()
        code, out, err = self.main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("no release file", err)


class _FakeTmp:
    """tempfile.TemporaryDirectory with a body we control, so `docker save` can be stubbed."""

    def __init__(self, path: str, write_export: bool = True) -> None:
        self.path, self.write_export = path, write_export

    def __call__(self, **kw):
        return self

    def __enter__(self) -> str:
        if self.write_export:
            (Path(self.path) / "image.tar").write_bytes(b"x" * 64)
        return self.path

    def __exit__(self, *exc: object) -> None:
        return None


class TheScanItself(unittest.TestCase):
    """The real scan_one, with only the docker commands stubbed, so the argv is the real one."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="oaf-scan-one-")
        self.addCleanup(self.tmp.cleanup)
        originals = {k: getattr(scan, k) for k in ("run", "CACHE", "db_usable_offline")}
        self.addCleanup(lambda: [setattr(scan, k, v) for k, v in originals.items()])
        scan.CACHE = self.tmp.name
        scan.db_usable_offline = lambda: True
        self.seen: list[list[str]] = []

    def _stub(self, *, pull=True, save=True, scanner=(True, "{}", ""), export=True):
        fake = _FakeTmp(self.tmp.name, write_export=export)
        self._restore_tmp = scan.tempfile.TemporaryDirectory
        scan.tempfile.TemporaryDirectory = fake
        self.addCleanup(lambda: setattr(scan.tempfile, "TemporaryDirectory", self._restore_tmp))

        def run(cmd, timeout=1800):
            self.seen.append(cmd)
            if cmd[1] == "pull":
                return (pull, "", "" if pull else "denied")
            if cmd[1] == "save":
                return (save, "", "" if save else "no space")
            return scanner
        scan.run = run

    def argv(self) -> list[str]:
        for cmd in self.seen:
            if len(cmd) > 1 and cmd[1] == "run":
                return cmd
        self.fail(f"the scanner was never invoked; commands were {[c[:2] for c in self.seen]}")

    def test_the_cache_is_mounted_at_the_directory_passed_to_the_scanner(self) -> None:
        # Reaches the argv. The earlier version stubbed the pull as a failure, so scan_one
        # returned first and deleting the -v line or --cache-dir passed the suite.
        self._stub(scanner=(True, json.dumps(
            {"Metadata": {"OS": {"Family": "alpine"}}, "Results": []}), ""))
        scan.scan_one("img@sha256:" + "a" * 64)
        argv = self.argv()
        self.assertIn("--cache-dir", argv)
        passed = argv[argv.index("--cache-dir") + 1]
        self.assertIn(f"{scan.CACHE}:{passed}", argv,
                      f"the cache is not mounted at {passed}, which the scanner is told to use")
        self.assertEqual(passed, scan.TRIVY_CACHE)
        self.assertTrue(str(scan.db_meta()).startswith(scan.CACHE),
                        f"{scan.db_meta()} is not inside the mounted cache")

    def test_the_metadata_path_sits_directly_under_the_mounted_cache(self) -> None:
        self.assertEqual(scan.db_meta(), Path(scan.CACHE) / "db" / "metadata.json")

    def test_a_fresh_database_runs_the_scanner_with_no_network(self) -> None:
        self._stub()
        scan.db_usable_offline = lambda: True
        scan.scan_one("img@sha256:" + "a" * 64)
        argv = self.argv()
        self.assertEqual(argv[argv.index("--network") + 1], "none")

    def test_a_stale_database_is_given_bridge(self) -> None:
        # The negative control for the test above: without it, a hardcoded "none" passes.
        self._stub()
        scan.db_usable_offline = lambda: False
        scan.scan_one("img@sha256:" + "a" * 64)
        argv = self.argv()
        self.assertEqual(argv[argv.index("--network") + 1], "bridge")

    def test_a_failed_pull_could_not_scan(self) -> None:
        self._stub(pull=False)
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertIsNone(findings)
        self.assertIn("pull failed", error)

    def test_a_failed_export_could_not_scan(self) -> None:
        self._stub(save=False)
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertIsNone(findings)
        self.assertIn("could not export", error)

    def test_an_export_that_writes_nothing_could_not_scan(self) -> None:
        # Reports success and leaves no file. Without this guard it is scanned as an empty image,
        # which reads as clean.
        self._stub(export=False)
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertIsNone(findings)
        self.assertIn("empty file", error)

    def test_a_scanner_exiting_non_zero_could_not_scan(self) -> None:
        self._stub(scanner=(False, "", "panic"))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertIsNone(findings)
        self.assertIn("exited non-zero", error)

    def test_output_that_does_not_parse_could_not_scan(self) -> None:
        self._stub(scanner=(True, "not json at all", ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertIsNone(findings)
        self.assertIn("could not parse", error)

    def test_no_results_and_no_os_is_the_no_package_database_case(self) -> None:
        self._stub(scanner=(True, "{}", ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertEqual(findings, "NO_PACKAGE_DB")
        self.assertIsNone(error)

    def test_an_empty_results_list_with_no_os_is_not_a_clean_count(self) -> None:
        # Testing `Results is None` alone let `{"Results": []}` through as an ordinary zero, so a
        # structurally empty answer about an image nothing was read from was indistinguishable
        # from an image with nothing wrong in it. Measured: findings={}, error=None.
        self._stub(scanner=(True, json.dumps({"Results": []}), ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertEqual(findings, "NO_PACKAGE_DB")

    def test_results_of_the_wrong_type_is_not_a_clean_count(self) -> None:
        # `or []` flattens a false to the same empty iteration, so this reached the same zero.
        self._stub(scanner=(True, json.dumps({"Results": False}), ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertEqual(findings, "NO_PACKAGE_DB")

    def test_a_vulnerability_record_with_no_id_refuses_this_image_only(self) -> None:
        # Uncaught, this raised KeyError out of main() and killed the whole run -- nothing after
        # this image was scanned and the regressions already measured were never reported. "I
        # could not read this answer" is a refusal about one image, not a zero and not a crash.
        self._stub(scanner=(True, json.dumps({"Metadata": {"OS": {"Family": "debian"}},
                                              "Results": [{"Target": "t",
                                                           "Vulnerabilities": [{}]}]}), ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertIsNone(findings)
        self.assertIn("unexpected shape", error)

    def test_a_vulnerability_list_of_the_wrong_type_refuses_this_image_only(self) -> None:
        self._stub(scanner=(True, json.dumps({"Metadata": {"OS": {"Family": "debian"}},
                                              "Results": [{"Vulnerabilities": "oops"}]}), ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertIsNone(findings)
        self.assertIn("unexpected shape", error)

    def test_a_target_with_no_vulnerabilities_is_a_clean_count(self) -> None:
        # The positive control for the two above: a real scan of a real image with nothing wrong
        # reports targets and no vulnerabilities, and must still be counted as zero.
        self._stub(scanner=(True, json.dumps({"Results": [{"Target": "usr/bin/x"}]}), ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertEqual(findings, {})
        self.assertIsNone(error)

    def test_a_recognised_os_with_nothing_found_is_a_clean_count(self) -> None:
        # The negative control: it must not report every quiet answer as having no package
        # database, or a genuinely clean image would never be counted.
        self._stub(scanner=(True, json.dumps({"Metadata": {"OS": {"Family": "debian"}}}), ""))
        findings, error = scan.scan_one("img@sha256:" + "a" * 64)
        self.assertEqual(findings, {})
        self.assertIsNone(error)


class CountingOneAdvisoryReportedTwice(_Harness):
    """Through main(), so the number asserted is the one the baseline records.

    A helper recomputing the arithmetic beside the script would pass unchanged if `fixable`
    became `len(findings)`.
    """

    def _run(self, records: list[dict]) -> dict:
        doc = {"Metadata": {"OS": {"Family": "alpine"}},
               "Results": [{"Target": "usr/bin/caddy", "Vulnerabilities": records}]}
        scan.images_from_release = lambda path: {API: ["pieces.api"]}
        fake = _FakeTmp(str(self.root))
        restore = scan.tempfile.TemporaryDirectory
        scan.tempfile.TemporaryDirectory = fake
        scan.run = lambda cmd, timeout=1800: (
            (True, json.dumps(doc), "") if len(cmd) > 1 and cmd[1] == "run" else (True, "", ""))
        try:
            code, out, err = self.write("--allow-worse")
        finally:
            scan.tempfile.TemporaryDirectory = restore
        self.assertEqual(code, 0, out + err)
        return {"baseline": json.loads(self.baseline.read_text()), "stdout": out}

    def test_fixable_is_the_same_whichever_order_the_records_arrive(self) -> None:
        unfixed = _vuln("CVE-X", "go-jose/v3", "")
        fixed = _vuln("CVE-X", "go-jose/v4", "4.1.6")
        self.assertEqual(self._run([unfixed, fixed])["baseline"], {"api": 1})
        self.assertEqual(self._run([fixed, unfixed])["baseline"], {"api": 1},
                         "FIXABLE moved when only the record order changed")

    def test_an_advisory_unfixed_in_every_package_is_not_fixable(self) -> None:
        # Negative control: without it, `fixable` could be `len(findings)`.
        self.assertEqual(self._run([_vuln("CVE-Y", "a", ""), _vuln("CVE-Y", "b", "")])["baseline"],
                         {"api": 0})

    def test_repeated_records_are_one_advisory_not_two(self) -> None:
        self.assertIn("  1 found", self._run([_vuln("CVE-Z", "a", ""),
                                              _vuln("CVE-Z", "b", "")])["stdout"])

    def test_critical_survives_a_lower_severity_record_in_either_order(self) -> None:
        # The two halves aggregate INDEPENDENTLY, so the unfixed record is the critical one: if
        # updating severity overwrote the fixable record, FIXABLE would move with the order.
        high = _vuln("CVE-W", "a", "1.0", "HIGH")
        crit = _vuln("CVE-W", "b", "", "CRITICAL")
        for records in ([high, crit], [crit, high]):
            with self.subTest(order=[r["PkgName"] for r in records]):
                result = self._run(records)
                self.assertIn("  1 critical", result["stdout"])
                self.assertEqual(result["baseline"], {"api": 1})

    def test_a_high_only_scan_reports_no_criticals(self) -> None:
        # Negative control for the test above: without it, counting every advisory as critical
        # passes.
        self.assertIn("  0 critical", self._run([_vuln("CVE-V", "a", "1.0", "HIGH")])["stdout"])


class ReadingTheRelease(unittest.TestCase):
    """The real walker, against real YAML, since every piece name comes from it."""

    def _images(self, text: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "release.yaml"
            path.write_text(text)
            return scan.images_from_release(path)

    def test_one_image_pinned_by_two_pieces_is_scanned_once(self) -> None:
        got = self._images(
            "pieces:\n"
            f"  engines-minimal:\n    image: {API}\n"
            f"  box-ingestion:\n    image: {API}\n"
            f"  ui:\n    image: {UI}\n")
        self.assertEqual(len(got), 2, got)
        self.assertEqual(sorted(got[API]), ["pieces.box-ingestion", "pieces.engines-minimal"])

    def test_prose_containing_the_word_image_is_not_an_image(self) -> None:
        got = self._images(f"pieces:\n  ui:\n    image: {UI}\n    note: the image is pinned\n")
        self.assertEqual(list(got), [UI])


if __name__ == "__main__":
    unittest.main()
