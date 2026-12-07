# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The slices 3 and 4 contract amendments (OpenAgenticFramework#267, rulings S30-1 to S30-8). Run from
the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events and amendment lists, but not error codes or the specific
values a slice promises. The kernel catalogue is built from section 5 rows (S31), and S31 to S38
build to the values below, so each is asserted here against the real contracts directory. The row
reader is the slice 2 test's, so its floor on rows read applies here too.
"""

import re
import unittest
from pathlib import Path

from test_slice2_contracts import CONTRACTS, MIN_ROWS, RULINGS, rows

# S30-8: each new code, the contract whose section 5 defines it, and its status.
NEW_CODES = {
    "github.review_failed": ("M05", "409"),
    "thread.key_invalid": ("M06", "400"),
    "thread.busy": ("M09", "409"),
    "run.idempotency_conflict": ("M09", "409"),
}
# Named by S30-8 but already defined before slices 3 and 4; they must not be added a second time.
EXISTING_CODES = {"agent.memory_off": ("M06", "409"), "thread.not_found": ("M06", "404")}
RULING_COUNT = 8


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def subsection(text: str, heading: str) -> str:
    """The text under a `### heading`, or a bold-lead paragraph or bullet, up to the next `##`/`###` heading."""
    m = re.search(rf"^[ ]*(?:- )?(?:### |\*\*){re.escape(heading)}", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^#{2,3} ", rest, re.M)
    return rest[: end.start()] if end else rest


class Slice34Codes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = rows()

    def test_rows_were_read(self) -> None:
        n = sum(len(v) for v in self.rows.values())
        self.assertGreaterEqual(n, MIN_ROWS, f"only {n} section 5 rows read: a table moved or was not parsed")

    def test_each_code_is_defined_once_by_its_owner_with_its_status_and_en_and_es(self) -> None:
        for code, (owner, status) in {**NEW_CODES, **EXISTING_CODES}.items():
            with self.subTest(code=code):
                found = self.rows.get(code, [])
                self.assertEqual(len(found), 1, f"{code}: defined {len(found)} times: {found}")
                module, got_status, en, es = found[0]
                self.assertEqual(module, owner)
                self.assertEqual(got_status, status)
                self.assertTrue(en, f"{code}: empty en")
                self.assertTrue(es, f"{code}: empty es")
                self.assertNotEqual(en, es, f"{code}: es is a copy of en")


class Slice34Values(unittest.TestCase):
    """The values other slices 3 and 4 tickets build to, each in the subsection that owns it."""

    def test_m06_threads_subset(self) -> None:
        s = subsection(contract("M06"), "Threads in slices 3 and 4")
        self.assertIn("[A-Za-z0-9._:-]", s)
        self.assertIn("1 to 120", s)
        self.assertIn("(tenant_id, agent_id, creator_user_id, thread_key)", s)
        self.assertIn("(thread_id, run_id, role)", s)
        for op in ("open_thread", "load_conversation", "append_turns"):
            self.assertRegex(s, rf"async def {op}\(", f"{op} is not declared in the slice subset")
        self.assertIn("an admin may **read**", s)
        self.assertIn("ThreadMessage(seq: int,", s)
        self.assertIn("**History is ordered by `seq`, never by `created_at`**", s)

    def test_m06_public_reads_and_deferrals(self) -> None:
        s = subsection(contract("M06"), "Memory in slices 3 and 4")
        self.assertIn("`listThreads(agent_id)`", s)
        self.assertIn("`listThreadMessages(thread_id)`", s)
        self.assertIn("`createThread`, `appendThreadMessages`", s)

    def test_m09_lock_idempotency_and_untrusted_mark(self) -> None:
        s = subsection(contract("M09"), "Slices 3 and 4 additions")
        for needle in ("`run_threads`", "FOR UPDATE", "`thread.busy`", "`agent.memory_off`",
                       "thread_append_pending", "`Idempotency-Key`", "`run.idempotency_conflict`",
                       "**24 hours**", "untrusted_input?: true", "**Claim the idempotency key first**"):
            with self.subTest(needle=needle):
                self.assertIn(needle, s)
        self.assertIn("thread_id: str | None = None", contract("M09"))
        # Review round 1: the key is claimed before the thread lock, never after it.
        self.assertLess(s.index("**Claim the idempotency key first**"), s.index("**Only then** lock"))

    def test_m07_conversation_caps_descriptor_and_branch(self) -> None:
        s = subsection(contract("M07"), "The minimal engine in slices 3 and 4")
        self.assertIn("conversation: tuple[ConversationTurn, ...] = ()", s)
        self.assertIn("**50**", s)
        self.assertIn("**64 KiB**", s)
        self.assertIn("[system, *conversation, user]", s)
        self.assertIn("`minimal@0.3.0`", s)
        self.assertIn("oaf/run-<the 32 hex characters of the run id>", s)
        self.assertNotIn("last 8 characters of run_id>`: the one", contract("M07"),
                         "run_branch's docstring still names the slice 2 tail")

    def test_m05_tools_marker_and_routes(self) -> None:
        s = subsection(contract("M05"), "Slices 3 and 4 additions")
        for needle in ("`github.get_pull_request_files`", "`github.post_pull_request_review`",
                       "<!-- oaf-run:<run_id> -->", "`Verdict: <verdict>`", "**64 KiB**", "**512 KiB**",
                       "`patch_cut`", "`result_cut`", "`page_limit`", "1 to 60,000", "`GET /user`",
                       "`/repos/{repository}/pulls/{number}/files`",
                       "`/repos/{repository}/pulls/{number}/reviews`", "`[1-9][0-9]{0,9}`",
                       "**exact final line**", "`<!-- oaf-run:` anywhere (`tool.input_invalid`)",
                       "**Stated limit: the marker is not proof.**"):
            with self.subTest(needle=needle):
                self.assertIn(needle, s)
        self.assertIn("`[1-9][0-9]{0,9}`", subsection(contract("M10"), "The `{number}` placeholder"))

    def test_factory_driver_record(self) -> None:
        s = subsection((CONTRACTS / "README.md").read_text(), "The factory driver")
        for needle in ("`oaf:build`", "`oaf:building`", "`oaf:reviewed`", "`oaf:failed`",
                       "`write`, `maintain` or `admin`", "<claim_id>:<stage>", "`untrusted_input: true`",
                       "`pull_request` property", "own GitHub login", "stage's **snapshot**",
                       "65,536-character limit", "**less than 23 hours**", "**adopts**",
                       "`input.factory.claim_id`", "**even if it posted a review**",
                       "`<lock dir>/<owner>__<name>.lock`", "`~/.oaf-factory/locks`",
                       "**voids the claim**", "**whole `startRun` body**",
                       "**add `oaf:building` first, then remove\n    `oaf:build`**",
                       "**first** `run.tool_call.completed`", "input `number` is the implementer's pull request"):
            with self.subTest(needle=needle):
                self.assertIn(needle, s)


class Slice34Rulings(unittest.TestCase):
    def test_every_ruling_is_written_and_cited(self) -> None:
        rulings = RULINGS.read_text()
        readme = (CONTRACTS / "README.md").read_text()
        contracts = "".join(f.read_text() for f in CONTRACTS.glob("M[0-9][0-9]-*.md"))
        for n in range(1, RULING_COUNT + 1):
            rid = f"S30-{n}"
            with self.subTest(ruling=rid):
                self.assertRegex(rulings, rf"(?m)^\| {rid} \|", f"{rid} has no row in rulings.md")
                self.assertRegex(readme, rf"(?m)\| {rid} \|$", f"{rid} is not in the README's slices 3 and 4 table")
                if rid != "S30-7":  # the driver is recorded in the README, not in a module contract
                    self.assertRegex(contracts, rf"\b{rid}\b", f"{rid} is cited by no contract")
        self.assertNotRegex(rulings, rf"(?m)^\| S30-{RULING_COUNT + 1} \|", "a new ruling needs the tests updated")

    def test_every_amended_contract_lists_its_slices_3_and_4_amendments(self) -> None:
        for prefix in ("M05", "M06", "M07", "M09", "M10"):
            with self.subTest(contract=prefix):
                self.assertRegex(contract(prefix), r"(?m)^## Slices 3 and 4 amendments \(2026-11-12, S30\)$")


if __name__ == "__main__":
    unittest.main()
