# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The identity-refusal check (check 9) of `scripts/contracts/check_contracts.py`
(OpenAgenticFramework#170). Run from the root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

`plant_faults.py` already proves the main failures the check exists to find: a row that names a
second identity-refusal code, a row that answers one and is in neither the mapping nor the
exemptions, a renamed heading that makes the mapping unreadable, and the shapes that hide a row from
the check (a bare code or key, a duplicate row, a second table). What its plants cannot cover is
the check passing *because it checked nothing* — the shapes where a mapping is read but is empty,
hollow, or silently satisfied — and those are the paths a broken check would take without a sound.
A check whose failure mode is silence is indistinguishable from the healthy case, so they are
asserted here, against the real contracts directory.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "contracts" / "check_contracts.py"
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
WALKTHROUGH = ROOT / "docs" / "overview" / "README.md"
M02 = "M02-tenancy.md"
HEADING = '### Identity refusals: one code for "not yours" and "no such id"'


def run(contracts: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(CHECK), str(contracts), str(WALKTHROUGH)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def counts(stdout: str) -> tuple[int, int, int]:
    """(mapping tables, rows, declared cells) from the check's own count line."""
    m = re.search(
        r"identity refusals: (\d+) mapping tables, (\d+) rows, (\d+) declared cells", stdout
    )
    assert m, f"no identity-refusal count line in:\n{stdout}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def identity_fails(stdout: str) -> list[str]:
    return [l for l in stdout.splitlines() if l.startswith("FAIL [identity]")]


class IdentityRefusalCheck(unittest.TestCase):
    """Each test edits a throwaway copy of the contracts and reads what the check says about it."""

    def check_with(self, *edits: tuple[str, str]) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "contracts"
            shutil.copytree(CONTRACTS, copy)
            target = copy / M02
            text = target.read_text()
            for old, new in edits:
                self.assertIn(old, text, f"the text this test edits has moved: {old[:70]}")
                self.assertEqual(1, text.count(old), f"not unique: {old[:70]}")
                text = text.replace(old, new, 1)
            target.write_text(text)
            return run(copy)

    def test_passes_on_this_branch_having_actually_read_the_mapping(self):
        r = run(CONTRACTS)
        tables, rows, cells = counts(r.stdout)
        self.assertEqual([], identity_fails(r.stdout))
        self.assertEqual(0, r.returncode, r.stdout)
        # a pass that read no mapping would be indistinguishable from a healthy one
        self.assertGreaterEqual(tables, 1)
        self.assertGreaterEqual(rows, 11)
        self.assertGreaterEqual(cells, 20)
        # every row is asserted in at least one of the two tables that repeat it
        self.assertGreaterEqual(cells, rows)

    def test_a_deleted_mapping_row_fails_the_floors(self):
        """The leak was two rows nobody had mapped. Deleting a row must not read as nothing to do."""
        # The mapping row, read as it stands: since glue#57 made the operation public, section 2's
        # operation table has a row with the same first cell, so the `(403)` is what tells them
        # apart. Reading it beats pinning the text, which went stale the first time the row changed.
        rows = [
            l + "\n"
            for l in (CONTRACTS / M02).read_text().splitlines()
            if l.startswith("| `issue_install_delegation` |") and "(403)" in l
        ]
        self.assertEqual(1, len(rows), "the mapping row for issue_install_delegation moved")
        (row,) = rows
        r = self.check_with((row, ""))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(any("expected at least" in l for l in identity_fails(r.stdout)), r.stdout)

    def test_an_empty_mapping_table_is_not_a_clean_pass(self):
        """A subsection that is there with no rows under it reads 1 table and must still fail."""
        header = "| Operation (section 2) | `operationId` | The one code | Notes |\n|---|---|---|---|\n"
        r = self.check_with((header + "| `get_buyer_tenant`", header + "\n| `get_buyer_tenant`"))
        self.assertNotEqual(0, r.returncode)
        tables, rows, _ = counts(r.stdout)
        self.assertEqual((1, 0), (tables, rows), r.stdout)
        self.assertTrue(any("expected at least" in l for l in identity_fails(r.stdout)), r.stdout)

    def test_a_vocabulary_with_no_codes_fails_instead_of_checking_nothing(self):
        """With an empty vocabulary every "names no second code" assertion is vacuously true."""
        r = self.check_with(("**Identity-refusal codes:**", "**Identity refusal codes:**"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("no '**Identity-refusal codes:**' paragraph" in l for l in identity_fails(r.stdout)),
            r.stdout,
        )

    def test_a_declared_code_with_no_row_in_section_5_fails(self):
        """A code with no status and no en/es message is not a code the API can answer."""
        r = self.check_with(("`tenant.export_not_found`.", "`tenant.export_not_found`, `tenant.invented`."))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("tenant.invented has no row in section 5" in l for l in identity_fails(r.stdout)),
            r.stdout,
        )

    def test_a_mapping_row_naming_two_codes_fails(self):
        """"One code for both" is the rule; a mapping that offers a choice has not stated it."""
        r = self.check_with(("| `delete_buyer_tenant` | `deleteBuyerTenant` | `tenant.not_found` (404) |",
                             "| `delete_buyer_tenant` | `deleteBuyerTenant` | `tenant.not_found` or `tenant.not_parent` (404) |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("must name exactly one identity-refusal code" in l for l in identity_fails(r.stdout)),
            r.stdout,
        )

    def test_the_mapping_must_name_an_operation_both_tables_have(self):
        """A mapping row for an operation no table carries asserts nothing about either."""
        r = self.check_with(("| `get_buyer_tenant` | `getBuyerTenant` |", "| `get_buyer_tenants` | `getBuyerTenant` |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("has no row in section 2's table" in l for l in identity_fails(r.stdout)), r.stdout
        )

    def test_section_2_is_checked_and_not_only_the_http_table(self):
        """The HTTP table is the most-copied statement; section 2 is the one that had both codes."""
        r = self.check_with((
            "| `suspend_buyer`, `reactivate_buyer` | `oaf-api` | `session`, `api_key` (publisher) | yes | `tenant.not_parent`,",
            "| `suspend_buyer`, `reactivate_buyer` | `oaf-api` | `session`, `api_key` (publisher) | yes | `tenant.not_found`, `tenant.not_parent`,",
        ))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("section 2 gives suspend_buyer" in l for l in identity_fails(r.stdout)), r.stdout
        )
        self.assertTrue(
            any("section 2 gives reactivate_buyer" in l for l in identity_fails(r.stdout)),
            f"both operations share that row and both must be reported:\n{r.stdout}",
        )

    def test_a_row_that_names_no_identity_code_at_all_fails(self):
        """Dropping the code is as wrong as naming two: the row then answers nothing stated."""
        r = self.check_with(("| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | — | `TenantState` | `tenant.not_found` |",
                             "| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | — | `TenantState` | — |"))
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("no identity-refusal code" in l for l in identity_fails(r.stdout)), r.stdout
        )

    def test_an_errors_cell_of_same_is_resolved_to_the_row_above(self):
        """The HTTP table writes `same` rather than repeating the codes. Read literally, `same`
        names no code, and every row written that way would pass whatever it actually answers."""
        r = self.check_with((
            "| POST | `/v1/support-grants/{grant_id}/approval` | `approveSupportGrant` | — | `SupportGrant` | `tenant.grant_not_found`, `tenant.grant_invalid_state` |",
            "| POST | `/v1/support-grants/{grant_id}/approval` | `approveSupportGrant` | — | `SupportGrant` | `tenant.grant_not_found`, `tenant.not_found`, `tenant.grant_invalid_state` |",
        ))
        self.assertNotEqual(0, r.returncode)
        reported = identity_fails(r.stdout)
        self.assertTrue(any("gives approveSupportGrant" in l for l in reported), r.stdout)
        self.assertTrue(
            any("gives rejectSupportGrant" in l for l in reported),
            f"the `same` row inherits the fault and must be reported too:\n{r.stdout}",
        )

    def test_an_exemption_cannot_silence_a_mapped_operation(self):
        """Otherwise the cheapest way to pass is to declare the oracle not an identity refusal."""
        r = self.check_with(
            ("**Not an identity refusal:** `get_tenant_state`",
             "**Not an identity refusal:** `suspendBuyerTenant`, `get_tenant_state`"),
            ("| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.invalid_state` |",
             "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_found`, `tenant.invalid_state` |"),
        )
        self.assertNotEqual(0, r.returncode)
        self.assertTrue(
            any("gives suspendBuyerTenant" in l for l in identity_fails(r.stdout)), r.stdout
        )

    def test_a_state_code_beside_the_identity_code_is_accepted(self):
        """The rule does not collapse state refusals: a row names its one identity code *and*
        whatever state codes it has, so a check that refused those would force the wrong fix."""
        r = self.check_with((
            "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.invalid_state` |",
            "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.invalid_state`, `tenant.suspended` |",
        ))
        self.assertEqual([], identity_fails(r.stdout), r.stdout)
        self.assertEqual(0, r.returncode, r.stdout)

    def assertReported(self, r, fragment):
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertTrue(any(fragment in l for l in identity_fails(r.stdout)), r.stdout)

    GET_ROW = "| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | — | `TenantState` | `tenant.not_found` | `session`, `api_key` |\n"
    OPERATOR_ROW = "| `setWorkspacePublisherStatus` | `{is_publisher}` | same row | `tenant.not_found`, `tenant.invalid_state` |"

    def test_an_exempt_row_naming_two_codes_fails(self):
        """An exemption skips the mapping, never the one-code rule."""
        r = self.check_with((self.OPERATOR_ROW,
                             self.OPERATOR_ROW.replace("`tenant.not_found`,", "`tenant.not_found`, `tenant.not_parent`,")))
        self.assertReported(r, "setWorkspacePublisherStatus names ['tenant.not_found', 'tenant.not_parent']")

    def test_an_exempt_row_naming_one_code_passes(self):
        """The control for the test above: the exemption itself is still honoured."""
        r = run(CONTRACTS)
        self.assertFalse(any("setWorkspacePublisherStatus" in l for l in identity_fails(r.stdout)), r.stdout)

    def test_a_code_without_backticks_is_still_read(self):
        """A second code written bare is still answered; every backtick reader would skip it."""
        row = "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.invalid_state` |"
        r = self.check_with((row, row.replace("`tenant.not_parent`,", "`tenant.not_parent`, tenant.not_found,")))
        self.assertReported(r, "suspendBuyerTenant writes ['tenant.not_found'] without backticks")

    def test_a_second_row_for_one_operation_fails(self):
        """The later, clean row would replace the one naming two codes, and nothing else would see it."""
        bad = self.GET_ROW.replace("`tenant.not_found` |", "`tenant.not_found`, `tenant.not_parent` |", 1)
        r = self.check_with((self.GET_ROW, bad + self.GET_ROW))
        self.assertReported(r, "section 3's table has two rows for getBuyerTenant")

    def test_an_operation_id_without_backticks_fails(self):
        """Read as no operation, its row would be in neither the mapping nor the sweep."""
        extra = "| GET | `/v1/buyer-tenants/{buyer_id}/y` | getBuyerY | — | `X` | `tenant.not_parent` | `session` |\n"
        r = self.check_with((self.GET_ROW, self.GET_ROW + extra))
        self.assertReported(r, "a row whose key 'getBuyerY' is not backticked")

    def test_a_mapping_status_that_disagrees_with_section_5_fails(self):
        r = self.check_with(("| `suspend_buyer` | `suspendBuyerTenant` | `tenant.not_parent` (403) |",
                             "| `suspend_buyer` | `suspendBuyerTenant` | `tenant.not_parent` (404) |"))
        self.assertReported(r, "gives tenant.not_parent status 404; section 5 says 403")

    def test_a_second_http_table_under_the_same_header_fails_and_is_read(self):
        """A table later in section 3 with the same header is a row added out of sight: it fails for
        being there, and its rows are swept as well."""
        later = ("### More routes\n\n| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |\n"
                 "|---|---|---|---|---|---|---|\n"
                 "| GET | `/v1/tenant/exports/{export_id}/parts` | `getTenantExportParts` | — | `X` | `tenant.export_not_found` | `session` |\n\n")
        r = self.check_with((HEADING, later + HEADING))
        self.assertReported(r, "2 tables under section 3's operation-table header")
        self.assertReported(r, "section 3's getTenantExportParts answers an identity-refusal code")

    def test_a_second_mapping_table_fails(self):
        header = "| Operation (section 2) | `operationId` | The one code | Notes |\n|---|---|---|---|\n"
        r = self.check_with(("**Not an identity refusal:**",
                             header + "| `get_buyer_tenant` | `getBuyerTenant` | `tenant.not_found` (404) | |\n\n"
                             "**Not an identity refusal:**"))
        self.assertReported(r, "2 mapping tables")

    def test_a_contract_without_the_subsection_is_left_alone(self):
        """Only M02 declares a mapping today; the other seventeen must not be made to fail."""
        r = run(CONTRACTS)
        tables, _, _ = counts(r.stdout)
        self.assertEqual(1, tables, "a second contract declared a mapping: raise the floors")
        self.assertEqual(0, r.returncode, r.stdout)


if __name__ == "__main__":
    unittest.main()
