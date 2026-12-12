# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""`scripts/contracts/check_user_help.py` (P3-16). Run from the root:

    python3 -I -m unittest discover -s tests -v

The real tree must pass. Then each test copies docs/user and docs/help, plants one fault, and expects
the check that targets it to report it (`FAIL [<check>]`) and the script to exit 1. The UI half is
fed a small fixture shaped like oaf-ui's `src/shell/help.ts` and `src/shell/nav.ts`, because the
UI repository is not checked out in this repository's CI.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "contracts" / "check_user_help.py"

HELP_TS = '''const HELP_BASE = "https://github.com/OpenAgenticFramework/OpenAgenticFramework/blob/main/docs/help";
export function helpUrl(topic: HelpTopic): string {
  return `${HELP_BASE}/${topic}.md`;
}
'''
NAV_TS = '''export interface NavItem {
  id: "home" | "agents" | "workflows" | "runs" | "connections" | "templates" | "settings" | "buyers" | "health" | "telemetry" | "maintenance" | "run_limits" | "chat_notifications" | "trust_policy";
  path: string;
}
'''


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(CHECK), *args], capture_output=True, text=True, cwd=ROOT)


class RealTree(unittest.TestCase):
    def test_real_tree_passes_and_reads_something(self):
        r = run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        m = re.search(r"links: (\d+) files, (\d+) links, 0 problems", r.stdout)
        self.assertTrue(m, r.stdout)
        self.assertGreaterEqual(int(m.group(1)), 26)
        self.assertGreater(int(m.group(2)), 0)
        self.assertIn("pages: 18 pages, 0 problems", r.stdout)


