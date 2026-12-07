# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/check_platform_packages.py (OpenAgenticFramework#731). Run from the
repository root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

**The fixture is real.** tests/fixtures/platform-packages/ holds oaf/builtin and oaf/assistant as
oaf-box's own ``python -m oaf_box.builtin.build release --version 0.1.0`` wrote them, run in the
engines-minimal image that installs oaf-box 8e07132 (``ENGINE_8E07132``) -- which is what the
oaf-box v0.1.0 release shipped -- signed by a root generated inside that container and discarded
with it. Only public material is committed: the archives, the signatures and the certificates. Each
directory is named by the **kernel's** ``identity_digest``, so the reader's own digest is checked
against an implementation it does not share.

**What the producer gives** is measured, not invented: ``PRODUCED`` is what the check's producer
printed on 2 Dec 2026 when run in the engines images pinned for box 8e07132 and box e3fe59b. The
two assistant digests are the issue's table (``4a850b1e…`` and ``1fbaf72b…``).

The checks run the script the way the gate does, through ``main`` and a ``docker`` on ``PATH``: a
stand-in that serves the image's packages directory as ``docker cp`` would, prints the producer's
answer for ``docker run``, and logs every call, so a test can also say what was **not** run.
"""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location(
    "check_platform_packages", SCRIPTS / "check_platform_packages.py"
)
cpp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpp)

FIXTURE = ROOT / "tests" / "fixtures" / "platform-packages"
#: The throwaway root the fixture was signed with (printed by oaf-box's build when it signed).
FIXTURE_ROOT = "sha256:6da0474e368ee3daac870588f754b068f894c187571721bc5bbf76deeb3ccd64"
OTHER_ROOT = "sha256:" + "1" * 64
BUILTIN_ID = "sha256:1e2fa0bd5a2612896ce11e04ba0fa013e4ae7ee8fca4d328602ccecc29ba8fa2"
ASSISTANT_8E07132 = "sha256:4a850b1e56e84641dbbafe09750e937879b106673c3fe0735361908a6f969cd1"
ASSISTANT_E3FE59B = "sha256:1fbaf72bb13d7706c9ebca27b5a66410e93c0cf2ac03f0b0cb667713db26b138"
BOX_8E07132 = "8e07132d01e3d4d60889649c2a47b4fdac7cb01e"
BOX_E3FE59B = "e3fe59bc6301e5bd1793cd75d54747870ad8b61f"
ENGINE_8E07132 = "2cbc0440dcaccfb3ee6ec6b6fc9f8a06e122d75d13e944ed0523ee36b3a41f68"
ENGINE_E3FE59B = "bb18333f3b2517d12220248d16cb00fc3fd0cdf619b7dea58d5c435bfd83c6d0"
#: What the producer printed in each engines image (module docstring).
PRODUCED = {
    BOX_8E07132: {"commit": BOX_8E07132, "identities": {
        "oaf/builtin 0.1.0 x86_64": BUILTIN_ID,
        "oaf/assistant 0.1.0 x86_64": ASSISTANT_8E07132}},
    BOX_E3FE59B: {"commit": BOX_E3FE59B, "identities": {
        "oaf/builtin 0.1.0 x86_64": BUILTIN_ID,
        "oaf/assistant 0.1.0 x86_64": ASSISTANT_E3FE59B}},
}
API_IMAGE = "ghcr.io/openagenticframework/oaf-api@sha256:" + "a" * 64


def release(fingerprint: str = FIXTURE_ROOT, box: str = BOX_8E07132,
            engine: str = ENGINE_8E07132) -> str:
    return (
        "release: 0.1.0\n"
        f"platform_root_fingerprint: {fingerprint}\n"
        "pieces:\n"
        "  api:\n    version: 0.8.4+aaaaaaa\n"
        f"    image: {API_IMAGE}\n    kernel: 0.8.0\n"
        "  engines-minimal:\n    version: 0.4.0+bbbbbbb\n"
        f"    image: ghcr.io/openagenticframework/oaf-engines-minimal@sha256:{engine}\n"
        "    kernel: 0.8.0\n"
        f"  box:\n    version: 0.1.0+{box[:7]}\n    commit: {box}\n    kernel: 0.8.0\n"
    )


def mounts(*packages: str) -> dict[str, dict[str, bytes]]:
    """The fixture's mounts for ``packages`` (``builtin``, ``assistant``), keyed by directory."""
    out = {}
    for p in packages:
        (mount,) = (FIXTURE / p).iterdir()
        out[mount.name] = {f.name: f.read_bytes() for f in mount.iterdir()}
    return out


