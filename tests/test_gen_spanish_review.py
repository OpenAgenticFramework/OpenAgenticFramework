# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""scripts/gen_spanish_review.py: the Spanish review sheet for a release (not published).

What these tests prove:

- **inclusion is measured, not listed**: a key is on the sheet when it is new since the baseline or
  its English or Spanish changed, and not when both are unchanged; the developer-only `dev.` pages
  stay off; a key the grouping table does not know still appears (in "Shared or not yet grouped");
- **both catalogues are walked**: a key present or changed in Spanish alone is on the sheet, with its
  missing English marked, and a key absent from a language at the baseline and now is unchanged;
- the longest prefix decides a key's section;
- **answers survive a regeneration** only while the row's English and Spanish are unchanged, and a
  cell with a pipe or a line break round-trips through the table;
- **a table-level "OK all" belongs to the table**, in that table's own first row, and empties when
  any row of it changes, is added (wherever it sorts) or is taken away, leaving other tables alone;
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


def fill(sheet: str, key: str, ok: str, fix: str) -> str:
    """The sheet with one row's OK? and Fix cells answered, as a reviewer would type them."""
    lines = []
    for line in sheet.splitlines():
        if line.endswith(f"| `{key}` |"):
            en, es, _, _, k = gen._split_row(line)
            line = f"| {en} | {es} | {ok} | {fix} | {k} |"
        lines.append(line)
    return "\n".join(lines)


class Answers(unittest.TestCase):
    def render(self, current, answers=None):
        return gen.render(current, BASE, TEMPLATE, gen.summaries(NOTIFY), SHAS, answers=answers)

    def fill(self, sheet: str, key: str, ok: str, fix: str) -> str:
        return fill(sheet, key, ok, fix)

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


# Catalogues where the only strings are Spanish: the sheet must still see them (#47). A key with no
# English at all is on the sheet, and so is one whose Spanish alone moved since the baseline.
ES_ONLY_BASE = cats(
    {"nav": {"home": "Home"}},
    {"nav": {"home": "Inicio"}, "agents": {"solo": "Solo, antes"}, "agents_kept": {"quiet": "Quieto"}},
)
ES_ONLY_CURRENT = cats(
    {"nav": {"home": "Home"}},
    {"nav": {"home": "Inicio"}, "agents": {"solo": "Solo, ahora"}, "agents_kept": {"quiet": "Quieto"},
     "mystery": {"nuevo": "Nuevo"}},
)


class EitherLanguage(unittest.TestCase):
    """A key present or changed in either language reaches the sheet (#47)."""

    def test_spanish_only_keys_are_walked(self):
        self.assertEqual(gen.unreviewed(ES_ONLY_CURRENT, ES_ONLY_BASE), ["agents.solo", "mystery.nuevo"])

    def test_spanish_only_key_is_shown_with_its_english_marked_missing(self):
        sheet = gen.render(ES_ONLY_CURRENT, ES_ONLY_BASE, TEMPLATE, gen.summaries(NOTIFY), SHAS)
        self.assertIn("| **(missing)** | Solo, ahora |", sheet)
        self.assertIn("`mystery.nuevo`", sheet)
        # unchanged in both languages, so nobody has to read it again
        self.assertNotIn("`agents_kept.quiet`", sheet)
        self.assertNotIn("`nav.home`", sheet)

    def test_a_key_whose_spanish_went_missing_is_shown_again(self):
        current = json.loads(json.dumps(CURRENT))
        del current["es"]["agents.same"]
        self.assertIn("agents.same", gen.unreviewed(current, BASE))

    def test_counts_cover_both_languages(self):
        sheet = gen.render(ES_ONLY_CURRENT, ES_ONLY_BASE, TEMPLATE, gen.summaries(NOTIFY), SHAS)
        self.assertIn("**2 strings**", sheet)


