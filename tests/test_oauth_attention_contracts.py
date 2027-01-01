# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The broker's OAuth 401 rule in M05 and M10 (glue#373, oaf-runner#5). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and the amendment lists; it does not notice a
route field with a silent default, an operation declared for the wrong caller or credential kind, a
budget written in one contract and contradicted in the other, or a refusal that no contract places
in the refusal order. oaf-runner#5 part 2 builds the revoked-connection path from this text alone,
so each rule is asserted here against the real contracts directory, with a floor on how much text
was read so an unparsed section fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"

TICKET = "oaf-runner#5"
# The C row this file is about. Pinned, so a later amendment on another subject
# does not redirect the citation test at a row this file never checked.
C_NUMBER = 103
C_SUBJECT = "**a revoked OAuth connection mid-run**"
DATE = "2026-11-20"
AMENDMENT = f"Amendments ({DATE}, {TICKET})"
OPERATIONS = ("report_connection_needs_attention", "request_token_refresh")
OUTCOMES = ("refreshed", "already_asked", "failed")
MIN_SECTION_CHARS = 2000  # a section this short was not parsed
MIN_BLOCK_CHARS = 800  # each amendment carries the operations, the route field and the 401 rule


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
    """Markdown wraps, so a rule is a list item or a numbered point, not a physical line."""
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


def rows(text: str, header_pat: str) -> list[list[str]]:
    """Body cells of every markdown table whose header line matches."""
    lines, out = text.splitlines(), []
    for i, line in enumerate(lines):
        if re.match(header_pat, line):
            for l in lines[i + 2:]:
                if not l.startswith("|"):
                    break
                out.append([c.strip() for c in l.strip().strip("|").split("|")])
    return out


