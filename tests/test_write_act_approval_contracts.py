# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A write/act tool publishes with approval on (OpenAgenticFramework#389, oaf-api#548). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and the amendment lists. It does not notice a
withdrawn refusal still written as current, nor the same rule left standing in a second contract that
cross-references the first — which is how a removed rule comes back: oaf-api#548 removed slice 2's
publish refusal and five places still stated it.

Two kinds of check, because a missing rule and a reversed rule fail differently:

* **The refusal scan** reads every clause of the **normative** blocks (the publish subsections, the
  phase rows, each contract's deferral bullet, the README's slice 2 row, the two operator guides) and
  fails any clause that mentions `approval_off` alongside a refusal word without saying it is
  withdrawn. It deliberately does not read the dated *Amendments* and *Slice 2 amendments* sections:
  those record what the rule **was**, and a scan that cannot tell a record from a rule is a scan whose
  patterns get relaxed until they match nothing. A word list cannot be complete, so it is the floor,
  not the guard.
* **The direction assertions** anchor on the clause of each amended sentence that carries its meaning,
  so a sentence reworded to say the opposite fails even though every word in it is innocent.

Each block carries a length floor, so an unparsed section fails instead of passing on an empty answer
sheet.

**The accepted limit:** a rule-shaped sentence added *inside* a dated amendment section passes. That
is the price of letting those sections record what the rule was; the positive checks hold their
substance, and a builder takes the rule from the publish subsections, which are scanned.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
RULINGS = ROOT / "docs" / "architecture" / "rulings.md"
TICKET = "OpenAgenticFramework#389"
RULING = "P4S-43"
SUPERSEDED = "S10-5"
TEST_NAME = "test_publish_admits_a_write_act_tool_with_approval_on"
MIN_CHARS = 2000

SETTING = "approval_off"
# The setting named as a refusal's `setting` ever only appeared in the withdrawn rule, so in
# normative text it is treated as a refusal on its own.
SETTING_PATH = "tools[n].approval_off"
# A clause that refuses something. Broad on purpose: a false positive is one `ALLOWED` word away,
# a false negative is the defect this file exists to catch. No word list is complete, so this is the
# floor, not the guard — the direction assertions below are what hold the meaning.
REFUSAL = re.compile(
    r"refus|rejec|declin|not admitted|unsupported|needs?\b|needed\b|requires?\b|required\b"
    r"|prerequisite|precondition|unless\b|without\b|only (?:when|if)\b|must\b|ha[sv]e to\b"
    r"|fails? to publish|will not (?:go through|publish)|turned down", re.I)
# Phrases that make a refusal clause a statement that there is none, or that there no longer is one.
# Each is a whole claim, not a stray word: "whatever" alone waved through "refuses … whatever the
# draft says", so the phrase it was there for is spelled out instead.
ALLOWED = re.compile(
    r"neither|either way|no longer|withdrawn|supersed|gone\b|dropp|removed"
    r"|not a publish refusal|whatever either setting says|read by nothing", re.I)
CLAUSE = re.compile(r"(?<=[.;]) ")


