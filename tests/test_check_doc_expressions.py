# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for scripts/check_doc_expressions.py (Phase 4 Task 13). Run from the repository root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

These cover what the script itself decides: reading a block, refusing one it cannot read, the Liquid
wrapper, the English/Spanish twins, and comparing a result with what a page claims. They do **not**
cover the expression semantics, and must not: those belong to the real library, and the check's whole
purpose is to put the documentation in front of it. That half is proven by running the script with a
kernel checkout -- locally and in the `doc-expressions` CI job -- not here.

`oaf_kernel` is deliberately absent from this repository's environment, so `main` here always takes
the NOT RUN path. The test for that is the point: a check that cannot see must never report success.
"""

import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
_spec = importlib.util.spec_from_file_location(
    "check_doc_expressions", SCRIPTS / "check_doc_expressions.py"
)
chk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chk)

RAW_OPEN = "<!-- {% raw %} -->"
RAW_CLOSE = "<!-- {% endraw %} -->"


def page(*blocks: str, wrapped: bool = True) -> str:
    body = "\n\n".join(blocks)
    if wrapped:
        return f"# Title\n{RAW_OPEN}\n\n{body}\n\n{RAW_CLOSE}\n"
    return f"# Title\n\n{body}\n"


def block(body: str, tag: str = "expression") -> str:
    return f"```oaf-{tag}\n{body}\n```"


EXAMPLE = block('item: {"id": 42}\nexpr: "Order {{ item.id }}"\ntext: "Order 42"')


class ReadingABlock(unittest.TestCase):
    def test_keys_are_json_values(self):
        keys = chk.parse_block('item: {"id": 42}\nexpr: "x"\nvalue: [1, 2.5, null, true]')
        self.assertEqual(keys["item"], {"id": 42})
        self.assertEqual(keys["expr"], "x")
        self.assertEqual(keys["value"], [1, 2.5, None, True])

    def test_comments_and_blank_lines_are_ignored(self):
        keys = chk.parse_block('# why this example exists\n\nexpr: "x"\nvalue: 1')
        self.assertEqual(keys, {"expr": "x", "value": 1})

    def test_a_line_that_is_not_a_key_fails(self):
        with self.assertRaises(chk.BlockError):
            chk.parse_block("just some prose")

    def test_a_value_that_is_not_json_fails(self):
        with self.assertRaises(chk.BlockError):
            chk.parse_block("expr: Order {{ item.id }}")

    def test_a_key_given_twice_fails(self):
        with self.assertRaises(chk.BlockError):
            chk.parse_block('expr: "x"\nexpr: "y"')

    def test_a_mistyped_key_fails_rather_than_being_ignored(self):
        with self.assertRaises(chk.BlockError) as caught:
            chk.check_expression_keys({"expr": "x", "valeu": 1})
        self.assertIn("valeu", str(caught.exception))

    def test_exactly_one_expectation(self):
        for keys in ({"expr": "x"}, {"expr": "x", "value": 1, "error": "e"}):
            with self.assertRaises(chk.BlockError):
                chk.check_expression_keys(keys)

    def test_text_needs_a_hole_and_value_refuses_one(self):
        with self.assertRaises(chk.BlockError):
            chk.check_expression_keys({"expr": "item.id", "text": "42"})
        with self.assertRaises(chk.BlockError):
            chk.check_expression_keys({"expr": "{{ item.id }}", "value": "42"})
        chk.check_expression_keys({"expr": "{{ item.id }}", "text": "42"})
        chk.check_expression_keys({"expr": "item.id", "value": 42})

    def test_a_scope_block_sets_the_default_for_later_blocks(self):
        text = page(
            block('item: {"id": 7}', tag="scope"),
            block('expr: "{{ item.id }}"\ntext: "7"'),
            block('item: {"id": 8}\nexpr: "{{ item.id }}"\ntext: "8"'),
        )
        examples, problems = chk.read_page(Path("p.md"), text)
        self.assertEqual(problems, [])
        self.assertEqual([e.keys["item"] for e in examples], [{"id": 7}, {"id": 8}])

    def test_a_scope_block_takes_no_expectation(self):
        text = page(block('expr: "x"\nvalue: 1', tag="scope"))
        _, problems = chk.read_page(Path("p.md"), text)
        self.assertEqual(len(problems), 1)
        self.assertIn("scope block", problems[0])

    def test_a_block_problem_names_its_line(self):
        text = page(block("nonsense"))
        _, problems = chk.read_page(Path("p.md"), text)
        self.assertEqual(len(problems), 1)
        self.assertIn("p.md:4", problems[0])


class FencesThisCheckMustNotMiss(unittest.TestCase):
    """Every way CommonMark lets a fence be written. A block this check cannot read is an example
    nobody checks, on a page that still exits 0 -- the one failure mode a documentation check is
    useless with, so each form is pinned here."""

    def read(self, body: str):
        text = page(body)
        return chk.read_page(Path("p.md"), text)

    def test_three_backticks_at_the_margin(self):
        examples, problems = self.read(EXAMPLE)
        self.assertEqual(problems, [])
        self.assertEqual(len(examples), 1)

    def test_up_to_three_spaces_of_indentation(self):
        for spaces in ("", " ", "  ", "   "):
            indented = "\n".join(spaces + line for line in EXAMPLE.splitlines())
            examples, problems = self.read(indented)
            self.assertEqual(problems, [], f"{len(spaces)} spaces")
            self.assertEqual(len(examples), 1, f"{len(spaces)} spaces")

    def test_four_or_more_backticks(self):
        for ticks in ("````", "`````"):
            examples, problems = self.read(EXAMPLE.replace("```", ticks))
            self.assertEqual(problems, [], ticks)
            self.assertEqual(len(examples), 1, ticks)

    def test_tildes(self):
        examples, problems = self.read(EXAMPLE.replace("```", "~~~"))
        self.assertEqual(problems, [])
        self.assertEqual(len(examples), 1)

    def test_an_opener_whose_block_cannot_be_read_is_loud(self):
        """An opening fence with no close: the example is unreadable, so say so, never skip it."""
        examples, problems = self.read("```oaf-expression\nexpr: \"x\"\nvalue: 1")
        self.assertEqual(examples, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("[fence]", problems[0])
        self.assertIn("never have been evaluated", problems[0])

    def test_a_prose_mention_is_not_a_fence(self):
        """`docs/builders/README.md` names the block in prose; that must not be a finding."""
        text = "# T\n\nA fenced `oaf-expression` block carries the expression.\n"
        examples, problems = chk.read_page(Path("p.md"), text)
        self.assertEqual((examples, problems), ([], []))


class TheLiquidWrapper(unittest.TestCase):
    def test_a_hole_outside_a_raw_region_is_caught(self):
        problems = chk.liquid_problems(Path("p.md"), page(EXAMPLE, wrapped=False))
        self.assertEqual(len(problems), 1)
        self.assertIn("[liquid]", problems[0])

    def test_a_hole_inside_a_raw_region_is_fine(self):
        self.assertEqual(chk.liquid_problems(Path("p.md"), page(EXAMPLE)), [])

    def test_a_hole_after_the_region_closes_is_caught(self):
        text = f"# T\n{RAW_OPEN}\n\nx\n\n{RAW_CLOSE}\n\n{EXAMPLE}\n"
        self.assertEqual(len(chk.liquid_problems(Path("p.md"), text)), 1)

    def test_a_region_that_never_closes_is_caught(self):
        text = f"# T\n{RAW_OPEN}\n\n{EXAMPLE}\n"
        problems = chk.liquid_problems(Path("p.md"), text)
        self.assertEqual(len(problems), 1)
        self.assertIn("never closes", problems[0])

    def test_a_page_with_no_holes_needs_no_wrapper(self):
        self.assertEqual(chk.liquid_problems(Path("p.md"), "# T\n\nprose only.\n"), [])


class TheTwins(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "es").mkdir()
        self.addCleanup(self.dir.cleanup)

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def pages(self, *names: str) -> dict:
        out = {}
        for name in names:
            path = self.root / name
            examples, _ = chk.read_page(path, path.read_text(encoding="utf-8"))
            out[path] = examples
        return out

    def test_the_same_examples_in_both_languages_pass(self):
        self.write("a.md", page(EXAMPLE))
        self.write("es/a.md", page("Prosa distinta.", EXAMPLE))
        self.assertEqual(chk.twin_problems(self.pages("a.md", "es/a.md"), self.root), [])

    def test_a_missing_spanish_page_is_caught(self):
        self.write("a.md", page(EXAMPLE))
        problems = chk.twin_problems(self.pages("a.md"), self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("es/a.md is missing", problems[0])

    def test_an_example_that_drifted_is_caught_and_shown(self):
        self.write("a.md", page(EXAMPLE))
        self.write(
            "es/a.md", page(block('item: {"id": 43}\nexpr: "Order {{ item.id }}"\ntext: "Order 43"'))
        )
        problems = chk.twin_problems(self.pages("a.md", "es/a.md"), self.root)
        self.assertTrue(problems[0].startswith("FAIL [twins]"))
        self.assertIn("first difference at example 1", problems[1])

    def test_an_extra_spanish_example_is_caught(self):
        self.write("a.md", page(EXAMPLE))
        self.write("es/a.md", page(EXAMPLE, EXAMPLE))
        problems = chk.twin_problems(self.pages("a.md", "es/a.md"), self.root)
        self.assertIn("1 here, 2 there", problems[0])

    def test_a_spanish_page_with_no_english_twin_is_caught(self):
        self.write("es/orphan.md", page(EXAMPLE))
        problems = chk.twin_problems(self.pages("es/orphan.md"), self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("no English page", problems[0])


class _FakeError(Exception):
    """Stands in for ExpressionError: carries a code, nothing else."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _FakeLibraryModule:
    """The smallest thing `evaluate` can be driven against: it answers with what it was given.

    This proves the comparison, not the language. A value or an error here is whatever the test
    asked for, so nothing in this class can make a wrong expectation pass.
    """

    ExpressionError = _FakeError

    class _Bounds:
        def __init__(self, **fields):
            self.fields = fields

        def model_dump(self):
            return dict(self.fields)

    DEFAULT_BOUNDS = _Bounds(max_length=4096)
    Bounds = _Bounds

    @staticmethod
    def RunScope(**fields):
        return fields

    @staticmethod
    def Scope(**fields):
        return fields


