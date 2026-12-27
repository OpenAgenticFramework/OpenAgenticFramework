# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""scripts/check_image_kernels.py: the kernel read from each pinned image, against the one declared
for it and the floor (OpenAgenticFramework#25). Docker is faked; the release gate runs it for real."""

import contextlib
import io
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_image_kernels as cik  # noqa: E402
import gen_compose as gen  # noqa: E402

A, B = "a" * 40, "b" * 40


def manifest(floor="0.8.0", **kernels):
    pieces = {n: {"kernel": k, "image": f"ghcr.io/openagenticframework/oaf-{n}@sha256:{'1' * 64}"}
              for n, k in kernels.items()}
    return {"release": "2026.12.1", "kernel_floor": floor, "pieces": pieces}


class ImageKernels(unittest.TestCase):
    def failures(self, m, found):
        return cik.check(m, read=lambda image: found)[0]

    def test_a_declared_kernel_the_image_does_not_contain_fails_naming_both(self):
        m = manifest(api=f"0.8.0+{A}")
        gen.check_kernel_floor(m)  # the generator's check passes it: it reads the declared value
        got = self.failures(m, f"0.7.0+{B}")
        self.assertEqual(len(got), 2, got)
        self.assertIn("older than kernel_floor 0.8.0", got[0])
        for line in got:
            self.assertIn(f"0.8.0+{A}", line)
            self.assertIn(f"0.7.0+{B}", line)

    def test_the_floor_reads_the_image_even_when_the_commit_agrees(self):
        got = self.failures(manifest(api=f"0.8.0+{A}"), f"0.7.0+{A}")
        self.assertEqual(len(got), 1, got)
        self.assertIn("older than kernel_floor", got[0])

    def test_another_commit_or_no_commit_is_a_mismatch(self):
        for found in (f"0.8.0+{B}", "0.8.0"):
            self.assertEqual(len(self.failures(manifest(api=f"0.8.0+{A}"), found)), 1, found)

    def test_a_bare_version_is_compared_as_a_version(self):
        self.assertEqual(self.failures(manifest(api="0.8.0"), f"0.8.0+{A}"), [])
        self.assertEqual(len(self.failures(manifest(api="0.8.0"), f"0.9.0+{A}")), 1)

    def test_an_image_that_cannot_be_read_is_a_failure(self):
        m = manifest(api=f"0.8.0+{A}")
        for found in (None, "", "unknown", f"0.8.0rc1+{A}"):
            self.assertIn("could not read", self.failures(m, found)[0])

        def broken(image):
            raise cik.ProposeError("oaf-api: docker pull failed")
        self.assertIn("docker pull failed", cik.check(m, read=broken)[0][0])

    def test_a_piece_without_an_image_is_said_and_an_empty_check_fails(self):
        m = manifest(api=f"0.8.0+{A}", box=f"0.8.0+{A}", ui="none")
        del m["pieces"]["box"]["image"]
        failures, notes = cik.check(m, read=lambda image: f"0.8.0+{A}")
        self.assertEqual(failures, [])
        self.assertEqual([n.split(":")[0] for n in notes], ["NOT CHECKED box"])
        self.assertEqual(len(cik.check(manifest(ui="none"), read=None)[0]), 1)

    def test_the_command_fails_on_the_real_manifest_when_the_images_hold_another_kernel(self):
        out = io.StringIO()
        with mock.patch.object(cik, "scan_image", lambda repo, digest: (
                {}, {"oaf-kernel": [{"version": "0.6.0", "commit": B, "error": None}]})), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cik.main([str(ROOT / "release.yaml")]), 1)
        self.assertRegex(out.getvalue(), rf"FAIL api: .*0\.6\.0\+{B}")

    def test_the_release_gate_runs_it(self):
        gate = (ROOT / "scripts" / "release_gate.sh").read_text()
        self.assertTrue(re.search(r"^if out=\$\(python3 -I scripts/check_image_kernels\.py release\.yaml", gate, re.M))
        self.assertIn('record "FAIL image-kernels"', gate)


if __name__ == "__main__":
    unittest.main()