class AmendmentsRead(unittest.TestCase):
    """Both contracts carry the dated amendment section the decision names."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m05 = named_section(contract("M05"), AMENDMENT)
        cls.m10 = named_section(contract("M10"), AMENDMENT)

    def test_each_amendment_section_was_read(self) -> None:
        self.assertGreater(len(self.m05), MIN_BLOCK_CHARS, "M05's amendment section not parsed")
        self.assertGreater(len(self.m10), MIN_BLOCK_CHARS, "M10's amendment section not parsed")

    def test_each_says_why_it_exists(self) -> None:
        """A revoked connection mid-run is what the amendment is for; say so, not just what changes."""
        for name, text in (("M05", flat(self.m05)), ("M10", flat(self.m10))):
            self.assertIn(TICKET, text, f"{name}'s amendment does not cite the ticket")
            self.assertRegex(
                text,
                r"revoke[sd]?",
                f"{name}'s amendment does not say a revoked connection is the case it covers",
            )


class InternalOperations(unittest.TestCase):
    """The two `ToolsInternalV1` operations: caller, kind, binding and budget."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m05 = contract("M05")
        cls.amend = named_section(cls.m05, AMENDMENT)
        cls.s2 = section(cls.m05, 2)

    def test_both_operations_are_declared_on_the_internal_listener(self) -> None:
        f = flat(self.amend)
        for op in OPERATIONS:
            self.assertIn(f"`ToolsInternalV1.{op}`", f, f"{op} is not declared on ToolsInternalV1")

    def test_both_operations_resolve_as_declarations(self) -> None:
        """Named in prose only, an operation is text another contract cannot reference."""
        declared = set(re.findall(r"(?:async\s+)?def\s+(\w+)\s*\(", self.m05))
        for op in OPERATIONS:
            self.assertIn(op, declared, f"{op} is named but declared by no signature")

    def test_each_is_for_the_runner_under_a_run_credential(self) -> None:
        for op in OPERATIONS:
            point = item(self.amend, f"`ToolsInternalV1.{op}`")
            self.assertRegex(point, r"Caller `runner`", f"{op} does not name caller runner")
            self.assertRegex(point, r"kind `run`", f"{op} does not name the run credential kind")

    def test_each_reaches_only_a_connection_the_run_uses(self) -> None:
        for op in OPERATIONS:
            point = item(self.amend, f"`ToolsInternalV1.{op}`")
            self.assertRegex(
                point,
                r"bound to the run|the run's own bound connections|connection the run uses",
                f"{op} is not bound to a connection the run uses",
            )
            self.assertIn(
                "connection.not_found",
                point,
                f"{op} does not answer one code for a connection the run may not reach",
            )

    def test_the_refresh_is_asked_at_most_once_per_connection_per_run(self) -> None:
        point = item(self.amend, "`ToolsInternalV1.request_token_refresh`")
        self.assertIn("once per connection per run", point, "the budget is not stated")

    def test_the_budget_is_enforced_where_it_is_durable_not_only_in_the_broker(self) -> None:
        """A count held only in the broker process resets with a new box, and the provider is asked
        again. The bound has to be M05's, which is the half that survives."""
        point = item(self.amend, "`ToolsInternalV1.request_token_refresh`")
        # Who holds the bound, named as the owner and not merely as a column that appears: a count
        # kept in the broker process resets with a new box, and "`last_refresh_run`" is still in
        # the text when the sentence around it gives the count to the broker.
        self.assertRegex(
            point,
            r"M05 records the asking run",
            "nothing says M05 is what records the asking run, so the bound may be the broker's",
        )
        self.assertRegex(
            point,
            r"bound is M05's",
            "the amendment does not say whose bound this is",
        )
        self.assertRegex(
            point,
            r"count kept in the broker process|broker process resets",
            "the amendment does not say why a broker-held count is not the bound",
        )
        self.assertIn(
            "`last_refresh_run`",
            flat(section(self.m05, 1)),
            "section 1's connections row does not hold the run that asked",
        )

    def test_the_refresh_never_answers_a_token(self) -> None:
        point = item(self.amend, "`ToolsInternalV1.request_token_refresh`")
        self.assertRegex(
            point,
            r"never (?:answers|returns) a token|`returns_secret` false",
            "the refresh does not say it answers no secret",
        )

    def test_the_refresh_answers_one_of_three_outcomes(self) -> None:
        point = item(self.amend, "`ToolsInternalV1.request_token_refresh`")
        for outcome in OUTCOMES:
            self.assertIn(f"`{outcome}`", point, f"the refresh does not answer {outcome}")

    def test_a_connection_already_needing_attention_is_not_refreshed_again(self) -> None:
        f = flat(self.amend)
        self.assertRegex(
            f,
            r"already `needs_attention`",
            "nothing says what the refresh does for a connection already marked",
        )

    def test_one_reporter_per_reason_code(self) -> None:
        """Both halves can mark a connection; each reason has one reporter, or the event doubles."""
        f = flat(self.amend)
        self.assertIn("`refresh_failed`", f, "the refresh's own reason code is not named")
        self.assertIn("`revoked`", f, "the broker's reason code is not named")
        self.assertRegex(
            f,
            r"one reporter per reason|reports nothing itself|does not report",
            "nothing says which half marks the connection for which reason",
        )

    def test_the_mark_is_idempotent_so_m13_raises_one_alert(self) -> None:
        f = flat(self.amend)
        self.assertRegex(
            f,
            r"emits no second event|idempotent",
            "the mark is not said to be idempotent, so a second call would alert again",
        )
        self.assertIn("M13", f, "the amendment does not say who raises the alert")

    def test_the_in_process_form_is_declared_in_section_2(self) -> None:
        self.assertGreater(len(self.s2), MIN_SECTION_CHARS, "M05 section 2 not parsed")
        self.assertRegex(
            self.s2,
            r"async def request_token_refresh\(",
            "section 2's Connections protocol does not declare the in-process refresh",
        )

    def test_section_2s_operation_table_names_both_callers_and_kinds(self) -> None:
        table = rows(self.m05, r"^\| Operation \| Callers")
        self.assertTrue(table, "M05 section 2's operation table was not read")
        by_name = {n: cells for cells in table if len(cells) >= 3 for n in re.findall(r"`(\w+)`", cells[0])}
        self.assertIn("request_token_refresh", by_name, "no operation row for request_token_refresh")
        refresh = by_name["request_token_refresh"]
        self.assertIn("oaf-runner", refresh[1], "the refresh's caller row does not name oaf-runner")
        self.assertIn("run", refresh[2], "the refresh's row does not admit the run credential")
        attention = by_name["report_needs_attention"]
        self.assertIn(
            "report_connection_needs_attention",
            attention[1],
            "report_needs_attention's row does not name its listener operation",
        )


