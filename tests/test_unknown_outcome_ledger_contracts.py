# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""An unknown write outcome is recorded `outcome_unknown` and the call stays unsettled
(OpenAgenticFramework#629, follow-up to #627). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and the amendment lists. It cannot tell that a
rule *reversed*: "recorded `failed`" and "recorded `outcome_unknown`" are both well-formed prose
about a state the ledger has, and the first is what the code did before this amendment.

So two kinds of check, because a missing rule and a reversed rule fail differently:

* **The presence checks** read the **normative** blocks — M05 section 2's `ToolResult` paragraph and
  its runner protocol, M05 section 5's code table, M05 section 6's fake, M07's numbered engine
  rules, M09 section 2's `begin_operation` rules, and each contract's section 7 — and fail when the
  rule is only in the dated *Amendments* section. A builder reads the numbered rules; a rule that
  lives only in a dated record is a rule nobody implements.
* **The direction assertions** anchor on the clause of each rule that carries its meaning, so a
  sentence reworded to say the opposite fails even though every word in it is innocent. The pair
  that matters is `outcome_unknown` **against** `failed`, and "does not settle" against "settles".

Each block carries a length floor, so an unparsed section fails instead of passing on an empty
answer sheet — a regex that matched nothing would otherwise report every rule as present.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
TICKET = "OpenAgenticFramework#629"
AMENDMENT = f"## Amendments (2026-11-28, {TICKET})"
#: The one field a caller reads to know an outcome is unknown.
FIELD = "ToolResult.outcome_unknown"
#: The one catalogued code such a result carries.
CODE = "tool.outcome_unknown"
MIN_CHARS = 900


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def heading_block(text: str, pattern: str) -> str:
    """The text under the first heading matching `pattern`, up to the next heading of its level."""
    m = re.search(pattern, text, re.M)
    if not m:
        return ""
    level = m.group(0).split(" ")[0]
    rest = text[m.end():]
    end = re.search(rf"^#{{1,{len(level)}}} ", rest, re.M)
    return rest[: end.start()] if end else rest


def section(text: str, number: int) -> str:
    return heading_block(text, rf"^## {number}\. ")


class Presence(unittest.TestCase):
    """The rule is in the blocks a builder reads, not only in the dated record."""

    def test_m05_section_2_names_the_field_and_the_runner_returns_it(self) -> None:
        block = section(contract("M05"), 2)
        self.assertGreater(len(block), MIN_CHARS, "M05 section 2 did not parse")
        self.assertIn("outcome_unknown", block, "M05 section 2 does not name the field")
        self.assertIn(CODE, block, "M05 section 2 does not name the catalogued code")

    def test_m05_error_table_has_the_code_with_en_and_es(self) -> None:
        block = section(contract("M05"), 5)
        self.assertGreater(len(block), MIN_CHARS, "M05 section 5 did not parse")
        rows = [r for r in block.splitlines() if r.startswith(f"| `{CODE}` |")]
        self.assertEqual(len(rows), 1, f"expected exactly one `{CODE}` row, got {rows}")
        cells = [c.strip() for c in rows[0].strip("|").split("|")]
        self.assertEqual(len(cells), 4, f"row is not code/status/en/es: {cells}")
        _code, status, en, es = cells
        self.assertTrue(status.isdigit(), f"no HTTP status: {status}")
        self.assertTrue(en and es, "an en or es message is empty")
        self.assertNotEqual(en, es, "the es message is the en message")

    def test_m05_fake_can_return_an_unknown_outcome_as_a_result(self) -> None:
        block = section(contract("M05"), 6)
        self.assertGreater(len(block), MIN_CHARS, "M05 section 6 did not parse")
        self.assertIn("script_outcome_unknown", block)
        # The old seam raises; a result is the path this amendment adds, so the fake must offer
        # both or the engine rule below has no test that can fail.
        self.assertRegex(
            block,
            r"script_outcome_unknown\([^)]*as_result",
            "the fake cannot script an unknown outcome as a returned result",
        )

    def test_m07_engine_rules_name_the_field(self) -> None:
        block = heading_block(contract("M07"), r"^### Engine behaviour every engine must keep")
        self.assertGreater(len(block), MIN_CHARS, "M07's engine rules did not parse")
        self.assertIn(FIELD, block, "M07's numbered rules do not name the field")

    def test_m09_begin_operation_rules_cover_an_entry_a_box_completed(self) -> None:
        block = heading_block(contract("M09"), r"^### Operation ledger")
        self.assertGreater(len(block), MIN_CHARS, "M09's ledger block did not parse")
        self.assertIn(TICKET, block, "M09's ledger rules do not carry this amendment")

    def test_each_contract_has_the_amendment_section(self) -> None:
        for prefix in ("M05", "M07", "M09"):
            with self.subTest(prefix):
                text = contract(prefix)
                self.assertIn(AMENDMENT, text, f"{prefix} has no {TICKET} amendment")
                block = heading_block(text, re.escape(AMENDMENT))
                self.assertGreater(len(block), MIN_CHARS, f"{prefix}'s amendment is a stub")

    def test_the_suites_gain_their_names(self) -> None:
        wanted = {
            "M05": ["test_execute_returns_an_unknown_outcome_as_a_result_with_the_field"],
            "M07": [
                "test_an_unknown_outcome_result_is_recorded_outcome_unknown_and_stays_unsettled",
                "test_an_identical_write_after_an_unknown_outcome_reuses_its_step_and_item",
            ],
            "M09": [
                "test_ledger_a_completed_unknown_outcome_proceeds_only_after_a_reconcile"
                "_or_an_approval"
            ],
        }
        for prefix, names in wanted.items():
            block = section(contract(prefix), 7)
            self.assertGreater(len(block), 400, f"{prefix} section 7 did not parse")
            for name in names:
                with self.subTest(prefix, name=name):
                    self.assertIn(name, block, f"{prefix} section 7 lacks {name}")


def clauses(text: str) -> list[str]:
    """Every sentence, with its line wrapping flattened. Markdown wraps a rule across lines, so a
    needle of two words is split by a newline about as often as not; a scan that reads the raw text
    reports a present rule as missing, and the fix for that is always to shorten the needle until it
    matches anything."""
    return re.split(r"(?<=[.;])\s+", re.sub(r"\s+", " ", text))


class Direction(unittest.TestCase):
    """Reworded to the opposite, each of these fails though every word in it is innocent."""

    def clause_with(self, text: str, *needles: str) -> str:
        """The one sentence carrying every needle. Fails when there is none, or more than one —
        two sentences stating one rule are two places a later edit can disagree with itself."""
        hits = [s for s in clauses(text) if all(n in s for n in needles)]
        self.assertEqual(len(hits), 1, f"expected one clause with {needles}, got {len(hits)}")
        return hits[0]

    def every_clause_with(self, text: str, *needles: str) -> list[str]:
        """Every sentence carrying the needles, and there is at least one. For a fact a protocol
        docstring and its prose both state: the point is that neither of them states it loosely."""
        hits = [s for s in clauses(text) if all(n in s for n in needles)]
        self.assertTrue(hits, f"no clause carries {needles}")
        return hits

    def test_m07_records_outcome_unknown_and_not_failed(self) -> None:
        block = heading_block(contract("M07"), r"^### Engine behaviour every engine must keep")
        clause = self.clause_with(block, FIELD, "`outcome_unknown`")
        self.assertIn("never `failed`", clause, f"the rule does not refuse `failed`: {clause}")

    def test_m07_says_such_a_call_does_not_settle(self) -> None:
        block = heading_block(contract("M07"), r"^### Engine behaviour every engine must keep")
        clause = self.clause_with(block, FIELD, "unsettled")
        self.assertNotRegex(
            clause,
            r"\bsettles\b|\bcounts as settled\b",
            f"the rule says the call settles: {clause}",
        )

    def test_m07_reads_the_field_and_never_the_message(self) -> None:
        block = heading_block(contract("M07"), r"^### Engine behaviour every engine must keep")
        clause = self.clause_with(block, "message text")
        # The negation has to attach to the message, not sit anywhere in the sentence: dropping the
        # "never" left a clause still carrying "not a guard", which a loose `never|not` passed.
        self.assertRegex(
            clause,
            r"(?:never|not|rather than|instead of) (?:read )?(?:the )?(?:error's )?message text",
            f"the rule permits reading the message text: {clause}",
        )

    def test_m09_refuses_proceed_for_a_completed_unknown_outcome(self) -> None:
        block = heading_block(contract("M09"), r"^### Operation ledger")
        clause = self.clause_with(block, TICKET)
        self.assertRegex(
            clause,
            r"never `proceed`|not `proceed`",
            f"the clarification does not refuse `proceed`: {clause}",
        )

    def test_m07_reuses_the_step_and_the_item(self) -> None:
        # M9's key is (run, step, item): the item alone under a new step is a fresh key.
        block = heading_block(contract("M07"), r"^### Engine behaviour every engine must keep")
        clause = self.clause_with(block, "identical write reuses", "`args_digest`")
        self.assertRegex(clause, r"reuses its step and its item", f"not both: {clause}")
        fresh = self.clause_with(block, "is how a saved write becomes two")
        self.assertIn("a fresh step or a fresh item", fresh, f"not both: {fresh}")
        self.clause_with(block, "run spec's `step_id`")
        turns = self.clause_with(block, "every model turn")
        self.assertIn("never a count of model turns", turns)

    def test_m07_a_declined_unknown_outcome_does_not_free_the_write(self) -> None:
        block = heading_block(contract("M07"), r"^### Engine behaviour every engine must keep")
        clause = self.clause_with(block, "declined to send again")
        self.assertIn("**still unsettled**", clause, f"a reject frees the content: {clause}")
        again = self.clause_with(block, "answered `rejected` again")
        self.assertIn("never sent under a new key", again)

    def test_both_contracts_let_a_persons_approval_permit_the_retry(self) -> None:
        # A tool with no reconcile operation has no other way out.
        for prefix, heading in (
            ("M07", r"^### Engine behaviour every engine must keep"),
            ("M09", r"^### Operation ledger"),
        ):
            with self.subTest(prefix):
                block = heading_block(contract(prefix), heading)
                for clause in self.every_clause_with(block, "until a reconcile reports"):
                    self.assertRegex(clause, r"or a person approves", f"no way out: {clause}")

    def test_m09_says_what_each_answer_does(self) -> None:
        block = heading_block(contract("M09"), r"^### Operation ledger")
        approve = self.clause_with(block, "spends the approval")
        self.assertIn("answers `proceed`", approve, f"an approval permits no retry: {approve}")
        self.assertIn("a new action", self.clause_with(block, "a later unknown outcome of the same"))
        other = self.clause_with(block, "every later `begin_operation`")
        self.assertIn("answers `rejected`", other, f"a reject is not final: {other}")
        self.assertRegex(other, r"entry stays `outcome_unknown`")
        self.assertIn("does not record it `failed`", other)

    def test_m05_pairs_the_field_with_its_code(self) -> None:
        block = section(contract("M05"), 2)
        for clause in self.every_clause_with(block, "outcome_unknown", CODE):
            with self.subTest(clause[:60]):
                self.assertRegex(
                    clause,
                    r"refuses|never|only",
                    f"the field and the code are named together without binding them: {clause}",
                )


if __name__ == "__main__":
    unittest.main()
