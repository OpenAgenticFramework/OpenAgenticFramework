# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The mail catcher of `compose.stub.yaml`, from a test's side (oaf-api#349). Standard library only.

Two things a test needs to see the install's mail:

* `smtp_settings(smtp_addr)` -- the body of `PUT /v1/operator/email-delivery`
  (`configureEmailDelivery`) that points the install at the catcher, from `OAF_FIRSTRUN_MAIL_SMTP`
  (`<host private address>:<port>`, set by `scripts/first_run.sh`). The operator sends it with their
  own session, after setup, as they would for a real mail server. `tls` is `none`: the catcher
  speaks plain SMTP on a private address, which oaf-api admits for plaintext, and over a plaintext
  setting oaf-api never presents the credential, so the planted one below never leaves the vault. Once it is set, `email_delivery_configured` is true and
  sign-up queues a verification mail, which the API process's delivery pass sends within about 15 s.
* `wait_for_link(mail_url, to, ...)` -- the newest message to `to` that carries a link, read from the
  catcher's message API (`OAF_FIRSTRUN_MAIL_URL`, set by `scripts/first_run.sh`), polled under a
  deadline and an iteration cap. The link is a bearer value: it is returned, never printed.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request

def smtp_settings(smtp_addr: str) -> dict[str, object]:
    """The `configureEmailDelivery` body for the catcher at `smtp_addr` (`host:port`)."""
    host, _, port = smtp_addr.rpartition(":")
    return {
        "host": host,
        "port": int(port),
        "tls": "none",
        "from_address": "oaf@first-run.example.test",
        "credential": {"username": "first-run", "password": "PLANTED-mail-catcher-unused"},
    }
LINK = re.compile(r"https?://\S+#token=\S+")


def _get(url: str) -> object:
    with urllib.request.urlopen(url, timeout=10) as resp:  # noqa: S310 - 127.0.0.1, from the script
        return json.load(resp)


def messages_to(mail_url: str, to: str) -> list[dict[str, object]]:
    """The catcher's summaries of every message to `to`, newest first."""
    query = urllib.parse.urlencode({"query": f"to:{to}"})
    found = _get(f"{mail_url.rstrip('/')}/api/v1/search?{query}")
    assert isinstance(found, dict)
    return list(found.get("messages") or [])


def text_of(mail_url: str, message_id: str) -> str:
    message = _get(f"{mail_url.rstrip('/')}/api/v1/message/{urllib.parse.quote(message_id)}")
    assert isinstance(message, dict)
    return str(message.get("Text") or "")


def wait_for_link(
    mail_url: str, to: str, *, deadline_s: float = 90.0, every_s: float = 2.0, max_polls: int = 60
) -> str:
    """The link in the newest message to `to`. Fails with what it saw, never with the link."""
    start = time.monotonic()
    seen = 0
    for _ in range(max_polls):
        found = messages_to(mail_url, to)
        seen = len(found)
        for summary in found:
            match = LINK.search(text_of(mail_url, str(summary["ID"])))
            if match:
                return match.group(0)
        if time.monotonic() - start > deadline_s:
            break
        time.sleep(every_s)
    raise AssertionError(f"no message with a link reached {to} ({seen} message(s) to it seen)")
