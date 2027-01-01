# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The broker's mail egress route (glue#382, ruling P4S-42). Run from the root:

    python3 -I -m unittest discover -s tests -v

`check_contracts.py` checks names, events, definers and the amendment lists; it does not notice a
route kind one contract admits and the type line beside it does not, a credential the text says is
brokered while another contract still calls the kind injection-only, a cap with no number, or a
refusal code that exists but refuses the wrong thing. `oaf-kernel` builds the `MailRoute` type, the
fake and the suite from this text, and `oaf-runner` builds the broker's mail side from it, so each
rule is asserted here against the real contracts directory, with a floor on how much text was read so
an unparsed section fails instead of passing on an empty answer sheet.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "architecture" / "contracts"
RULINGS = ROOT / "docs" / "architecture" / "rulings.md"

TICKET = "OpenAgenticFramework#382"
# The C row this file is about. Pinned, so a later amendment on another subject
# does not redirect the citation test at a row this file never checked.
C_NUMBER = 104
C_SUBJECT = "**the broker's `mail` route**"
RULING = "P4S-42"
DATE = "2026-11-20"
AMENDMENT = f"Amendments ({DATE}, {TICKET})"
# The two route templates of the `imap_smtp` kind.
TEMPLATES = ("mail_read", "mail_send")
# The only (port, TLS) pairs a mail route may name.
ENDPOINTS = (("993", "implicit"), ("465", "implicit"), ("587", "starttls"))
# The four requests the box may make; nothing else is on the route.
REQUESTS = (
    "GET /mailboxes/{id}/messages",
    "GET /mailboxes/{id}/messages/{number}",
    "POST /mailboxes/{id}/messages/{number}/seen",
    "POST /messages",
)
# Commands no mail route can ever issue, because the broker issues only what the four requests need.
UNREACHABLE_COMMANDS = ("APPEND", "COPY", "MOVE", "EXPUNGE", "IDLE", "VRFY")
MIN_SECTION_CHARS = 2000
MIN_BLOCK_CHARS = 2500  # the mail block carries the route, the caps and the upstream commands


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
    """Markdown wraps, so a rule is a list item, a numbered point or a table row, not a line."""
    items: list[tuple[int, list[str]]] = []
    for line in text.splitlines():
        m = re.match(r"(\s*)(?:[-*]|\d+\.|\|) ", line)
        if m:
            items.append((len(m.group(1)), [line]))
        elif items and line.strip():
            indent = len(line) - len(line.lstrip())
            if indent > items[-1][0]:
                items[-1][1].append(line)
        elif not line.strip():
            items.append((10**6, []))
    return [flat(" ".join(ls)) for _, ls in items if ls]


def item(text: str, needle: str) -> str:
    """The one logical list item, point or row of `text` holding `needle`."""
    found = [ln for ln in logical_lines(text) if needle in ln]
    if len(found) != 1:
        return ""
    return found[0]


def table_row(text: str, first_cell: str) -> list[str]:
    """The cells of the one markdown table row whose first cell is exactly `first_cell`."""
    rows = [
        line.strip() for line in text.splitlines()
        if line.strip().startswith("|") and line.strip().split("|")[1].strip() == first_cell
    ]
    if len(rows) != 1:
        return []
    return [c.strip() for c in rows[0].strip().strip("|").split("|")]


