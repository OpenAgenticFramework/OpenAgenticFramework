# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the first-run job's two standard-library helpers (glue#69). Run from the root:

    python3 -I -m unittest discover -s tests -v      (or: uv run pytest tests -q)

`scripts/first_run_link.py` picks the setup link out of `first-boot`'s log, and
`e2e/first_run/totp.py` computes the two-factor code the browser types. Both decide whether the
first-run job can pass at all, and neither needs Docker or a browser to be checked, so they are
checked here, where every pull request runs them.
"""

import importlib.util
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolves the module by name
    spec.loader.exec_module(mod)
    return mod


link = _load("first_run_link", ROOT / "scripts" / "first_run_link.py")
totp = _load("first_run_totp", ROOT / "e2e" / "first_run" / "totp.py")

TOKEN = "A" * 21 + "_-" + "b" * 20  # 43 url-safe characters, the shape token_urlsafe(32) prints
LINE = f"Setup link (valid 24 hours): http://localhost:8080/setup#{TOKEN}"


def run_main(stdin_text, *args):
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(stdin_text)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = link.main(list(args))
    finally:
        sys.stdin = old
    return code, out.getvalue(), err.getvalue()


class FindSetupLink(unittest.TestCase):
    def test_one_link_among_other_lines(self):
        log = f"Service token for auth: registered\n{LINE}\nfirst boot: done\n"
        self.assertEqual(link.find_setup_link(log), f"http://localhost:8080/setup#{TOKEN}")

    def test_link_with_crlf_and_prefix_is_found(self):
        log = f"first-boot-1  | {LINE}\r\n"
        self.assertEqual(link.find_setup_link(log), f"http://localhost:8080/setup#{TOKEN}")

    def test_no_link_fails(self):
        # Negative control: what first-boot prints when a live link already exists.
        log = "Setup link: a usable one already exists and cannot be printed again\n"
        with self.assertRaisesRegex(link.LinkError, "printed no setup link"):
            link.find_setup_link(log)

    def test_redacted_report_line_is_not_a_link(self):
        log = "Setup link (valid 24 hours): <the link was printed to the operator>\n"
        with self.assertRaises(link.LinkError):
            link.find_setup_link(log)

    def test_two_links_fail(self):
        with self.assertRaisesRegex(link.LinkError, "2 setup links"):
            link.find_setup_link(f"{LINE}\n{LINE.replace('A', 'C')}\n")

    def test_main_writes_the_link_to_stdout_only(self):
        code, out, err = run_main(f"x\n{LINE}\n")
        self.assertEqual(code, 0)
        self.assertEqual(out, f"http://localhost:8080/setup#{TOKEN}\n")
        self.assertNotIn(TOKEN, err)

    def test_main_failure_prints_nothing_on_stdout(self):
        code, out, err = run_main("no link here\n")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("FAIL", err)

    def test_redact_removes_well_formed_and_malformed_links(self):
        text = f"{LINE}\nSetup link (valid 24 hours): garbage{TOKEN}\n"
        code, out, _ = run_main(text, "--redact")
        self.assertEqual(code, 0)
        self.assertNotIn(TOKEN, out)
        self.assertEqual(out.count("<redacted>"), 2)


class Totp(unittest.TestCase):
    # RFC 6238 appendix B, SHA1, 8 digits; secret "12345678901234567890".
    RFC_SECRET = b"12345678901234567890"

    def test_rfc6238_vectors(self):
        t = totp.Totp(secret=self.RFC_SECRET, digits=8)
        for when, want in ((59, "94287082"), (1111111109, "07081804"), (1234567890, "89005924"),
                           (2000000000, "69279037")):
            self.assertEqual(t.at(when), want, when)

    def test_uri_parsing_matches_the_raw_secret(self):
        import base64
        b32 = base64.b32encode(self.RFC_SECRET).decode().rstrip("=")
        t = totp.from_uri(f"otpauth://totp/OAF:ada%40example.test?secret={b32.lower()}&issuer=OAF")
        self.assertEqual((t.secret, t.digits, t.period, t.algorithm), (self.RFC_SECRET, 6, 30, "SHA1"))
        self.assertEqual(t.at(59), "287082")  # the 8-digit vector's last six

    def test_uri_refusals(self):
        for bad in ("https://totp/x?secret=AAAA", "otpauth://hotp/x?secret=AAAA",
                    "otpauth://totp/x?issuer=OAF", "otpauth://totp/x?secret=AAAA&algorithm=MD5"):
            with self.assertRaises(ValueError, msg=bad):
                totp.from_uri(bad)

    def test_fresh_waits_out_a_nearly_spent_period(self):
        t = totp.Totp(secret=self.RFC_SECRET)
        clock = iter([58.0, 60.6])
        slept = []
        code = t.fresh(clock=lambda: next(clock), sleep=slept.append)
        self.assertEqual(slept, [2.5])
        self.assertEqual(code, t.at(60.6))


if __name__ == "__main__":
    unittest.main()
