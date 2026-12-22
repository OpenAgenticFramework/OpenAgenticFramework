# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/propose_release.py (ADR 0021 point 4). Run from the repository root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

No registry and no Docker here: the resolver is driven through a fake with the same three methods
the real one has, so these tests say what the script writes, not whether ghcr answers.
"""

import contextlib
import datetime
import http.client
import importlib.util
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("propose_release", SCRIPTS / "propose_release.py")
pr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr)
from gen_compose import parse_manifest, read_descriptor, render  # noqa: E402

OLD = "sha256:" + "a" * 64
NEW_API = "sha256:" + "1" * 64
NEW_UI = "sha256:" + "2" * 64
OLD_COMMIT = "c" * 40
NEW_COMMIT = "d" * 40
NEW_KERNEL = "0.3.1+" + "f" * 40  # what an image installed from a kernel `rev` reads as

MANIFEST = f"""# header comment
release: unreleased
pieces:
  postgres:
    version: 16
    image: postgres:16@{OLD}
    kernel: none
  api:
    version: 0.2.0
    commit: {OLD_COMMIT}
    image: ghcr.io/openagenticframework/oaf-api:v0.2.0@{OLD}
    kernel: 0.2.0
    # a comment inside the piece
    entry_points: internal
  ui:
    version: 0.0.1
    image: ghcr.io/openagenticframework/oaf-ui@{OLD}  # trailing comment
    kernel: none
"""


class FakeRegistry:
    """The resolver's view of ghcr and the pulled image, held in memory."""

    def __init__(self, tags, digests, labels=None, kernels=None, installed=None):
        self._tags = tags            # repo -> [tag]
        self._digests = digests      # (repo, tag) -> digest
        self._labels = labels or {}  # (repo, digest) -> {label: value}
        self._kernels = kernels or {}
        self._installed = installed or {}  # (repo, digest, distribution) -> (version, commit)
        self.inspected = []

    def tags(self, repo):
        return list(self._tags[repo])

    def digest(self, repo, tag):
        return self._digests[(repo, tag)]

    def inspect(self, repo, digest):
        self.inspected.append((repo, digest))
        return self._labels.get((repo, digest), {}), self._kernels.get((repo, digest))

    def installed(self, repo, digest, distribution):
        return self._installed.get((repo, digest, distribution))


def registry(**overrides):
    args = dict(
        tags={
            "oaf-api": ["v0.1.0", "v0.2.0", "v0.3.0", "main", "pr-41", "v0.10.0-rc1"],
            "oaf-ui": ["v0.0.1", "v0.0.2"],
        },
        digests={
            ("oaf-api", "v0.3.0"): NEW_API,
            ("oaf-api", "v0.2.0"): OLD,
            ("oaf-ui", "v0.0.2"): NEW_UI,
            ("oaf-ui", "v0.0.1"): OLD,
        },
        labels={("oaf-api", NEW_API): {"org.opencontainers.image.revision": NEW_COMMIT}},
        kernels={("oaf-api", NEW_API): NEW_KERNEL},
    )
    args.update(overrides)
    return FakeRegistry(**args)


def changed_lines(old: str, new: str) -> list[tuple[str, str]]:
    return [(a, b) for a, b in zip(old.splitlines(), new.splitlines()) if a != b]


