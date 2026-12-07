# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The upstream path relay for tests/exit/engine_a_live.sh (glue#79, exit check 4).

oaf-engines tests/engine_a/live_broker.py before oaf-engines#158 sends to OAF_LIVE_UPSTREAM's host only
and drops its path, and OpenRouter's Anthropic-protocol route lives under /api. This relay holds no
key: it forwards each POST, headers as received (the broker's key header included), to the upstream
plus the request path, and streams the answer back. Prints its port; logs nothing. Standard library
only. Remove it once the pinned oaf-engines carries #158.
"""

import http.client
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

UP = urlsplit(sys.argv[1] if len(sys.argv) > 1 else "https://openrouter.ai/api")
_HOP = {"host", "content-length", "connection", "accept-encoding", "transfer-encoding"}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        return

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        headers = {k: v for k, v in self.headers.items() if k.lower() not in _HOP}
        conn = http.client.HTTPSConnection(UP.netloc, timeout=600)
        conn.request("POST", UP.path.rstrip("/") + self.path, body=body, headers=headers)
        r = conn.getresponse()
        self.send_response(r.status)
        for n, v in r.getheaders():
            if n.lower() not in {"transfer-encoding", "connection", "content-length"}:
                self.send_header(n, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        while chunk := r.read1(65536):
            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        conn.close()


s = ThreadingHTTPServer(("127.0.0.1", 0), H)
print(s.server_address[1], flush=True)
s.serve_forever()