class MailBlockRead(unittest.TestCase):
    """The route lives in M10 section 3, the broker, and cites the ruling."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m10 = contract("M10")
        cls.m10_s3 = section(cls.m10, 3)
        cls.block = bullet(cls.m10_s3, "Mail routes")

    def test_sections_were_read(self) -> None:
        self.assertGreater(len(self.m10_s3), MIN_SECTION_CHARS, "M10 section 3 not parsed")
        self.assertGreater(len(self.block), MIN_BLOCK_CHARS, "the Mail routes bullet not parsed")

    def test_the_block_cites_the_ticket_and_its_date(self) -> None:
        head = flat(self.block)[:260]
        self.assertIn(TICKET, head, "the Mail routes bullet does not cite the amendment")
        self.assertIn(DATE, head, "the amendment is not dated")

    def test_the_route_kind_is_mail_and_the_type_line_lists_it(self) -> None:
        self.assertIn("route kind `mail`", flat(self.block), "the address check's route kind is unnamed")
        kinds = [ln for ln in self.m10.splitlines() if ln.startswith("RouteKind = Literal[")]
        self.assertTrue(kinds, "RouteKind's type line was not found")
        whole = flat(self.m10[self.m10.index(kinds[0]):][:600])
        self.assertRegex(whole.split("]")[0], r'"mail"', "RouteKind does not list mail")

    def test_the_allowlist_route_kinds_admit_mail(self) -> None:
        """Section 1's `egress_allowlist` is where an operator admits an on-premises mail host."""
        row = item(section(self.m10, 1), "`egress_allowlist` (installation)")
        self.assertTrue(row, "the egress_allowlist row was not found")
        # Read the list itself: the row's citation also holds the word, so `in row` proves nothing.
        kinds = row.split("**`route_kinds`** (any of", 1)
        self.assertEqual(len(kinds), 2, "the route_kinds list was not found in the row")
        self.assertIn("`mail`", kinds[1].split(")")[0], "the allowlist's route kinds do not admit mail")

    def test_the_box_route_kinds_admit_mail(self) -> None:
        row = item(section(self.m10, 1), "`box_routes` (tenant)")
        self.assertTrue(row, "the box_routes row was not found")
        self.assertIn("`mail`", row, "box_routes.kind does not admit mail")

    def test_fetch_route_kind_does_not_gain_mail(self) -> None:
        """A `mail` route needs a broker token on a run's network; `proxy_fetch` has neither.

        Asserted on the type line, because the one thing that would quietly let a platform-side
        caller open a mail session is `mail` appearing in `FetchRouteKind`.
        """
        lines = [ln for ln in self.m10.splitlines() if ln.startswith("FetchRouteKind = Literal[")]
        self.assertTrue(lines, "FetchRouteKind's type line was not found")
        self.assertNotIn('"mail"', lines[0].split("]")[0], "FetchRouteKind must not admit mail")


