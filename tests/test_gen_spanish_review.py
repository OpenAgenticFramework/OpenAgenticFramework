# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""scripts/gen_spanish_review.py: the Spanish review sheet for a release (not published).

What these tests prove:

- **inclusion is measured, not listed**: a key is on the sheet when it is new since the baseline or
  its English or Spanish changed, and not when both are unchanged; the developer-only `dev.` pages
  stay off; a key the grouping table does not know still appears (in "Shared or not yet grouped");
- the longest prefix decides a key's section;
- **answers survive a regeneration** only while the row's English and Spanish are unchanged, and a
  cell with a pipe or a line break round-trips through the table;
- `_SUMMARIES` is read from notify.py as a literal, and a missing one is an error, not an empty table;
- end to end through real git repositories: the sheet reads files at the ref, not the working tree,
  names the commits it read, and a missing file is an error.

What they do NOT prove: that the sheet committed in this repository is current. That needs oaf-ui and
oaf-api checkouts, which CI here does not have; `--check` is run by hand (see the sheet).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gen = _load("gen_spanish_review")

NOTIFY = '''
_SUMMARIES: dict[str, dict[str, str]] = {
    "en": {"tool_approval": "A run asks: {subject}", "": "Waiting: {subject}"},
    "es": {"tool_approval": "Una ejecución pide: {subject}", "": "Espera: {subject}"},
}
'''
TEMPLATE = {"en": "Subject: Hi\n\n{summary}\n{link}\n", "es": "Subject: Hola\n\n{summary}\n{link}\n"}
SHAS = {"ui": "aaaaaaa", "api": "bbbbbbb", "baseline": "ccccccc"}


def cats(en: dict, es: dict) -> dict:
    return {"en": gen.flatten(en), "es": gen.flatten(es)}


BASE = cats(
    {"agents": {"same": "Same", "en_changed": "Old", "es_changed": "Kept"}, "nav": {"home": "Home"}},
    {"agents": {"same": "Igual", "en_changed": "Viejo", "es_changed": "Antes"}, "nav": {"home": "Inicio"}},
)
CURRENT = cats(
    {
        "agents": {"same": "Same", "en_changed": "New", "es_changed": "Kept", "added": "Added"},
        "nav": {"home": "Home"},
        "workflows": {"list": {"title": "Workflows"}},
        "dev": {"canvas": {"title": "Canvas"}},
        "mystery": {"thing": "Pipe | and\nbreak", "lang": "English"},
    },
    {
        "agents": {"same": "Igual", "en_changed": "Viejo", "es_changed": "Después", "added": "Agregado"},
        "nav": {"home": "Inicio"},
        "workflows": {"list": {"title": "Flujos de trabajo"}},
        "dev": {"canvas": {"title": "Lienzo"}},
        "mystery": {"thing": "Barra | y\nsalto", "lang": "Inglés"},
    },
)


class Inclusion(unittest.TestCase):
    def test_new_or_changed_keys_only(self):
        self.assertEqual(
            gen.unreviewed(CURRENT, BASE),
            ["agents.added", "agents.en_changed", "agents.es_changed", "mystery.lang", "mystery.thing",
             "workflows.list.title"],
        )

    def test_unknown_namespace_is_shown_not_dropped(self):
        self.assertEqual(gen.section_of("mystery.thing"), gen.SHARED)
        sheet = gen.render(CURRENT, BASE, TEMPLATE, gen.summaries(NOTIFY), SHAS)
        self.assertIn("`mystery.thing`", sheet)
        self.assertNotIn("`dev.canvas.title`", sheet)
        self.assertNotIn("`agents.same`", sheet)

    def test_longest_prefix_wins(self):
        self.assertEqual(gen.section_of("assistant.chat.empty"), gen.PHASE3)
        self.assertEqual(gen.section_of("assistant.workflow_builder.title"), gen.PHASE4)
        # a prefix matches whole segments only
        self.assertEqual(gen.section_of("agentsx.title"), gen.SHARED)

    def test_counts_in_the_header_line(self):
        sheet = gen.render(CURRENT, BASE, TEMPLATE, gen.summaries(NOTIFY), SHAS)
        self.assertIn("**6 strings**", sheet)
        self.assertIn("3 in Phase 3, 1 in Phase 4, 2 in Shared or not yet grouped", sheet)
        self.assertIn("oaf-ui `aaaaaaa` and oaf-api `bbbbbbb`. Baseline: oaf-ui `ccccccc`", sheet)


