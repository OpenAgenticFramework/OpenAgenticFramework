# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The assistant's model list (OpenAgenticFramework#653). From the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` sees that `listModels` resolves and that M15's index row names it; it cannot see the parts that decide whether the tool is usable or safe. Those are
asserted here against the real contracts:

* the operation is **reachable** by the assistant's box: a `run (on-behalf-of)` in M04's own Kinds
  column and in `ASSISTANT_ALLOWED_OPERATIONS`;
* **"cheaper" is the server's answer**, both rates compared, and never the model's memory;
* an unknown price is `null` and never `0`, and every empty answer carries its reason;
* the prompt lines follow the run's pins, which are fixed when the prompt is not.

Each read has a floor on the text, so a renamed heading or an unparsed section fails here instead
of passing on nothing.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"

TICKET = "OpenAgenticFramework#653"
HEADING = f"## Amendments (2026-11-28, {TICKET})"
MIN_CHARS = 800

# The names section 7 of M15 must carry, one per claim this amendment makes that a suite can reach.
M15_NAMES = (
    "test_list_models_tool_passes_its_arguments_through_in_the_price_order",
    "test_assistant_prompt_asks_for_the_tools_capability",
    "test_list_models_tool_reports_each_rate_as_its_source_row_has_it",
    "test_list_models_tool_answers_the_reference_row",
    "test_assistant_prompt_sets_only_a_model_that_meets_every_requirement",
    "test_assistant_prompt_resolves_a_named_provider_to_its_exact_id",
    "test_list_models_tool_reads_providers_once_and_only_without_a_provider_id",
    "test_assistant_prompt_with_no_current_model_says_so_and_compares_nothing",
    "test_list_models_tool_answers_the_reason_it_is_empty",
    "test_list_models_is_not_gated_and_carries_no_setting",
    "test_model_list_prompt_is_served_only_to_a_run_whose_pins_carry_the_tool",
    "test_a_model_change_on_a_published_target_still_raises_its_card",
)


def contract(prefix: str) -> str:
    (f,) = CONTRACTS.glob(f"{prefix}-*.md")
    return f.read_text()


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def block(text: str, heading: str, floor: int = MIN_CHARS) -> str:
    """From `heading` (a whole line) to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    hits = [i for i, ln in enumerate(lines) if ln == heading]
    if len(hits) != 1:
        raise AssertionError(f"{len(hits)} lines are {heading!r}, expected 1")
    out = []
    for ln in lines[hits[0] + 1:]:
        m = re.match(r"^(#+) ", ln)
        if m and len(m.group(1)) <= level:
            break
        out.append(ln)
    body = "\n".join(out)
    if len(body) < floor:
        raise AssertionError(f"{heading!r} read only {len(body)} characters, floor {floor}")
    return body


def row(text: str, start: str) -> str:
    """The one table row starting with `start`, flattened."""
    hits = [ln for ln in text.splitlines() if ln.startswith(start)]
    if len(hits) != 1:
        raise AssertionError(f"{len(hits)} rows start with {start!r}, expected 1")
    return flat(hits[0])


def tool_operations(text: str) -> dict:
    """{tool or step: the operations its row names}, from every tool-to-operation table of M15.

    Read exactly as `check_contracts.py` reads them, so a row this sees is a row that check sees.
    """
    out = {}
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("| Tool or tool step"):
            continue
        for ln in lines[i + 2:]:
            if not ln.startswith("|"):
                break
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if len(cells) < 2:
                continue
            for tool in re.findall(r"`([a-z][\w.]*)`", cells[0]):
                out.setdefault(tool, set()).update(re.findall(r"`([a-z]\w*)`", cells[1]))
    return out


class Reads(unittest.TestCase):
    """Assert against a flattened contract block without printing the block on failure.

    A failure that dumps eight kilobytes of contract is a failure nobody reads, and the needle is
    the whole of what went wrong.
    """

    where = ""

    def says(self, text: str, needle: str) -> None:
        self.assertTrue(needle in text, f"{self.where} does not say {needle!r}")


class ModelList(Reads):
    where = f"the {TICKET} amendment"

    @classmethod
    def setUpClass(cls) -> None:
        cls.m15 = contract("M15")
        cls.m04 = contract("M04")
        cls.sub15 = flat(block(cls.m15, HEADING))
        cls.sub04 = flat(block(cls.m04, HEADING))


class Reachable(ModelList):
    """The tool can make its two calls."""

    def test_the_tool_and_its_step_name_their_operations(self) -> None:
        ops = {k: v for k, v in tool_operations(self.m15).items()
               if k.startswith("providers.list_models")}
        self.assertEqual({"providers.list_models": {"listModels"},
                          "providers.list_models.providers": {"listProviders"}}, ops)

    def test_section_3_names_the_tool_in_the_platform_provided_set(self) -> None:
        tools = block(self.m15, "### Platform-provided tools")
        self.says(tools, f"Models (amended 2026-11-28, {TICKET}): `providers.list_models`")

    def test_the_allowed_operations_gain_it_and_the_two_lists_stay_equal(self) -> None:
        self.says(self.sub15, "`ASSISTANT_ALLOWED_OPERATIONS` gains `listModels` and `listProviders`, "
                              "and `test_allowed_operations_equal_the_tool_list`")

    def test_m04_admits_an_on_behalf_of_run_on_both_routes(self) -> None:
        """R20: the owner's own Kinds column is what admits the call."""
        self.says(row(self.m04, "| `GET /v1/models` |"), "run (on-behalf-of)")
        self.says(row(self.m04, "| `GET /v1/providers` |"), "run (on-behalf-of)")

    def test_the_adapters_own_list_models_is_untouched(self) -> None:
        """M04 declares two: the adapter's takes no arguments and is not what this amends."""
        self.says(self.m04, "async def list_models(self) -> list[ModelInfo]:")
        self.says(self.m04, "### 2b. `Providers`")

    def test_m04_keeps_provider_read_and_its_run_scope_none(self) -> None:
        self.says(self.sub04, "`provider.read` is unchanged**: `run_scope` stays `none`")
        self.says(self.sub04, "only through its `allowed_operations`")

    def test_the_readme_index_names_it_under_m04(self) -> None:
        index = row((CONTRACTS / "README.md").read_text(), "| M15 | M04:")
        self.says(index.split("; M05:")[0], "`listModels`")

    def test_the_new_filters_are_on_the_route(self) -> None:
        cells = row(self.m04, "| `GET /v1/models` |")
        for part in ("`provider_id?`", "`model_name?`", "`q?`", "`order?`",
                     "`cheaper_than_provider_id?` with `cheaper_than_model_name?`"):
            with self.subTest(part=part):
                self.says(cells, part)


