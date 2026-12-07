# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Phase 3 exit check 3's scanner (OpenAgenticFramework#79): look for a planted secret, in every
form a careless path could write it, in a set of named texts.

    from check_no_secret import forms, scan
    hits = scan({"api logs": text, "run events": json_text}, ["ghp-PLANTED-..."])

Forms: the raw value, its base64 (standard and URL-safe, unpadded), its URL encoding, its JSON
string escape, and a `user:secret` Basic header's base64 for the user names git and the broker use.
`scan` answers `{text name: [form names]}`, empty when nothing is found. It never returns or prints
the secret itself, only the name of the form that matched.

The exit check is only as good as this function, so the suite runs a negative control first: the
same scan over a text with the secret planted on purpose must report it (`planted_control`).
"""

from __future__ import annotations

import base64
import json
import urllib.parse

__all__ = ["forms", "planted_control", "scan"]

BASIC_USERS = ("x-access-token", "oaf", "git", "")


def forms(secret: str) -> dict[str, str]:
    raw = secret.encode()
    out = {
        "raw": secret,
        "base64": base64.b64encode(raw).decode().rstrip("="),
        "base64url": base64.urlsafe_b64encode(raw).decode().rstrip("="),
        "urlencoded": urllib.parse.quote(secret, safe=""),
        "json": json.dumps(secret)[1:-1],
    }
    for user in BASIC_USERS:
        out[f"basic:{user or '<empty>'}"] = base64.b64encode(f"{user}:{secret}".encode()).decode().rstrip("=")
    # Forms equal to the raw value add nothing and would double-report one hit.
    return {k: v for k, v in out.items() if k == "raw" or v != secret}


def scan(texts: dict[str, str], secrets: list[str]) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for secret in secrets:
        if len(secret) < 8:
            raise ValueError("a planted secret shorter than 8 characters would match by chance")
        for name, form in forms(secret).items():
            for where, text in texts.items():
                if form and form in text:
                    hits.setdefault(where, []).append(name)
    return hits


def planted_control(secret: str) -> dict[str, list[str]]:
    """The negative control: the secret planted in a log line, raw and as a Basic header. The
    caller asserts both forms are reported; a scanner that finds nothing here proves nothing."""
    planted = {
        "planted log": f"2026-01-01T00:00:00Z INFO request with key {secret} sent",
        "planted header": "Authorization: Basic " + forms(secret)["basic:x-access-token"],
    }
    return scan(planted, [secret])