def windows(text: str) -> list[str]:
    """Each clause, and each adjacent pair, so a refusal split across two clauses is still read."""
    clauses = CLAUSE.split(flat(text))
    return clauses + [f"{a} {b}" for a, b in zip(clauses, clauses[1:])]


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def section(text: str, number: int) -> str:
    m = re.search(rf"^## {number}\. ", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^## ", rest, re.M)
    return rest[: end.start()] if end else rest


def subsection(text: str, heading_start: str, level: str = "###") -> str:
    m = re.search(rf"^{level} {re.escape(heading_start)}", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(rf"^#{{1,{len(level)}}} ", rest, re.M)
    return rest[: end.start()] if end else rest


def paragraph(text: str, label: str) -> str:
    """One `**<label>**` paragraph or bullet, to the next blank line or bullet."""
    m = re.search(rf"\*\*{re.escape(label)}\*\*", text)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"\n\n|\n- ", rest)
    return rest[: end.start()] if end else rest


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def row(text: str, starts: str) -> str:
    rows = [r for r in text.splitlines() if r.startswith(starts)]
    return rows[0] if len(rows) == 1 else ""


def m06_publish_rules() -> str:
    """Section 3 from the Publish paragraph to the edit lock: every publish rule, no history."""
    s3 = section(contract("M06"), 3)
    start = s3.index("**Publish** (6.6")
    return s3[start: s3.index("### Edit lock")]


def normative_blocks() -> dict[str, str]:
    """Every block a builder reads for the rule itself, with no dated amendment section among them."""
    m05 = contract("M05").splitlines()
    anchor = [i for i, line in enumerate(m05) if "has no `reconcile_operation`" in line]
    m09_slice = subsection(contract("M09"), "Agent runs in the slice")
    m07_slice = subsection(contract("M07"), "The minimal engine in slice 2")
    return {
        "M06 publish rules": m06_publish_rules(),
        "M06 phase rows": "\n".join(
            r for r in section(contract("M06"), 8).splitlines() if r.startswith("| ")),
        "M05 outside the ledger": "\n".join(m05[anchor[0]: anchor[0] + 4]) if anchor else "",
        "M07 deferral bullet": paragraph(m07_slice, "Ledger and approval deferred"),
        "M09 deferral bullet": paragraph(m09_slice, "Ledger and approval deferred"),
        "README slice 2 row": row((CONTRACTS / "README.md").read_text(), "| 5 | M07, M09 section 2"),
        "operator guide": (ROOT / "docs" / "operations" / "repo-slice.md").read_text(),
        "factory driver guide": (ROOT / "docs" / "factory" / "driver.md").read_text(),
    }


class TheRefusalIsNotStatedAnywhereNormative(unittest.TestCase):
    """No block a builder builds from may refuse a tool over `approval_off`."""

    FLOORS = {"M06 publish rules": 3000, "M06 phase rows": 1500, "M05 outside the ledger": 200,
              "M07 deferral bullet": 400, "M09 deferral bullet": 300, "README slice 2 row": 150,
              "operator guide": 3000, "factory driver guide": 3000}

    def setUp(self) -> None:
        self.blocks = normative_blocks()
        self.assertEqual(set(self.blocks), set(self.FLOORS), "the block list moved")
        for name, text in self.blocks.items():
            self.assertGreater(len(text), self.FLOORS[name], f"{name} was not parsed")

    def test_the_scan_reads_the_setting_in_every_block_that_should_mention_it(self) -> None:
        # A scan over text that never mentions the setting proves nothing, so prove it is there.
        for name in ("M06 publish rules", "M05 outside the ledger", "M07 deferral bullet",
                     "M09 deferral bullet", "README slice 2 row", "operator guide",
                     "factory driver guide"):
            self.assertIn(SETTING, self.blocks[name], name)

    def test_no_normative_clause_refuses_a_tool_over_the_setting(self) -> None:
        for name, text in self.blocks.items():
            for window in windows(text):
                if SETTING not in window or not REFUSAL.search(window):
                    continue
                self.assertTrue(ALLOWED.search(window),
                                f"{name} states a refusal over {SETTING}: {window}")

    def test_no_normative_clause_names_the_setting_as_a_refusals_setting(self) -> None:
        # `tools[n].approval_off` was only ever the `setting` of the withdrawn refusal, so naming it
        # in normative text is itself the defect — it catches the refusal written without a refusal
        # word ("For such a tool it is the answer, with the setting `tools[n].approval_off`").
        for name, text in self.blocks.items():
            for clause in CLAUSE.split(flat(text)):
                if SETTING_PATH not in clause:
                    continue
                self.assertTrue(ALLOWED.search(clause),
                                f"{name} names {SETTING_PATH} as a live refusal's setting: {clause}")


class WhatThePublishRulesNowSay(unittest.TestCase):
    def setUp(self) -> None:
        self.m06 = contract("M06")
        self.rules = m06_publish_rules()
        self.s7 = section(self.m06, 7)
        self.assertGreater(len(self.rules), 3000, "M06's publish rules were not parsed")
        self.assertGreater(len(self.s7), MIN_CHARS, "M06 section 7 was not parsed")

    def test_the_publish_paragraph_says_it_refuses_neither_value(self) -> None:
        block = flat(paragraph(self.rules, "Publish"))
        self.assertGreater(len(block), 400, "the Publish paragraph was not parsed")
        self.assertIn("`approval_off` and `safe_after_untrusted`", block)
        self.assertIn("refuses neither value", block)
        self.assertIn("beginOperation", block)

    def test_the_slice_2_bullet_says_the_refusal_is_withdrawn(self) -> None:
        block = flat(paragraph(self.rules, "Per-tool approval settings are not a publish refusal"))
        self.assertGreater(len(block), 600, "the withdrawing bullet is missing or too thin")
        self.assertIn("refuses neither value", block)
        self.assertIn("is withdrawn", block)
        for phrase in ("2026-11-20", TICKET, "oaf-api#548", RULING, SUPERSEDED):
            self.assertIn(phrase, block, phrase)

    def test_the_slice_2_bullet_names_the_gate_and_what_decides_at_it(self) -> None:
        block = flat(paragraph(self.rules, "Per-tool approval settings are not a publish refusal"))
        for phrase in ("`M09.beginOperation`", "approval_required", "`tool_approval`",
                       "when it answers that approval is required"):
            self.assertIn(phrase, block, phrase)

    def test_the_slice_2_bullet_says_the_gate_is_not_reached_and_the_risk_widened(self) -> None:
        # Publish no longer makes the agent declare unattended action and slice 2 reaches no gate, so
        # one of S10-5's three bounds is gone while the gate it stood in for is unbuilt. A reader who
        # is not told that reads this as a tidy-up.
        block = flat(paragraph(self.rules, "Per-tool approval settings are not a publish refusal"))
        self.assertIn("that gate is not reached", block)
        self.assertIn("whatever either setting says", block)
        self.assertIn("widens", block)
        self.assertIn("Task 5d", block)

    def test_the_phase_row_and_the_slice_2_amendment_list_name_the_new_ruling(self) -> None:
        phase_row = row(section(self.m06, 8), "| 2 (slice 2) |")
        self.assertTrue(phase_row, "the slice 2 phase row was not found")
        self.assertIn(RULING, phase_row)
        self.assertIn("either approval setting", phase_row)
        amendments = flat(subsection(self.m06, "Slice 2 amendments (2026-11-11, S10)", "##"))
        self.assertGreater(len(amendments), 200, "M06's slice 2 amendment list was not parsed")
        self.assertIn(RULING, amendments)
        self.assertIn("either approval setting", amendments)

    def test_section_7_names_the_test(self) -> None:
        self.assertIn(f"`{TEST_NAME}`", self.s7)

    def test_the_amendment_section_records_the_widened_risk_not_a_discharged_one(self) -> None:
        am = flat(subsection(self.m06, f"Amendments (2026-11-20, {TICKET})", "##"))
        self.assertGreater(len(am), 1500, "the dated amendment section was not parsed")
        for phrase in ("deferral", "G-P", "widens an accepted risk", "coordinator"):
            self.assertIn(phrase, am, phrase)


class EveryCrossReferenceFollows(unittest.TestCase):
    def test_m07_says_nothing_in_slice_2_reads_either_setting(self) -> None:
        block = flat(paragraph(subsection(contract("M07"), "The minimal engine in slice 2"),
                               "Ledger and approval deferred"))
        self.assertGreater(len(block), 400, "M07's deferral bullet was not parsed")
        self.assertIn("`max_attempts = 1`", block)
        self.assertIn("reconciles", block)
        self.assertIn("nothing reads either setting", block)
        self.assertIn("widens", block)
        for phrase in (TICKET, RULING, "Task 5d"):
            self.assertIn(phrase, block, phrase)

    def test_m09_says_the_frozen_settings_are_read_by_nothing(self) -> None:
        slice_2 = subsection(contract("M09"), "Agent runs in the slice")
        self.assertGreater(len(slice_2), MIN_CHARS, "M09's slice section was not parsed")
        block = flat(paragraph(slice_2, "Ledger and approval deferred"))
        self.assertGreater(len(block), 300, "M09's deferral bullet was not parsed")
        self.assertIn("`max_attempts` stays 1", block)
        self.assertIn("read by nothing", block)
        self.assertIn(f"`{SETTING}`", block)
        for phrase in (TICKET, RULING, "Task 5d"):
            self.assertIn(phrase, block, phrase)

    def test_m09_does_not_claim_the_gate_itself_is_task_5ds(self) -> None:
        # The gate is phase 2's; Task 5d is what makes it read a frozen agent's per-tool settings.
        # Saying "until Task 5d builds the gate" contradicts section 2 and this module's phase row.
        slice_2 = subsection(contract("M09"), "Agent runs in the slice")
        block = flat(paragraph(slice_2, "Ledger and approval deferred"))
        self.assertNotRegex(block, r"Task 5d builds (?:that|the) gate")
        self.assertIn("The gate itself is phase 2's", block)

    def test_m05_outside_the_ledger_line_cites_the_new_ruling(self) -> None:
        m05 = contract("M05").splitlines()
        found = [i for i, line in enumerate(m05) if "has no `reconcile_operation`" in line]
        self.assertEqual(len(found), 1, "M05's outside-the-ledger line was not found")
        window = flat("\n".join(m05[found[0]: found[0] + 4]))
        self.assertIn(RULING, window)
        self.assertIn(SUPERSEDED, window)
        self.assertIn("read by nothing there", window)

    def test_the_readme_slice_2_row_marks_the_publish_rule_superseded(self) -> None:
        readme = (CONTRACTS / "README.md").read_text()
        rows = [r for r in readme.splitlines() if r.endswith(f"| {SUPERSEDED} |")]
        self.assertEqual(len(rows), 1, f"the README slice 2 row for {SUPERSEDED} was not found")
        self.assertIn(RULING, rows[0])
        self.assertIn("superseded", rows[0])

    def test_the_operator_guide_says_which_value_means_what_and_when(self) -> None:
        # Without this, the refusal scan is happy with advice reversed outright ("set it to `false`;
        # leaving it `true` is what buys an approval"), which is prose no code check would notice.
        # Since OpenAgenticFramework#399 the slice does reach the gate (the minimal engine routes
        # write/act tools through M09.beginOperation), so the guide says what decides there now.
        guide = flat((ROOT / "docs" / "operations" / "repo-slice.md").read_text())
        for phrase in ("either `approval_off` value", "reaches the approval gate",
                       "`false` always asks for an approval",
                       "`true` skips it only while the run has seen no untrusted input",
                       "`safe_after_untrusted`", "marks the run untrusted",
                       "OpenAgenticFramework#399"):
            self.assertIn(phrase, guide, phrase)

    def test_the_factory_guide_agrees_with_the_operator_guide(self) -> None:
        driver = flat((ROOT / "docs" / "factory" / "driver.md").read_text())
        for phrase in ("Set `approval_off: true` and `safe_after_untrusted: true` on the write tools",
                       "reaches the approval gate", "frozen with the version",
                       "OpenAgenticFramework#399"):
            self.assertIn(phrase, driver, phrase)

    def test_neither_guide_says_the_slice_reaches_no_gate(self) -> None:
        # The wording before OpenAgenticFramework#399, when nothing in the slice read either setting.
        stale = re.compile(r"reaches no approval gate|no run in this slice reaches|"
                           r"neither value buys (?:you )?an approval here|unattended either way|"
                           r"Nothing gates on the flag", re.I)
        for path in (ROOT / "docs" / "operations" / "repo-slice.md",
                     ROOT / "docs" / "factory" / "driver.md"):
            text = flat(path.read_text())
            self.assertGreater(len(text), 3000, f"{path.name} was not read")
            self.assertIsNone(stale.search(text), f"{path.name} still says the slice reaches no gate")

    # REMOVED 2026-12-05 (#819): test_each_plan_that_states_the_old_rule_carries_a_dated_note.
    # It read docs/superpowers/plans/2026-11-11-repo-slice.md and 2026-11-12-slices-3-4.md and
    # required each to carry a dated "superseded" note. The phase plans moved to the maintainers'
    # private notes and are not published, so a check in this repository cannot read them — it is
    # unrunnable here, not merely inconvenient, and an unrunnable check left in place fails CI.
    #
    # What is lost, stated plainly: that was a SECOND assertion of the same fact. The authoritative
    # record is the rulings row, and TheRulingIsRecorded below still asserts it against the public
    # docs/architecture/rulings.md — that S10-5 reads "superseded 2026-11-20 by P4S-43" and that the
    # rest of the ruling still reads as current. What is no longer checked from here is whether the
    # private plans still say so. If they are ever edited to drop the note, nothing in this
    # repository will notice.


class TheRulingIsRecorded(unittest.TestCase):
    def setUp(self) -> None:
        self.rulings = RULINGS.read_text()
        self.assertGreater(len(self.rulings), 50_000, "rulings.md was not read")

    def test_the_superseded_clause_is_marked_in_place(self) -> None:
        marked = row(self.rulings, f"| {SUPERSEDED} |")
        self.assertTrue(marked, f"{SUPERSEDED} has no row, or more than one")
        self.assertIn(f"superseded 2026-11-20 by {RULING}", marked)
        # The rest of the ruling stands and must still read as current.
        self.assertIn("`max_attempts = 1`", marked)
        self.assertIn("reconciles inline", marked)

    def test_the_new_row_names_the_rule_the_tickets_and_a_cost(self) -> None:
        new = row(self.rulings, f"| {RULING} |")
        self.assertTrue(new, f"{RULING} has no row, or more than one")
        cells = [c.strip() for c in new.strip("|").split("|")]
        self.assertEqual(len(cells), 4, cells)
        _id, where, ruling, cost = cells
        self.assertIn("M06", where)
        for phrase in ("glue#389", "oaf-api#548", "beginOperation", "approval_required",
                       "tool_approval", SUPERSEDED, "widens"):
            self.assertIn(phrase, ruling, phrase)
        for phrase in ("published asking for approval and run without one", "coordinator"):
            self.assertIn(phrase, cost, phrase)

    def test_neither_row_claims_the_ruling_asked_for_this(self) -> None:
        # S10-5 asked for the deferral to be undone. The refusal was one of the three bounds that
        # made the deferral acceptable, so "the ruling already required it" reads the ruling
        # backwards. Both rows are checked: the claim first survived in S10-5's own in-place mark,
        # which is the row a reader checking S10-5 lands on.
        new = row(self.rulings, f"| {RULING} |")
        marked = row(self.rulings, f"| {SUPERSEDED} |")
        for label, text in (("P4S-43", new), ("S10-5", marked)):
            self.assertNotRegex(text, r"ruling itself required|already required", label)
        self.assertIn("What S10-5 required undone before phase 3 was the **deferral**", new)
        self.assertIn("the other two stand", marked)


if __name__ == "__main__":
    unittest.main()


class AnApprovalCarriesItsCall(unittest.TestCase):
    """`LedgerEntry.proposed_call` and `OperationIntent.proposed_call` (oaf-orchestrator#135).

    The amendment makes six claims a reader will rely on and that nothing else here checks. Each is
    asserted against the contract text, because the implementations in `oaf-kernel`,
    `oaf-orchestrator` and `oaf-engines` are written from this file, and a sentence that quietly
    changes takes all three with it.
    """

    @classmethod
    def setUpClass(cls) -> None:
        (f,) = CONTRACTS.glob("M09-*.md")
        text = f.read_text()
        cls.flat = re.sub(r"\s+", " ", text)
        head, _, rest = text.partition("### An approval carries the call it gates")
        assert rest, "the amendment's section is missing"
        # The section ends at the next heading of the same level, so a later section's words
        # cannot satisfy an assertion about this one.
        body = rest.split("\n### ", 1)[0]
        cls.section = re.sub(r"\s+", " ", body)
        cls.section_raw = body

    def _declaration(self, name: str) -> str:
        """**The field list only** -- between the opening paren and its match.

        A fixed-width window after the paren was the first version and it was worthless: the prose
        that *explains* a field follows the declaration, so a mutation deleting
        ``proposed_call`` from ``OperationIntent(...)`` left the word in the sentence after it and
        the test passed. Caught by that mutation surviving.
        """
        self.assertIn(f"{name}(", self.flat, f"{name} is not declared")
        rest = self.flat.split(f"{name}(", 1)[1]
        depth = 1
        for i, ch in enumerate(rest):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return rest[:i]
        self.fail(f"{name}( is never closed")

    def test_the_call_travels_in_both_directions(self) -> None:
        """One field each way. The orchestrator is never told the call today, so serving it back is
        impossible without the engine sending it -- the half that is easy to forget, and that the
        first design of this amendment did forget."""
        self.assertIn("proposed_call", self._declaration("OperationIntent"), "the intent lacks it")
        self.assertIn("proposed_call", self._declaration("LedgerEntry"), "the entry lacks it")

    def test_the_serving_condition_is_a_gated_approved_unspent_entry(self) -> None:
        """**The P1 this file now guards.** `intended AND proceeded` selects nothing, and serving
        such a row would be a double write.

        Measured on 103 stranded rows from two live runs: every one had `gate_action_id` set and
        `proceeded = false`. And a `proceeded = true` row is one where a box **was** authorised and
        may already have dispatched -- it can die after the tool committed and before `succeeded`
        is recorded -- so re-executing it is exactly the hazard the ledger exists to prevent.

        The conjunction is asserted as a phrase, not as two words that happen to both appear: a
        round pointed out that "intended **or** proceeded" would have passed the first version.
        """
        marker = "`proposed_call` (amended 2026-11-23, oaf-orchestrator#135) is the stored"
        self.assertIn(marker, self.flat, "the entry's field is not defined where expected")
        definition = self.flat.split(marker, 1)[1][:600]
        self.assertIn("is `intended` and still **gated**", definition)
        for part in ("`gate_action_id` set", "`approved`", "`used_at` null"):
            with self.subTest(part=part):
                self.assertIn(part, definition)
        self.assertNotIn(
            "whose `proceeded` is true",
            definition,
            "proceeded selects no stranded row and would serve a call that may already have run",
        )

    def test_the_proceeded_hazard_is_written_down(self) -> None:
        """Why the wrong condition is wrong, kept in the file so it is not re-derived.

        It is not merely that `proceeded` matches nothing; it is that what it *would* match is a
        row M9 must reconcile rather than an engine repeat.
        """
        self.assertIn("would be worse than empty", self.section)
        self.assertIn("103 stranded rows", self.section)
        self.assertRegex(self.section, r"M9's to \*\*reconcile\*\*, never an engine's to repeat")

    def test_null_is_not_a_safe_intermediate(self) -> None:
        """`"proposed_call": null` is still an unknown field to an older reader, and
        `extra="forbid"` rejects it. So both consumers accept before either producer emits -- the
        field omitted entirely, never sent as null. The first ordering said "serves None"."""
        self.assertIn("is not a safe intermediate step", self.section)
        self.assertIn("omitted entirely, not sent as null", self.section)

    def test_the_call_is_served_by_key_and_never_in_a_list(self) -> None:
        """A proposed call is model-generated text about to be executed, so it is outside content
        by the same definition that keeps `result` and `error` out of a page -- and more plainly
        than a result is. The list's validator must refuse it too, or the new field passes a guard
        that checks only the old two while breaking the principle behind it.
        """
        self.assertIn("served **only by `getOperation`**", self.flat)
        self.assertIn("never in a list", self.section)
        self.assertIn("extended to refuse `proposed_call` in a page", self.section)

    def test_the_engine_refuses_a_digest_mismatch(self) -> None:
        """A refusal, not a check. It is the one guard that holds if either side is wrong about
        what was approved, and it belongs to the side that executes."""
        self.assertIn("declines to execute", self.section)
        self.assertIn("args_digest", self.section)

    def test_the_storage_claim_is_retention_and_not_encryption(self) -> None:
        """**The correction that produced this wording.** The ruling said "encrypted like other run
        inputs"; M9 encrypts nothing, and run inputs are plain storage under `summary_only` nulling
        and `retain_until` deletion. A contract claiming encryption would be false and a reader
        would believe the wrong protection applies."""
        for claim in ("summary_only", "retain_until", "not encrypted"):
            with self.subTest(claim=claim):
                self.assertIn(claim, self.section)

    def test_the_summary_only_limit_is_stated(self) -> None:
        """A summary-only run still strands, because the call is data and data is nulled there.
        Written down rather than met by whoever's run strands anyway."""
        self.assertIn("summary-only run does not get it back", self.section)

    def test_the_ordering_is_stated_as_a_rule(self) -> None:
        """`extra="forbid"` means an older reader REJECTS an unknown field rather than ignoring it,
        so both directions must be readable before either is emitted. Emitting first is how every
        assistant run fails validation at once."""
        self.assertIn('extra="forbid"', self.section)
        for step in (
            "oaf-kernel declares both fields optional",
            "oaf-orchestrator bumps",
            "oaf-engines bumps",
        ):
            with self.subTest(step=step):
                self.assertIn(step, self.section_raw)