class Cheaper(ModelList):
    """The comparison is the server's, and the model claims nothing else."""

    def test_cheaper_than_compares_both_rates(self) -> None:
        self.says(self.sub04, "**both known, neither higher than the reference's and at least one "
                              "lower**")

    def test_cheaper_than_leaves_out_what_cannot_answer(self) -> None:
        self.says(self.sub04, "on a provider whose `status` is not `failing`, and not an "
                              "`embeddings` model")

    def test_an_unpriced_reference_is_a_reason_and_not_a_guess(self) -> None:
        self.says(self.sub04, "answers no rows and `empty_because: \"reference_price_unknown\"`")

    def test_the_price_order_is_total_and_not_a_claim_about_cost(self) -> None:
        self.says(self.sub04, "`(price_per_input_token nulls last, price_per_output_token nulls "
                              "last, provider_id, model_name)`")
        self.says(self.sub04, "**not a claim about cost**")
        self.says(self.sub04, "**`q` only filters and never ranks.**")
        self.says(self.sub15, "always sends `order = \"price\"`")

    def test_the_default_order_is_unchanged_so_the_picker_does_not_move(self) -> None:
        self.says(self.sub04, "`listed` (the default, `(provider_id, ordinal)`, the order the route "
                              "already answers")
        self.says(self.m04, 'order: Literal["listed", "price"] = "listed"')

    def test_an_unknown_price_is_null_and_never_zero(self) -> None:
        self.says(self.sub15, "never rendered as `0`, and a known `0` rate stays `0`")
        self.says(self.sub15, "`true` only when **both** rates are known")

    def test_the_prompt_uses_cheaper_than_and_says_both_rates(self) -> None:
        self.says(self.sub15, "call it with `cheaper_than` the target's current model")
        self.says(self.sub15, "**both rates** of both models (the current one's from `reference`)")
        self.says(self.sub15, "**state the trade-off and ask**")
        self.says(self.sub15, "**Never call a model cheaper from what it remembers**")
        self.says(self.sub15, "**never claim speed**")

    def test_a_named_provider_is_its_exact_id_and_never_a_query(self) -> None:
        self.says(self.sub15, "whose `name` equals it, ignoring case, passed as `provider_id` and "
                              "**never through `query`**. No match, several, or `providers_more`: ask.")
        self.says(self.sub15, "the chosen row's `provider_id` must equal it.**")
        self.says(self.sub15, "`providers_more`, `true` when that one page is not all of them")

    def test_a_model_is_set_only_when_its_row_meets_every_requirement(self) -> None:
        self.says(self.sub15, "**Set a model only if its row meets every requirement** of the target")
        self.says(self.sub15, "If no row on the page does and `next_cursor` is set, **follow it**; if "
                              "none is left, **say so and ask**")
        self.assertNotIn("prefer the first page", self.sub15)

    def test_the_capability_filter_is_passed_and_the_rest_is_read_from_the_row(self) -> None:
        """One value, and `tools` is it: M06 takes a tools-capable model for an output schema too."""
        self.says(self.sub15, "`capability` (M04's one value, as `listModels` already takes it)")
        self.says(self.sub15, "when the target has tools or an output schema, "
                              "`capability = \"tools\"`")
        self.says(self.sub15, "Anything else the target uses (images, a reasoning mode, the context "
                              "it needs) is read from the row")


