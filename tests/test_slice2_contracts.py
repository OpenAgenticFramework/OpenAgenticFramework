# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The slice 2 contract amendments (OpenAgenticFramework#253, rulings S10-1 to S10-7). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events and amendment lists, but not error codes: nothing there
notices a code that slice 2 promised and no contract defines, a code defined by two contracts with
two statuses, or a row whose `es` cell was left empty. The kernel catalogue is built from these
rows (S11), so each one is asserted here against the real contracts directory, with a floor on how
many rows were read so an unparsed table fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
RULINGS = ROOT / "docs" / "architecture" / "rulings.md"

# S10-7: each new code and the contract whose section 5 defines it.
NEW_CODES = {
    "connection.repository_invalid": "M05",
    "tool.path_outside_workspace": "M05",
    "tool.file_too_large": "M05",
    "git.push_failed": "M05",
    "git.nothing_to_commit": "M05",
    "github.forbidden": "M05",
    "github.not_found": "M05",
    "github.validation_failed": "M05",
    "git.checkout_failed": "M07",
    "broker.git_ref_refused": "M10",
}
# Named by S10-7 but already defined before slice 2; they must not be added a second time.
EXISTING_CODES = {"connection.kind_not_found": "M05", "vault.not_bound_to_run": "M03"}
ROW = re.compile(r"^\| `([a-z][a-z_]*\.[a-z_]+)` \| (\d{3}) \| ([^|]*) \| ([^|]*) \|$", re.M)
MIN_ROWS = 300  # every section 5 row of every contract; 368 on 2026-11-11


def errors_section(text: str) -> str:
    m = re.search(r"^## 5\. Errors$", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^## ", rest, re.M)
    return rest[: end.start()] if end else rest


def rows() -> dict[str, list[tuple[str, str, str, str]]]:
    """{code: [(module, status, en, es), ...]} over every contract's section 5."""
    out: dict[str, list[tuple[str, str, str, str]]] = {}
    for f in sorted(CONTRACTS.glob("M[0-9][0-9]-*.md")):
        for code, status, en, es in ROW.findall(errors_section(f.read_text())):
            out.setdefault(code, []).append((f.name[:3], status, en.strip(), es.strip()))
    return out


class Slice2Codes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = rows()

    def test_rows_were_read(self) -> None:
        n = sum(len(v) for v in self.rows.values())
        self.assertGreaterEqual(n, MIN_ROWS, f"only {n} section 5 rows read: a table moved or was not parsed")

    def test_each_new_code_is_defined_once_by_its_owner_with_en_and_es(self) -> None:
        for code, owner in {**NEW_CODES, **EXISTING_CODES}.items():
            with self.subTest(code=code):
                found = self.rows.get(code, [])
                self.assertEqual(len(found), 1, f"{code}: defined {len(found)} times: {found}")
                module, _status, en, es = found[0]
                self.assertEqual(module, owner)
                self.assertTrue(en, f"{code}: empty en")
                self.assertTrue(es, f"{code}: empty es")
                self.assertNotEqual(en, es, f"{code}: es is a copy of en")

    def test_broker_code_carries_the_broker_prefix_in_both_languages(self) -> None:
        _m, status, en, es = self.rows["broker.git_ref_refused"][0]
        self.assertEqual(status, "403")
        self.assertTrue(en.startswith("oaf-broker: ") and es.startswith("oaf-broker: "))


class Slice2Rulings(unittest.TestCase):
    def test_every_ruling_is_written_and_cited(self) -> None:
        rulings = RULINGS.read_text()
        readme = (CONTRACTS / "README.md").read_text()
        contracts = "".join(f.read_text() for f in CONTRACTS.glob("M[0-9][0-9]-*.md"))
        for n in range(1, 8):
            rid = f"S10-{n}"
            with self.subTest(ruling=rid):
                self.assertRegex(rulings, rf"(?m)^\| {rid} \|", f"{rid} has no row in rulings.md")
                self.assertRegex(readme, rf"(?m)\| {rid} \|$", f"{rid} is not in the README's slice 2 table")
                self.assertRegex(contracts, rf"\b{rid}\b", f"{rid} is cited by no contract")
        self.assertNotRegex(rulings, r"(?m)^\| S10-8 \|", "a ruling beyond S10-7 needs the tests updated")


if __name__ == "__main__":
    unittest.main()