class Bump(unittest.TestCase):
    def test_bump_uses_digests_never_tags(self):
        pins = pr.resolve(parse_manifest(MANIFEST), registry(), named={})
        new = pr.bump(MANIFEST, pins)
        images = parse_manifest(new)["pieces"]
        self.assertEqual(images["api"]["image"], f"ghcr.io/openagenticframework/oaf-api@{NEW_API}")
        self.assertEqual(images["ui"]["image"], f"ghcr.io/openagenticframework/oaf-ui@{NEW_UI}")
        # The tag the old api line carried for readers is gone too: a written pin is a digest only.
        for name in ("api", "ui"):
            ref = images[name]["image"]
            self.assertRegex(ref, r"^ghcr\.io/openagenticframework/[a-z0-9-]+@sha256:[0-9a-f]{64}$")
            self.assertNotIn(":v", ref)

        # A pin that names a tag, or a digest in any other spelling, is refused, never written.
        for bad in ("v0.3.0", "oaf-api:v0.3.0", "sha256:" + "1" * 63, "sha512:" + "1" * 128,
                    "SHA256:" + "1" * 64, NEW_API + "\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(pr.ProposeError):
                    pr.bump(MANIFEST, {"api": pr.Pin("0.3.0", bad, NEW_COMMIT, NEW_KERNEL)})

    def test_bump_changes_only_versions_and_digests(self):
        pins = pr.resolve(parse_manifest(MANIFEST), registry(), named={})
        new = pr.bump(MANIFEST, pins)
        self.assertEqual(len(new.splitlines()), len(MANIFEST.splitlines()))
        self.assertEqual(
            changed_lines(MANIFEST, new),
            [
                # api pins a commit, so its version carries the start of it; ui pins none.
                ("    version: 0.2.0", f"    version: 0.3.0+{NEW_COMMIT[:7]}"),
                (f"    commit: {OLD_COMMIT}", f"    commit: {NEW_COMMIT}"),
                (f"    image: ghcr.io/openagenticframework/oaf-api:v0.2.0@{OLD}",
                 f"    image: ghcr.io/openagenticframework/oaf-api@{NEW_API}"),
                ("    kernel: 0.2.0", f"    kernel: {NEW_KERNEL}"),
                ("    version: 0.0.1", "    version: 0.0.2"),
                (f"    image: ghcr.io/openagenticframework/oaf-ui@{OLD}  # trailing comment",
                 f"    image: ghcr.io/openagenticframework/oaf-ui@{NEW_UI}  # trailing comment"),
            ],
        )
        pr.check_only_pins_changed(MANIFEST, new)  # the same guard the workflow runs

    def test_a_line_it_cannot_read_fails_instead_of_half_bumping(self):
        # A trailing space after the digest: the parser accepts it, the rewrite would skip it.
        text = MANIFEST.replace(f"oaf-api:v0.2.0@{OLD}\n", f"oaf-api:v0.2.0@{OLD} \n")
        pins = pr.resolve(parse_manifest(text), registry(), named={})
        with self.assertRaisesRegex(pr.ProposeError, "api: image was not rewritten"):
            pr.bump(text, pins)

    def test_third_party_piece_is_left_alone(self):
        pins = pr.resolve(parse_manifest(MANIFEST), registry(), named={})
        self.assertNotIn("postgres", pins)
        with self.assertRaisesRegex(pr.ProposeError, "postgres"):
            pr.resolve(parse_manifest(MANIFEST), registry(), named={"postgres": "17"})

    def test_kernel_none_is_kept_and_its_image_not_run(self):
        reg = registry()
        pins = pr.resolve(parse_manifest(MANIFEST), reg, named={})
        self.assertEqual(pins["ui"].kernel, None)
        self.assertNotIn(("oaf-ui", NEW_UI), reg.inspected)
        self.assertEqual(parse_manifest(pr.bump(MANIFEST, pins))["pieces"]["ui"]["kernel"], "none")

    def test_already_latest_changes_nothing(self):
        reg = registry(tags={"oaf-api": ["v0.2.0"], "oaf-ui": ["v0.0.1"]})
        pins = pr.resolve(parse_manifest(MANIFEST), reg, named={})
        self.assertEqual(pr.bump(MANIFEST, pins), MANIFEST)
        self.assertEqual(reg.inspected, [], "an unchanged pin needs no image pulled")

    def test_same_version_with_a_moved_digest_is_refused(self):
        # A tag that now names different bytes is a re-pushed release; the proposal stops on it
        # rather than silently pinning whatever the tag points at today.
        reg = registry(tags={"oaf-api": ["v0.2.0"], "oaf-ui": ["v0.0.1"]},
                       digests={("oaf-api", "v0.2.0"): NEW_API, ("oaf-ui", "v0.0.1"): OLD})
        with self.assertRaisesRegex(pr.ProposeError, "oaf-api.*0.2.0.*moved"):
            pr.resolve(parse_manifest(MANIFEST), reg, named={})

    def test_missing_revision_label_or_kernel_fails_closed(self):
        with self.assertRaisesRegex(pr.ProposeError, "revision"):
            pr.resolve(parse_manifest(MANIFEST), registry(labels={}), named={})
        with self.assertRaisesRegex(pr.ProposeError, "kernel"):
            pr.resolve(parse_manifest(MANIFEST), registry(kernels={}), named={})
        for bad in ("0.3", "0.3.1+" + "e" * 39, "0.3.1+" + "E" * 40):
            with self.subTest(bad=bad), self.assertRaisesRegex(pr.ProposeError, "kernel"):
                pr.resolve(parse_manifest(MANIFEST),
                           registry(kernels={("oaf-api", NEW_API): bad}), named={})

    def test_named_versions(self):
        pins = pr.resolve(parse_manifest(MANIFEST), registry(), named={"ui": "0.0.2"})
        self.assertEqual(set(pins), {"ui"}, "naming versions bumps only the named pieces")
        self.assertEqual(pins["ui"].version, "0.0.2")
        with self.assertRaisesRegex(pr.ProposeError, "0.9.9"):
            pr.resolve(parse_manifest(MANIFEST), registry(), named={"api": "0.9.9"})
        with self.assertRaisesRegex(pr.ProposeError, "runner"):
            pr.resolve(parse_manifest(MANIFEST), registry(), named={"runner": "0.0.1"})

    def test_a_downgrade_is_refused_unless_allowed(self):
        # The latest tag is lower than the pin (a newer release was deleted, or named by mistake).
        reg = lambda: registry(tags={"oaf-api": ["v0.1.0"], "oaf-ui": ["v0.0.1"]},  # noqa: E731
                               digests={("oaf-api", "v0.1.0"): NEW_API, ("oaf-ui", "v0.0.1"): OLD})
        with self.assertRaisesRegex(pr.ProposeError, "oaf-api: 0.1.0 is lower.*--allow-downgrade"):
            pr.resolve(parse_manifest(MANIFEST), reg(), named={})
        with self.assertRaisesRegex(pr.ProposeError, "lower"):
            pr.resolve(parse_manifest(MANIFEST), registry(), named={"api": "0.1.0"})
        pins = pr.resolve(parse_manifest(MANIFEST), reg(), named={}, allow_downgrade=True)
        self.assertEqual(pins["api"].version, f"0.1.0+{NEW_COMMIT[:7]}")
        # Upward by any component is not a downgrade: 0.10.0 is above 0.9.0, not below it.
        text = MANIFEST.replace("version: 0.2.0", "version: 0.9.0")
        up = registry(tags={"oaf-api": ["v0.10.0"], "oaf-ui": ["v0.0.1"]},
                      digests={("oaf-api", "v0.10.0"): NEW_API, ("oaf-ui", "v0.0.1"): OLD})
        self.assertEqual(pr.resolve(parse_manifest(text), up, named={})["api"].version, f"0.10.0+{NEW_COMMIT[:7]}")

    def test_no_release_tag_fails_closed(self):
        reg = registry(tags={"oaf-api": ["main", "pr-3"], "oaf-ui": ["v0.0.1"]})
        with self.assertRaisesRegex(pr.ProposeError, "oaf-api"):
            pr.resolve(parse_manifest(MANIFEST), reg, named={})

    def test_parse_named(self):
        self.assertEqual(pr.parse_named(["api=0.3.0", "ui=v0.0.2"]), {"api": "0.3.0", "ui": "0.0.2"})
        for bad in (["api"], ["api=0.3"], ["api=0.3.0;rm"], ["API=0.3.0"], ["api=0.3.0", "api=0.3.1"]):
            with self.subTest(bad=bad), self.assertRaises(pr.ProposeError):
                pr.parse_named(bad)

    def test_the_real_manifest_bumps_and_still_generates(self):
        text = (ROOT / "release.yaml").read_text()
        manifest = parse_manifest(text)
        pins = {
            name: pr.Pin(f"9.9.9+{NEW_COMMIT[:7]}" if "commit" in fields else "9.9.9",
                         "sha256:" + "e" * 64,
                         NEW_COMMIT if "commit" in fields else None,
                         None if fields["kernel"] == "none" else fields["kernel"])
            for name, fields in manifest["pieces"].items()
            # Both conditions, and the second is not redundant: since #191 `postgres` is an
            # organization image that this script must never move, so selecting on the registry
            # alone builds a pin `bump` is right to refuse.
            if pr.org_repo(fields.get("image", "")) and name not in pr.NEVER_MOVED
        }
        self.assertNotIn("postgres", pins)
        # The library piece moves too: by commit, with no image.
        pins["box"] = pr.Pin(f"9.9.9+{NEW_COMMIT[:7]}", None, NEW_COMMIT, NEW_KERNEL)
        new = pr.bump(text, pins)
        pr.check_only_pins_changed(text, new)
        # The generator still accepts what was written -- given the descriptor that goes with the
        # engine pin. `engines.json` names the engine's digest too and the generator refuses the two
        # when they differ, so a bump of `engines-minimal` is only half a release until its
        # descriptor moves with it; this proposer does not move it yet, which is a follow-up.
        bumped = parse_manifest(new)
        descriptor = (ROOT / "engines.json").read_text()
        for piece in ("engines-minimal", "engines-opencode"):  # every engine pin moved
            descriptor = descriptor.replace(
                parse_manifest(text)["pieces"][piece]["image"].rsplit("@", 1)[1], "sha256:" + "e" * 64)
        bumped["engines"] = read_descriptor(bumped, descriptor)
        render(bumped)
        self.assertEqual(text.count("\n"), new.count("\n"))


class NeverMoved(unittest.TestCase):
    """The pieces this script must not move, now that one of them is an organization image.

    Eligibility used to be `org_repo(image)` alone. That was the same question as "is this ours to
    bump" only while every piece that must not move lived outside the organization registry --
    which the MANIFEST above still encodes, with postgres on Docker Hub. #191 moved postgres to
    ghcr.io/openagenticframework/oaf-postgres, so on the real release.yaml that test became
    "is it on ghcr", and the DATABASE pin became movable by a no-argument run.

    It was a no-op in practice only because the published package carries no `vX.Y.Z` tag for the
    resolver to find. That is luck: it would have ended the first time anybody tagged that
    repository, and the symptom would have been the database moving underneath a release nobody
    meant to change. So the fixture here deliberately gives postgres a release tag in the registry
    -- a test built from the old assumption cannot disprove it.
    """

    ORG_PG = MANIFEST.replace(
        f"    image: postgres:16@{OLD}",
        f"    image: ghcr.io/openagenticframework/oaf-postgres@{OLD}")

    def registry_with_a_tagged_postgres(self):
        reg = registry()
        reg._tags["oaf-postgres"] = ["v1.0.0", "v2.0.0"]
        reg._digests[("oaf-postgres", "v2.0.0")] = NEW_UI
        return reg

    def test_the_fixture_really_does_offer_a_newer_postgres(self):
        """The positive control. Without it, every assertion below passes on a registry that simply
        had nothing to offer, and the suite would report the guard working while it was absent."""
        reg = self.registry_with_a_tagged_postgres()
        self.assertIn("v2.0.0", reg.tags("oaf-postgres"))
        self.assertEqual(pr.org_repo(parse_manifest(self.ORG_PG)["pieces"]["postgres"]["image"]),
                         "oaf-postgres")

    def test_a_no_argument_run_does_not_move_it(self):
        reg = self.registry_with_a_tagged_postgres()
        pins = pr.resolve(parse_manifest(self.ORG_PG), reg, named={})
        self.assertNotIn("postgres", pins)
        self.assertIn("api", pins)          # the sweep still did its job
        # Never even asked the registry about it.
        self.assertNotIn("oaf-postgres", [repo for repo, _ in reg.inspected])

    def test_naming_it_is_refused(self):
        for want in ("2.0.0", "v2.0.0"):
            with self.subTest(want=want), self.assertRaisesRegex(pr.ProposeError, "never moved"):
                pr.resolve(parse_manifest(self.ORG_PG), self.registry_with_a_tagged_postgres(),
                           named={"postgres": want})

    def test_naming_it_is_refused_even_with_allow_downgrade(self):
        with self.assertRaisesRegex(pr.ProposeError, "never moved"):
            pr.resolve(parse_manifest(self.ORG_PG), self.registry_with_a_tagged_postgres(),
                       named={"postgres": "1.0.0"}, allow_downgrade=True)

    def test_a_pin_for_it_is_refused_at_the_point_it_would_be_written(self):
        """`bump` refuses it before writing anything, and this asserts THAT gate rather than any
        refusal.

        `bump` ends by calling `check_only_pins_changed` on its own output, which carries the same
        rule, so a plain "does it raise" assertion passes with `bump`'s own guard deleted -- which
        is what a mutation sweep showed. The two messages differ: the early gate says
        `piece <name>:` and the late one says `line <n>: piece <name>`. Matching the early form is
        what keeps the early guard from rotting behind the late one, and the early one is worth
        having because it fails before a single line is rewritten.
        """
        with self.assertRaisesRegex(pr.ProposeError, r"^piece postgres: never moved"):
            pr.bump(self.ORG_PG, {"postgres": pr.Pin("2.0.0", NEW_UI, None, None)})

    def test_the_late_gate_also_holds_on_its_own(self):
        """The other half: `check_only_pins_changed` refuses it independently, so neither guard is
        the only thing standing between a proposal and a moved database pin."""
        moved = self.ORG_PG.replace(f"oaf-postgres@{OLD}", f"oaf-postgres@{NEW_UI}")
        with self.assertRaisesRegex(pr.ProposeError, r"^line \d+: piece postgres is never moved"):
            pr.check_only_pins_changed(self.ORG_PG, moved)

    def test_check_rejects_a_proposal_that_moved_it(self):
        moved = self.ORG_PG.replace(f"oaf-postgres@{OLD}", f"oaf-postgres@{NEW_UI}")
        self.assertNotEqual(moved, self.ORG_PG)
        with self.assertRaisesRegex(pr.ProposeError, "never moved"):
            pr.check_only_pins_changed(self.ORG_PG, moved)

    def test_every_never_moved_piece_is_refused_by_name(self):
        """By name, so adding a piece to the set is enough and no caller has to remember a second
        rule. caddy and runner-check are not in this fixture, so they are checked through the set
        itself rather than through a manifest."""
        self.assertEqual(pr.NEVER_MOVED, frozenset({"postgres", "runner-check", "caddy"}))
        for name in pr.NEVER_MOVED:
            manifest = MANIFEST.replace("  postgres:", f"  {name}:", 1).replace(
                f"    image: postgres:16@{OLD}",
                f"    image: ghcr.io/openagenticframework/oaf-{name}@{OLD}")
            with self.subTest(piece=name), self.assertRaisesRegex(pr.ProposeError, "never moved"):
                pr.resolve(parse_manifest(manifest), registry(), named={name: "2.0.0"})

    def test_the_real_release_pins_postgres_in_the_organization_registry(self):
        """Ties this class to the thing it is about: if postgres ever goes back to a third-party
        image, these tests still pass and stop meaning anything, so say out loud that they are
        guarding an organization image."""
        image = parse_manifest((ROOT / "release.yaml").read_text())["pieces"]["postgres"]["image"]
        self.assertEqual(pr.org_repo(image), "oaf-postgres", image)
        self.assertIn("postgres", pr.NEVER_MOVED)


class OnlyPinsChanged(unittest.TestCase):
    def test_refuses_any_other_change(self):
        cases = {
            "comment": MANIFEST.replace("# a comment inside", "# another comment inside"),
            # The release line may change only to a release number (ReleaseLine below).
            "release": MANIFEST.replace("release: unreleased", "release: next"),
            "entry_points": MANIFEST.replace("entry_points: internal", "entry_points: none"),
            "third-party": MANIFEST.replace("postgres:16@", "postgres:17@"),
            "added line": MANIFEST + "# new\n",
            "removed line": MANIFEST.replace("    # a comment inside the piece\n", ""),
            "trailing comment": MANIFEST.replace("# trailing comment", "# changed"),
        }
        for name, new in cases.items():
            with self.subTest(name=name), self.assertRaises(pr.ProposeError):
                pr.check_only_pins_changed(MANIFEST, new)

    def test_refuses_another_repository_or_a_value_resolve_would_not_write(self):
        api = f"ghcr.io/openagenticframework/oaf-api:v0.2.0@{OLD}"
        cases = {
            "other org repo": (api, f"ghcr.io/openagenticframework/oaf-ui@{NEW_API}"),
            "version shape": ("version: 0.2.0", "version: 9.9.9-evil"),
            "version two parts": ("version: 0.2.0", "version: 0.3"),
            "commit shape": (f"commit: {OLD_COMMIT}", "commit: " + "D" * 40),
            "commit short": (f"commit: {OLD_COMMIT}", "commit: " + "d" * 39),
            "kernel shape": ("kernel: 0.2.0", "kernel: latest"),
            "kernel rev short": ("kernel: 0.2.0", "kernel: 0.3.1+" + "d" * 39),
            "kernel rev alone": ("kernel: 0.2.0", "kernel: " + "d" * 40),
        }
        news = {name: MANIFEST.replace(a, b) for name, (a, b) in cases.items()}
        # ui's `kernel: none` (its last line) becomes a version: resolve never does that.
        news["kernel none to a version"] = MANIFEST[: MANIFEST.rindex("kernel: none")] + f"kernel: {NEW_KERNEL}\n"
        # A bare version is a shape the parser accepts but a proposal never writes (no provenance).
        news["kernel bare version"] = MANIFEST.replace("kernel: 0.2.0", "kernel: 0.3.1")
        for name, new in news.items():
            self.assertNotEqual(new, MANIFEST, name)
            with self.subTest(name=name), self.assertRaises(pr.ProposeError):
                pr.check_only_pins_changed(MANIFEST, new)
        # The negative control: the same lines with values of the right shape pass.
        good = (MANIFEST.replace(api, f"ghcr.io/openagenticframework/oaf-api@{NEW_API}")
                .replace("version: 0.2.0", f"version: 0.3.0+{NEW_COMMIT[:7]}")
                .replace(f"commit: {OLD_COMMIT}", f"commit: {NEW_COMMIT}")
                .replace("kernel: 0.2.0", f"kernel: {NEW_KERNEL}"))
        pr.check_only_pins_changed(MANIFEST, good)

    def test_an_image_kernel_with_no_git_commit_fails_the_proposal(self):
        # No direct_url.json, or a local or archive install: kernel_from_tar reads a bare version,
        # and writing it would claim a build at the tag with no provenance. Refused, by piece.
        with self.assertRaisesRegex(pr.ProposeError, r"piece api \(oaf-api 0\.3\.0\).*records no git commit"):
            pr.resolve(parse_manifest(MANIFEST), registry(kernels={("oaf-api", NEW_API): "0.3.1"}), named={})

    def test_an_image_kernel_in_the_rev_form_is_written(self):
        rev = "0.3.1+" + "e" * 40
        pins = pr.resolve(parse_manifest(MANIFEST), registry(kernels={("oaf-api", NEW_API): rev}), named={})
        self.assertEqual(pins["api"].kernel, rev)
        new = pr.bump(MANIFEST, pins)
        self.assertEqual(parse_manifest(new)["pieces"]["api"]["kernel"], rev)
        pr.check_only_pins_changed(MANIFEST, new)


class Numbers(unittest.TestCase):
    def test_latest_version_is_the_highest_release_tag(self):
        self.assertEqual(pr.latest_version(["v0.9.0", "v0.10.0", "0.2.0", "main", "v1.0.0-rc1"]),
                         "0.10.0")
        self.assertIsNone(pr.latest_version(["main", "pr-4", "sha-abc"]))

    def test_next_release_is_calendar_month_then_counter(self):
        nov = datetime.date(2026, 11, 4)
        self.assertEqual(pr.next_release(nov, []), "2026.11.1")
        tags = ["v2026.10.7", "v2026.11.1", "v2026.11.2", "v0.1.0", "2026.11.9-rc"]
        self.assertEqual(pr.next_release(nov, tags), "2026.11.3")
        self.assertEqual(pr.next_release(datetime.date(2027, 1, 2), tags), "2027.1.1")
        self.assertRegex(pr.next_release(nov, tags), r"^\d{4}\.([1-9]|1[0-2])\.[1-9]\d*$")


def run_values(text: str) -> list[str]:
    """Every `run:` value in a workflow: a block scalar's indented lines, or a single line's rest."""
    lines = text.split("\n")
    values = []
    for i, line in enumerate(lines):
        m = re.fullmatch(r"(\s*)(?:- )?run:\s*(.*?)\s*", line)
        if not m:
            continue
        indent, rest = len(m.group(1)), m.group(2)
        if re.fullmatch(r"[|>][-+0-9]*", rest):
            body = []
            for nxt in lines[i + 1:]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                    break
                body.append(nxt)
            values.append("\n".join(body))
        else:
            values.append(rest)
    return values


# A value the dispatcher or an earlier step controls, expanded into shell text, is code.
UNSAFE_IN_RUN = re.compile(r"\$\{\{\s*(inputs|steps|github\.event)\.")


class ReleaseLine(unittest.TestCase):
    """The manifest's top-level ``release:`` names the release it is (Platform health shows it)."""

    def test_set_release_changes_only_that_line_and_check_accepts_it(self):
        new = pr.set_release(MANIFEST, "2026.12.9")
        self.assertIn("\nrelease: 2026.12.9\n", new)
        changed = [(a, b) for a, b in zip(MANIFEST.split("\n"), new.split("\n")) if a != b]
        self.assertEqual(changed, [("release: unreleased", "release: 2026.12.9")])
        pr.check_only_pins_changed(MANIFEST, new)

    def test_set_release_refuses_a_value_that_is_not_a_release_number(self):
        for bad in ("next", "2026.13.1", "2026.12.0", "v2026.12.9"):
            with self.subTest(bad=bad), self.assertRaises(pr.ProposeError):
                pr.set_release(MANIFEST, bad)

    def test_a_release_behind_the_reachable_tag_fails_and_naming_it_or_later_passes(self):
        # The case that was live: 2026.12.3 at tag v2026.12.7.
        self.assertIn("behind v2026.12.7", pr.release_behind("2026.12.3", "v2026.12.7"))
        self.assertIsNotNone(pr.release_behind("2026.11.9", "v2026.12.1"))
        self.assertIsNone(pr.release_behind("2026.12.7", "v2026.12.7"))
        self.assertIsNone(pr.release_behind("2026.12.8", "v2026.12.7"))  # an open proposal
        self.assertIsNotNone(pr.release_behind("unreleased", "v2026.12.7"))

    def test_the_committed_manifest_is_not_behind_its_newest_tag(self):
        tags = subprocess.run(["git", "tag", "--merged", "HEAD", "-l", "v*"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.split()
        tag = pr.highest_platform_tag(tags)
        if tag is None:
            self.fail("no vYYYY.M.N tag reachable: fetch the tags (CI checks out with fetch-depth: 0)")
        release = pr.parse_manifest((ROOT / "release.yaml").read_text())["release"]
        self.assertIsNone(pr.release_behind(release, tag))

    def test_the_highest_tag_is_by_number_not_by_text_or_history(self):
        tags = ["v2026.9.1", "v2026.12.3", "v2026.12.10", "v0.3.0", "v2026.12.9"]
        self.assertEqual(pr.highest_platform_tag(tags), "v2026.12.10")
        self.assertIsNone(pr.highest_platform_tag(["v0.3.0", "latest"]))

    def test_the_proposal_sets_the_release_only_when_a_piece_moved(self):
        text = (ROOT / ".github/workflows/propose-release.yml").read_text()
        self.assertIn('--set-release "$number" release.yaml', text)
        self.assertIn('cmp -s release.yaml "$RUNNER_TEMP/release.before.yaml"', text)
        self.assertEqual(text.count("--next-release"), 1)
        # The pull request step stops rather than naming a branch "propose-release/-<run>".
        self.assertIn('number="${RELEASE_NUMBER:?', text)


class Workflow(unittest.TestCase):
    TEXT = (ROOT / ".github/workflows/propose-release.yml").read_text()

    def test_dispatch_only_environment_line_and_main_only_if(self):
        # What this proves is in the file: the trigger, the environment line and the `if:`. The
        # environment's own branch rule and reviewers are repository settings no test here reads.
        on = re.search(r"^on:\n((?:  .*\n)+)", self.TEXT, re.M).group(1)
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_dispatch"])
        job = re.search(r"(?m)^  propose:\n((?:    .*\n|\n)+)", self.TEXT).group(1)
        self.assertRegex(job, r"(?m)^    environment: release-proposal$")
        self.assertRegex(job, r"(?m)^    if: github\.ref == 'refs/heads/main'$")

    def test_every_action_is_pinned_by_full_sha(self):
        uses = re.findall(r"(?m)^\s*(?:- )?uses: (\S+)(.*)$", self.TEXT)
        self.assertTrue(uses)
        for ref, comment in uses:
            with self.subTest(ref=ref):
                self.assertRegex(ref, r"@[0-9a-f]{40}$")
                self.assertRegex(comment, r"\s+# v\d+")

    def test_no_run_text_expands_a_controlled_value(self):
        values = run_values(self.TEXT)
        self.assertGreaterEqual(len(values), 8, "the scanner must see every run: in the file")
        for value in values:
            self.assertIsNone(UNSAFE_IN_RUN.search(value), value)

    def test_the_run_scanner_reads_single_line_and_block_runs(self):
        sample = (
            "    steps:\n"
            "    - name: a\n"
            "      run: echo ${{ inputs.versions }}\n"
            "    - run: |\n"
            "        set -e\n"
            "        echo ${{steps.pr.outputs.branch}}\n"
            "    - name: c\n"
            "      env:\n"
            "        X: ${{ inputs.versions }}\n"
            "      run: >-\n"
            "        echo ${{ github.event.inputs.versions }}\n"
            "      if: always()\n"
            "    - run: echo \"$X\"\n"
        )
        values = run_values(sample)
        self.assertEqual(len(values), 4)
        self.assertEqual([bool(UNSAFE_IN_RUN.search(v)) for v in values], [True, True, True, False])
        self.assertNotIn("always()", values[2], "a block ends at the next key of its step")

    def test_ci_can_be_started_on_the_proposal_branch(self):
        # A pull request opened with GITHUB_TOKEN starts no workflow, so the proposal dispatches
        # the checks itself, which needs ci.yml to accept a dispatch.
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertRegex(ci, r"(?m)^  workflow_dispatch:")
        self.assertIn("gh workflow run ci.yml", self.TEXT)


class KernelRead(unittest.TestCase):
    @staticmethod
    def _tar(files: dict[str, str]) -> io.BytesIO:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for name, text in files.items():
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        buf.seek(0)
        return buf

    def test_kernel_version_is_read_from_metadata(self):
        meta = "Metadata-Version: 2.4\nName: oaf-kernel\nVersion: 0.3.1\n\nbody\n"
        tar = self._tar({"lib/python3.12/site-packages/oaf_kernel-0.3.1.dist-info/METADATA": meta,
                         "lib/python3.12/site-packages/other-1.0.dist-info/METADATA": "Version: 9.9.9\n"})
        self.assertEqual(pr.kernel_from_tar(tar), "0.3.1")
        self.assertIsNone(pr.kernel_from_tar(self._tar({"lib/x": "y"})))
        self.assertIsNone(pr.kernel_from_tar(io.BytesIO(b"")), "no tar (docker cp failed) is no answer")
        two = self._tar({"a/oaf_kernel-0.3.1.dist-info/METADATA": meta,
                         "b/oaf_kernel-0.2.0.dist-info/METADATA": "Version: 0.2.0\n"})
        with self.assertRaisesRegex(pr.ProposeError, "2 installed copies"):
            pr.kernel_from_tar(two)

    def test_a_kernel_installed_from_a_git_commit_gets_the_rev_form(self):
        # What `uv` writes for a `rev` pin (PEP 610 direct_url.json, measured on a uv git install).
        site = "lib/python3.12/site-packages/oaf_kernel-0.8.0.dist-info/"
        meta = "Metadata-Version: 2.4\nName: oaf-kernel\nVersion: 0.8.0\n"
        sha = "9" * 40
        url = ('{"url":"ssh://git@github.com/OpenAgenticFramework/oaf-kernel.git",'
               f'"vcs_info":{{"vcs":"git","commit_id":"{sha}","requested_revision":"{sha}"}}}}')
        for order in ((("METADATA", meta), ("direct_url.json", url)),
                      (("direct_url.json", url), ("METADATA", meta))):
            with self.subTest(first=order[0][0]):
                self.assertEqual(pr.kernel_from_tar(self._tar({site + f: t for f, t in order})),
                                 f"0.8.0+{sha}")
        # A direct_url.json of another package does not lend its commit to the kernel.
        other = {site + "METADATA": meta,
                 "lib/python3.12/site-packages/other-1.0.dist-info/direct_url.json": url}
        self.assertEqual(pr.kernel_from_tar(self._tar(other)), "0.8.0")
        # A local or archive install (no vcs_info) stays a bare version.
        archive = {site + "METADATA": meta, site + "direct_url.json": '{"url":"file:///w","dir_info":{}}'}
        self.assertEqual(pr.kernel_from_tar(self._tar(archive)), "0.8.0")
        # A git install whose commit cannot be read is a failure, never a bare version.
        for bad in ('{"url":"x","vcs_info":{"vcs":"git","commit_id":"abc"}}',
                    '{"url":"x","vcs_info":{"vcs":"git"}}', "[1]", "not json"):
            with self.subTest(bad=bad), self.assertRaises(pr.ProposeError):
                pr.kernel_from_tar(self._tar({site + "METADATA": meta, site + "direct_url.json": bad}))

    def test_lib_roots_follow_path(self):
        env = ["PYTHONUNBUFFERED=1", "PATH=/app/.venv/bin:/usr/local/bin:/usr/bin:/bin:relative/bin"]
        self.assertEqual(pr._lib_roots(env), ["/app/.venv/lib", "/usr/local/lib", "/usr/lib"])

    def test_the_image_is_never_run(self):
        src = (SCRIPTS / "propose_release.py").read_text()
        self.assertNotRegex(src, r'"docker",\s*"(run|start|exec)"')
        self.assertIn('"docker", "create"', src)


class Main(unittest.TestCase):
    def _main(self, argv, ghcr):
        err = io.StringIO()
        with mock.patch.object(pr, "Ghcr", ghcr), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            code = pr.main(argv)
        return code, err.getvalue()

    def test_registry_errors_are_fail_lines_not_tracebacks(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "release.yaml"
            for exc in (ValueError("Expecting value: line 1 column 1"),
                        http.client.RemoteDisconnected("Remote end closed connection"),
                        http.client.IncompleteRead(b"")):
                path.write_text(MANIFEST)

                class Broken:
                    def __init__(self, *a, _exc=exc):
                        self._exc = _exc

                    def tags(self, repo):
                        raise self._exc

                with self.subTest(exc=type(exc).__name__):
                    code, err = self._main([str(path)], Broken)
                    self.assertEqual(code, 1)
                    self.assertRegex(err, rf"^FAIL {type(exc).__name__}: ")
                    self.assertEqual(path.read_text(), MANIFEST, "a failed run writes nothing")

    def test_allow_downgrade_is_a_leading_flag_only(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "release.yaml"
            path.write_text(MANIFEST)
            down = lambda *a: registry(tags={"oaf-api": ["v0.1.0"], "oaf-ui": ["v0.0.1"]},  # noqa: E731
                                       digests={("oaf-api", "v0.1.0"): NEW_API, ("oaf-ui", "v0.0.1"): OLD},
                                       labels={("oaf-api", NEW_API): {pr.REVISION_LABEL: NEW_COMMIT}})
            code, err = self._main([str(path)], down)
            self.assertEqual((code, err.split(" ")[0]), (1, "FAIL"))
            self.assertIn("--allow-downgrade", err)
            # Smuggled among the piece=version words (the VERSIONS input), it is refused.
            code, err = self._main([str(path), "--allow-downgrade"], down)
            self.assertEqual(code, 1)
            self.assertIn("not piece=X.Y.Z", err)
            self.assertEqual(path.read_text(), MANIFEST)
            code, err = self._main(["--allow-downgrade", str(path)], down)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("version: 0.1.0", path.read_text())


# ------------------------------------------------------------------ by commit (glue#830)

def sha(c: str) -> str:
    return c * 40


def dg(c: str) -> str:
    return "sha256:" + c * 64


API_C, UI_C, ENG_C, BOX_C, OLD_BOX = sha("1"), sha("2"), sha("3"), sha("4"), sha("5")
K_API, K_ENG, K_BOX = "0.8.0+" + sha("a"), "0.8.0+" + sha("b"), "0.8.0+" + sha("e")
ORG = "ghcr.io/openagenticframework"

# The shapes the real release.yaml has: every organization piece pins a commit and an
# `X.Y.Z+<short>` version; engines-minimal and box-ingestion share one image repository; box is a
# library; box-workflow is built only by oaf-box's release.
COMMIT_MANIFEST = f"""release: unreleased
pieces:
  postgres:
    version: 16
    image: postgres:16@{OLD}
    kernel: none
  api:
    version: 0.8.3+{OLD_COMMIT[:7]}
    commit: {OLD_COMMIT}
    image: {ORG}/oaf-api@{OLD}
    kernel: 0.8.0+{OLD_COMMIT}
  ui:
    version: 0.2.4+{OLD_COMMIT[:7]}
    commit: {OLD_COMMIT}
    image: {ORG}/oaf-ui@{OLD}  # trailing comment
    kernel: none
  engines-minimal:
    version: 0.4.0+{OLD_COMMIT[:7]}
    commit: {OLD_COMMIT}
    image: {ORG}/oaf-engines-minimal@{OLD}
    kernel: 0.8.0+{OLD_COMMIT}
  box:
    version: 0.3.0+{OLD_BOX[:7]}
    commit: {OLD_BOX}
    kernel: 0.8.0+{OLD_COMMIT}
    # a person's note on the box pin
  box-diagnostic:
    version: 0.3.0+{OLD_BOX[:7]}
    commit: {OLD_BOX}
    image: {ORG}/oaf-box-diagnostic@{OLD}
    kernel: 0.8.0+{OLD_COMMIT}
  box-ingestion:
    version: 0.4.0+{OLD_COMMIT[:7]}
    commit: {OLD_COMMIT}
    image: {ORG}/oaf-engines-minimal@{dg("9")}
    kernel: 0.8.0+{OLD_COMMIT}
  box-workflow:
    version: 0.3.0+{OLD_BOX[:7]}
    commit: {OLD_BOX}
    image: {ORG}/oaf-workflow@{dg("8")}
    kernel: 0.8.0+{OLD_COMMIT}
"""
REV = pr.REVISION_LABEL


def commit_registry(**overrides):
    """Main builds as the image workflows tag them, labelled with their commit."""
    args = dict(
        tags={
            "oaf-api": ["main", "v0.8.3", f"sha-{API_C}", f"sha-{sha('6')}"],
            "oaf-ui": ["main", f"sha-{UI_C}"],
            "oaf-engines-minimal": [ENG_C, f"ingestion-{ENG_C}"],
            "oaf-box-diagnostic": [BOX_C, OLD_BOX],
            "oaf-workflow": ["0.3.0"],
        },
        digests={
            ("oaf-api", f"sha-{API_C}"): dg("1"),
            ("oaf-api", f"sha-{sha('6')}"): dg("6"),
            ("oaf-ui", f"sha-{UI_C}"): dg("2"),
            ("oaf-engines-minimal", ENG_C): dg("3"),
            ("oaf-engines-minimal", f"ingestion-{ENG_C}"): dg("7"),
            ("oaf-box-diagnostic", BOX_C): dg("4"),
        },
        labels={
            ("oaf-api", dg("1")): {REV: API_C},
            ("oaf-ui", dg("2")): {REV: UI_C},
            ("oaf-engines-minimal", dg("3")): {REV: ENG_C},
            ("oaf-engines-minimal", dg("7")): {REV: ENG_C},
            ("oaf-box-diagnostic", dg("4")): {REV: BOX_C},
        },
        kernels={
            ("oaf-api", dg("1")): K_API,
            ("oaf-engines-minimal", dg("3")): K_ENG,
            ("oaf-engines-minimal", dg("7")): K_ENG,
            ("oaf-box-diagnostic", dg("4")): K_BOX,
        },
        installed={
            ("oaf-api", dg("1"), "oaf-api"): ("0.8.4", None),
            ("oaf-engines-minimal", dg("3"), "oaf-engines"): ("0.4.0", None),
            ("oaf-engines-minimal", dg("3"), "oaf-box"): ("0.3.1", BOX_C),
            ("oaf-engines-minimal", dg("7"), "oaf-engines"): ("0.4.0", None),
            # The engines image as pinned today installs the old box.
            ("oaf-engines-minimal", OLD, "oaf-box"): ("0.3.0", OLD_BOX),
        },
    )
    args.update(overrides)
    return FakeRegistry(**args)


def propose(named, reg=None, allow_downgrade=False):
    reg = reg or commit_registry()
    pins = pr.resolve(parse_manifest(COMMIT_MANIFEST), reg, named=named, allow_downgrade=allow_downgrade)
    new = pr.bump(COMMIT_MANIFEST, pins)
    pr.check_only_pins_changed(COMMIT_MANIFEST, new)
    return pins, parse_manifest(new)["pieces"], new


class ByCommit(unittest.TestCase):
    def test_a_piece_moves_to_the_build_of_a_named_commit(self):
        pins, after, new = propose({"api": API_C[:7]})
        self.assertEqual(set(pins), {"api"})
        self.assertEqual(after["api"], {
            "version": f"0.8.4+{API_C[:7]}",       # X.Y.Z: oaf-api's own package in the image
            "commit": API_C,                        # from the revision label
            "image": f"{ORG}/oaf-api@{dg('1')}",    # the digest, never the sha- tag
            "kernel": K_API,                        # from the image, as for a tag
        })
        self.assertIn("oaf-api 0.8.4 in the image", pins["api"].source)
        self.assertEqual(len(changed_lines(COMMIT_MANIFEST, new)), 4)

    def test_the_full_commit_and_the_short_one_resolve_the_same(self):
        self.assertEqual(propose({"api": API_C})[1], propose({"api": API_C[:9]})[1])

    def test_each_piece_finds_its_own_tag_form(self):
        # engines-minimal and box-ingestion are one repository with two tags for one commit: the
        # bare commit is the engine, `ingestion-<commit>` the ingestion box. Each gets its own.
        _, after, _ = propose({"engines-minimal": ENG_C[:7], "box-ingestion": ENG_C[:7]})
        self.assertEqual(after["engines-minimal"]["image"], f"{ORG}/oaf-engines-minimal@{dg('3')}")
        self.assertEqual(after["box-ingestion"]["image"], f"{ORG}/oaf-engines-minimal@{dg('7')}")
        # A piece with no build on main is refused, not guessed at with some default tag form.
        with self.assertRaisesRegex(pr.ProposeError, "box-workflow has no build of a main commit"):
            propose({"box-workflow": BOX_C})

    def test_a_short_commit_must_name_exactly_one_build(self):
        tags = {"oaf-api": [f"sha-{'1' * 7}{'a' * 33}", f"sha-{'1' * 7}{'b' * 33}"]}
        with self.assertRaisesRegex(pr.ProposeError, "matches 2 builds"):
            propose({"api": "1" * 7}, commit_registry(tags=tags))
        with self.assertRaisesRegex(pr.ProposeError, "no sha-<commit> tag for a commit 7777777"):
            propose({"api": "7" * 7})
        # A bare commit tag of another repository's form is not a main build of this one.
        with self.assertRaisesRegex(pr.ProposeError, "no sha-<commit> tag"):
            propose({"api": API_C}, commit_registry(tags={"oaf-api": [API_C]}))

    def test_the_commit_comes_from_the_label_and_a_missing_or_other_label_is_refused(self):
        propose({"api": API_C})  # the positive control on the same fixture
        with self.assertRaisesRegex(pr.ProposeError, rf"oaf-api sha-{API_C}: no {re.escape(REV)} label"):
            propose({"api": API_C}, commit_registry(labels={}))
        other = commit_registry(labels={("oaf-api", dg("1")): {REV: sha("6")}})
        with self.assertRaisesRegex(pr.ProposeError, f"the tag names commit {API_C}.*says {sha('6')}"):
            propose({"api": API_C}, other)

    def test_a_named_x_y_z_is_written_as_named(self):
        pins, after, _ = propose({"api": f"0.9.0+{API_C[:7]}", "ui": f"0.2.5+{UI_C[:7]}"})
        self.assertEqual(after["api"]["version"], f"0.9.0+{API_C[:7]}")
        self.assertEqual(after["ui"]["version"], f"0.2.5+{UI_C[:7]}")
        self.assertEqual(after["ui"]["kernel"], "none")
        self.assertIn("named", pins["ui"].source)

    def test_without_a_package_in_the_image_x_y_z_must_be_named(self):
        # oaf-ui's image is nginx and a static bundle: nothing in it says X.Y.Z.
        with self.assertRaisesRegex(pr.ProposeError, rf"name it as ui=X\.Y\.Z\+{UI_C[:7]}"):
            propose({"ui": UI_C})

    def test_a_lower_x_y_z_by_commit_is_a_downgrade(self):
        reg = lambda: commit_registry(installed={("oaf-api", dg("1"), "oaf-api"): ("0.8.2", None)})  # noqa: E731
        with self.assertRaisesRegex(pr.ProposeError, "0.8.2 is lower than the pinned 0.8.3.*--allow-downgrade"):
            propose({"api": API_C}, reg())
        self.assertEqual(propose({"api": API_C}, reg(), allow_downgrade=True)[1]["api"]["version"],
                         f"0.8.2+{API_C[:7]}")
        # The same X.Y.Z at a new commit is not a downgrade.
        same = commit_registry(installed={("oaf-api", dg("1"), "oaf-api"): ("0.8.3", None)})
        self.assertEqual(propose({"api": API_C}, same)[1]["api"]["version"], f"0.8.3+{API_C[:7]}")

    def test_the_pinned_commit_is_left_alone_and_a_re_pushed_build_is_refused(self):
        text = COMMIT_MANIFEST.replace(f"    commit: {OLD_COMMIT}\n    image: {ORG}/oaf-api@{OLD}",
                                       f"    commit: {API_C}\n    image: {ORG}/oaf-api@{dg('1')}")
        self.assertNotEqual(text, COMMIT_MANIFEST)
        self.assertEqual(pr.resolve(parse_manifest(text), commit_registry(), named={"api": API_C}), {})
        moved = commit_registry(digests={("oaf-api", f"sha-{API_C}"): dg("6")})
        with self.assertRaisesRegex(pr.ProposeError, "re-pushed"):
            pr.resolve(parse_manifest(text), moved, named={"api": API_C})


class BoxLibrary(unittest.TestCase):
    def test_box_moves_to_what_the_engines_image_of_this_proposal_installs(self):
        pins, after, new = propose({"engines-minimal": ENG_C, "box": BOX_C[:7]})
        self.assertEqual(after["box"], {
            "version": f"0.3.1+{BOX_C[:7]}",   # the oaf-box version the engines image installs
            "commit": BOX_C,                    # its direct_url.json
            "kernel": K_BOX,                    # oaf-box's own lock, from box-diagnostic at BOX_C
        })
        self.assertNotIn("image", after["box"])
        self.assertIsNone(pins["box"].digest)
        self.assertIn("# a person's note on the box pin", new)

    def test_box_alone_reads_the_engines_image_as_pinned(self):
        # engines-minimal is not moved, so the pinned image's oaf-box is the only one to read: it
        # installs the box already pinned, and a named other commit is refused.
        self.assertEqual(pr.resolve(parse_manifest(COMMIT_MANIFEST), commit_registry(),
                                    named={"box": OLD_BOX}), {})
        with self.assertRaisesRegex(pr.ProposeError, f"{BOX_C[:7]} was named.*installs oaf-box {OLD_BOX}"):
            propose({"box": BOX_C[:7]})

    def test_box_refuses_what_it_cannot_read(self):
        named = {"engines-minimal": ENG_C, "box": BOX_C}
        installed = commit_registry()._installed
        no_vcs = commit_registry(installed={**installed, ("oaf-engines-minimal", dg("3"), "oaf-box"): ("0.3.1", None)})
        with self.assertRaisesRegex(pr.ProposeError, "records no git commit"):
            propose(named, no_vcs)
        no_box = {k: v for k, v in installed.items() if k[2] != "oaf-box"}
        with self.assertRaisesRegex(pr.ProposeError, "no oaf-box installed"):
            propose(named, commit_registry(installed=no_box))
        # No box-diagnostic build of the commit: the box's kernel cannot be read, so no move.
        no_diag = commit_registry(tags={**commit_registry()._tags, "oaf-box-diagnostic": [OLD_BOX]})
        with self.assertRaisesRegex(pr.ProposeError, "oaf-box-diagnostic: no <commit> tag"):
            propose(named, no_diag)
        bad_label = commit_registry(labels={**commit_registry()._labels,
                                            ("oaf-box-diagnostic", dg("4")): {}})
        with self.assertRaisesRegex(pr.ProposeError, "oaf-box-diagnostic .*no org.opencontainers"):
            propose(named, bad_label)

    def test_box_is_moved_by_commit_only(self):
        for want in ("0.3.1", "v0.3.1"):
            with self.subTest(want=want), self.assertRaisesRegex(pr.ProposeError, "name its commit"):
                propose({"box": want.lstrip("v")})
        _, after, _ = propose({"engines-minimal": ENG_C, "box": f"0.3.2+{BOX_C[:7]}"})
        self.assertEqual(after["box"]["version"], f"0.3.2+{BOX_C[:7]}")


class CommitShapes(unittest.TestCase):
    def test_parse_named_accepts_the_commit_forms(self):
        self.assertEqual(
            pr.parse_named([f"api={API_C}", f"ui=0.2.5+{UI_C[:7]}", "box=abcdef1", "runner=v0.1.0"]),
            {"api": API_C, "ui": f"0.2.5+{UI_C[:7]}", "box": "abcdef1", "runner": "0.1.0"},
        )
        for bad in ("api=abcdef", "api=" + "a" * 41, "api=ABCDEF1", "api=0.2.5+", "api=0.2+abcdef1",
                    "api=v" + "a" * 40, "api=0.2.5+abcdef1;rm"):
            with self.subTest(bad=bad), self.assertRaisesRegex(pr.ProposeError, "not piece=X.Y.Z"):
                pr.parse_named([bad])

    def test_check_accepts_the_short_commit_version_and_ties_it_to_the_commit(self):
        _, _, good = propose({"api": API_C, "engines-minimal": ENG_C, "box": BOX_C})
        pr.check_only_pins_changed(COMMIT_MANIFEST, good)
        # The 2026-12-06 hand edit: commit moved, version left naming the old one.
        stale = COMMIT_MANIFEST.replace(f"    commit: {OLD_COMMIT}\n    image: {ORG}/oaf-api",
                                        f"    commit: {API_C}\n    image: {ORG}/oaf-api")
        with self.assertRaisesRegex(pr.ProposeError, f"version 0.8.3\\+{OLD_COMMIT[:7]} names commit"):
            pr.check_only_pins_changed(COMMIT_MANIFEST, stale)
        # A version that drops the short commit beside a commit pin.
        bare = COMMIT_MANIFEST.replace(f"version: 0.8.3+{OLD_COMMIT[:7]}", "version: 0.8.4")
        with self.assertRaisesRegex(pr.ProposeError, "names no commit"):
            pr.check_only_pins_changed(COMMIT_MANIFEST, bare)
        # The library piece may change its pins; its version is held to its commit like any other.
        box = COMMIT_MANIFEST.replace(f"version: 0.3.0+{OLD_BOX[:7]}\n    commit: {OLD_BOX}\n    kernel",
                                      f"version: 0.3.1+{BOX_C[:7]}\n    commit: {BOX_C}\n    kernel")
        self.assertNotEqual(box, COMMIT_MANIFEST)
        pr.check_only_pins_changed(COMMIT_MANIFEST, box)
        with self.assertRaisesRegex(pr.ProposeError, "names commit"):
            pr.check_only_pins_changed(COMMIT_MANIFEST, box.replace(f"0.3.1+{BOX_C[:7]}", f"0.3.1+{OLD_BOX[:7]}"))
        for bad in ("0.3.1+abc", "0.3.1+" + "4" * 41, "0.3.1+ABCDEF1", "0.3.1-rc1+4444444"):
            with self.subTest(bad=bad), self.assertRaisesRegex(pr.ProposeError, "not the shape"):
                pr.check_only_pins_changed(COMMIT_MANIFEST, box.replace(f"0.3.1+{BOX_C[:7]}", bad))

    def test_the_proposal_prints_where_x_y_z_came_from(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "release.yaml"
            path.write_text(COMMIT_MANIFEST)
            out = io.StringIO()
            with mock.patch.object(pr, "Ghcr", lambda *a: commit_registry()), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = pr.main([str(path), f"api={API_C[:7]}", f"engines-minimal={ENG_C}", f"box={BOX_C}"])
            self.assertEqual(code, 0)
            lines = out.getvalue().splitlines()
            self.assertIn(f"api: 0.8.4+{API_C[:7]} {dg('1')} commit {API_C} kernel {K_API} "
                          f"(tag sha-{API_C}, X.Y.Z oaf-api 0.8.4 in the image)", lines)
            self.assertIn(f"box: 0.3.1+{BOX_C[:7]} (library, no image) commit {BOX_C} kernel {K_BOX} "
                          f"(engines-minimal {dg('3')}, X.Y.Z oaf-box 0.3.1 in engines-minimal)", lines)


class DistributionRead(unittest.TestCase):
    def test_every_oaf_distribution_is_read_with_its_commit(self):
        site = "opt/venv/lib/python3.12/site-packages/"
        url = '{"url":"ssh://x","vcs_info":{"vcs":"git","commit_id":"%s"}}'
        tar = KernelRead._tar({
            site + "oaf_box-0.1.0.dist-info/METADATA": "Name: oaf-box\nVersion: 0.1.0\n",
            site + "oaf_box-0.1.0.dist-info/direct_url.json": url % BOX_C,
            site + "oaf_engines-0.4.0.dist-info/METADATA": "Name: oaf-engines\nVersion: 0.4.0\n",
            site + "oaf_engines-0.4.0.dist-info/direct_url.json": '{"url":"file:///src","dir_info":{}}',
            site + "oaf_kernel-0.8.0.dist-info/METADATA": "Version: 0.8.0\n",
            site + "oaf_kernel-0.8.0.dist-info/direct_url.json": "not json",
            site + "httpx-0.28.0.dist-info/METADATA": "Version: 0.28.0\n",
        })
        dists = pr.distributions_from_tar(tar)
        self.assertEqual(set(dists), {"oaf-box", "oaf-engines", "oaf-kernel"})
        self.assertEqual(pr._one_distribution(dists, "oaf-box"), ("0.1.0", BOX_C))
        self.assertEqual(pr._one_distribution(dists, "oaf_engines"), ("0.4.0", None))
        self.assertIsNone(pr._one_distribution(dists, "httpx"))
        # A broken direct_url.json fails whoever asks about that distribution, and nobody else.
        with self.assertRaisesRegex(pr.ProposeError, "oaf-kernel's direct_url.json"):
            pr._one_distribution(dists, "oaf-kernel")


def pinned_at(text: str, piece: str, version: str, commit: str, digest: str | None) -> str:
    """``text`` with ``piece``'s version, commit (and image digest) replaced; checked to change."""
    lines, out, inside = text.split("\n"), [], False
    for line in lines:
        if re.fullmatch(r"  [a-z][a-z0-9-]*:", line):
            inside = line.strip() == f"{piece}:"
        elif inside and line.startswith("    version: "):
            line = f"    version: {version}"
        elif inside and line.startswith("    commit: "):
            line = f"    commit: {commit}"
        elif inside and digest and line.startswith("    image: "):
            line = re.sub(r"@sha256:[0-9a-f]{64}", "@" + digest, line)
        out.append(line)
    new = "\n".join(out)
    assert new != text, piece
    return new


class Review831(unittest.TestCase):
    """Round 1 of glue#831."""

    def release_registry(self, release_commit=API_C):
        reg = commit_registry()
        reg._tags["oaf-api"].append("v0.8.4")
        reg._digests[("oaf-api", "v0.8.4")] = dg("c")
        reg._labels[("oaf-api", dg("c"))] = {REV: release_commit}
        reg._kernels[("oaf-api", dg("c"))] = K_API
        return reg

    def test_a_main_build_moves_to_the_release_with_the_same_x_y_z(self):
        # api pins the main build of API_C, already at 0.8.4; v0.8.4 is then cut. Different digest,
        # same X.Y.Z: a move, not a moved tag.
        for release_commit in (API_C, sha("6")):  # tagged at the pinned commit, or a later one
            with self.subTest(release_commit=release_commit[:7]):
                text = pinned_at(COMMIT_MANIFEST, "api", f"0.8.4+{API_C[:7]}", API_C, dg("1"))
                pins = pr.resolve(parse_manifest(text), self.release_registry(release_commit),
                                  named={"api": "0.8.4"})
                after = parse_manifest(pr.bump(text, pins))["pieces"]["api"]
                self.assertEqual((after["version"], after["commit"], after["image"]),
                                 (f"0.8.4+{release_commit[:7]}", release_commit, f"{ORG}/oaf-api@{dg('c')}"))
                # Asked again, it is already there.
                again = pr.bump(text, pins)
                self.assertEqual(pr.resolve(parse_manifest(again), self.release_registry(release_commit),
                                            named={"api": "0.8.4"}), {})

    def test_a_pinned_release_whose_tag_moved_is_still_refused(self):
        # The same `0.8.4+<c>` shape, but the pinned digest is not the main build of <c>: it is the
        # release image itself, and the tag now answers something else.
        text = pinned_at(COMMIT_MANIFEST, "api", f"0.8.4+{API_C[:7]}", API_C, dg("d"))
        with self.assertRaisesRegex(pr.ProposeError, "oaf-api 0.8.4: the tag moved"):
            pr.resolve(parse_manifest(text), self.release_registry(), named={"api": "0.8.4"})

    def test_a_named_x_y_z_restates_the_build_already_pinned(self):
        text = pinned_at(COMMIT_MANIFEST, "ui", f"0.2.4+{UI_C[:7]}", UI_C, dg("2"))
        pins = pr.resolve(parse_manifest(text), commit_registry(), named={"ui": f"0.2.14+{UI_C[:7]}"})
        new = pr.bump(text, pins)
        pr.check_only_pins_changed(text, new)
        self.assertEqual(changed_lines(text, new),
                         [(f"    version: 0.2.4+{UI_C[:7]}", f"    version: 0.2.14+{UI_C[:7]}")])
        # Named as it already is, or not named, nothing moves.
        for want in (f"0.2.4+{UI_C[:7]}", UI_C):
            with self.subTest(want=want):
                self.assertEqual(pr.resolve(parse_manifest(text), commit_registry(), named={"ui": want}), {})
        # A lower named X.Y.Z on the same build is still a downgrade.
        with self.assertRaisesRegex(pr.ProposeError, "lower"):
            pr.resolve(parse_manifest(text), commit_registry(), named={"ui": f"0.2.3+{UI_C[:7]}"})

    def test_a_named_x_y_z_restates_the_box_already_pinned(self):
        text = pinned_at(COMMIT_MANIFEST, "box", f"0.3.0+{BOX_C[:7]}", BOX_C, None)
        named = {"engines-minimal": ENG_C, "box": f"0.3.1+{BOX_C[:7]}"}
        pins = pr.resolve(parse_manifest(text), commit_registry(), named=named)
        new = pr.bump(text, pins)
        pr.check_only_pins_changed(text, new)
        box = parse_manifest(new)["pieces"]["box"]
        self.assertEqual((box["version"], box["commit"], box["kernel"]),
                         (f"0.3.1+{BOX_C[:7]}", BOX_C, f"0.8.0+{OLD_COMMIT}"))


class ScanEveryRoot(unittest.TestCase):
    """Round 2 of glue#831: the image read walks every library root on PATH."""

    VENV, SYSTEM = "/app/.venv/lib", "/usr/local/lib"
    ENV = ["PATH=/app/.venv/bin:/usr/local/bin:/usr/bin:/bin"]

    def roots(self, kernel_in_venv=False):
        site = "python3.12/site-packages/"
        url = '{"url":"ssh://x","vcs_info":{"vcs":"git","commit_id":"%s"}}'
        venv = {"lib/" + site + "oaf_api-0.8.4.dist-info/METADATA": "Version: 0.8.4\n"}
        system = {"lib/" + site + "oaf_kernel-0.8.0.dist-info/METADATA": "Version: 0.8.0\n",
                  "lib/" + site + "oaf_kernel-0.8.0.dist-info/direct_url.json": url % sha("a")}
        if kernel_in_venv:
            venv["lib/" + site + "oaf_kernel-0.9.0.dist-info/METADATA"] = "Version: 0.9.0\n"
            venv["lib/" + site + "oaf_kernel-0.9.0.dist-info/direct_url.json"] = url % sha("b")
        return {self.VENV: venv, self.SYSTEM: system, "/usr/lib": {}}

    def ghcr(self, roots):
        """The real Ghcr._scan, with docker answering from ``roots``; no process is started."""
        def run(*cmd, **kw):
            fmt = cmd[0][4] if cmd[0][1:3] == ["image", "inspect"] else ""
            out = {"{{json .Config.Labels}}": '{"%s": "%s"}' % (REV, API_C),
                   "{{json .Config.Env}}": json.dumps(self.ENV)}.get(fmt, "")
            return mock.Mock(returncode=0, stdout=out)

        class Copy:
            def __init__(self, cmd, **kw):
                self.stdout = KernelRead._tar(roots[cmd[2].split(":", 1)[1]])

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def kill(self):
                pass

        g = pr.Ghcr("user", "token")
        patches = (mock.patch.object(pr.subprocess, "run", lambda *a, **k: run(list(a[0]), **k)),
                   mock.patch.object(pr.subprocess, "Popen", Copy))
        return g, patches

    def scan(self, roots):
        g, patches = self.ghcr(roots)
        with patches[0], patches[1]:
            return g.inspect("oaf-api", dg("1")), g.installed("oaf-api", dg("1"), "oaf-api")

    def test_a_kernel_in_a_later_root_is_read(self):
        # oaf-api in the venv, its oaf-kernel only in /usr/local: the first root holds an oaf-*
        # distribution, and stopping there would lose the kernel.
        (labels, kernel), api = self.scan(self.roots())
        self.assertEqual(kernel, "0.8.0+" + sha("a"))
        self.assertEqual(api, ("0.8.4", None))
        self.assertEqual(labels, {REV: API_C})

    def test_the_first_root_on_path_shadows_a_later_copy(self):
        # Both roots hold oaf-kernel: python imports the venv's, so that is the one stated, and a
        # shadowed copy is not a second installed copy.
        (_, kernel), _ = self.scan(self.roots(kernel_in_venv=True))
        self.assertEqual(kernel, "0.9.0+" + sha("b"))

    def test_distributions_by_path_reads_every_root_in_order(self):
        seen = []
        tars = {"/a/lib": {"oaf-api": [{"version": "1"}]}, "/b/lib": {"oaf-kernel": [{"version": "2"}],
                "oaf-api": [{"version": "9"}]}}
        merged = pr.distributions_by_path(["/a/lib", "/b/lib"], lambda r: seen.append(r) or tars[r])
        self.assertEqual(seen, ["/a/lib", "/b/lib"])
        self.assertEqual(merged, {"oaf-api": [{"version": "1"}], "oaf-kernel": [{"version": "2"}]})


if __name__ == "__main__":
    unittest.main()