class Answers(unittest.TestCase):
    def render(self, current, answers=None):
        return gen.render(current, BASE, TEMPLATE, gen.summaries(NOTIFY), SHAS, answers=answers)

    def fill(self, sheet: str, key: str, ok: str, fix: str) -> str:
        lines = []
        for line in sheet.splitlines():
            if line.endswith(f"| `{key}` |"):
                en, es, _, _, k = gen._split_row(line)
                line = f"| {en} | {es} | {ok} | {fix} | {k} |"
            lines.append(line)
        return "\n".join(lines)

    def test_answer_kept_when_text_unchanged(self):
        sheet = self.fill(self.render(CURRENT), "mystery.thing", "OK", "Barra \\| mejor")
        again = self.render(CURRENT, gen.parse_answers(sheet))
        self.assertEqual(gen.parse_answers(again)["mystery.thing"][2:], ("OK", "Barra \\| mejor"))

    def test_a_string_that_reads_english_keeps_its_answer(self):
        sheet = self.fill(self.render(CURRENT), "mystery.lang", "OK", "")
        again = self.render(CURRENT, gen.parse_answers(sheet))
        self.assertEqual(gen.parse_answers(again)["mystery.lang"][2], "OK")

    # "OK all" in a table's first row passes the whole table (the sheet's instruction 3).
    def ok_all_sheet(self) -> str:
        sheet = self.render(CURRENT)
        sheet = self.fill(sheet, "agents.added", "OK all", "")  # first row of the `agents` table
        sheet = self.fill(sheet, "agents.es_changed", "OK", "")
        return self.fill(sheet, "mystery.lang", "OK all", "")  # first row of the `mystery` table

    def test_ok_all_kept_while_the_table_is_unchanged(self):
        again = gen.parse_answers(self.render(CURRENT, gen.parse_answers(self.ok_all_sheet())))
        self.assertEqual(again["agents.added"][2], "OK all")
        self.assertEqual(again["mystery.lang"][2], "OK all")

    def test_ok_all_cleared_when_another_row_of_its_table_changed(self):
        changed = json.loads(json.dumps(CURRENT))
        changed["es"]["agents.en_changed"] = "Viejo, corregido"
        again = gen.parse_answers(self.render(changed, gen.parse_answers(self.ok_all_sheet())))
        self.assertEqual(again["agents.added"][2], "")
        # a row-level OK on an unchanged row is not a table answer and stays
        self.assertEqual(again["agents.es_changed"][2], "OK")
        # another table is not affected
        self.assertEqual(again["mystery.lang"][2], "OK all")

    def test_ok_all_cleared_when_a_row_is_added_to_its_table(self):
        added = json.loads(json.dumps(CURRENT))
        added["en"]["agents.zz_new"], added["es"]["agents.zz_new"] = "New one", "Nuevo"
        again = gen.parse_answers(self.render(added, gen.parse_answers(self.ok_all_sheet())))
        self.assertEqual(again["agents.added"][2], "")
        self.assertEqual(again["mystery.lang"][2], "OK all")

    def test_answer_emptied_when_spanish_changed(self):
        sheet = self.fill(self.render(CURRENT), "agents.added", "OK", "")
        changed = json.loads(json.dumps(CURRENT))
        changed["es"]["agents.added"] = "Añadido"
        again = self.render(changed, gen.parse_answers(sheet))
        self.assertEqual(gen.parse_answers(again)["agents.added"][2:], ("", ""))

    def test_email_answer_tied_to_template_text(self):
        sheet = self.fill(self.render(CURRENT), "pending_action.txt", "OK", "")
        kept = self.render(CURRENT, gen.parse_answers(sheet))
        self.assertEqual(gen.parse_answers(kept)["pending_action.txt"][2], "OK")
        other = dict(TEMPLATE, es="Subject: Hola otra vez\n")
        moved = gen.render(CURRENT, BASE, other, gen.summaries(NOTIFY), SHAS, answers=gen.parse_answers(sheet))
        self.assertEqual(gen.parse_answers(moved)["pending_action.txt"][2], "")

    def test_pipe_and_break_round_trip(self):
        row = gen.parse_answers(self.render(CURRENT))["mystery.thing"]
        self.assertEqual(row[0], "Pipe \\| and<br>break")
        self.assertEqual(row[1], "Barra \\| y<br>salto")

    def test_missing_spanish_is_marked(self):
        current = json.loads(json.dumps(CURRENT))
        del current["es"]["agents.added"]
        self.assertIn("| Added | **(missing)** |", self.render(current))


