# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The broker's MCP method set and tool-name rule (glue#368, oaf-runner#86). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and the amendment lists; it does not notice a
method a ruling admitted and no contract names, a refusal code swapped for another that exists, or a
tool-name rule written in one contract and contradicted in the other. oaf-runner#86 builds the
per-tool check on an MCP route from this text alone, so each rule is asserted here against the real
contracts directory, with a floor on how much text was read so an unparsed section fails instead of
passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"

TICKET = "oaf-runner#86"
# The C row this file is about. Pinned, so a later amendment on another subject
# does not redirect the citation test at a row this file never checked.
C_NUMBER = 102
C_SUBJECT = "**the broker's MCP route**"
# Rule 1: the methods a run may send to a pinned MCP server, admitted with no pinned tool.
PROTOCOL_METHODS = ("initialize", "notifications/initialized", "tools/list", "ping")
# How the body must parse before any method is read.
PARSE_RULES = ("JSON-RPC 2.0", "UTF-8", "duplicate keys", "NaN", "Infinity")
MIN_SECTION_CHARS = 2000  # a section this short was not parsed
MIN_BLOCK_CHARS = 800  # the MCP block carries two rules and a follow-up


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


def named_section(text: str, heading: str) -> str:
    """The text of a `## <heading>` section, up to the next `## ` heading."""
    m = re.search(rf"^## {re.escape(heading)}\s*$", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^## ", rest, re.M)
    return rest[: end.start()] if end else rest


def bullet(text: str, label: str) -> str:
    """One top-level `- **<label>**…` bullet of a section, with its sub-bullets."""
    m = re.search(rf"^- \*\*{re.escape(label)}\*\*", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"^- \*\*", rest, re.M)
    return rest[: end.start()] if end else rest


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def logical_lines(text: str) -> list[str]:
    """Markdown wraps, so a rule is a list item or a numbered point, not a physical line.

    Each item starts at a `-` or `N.` marker and runs to the next marker at the same or a smaller
    indent; the result is flattened, so a test never passes or fails on where a line was wrapped.
    """
    items: list[tuple[int, list[str]]] = []
    for line in text.splitlines():
        m = re.match(r"(\s*)(?:[-*]|\d+\.) ", line)
        if m:
            items.append((len(m.group(1)), [line]))
        elif items and line.strip():
            indent = len(line) - len(line.lstrip())
            if indent > items[-1][0]:
                items[-1][1].append(line)
        elif not line.strip():
            items.append((10**6, []))  # a blank line closes nothing but breaks continuation
    return [flat(" ".join(ls)) for _, ls in items if ls]


def item(text: str, needle: str) -> str:
    """The one logical list item or numbered point of `text` holding `needle`."""
    (found,) = [ln for ln in logical_lines(text) if needle in ln]
    return found


class McpBrokerBlockRead(unittest.TestCase):
    """The text exists where the ticket says, in M10 section 3, and cites the ruling."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m10 = contract("M10")
        cls.m10_s3 = section(cls.m10, 3)
        cls.block = bullet(cls.m10_s3, "MCP routes")

    def test_sections_were_read(self) -> None:
        self.assertGreater(len(self.m10_s3), MIN_SECTION_CHARS, "M10 section 3 not parsed")
        self.assertGreater(len(self.block), MIN_BLOCK_CHARS, "the MCP routes bullet not parsed")

    def test_the_block_cites_the_ruling_and_its_date(self) -> None:
        head = flat(self.block)[:200]
        self.assertIn(TICKET, head, "the MCP routes bullet does not cite the ruling")
        self.assertIn("2026-11-19", head, "the amendment is not dated")

    def test_the_route_is_post_only_under_route_kind_mcp(self) -> None:
        f = flat(self.block)
        self.assertRegex(f, r"only `POST`", "the method of the route itself is not fixed")
        self.assertIn("route kind `mcp`", f, "the address check's route kind is not named")


class McpMethodSet(unittest.TestCase):
    """Rule 1: what parses, what is admitted, and which code refuses the rest."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.block = bullet(section(contract("M10"), 3), "MCP routes")

    def test_the_body_of_every_post_is_parsed_strictly(self) -> None:
        f = flat(self.block)
        self.assertRegex(f, r"parses the body of every `POST`", "the body is not said to be parsed")
        self.assertRegex(f, r"one JSON-RPC 2\.0 request object", "the body's shape is not one request object")
        for rule in PARSE_RULES:
            self.assertIn(rule, f, f"the parse rules do not name {rule}")

    def test_each_protocol_method_is_admitted_without_a_pin(self) -> None:
        line = item(self.block, "Admitted without a pinned tool")
        for method in PROTOCOL_METHODS:
            self.assertIn(f"`{method}`", line, f"{method} is not admitted without a pin")

    def test_tools_call_is_the_only_method_that_needs_a_pin(self) -> None:
        line = item(self.block, "Admitted with a pin")
        self.assertIn("`tools/call`", line)
        self.assertRegex(line, r"naming a pinned tool", "the pinned-tool rule is not named here")

    def test_a_batch_an_encoded_body_and_an_unparsable_body_are_request_form_refused(self) -> None:
        f = item(self.block, "broker.request_form_refused")
        self.assertIn("batch", f, "a batch is not refused")
        self.assertRegex(f, r"encoded body|`Content-Encoding`", "an encoded body is not refused")
        self.assertRegex(f, r"does not parse", "an unparsable body is not refused")

    def test_a_body_that_names_no_method_is_a_form_refusal_not_a_method_refusal(self) -> None:
        """A body with no `method` never parsed as a request object, so it cannot be "every other
        method": the two refusals have to agree on which one owns it."""
        form = item(self.block, "broker.request_form_refused")
        self.assertRegex(form, r"no `method`", "the form refusal does not own a body naming no method")
        method = [ln for ln in logical_lines(self.block) if "broker.path_refused" in ln and "other method" in ln]
        self.assertNotIn("no `method`", method[0], "both refusals claim a body naming no method")

    def test_a_notification_is_still_one_request_object(self) -> None:
        """`notifications/initialized` carries no `id`, so the parse rule must admit it."""
        self.assertRegex(
            flat(self.block),
            r"notification carries no `id` and is still one request object",
            "the parse rule refuses the notification it admits",
        )

    def test_every_other_method_is_path_refused(self) -> None:
        lines = [ln for ln in logical_lines(self.block) if "broker.path_refused" in ln]
        self.assertTrue(lines, "no refusal names broker.path_refused")
        (line,) = [ln for ln in lines if "other method" in ln]
        self.assertRegex(line, r"every other method", "the catch-all refusal is not every other method")

    def test_the_two_refusals_are_not_the_same_code(self) -> None:
        """The form refusal and the method refusal must stay distinguishable to a box."""
        f = flat(self.block)
        form = f.split("broker.request_form_refused")
        self.assertGreater(len(form), 1)
        self.assertNotIn("broker.request_form_refused", f.split("every other method")[1][:120])

    def test_the_body_read_is_placed_in_the_refusal_order(self) -> None:
        """A refusal that reads a body is an exception to section 3's before-any-body rule."""
        s3 = section(contract("M10"), 3)
        order = item(s3, "**Refusal order**")
        self.assertIn("mcp", order, "the refusal order does not place the MCP check")
        self.assertIn(TICKET, order, "the refusal order's new step cites no ruling")
        after_path = order.split("path and method", 1)[1]
        self.assertIn("mcp", after_path, "the MCP check must come after the path and method check")
        f = flat(self.block)
        self.assertRegex(
            f,
            r"after the path and method check",
            "the block does not say where the body read sits in the order",
        )
        self.assertRegex(
            f,
            r"nothing is forwarded|forwards nothing",
            "the block does not say a refusal forwards nothing",
        )

    def test_the_body_reading_exception_is_named_where_the_rule_is(self) -> None:
        """Section 3's 'before a body is read' paragraph must name this check as an exception."""
        s3 = section(contract("M10"), 3)
        para = [p for p in s3.split("\n\n") if "before a body is read" in p]
        self.assertTrue(para, "the before-a-body rule was not found")
        self.assertRegex(
            flat(para[0]),
            r"MCP method check|MCP check",
            "the before-a-body rule does not name the MCP check as an exception",
        )

    def test_the_refusal_logs_no_body(self) -> None:
        self.assertRegex(
            flat(self.block),
            r"never the (?:method's )?params|never the body|never the params",
            "the block does not say what the refusal may log",
        )


class McpToolNameRule(unittest.TestCase):
    """Rule 2: `params.name` is the pin's id segment, byte for byte, and nothing else."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.block = bullet(section(contract("M10"), 3), "MCP routes")
        cls.m05 = contract("M05")
        cls.m05_amend = named_section(cls.m05, f"Amendments (2026-11-19, {TICKET})")

    def test_m10_matches_params_name_byte_for_byte_against_a_pin(self) -> None:
        f = flat(self.block)
        self.assertIn("`params.name`", f, "the matched field is not named")
        self.assertIn("byte for byte", f, "the comparison is not byte for byte")
        self.assertRegex(f, r"id segment", "the pin's id segment is not what is matched")
        self.assertRegex(f, r"`<mcps id>\.<segment>`|`<server_id>\.<segment>`", "the pin's shape is not written")
        self.assertRegex(f, r"frozen definition", "the pins are not taken from the frozen definition")

    def test_a_tools_call_outside_the_pins_is_path_refused(self) -> None:
        f = flat(self.block)
        tail = f.split("byte for byte", 1)[1]
        self.assertIn("broker.path_refused", tail, "a tools/call outside the pins has no refusal code")

    def test_m10_says_a_pin_carries_the_segment_not_the_published_name(self) -> None:
        f = flat(self.block)
        self.assertIn("`ToolPin`", f, "the pin model is not named")
        self.assertRegex(
            f,
            r"not the (?:snapshot's )?published (?:MCP )?name",
            "the block does not say a pin carries the segment and not the published name",
        )
        self.assertIn("Get-Issue", f, "the worked example of a differing published name is missing")
        self.assertIn("get_issue", f)

    def test_m10_names_the_follow_up_that_carries_the_published_name(self) -> None:
        f = flat(self.block)
        self.assertRegex(f, r"\*\*Follow-up", "the block names no follow-up")
        after = f.split("Follow-up", 1)[1]
        # The first clause is what the follow-up carries; "published name" later in the paragraph
        # describes what the broker will then match, which is not the same promise.
        self.assertRegex(
            after.split(";")[0],
            r"published name",
            "the follow-up does not say it carries the published name",
        )
        self.assertRegex(
            after,
            r"`ToolPin`.*`McpServerRoute`|`McpServerRoute`.*`ToolPin`",
            "the follow-up does not say where the published name would go",
        )
        self.assertRegex(
            after,
            r"refus\w+ stands|refused|cannot be called",
            "the block does not say what happens until the follow-up lands",
        )

    def test_both_contracts_forbid_a_derived_name_as_a_workaround(self) -> None:
        """A broker that slugs or lower-cases a name would admit a tool no pin names: say so.

        Asserted as what the text states, not as the absence of a word: a rule that forbids
        re-deriving a name and one that offers it both contain "derive".
        """
        for name, text in (("M10", flat(self.block)), ("M05", flat(self.m05_amend))):
            self.assertRegex(
                text,
                r"normalises nothing|compares bytes",
                f"{name} does not say the comparison normalises nothing",
            )
            self.assertRegex(
                text,
                r"derives no name|not a transformation",
                f"{name} does not forbid standing in with a name derived from the pin",
            )

    def test_m05_carries_the_same_rule_and_the_same_follow_up(self) -> None:
        f = flat(self.m05_amend)
        self.assertGreater(len(self.m05_amend), MIN_BLOCK_CHARS, "M05's amendment section not parsed")
        self.assertIn("`params.name`", f, "M05 does not say what is matched")
        self.assertIn("byte for byte", f, "M05's rule is not byte for byte")
        self.assertIn("`ToolPin`", f)
        self.assertRegex(
            f,
            r"not the (?:snapshot's )?published (?:MCP )?name",
            "M05 does not say a pin carries the segment and not the published name",
        )
        self.assertRegex(f, r"published name", "M05 does not name the published name")
        self.assertIn("M10", f, "M05's amendment does not point at where the rules live")

    def test_m05_names_each_protocol_method_too(self) -> None:
        """One method set, written in both places: a reader of either contract gets the same list."""
        f = flat(self.m05_amend)
        for method in PROTOCOL_METHODS:
            self.assertIn(f"`{method}`", f, f"M05's amendment does not name {method}")
        self.assertIn("`tools/call`", f)

    def test_m05_amendment_point_3_points_at_the_method_set(self) -> None:
        """The oaf-kernel#192 amendment's 'broker's use' point must not read as the whole rule."""
        earlier = named_section(self.m05, "Amendments (2026-11-19, oaf-kernel#192)")
        self.assertGreater(len(earlier), MIN_BLOCK_CHARS, "the oaf-kernel#192 amendment not parsed")
        point = item(earlier, "**The broker\'s use**")
        self.assertTrue(point.startswith("3. "), f"the broker-use point is not point 3: {point[:40]}")
        self.assertIn(TICKET, point, "point 3 does not point at the method set and tool-name rule")


class McpBrokerTestsNamed(unittest.TestCase):
    """Section 7 names the broker's new cases, including the two refusals as controls."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m10_s7 = section(contract("M10"), 7)

    def test_section_7_was_read(self) -> None:
        self.assertGreater(len(self.m10_s7), MIN_SECTION_CHARS, "M10 section 7 not parsed")

    def test_the_broker_suite_names_the_mcp_cases(self) -> None:
        names = sorted(set(re.findall(r"`(test_mcp_route_[a-z0-9_]+)`", self.m10_s7)))
        self.assertGreaterEqual(len(names), 4, f"too few MCP broker test names: {names}")
        # One name per rule, so dropping any one of them fails here.
        rules = {
            "the route's own method": ("post",),
            "the methods admitted without a pin": ("tools_list", "initialize"),
            "a tools/call against the pins": ("tools_call",),
            "the request-form refusals": ("request_form", "batch"),
            "the method refusal": ("path_refused", "other_method"),
        }
        for rule, wants in rules.items():
            self.assertTrue(
                any(w in n for n in names for w in wants),
                f"no MCP broker test name covers {rule}: {names}",
            )


class McpAmendmentListed(unittest.TestCase):
    """The README's C list carries the amendment and both contracts cite it."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.readme = (CONTRACTS / "README.md").read_text()

    def c_rows(self) -> list[tuple[int, str]]:
        m = re.search(r"^### C\. ", self.readme, re.M)
        rest = self.readme[m.end():]
        end = re.search(r"^\*\*Totals", rest, re.M)
        sec = rest[: end.start()] if end else rest
        return [(int(n), row) for n, row in re.findall(r"^\| (\d+) \|(.*)$", sec, re.M)]

    def test_a_c_row_carries_the_method_set_and_the_tool_name_rule(self) -> None:
        rows = [row for _, row in self.c_rows() if TICKET in row]
        self.assertEqual(len(rows), 1, f"expected one C row citing {TICKET}")
        row = flat(rows[0])
        self.assertIn("ADR 0019", row, "the C row does not say which ADR it amends")
        self.assertIn("tools/call", row)
        self.assertRegex(row, r"`tools/list`|protocol", "the C row does not carry the method set")
        self.assertRegex(row, r"byte for byte|id segment", "the C row does not carry the tool-name rule")

    def test_the_new_row_is_last_and_the_counts_follow_it(self) -> None:
        rows = self.c_rows()
        n = max(num for num, _ in rows)
        self.assertEqual(rows[-1][0], n, "the C list is not in order")
        (header,) = re.findall(r"^### C\. .*\((\d+)\)", self.readme, re.M)
        self.assertEqual(int(header), n, "the C heading's count is stale")
        (total,) = re.findall(r"(\d+) ADR, design and kernel amendments \(C\)", self.readme)
        self.assertEqual(int(total), n, "the Totals line's C count is stale")

    def test_both_contracts_cite_the_new_c_number(self) -> None:
        """Pinned to C102, this file's own amendment, not to whichever C row is newest.

        Until glue#42 this read `max(...)` and passed by luck, because C102 happened to be the
        last row in the list. That made it assert "both contracts cite the newest amendment
        anywhere", so the next amendment on any subject failed it: three remote-runner rows were
        added and this demanded M05 cite a runner change it has nothing to do with.
        """
        rows = {num: row for num, row in self.c_rows()}
        self.assertIn(C_NUMBER, rows, f"the C list has no row {C_NUMBER}")
        self.assertIn(TICKET, rows[C_NUMBER], f"C{C_NUMBER} no longer cites {TICKET}")
        # The subject, not only the ticket: a row can keep its ticket reference and be rewritten
        # about something else entirely, and then this file pins a number it no longer checks.
        self.assertIn(C_SUBJECT, rows[C_NUMBER], f"C{C_NUMBER} is no longer {C_SUBJECT}")
        for prefix in ("M05", "M10"):
            amend = named_section(contract(prefix), "Amendments")
            self.assertGreater(len(amend), 200, f"{prefix}: the Amendments list was not parsed")
            (line,) = [p for p in amend.split("\n- ") if p.startswith("**C:**")]
            # On a boundary, not as a substring: "C104" is inside "C1040", and the C list will
            # reach four digits long before anybody remembers this line exists.
            self.assertRegex(
                line, rf"\bC{C_NUMBER}\b", f"{prefix} does not cite C{C_NUMBER} in its C list"
            )

if __name__ == "__main__":
    unittest.main()
