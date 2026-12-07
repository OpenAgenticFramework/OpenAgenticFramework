# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A system run's credential-free hosts and the caps on their routes (glue#379, oaf-kernel#239).

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and the amendment lists. It does not notice a
`BoxSpec` field the models line forgot, a cap written as a different number, or a refusal code named
in the broker and missing from section 5. oaf-kernel#239 builds the field and its tests from this
text alone, so each rule is asserted here against the real contract, with a floor on how much text
was read so an unparsed section fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
TICKET = "OpenAgenticFramework#379"
NEW_CODES = {
    "broker.response_too_large": "502",
    "broker.upstream_timeout": "504",
    "broker.redirect_refused": "502",
}
TEST_NAMES = (
    "test_system_box_credential_free_host_admitted",
    "test_system_box_unlisted_host_refused",
    "test_system_box_free_route_refuses_any_method_but_get",
    "test_system_box_free_route_response_over_25_mib_refused",
    "test_system_box_free_route_times_out_after_30_s",
    "test_system_box_free_route_follows_five_redirects_each_rechecked",
    "test_system_box_free_route_refuses_a_redirect_to_an_unlisted_or_private_host",
    "test_system_box_free_route_refuses_a_sixth_redirect",
    "test_credential_free_hosts_refused_on_another_box_kind_or_as_a_bad_name",
)
MIN_CHARS = 2000


def m10() -> str:
    (f,) = CONTRACTS.glob("M10-*.md")
    return f.read_text()


def section(text: str, number: int) -> str:
    m = re.search(rf"^## {number}\. ", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^## ", rest, re.M)
    return rest[: end.start()] if end else rest


def subsection(text: str, heading_start: str) -> str:
    m = re.search(rf"^### {re.escape(heading_start)}", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^##", rest, re.M)
    return rest[: end.start()] if end else rest


def bullet(text: str, label: str) -> str:
    """One top-level `- **<label>**` bullet, with its indented sub-bullets."""
    m = re.search(rf"^- \*\*{re.escape(label)}\*\*", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^(- |#)", rest, re.M)
    return rest[: end.start()] if end else rest


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


class CredentialFreeHosts(unittest.TestCase):
    def setUp(self) -> None:
        self.text = m10()
        self.s2 = section(self.text, 2)
        self.s5 = section(self.text, 5)
        self.s7 = section(self.text, 7)
        self.broker = subsection(self.text, "The broker (")
        for name, part in (("2", self.s2), ("5", self.s5), ("7", self.s7), ("broker", self.broker)):
            self.assertGreater(len(part), MIN_CHARS, f"section {name} was not parsed")

    def test_boxspec_carries_the_field(self) -> None:
        models = flat(self.s2.split("- `WorkspaceSnapshot(")[0])
        self.assertIn("credential_free_hosts: list[str]", models)

    def test_the_field_is_system_only_and_set_by_m9(self) -> None:
        block = flat(bullet(self.s2, "A system box's credential-free hosts"))
        self.assertGreater(len(block), 400)
        for phrase in ('kind="system"', "box.start_failed", "plain lowercase DNS name",
                       "free.<host>", "M9", "allowed_hosts"):
            self.assertIn(phrase, block)

    def test_the_caps(self) -> None:
        block = flat(bullet(self.broker, "A system box's free routes"))
        self.assertGreater(len(block), 1000)
        for phrase in ("`GET` only", "broker.path_refused", "25 MiB", "26,214,400",
                       "broker.response_too_large", "30 s", "broker.upstream_timeout",
                       "at most 5 followed", "sixth redirect", "broker.redirect_refused", "address check", "credential_free"):
            self.assertIn(phrase, block, phrase)

    def test_every_never_follows_rule_names_the_exception(self) -> None:
        # Each place that says the broker follows no redirect must carve out the system box's free
        # routes within the same rule, or the contract gives oaf-runner two opposite rules.
        hits = 0
        for part in (self.s2, self.broker, section(self.text, 6)):
            body = flat(part)
            for m in re.finditer(r"broker never follows|never followed|never follows it", body):
                hits += 1
                window = body[m.start(): m.start() + 300]
                self.assertIn("system box's free routes", window, window)
        self.assertGreaterEqual(hits, 4)

    def test_unlisted_host_is_not_bound(self) -> None:
        block = flat(bullet(self.broker, "A system box's free routes"))
        self.assertIn("broker.destination_not_bound", block)

    def test_each_new_code_has_status_en_and_es(self) -> None:
        for code, status in NEW_CODES.items():
            rows = [r for r in self.s5.splitlines() if r.startswith(f"| `{code}` |")]
            self.assertEqual(len(rows), 1, code)
            cells = [c.strip() for c in rows[0].strip("|").split("|")]
            self.assertEqual(len(cells), 4, code)
            self.assertEqual(cells[1], status, code)
            self.assertTrue(cells[2].startswith("oaf-broker: "), code)
            self.assertTrue(cells[3].startswith("oaf-broker: "), code)
            self.assertNotEqual(cells[2], cells[3], code)
            self.assertIn(code, flat(self.broker), code)

    def test_section_7_names_the_tests(self) -> None:
        for name in TEST_NAMES:
            self.assertIn(f"`{name}`", self.s7, name)

    def test_dated_amendment_cites_the_ticket(self) -> None:
        self.assertRegex(self.text, re.compile(
            rf"^## Amendments \(2026-11-20, {re.escape(TICKET)}\)", re.M))


if __name__ == "__main__":
    unittest.main()