def image_tar(found: dict[str, dict[str, bytes]]) -> bytes:
    """What ``docker cp <ctr>:/usr/share/oaf/platform-packages -`` writes: the directory itself,
    with the build's ``.gitkeep``, and each mount under it."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        def add(name: str, data: bytes | None) -> None:
            info = tarfile.TarInfo(name)
            if data is None:
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            else:
                info.size, info.mode = len(data), 0o644
                tar.addfile(info, io.BytesIO(data))
        add("platform-packages", None)
        add("platform-packages/.gitkeep", b"")
        for mount, files in found.items():
            add(f"platform-packages/{mount}", None)
            for name, data in files.items():
                add(f"platform-packages/{mount}/{name}", data)
    return buf.getvalue()


FAKE_DOCKER = r'''
import json, os, sys
d = os.environ["FAKE_DOCKER_DIR"]
with open(os.path.join(d, "calls.log"), "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
cmd = sys.argv[1]
if cmd == "create":
    print("c0ffee")
elif cmd == "cp":
    sys.stdout.buffer.write(open(os.path.join(d, "image.tar"), "rb").read())
elif cmd == "rm":
    pass
elif cmd == "run":
    if not sys.stdin.read().strip():
        sys.exit("the script arrived empty")
    which = "verified.json" if os.environ["FAKE_API_IMAGE"] in sys.argv else "produced.json"
    sys.stdout.write(open(os.path.join(d, which)).read())
else:
    sys.exit(f"unexpected docker {cmd}")
'''


class Run:
    def __init__(self, done: subprocess.CompletedProcess, calls: list[list[str]]) -> None:
        self.code, self.out, self.calls = done.returncode, done.stdout, calls

    def rule(self, n: int) -> str:
        """The one line the check printed for rule ``n``."""
        found = [ln for ln in self.out.splitlines() if ln.split(":")[0].endswith(f"rule {n}")]
        assert len(found) == 1, f"rule {n} printed {len(found)} lines:\n{self.out}"
        return found[0]


def run_raw(release_text: str, tar_bytes: bytes, produced: dict | None = None) -> Run:
    return run(release_text, None, produced, tar_bytes=tar_bytes, verified={})


def accepted(found: dict[str, dict[str, bytes]], root: str = FIXTURE_ROOT) -> dict:
    """What the api image's verifier answers for mounts it accepts: per mount path, ok, the
    identity (the directory's name, as the kernel named it) and the root it verified against."""
    return {path: {"ok": True, "identity": "sha256:" + path.rsplit("/", 1)[-1], "root": root}
            for path in found}


def run(release_text: str, found: dict[str, dict[str, bytes]] | None,
        produced: dict | None = None, *, docker: bool = True,
        tar_bytes: bytes | None = None, verified: dict | None = None) -> Run:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "release.yaml").write_text(release_text)
        bin_dir = t / "bin"
        bin_dir.mkdir()
        if docker:
            fake = bin_dir / "docker"
            fake.write_text(f"#!{sys.executable}\n{FAKE_DOCKER}")
            fake.chmod(0o755)
            (t / "image.tar").write_bytes(tar_bytes if tar_bytes is not None
                                          else image_tar(found or {}))
            (t / "produced.json").write_text(json.dumps(produced or {}))
            (t / "verified.json").write_text(json.dumps(
                verified if verified is not None else accepted(found or {})))
        env = {"PATH": str(bin_dir), "FAKE_DOCKER_DIR": tmp, "FAKE_API_IMAGE": API_IMAGE}
        done = subprocess.run(
            [sys.executable, "-I", str(SCRIPTS / "check_platform_packages.py"),
             str(t / "release.yaml")],
            capture_output=True, text=True, env=env, timeout=120,
        )
        log = t / "calls.log"
        calls = [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []
    return Run(done, calls)


class TheFixtureIsWhatTheKernelDigested(unittest.TestCase):
    def test_each_real_mount_reads_self_consistent_under_its_kernel_identity(self):
        # The directory names were given by oaf-kernel's identity_digest inside oaf-box's build;
        # the reader's own digest must land on the same value, and the certificate on the root the
        # build printed. A reader that digested anything else (the archive's bytes, the tar
        # headers, the envelopes) would disagree here.
        for package, want in (("builtin", BUILTIN_ID), ("assistant", ASSISTANT_8E07132)):
            ((mount, files),) = mounts(package).items()
            got = cpp.read_mount(mount, files)
            self.assertEqual(got.faults, [])
            self.assertEqual((got.name, got.version, got.arch), (f"oaf/{package}", "0.1.0", "x86_64"))
            self.assertEqual(got.identity, want)
            self.assertEqual(got.identity, f"sha256:{mount}")
            self.assertEqual(got.roots, {FIXTURE_ROOT})

    def test_a_tampered_archive_no_longer_matches_its_directory(self):
        # Control for the test above: one byte of the wheel changed and the identity moves off the
        # directory's name, so the reader is digesting the archive's contents.
        ((mount, files),) = mounts("builtin").items()
        raw = io.BytesIO(files["package.oafx"])
        out = io.BytesIO()
        with tarfile.open(fileobj=raw) as src, tarfile.open(fileobj=out, mode="w") as dst:
            for m in src:
                data = src.extractfile(m).read()
                if m.name.startswith("wheels/"):
                    data = data[:-1] + bytes([data[-1] ^ 1])
                dst.addfile(m, io.BytesIO(data))
        got = cpp.read_mount(mount, {**files, "package.oafx": out.getvalue()})
        self.assertNotEqual(got.identity, f"sha256:{mount}")
        self.assertTrue(any("not its directory's name" in f for f in got.faults), got.faults)


class ThePositiveControl(unittest.TestCase):
    def test_packages_signed_from_the_pinned_box_under_the_pinned_root_pass_all_three(self):
        r = run(release(), mounts("builtin", "assistant"), PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 0, r.out)
        self.assertEqual(r.rule(1), "PASS rule 1: the fingerprint is set and the image carries "
                                    "oaf/assistant 0.1.0, oaf/builtin 0.1.0")
        # Rule 2 names both identities it compared: a PASS that compared nothing cannot say them.
        self.assertIn(f"oaf/assistant 0.1.0 {ASSISTANT_8E07132}", r.rule(2))
        self.assertIn(f"oaf/builtin 0.1.0 {BUILTIN_ID}", r.rule(2))
        self.assertTrue(r.rule(2).startswith("PASS rule 2: each identity is what box 8e07132"))
        self.assertEqual(r.rule(3), f"PASS rule 3: every package verifies, with the installer's "
                                    f"verifier, against the pinned root {FIXTURE_ROOT}")
        self.assertTrue(r.out.rstrip().endswith("PASS platform packages: the image's packages, "
                                                "the box pin and the root agree"))

    def test_each_image_is_run_once_isolated_and_asked_the_right_question(self):
        r = run(release(), mounts("builtin", "assistant"), PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 0, r.out)
        runs = [c for c in r.calls if c[0] == "run"]
        self.assertEqual(len(runs), 2)
        producer = next(c for c in runs if API_IMAGE not in c)
        verifier = next(c for c in runs if API_IMAGE in c)
        self.assertIn(f"ghcr.io/openagenticframework/oaf-engines-minimal@sha256:{ENGINE_8E07132}",
                      producer)
        for c in (producer, verifier):
            for flag in ("--network", "none", "--read-only", "--cap-drop", "ALL"):
                self.assertIn(flag, c)
        # The producer was asked for exactly the shipped packages, by name, version and arch.
        self.assertEqual(json.loads(producer[-1]), [["oaf/assistant", "0.1.0", "x86_64"],
                                                    ["oaf/builtin", "0.1.0", "x86_64"]])
        # The verifier is asked to verify against the pinned root, in the installer's directory.
        self.assertEqual(verifier[-2:], [json.dumps({"*": FIXTURE_ROOT}),
                                         "/usr/share/oaf/platform-packages"])
        self.assertEqual([c[0] for c in r.calls if API_IMAGE in c], ["create", "run"])
        self.assertIn(["rm", "-f", "c0ffee"], r.calls)

    def test_with_the_fingerprint_unset_each_mount_is_verified_against_its_own_root(self):
        found = mounts("builtin", "assistant")
        r = run(release(fingerprint=cpp.UNSET_ROOT), found, PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 0, r.out)
        verifier = next(c for c in r.calls if c[0] == "run" and API_IMAGE in c)
        self.assertEqual(json.loads(verifier[-2]), {m: FIXTURE_ROOT for m in found})


class Rule1PlantedControl(unittest.TestCase):
    def test_a_fingerprint_set_against_an_image_with_no_packages_fails_rule_1_only(self):
        # The image oaf-api#556 built from an empty directory: `.gitkeep` and nothing else, which is
        # what the pinned image carried on 2 Dec 2026.
        r = run(release(), {})
        self.assertEqual(r.code, 1, r.out)
        self.assertTrue(r.rule(1).startswith(
            f"FAIL rule 1: platform_root_fingerprint is set ({FIXTURE_ROOT}) but the pinned oaf-api "
            "image carries no platform package under /usr/share/oaf/platform-packages/"), r.out)
        self.assertTrue(r.rule(2).startswith("PASS rule 2: compared nothing"), r.out)
        self.assertTrue(r.rule(3).startswith("PASS rule 3: compared nothing"), r.out)
        self.assertEqual([c for c in r.calls if c[0] == "run"], [])

    def test_a_fingerprint_set_against_an_image_missing_the_assistant_fails_rule_1(self):
        r = run(release(), mounts("builtin"), PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 1, r.out)
        self.assertEqual(r.rule(1), "FAIL rule 1: platform_root_fingerprint is set but the pinned "
                                    "oaf-api image carries no oaf/assistant (it carries "
                                    "oaf/builtin 0.1.0)")
        self.assertTrue(r.rule(2).startswith("PASS rule 2"), r.out)
        self.assertTrue(r.rule(3).startswith("PASS rule 3"), r.out)


class Rule2PlantedControl(unittest.TestCase):
    def test_the_2_dec_disagreement_by_digest(self):
        # OpenAgenticFramework#731's measurement: oaf-box v0.1.0 was signed from main (8e07132)
        # and release.yaml pinned box e3fe59b, whose engines image installs e3fe59b. oaf/builtin is
        # the same from both; oaf/assistant is not, and the box refused it (CodeMismatch).
        r = run(release(box=BOX_E3FE59B, engine=ENGINE_E3FE59B),
                mounts("builtin", "assistant"), PRODUCED[BOX_E3FE59B])
        self.assertEqual(r.code, 1, r.out)
        self.assertEqual(
            r.rule(2),
            f"FAIL rule 2: oaf/assistant 0.1.0: the image ships {ASSISTANT_8E07132} but box "
            f"e3fe59b produces {ASSISTANT_E3FE59B} (the box refuses a package that is not its own "
            "code: CodeMismatch)",
        )
        self.assertTrue(r.rule(1).startswith("PASS rule 1"), r.out)
        self.assertTrue(r.rule(3).startswith("PASS rule 3"), r.out)

    def test_an_engines_image_that_installs_another_commit_than_the_box_pin_fails_rule_2(self):
        # The pin says e3fe59b; the engines image (the one the box starts from) installs 8e07132.
        # Its identities match the image's packages, which is exactly why they must not be
        # trusted: they are not the pin's.
        r = run(release(box=BOX_E3FE59B, engine=ENGINE_8E07132),
                mounts("builtin", "assistant"), PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 1, r.out)
        self.assertEqual(r.rule(2), f"FAIL rule 2: the engines-minimal image installs oaf-box "
                                    f"{BOX_8E07132}, but release.yaml pins box {BOX_E3FE59B}; the "
                                    "box would not run the pinned code")

    def test_an_engines_image_that_cannot_say_its_commit_fails_rule_2(self):
        r = run(release(), mounts("builtin", "assistant"),
                {**PRODUCED[BOX_8E07132], "commit": None})
        self.assertEqual(r.code, 1, r.out)
        self.assertIn("installs oaf-box at an unknown commit", r.rule(2))


class Rule3PlantedControl(unittest.TestCase):
    def test_a_fingerprint_that_is_not_the_signing_root_fails_rule_3_only(self):
        r = run(release(fingerprint=OTHER_ROOT), mounts("builtin", "assistant"),
                PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 1, r.out)
        self.assertEqual(r.rule(3), f"FAIL rule 3: release.yaml pins root {OTHER_ROOT}, but "
                                    f"oaf/assistant is signed by {FIXTURE_ROOT}; oaf/builtin is "
                                    f"signed by {FIXTURE_ROOT}")
        self.assertTrue(r.rule(1).startswith("PASS rule 1"), r.out)
        self.assertTrue(r.rule(2).startswith("PASS rule 2"), r.out)


class FingerprintUnset(unittest.TestCase):
    def test_todays_main_unset_and_empty_passes_saying_what_it_did_not_compare(self):
        r = run(release(fingerprint=cpp.UNSET_ROOT), {})
        self.assertEqual(r.code, 0, r.out)
        self.assertEqual(r.rule(1), "PASS rule 1: not applicable, platform_root_fingerprint is "
                                    "unset (all zeros), so the installer installs nothing by design")
        self.assertEqual(r.rule(2), "PASS rule 2: compared nothing, the pinned oaf-api image "
                                    "carries no platform package")
        self.assertEqual(r.rule(3), "PASS rule 3: not applicable, platform_root_fingerprint is "
                                    "unset")

    def test_unset_does_not_switch_off_rule_2_for_packages_the_image_carries(self):
        r = run(release(fingerprint=cpp.UNSET_ROOT, box=BOX_E3FE59B, engine=ENGINE_E3FE59B),
                mounts("builtin", "assistant"), PRODUCED[BOX_E3FE59B])
        self.assertEqual(r.code, 1, r.out)
        self.assertTrue(r.rule(2).startswith("FAIL rule 2: oaf/assistant 0.1.0"), r.out)
        self.assertEqual(r.rule(3), "PASS rule 3: not applicable, platform_root_fingerprint is "
                                    f"unset (the image's packages are signed by {FIXTURE_ROOT})")


class ItCannotLook(unittest.TestCase):
    def test_no_docker_is_not_run_and_fails(self):
        r = run(release(), None, docker=False)
        self.assertEqual(r.code, 2, r.out)
        self.assertEqual(r.out.strip(), "NOT RUN docker not found")

    def test_a_manifest_without_the_box_pin_is_not_run(self):
        text = release().split("  box:\n")[0]
        r = run(text, {})
        self.assertEqual(r.code, 2, r.out)
        self.assertEqual(r.out.strip(), "NOT RUN release.yaml names no box commit")
        self.assertEqual(r.calls, [])

    def test_a_manifest_without_a_fingerprint_is_not_run(self):
        text = "\n".join(ln for ln in release().splitlines()
                         if not ln.startswith("platform_root")) + "\n"
        r = run(text, {})
        self.assertEqual(r.code, 2, r.out)
        self.assertIn("NOT RUN release.yaml names no platform_root_fingerprint", r.out)

    def test_a_producer_that_prints_no_identities_is_not_run(self):
        r = run(release(), mounts("builtin", "assistant"), {"commit": BOX_8E07132})
        self.assertEqual(r.code, 2, r.out)
        self.assertIn("NOT RUN the engines image's producer printed no identities", r.out)


class TheInstallersVerifier(unittest.TestCase):
    """The api image's own verifier answers per mount; these pin what the check does with each
    answer. The live controls of scripts/check_platform_packages.sh produce the real answers
    (a byte-flipped signature, an archive over the extractor's entry limit)."""

    def test_a_signature_the_verifier_refuses_fails_rule_3_only(self):
        found = mounts("builtin", "assistant")
        verdict = accepted(found)
        assistant = next(m for m in found if f"sha256:{m}" == ASSISTANT_8E07132)
        verdict[assistant] = {"ok": False, "stage": "verify", "code": "package.signature_invalid",
                              "root": FIXTURE_ROOT}
        r = run(release(), found, PRODUCED[BOX_8E07132], verified=verdict)
        self.assertEqual(r.code, 1, r.out)
        self.assertEqual(r.rule(3), f"FAIL rule 3: release.yaml pins root {FIXTURE_ROOT}, but "
                                    "oaf/assistant names the pinned root but does not verify "
                                    "against it with the installer's verifier "
                                    "(package.signature_invalid)")
        self.assertTrue(r.rule(1).startswith("PASS rule 1"), r.out)
        self.assertTrue(r.rule(2).startswith("PASS rule 2"), r.out)
        self.assertNotIn("FAIL image package", r.out)

    def test_an_archive_the_extractor_refuses_is_a_failure_of_its_mount(self):
        found = mounts("builtin", "assistant")
        verdict = accepted(found)
        builtin = next(m for m in found if f"sha256:{m}" == BUILTIN_ID)
        verdict[builtin] = {"ok": False, "stage": "extract", "code": "package.too_large"}
        r = run(release(), found, PRODUCED[BOX_8E07132], verified=verdict)
        self.assertEqual(r.code, 1, r.out)
        self.assertIn(f"FAIL image package {builtin[:12]}: the installer's extractor refuses it "
                      "(package.too_large), under the kernel's DEFAULT_LIMITS", r.out)
        # Its identity is not counted for rule 2: only the assistant is compared.
        self.assertNotIn("oaf/builtin 0.1.0 sha256", r.rule(2))
        self.assertIn(f"oaf/assistant 0.1.0 {ASSISTANT_8E07132}", r.rule(2))

    def test_unset_fingerprint_and_a_broken_signature_is_a_failure_of_its_mount(self):
        found = mounts("builtin", "assistant")
        verdict = accepted(found)
        builtin = next(m for m in found if f"sha256:{m}" == BUILTIN_ID)
        verdict[builtin] = {"ok": False, "stage": "verify", "code": "package.signature_invalid"}
        r = run(release(fingerprint=cpp.UNSET_ROOT), found, PRODUCED[BOX_8E07132],
                verified=verdict)
        self.assertEqual(r.code, 1, r.out)
        self.assertIn(f"FAIL image package {builtin[:12]}: its signature does not verify against "
                      "the root its certificate names (package.signature_invalid)", r.out)

    def test_a_mount_the_verifier_did_not_answer_for_fails(self):
        found = mounts("builtin", "assistant")
        verdict = accepted(found)
        builtin = next(m for m in found if f"sha256:{m}" == BUILTIN_ID)
        del verdict[builtin]
        r = run(release(), found, PRODUCED[BOX_8E07132], verified=verdict)
        self.assertEqual(r.code, 1, r.out)
        self.assertIn(f"FAIL image package {builtin[:12]}: the api image's verifier gave no "
                      "answer for it", r.out)

    def test_a_verifier_that_prints_nothing_is_not_run(self):
        r = run(release(), mounts("builtin", "assistant"), PRODUCED[BOX_8E07132], verified=[])
        self.assertEqual(r.code, 2, r.out)
        self.assertIn("NOT RUN the api image's verifier printed no verdict", r.out)


class TheImagesPackagesThemselves(unittest.TestCase):
    def test_a_signature_naming_another_identity_is_a_failure_of_its_own(self):
        found = mounts("builtin", "assistant")
        builtin_mount = next(m for m in found if f"sha256:{m}" == BUILTIN_ID)
        assistant_mount = next(m for m in found if m != builtin_mount)
        # The assistant's signature moved into the builtin mount: a signature over another
        # package's identity, which the verifier refuses at install.
        sig = next(n for n in found[assistant_mount] if n.endswith(".sig"))
        found[builtin_mount] = {
            **{n: b for n, b in found[builtin_mount].items() if not n.endswith(".sig")},
            "oaf-0.1.0-x86_64.sig": found[assistant_mount][sig],
        }
        r = run(release(), found, PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 1, r.out)
        self.assertIn(f"FAIL image package {builtin_mount[:12]}: oaf-0.1.0-x86_64.sig signs "
                      f"oaf/assistant 0.1.0 {ASSISTANT_8E07132}", r.out)

    def test_the_root_is_read_from_the_certified_key_not_from_the_envelopes_label(self):
        # A certificate keyed with the pinned root's name over another root's key: the key id is a
        # label anybody can write; the certified public key is what the verifier chains to. Rule 3
        # must name the key's root, and the mismatch is a fault of the mount.
        found = mounts("builtin", "assistant")
        for files in found.values():
            name = next(n for n in files if n.endswith(".cert"))
            env = json.loads(files[name])
            env["signatures"][0]["keyid"] = OTHER_ROOT
            files[name] = json.dumps(env).encode()
        r = run(release(fingerprint=OTHER_ROOT), found, PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 1, r.out)
        self.assertIn(f"names root {FIXTURE_ROOT} but is keyed {OTHER_ROOT}", r.out)
        self.assertEqual(r.rule(3), f"FAIL rule 3: release.yaml pins root {OTHER_ROOT}, but "
                                    f"oaf/assistant is signed by {FIXTURE_ROOT}; oaf/builtin is "
                                    f"signed by {FIXTURE_ROOT}")

    def test_two_mounts_with_one_directory_name_at_two_depths_are_both_read(self):
        # The installer reads every package.oafx (rglob); a second copy of oaf/builtin one level
        # deeper, under the same identity directory name, must not be merged into the first.
        found = mounts("builtin", "assistant")
        builtin_mount = next(m for m in found if f"sha256:{m}" == BUILTIN_ID)
        found[f"old/{builtin_mount}"] = dict(found[builtin_mount])
        r = run(release(), found, PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 1, r.out)
        self.assertIn("FAIL image package oaf/builtin: the image carries it more than once", r.out)

    def test_a_hard_link_in_the_packages_directory_is_not_run(self):
        found = mounts("builtin", "assistant")
        raw = io.BytesIO(image_tar(found))
        out = io.BytesIO()
        with tarfile.open(fileobj=raw) as src, tarfile.open(fileobj=out, mode="w") as dst:
            for m in src:
                dst.addfile(m, src.extractfile(m) if m.isreg() else None)
            link = tarfile.TarInfo("platform-packages/extra/package.oafx")
            link.type, link.linkname = tarfile.LNKTYPE, f"platform-packages/{next(iter(found))}/package.oafx"
            dst.addfile(link)
        r = run_raw(release(), out.getvalue(), PRODUCED[BOX_8E07132])
        self.assertEqual(r.code, 2, r.out)
        self.assertIn("NOT RUN the image's packages directory holds a link or special file", r.out)


if __name__ == "__main__":
    unittest.main()