class _FakeLibrary:
    def __init__(self, answer=None, raises=None):
        self.answer, self.raises = answer, raises

    def parse(self, text, bounds):
        return text

    def evaluate(self, parsed, scope, bounds, item_index=0):
        if self.raises is not None:
            raise self.raises
        return self.answer


class ComparingTheAnswer(unittest.TestCase):
    def check(self, library, keys):
        return chk.evaluate(library, _FakeLibraryModule, chk.Example(Path("p.md"), 1, keys))

    def test_the_expected_value_passes(self):
        self.assertIsNone(self.check(_FakeLibrary(answer=6.0), {"expr": "x", "value": 6.0}))

    def test_a_different_value_fails(self):
        wrong = self.check(_FakeLibrary(answer=7.0), {"expr": "x", "value": 6.0})
        self.assertIn("7.0", wrong)

    def test_a_whole_number_is_not_a_decimal_one(self):
        """6 and 6.0 are equal in Python; the documentation must still say which it is."""
        wrong = self.check(_FakeLibrary(answer=6.0), {"expr": "x", "value": 6})
        self.assertIsNotNone(wrong)
        self.assertIn("float", wrong)

    def test_true_is_not_one(self):
        wrong = self.check(_FakeLibrary(answer=True), {"expr": "x", "value": 1})
        self.assertIsNotNone(wrong)

    def test_a_type_one_level_down_is_not_ignored(self):
        """`{"x": True}` claimed as `{"x": 1}`. Comparing only the top-level type passed this."""
        wrong = self.check(_FakeLibrary(answer={"x": True}), {"expr": "x", "value": {"x": 1}})
        self.assertIsNotNone(wrong)

    def test_a_number_type_inside_a_list_is_not_ignored(self):
        wrong = self.check(_FakeLibrary(answer=[1.0]), {"expr": "x", "value": [1]})
        self.assertIsNotNone(wrong)

    def test_a_nested_value_that_matches_exactly_passes(self):
        answer = {"a": [1.0, True, None], "b": {"c": "t"}}
        self.assertIsNone(
            self.check(_FakeLibrary(answer=answer), {"expr": "x", "value": answer})
        )

    def test_a_missing_or_extra_key_fails(self):
        for want in ({"a": 1, "b": 2}, {}):
            wrong = self.check(_FakeLibrary(answer={"a": 1}), {"expr": "x", "value": want})
            self.assertIsNotNone(wrong, want)

    def test_a_list_of_a_different_length_fails(self):
        wrong = self.check(_FakeLibrary(answer=[1.0]), {"expr": "x", "value": [1.0, 2.0]})
        self.assertIsNotNone(wrong)

    def test_the_expected_error_passes(self):
        library = _FakeLibrary(raises=_FakeError("expression.field_missing"))
        self.assertIsNone(
            self.check(library, {"expr": "x", "error": "expression.field_missing"})
        )

    def test_another_error_fails(self):
        library = _FakeLibrary(raises=_FakeError("expression.syntax"))
        wrong = self.check(library, {"expr": "x", "error": "expression.field_missing"})
        self.assertIn("expression.syntax", wrong)

    def test_an_unexpected_error_fails(self):
        library = _FakeLibrary(raises=_FakeError("expression.syntax"))
        wrong = self.check(library, {"expr": "x", "value": 1})
        self.assertIn("expression.syntax", wrong)

    def test_a_value_where_an_error_was_claimed_fails(self):
        wrong = self.check(_FakeLibrary(answer=1), {"expr": "x", "error": "expression.syntax"})
        self.assertIn("instead of raising", wrong)