class RouteAuthField(unittest.TestCase):
    """`RouteSpec.auth` and `UpstreamRoute.auth`: two values, no default, one value per kind."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m05 = contract("M05")
        cls.m10 = contract("M10")
        cls.m05_amend = named_section(cls.m05, AMENDMENT)
        cls.m10_amend = named_section(cls.m10, AMENDMENT)

    def test_both_models_carry_the_field(self) -> None:
        self.assertIn("`RouteSpec.auth`", flat(self.m05_amend), "M05 does not add RouteSpec.auth")
        self.assertIn("`UpstreamRoute.auth`", flat(self.m10_amend), "M10 does not add UpstreamRoute.auth")

    def test_the_field_is_declared_where_the_model_is(self) -> None:
        """A field added only in an amendment is not in the type the broker reads."""
        self.assertRegex(
            section(self.m10, 3),
            # No default in the signature either: a default here is the same silent opt-out the
            # prose refuses, and prose alone is not what the kernel compiles.
            r"auth: Literal\[\"oauth\", \"api_key\"\](?!\s*=)",
            "M10's UpstreamRoute does not declare auth, or gives it a default",
        )
        self.assertRegex(
            flat(section(self.m05, 2)),
            r"`auth` \(`oauth` \| `api_key`",
            "M05 section 2's route_specs does not say it carries auth",
        )

    def test_the_field_has_no_default(self) -> None:
        """A default of `api_key` opts every OAuth connection out of the refresh silently, which is
        the defect this amendment exists to fix; a default of `oauth` asks a refresh for a key."""
        for name, text in (("M05", flat(self.m05_amend)), ("M10", flat(self.m10_amend))):
            self.assertRegex(
                text,
                r"no default|required, with no default",
                f"{name} does not say the field is required with no default",
            )
        f = flat(self.m05_amend)
        self.assertRegex(
            f,
            r"silently|would opt",
            "M05 does not say why an additive default was refused here",
        )

    def test_every_shipped_connection_kind_is_given_a_value(self) -> None:
        f = flat(self.m05_amend)
        for kind in ("github_token", "github_app", "gmail"):
            self.assertIn(f"`{kind}`", f, f"the amendment does not say which value {kind} carries")

    def test_a_minted_route_is_not_claimed_to_be_covered(self) -> None:
        """A `github_app` route's 401 is a re-mint question, and this field has no value for it:
        say so, or the field reads as covering a case nothing implements."""
        f = flat(self.m05_amend)
        self.assertRegex(
            f,
            r"re-?mint",
            "nothing says a minted route's 401 is not what this amendment decides",
        )

    def test_the_broker_reads_the_field_from_the_route_not_the_connection(self) -> None:
        self.assertRegex(
            flat(self.m10_amend),
            r"from the route it holds|never from the connection|reads no connection",
            "M10 does not say where the broker reads auth from on the request path",
        )


class BrokerTheFourOutcomes(unittest.TestCase):
    """M10 section 3's 401 rule: one bullet, four outcomes, and the api-key control."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m10 = contract("M10")
        cls.s3 = section(cls.m10, 3)
        cls.block = bullet(cls.s3, "A 401 on a connection route")

    def test_the_bullet_was_read(self) -> None:
        self.assertGreater(len(self.s3), MIN_SECTION_CHARS, "M10 section 3 not parsed")
        self.assertGreater(len(self.block), MIN_BLOCK_CHARS, "the 401 bullet not parsed")

    def test_an_api_key_route_401_stays_an_ordinary_answer(self) -> None:
        line = item(self.block, "`api_key`")
        self.assertIn("ordinary answer", line, "an api_key 401 is not kept an ordinary answer")
        self.assertRegex(
            line,
            r"[Nn]othing (?:is )?marked|marks nothing",
            "an api_key 401 is not said to mark nothing",
        )

    def test_the_first_401_asks_one_refresh(self) -> None:
        f = flat(self.block)
        self.assertRegex(f, r"`M05\.request_token_refresh[(`]", "the broker does not call the refresh")
        self.assertIn("once per connection per run", f, "the broker's budget is not stated")

    def test_a_refreshed_answer_drops_the_cached_credential_and_retries_once(self) -> None:
        line = item(self.block, "`refreshed`")
        self.assertRegex(
            line,
            r"drops its .*cache|`credential_for_broker` cache",
            "a refreshed answer does not drop the broker's cached credential",
        )
        self.assertRegex(line, r"retries the one request once", "the retry is not bounded to one")

    def test_the_retry_names_what_it_may_replay(self) -> None:
        """The broker streams bodies, so a retry has to say what it still holds; a rule that says
        'retry' and nothing else cannot be built."""
        f = flat(self.block)
        self.assertIn("64 KiB", f, "the retry does not bound the body it holds")
        self.assertRegex(
            f,
            r"not retried",
            "nothing says what happens to a request too large to replay",
        )
        self.assertRegex(
            f,
            r"not marked|marks nothing",
            "an unretryable 401 is not kept out of the marking path",
        )

    def test_a_failed_refresh_refuses_409_and_reports_nothing(self) -> None:
        line = item(self.block, "`failed`")
        self.assertIn("broker.connection_needs_attention", line, "a failed refresh has no refusal code")
        self.assertRegex(
            line,
            r"reports nothing|does not report",
            "a failed refresh lets the broker report a second time",
        )

    def test_a_second_401_marks_the_connection_revoked(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f, r"`M05\.report_connection_needs_attention[(`]", "the broker never marks the connection"
        )
        self.assertRegex(f, r"`revoked`", "the broker's mark carries no reason code")
        self.assertIn("`already_asked`", f, "the spent-budget answer is not handled")

    def test_a_401_once_the_budget_is_spent_is_covered_not_only_the_retrys(self) -> None:
        """Three ways to meet a 401 with the run's one refresh already used: the retry answered 401,
        an earlier request in the run spent it, or M05 answered `already_asked`. A rule that names
        only the retry leaves the common one — a later request in the same run — undefined."""
        line = item(self.block, "`already_asked`")
        # Asserted as the clause that names the third way, not as an alternative the bullet's own
        # heading already satisfies: a heading that says "spent" is not a rule about what spent it.
        self.assertRegex(
            line,
            r"an earlier request in the run already spent it",
            "the spent-budget case covers only the retry, not a later request in the same run",
        )
        self.assertRegex(
            line,
            r"refresh for the connection is spent",
            "the case is not stated as the run's refresh being spent",
        )
        self.assertRegex(
            line,
            r"never refused without having been asked about once|never asked about twice",
            "the rule does not say the budget is what makes this case reachable",
        )

    def test_both_refusing_paths_record_the_mark_in_the_broker(self) -> None:
        """A connection marked at M05 by the refresh is one the broker must also refuse locally, or
        the next request goes upstream again with a credential nobody expects to work."""
        line = item(self.block, "**After the mark.**")
        self.assertRegex(
            line,
            r"[Bb]oth refusing paths",
            "only one of the two marking paths is said to set the broker's per-run state",
        )
        self.assertIn("`refresh_failed`", line, "the refresh's own mark is not named here")

    def test_a_marked_connection_refuses_every_later_call_in_the_run(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f,
            r"before anything is forwarded",
            "a marked connection's later calls still reach upstream",
        )
        self.assertRegex(
            f,
            r"no further refresh|no second report|no further platform call",
            "a looping box can still make the platform ask again",
        )

    def test_the_refusal_logs_no_upstream_body_and_no_token(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f,
            r"[Nn]ever the upstream's body|[Nn]ever the body",
            "the rule does not say what the refusal may log",
        )

    def test_no_new_error_code(self) -> None:
        """`broker.connection_needs_attention` is already section 5's; a second code for the same
        refusal would be a code with two texts in one flat namespace."""
        self.assertRegex(
            section(self.m10, 5),
            r"\n\| `broker\.connection_needs_attention` \| 409 \|",
            "section 5 has no 409 row for broker.connection_needs_attention",
        )
        self.assertRegex(
            flat(named_section(self.m10, AMENDMENT)),
            r"[Nn]o new error code",
            "the amendment does not say it adds no error code",
        )


