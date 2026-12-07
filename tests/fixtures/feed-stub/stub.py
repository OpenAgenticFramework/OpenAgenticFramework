# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A news feed at ``https://feeds.example.org/news.xml``, for the RSS digest sample agent of the
assistant's exit test (OpenAgenticFramework#76).

Test-only. The sample agent (tests/exit/assistant/tooling_agent.md) reads one RSS feed on an
allowed host with the built-in ``rss.read``, which reaches ``https://<host>`` on port 443 through
the broker's credential-free route ``free.<host>`` and nowhere else. Nothing on the exit stack
answered ``feeds.example.org``, so its test could only fail, and its grader (``contains "-"``)
passed any answer with a hyphen in it -- "please send me a feed URL" included.

**Deterministic on purpose.** The feed is the same three items every time (``ITEMS``), in a fixed
order with fixed dates, so the test can name what a correct digest must list: each item's title as
a bullet. tests/test_feed_stub.py holds the spec's grader to these titles.

Routes:

* ``GET /news.xml``       -- the RSS 2.0 feed (``application/rss+xml``), counted;
* ``GET /stub/requests``  -- ``{"feed": <count>}``: how many times the feed was read, so a pass can
  be told from an answer that never fetched it;
* anything else           -- 404.

Standard library only. TLS with the certificate scripts/first_run.sh signs for this run
(``DNS:feeds.example.org`` and the stub's own address), by the CA the broker already trusts there.
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

HOST = "feeds.example.org"
FEED_PATH = "/news.xml"
FEED_URL = f"https://{HOST}{FEED_PATH}"

#: The feed's items, newest first: (title, link, RFC 822 date, description). The titles are what
#: the sample agent's test looks for as bullets; change one and tests/test_feed_stub.py says where
#: the grader must follow.
ITEMS: tuple[tuple[str, str, str, str], ...] = (
    (
        "Harbour bridge reopens after repairs",
        f"https://{HOST}/news/harbour-bridge-reopens",
        "Tue, 24 Nov 2026 08:00:00 +0000",
        "The harbour bridge is open to traffic again after three weeks of repairs.",
    ),
    (
        "Library extends weekend opening hours",
        f"https://{HOST}/news/library-weekend-hours",
        "Mon, 23 Nov 2026 12:30:00 +0000",
        "The central library now opens until 20:00 on Saturdays and Sundays.",
    ),
    (
        "Council approves new cycle lanes",
        f"https://{HOST}/news/council-cycle-lanes",
        "Sun, 22 Nov 2026 17:15:00 +0000",
        "Four kilometres of protected cycle lanes will be built along the river.",
    ),
)


def feed_xml() -> bytes:
    """The feed: RSS 2.0, no DTD and no entity (``rss.read`` refuses either)."""
    items = "".join(
        "<item>"
        f"<title>{escape(title)}</title><link>{escape(link)}</link>"
        f"<pubDate>{escape(date)}</pubDate><description>{escape(text)}</description>"
        f"<guid>{escape(link)}</guid>"
        "</item>"
        for title, link, date, text in ITEMS
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        f"<title>Example News</title><link>https://{HOST}/</link>"
        "<description>Local news for the assistant exit test.</description>"
        f"{items}</channel></rss>"
    ).encode("utf-8")


def serve(
    host: str, port: int, *, cert: str = "", tls_key: str = "", quiet: bool = False
) -> ThreadingHTTPServer:
    """The stub on ``host:port``; TLS when ``cert`` and ``tls_key`` are both given."""
    counts = {"feed": 0}
    lock = threading.Lock()
    body = feed_xml()

    class Handler(BaseHTTPRequestHandler):
        server_version = "feed-stub"

        def log_message(self, fmt: str, *args: object) -> None:
            if not quiet:
                sys.stderr.write(f"feed-stub: {self.command} {self.path.split('?', 1)[0]}\n")

        def _send(self, status: int, payload: bytes = b"", kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == FEED_PATH:
                with lock:
                    counts["feed"] += 1
                self._send(200, body, "application/rss+xml; charset=utf-8")
            elif path == "/stub/requests":
                with lock:
                    snapshot = dict(counts)
                self._send(200, json.dumps(snapshot).encode())
            else:
                self._send(404)

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

    server = ThreadingHTTPServer((host, port), Handler)
    if cert and tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, tls_key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def main() -> int:
    port = int(os.environ.get("OAF_FEED_STUB_PORT", "8443"))
    cert, key = os.environ.get("OAF_FEED_STUB_CERT", ""), os.environ.get("OAF_FEED_STUB_KEY", "")
    if bool(cert) != bool(key):
        print("set both OAF_FEED_STUB_CERT and OAF_FEED_STUB_KEY, or neither", file=sys.stderr)
        return 2
    server = serve("0.0.0.0", port, cert=cert, tls_key=key)
    print(f"FEED-STUB-READY port {port} tls {'on' if cert else 'off'}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
