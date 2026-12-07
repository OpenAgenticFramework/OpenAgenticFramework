# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the shared licence check (audit G56, ADR 0010). Run from the repository root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

Each test builds a site-packages directory of fake distributions (a `.dist-info` with METADATA
and, for installed-from-a-URL packages, `direct_url.json`) and runs the checker on it.
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LICENCES = ROOT / "scripts" / "licences"
CHECKER = LICENCES / "check_licences.py"
ALLOWLIST = LICENCES / "allowlist.txt"
WORKFLOW = ROOT / ".github" / "workflows" / "licences-reusable.yml"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, LICENCES / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lic = _load("check_licences")
gen = _load("gen_reusable")


def dist(site: Path, name: str, *, expr=None, field=None, classifiers=(), url=None,
         version="1.0") -> None:
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    if expr:
        lines.append(f"License-Expression: {expr}")
    if field:
        lines.append(f"License: {field}")
    lines += [f"Classifier: {c}" for c in classifiers]
    (info / "METADATA").write_text("\n".join(lines) + "\n")
    if url:
        (info / "direct_url.json").write_text(json.dumps({"url": url, "dir_info": {}}))


def run(build, repo_licence="AGPL-3.0", own=None, allowlist=ALLOWLIST) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp) / "site"
        site.mkdir()
        build(site, Path(tmp))
        args = [sys.executable, "-I", str(CHECKER), "--allowlist", str(allowlist),
                "--repo-licence", repo_licence, "--path", str(site)]
        if own:
            args += ["--own-path", str(Path(tmp) / own)]
        return subprocess.run(args, capture_output=True, text=True)


class Allowlist(unittest.TestCase):
    def test_allowlist_equals_adr_0010_as_amended(self):
        # glue#114 (0BSD), MIT-0 (owner, 2026-11-01), glue#587 (LGPL for psycopg BY NAME).
        allowed = lic.load_allowlist(ALLOWLIST.read_text())
        everywhere = {"MIT", "ISC", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "MPL-2.0", "PSF-2.0", "0BSD", "MIT-0"}
        psycopg = frozenset({"psycopg", "psycopg-binary"})
        self.assertEqual(allowed, {**{i: ("all", None) for i in everywhere},
                                   "LGPL-3.0-only": ("all", psycopg),
                                   "LGPL-3.0-or-later": ("all", psycopg)})

    def test_bad_allowlist_line_is_refused(self):
        for text in ("MIT\n", "MIT everywhere\n", "MIT all\nMIT all\n", "# only a comment\n",
                     "MIT all a b\n", "LGPL-3.0-only all ,\n"):
            with self.subTest(text=text), self.assertRaises(lic.LicenceError):
                lic.load_allowlist(text)

    def test_package_list_is_parsed_and_normalised(self):
        a = lic.load_allowlist("MIT all\nLGPL-3.0-only all Psycopg,psycopg_binary\n")
        self.assertEqual(a["MIT"], ("all", None))
        self.assertEqual(a["LGPL-3.0-only"], ("all", frozenset({"psycopg", "psycopg-binary"})))


class Expressions(unittest.TestCase):
    A = None

    @classmethod
    def setUpClass(cls):
        cls.A = lic.load_allowlist(ALLOWLIST.read_text())

    def ok(self, expr, scope="agpl", package="somepackage"):
        return lic.allowed_by(lic.parse_expression(expr), self.A, scope, package)

    def test_or_needs_one_and_needs_all(self):
        self.assertTrue(self.ok("MIT OR GPL-3.0-only"))
        self.assertFalse(self.ok("MIT AND GPL-3.0-only"))
        self.assertTrue(self.ok("(MIT OR GPL-2.0-only) AND BSD-3-Clause"))
        self.assertTrue(self.ok("MIT AND PSF-2.0"))

    def test_mit_0_allowed_everywhere(self):
        # Ruled by the owner 2026-11-01 (cffi, through cryptography).
        self.assertTrue(self.ok("MIT-0", "agpl"))
        self.assertTrue(self.ok("MIT-0", "apache"))

    def test_with_exception_is_not_allowed(self):
        self.assertFalse(self.ok("Apache-2.0 WITH LLVM-exception"))

    def test_lgpl_is_admitted_for_psycopg_by_name_only(self):
        # glue#587. The entry names the distributions, so the licence alone is not enough.
        # This is the guard: if the package list were dropped, the second assertion passes
        # and nothing else in the suite would notice.
        for scope in ("agpl", "apache"):
            with self.subTest(scope=scope):
                self.assertTrue(self.ok("LGPL-3.0-only", scope, "psycopg"))
                self.assertTrue(self.ok("LGPL-3.0-only", scope, "psycopg-binary"))
                self.assertTrue(self.ok("LGPL-3.0-only", scope, "psycopg_binary"))  # PEP 503
                self.assertTrue(self.ok("LGPL-3.0-only", scope, "PSYCOPG"))
                self.assertFalse(self.ok("LGPL-3.0-only", scope, "some-other-library"))
                self.assertFalse(self.ok("LGPL-3.0-or-later", scope, "some-other-library"))
                self.assertFalse(self.ok("LGPL-2.1-only", scope, "psycopg"))
                self.assertFalse(self.ok("GPL-3.0-only", scope, "psycopg"))

    def test_unreadable_expression_raises(self):
        for text in ("MIT License", "(MIT", "MIT AND", "", "MIT/Apache"):
            with self.subTest(text=text), self.assertRaises(lic.LicenceError):
                lic.parse_expression(text)