class RefusalOrder(unittest.TestCase):
    """The new step is placed in the order, and the one after-upstream refusal is named as one."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.s3 = section(contract("M10"), 3)

    def test_the_order_gains_the_marked_connection_step(self) -> None:
        order = item(self.s3, "**Refusal order**")
        self.assertIn(TICKET, order, "the refusal order's new step cites no ruling")
        self.assertRegex(order, r"needs attention \(409[;)]", "the order does not place the 409 step")
        after_path = order.split("path and method", 1)[1]
        self.assertIn("needs attention", after_path, "the step must come after the path and method check")

    def test_the_before_any_upstream_rule_names_the_401_rule_as_its_exception(self) -> None:
        """Every other refusal is made before an upstream is contacted. This one is not, and the
        paragraph that states the rule has to say so, or the two contradict."""
        para = [p for p in self.s3.split("\n\n") if "before a body is read or any" in p]
        self.assertTrue(para, "the before-any-upstream paragraph was not found")
        f = flat(para[0])
        self.assertRegex(
            f,
            r"401 rule|after an upstream answer",
            "the before-any-upstream rule does not name the 401 rule as an exception",
        )


class TestNamesNamed(unittest.TestCase):
    """Section 7 of each contract names one case per rule, controls included."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m05_s7 = section(contract("M05"), 7)
        cls.m10_s7 = section(contract("M10"), 7)

    def test_sections_were_read(self) -> None:
        self.assertGreater(len(self.m05_s7), MIN_SECTION_CHARS, "M05 section 7 not parsed")
        self.assertGreater(len(self.m10_s7), MIN_SECTION_CHARS, "M10 section 7 not parsed")

    def test_m05_names_a_suite_for_the_two_operations(self) -> None:
        self.assertIn(
            "`M05RunnerConnectionAttentionSuite`",
            self.m05_s7,
            "M05 section 7 names no suite for the runner's two operations",
        )

    def test_m05_names_one_case_per_rule(self) -> None:
        names = set(re.findall(r"`(test_[a-z0-9_]+)`", self.m05_s7))
        rules = {
            "the mark and its one event": ("report_needs_attention_marks",),
            "a connection the run does not use": ("the_run_does_not_use",),
            "the credential kind": ("admits_only_a_run_credential",),
            "a refresh that works": ("request_token_refresh_answers_refreshed",),
            "the once-per-run budget": ("already_asked",),
            "a refresh that fails": ("refresh_failure_marks_refresh_failed",),
            "a connection already marked": ("already_needing_attention",),
            "no token in the answer": ("never_answers_a_token",),
            "the route field": ("route_specs_name_auth",),
            "the field's negative control": ("without_auth_does_not_validate",),
        }
        for rule, wants in rules.items():
            self.assertTrue(
                any(w in n for n in names for w in wants),
                f"no M05 test name covers {rule}: {sorted(names)[:8]}…",
            )

    def test_m10_names_one_broker_case_per_rule(self) -> None:
        names = set(re.findall(r"`(test_[a-z0-9_]+)`", self.m10_s7))
        rules = {
            "the oauth 401 path": ("oauth_route_401_asks_one_refresh",),
            "the api-key control": ("api_key_route_401_is_an_ordinary_answer",),
            "the revoked case": ("marks_needs_attention",),
            "a failed refresh": ("refresh_failure_refuses_409",),
            "a marked connection's later calls": ("marked_connection_refuses",),
            "the per-run budget under a loop": ("per_connection_per_run",),
            "a body too large to replay": ("oversize_body",),
        }
        for rule, wants in rules.items():
            self.assertTrue(
                any(w in n for n in names for w in wants),
                f"no M10 broker test name covers {rule}: {sorted(names)[:8]}…",
            )

    def test_the_fake_reaches_the_refusal_through_the_rule_not_only_fail_next(self) -> None:
        """The phase 2 text said this code was reachable only through `fail_next` until phase 3.
        This is phase 3, so the fake holds the rule and the old name's claim has to go with it."""
        m10 = contract("M10")
        s6 = section(m10, 6)
        self.assertGreater(len(s6), 1000, "M10 section 6 not parsed")
        self.assertRegex(
            flat(s6),
            r"`FakeBroker`[^.]*401|[Tt]he 401 rule",
            "the fake does not hold the 401 rule",
        )
        # The amendment states the rename, so the old name survives there; what must not survive
        # is a live section 7 name claiming the code is unreachable through the rule.
        self.assertNotIn(
            "test_fake_broker_needs_attention_unreachable_and_max_spend_only_via_fail_next",
            self.m10_s7,
            "the old fail_next-only name still claims needs_attention is unreachable",
        )
        self.assertIn(
            "`test_fake_broker_unreachable_and_max_spend_only_via_fail_next`",
            self.m10_s7,
            "the renamed fail_next-only case is not in section 7",
        )