class RunningIt(unittest.TestCase):
    """`main` end to end. This environment has no `oaf_kernel`, which is the NOT RUN path."""

    def run_main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = chk.main(list(argv))
        return code, out.getvalue()

    def test_no_arguments_is_not_run(self):
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("NOT RUN", out)

    def test_a_path_that_does_not_exist_is_not_run(self):
        code, out = self.run_main("docs/nothing-here")
        self.assertEqual(code, 2)
        self.assertIn("NOT RUN", out)

    def test_a_folder_with_no_examples_is_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.md").write_text("# Prose\n\nNo examples.\n", encoding="utf-8")
            code, out = self.run_main(tmp)
        self.assertEqual(code, 2)
        self.assertIn("nothing was checked", out)

    def test_without_the_library_it_says_so_and_fails(self):
        code, out = self.run_main(str(ROOT / "docs" / "builders"))
        self.assertEqual(code, 2)
        self.assertIn("NOT RUN", out)
        self.assertIn("oaf_kernel.expressions cannot be imported", out)

    def test_the_real_builder_pages_have_no_block_liquid_or_twin_problem(self):
        """Everything the check can say without the library, said about the real pages."""
        root = ROOT / "docs" / "builders"
        paths = sorted(root.rglob("*.md"))
        self.assertGreater(len(paths), 0, "no builder pages were read")
        pages, problems = {}, []
        for path in paths:
            text = path.read_text(encoding="utf-8")
            examples, page_problems = chk.read_page(path, text)
            pages[path] = examples
            problems += page_problems + chk.liquid_problems(path, text)
        problems += chk.twin_problems(pages, root)
        self.assertEqual(problems, [])
        self.assertGreater(sum(len(v) for v in pages.values()), 0, "no examples were read")

    def test_it_runs_as_a_program(self):
        done = subprocess.run(
            [sys.executable, "-I", str(SCRIPTS / "check_doc_expressions.py")],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        self.assertEqual(done.returncode, 2)
        self.assertIn("NOT RUN", done.stdout)


if __name__ == "__main__":
    unittest.main()