class Sources(unittest.TestCase):
    def test_summaries_read_as_literal(self):
        self.assertEqual(gen.summaries(NOTIFY)["es"][""], "Espera: {subject}")

    def test_missing_summaries_is_an_error(self):
        with self.assertRaises(gen.SourceError):
            gen.summaries("X = 1\n")

    def test_lazy_catalogue_needs_both_halves(self):
        with self.assertRaises(gen.SourceError):
            gen.catalogues(("{}", "{}"), [json.dumps({"en": {"a": "b"}})])

    def test_splice_needs_both_markers(self):
        with self.assertRaises(gen.SourceError):
            gen.splice("no markers here", "block")
        sheet = f"head\n{gen.BEGIN}\nold\n{gen.END}\ntail"
        self.assertEqual(gen.splice(sheet, "NEW"), "head\nNEW\ntail")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", "c")
    return _git(repo, "rev-parse", "--short=7", "HEAD")


class EndToEnd(unittest.TestCase):
    def test_reads_the_ref_not_the_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            ui, api = Path(tmp) / "ui", Path(tmp) / "api"
            for repo in (ui, api):
                repo.mkdir()
                _git(repo, "init", "-q")
            base = _commit(ui, {
                "src/i18n/en.json": json.dumps({"nav": {"home": "Home"}}),
                "src/i18n/es.json": json.dumps({"nav": {"home": "Inicio"}}),
                "src/i18n/lazy/keep.json": json.dumps({"en": {}, "es": {}}),
            })
            head = _commit(ui, {
                "src/i18n/en.json": json.dumps({"nav": {"home": "Home"}, "agents": {"title": "Agents"}}),
                "src/i18n/es.json": json.dumps({"nav": {"home": "Inicio"}, "agents": {"title": "Agentes"}}),
                "src/i18n/lazy/io.json": json.dumps({"en": {"apis": {"add": "Add"}}, "es": {"apis": {"add": "Agregar"}}}),
            })
            api_head = _commit(api, {
                "src/oaf_api/m13_observability/templates/en/pending_action.txt": TEMPLATE["en"],
                "src/oaf_api/m13_observability/templates/es/pending_action.txt": TEMPLATE["es"],
                "src/oaf_api/m13_observability/notify.py": NOTIFY,
            })
            # An uncommitted edit must not reach the sheet.
            (ui / "src/i18n/es.json").write_text(json.dumps({"agents": {"title": "SUCIO"}}), encoding="utf-8")

            sheet = gen.render(*gen.load(ui, api, "HEAD", baseline=base))
            self.assertIn(f"oaf-ui `{head}` and oaf-api `{api_head}`. Baseline: oaf-ui `{base}`", sheet)
            self.assertIn("| Agents | Agentes |", sheet)
            self.assertIn("| Add | Agregar |", sheet)
            self.assertNotIn("SUCIO", sheet)
            self.assertNotIn("`nav.home`", sheet)
            self.assertIn("| A run asks: {subject} | Una ejecución pide: {subject} |", sheet)

            with self.assertRaises(gen.SourceError):
                gen.load(ui, Path(tmp) / "nowhere", "HEAD", baseline=base)


if __name__ == "__main__":
    unittest.main()