class Answer(ModelList):
    def test_each_row_carries_its_provider(self) -> None:
        self.says(self.sub04, "**optional and nullable**: `provider_name` and "
                              "`provider_status`, joined in the same query")
        self.says(self.sub15, "`provider_id`, `provider_name`, `provider_status`, `model_name`")

    def test_every_empty_answer_has_one_reason(self) -> None:
        self.says(self.sub04, "the first that holds of: `no_provider` (the tenant has none), "
                              "`reference_price_unknown`, `no_models` (no row in the tenant, or in "
                              "`provider_id` when sent), `no_match`; after a `cursor` only the first "
                              "two are answered")

    def test_the_response_is_additive(self) -> None:
        self.says(self.sub04, "keeps `ModelPage`'s two fields with their types: `items` and "
                              "`next_cursor` (`str | null`)")
        for field in ("`provider_id` (`str | null`)", "`model_name`", "`capabilities`",
                      "`context_window`", "`embedding_dimensions`", "`price_per_input_token`",
                      "`price_per_output_token`", "`price_per_cached_token`"):
            with self.subTest(field=field):
                self.says(self.sub04.split("keeps `ModelInfo`'s eight:")[1].split("`listProviderM")[0],
                          field)
        self.says(self.sub04, "**optional and nullable, and absent or `null` unless `cheaper_than` is "
                              "sent**: `reference` and `empty_because`")
        self.says(self.sub04, "`test_list_models_response_is_additive`")

    def test_with_no_current_model_nothing_is_compared(self) -> None:
        self.says(self.sub15, "**With no current model, say that no model is set, so nothing can be "
                              "compared**, and ask, or list without `cheaper_than` and **without "
                              "calling any of them cheaper**")
        self.says(self.sub15, "When `cheaper_than` answers no such model, say why from `empty_because`")

    def test_the_reference_row_is_in_the_answer(self) -> None:
        self.says(self.sub04, "**`reference`** is the `cheaper_than` model's own `ListedModel` row, "
                              "on every page")
        self.says(self.sub04, "`null` when it is not in the tenant's catalogue (the reason is in "
                              "`empty_because`)")
        self.says(self.sub04, "`test_list_models_carries_the_reference_row_with_cheaper_than`")
        self.says(self.sub15, "`reference` (the `cheaper_than` model's own row, or `null`)")

    def test_a_cut_list_says_it_is_cut(self) -> None:
        self.says(self.sub15, "`next_cursor` (not `null` means the list is **not complete**)")
        self.says(self.sub15, "**Never say no suitable model exists while `next_cursor` is set.**")


class GateAndPins(ModelList):
    def test_the_prompt_lines_are_served_only_with_the_tool_pinned(self) -> None:
        self.says(self.sub15, "**These lines are served only when the run's `tool_pins` name "
                              "`providers.list_models`.**")

    def test_the_tool_is_a_read_so_the_gate_does_not_reach_it(self) -> None:
        self.says(self.sub15, "is a **read** (`effect = read`, M05)")
        self.says(self.sub15, "**carries no `tool_settings` entry**")
        self.says(self.sub15, "names no `agent_id` or `workflow_id`")

    def test_the_model_change_keeps_its_change_risk_card(self) -> None:
        self.says(self.sub15, "`model` is not in `CHANGE_RISK`'s allowlist")

    def test_section_7_names_each_claim(self) -> None:
        m = re.search(r"^## 7\. .*?(?=^## )", self.m15, re.M | re.S)
        self.assertIsNotNone(m)
        for name in M15_NAMES:
            with self.subTest(name=name):
                self.says(m.group(0), f"- `{name}`")


if __name__ == "__main__":
    unittest.main()
