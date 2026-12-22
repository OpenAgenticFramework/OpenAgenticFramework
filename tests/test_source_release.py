# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/source_release.py, the release file of a from-source build. Run from the
repository root:

    python3 -I -m unittest discover -s tests -v

The committed release.yaml is the input, as scripts/build_from_source.sh passes it. Each component
checkout is a real git repository made in a temporary directory, with the files the writer reads
(pyproject.toml or package.json, uv.lock).
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import gen_compose  # noqa: E402
import source_release  # noqa: E402

FP = "sha256:" + "7" * 64
KERNEL_REV = "d5ae7535cd2aca3a85b71d1d4375c321a78149df"
LOCK = f"""
[[package]]
name = "oaf-kernel"
version = "0.8.0"
source = {{ git = "https://github.com/OpenAgenticFramework/oaf-kernel.git?rev={KERNEL_REV}#{KERNEL_REV}" }}
"""
DESCRIPTOR = json.dumps({"engines": [
    {"engine_id": "minimal", "version": "0.4.0", "image_digest": "sha256:unset"},
    {"engine_id": gen_compose.ENGINE_PIECES["engines-opencode"], "version": "0.1.0",
     "image_digest": "sha256:unset"},
]})


def _repo(base: Path, name: str, files: dict[str, str]) -> Path:
    repo = base / name
    repo.mkdir()
    for rel, text in files.items():
        (repo / rel).write_text(text)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    return repo


def _image(name: str, n: int) -> str:
    return f"localhost:5000/{name}@sha256:{n:064d}"


class SourceReleaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        py = {"pyproject.toml": '[project]\nname = "x"\nversion = "1.2.3"\n', "uv.lock": LOCK}
        self.api = _repo(base, "oaf-api", py)
        self.ui = _repo(base, "oaf-ui", {"package.json": '{"version": "0.0.1"}'})
        self.engines = _repo(base, "oaf-engines", py)
        self.box = _repo(base, "oaf-box", py)
        self.out = base / "out"
        self.desc = base / "engines.json"
        self.desc.write_text(DESCRIPTOR)

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *built):
        return source_release.main([
            "--release", str(ROOT / "release.yaml"), "--out", str(self.out), "--root", FP,
            "--engines-descriptor", str(self.desc), *built])

    def built(self):
        return [
            f"api={_image('oaf-api', 1)}@{self.api}", f"ui={_image('oaf-ui', 2)}@{self.ui}",
            f"engines-minimal={_image('oaf-engines-minimal', 3)}@{self.engines}",
            f"box=@{self.box}",
        ]

    def test_built_pieces_are_read_from_source_and_the_rest_left_out(self):
        self.assertEqual(self.run_main(*self.built()), 0)
        m = gen_compose.load(str(self.out / "release.yaml"))
        self.assertEqual(m["platform_root_fingerprint"], FP)
        commit = subprocess.run(["git", "-C", str(self.api), "rev-parse", "HEAD"],
                                capture_output=True, text=True, check=True).stdout.strip()
        api = m["pieces"]["api"]
        self.assertEqual(api["image"], _image("oaf-api", 1))
        self.assertEqual(api["commit"], commit)
        self.assertEqual(api["version"], f"1.2.3+{commit[:7]}")
        self.assertEqual(api["kernel"], f"0.8.0+{KERNEL_REV}")
        committed = gen_compose.parse_manifest((ROOT / "release.yaml").read_text())
        self.assertEqual(api["entry_points"], committed["pieces"]["api"]["entry_points"])
        self.assertEqual(m["pieces"]["ui"]["kernel"], "none")
        self.assertNotIn("image", m["pieces"]["box"])
        # Unbuilt pins kept; PLATFORM images this build did not make are absent.
        self.assertEqual(m["pieces"]["postgres"], committed["pieces"]["postgres"])
        self.assertNotIn("engines-opencode", m["pieces"])
        self.assertNotIn("runner", m["pieces"])
        # Checked as a SET rather than as "no ghcr.io anywhere", which is what this used to assert.
        # #191 made `postgres` an organization image (oaf-postgres) that this script keeps and does
        # not build, so the blanket form would have had to be deleted for the pin to land. The
        # failure actually worth catching is a PLATFORM piece surviving unbuilt -- an operator
        # building from source would then silently run a prebuilt api, ui or runner -- and naming
        # the permitted set catches that while a blanket absence no longer can.
        org = {n for n, f in m["pieces"].items() if "ghcr.io/" in f.get("image", "")}
        self.assertEqual(org, {"postgres"},
                         "an organization image this build did not make is in the result")
        for name in source_release.KEPT_UNBUILT:
            if name in committed["pieces"]:
                self.assertEqual(m["pieces"][name], committed["pieces"][name], name)

    def test_descriptor_names_the_built_digest_and_drops_engines_not_built(self):
        self.assertEqual(self.run_main(*self.built()), 0)
        engines = json.loads((self.out / "engines.json").read_text())["engines"]
        self.assertEqual([e["engine_id"] for e in engines], ["minimal"])
        self.assertEqual(engines[0]["image_digest"], "sha256:" + "0" * 63 + "3")

    def test_a_piece_the_release_does_not_have_is_refused(self):
        self.assertEqual(self.run_main(*self.built(), f"nosuch={_image('x', 4)}@{self.api}"), 1)
        self.assertFalse((self.out / "release.yaml").exists())

    def test_a_bad_root_is_refused(self):
        rc = source_release.main([
            "--release", str(ROOT / "release.yaml"), "--out", str(self.out), "--root", "sha256:0",
            "--engines-descriptor", str(self.desc), *self.built()])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
