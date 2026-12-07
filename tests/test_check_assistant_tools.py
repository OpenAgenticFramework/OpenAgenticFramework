# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/check_assistant_tools.py (the 3 Dec 2026 assistant outage). Run from the
repository root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

What these prove: the checker's reading of a kernel module and its rules, on small kernels and boxes
made here, in git repositories made here. What they do not: that the real kernels read the way the
fixtures do. That is the CI gate's job (scripts/check_assistant_tools.sh), which runs the checker on
the real oaf-kernel history with the 3 Dec pair planted. Which pieces are READERS is a reading of
their repositories, recorded in the checker's docstring, and nothing here can test it.
"""

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("check_assistant_tools", SCRIPTS / "check_assistant_tools.py")
cat = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cat)

# The shape of the real m15_assistant.py: dict literals joined by .update, a set expression for the
# package tools, a class whose methods read ASSISTANT_TOOLS (and must not count as changing it).
KERNEL_OLD = '''"""m15."""
from typing import Self
SECTION_3_TOOLS: frozenset[str] = frozenset({"agents.list", "agents.lock", "assistant.record_change"})
PHASE_4_TOOLS: frozenset[str] = frozenset({"workflows.get"})
API_PACKAGE_TOOLS: frozenset[str] = frozenset({"apis.describe"})
ASSISTANT_TOOLS: dict[str, str] = {
    "agents.list": "listAgents",
    "agents.lock": "acquireAgentLock",
    "agents.lock.renew": "renewAgentLock",
    "assistant.record_change": "recordAssistantChange",
}
WORKFLOW_TOOLS: dict[str, str] = {"workflows.get": "getWorkflow"}
ASSISTANT_TOOLS.update(WORKFLOW_TOOLS)
API_TOOLS: dict[str, str] = {"apis.describe": "getApiCatalogueEntry"}
ASSISTANT_TOOLS.update(API_TOOLS)
OPS: frozenset[str] = frozenset(ASSISTANT_TOOLS.values())
ASSISTANT_PACKAGE_TOOLS: frozenset[str] = (SECTION_3_TOOLS | PHASE_4_TOOLS | API_PACKAGE_TOOLS) - {
    "assistant.record_change"
}
ASSISTANT_DRAFT_TOOLS: frozenset[str] = frozenset({"agents.lock", "workflows.get"})


class AssistantDefinition(BaseModel):
    model_config = _MODEL
    platform_tools: dict[str, str]
    tool_settings: dict[str, object] = Field(default_factory=dict)

    def _check(self) -> Self:
        for tool, op in self.platform_tools.items():
            if ASSISTANT_TOOLS.get(tool) != op:
                raise ValueError(f"not a platform-provided tool of section 3: {tool!r}")
        for tool in self.tool_settings:
            if tool not in ASSISTANT_DRAFT_TOOLS:
                raise ValueError("only draft tools")
        return self
'''

# What #743 did to the kernel: a workflow tool, a package tool, and the optional set.
KERNEL_NEW = KERNEL_OLD.replace(
    'WORKFLOW_TOOLS: dict[str, str] = {"workflows.get": "getWorkflow"}',
    'WORKFLOW_TOOLS: dict[str, str] = {"workflows.get": "getWorkflow", "recipes.find": "listRecipes"}',
).replace(
    'PHASE_4_TOOLS: frozenset[str] = frozenset({"workflows.get"})',
    'PHASE_4_TOOLS: frozenset[str] = frozenset({"workflows.get", "recipes.find"})',
) + 'OPTIONAL_PACKAGE_TOOLS: frozenset[str] = frozenset({"recipes.find"})\n'

BOX_OLD = ["agents.list", "agents.lock", "workflows.get", "apis.describe"]
BOX_NEW = BOX_OLD + ["recipes.find"]


def sets(source: str, optional: bool = True) -> dict:
    return cat.kernel_sets(source, optional=optional)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class KernelReading(unittest.TestCase):
    def test_reads_the_real_shape(self) -> None:
        k = sets(KERNEL_NEW)
        self.assertEqual(k["ASSISTANT_TOOLS"], {
            "agents.list": "listAgents", "agents.lock": "acquireAgentLock",
            "agents.lock.renew": "renewAgentLock", "assistant.record_change": "recordAssistantChange",
            "workflows.get": "getWorkflow", "recipes.find": "listRecipes",
            "apis.describe": "getApiCatalogueEntry",
        })
        self.assertEqual(k["ASSISTANT_PACKAGE_TOOLS"],
                         {"agents.list", "agents.lock", "workflows.get", "recipes.find", "apis.describe"})
        self.assertEqual(k["OPTIONAL_PACKAGE_TOOLS"], {"recipes.find"})
        self.assertEqual(k["ASSISTANT_DRAFT_TOOLS"], {"agents.lock", "workflows.get"})
        self.assertEqual(k["fields"], {"platform_tools", "tool_settings"})

    def test_a_kernel_before_the_optional_set_has_none(self) -> None:
        self.assertEqual(sets(KERNEL_OLD)["OPTIONAL_PACKAGE_TOOLS"], frozenset())

    def test_an_import_time_change_it_cannot_read_is_not_run(self) -> None:
        # Each is a module-level change to ASSISTANT_TOOLS this reader does not evaluate; each must
        # refuse rather than answer from the literal alone. The control (no change) reads fine.
        sets(KERNEL_NEW)
        for change in (
            'ASSISTANT_TOOLS["x.y"] = "op"\n',
            'ASSISTANT_TOOLS |= {"x.y": "op"}\n',
            'ASSISTANT_TOOLS.pop("agents.list")\n',
            'del ASSISTANT_TOOLS["agents.list"]\n',
            'for _k in ("a",):\n    ASSISTANT_TOOLS[_k] = "op"\n',
            'ASSISTANT_TOOLS.update({k: "op" for k in ("a",)})\n',
            'ASSISTANT_TOOLS = {k: "op" for k in ("a",)}\n',
            # Changes this reader cannot follow: through an alias, a function, a decorator, an import.
            '_t = ASSISTANT_TOOLS\n_t["x.y"] = "op"\n',
            'def _reg():\n    ASSISTANT_TOOLS["x.y"] = "op"\n_reg()\n',
            'def tool(n):\n    def d(f):\n        ASSISTANT_TOOLS[n] = "op"\n        return f\n    return d\n',
            '_register(ASSISTANT_TOOLS)\n',
            'def _f():\n    ASSISTANT_TOOLS.pop("agents.list")\n',
            'from ._extra import ASSISTANT_TOOLS\n',
            'from ._extra import *\n',
        ):
            with self.subTest(change=change):
                with self.assertRaisesRegex(cat.NotRun, "ASSISTANT_TOOLS"):
                    sets(KERNEL_NEW + change)

    def test_a_set_built_mutable_and_changed_through_an_alias_is_not_run(self) -> None:
        # set(...) is a mutable set in Python, a frozenset in this reader: the reader must not answer
        # from the literal when another reference changes it. Each pattern adds recipes.find to the
        # package tools of a kernel that does not list it.
        base = KERNEL_OLD.replace(
            'PHASE_4_TOOLS: frozenset[str] = frozenset({"workflows.get"})',
            'PHASE_4_TOOLS = set({"workflows.get"})')
        self.assertNotIn("recipes.find", sets(base)["ASSISTANT_PACKAGE_TOOLS"])  # the control reads
        for change in (
            '_p = PHASE_4_TOOLS\n_p.add("recipes.find")\n',
            '_p = ASSISTANT_PACKAGE_TOOLS\n_p |= {"recipes.find"}\n',
            'def _more(s):\n    s.add("recipes.find")\n_more(ASSISTANT_PACKAGE_TOOLS)\n',
            '_all = [ASSISTANT_PACKAGE_TOOLS]\n_all[0].add("recipes.find")\n',
            'globals()["ASSISTANT_PACKAGE_TOOLS"] = frozenset({"recipes.find"})\n',
            'setattr(sys.modules[__name__], "ASSISTANT_PACKAGE_TOOLS", frozenset())\n',
        ):
            with self.subTest(change=change):
                with self.assertRaises(cat.NotRun):
                    sets(base + change)

    def test_a_missing_name_is_not_run(self) -> None:
        with self.assertRaisesRegex(cat.NotRun, "ASSISTANT_PACKAGE_TOOLS is not assigned"):
            sets(re.sub(r"(?ms)^ASSISTANT_PACKAGE_TOOLS.*?^}\n", "", KERNEL_NEW))


class Rules(unittest.TestCase):
    SHORT = {"api": "new", "orchestrator": "orch"}

    def lines(self, api: str, orch: str, box: list[str]) -> list[str]:
        return cat.check({"api": sets(api), "orchestrator": sets(orch, optional=False)},
                         self.SHORT, frozenset(box), "oaf/assistant X from box B")

    def test_served_drops_the_steps_of_an_unpinned_tool_and_keeps_unowned_entries(self) -> None:
        got = cat.served(sets(KERNEL_NEW), frozenset(["agents.list", "workflows.get", "apis.describe", "recipes.find"]))
        self.assertNotIn("agents.lock", got)
        self.assertNotIn("agents.lock.renew", got)
        self.assertEqual(got["assistant.record_change"], "recordAssistantChange")  # no package tool owns it
        self.assertEqual(got["recipes.find"], "listRecipes")

    def test_the_3_dec_pair_fails_rule_1_and_2_on_the_reader(self) -> None:
        out = self.lines(KERNEL_NEW, KERNEL_OLD, BOX_NEW)
        self.assertIn(
            "FAIL rule 1 orchestrator (kernel orch): does not know 'recipes.find', which the api "
            "(kernel new) serves with oaf/assistant X from box B; every assistant run would end "
            "engine_spec_invalid", out)
        self.assertTrue(any(line.startswith("FAIL rule 2 orchestrator") and "recipes.find" in line for line in out), out)
        self.assertEqual([line for line in out if line.startswith("FAIL")], [
            line for line in out if line.startswith("FAIL") and "orchestrator" in line])

    def test_matching_kernels_pass_every_line(self) -> None:
        out = self.lines(KERNEL_NEW, KERNEL_NEW, BOX_NEW)
        # Rules 1, 2, 4 and 5 for the orchestrator, rule 3 for the api; none for the api against
        # itself, which agrees by construction.
        self.assertEqual([line.split(":")[0] for line in out], [
            "PASS rule 1 orchestrator (kernel orch)", "PASS rule 2 orchestrator (kernel orch)",
            "PASS rule 4 orchestrator (kernel orch)", "PASS rule 5 orchestrator (kernel orch)",
            "PASS rule 3 api (kernel new)"])

    def test_an_old_box_with_the_new_api_is_allowed_because_recipes_find_is_optional(self) -> None:
        # The box lacks recipes.find: the api leaves it out of the pins and the platform tools, so
        # the old reader is fine too.
        out = self.lines(KERNEL_NEW, KERNEL_OLD, BOX_OLD)
        self.assertTrue(all(line.startswith("PASS") for line in out), out)

    def test_a_different_operation_is_unknown(self) -> None:
        orch = KERNEL_NEW.replace('"recipes.find": "listRecipes"', '"recipes.find": "searchRecipes"')
        out = self.lines(KERNEL_NEW, orch, BOX_NEW)
        self.assertTrue(any(line.startswith("FAIL rule 1 orchestrator") for line in out), out)

    def test_a_reader_that_knows_the_tool_but_not_as_a_package_tool_fails_rule_2_only(self) -> None:
        orch = KERNEL_NEW.replace(
            'PHASE_4_TOOLS: frozenset[str] = frozenset({"workflows.get", "recipes.find"})',
            'PHASE_4_TOOLS: frozenset[str] = frozenset({"workflows.get"})')
        out = self.lines(KERNEL_NEW, orch, BOX_NEW)
        self.assertEqual([line.split(":")[0] for line in out if line.startswith("FAIL")],
                         ["FAIL rule 2 orchestrator (kernel orch)"], out)

    def test_an_approval_setting_the_reader_refuses_fails_rule_4_only(self) -> None:
        api = KERNEL_NEW.replace('frozenset({"agents.lock", "workflows.get"})',
                                 'frozenset({"agents.lock", "workflows.get", "recipes.find"})')
        out = self.lines(api, KERNEL_NEW, BOX_NEW)
        self.assertEqual([line for line in out if line.startswith("FAIL")], [
            "FAIL rule 4 orchestrator (kernel orch): refuses the approval setting the api (kernel new) "
            "serves for recipes.find, not a draft tool there; every assistant run would end "
            "engine_spec_invalid"], out)

    def test_a_field_the_reader_does_not_declare_fails_rule_5_only(self) -> None:
        api = KERNEL_NEW.replace("    tool_settings: dict[str, object] = Field(default_factory=dict)\n",
                                 "    tool_settings: dict[str, object] = Field(default_factory=dict)\n"
                                 "    act_without_asking: object | None = None\n")
        out = self.lines(api, KERNEL_NEW, BOX_NEW)
        self.assertEqual([line.split(":")[0] for line in out if line.startswith("FAIL")],
                         ["FAIL rule 5 orchestrator (kernel orch)"], out)
        self.assertIn("act_without_asking", "".join(out))

    def test_a_box_missing_a_required_tool_fails_rule_3(self) -> None:
        out = self.lines(KERNEL_NEW, KERNEL_NEW, [t for t in BOX_NEW if t != "apis.describe"])
        self.assertIn("FAIL rule 3 api (kernel new): oaf/assistant X from box B lacks apis.describe, which "
                      "the api requires; every conversation would be platform.unavailable", out)


class BoxManifest(unittest.TestCase):
    def test_a_tool_without_a_schema_version_is_not_run(self) -> None:
        good = {"name": "oaf/assistant", "tools": [{"name": "agents.list", "schema_version": 1}]}
        self.assertEqual(cat.box_tools_from_manifest(good, "m"), {"agents.list"})
        bad = {"name": "oaf/assistant", "tools": [{"name": "agents.list"}]}
        with self.assertRaisesRegex(cat.NotRun, "integer schema_version"):
            cat.box_tools_from_manifest(bad, "m")


class EndToEnd(unittest.TestCase):
    """The command, on git repositories made here: a kernel with the old and the new m15 module and
    a box with the new manifest, and a copy of the real release.yaml pointed at them."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.kernel, cls.box = base / "kernel", base / "box"
        revs = []
        for repo in (cls.kernel, cls.box):
            repo.mkdir()
            git(repo, "init", "-q")
            git(repo, "config", "user.email", "t@example.invalid")
            git(repo, "config", "user.name", "t")
        for source in (KERNEL_OLD, KERNEL_NEW):
            path = cls.kernel / cat.M15
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source)
            git(cls.kernel, "add", cat.M15)
            git(cls.kernel, "commit", "-q", "-m", "k")
            revs.append(git(cls.kernel, "rev-parse", "HEAD"))
        cls.k_old, cls.k_new = revs
        manifest = cls.box / cat.BOX_MANIFEST
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"name": "oaf/assistant", "version": "0.6.0",
                                        "tools": [{"name": t, "schema_version": 1} for t in BOX_NEW]}))
        git(cls.box, "add", cat.BOX_MANIFEST)
        git(cls.box, "commit", "-q", "-m", "b")
        cls.b = git(cls.box, "rev-parse", "HEAD")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def release(self, orch_kernel: str) -> Path:
        text = (ROOT / "release.yaml").read_text()

        def piece(text: str, name: str, field: str, value: str) -> str:
            lines, inside, n = text.splitlines(keepends=True), False, 0
            for i, line in enumerate(lines):
                if re.fullmatch(r"  [a-z][a-z0-9-]*:\n", line):
                    inside = line == f"  {name}:\n"
                elif inside and line.startswith(f"    {field}: "):
                    lines[i], n = f"    {field}: {value}\n", n + 1
            self.assertEqual(n, 1, f"{n} {field} lines in piece {name}")
            return "".join(lines)

        text = piece(text, "api", "kernel", f"0.8.0+{self.k_new}")
        text = piece(text, "orchestrator", "kernel", f"0.8.0+{orch_kernel}")
        text = piece(text, "box", "commit", self.b)
        path = Path(self.tmp.name) / f"release-{orch_kernel[:7]}.yaml"
        path.write_text(text)
        return path

    def run_check(self, release: Path, *box: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "check_assistant_tools.py"), str(release),
                               str(self.kernel), *box], capture_output=True, text=True, timeout=60)

    def test_matching_pins_pass(self) -> None:
        r = self.run_check(self.release(self.k_new), "--box", str(self.box))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len([ln for ln in r.stdout.splitlines() if ln.startswith("PASS rule")]), 5, r.stdout)

    def test_the_3_dec_pair_fails(self) -> None:
        r = self.run_check(self.release(self.k_old), "--box", str(self.box))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, rf"(?m)^FAIL rule 1 orchestrator \(kernel {self.k_old[:7]}\): does not know 'recipes\.find'")

    def test_a_manifest_file_from_the_image_is_read_and_its_commit_checked(self) -> None:
        data = {"commit": self.b, "manifest": {"name": "oaf/assistant", "version": "0.6.0",
                                               "tools": [{"name": t, "schema_version": 1} for t in BOX_NEW]}}
        f = Path(self.tmp.name) / "box.json"
        f.write_text(json.dumps(data))
        r = self.run_check(self.release(self.k_old), "--box-manifest", str(f))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAIL rule 1 orchestrator", r.stdout)
        f.write_text(json.dumps({**data, "commit": "0" * 40}))
        r = self.run_check(self.release(self.k_old), "--box-manifest", str(f))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("NOT RUN the assistant tools check: --box-manifest was read from oaf-box 0000000", r.stdout)

    def test_an_unknown_kernel_commit_is_not_run(self) -> None:
        r = self.run_check(self.release("1" * 40), "--box", str(self.box))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("NOT RUN the assistant tools check: orchestrator's kernel 1111111", r.stdout)


if __name__ == "__main__":
    unittest.main()
