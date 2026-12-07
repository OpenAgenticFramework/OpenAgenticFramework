# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""`M15.get_assistant_definition` for the orchestrator (OpenAgenticFramework#377). From the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` resolves `M15.get_assistant_definition` once the name exists anywhere in M15,
so it would pass on a row that named the operation and said nothing about who may call it. The
decisions this task carries are the parts a name cannot hold: that the caller is the orchestrator at
the claim and nobody else, that the credential is that assistant run's own and another run's is
refused, that a non-assistant run gets its own code in both languages, and that the provider is the
`RunScope.providers` entry recorded at run start rather than a fresh read of M04's tenant default
(ruling R22) — the difference being a run that outlives a change of the tenant default. Each is
asserted here against the real contracts directory, with a floor on how much text was read so an
unparsed section fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"

ISSUE = "glue#377"
DATED = "2026-11-20"
OP = "get_assistant_definition"
CODE = "assistant.not_assistant_run"
FIELDS = ("prompt", "platform_tools", "memory_binding", "limits", "provider_ref")
M15_SECTION_7_NAMES = (
    "test_assistant_definition_admitted_for_its_own_run",
    "test_assistant_definition_refuses_another_run",
    "test_assistant_definition_refuses_a_non_assistant_run",
)
MIN_SECTION_CHARS = 1500


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def section(text: str, number: int) -> str:
    """The text of `## <number>. …`, up to the next `## ` heading."""
    m = re.search(rf"^## {number}\. ", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^## ", rest, re.M)
    return rest[: end.start()] if end else rest


def row(text: str, name: str) -> list[str]:
    """The cells of the one table row whose first cell is `` `name` ``."""
    hits = [ln for ln in text.splitlines() if ln.startswith(f"| `{name}`")]
    if len(hits) != 1:
        raise AssertionError(f"{len(hits)} rows start with `{name}`, expected 1")
    return [c.strip() for c in hits[0].strip().strip("|").split("|")]


def protocol_entry(text: str, name: str) -> str:
    """A Protocol method's `async def` line plus its docstring and comment lines."""
    m = re.search(rf"(    async def {name}\(.*?\n(?:\s+(?:\"\"\"|#|[A-Za-z`(]).*\n)+)", text)
    return m.group(1) if m else ""


def flat(text: str) -> str:
    """One line, comment markers dropped: the prose, however it is wrapped."""
    return " ".join(text.replace("#", " ").split())


class M15DeclaresTheOperation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m15 = contract("M15")
        cls.s2 = section(cls.m15, 2)
        cls.entry = protocol_entry(cls.s2, OP)

    def test_section_2_was_read(self) -> None:
        self.assertGreater(len(self.s2), MIN_SECTION_CHARS, "M15 section 2 not parsed")

    def test_the_protocol_declares_it_returning_an_assistant_definition(self) -> None:
        self.assertTrue(self.entry, f"M15 section 2 declares no `async def {OP}(`")
        self.assertRegex(
            self.entry.splitlines()[0],
            rf"async def {OP}\(self, ctx: TenantContext, run_id: str\) -> AssistantDefinition:",
        )

    def test_the_intro_no_longer_claims_m15_offers_nothing(self) -> None:
        """The sentence that said so is the one thing oaf-kernel#238 read and acted on."""
        intro = flat(self.s2.split("```")[0])
        self.assertIn(OP, intro, "section 2's opening does not say what M15 now offers M9")
        self.assertNotRegex(
            intro,
            r"offers nothing to other modules beyond its public API, except the memory operations",
            "the unqualified claim is still there, so the contract states both",
        )

    def test_the_definition_names_its_five_parts(self) -> None:
        text = flat(self.s2)
        for field in FIELDS:
            with self.subTest(field=field):
                self.assertIn(f"`{field}`", text, "AssistantDefinition's part is not named")

    def test_the_provider_is_the_recorded_run_scope_entry(self) -> None:
        """R22: a fresh read of M04's default would move the provider under a long-lived run."""
        text = flat(self.s2)
        self.assertIn("`RunScope.providers`", text)
        self.assertIn("R22", text)
        self.assertRegex(text, r"(?:never|not) a fresh read")
        self.assertRegex(text, r"recorded at run start")

    def test_the_tool_list_is_the_allowed_operations_one(self) -> None:
        self.assertIn("ASSISTANT_ALLOWED_OPERATIONS", flat(self.s2))

    def test_the_operation_table_names_the_caller_and_the_credential(self) -> None:
        cells = row(self.s2, OP)
        self.assertGreaterEqual(len(cells), 3, "the operation table row has fewer cells than three")
        self.assertIn("oaf-orchestrator", cells[1])
        self.assertRegex(cells[2], r"\brun\b")
        self.assertRegex(cells[2], r"own", "the kinds cell does not bound it to the run's own definition")

    def test_the_claim_is_named_as_the_read_point(self) -> None:
        """The cross-reference: M9 reads it at the claim, before the box starts."""
        text = flat(self.s2)
        self.assertRegex(text, r"(?:at|on) every claim")
        self.assertIn("`M10.start_box`", text)

    def test_it_stays_outside_the_runs_allowed_operations(self) -> None:
        """R12/R20: an internal call M9 makes is not an operation the assistant's box may call."""
        text = flat(self.s2)
        self.assertIn("`allowed_operations`", text)
        self.assertRegex(text, r"not in the run's `allowed_operations`|never in the run's `allowed_operations`")

    def test_the_internal_declaration_is_written(self) -> None:
        text = flat(self.m15)
        self.assertIn(f"`AssistantInternalV1.{OP}`", text)
        self.assertIn("oaf_kernel.contracts.m15_meta_assistant", text)
        self.assertIn("/internal/m15/v1/", text)

    def test_the_internal_declaration_names_both_refusals(self) -> None:
        m = re.search(rf"(?ms)^\*\*The internal declaration of `{OP}`\*\*.*?\n\n", self.m15)
        self.assertIsNotNone(m, "no internal-declaration paragraph for the operation")
        text = flat(m.group(0))
        self.assertIn("`auth.forbidden`", text)
        self.assertIn(f"`{CODE}`", text)
        self.assertIn("orchestrator", text)
        self.assertRegex(text, r"no secret|holds no secret")


class M15RefusesAndTranslates(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m15 = contract("M15")
        cls.s5 = section(cls.m15, 5)

    def test_the_new_code_has_a_row_with_a_status(self) -> None:
        cells = row(self.s5, CODE)
        self.assertEqual(len(cells), 4, "the error row is not code | status | en | es")
        self.assertRegex(cells[1], r"^\d{3}$")

    def test_the_new_code_has_en_and_es(self) -> None:
        cells = row(self.s5, CODE)
        en, es = cells[2], cells[3]
        for lang, msg in (("en", en), ("es", es)):
            with self.subTest(lang=lang):
                self.assertTrue(msg.strip(), f"{lang} message missing")
        self.assertNotEqual(en, es, "the es message is the en one")
        self.assertNotIn("tenant", es.lower(), "design 5: workspace, never tenant")


class M15FakeAndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m15 = contract("M15")
        cls.s6 = section(cls.m15, 6)
        cls.s7 = section(cls.m15, 7)

    def test_the_fake_returns_the_frozen_definition(self) -> None:
        text = flat(self.s6)
        self.assertIn(OP, text, "the fake does not implement the operation")
        self.assertRegex(text, r"`auth\.forbidden`")
        self.assertIn(f"`{CODE}`", text)

    def test_section_7_names_the_three_tests(self) -> None:
        self.assertGreater(len(self.s7), MIN_SECTION_CHARS, "M15 section 7 not parsed")
        for name in M15_SECTION_7_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", self.s7)

    def test_an_amendment_records_it(self) -> None:
        self.assertRegex(self.m15, rf"(?m)^## Amendments \({DATED}, {re.escape(ISSUE)}\)")

    def test_the_header_cites_the_ruling_it_now_reads(self) -> None:
        """R22 decides where the provider comes from; the header list is what this file cites."""
        header = [ln for ln in self.m15.splitlines() if ln.startswith("| Rulings that bind")]
        self.assertEqual(len(header), 1)
        cited = re.findall(r"\bR(\d+)\b", header[0].split("—")[0])
        self.assertIn("22", cited, "R22 is cited in the body and not in the header list")
        self.assertEqual(sorted(int(n) for n in cited), [int(n) for n in cited], "not in ID order")
        count = re.search(r"the (\w+) of the 120", header[0])
        self.assertIsNotNone(count, "the header does not say how many rulings it cites")
        self.assertEqual(count.group(1), str(len(cited)),
                         f"the header says {count.group(1)}, the list has {len(cited)}")


class M09ReadsItAtTheClaim(unittest.TestCase):
    """M9 is the only caller, so M9's own contract has to say where the call happens."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m09 = contract("M09")
        cls.depends = re.search(r"(?ms)^## Depends on\b.*?(?=^## )", cls.m09).group(0)

    def test_depends_on_names_the_operation(self) -> None:
        hits = [ln for ln in self.depends.splitlines() if f"M15.{OP}" in ln]
        self.assertEqual(len(hits), 1, f"M09's Depends on names M15.{OP} {len(hits)} times, expected 1")
        why = flat(hits[0])
        self.assertRegex(why, r"(?:at|on) every claim|at the claim")
        self.assertRegex(why, r"assistant")

    def test_the_amendment_says_what_it_is_read_for_and_what_it_is_not(self) -> None:
        m = re.search(rf"(?ms)^## Amendments \({DATED}, {re.escape(ISSUE)}\).*?(?=^## |\Z)", self.m09)
        self.assertIsNotNone(m, "M09 records no dated amendment for this")
        text = flat(m.group(0))
        self.assertIn("`M10.start_box`", text)
        self.assertIn("`RunScope.providers`", text)
        self.assertIn("`allowed_operations`", text)
        self.assertIn(f"`{CODE}`", text)


class TheIndexNamesTheNewEdge(unittest.TestCase):
    """The index is read as "from each contract's Depends on"; a missing row is a silent gap."""

    def test_m09s_index_row_names_the_call(self) -> None:
        readme = (CONTRACTS / "README.md").read_text()
        m = re.search(r"(?m)^\| M09 \| (.*)$", readme)
        self.assertIsNotNone(m, "no M09 row in the cross-module operation index")
        self.assertRegex(m.group(1), rf"M15: `{OP}`")


if __name__ == "__main__":
    unittest.main()
