# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The `oaf/assistant` platform package (oaf-orchestrator#6 item 2). From the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` cannot see this ruling: it adds no operation and no event, only how a package
already named elsewhere is signed, stored, pinned, mounted and read. The parts that would let the
assistant's box start without its tools again, or with tools from somewhere other than the run's
pins, are asserted here against the real contracts, with a floor on the text read so an unparsed
section fails instead of passing on nothing.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"

TICKET = "oaf-orchestrator#6"
HEADING = f"## Amendments (2026-11-20, {TICKET})"
STEPS = ("Build and sign", "Store", "Pin", "Freeze into the run", "Mount", "Read")
M15_NAMES = (
    "test_assistant_definition_pins_the_stored_assistant_package",
    "test_assistant_definition_pins_are_fixed_for_the_run",
    "test_assistant_definition_without_a_stored_assistant_package_is_unavailable",
)
MIN_CHARS = 800


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def block(text: str, heading: str) -> str:
    """From `heading` (a whole line) to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    hits = [i for i, ln in enumerate(lines) if ln == heading]
    if len(hits) != 1:
        raise AssertionError(f"{len(hits)} lines are {heading!r}, expected 1")
    out = []
    for ln in lines[hits[0] + 1 :]:
        m = re.match(r"^(#+) ", ln)
        if m and len(m.group(1)) <= level:
            break
        out.append(ln)
    body = "\n".join(out)
    if len(body) < MIN_CHARS:
        raise AssertionError(f"{heading!r} read only {len(body)} characters")
    return body


def step_cell(table: str, step: str) -> str:
    hits = [ln for ln in table.splitlines() if ln.startswith(f"| {step} |")]
    if len(hits) != 1:
        raise AssertionError(f"{len(hits)} rows for step {step!r}, expected 1")
    return flat(hits[0])


class AssistantPackage(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m15 = contract("M15")
        cls.sub = block(cls.m15, f"### The `oaf/assistant` package (amended 2026-11-20, {TICKET})")
        cls.m09 = block(contract("M09"), HEADING)
        cls.m05 = block(contract("M05"), HEADING)

    def test_every_step_has_one_row(self) -> None:
        for step in STEPS:
            with self.subTest(step=step):
                step_cell(self.sub, step)

    def test_signed_in_builtins_release_step_and_nowhere_else(self) -> None:
        cell = step_cell(self.sub, "Build and sign")
        self.assertIn("same signing step as `oaf/builtin`", cell)
        self.assertIn("--package assistant", cell)
        self.assertIn("No other workflow signs it", cell)

    def test_stored_as_an_installed_package(self) -> None:
        cell = step_cell(self.sub, "Store")
        for part in ("`installation_packages`", "`extension_archive`", "`extension_signature`"):
            with self.subTest(part=part):
                self.assertIn(part, cell)
        self.assertIn("`extension_archive`", flat(self.m05))

    def test_pins_carry_version_and_digest_and_are_fixed_per_run(self) -> None:
        s2 = flat(self.m15)
        self.assertIn(
            "`AssistantDefinition(prompt, platform_tools, tool_pins, tool_settings, memory_binding",
            s2,
        )
        row = [ln for ln in self.m15.splitlines() if ln.startswith("| `tool_pins`")]
        self.assertEqual(len(row), 1)
        for part in ("identity digest", "unchanged for that run"):
            with self.subTest(part=part):
                self.assertIn(part, row[0])

    def test_tool_settings_is_per_tool_and_empty_means_gated(self) -> None:
        """The field that makes a draft edit need no approval, and the two claims that bound it.

        Asserted here because this contract's field list is checked and its prose is not: without
        these, `tool_settings` could lose "empty means gated" or become a blanket switch and no test
        here would notice. OpenAgenticFramework#456.
        """
        row = [ln for ln in self.m15.splitlines() if ln.startswith("| `tool_settings`")]
        self.assertEqual(len(row), 1, "one row for tool_settings")
        for part in ("Absent or empty is every tool gated", "Per tool, never a sweep"):
            with self.subTest(part=part):
                self.assertIn(part, row[0])
        # The four draft tools are named; publishing is named with the bound that keeps it behind
        # a person (its change card, never `safe_after_untrusted`; OpenAgenticFramework#529), and
        # creating keeps its per-call approval.
        settings = flat(self.m15)
        for tool in ("agents.update_draft", "agents.add_tool", "agents.remove_tool", "agents.lock"):
            with self.subTest(tool=tool):
                self.assertIn(tool, settings)
        self.assertIn("`safe_after_untrusted = true`** (amended 2026-11-27", settings)
        self.assertIn("nothing is published without a person approving the card", settings)
        self.assertIn("Creating keeps its per-call approval", settings)
        self.assertIn("**Test runs the same way:**", settings)
        self.assertIn("`safe_after_untrusted` is `true` on every tool of the set", settings)
        self.assertIn("Tools that act outside the draft still ask", settings)

    def test_no_stored_package_refuses_the_box(self) -> None:
        self.assertIn("`platform.unavailable`", step_cell(self.sub, "Pin"))
        self.assertIn("`platform.unavailable`", flat(self.m09))

    def test_frozen_pins_recorded_before_the_box_starts(self) -> None:
        text = flat(self.m09)
        self.assertIn("`RunPins.packages` before `M10.start_box`", text)
        self.assertIn("`M05.package_mounts` admits only packages", text)

    def test_mounted_by_pins_and_no_image_path(self) -> None:
        cell = step_cell(self.sub, "Mount")
        self.assertIn("`/oaf/packages/<64 hex>/`", cell)
        self.assertIn("No image carries `/opt/oaf/assistant`", cell)

    def test_assistant_dir_is_only_a_development_fallback(self) -> None:
        cell = step_cell(self.sub, "Read")
        self.assertIn("**development fallback only**", cell)
        # The fallback must not be a way in without a pin, in production or anywhere.
        self.assertIn("An assistant spec with no `oaf/assistant` pin is refused", cell)
        self.assertIn("in every environment", cell)
        self.assertIn("must still have the pin's identity digest", cell)
        self.assertIn("can never supply a package the run did not pin", cell)

    def test_engine_reads_and_verifies_the_pin_mount(self) -> None:
        cell = step_cell(self.sub, "Read")
        for part in (
            "from the mount of its `oaf/assistant` pin",
            "verified against the run's mounted trust root",
            "accepts only package `oaf/assistant` signed by publisher `oaf`",
        ):
            with self.subTest(part=part):
                self.assertIn(part, cell)

    def test_section_7_names(self) -> None:
        m = re.search(r"^## 7\. .*?(?=^## )", self.m15, re.M | re.S)
        self.assertIsNotNone(m)
        for name in M15_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"- `{name}`", m.group(0))


if __name__ == "__main__":
    unittest.main()