class Planted(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="user-help-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        for d in ("docs/user", "docs/help"):
            shutil.copytree(ROOT / d, self.tmp / d)
        ui = self.tmp / "ui" / "src" / "shell"
        ui.mkdir(parents=True)
        (ui / "help.ts").write_text(HELP_TS)
        (ui / "nav.ts").write_text(NAV_TS)
        (ui.parent / "Home.tsx").write_text('helpHref={helpUrl("home")}\n')

    def p(self, rel: str) -> Path:
        return self.tmp / rel

    def edit(self, rel: str, old: str, new: str) -> None:
        f = self.p(rel)
        text = f.read_text()
        self.assertIn(old, text, f"plant target not in {rel}")
        f.write_text(text.replace(old, new, 1))

    def expect(self, check: str, *extra: str) -> str:
        r = run("--root", str(self.tmp), *extra)
        fails = [l for l in r.stdout.splitlines() if l.startswith(f"FAIL [{check}]")]
        self.assertTrue(fails, f"no FAIL [{check}] in:\n{r.stdout}{r.stderr}")
        self.assertEqual(r.returncode, 1)
        return "\n".join(fails)

    def test_copy_passes_before_planting(self):
        r = run("--root", str(self.tmp), "--ui", str(self.tmp / "ui"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_spanish_twin(self):
        self.p("docs/user/es/tests.md").unlink()
        self.assertIn("es/tests.md is missing", self.expect("pages"))

    def test_page_in_one_language_only(self):
        self.p("docs/user/en/extra.md").write_text("# Extra\n\n## What you can do here\n\n## Limits\n")
        self.assertIn("extra.md is in only one language", self.expect("pages"))

    def test_empty_folder_fails(self):
        for lang in ("en", "es"):
            shutil.rmtree(self.p(f"docs/user/{lang}"))
        self.assertIn("no pages read", self.expect("pages"))

    def test_missing_limits_section(self):
        self.edit("docs/user/es/agents.md", "## Límites", "## Topes")
        self.assertIn("es/agents.md has no '## Límites'", self.expect("sections"))

    def test_missing_what_you_can_do_section(self):
        self.edit("docs/user/en/connections.md", "## What you can do here", "## Overview")
        self.assertIn("en/connections.md", self.expect("sections"))

    def test_broken_file_link(self):
        self.edit("docs/user/en/agents.md", "(tests.md)", "(testing.md)")
        self.assertIn("testing.md: no such file", self.expect("links"))

    def test_broken_anchor(self):
        self.edit("docs/help/agents.md", "#build-an-agent-with-the-assistant", "#build-it")
        self.assertIn("no heading with that anchor", self.expect("links"))

    def test_spanish_anchor_with_accent_resolves_and_its_loss_is_caught(self):
        # agents.md#límites is linked from es/workspace.md; renaming the heading must break it.
        self.edit("docs/user/es/agents.md", "## Límites", "## Limites\n\n## Límites del agente")
        out = self.expect("links")
        self.assertIn("agents.md#límites", out)

    def test_forbidden_word(self):
        self.edit("docs/user/en/workspace.md", "A workspace holds", "A tenant holds")
        self.assertIn("uses 'tenant'", self.expect("words"))

    def test_forbidden_word_in_spanish(self):
        self.edit("docs/user/es/workspace.md", "Un espacio de trabajo reúne", "Un inquilino reúne")
        self.assertIn("uses 'inquilino'", self.expect("words"))

    def test_help_topic_page_missing(self):
        self.p("docs/help/agents.md").unlink()
        self.assertIn("docs/help/agents.md is missing", self.expect("topics"))

    def test_help_topic_page_misses_a_language(self):
        self.edit("docs/help/connections.md", "- [Conexiones](../user/es/connections.md)\n", "")
        self.assertIn("does not link ../user/es/connections.md", self.expect("topics"))

    def test_runs_help_page_missing(self):
        # The screens' Read more link for Runs is this file; without it the link is broken again.
        self.p("docs/help/runs.md").unlink()
        self.assertIn("docs/help/runs.md is missing", self.expect("topics"))

    def test_buyers_page_missing_a_language(self):
        self.p("docs/user/es/buyers.md").unlink()
        self.assertIn("es/buyers.md is missing", self.expect("pages"))

    def test_templates_help_page_misses_a_language(self):
        # Every Spanish link has to go: the check reads a link's path, so a deep link to a
        # heading of the same page also satisfies "this topic links its Spanish page".
        page = self.p("docs/help/templates.md")
        lines = page.read_text().splitlines(keepends=True)
        left = [line for line in lines if "(../user/es/templates.md" not in line]
        self.assertLess(len(left), len(lines))
        page.write_text("".join(left))
        self.assertIn("does not link ../user/es/templates.md", self.expect("topics"))

    def test_unknown_help_page(self):
        self.p("docs/help/stray.md").write_text("# Stray\n")
        self.assertIn("stray.md is not a help topic", self.expect("topics"))

    def test_ui_new_navigation_id_without_page_or_deferral(self):
        self.edit("ui/src/shell/nav.ts", '"home" |', '"home" | "marketplace" |')
        self.assertIn("'marketplace'", self.expect("ui", "--ui", str(self.tmp / "ui")))

    def test_ui_literal_help_topic_not_covered(self):
        (self.tmp / "ui" / "src" / "Other.tsx").write_text('helpUrl("nowhere")\n')
        self.assertIn("'nowhere'", self.expect("ui", "--ui", str(self.tmp / "ui")))

    def test_ui_help_base_moved(self):
        self.edit("ui/src/shell/help.ts", "/docs/help", "/docs/user")
        self.assertIn("HELP_BASE", self.expect("ui", "--ui", str(self.tmp / "ui")))

    def test_ui_topic_dropped_from_navigation(self):
        self.edit("ui/src/shell/nav.ts", '| "connections" ', "")
        self.assertIn("'connections' is not a navigation id", self.expect("ui", "--ui", str(self.tmp / "ui")))

    def test_ui_unreadable_fails_closed(self):
        self.assertIn("cannot be read", self.expect("ui", "--ui", str(self.tmp / "no-such-ui")))


if __name__ == "__main__":
    unittest.main()