class Check(unittest.TestCase):
    def test_mit_0_classifier_passes_in_an_apache_repository(self):
        cls = ["License :: OSI Approved :: MIT No Attribution License (MIT-0)"]
        r = run(lambda site, _: dist(site, "cffi", classifiers=cls), repo_licence="Apache-2.0")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_allowed_licences_pass(self):
        def build(site, _):
            dist(site, "a", expr="MIT")
            dist(site, "b", field="BSD-3-Clause")
            dist(site, "c", field="MIT License")
            dist(site, "d", classifiers=["License :: OSI Approved :: Apache Software License"])
            dist(site, "psycopg", expr="LGPL-3.0-only")
        r = run(build)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("PASS 5 third-party distributions", r.stdout)

    def test_disallowed_licence_fails_naming_the_package(self):
        r = run(lambda site, _: (dist(site, "fine", expr="MIT"), dist(site, "copyleft-thing", expr="GPL-3.0-only")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL copyleft-thing 1.0: licence 'GPL-3.0-only'", r.stdout)
        self.assertNotIn("fine", r.stdout)

    def test_lgpl_passes_for_psycopg_and_fails_for_anything_else(self):
        # glue#587 replaced "LGPL only in an AGPL repository" with "LGPL only for psycopg".
        # Both halves are asserted here: the exception works, and it is narrow. Dropping the
        # package list from the allowlist makes the second half fail, which is the point.
        r = run(lambda site, _: dist(site, "psycopg", expr="LGPL-3.0-only"), repo_licence="Apache-2.0")
        self.assertEqual(r.returncode, 0, r.stdout)

        r = run(lambda site, _: dist(site, "some-other-library", expr="LGPL-3.0-only"),
                repo_licence="Apache-2.0")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("permitted only for psycopg, psycopg-binary", r.stdout)
        self.assertIn("FAIL some-other-library 1.0", r.stdout)

    def test_no_licence_metadata_fails(self):
        r = run(lambda site, _: dist(site, "mystery"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL mystery 1.0: no licence metadata", r.stdout)

    def test_protobuf_field_spelling_is_read(self):
        # protobuf's wheels declare the licence ONLY as this field: no expression, and classifiers
        # that name Python versions and nothing else. Without the alias for this spelling the check
        # fails on it, which took out every repository reaching it through the google-genai extra.
        # The real metadata, as read from protobuf 7.36.2.
        cls = ["Programming Language :: Python", "Programming Language :: Python :: 3.12"]
        r = run(lambda site, _: dist(site, "protobuf", field="3-Clause BSD License",
                                     classifiers=cls))
        self.assertEqual(r.returncode, 0, r.stdout)

        # And the alias is for the FIELD, where the clause count is stated. A bare "BSD License"
        # CLASSIFIER stays ambiguous and stays refused: test_ambiguous_bsd_classifier_fails below
        # is the other half, and this alias must not have loosened it.
        r = run(lambda site, _: dist(site, "protobuf", field="BSD License"))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("FAIL protobuf 1.0", r.stdout)

    def test_ambiguous_bsd_classifier_fails(self):
        r = run(lambda site, _: dist(site, "vague", classifiers=["License :: OSI Approved :: BSD License"]))
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL vague 1.0", r.stdout)

    def test_read_licence_resolves_a_vague_bsd_by_name_and_version_only(self):
        vague = dict(field="BSD", classifiers=["License :: OSI Approved :: BSD License"])
        # The release whose licence text was read passes, under either spelling of its name.
        for name in ("pyasn1-modules", "pyasn1_modules"):
            r = run(lambda site, _: dist(site, name, version="0.4.2", **vague), repo_licence="Apache-2.0")
            self.assertEqual(r.returncode, 0, r.stdout)
        # Another release of it is refused until its own text is read.
        r = run(lambda site, _: dist(site, "pyasn1-modules", version="0.4.3", **vague),
                repo_licence="Apache-2.0")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("pyasn1-modules 0.4.3", r.stdout)
        # And any other package with the same vague metadata is still refused.
        r = run(lambda site, _: dist(site, "vague", version="0.4.2", **vague), repo_licence="Apache-2.0")
        self.assertEqual(r.returncode, 1, r.stdout)

    def test_classifiers_must_all_be_allowed(self):
        cls = ["License :: OSI Approved :: MIT License",
               "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"]
        r = run(lambda site, _: dist(site, "dual", classifiers=cls))
        self.assertEqual(r.returncode, 1)

    def test_own_packages_are_skipped_others_are_not(self):
        def build(site, tmp):
            (tmp / "repo").mkdir()
            dist(site, "oaf-kernel", url="ssh://git@github.com/OpenAgenticFramework/oaf-kernel.git")
            dist(site, "oaf-api", url=(tmp / "repo").as_uri())
            # A path outside the caller's checkout and another organization's repository are checked.
            dist(site, "elsewhere", url=(tmp / "other").as_uri())
            dist(site, "lookalike", url="https://github.com/OpenAgenticFrameworkX/x.git")
        r = run(build, own="repo")
        self.assertEqual(r.returncode, 1)
        self.assertIn("SKIP oaf-kernel 1.0", r.stdout)
        self.assertIn("SKIP oaf-api 1.0", r.stdout)
        self.assertIn("FAIL elsewhere 1.0: no licence metadata", r.stdout)
        self.assertIn("FAIL lookalike 1.0: no licence metadata", r.stdout)

    def test_a_second_copy_of_one_name_is_checked_too(self):
        def build(site, _):
            dist(site, "foo", expr="MIT")
            info = site / "foo-2.0.dist-info"
            info.mkdir()
            (info / "METADATA").write_text("Metadata-Version: 2.4\nName: foo\nVersion: 2.0\nLicense-Expression: GPL-3.0-only\n")
        r = run(build)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL foo 2.0: licence 'GPL-3.0-only'", r.stdout)

    def test_vendored_path_inside_the_checkout_is_checked(self):
        def build(site, tmp):
            (tmp / "repo" / "vendor" / "lib").mkdir(parents=True)
            dist(site, "vendored", url=(tmp / "repo" / "vendor" / "lib").as_uri())
        r = run(build, own="repo")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL vendored 1.0: no licence metadata", r.stdout)

    def test_license_unknown_falls_back_to_classifiers(self):
        r = run(lambda site, _: dist(site, "old", field="UNKNOWN",
                                     classifiers=["License :: OSI Approved :: MIT License"]))
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_unknown_repository_licence_fails(self):
        r = run(lambda site, _: dist(site, "a", expr="MIT"), repo_licence="GPL-3.0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL repository licence", r.stdout)

    def test_missing_allowlist_fails(self):
        r = run(lambda site, _: dist(site, "a", expr="MIT"), allowlist=ROOT / "no-such-file")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("PASS", r.stdout)

    def test_outside_a_virtual_environment_without_path_fails(self):
        r = subprocess.run([sys.executable, "-I", str(CHECKER), "--allowlist", str(ALLOWLIST),
                            "--repo-licence", "AGPL-3.0"], capture_output=True, text=True)
        if sys.prefix == sys.base_prefix:
            self.assertEqual(r.returncode, 1)
            self.assertIn("not run from a virtual environment", r.stdout)
        else:
            self.assertIn(r.returncode, (0, 1))  # inside a venv it checks that venv


class Workflow(unittest.TestCase):
    def test_committed_workflow_is_generated(self):
        self.assertEqual(WORKFLOW.read_text(), gen.render(),
                         "regenerate: python3 -I scripts/licences/gen_reusable.py > " + str(WORKFLOW.relative_to(ROOT)))

    def test_workflow_embeds_the_allowlist_and_the_checker_verbatim(self):
        text = WORKFLOW.read_text()
        for path in (ALLOWLIST, CHECKER):
            body = "\n".join(("        " + l) if l else "" for l in path.read_text().rstrip("\n").split("\n"))
            self.assertIn(body, text, path.name)

    def test_third_party_actions_pinned_by_sha(self):
        import re
        seen = 0
        for line in WORKFLOW.read_text().splitlines():
            m = re.match(r"\s*(?:- )?uses:\s*(\S+)", line)  # steps, not the usage comment
            if m:
                seen += 1
                self.assertRegex(m.group(1), r"@[0-9a-f]{40}$", line)
        self.assertEqual(seen, 3, "checkout, ssh-agent and setup-uv")


if __name__ == "__main__":
    unittest.main()
