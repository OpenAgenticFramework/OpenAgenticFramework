#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Find the setup link in `first-boot`'s log and hand it on through a pipe, never a file or a log.

Used by `scripts/first_run.sh` (glue#69). `oaf-admin first-boot` prints the link once, as contract
M17 section 2b words it:

    Setup link (valid 24 hours): <ui_origin>/setup#<token>

The link is a bearer value: whoever holds it can create the installation's first admin. So this
reads the log on stdin and writes the one link it found to **stdout only**, which the caller pipes
straight into the browser container's stdin. Every status line goes to stderr and names no secret.
The link is never written to a file, an environment variable or a log.

Exactly one match or a failure. Zero means first boot printed no link (setup already finished, a
live link already existed, or the command never ran); more than one means two first boots minted
two links, and a test that picked either would be choosing between installs it cannot tell apart.

    docker compose -p P logs --no-color --no-log-prefix first-boot \
      | python3 -I scripts/first_run_link.py | docker run -i ... (the test reads stdin)
"""

from __future__ import annotations

import argparse
import re
import sys

PREFIX = "Setup link (valid 24 hours): "
# The origin is scheme and authority only; the path is whatever the command printed, so a link
# with a different path is reported as itself by the test rather than silently refused here.
LINK = re.compile(re.escape(PREFIX) + r"(?P<link>https?://[^\s/#?]+/\S*)")
REDACTED = PREFIX + "<redacted>"
# Redaction is wider than the match on purpose: anything after the prefix, well-formed or not.
ANY_AFTER_PREFIX = re.compile(re.escape(PREFIX) + r"\S+")


class LinkError(Exception):
    """No link, or more than one. The message holds no secret."""


def find_setup_link(log: str) -> str:
    """The one setup link in ``log``. Raises :class:`LinkError` on zero or several."""
    found = [m.group("link") for m in LINK.finditer(log.replace("\r", "\n"))]
    if not found:
        raise LinkError(
            "first-boot printed no setup link (expected one line starting "
            f"{PREFIX!r}); setup may already be finished, a live link may already exist, "
            "or first-boot did not run"
        )
    if len(found) > 1:
        raise LinkError(f"first-boot's log holds {len(found)} setup links, expected exactly one")
    return found[0]


def redact(text: str) -> str:
    """``text`` with every setup link replaced, for printing a log that may hold one."""
    return ANY_AFTER_PREFIX.sub(REDACTED, text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--redact", action="store_true", help="copy stdin to stdout, links redacted")
    args = ap.parse_args(argv)
    log = sys.stdin.read()
    if args.redact:
        sys.stdout.write(redact(log))
        return 0
    try:
        link = find_setup_link(log)
    except LinkError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    print("first-run: found exactly one setup link in first-boot's log", file=sys.stderr)
    sys.stdout.write(link + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