class TableApproval(unittest.TestCase):
    """A table-level "OK all" belongs to the table, not to whichever key sorts first (#47)."""

    AGENTS = "table:phase3/agents"
    MYSTERY = "table:shared/mystery"

    def render(self, current, answers=None):
        return gen.render(current, BASE, TEMPLATE, gen.summaries(NOTIFY), SHAS, answers=answers)

    def ok_all_sheet(self) -> str:
        sheet = self.render(CURRENT)
        sheet = fill(sheet, self.AGENTS, "OK all", "")
        sheet = fill(sheet, "agents.es_changed", "OK", "")
        return fill(sheet, self.MYSTERY, "OK all", "")

    def answers_after(self, current) -> dict:
        return gen.parse_answers(self.render(current, gen.parse_answers(self.ok_all_sheet())))

    def test_every_table_carries_its_own_approval_row_first(self):
        lines = self.render(CURRENT).splitlines()
        head = lines.index("### `agents`")
        # heading, blank, the two header lines, then the approval row
        self.assertTrue(lines[head + 4].endswith(f"| `{self.AGENTS}` |"), lines[head + 4])
        self.assertIn(f"| `{self.MYSTERY}` |", "\n".join(lines))
        # it is not a translatable string, so it is not one of the keys being reviewed
        self.assertNotIn(self.AGENTS, gen.unreviewed(CURRENT, BASE))

    def test_approval_kept_while_every_row_of_the_table_is_unchanged(self):
        again = self.answers_after(CURRENT)
        self.assertEqual(again[self.AGENTS][2], "OK all")
        self.assertEqual(again[self.MYSTERY][2], "OK all")

    def test_approval_cleared_when_a_row_of_its_table_changed(self):
        changed = json.loads(json.dumps(CURRENT))
        changed["es"]["agents.en_changed"] = "Viejo, corregido"
        again = self.answers_after(changed)
        self.assertEqual(again[self.AGENTS][2], "")
        # a row-level answer on a row that did not change is not a table answer and stays
        self.assertEqual(again["agents.es_changed"][2], "OK")
        # a different table is not touched
        self.assertEqual(again[self.MYSTERY][2], "OK all")

    def test_approval_cleared_when_only_the_english_of_a_later_row_changed(self):
        """Both halves of the stamp cover every row, not just the row that sorts first."""
        changed = json.loads(json.dumps(CURRENT))
        changed["en"]["agents.en_changed"] = "New, reworded"  # the second row of the table
        again = self.answers_after(changed)
        self.assertEqual(again[self.AGENTS][2], "")
        self.assertEqual(again[self.MYSTERY][2], "OK all")

    def test_approval_cleared_when_a_row_is_added_to_its_table(self):
        for name in ("aaa_first", "zz_last"):  # before and after every key already in the table
            with self.subTest(name=name):
                added = json.loads(json.dumps(CURRENT))
                added["en"][f"agents.{name}"] = "New one"
                added["es"][f"agents.{name}"] = "Nuevo"
                again = self.answers_after(added)
                self.assertEqual(again[self.AGENTS][2], "")
                self.assertEqual(again[self.MYSTERY][2], "OK all")

    def test_approval_cleared_when_a_row_is_renamed_under_the_same_text(self):
        """The stamp covers each row's key, so swapping which key carries a string clears it.

        `mystery.idiom` takes `mystery.lang`'s place in the table's reading order and both of its
        strings, so the table reads identically: only the key column moved.
        """
        renamed = json.loads(json.dumps(CURRENT))
        for lang, text in (("en", "English"), ("es", "Inglés")):
            del renamed[lang]["mystery.lang"]
            renamed[lang]["mystery.idiom"] = text
        again = self.answers_after(renamed)
        self.assertEqual(again[self.MYSTERY][2], "")
        self.assertEqual(again[self.AGENTS][2], "OK all")

    def test_a_new_first_row_cannot_inherit_the_approval(self):
        added = json.loads(json.dumps(CURRENT))
        added["en"]["agents.aaa_first"] = "New one"
        added["es"]["agents.aaa_first"] = "Nuevo"
        again = self.answers_after(added)
        # The new key sorts before every other row of its table, which is where the
        # approval used to be stored. Its own answer is empty whether or not the
        # approval moved, so assert the approval row itself cleared, and that the
        # table nobody touched kept its own.
        self.assertEqual(again["agents.aaa_first"][2], "")
        self.assertEqual(again[self.AGENTS][2], "")
        self.assertEqual(again[self.MYSTERY][2], "OK all")

    def test_approval_cleared_when_a_row_leaves_its_table(self):
        gone = json.loads(json.dumps(CURRENT))
        gone["en"]["agents.en_changed"] = BASE["en"]["agents.en_changed"]  # back to the signed text
        again = self.answers_after(gone)
        self.assertNotIn("agents.en_changed", again)
        self.assertEqual(again[self.AGENTS][2], "")


if __name__ == "__main__":
    unittest.main()