class MailRouteShape(unittest.TestCase):
    """The route the broker serves: two templates, an HTTP face, an IMAP/SMTP back."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.block = bullet(section(contract("M10"), 3), "Mail routes")

    def test_the_broker_is_the_only_side_that_speaks_imap_or_smtp(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f,
            r"speaks (?:those protocols |IMAP and SMTP )?upstream only|upstream only",
            "the block does not say the mail protocols are spoken upstream only",
        )
        self.assertRegex(
            f,
            r"ordinary `/c/<route>/…` (?:HTTP )?route|`/c/<route>/…` HTTP route",
            "the block does not say the box's side is an ordinary brokered HTTP route",
        )

    def test_both_route_templates_are_named(self) -> None:
        f = flat(self.block)
        for t in TEMPLATES:
            self.assertIn(f"`{t}`", f, f"route template {t} is not named")
        self.assertIn("`<connection_id>.mail_read`", f, "the route name's shape is not written")

    def test_the_route_is_answered_as_a_mail_route_not_an_upstream_route(self) -> None:
        f = flat(self.block)
        self.assertIn("`MailRoute`", f, "the model the route is answered as is not named")
        self.assertIn("`M05.route_specs`", f, "the route is not said to come from M05")

    def test_only_three_port_and_tls_pairs_are_admitted(self) -> None:
        f = flat(self.block)
        # The refusal sentence names ports and TLS modes too, so read the sentence that admits them.
        admitted = f.split("admitted `(port, tls)` pairs", 1)
        self.assertEqual(len(admitted), 2, "the sentence admitting the endpoint pairs was not found")
        admitted = admitted[1].split(". ")[0]
        for port, tls in ENDPOINTS:
            self.assertRegex(
                admitted,
                rf"`{port}` `{tls}`",
                f"the admitted pair {port}/{tls} is not written",
            )
        self.assertRegex(
            f,
            r"Any other port.*`broker\.upstream_refused`",
            "another port is not refused with broker.upstream_refused",
        )
        self.assertRegex(
            f, r"refused, not downgraded|never downgraded",
            "the block does not say a refused pair is not downgraded",
        )

    def test_the_host_must_be_in_secret_hosts_and_pass_the_address_check(self) -> None:
        f = flat(self.block)
        self.assertIn("`secret_hosts`", f, "R29 is not applied to the mail host")
        self.assertIn("R29", f, "the ruling behind secret_hosts is not cited")
        self.assertRegex(
            f,
            r"address check.*route kind `mail`|route kind `mail`.*address check",
            "the address check is not run with route kind mail",
        )
        self.assertIn("`broker.upstream_refused`", f, "an unlisted host has no refusal code")

    def test_tls_is_never_optional(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f,
            r"sends no credential before the (?:TLS )?handshake",
            "the block does not say the credential waits for the handshake",
        )
        self.assertRegex(f, r"never continues in plaintext|never in plaintext",
                         "the block does not forbid a plaintext fallback")
        self.assertRegex(
            f,
            r"reads the capabilities again|re-?reads the capabilities",
            "the block does not discard what was read before STARTTLS",
        )

    def test_the_credential_is_fetched_per_request_and_never_reaches_the_box(self) -> None:
        f = flat(self.block)
        self.assertIn("`M03.credential_for_broker`", f, "the credential's source is not named")
        self.assertRegex(f, r"never (?:written to )?(?:the route table|a log)",
                         "the block does not say where the credential is never written")
        self.assertRegex(
            f,
            r"response scan|Echoed secrets",
            "the block does not extend the echoed-secret scan to the mail credential",
        )
        self.assertIn("`broker.connection_needs_attention`", f,
                      "a connection needing attention has no answer on a mail route")

    def test_the_login_password_is_a_literal_and_the_scan_covers_every_wire_form(self) -> None:
        row = item(self.block, "The credential")
        self.assertTrue(row, "the credential item was not found")
        self.assertRegex(
            row,
            r"sent as a length-prefixed IMAP literal, never a quoted string",
            "the LOGIN password may go as a quoted string, whose escaped form the scan misses",
        )
        self.assertRegex(
            row,
            r"every form the broker puts on the wire",
            "the echoed-secret scan does not cover every wire form of the password",
        )

    def test_the_route_carries_the_connections_sender(self) -> None:
        f = flat(self.block)
        self.assertRegex(f, r"sender: str \| None", "MailRoute carries no sender")
        self.assertRegex(
            f,
            r"`MAIL FROM` and the message's `From` header are built from it and from nothing else",
            "the envelope sender is not built from the route's sender",
        )
        self.assertRegex(f, r"not from `username`", "the sender may still be taken from username")


class MailRequestsAndCommands(unittest.TestCase):
    """What the box may ask for, and what the broker may say upstream."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.block = bullet(section(contract("M10"), 3), "Mail routes")

    def test_the_four_requests_are_written_exactly(self) -> None:
        f = flat(self.block)
        for req in REQUESTS:
            self.assertIn(f"`{req}`", f, f"the route does not admit {req}")

    def test_the_route_reuses_the_existing_placeholders_only(self) -> None:
        """A third placeholder would be a kernel matcher change; `{id}` and `{number}` exist."""
        f = flat(self.block)
        self.assertRegex(
            f,
            r"`\{id\}`.*`\{number\}`|`\{number\}`.*`\{id\}`",
            "the block does not say which existing placeholders the paths use",
        )
        self.assertNotRegex(f, r"`\{mailbox\}`", "a new placeholder was introduced")

    def test_the_mailbox_segment_is_checked_against_the_routes_list(self) -> None:
        f = flat(self.block)
        self.assertIn("`mailboxes`", f, "the route's mailbox list is not named")
        self.assertRegex(f, r"byte for byte", "the mailbox comparison is not byte for byte")
        self.assertRegex(
            f,
            r"mailbox[^.]*`broker\.path_refused`|`broker\.path_refused`[^.]*mailbox",
            "a mailbox outside the list has no refusal code",
        )

    def test_the_commands_the_broker_issues_upstream_are_enumerated(self) -> None:
        f = flat(self.block)
        for cmd in ("LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "UID STORE", "LOGOUT"):
            self.assertIn(cmd, f, f"the upstream IMAP command {cmd} is not accounted for")
        for cmd in ("EHLO", "AUTH PLAIN", "MAIL FROM", "RCPT TO", "DATA", "QUIT"):
            self.assertIn(cmd, f, f"the upstream SMTP command {cmd} is not accounted for")

    def test_reading_a_message_does_not_mark_it_seen(self) -> None:
        f = flat(self.block)
        self.assertIn("BODY.PEEK[]", f, "a message is not fetched with PEEK")
        self.assertRegex(
            f,
            r"does not set `\\Seen`|never sets `\\Seen`",
            "the block does not say a read leaves the flag alone",
        )

    def test_the_seen_request_sets_that_one_flag_and_nothing_else(self) -> None:
        f = flat(self.block)
        self.assertRegex(f, r"`\+FLAGS` only", "the flag store is not limited to +FLAGS")
        self.assertRegex(f, r"no other flag", "the flag store is not limited to one flag")
        self.assertRegex(f, r"`-FLAGS`", "the block does not rule out removing a flag")

    def test_the_commands_outside_the_four_requests_cannot_be_issued_at_all(self) -> None:
        """The security argument for a protocol-aware route over a tunnel: no command allowlist."""
        f = flat(self.block)
        for cmd in UNREACHABLE_COMMANDS:
            self.assertIn(cmd, f, f"the block does not account for {cmd}")
        self.assertRegex(
            f,
            r"[Aa] command the broker does not issue cannot be issued",
            "the block does not state why no command allowlist is needed",
        )

    def test_the_search_text_is_sent_as_a_length_prefixed_literal(self) -> None:
        row = item(self.block, "The list request's values.")
        self.assertTrue(row, "the list request's values item was not found")
        self.assertRegex(
            row,
            r"sends the text as a length-prefixed IMAP literal",
            "the search text is not required to go as a length-prefixed literal",
        )
        f = flat(self.block)
        self.assertRegex(
            f,
            r"never the box's text passed through|never passed through",
            "the block does not say the search string is built, not forwarded",
        )

    def test_the_send_body_is_built_by_the_broker_not_supplied_by_the_box(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f,
            r"broker \*\*builds the message\*\*|broker builds the message",
            "the block does not say who builds the message",
        )
        self.assertRegex(
            f,
            r"never supplies raw|never raw RFC 5322|box never supplies",
            "the block does not forbid raw message bytes from the box",
        )
        self.assertIn("dot-stuffing", f, "SMTP smuggling is not accounted for")

    def test_only_three_headers_are_admitted_on_a_send(self) -> None:
        f = flat(self.block)
        for h in ("In-Reply-To", "References", "Message-ID"):
            self.assertIn(f"`{h}`", f, f"the admitted header {h} is not named")
        self.assertRegex(
            f,
            r"every other header is refused|no other header",
            "the header set is not closed",
        )
        self.assertIn("`Bcc`", f, "the block does not say Bcc cannot be set")

    def test_a_composed_header_field_refuses_cr_and_lf(self) -> None:
        row = item(self.block, "`subject` is one line")
        self.assertTrue(row, "the subject rule was not found")
        self.assertRegex(row, r"no `NUL`, `CR` or `LF`", "the subject may hold CR or LF")
        self.assertRegex(row, r"RFC 2047", "a non-ASCII subject has no safe encoding")
        for field in ("`filename`", "`content_type`"):
            self.assertIn(field, row, f"{field} is not held to the one-line rule")
        self.assertRegex(row, r"never stripped", "a CR or LF may be stripped instead of refused")

    def test_the_body_is_made_crlf_before_encoding_and_dot_stuffing(self) -> None:
        row = item(self.block, "are canonicalised before anything else")
        self.assertTrue(row, "the text and html canonicalisation rule was not found")
        self.assertRegex(row, r"every bare `LF` and bare `CR` becomes `CRLF`",
                         "a bare LF can survive into the DATA stream")
        self.assertRegex(row, r"dot-stuffs the whole encoded message",
                         "dot-stuffing does not run over the encoded message")

    def test_the_envelope_sender_is_the_routes_own_address(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f,
            r"`MAIL FROM` is always",
            "the envelope sender is not fixed to the connection's address",
        )


class MailCaps(unittest.TestCase):
    """Every cap the issue asks for carries a number."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.block = bullet(section(contract("M10"), 3), "Mail routes")

    def test_each_cap_has_a_value(self) -> None:
        caps = {
            "one fetched message": r"10 MiB",
            "one sent message": r"10 MiB",
            "recipients per message": r"\b20\b",
            "upstream session": r"\b60 s\b",
        }
        for name, want in caps.items():
            row = item(self.block, name)
            self.assertTrue(row, f"no cap row for {name}")
            self.assertRegex(row, want, f"the cap for {name} carries no value")

    def test_the_fetch_cap_holds_on_bytes_received_not_the_reported_size(self) -> None:
        row = item(self.block, "one fetched message")
        self.assertTrue(row, "no cap row for one fetched message")
        self.assertRegex(row, r"bytes received", "the fetch cap is on the reported size only")
        f = flat(self.block)
        self.assertRegex(
            f,
            r"stops reading at the cap and drops the session whatever was announced",
            "the fetch does not stop at the cap when the server streams more than it reported",
        )

    def test_the_list_limit_is_bounded_with_a_default(self) -> None:
        row = item(self.block, "`limit` on a list")
        self.assertTrue(row, "no cap row for the list limit")
        self.assertRegex(row, r"1 to 100", "the list limit has no bounds")
        self.assertRegex(row, r"default 20", "the list limit has no default")

    def test_a_session_never_outlives_the_runs_own_time(self) -> None:
        self.assertRegex(
            flat(self.block),
            r"never beyond the run's remaining",
            "a mail session is not bounded by the run's own run time",
        )

    def test_a_session_is_per_request_and_never_held_open(self) -> None:
        f = flat(self.block)
        self.assertRegex(f, r"opens the connection, authenticates", "the session's life is not described")
        self.assertRegex(f, r"no connection pool", "the block does not rule out a pooled session")
        self.assertRegex(
            f,
            r"`broker\.run_ended` cannot be outrun",
            "the block does not say why a per-request session matters at run end",
        )

    def test_the_two_new_codes_refuse_a_value_and_a_cap(self) -> None:
        f = flat(self.block)
        self.assertIn("`broker.mail_request_invalid`", f, "a bad request value has no code")
        self.assertIn("`broker.mail_cap_exceeded`", f, "a cap has no code")

    def test_a_mail_request_is_not_a_model_call(self) -> None:
        f = flat(self.block)
        self.assertRegex(
            f,
            r"not a model call",
            "the block does not say a mail request takes no step and no spend",
        )
        self.assertIn("`M13.record_audit`", f, "the secret use is not audited")


class MailRefusalOrderAndErrors(unittest.TestCase):
    """The new steps are placed in the order, and both codes are in section 5."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m10 = contract("M10")
        cls.m10_s3 = section(cls.m10, 3)
        cls.m10_s5 = section(cls.m10, 5)

    def test_the_refusal_order_places_the_mail_steps_after_path_and_method(self) -> None:
        order = item(self.m10_s3, "**Refusal order**")
        self.assertTrue(order, "the refusal order was not found")
        self.assertIn("`mail`", order, "the refusal order does not place the mail checks")
        self.assertIn(TICKET, order, "the refusal order's new step cites no amendment")
        after_path = order.split("path and method", 1)[1]
        self.assertIn("`mail`", after_path, "the mail checks must come after the path and method check")

    def test_the_body_reading_exception_names_the_mail_send(self) -> None:
        """Section 3 refuses before a body is read; the send's body is the third exception."""
        para = [p for p in self.m10_s3.split("\n\n") if "before a body is read" in p]
        self.assertTrue(para, "the before-a-body rule was not found")
        self.assertRegex(
            flat(para[0]),
            r"mail send|mail body|mail request",
            "the before-a-body rule does not name the mail send as an exception",
        )

    def test_both_new_codes_are_in_section_5_with_en_and_es(self) -> None:
        self.assertGreater(len(self.m10_s5), 1000, "M10 section 5 not parsed")
        for code, status in (("broker.mail_request_invalid", "403"), ("broker.mail_cap_exceeded", "413")):
            row = table_row(self.m10_s5, f"`{code}`")
            self.assertTrue(row, f"{code} is not in section 5")
            self.assertEqual(row[1], status, f"{code} has the wrong status")
            self.assertTrue(row[2].startswith("oaf-broker:"), f"{code}'s en text is not a broker message")
            self.assertTrue(row[3].startswith("oaf-broker:"), f"{code}'s es text is not a broker message")
            self.assertNotEqual(row[2], row[3], f"{code} has no Spanish text")


class MailFakeAndSuite(unittest.TestCase):
    """The fake and the named tests, including the negative controls."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m10 = contract("M10")
        cls.m10_s6 = section(cls.m10, 6)
        cls.m10_s7 = section(cls.m10, 7)

    def test_sections_were_read(self) -> None:
        self.assertGreater(len(self.m10_s6), 1500, "M10 section 6 not parsed")
        self.assertGreater(len(self.m10_s7), MIN_SECTION_CHARS, "M10 section 7 not parsed")

    def test_the_fake_broker_serves_mail_routes_against_a_stub(self) -> None:
        f = flat(bullet(self.m10_s6, "Mail routes"))
        self.assertGreater(len(f), 200, "the fake's mail bullet not parsed")
        self.assertIn("`fake.mail_stub`", f, "the fake's stub mail server has no name to reach")
        self.assertRegex(f, r"no socket and no TLS", "the fake's stub is not said to open nothing")
        self.assertRegex(
            f,
            r"records what it would (?:inject|send)|never (?:returns|echoes) the (?:mailbox )?password",
            "the fake does not let a caller assert the password never reaches the box",
        )

    def test_the_broker_suite_names_a_case_per_rule(self) -> None:
        names = sorted(set(re.findall(r"`(test_mail_route_[a-z0-9_]+)`", self.m10_s7)))
        self.assertGreaterEqual(len(names), 6, f"too few mail broker test names: {names}")
        rules = {
            "a read and a send through the broker": ("reads_and_sends", "reads", "sends"),
            "the password never in the box": ("password", "secret"),
            "an unlisted host refused": ("unlisted_host", "host"),
            "a port or TLS pair refused": ("port", "tls", "plaintext"),
            "a mailbox outside the list refused": ("refuses_a_mailbox",),
            "the caps": ("cap", "too_large", "size"),
        }
        for rule, wants in rules.items():
            self.assertTrue(
                any(w in n for n in names for w in wants),
                f"no mail broker test name covers {rule}: {names}",
            )

    def test_the_done_when_of_the_issue_is_one_named_test(self) -> None:
        """The issue's done-when: read and send against a stub, the credential never in the box,
        and an unlisted host refused. Each must be a name somebody can run."""
        s7 = flat(self.m10_s7)
        self.assertRegex(
            s7,
            r"test_mail_route_reads_and_sends_[a-z0-9_]*against_a_stub",
            "no named test runs a read and a send against a stub",
        )
        self.assertRegex(
            s7,
            r"test_mail_route_[a-z0-9_]*password[a-z0-9_]*",
            "no named test asserts the password never reaches the box",
        )
        self.assertRegex(
            s7,
            r"test_mail_route_refuses_[a-z0-9_]*host[a-z0-9_]*",
            "no named test refuses an unlisted host",
        )


class MailDoesNotUnblockTheWatcher(unittest.TestCase):
    """P4S-30 stands: a watcher poll has no box and no broker token."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m10_block = bullet(section(contract("M10"), 3), "Mail routes")
        cls.m11 = contract("M11")

    def test_m10_says_the_route_is_no_platform_side_mail_fetch(self) -> None:
        f = flat(self.m10_block)
        self.assertIn("P4S-30", f, "the block does not name the watcher ruling it leaves standing")
        self.assertIn("`imap.new_message`", f, "the watcher kind is not named")
        self.assertRegex(
            f,
            r"stands|unchanged",
            "the block does not say the watcher ruling still stands",
        )

    def test_m11_says_the_mail_route_does_not_change_its_answer(self) -> None:
        line = flat(bullet(self.m11, "Connector watchers"))
        self.assertGreater(len(line), 400, "M11's connector watcher bullet was not parsed")
        self.assertIn(TICKET, line, "M11 does not record that the mail route leaves P4S-30 standing")
        self.assertIn("`watcher.kind_unavailable`", line, "M11's answer changed")
        self.assertRegex(
            line,
            r"broker token",
            "M11 does not say why a mail route is out of a watcher's reach",
        )


class ImapSmtpIsBrokeredNow(unittest.TestCase):
    """M05's `imap_smtp` kind: spelled out, brokered, and P3S-4 superseded."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.m05 = contract("M05")
        cls.m05_amend = named_section(cls.m05, AMENDMENT)

    def test_the_amendment_was_read(self) -> None:
        self.assertGreater(len(self.m05_amend), MIN_BLOCK_CHARS, "M05's amendment not parsed")

    def test_the_kind_is_spelled_out_with_its_settings(self) -> None:
        f = flat(self.m05_amend)
        for field in ("imap_host", "imap_port", "smtp_host", "smtp_port", "username", "sender", "mailboxes"):
            self.assertIn(f"`{field}`", f, f"the kind's setting {field} is not named")
        self.assertIn("`password`", f, "the kind's secret field is not named")
        self.assertRegex(f, r"write-only", "the secret is not write-only")

    def test_delivery_is_brokered_and_the_kind_cannot_enter_the_box(self) -> None:
        row = table_row(self.m05_amend, "delivery")
        self.assertTrue(row, "the kind's delivery row was not found")
        self.assertIn("`brokered`", row[1], "the kind is not brokered")
        self.assertRegex(row[1], r"cannot enter the box", "the kind still admits entering the box")
        self.assertRegex(row[1], r"not mintable|cannot mint", "the kind's mintability is unstated")

    def test_secret_hosts_come_from_the_two_endpoint_settings(self) -> None:
        row = table_row(self.m05_amend, "`secret_hosts`")
        self.assertTrue(row, "the kind's secret_hosts row was not found")
        self.assertRegex(row[1], r"imap_host", "secret_hosts does not carry the IMAP host")
        self.assertRegex(row[1], r"smtp_host", "secret_hosts does not carry the SMTP host")
        self.assertIn("R29", row[1], "secret_hosts does not cite its ruling")

    def test_both_route_templates_are_the_m10_ones(self) -> None:
        f = flat(self.m05_amend)
        for t in TEMPLATES:
            self.assertIn(f"`{t}`", f, f"M05 does not carry the {t} template")
        self.assertIn("M10", f, "M05's amendment does not point at where the route's rules live")

    def test_p3s_4_is_superseded_with_its_reason(self) -> None:
        f = flat(self.m05_amend)
        self.assertIn("P3S-4", f, "the superseded ruling is not named")
        self.assertRegex(f, r"supersede", "the amendment does not say P3S-4 is superseded")
        self.assertRegex(
            f,
            r"broker carries HTTP only|carried HTTP only",
            "the amendment does not quote the reason that stopped being true",
        )
        self.assertIn("`connection.enters_box_on_remote_runner`", f,
                      "the remote-runner consequence of P3S-4 is not resolved")

    def test_the_old_injection_only_text_points_at_the_amendment(self) -> None:
        """A reader of P3S-4's own point must not be left with the old rule."""
        point = item(named_section(self.m05, "Phase 3 start amendments (2026-11-13, P3S)"),
                     "Connection kind `imap_smtp` is injection-only")
        self.assertTrue(point, "P3S-4's point in M05 was not found")
        self.assertIn(TICKET, point, "P3S-4's point does not point at the amendment that replaced it")
        self.assertRegex(point, r"Superseded", "P3S-4's point does not say it is superseded")
        self.assertRegex(point, r"~~", "P3S-4's point is not struck through, as a closed one is")

    def test_a_bad_endpoint_has_an_error_code_with_en_and_es(self) -> None:
        row = table_row(section(self.m05, 5), "`connection.mail_endpoint_invalid`")
        self.assertTrue(row, "connection.mail_endpoint_invalid is not in M05 section 5")
        self.assertEqual(row[1], "400", "the code has the wrong status")
        self.assertNotEqual(row[2], row[3], "the code has no Spanish text")

    def test_m05_section_7_names_the_kinds_cases(self) -> None:
        s7 = section(self.m05, 7)
        self.assertGreater(len(s7), 1000, "M05 section 7 not parsed")
        names = sorted(set(re.findall(r"`(test_[a-z0-9_]*mail[a-z0-9_]*)`", s7)))
        self.assertGreaterEqual(len(names), 2, f"too few M05 mail test names: {names}")
        self.assertTrue(
            any("route_specs" in n or "templates" in n for n in names),
            f"no name covers what route_specs answers for the kind: {names}",
        )


class MailRulingAndAmendmentListed(unittest.TestCase):
    """The ruling is in rulings.md, the C row is last, and both contracts cite it."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.readme = (CONTRACTS / "README.md").read_text()
        cls.rulings = RULINGS.read_text()

    def c_rows(self) -> list[tuple[int, str]]:
        m = re.search(r"^### C\. ", self.readme, re.M)
        rest = self.readme[m.end():]
        end = re.search(r"^\*\*Totals", rest, re.M)
        sec = rest[: end.start()] if end else rest
        return [(int(n), row) for n, row in re.findall(r"^\| (\d+) \|(.*)$", sec, re.M)]

    def test_the_ruling_row_exists_and_carries_a_cost_if_wrong(self) -> None:
        row = table_row(self.rulings, RULING)
        self.assertTrue(row, f"{RULING} is not in rulings.md")
        self.assertIn("M10", row[1], "the ruling does not name the contract it binds")
        self.assertRegex(row[2], r"mail|IMAP|SMTP", "the ruling's wording is not about mail egress")
        self.assertGreater(len(row[3]), 20, "the ruling records no cost if wrong")

    def test_the_ruling_supersedes_p3s_4_in_its_own_row(self) -> None:
        row = table_row(self.rulings, RULING)
        self.assertIn("P3S-4", row[2], "the ruling does not name what it supersedes")

    def test_a_c_row_carries_the_mail_route(self) -> None:
        rows = [row for _, row in self.c_rows() if TICKET in row]
        self.assertEqual(len(rows), 1, f"expected one C row citing {TICKET}")
        row = flat(rows[0])
        self.assertIn("ADR 0019", row, "the C row does not say which ADR it amends")
        self.assertRegex(row, r"`mail`", "the C row does not name the route kind")
        self.assertRegex(row, r"993|465|587", "the C row carries no endpoint")
        self.assertIn("P3S-4", row, "the C row does not record the superseded ruling")

    def test_the_new_row_is_last_and_the_counts_follow_it(self) -> None:
        rows = self.c_rows()
        n = max(num for num, _ in rows)
        self.assertEqual(rows[-1][0], n, "the C list is not in order")
        (header,) = re.findall(r"^### C\. .*\((\d+)\)", self.readme, re.M)
        self.assertEqual(int(header), n, "the C heading's count is stale")
        (total,) = re.findall(r"(\d+) ADR, design and kernel amendments \(C\)", self.readme)
        self.assertEqual(int(total), n, "the Totals line's C count is stale")

    def test_both_contracts_cite_the_new_c_number(self) -> None:
        """Pinned to C104, this file's own amendment, not to whichever C row is newest.

        Until glue#42 this read `max(...)` and passed by luck, because C104 happened to be the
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

    def test_m10_has_the_amendment_section_and_says_what_oaf_runner_must_add(self) -> None:
        amend = named_section(contract("M10"), AMENDMENT)
        self.assertGreater(len(amend), MIN_BLOCK_CHARS, "M10's amendment section not parsed")
        f = flat(amend)
        self.assertRegex(f, r"What `oaf-runner` must add", "the amendment does not say what oaf-runner adds")
        self.assertIn("A143", f, "the allowlist definer's route-kind check is not mentioned")

    def test_the_amendment_names_the_tunnel_it_did_not_build(self) -> None:
        """The issue offered a TCP tunnel or a protocol-aware route; say which and why."""
        f = flat(named_section(contract("M10"), AMENDMENT))
        self.assertRegex(f, r"TCP tunnel", "the amendment does not name the alternative")
        self.assertRegex(
            f,
            r"tunnel was \*\*not taken\*\*|tunnel[^.]{0,60}not taken",
            "the amendment does not say the tunnel was not taken",
        )
        # Three reasons, each a defect the tunnel would have to avoid; one of them is the
        # credential, which is the rule the route exists to keep.
        for reason in ("Injection", "The command set", "The message"):
            self.assertIn(f"**{reason}.**", f, f"the amendment does not give the reason {reason!r}")


if __name__ == "__main__":
    unittest.main()