class AmendmentListed(unittest.TestCase):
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

    def test_one_c_row_carries_the_operations_and_the_route_field(self) -> None:
        found = [row for _, row in self.c_rows() if TICKET in row]
        self.assertEqual(len(found), 1, f"expected one C row citing {TICKET}")
        row = flat(found[0])
        for op in OPERATIONS:
            self.assertIn(f"`{op}`", row, f"the C row does not carry {op}")
        self.assertIn("`RouteSpec.auth`", row, "the C row does not carry the route field")
        self.assertIn("`UpstreamRoute.auth`", row, "the C row does not carry the broker's half of it")
        self.assertRegex(row, r"ADR 0019|design 6\.3", "the C row does not say what it amends")

    def test_the_new_row_is_last_and_the_counts_follow_it(self) -> None:
        rows_ = self.c_rows()
        n = max(num for num, _ in rows_)
        self.assertEqual(rows_[-1][0], n, "the C list is not in order")
        (header,) = re.findall(r"^### C\. .*\((\d+)\)", self.readme, re.M)
        self.assertEqual(int(header), n, "the C heading's count is stale")
        (total,) = re.findall(r"(\d+) ADR, design and kernel amendments \(C\)", self.readme)
        self.assertEqual(int(total), n, "the Totals line's C count is stale")

    def test_both_contracts_cite_the_new_c_number(self) -> None:
        """Pinned to C103, this file's own amendment, not to whichever C row is newest.

        Until glue#42 this read `max(...)` and passed by luck, because C103 happened to be the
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

    def test_the_index_row_names_both_operations_as_m10s_calls(self) -> None:
        """M10 is the caller; an operation absent from the index is a call no reader finds."""
        (row,) = [
            l for l in self.readme.splitlines()
            if l.startswith("| M10 | M01:") and "`route_specs`" in l
        ]
        for op in OPERATIONS:
            self.assertIn(f"`{op}`", row, f"the index's M10 row does not name {op}")


class EventAndAlertUnchanged(unittest.TestCase):
    """The alert path already exists; this amendment must land on it, not beside it."""

    def test_m05s_event_carries_the_revoked_reason_code(self) -> None:
        ev = section(contract("M05"), 4)
        (row,) = [l for l in ev.splitlines() if "`tools.connection.needs_attention`" in l]
        self.assertIn("`revoked`", row, "the event's reason codes do not include revoked")
        self.assertIn("connection_id", row, "the event does not carry the connection id")

    def test_m13_still_raises_one_alert_for_the_connection(self) -> None:
        m13 = contract("M13")
        (row,) = [
            l for l in m13.splitlines()
            if "`tools.connection.needs_attention`" in l and "raise_alert" in l
        ]
        self.assertIn("connection_needs_attention", row, "M13's alert condition is not the one named")


if __name__ == "__main__":
    unittest.main()
