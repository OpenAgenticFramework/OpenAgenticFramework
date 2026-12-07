# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A Mattermost server's four calls, over HTTPS, for the phase 4 suite (OpenAgenticFramework#82).

Test-only. M13's Mattermost adapter (oaf-api m13_observability/adapters/mattermost.py) makes
exactly these requests, each through M10's egress proxy with the bot token injected:

* ``GET  /api/v4/users/me``                 -- the bot: ``{"id": <26 chars>}``
* ``GET  /api/v4/users/username/<name>``    -- the user a channel names: ``{"id": <26 chars>}``
* ``POST /api/v4/channels/direct``          -- ``[bot_id, user_id]`` -> ``{"id": <channel>}``
* ``POST /api/v4/posts``                    -- ``{channel_id, message}``: recorded, 201

and the test reads what was posted:

* ``GET  /stub/posts``                      -- every post, oldest first: ``{username, channel_id,
  message}``

Every route, ``/stub/posts`` included, wants ``Authorization: Bearer <OAF_MM_STUB_TOKEN>``: the
planted bot token, which only the platform's vault and the test hold, so the approval links the
posts carry are not readable by anyone else who can reach the host's address. A wrong or missing
token is 401 and is counted, never answered.

Standard library only. TLS with the certificate first_run.sh makes for this run (an IP SAN for the
host's private address, signed by a CA that exists for this run only).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("OAF_MM_STUB_TOKEN", "")
PORT = int(os.environ.get("OAF_MM_STUB_PORT", "8443"))
CERT = os.environ.get("OAF_MM_STUB_CERT", "")
KEY = os.environ.get("OAF_MM_STUB_KEY", "")
BOT = "b" * 26

_lock = threading.Lock()
_users: dict[str, str] = {}      # user id -> username
_channels: dict[str, str] = {}   # channel id -> username of the user in it
_posts: list[dict[str, str]] = []
_refused = 0

_USERNAME = re.compile(r"/api/v4/users/username/([a-z0-9._-]{1,64})")


def _id(seed: str) -> str:
    """A stable 26-character Mattermost-shaped id (lower-case letters and digits)."""
    digest = hashlib.sha256(seed.encode()).hexdigest()
    return "".join(c if c.isdigit() else chr(ord("a") + int(c, 16) - 10) for c in digest)[:26]


class Stub(BaseHTTPRequestHandler):
    server_version = "mattermost-stub"

    def log_message(self, fmt: str, *args: object) -> None:
        # The method and path only: a path never carries a token or a link here.
        sys.stderr.write(f"mattermost-stub: {self.command} {self.path.split('?')[0]}\n")

    def _send(self, status: int, body: object) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> object:
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            return None

    def _authorized(self) -> bool:
        global _refused
        ok = bool(TOKEN) and self.headers.get("Authorization") == f"Bearer {TOKEN}"
        if not ok:
            with _lock:
                _refused += 1
            self._send(401, {"id": "api.context.session_expired.app_error"})
        return ok

    def do_GET(self) -> None:
        if not self._authorized():
            return
        path = self.path.split("?")[0]
        if path == "/api/v4/users/me":
            self._send(200, {"id": BOT, "username": "oaf-bot"})
            return
        match = _USERNAME.fullmatch(path)
        if match:
            user = _id("user:" + match.group(1))
            with _lock:
                _users[user] = match.group(1)
            self._send(200, {"id": user, "username": match.group(1)})
            return
        if path == "/stub/posts":
            with _lock:
                self._send(200, {"posts": list(_posts), "refused": _refused})
            return
        self._send(404, {"id": "api.context.404.app_error"})

    def do_POST(self) -> None:
        if not self._authorized():
            return
        path = self.path.split("?")[0]
        body = self._body()
        if path == "/api/v4/channels/direct":
            if not (isinstance(body, list) and len(body) == 2 and all(isinstance(x, str) for x in body)):
                self._send(400, {"id": "api.channel.create_direct_channel.invalid"})
                return
            other = next((x for x in body if x != BOT), None)
            with _lock:
                username = _users.get(other or "")
            if username is None:
                self._send(400, {"id": "api.channel.create_direct_channel.invalid_user"})
                return
            channel = _id("dm:" + "".join(sorted(body)))
            with _lock:
                _channels[channel] = username
            self._send(201, {"id": channel, "type": "D"})
            return
        if path == "/api/v4/posts":
            if not isinstance(body, dict) or not isinstance(body.get("message"), str):
                self._send(400, {"id": "api.post.create_post.invalid"})
                return
            with _lock:
                username = _channels.get(str(body.get("channel_id")))
                if username is None:
                    self._send(403, {"id": "api.post.create_post.channel"})
                    return
                _posts.append({"username": username, "channel_id": str(body["channel_id"]),
                               "message": body["message"]})
            self._send(201, {"id": _id(f"post:{len(_posts)}"), "channel_id": body["channel_id"]})
            return
        self._send(404, {"id": "api.context.404.app_error"})


def main() -> None:
    if not TOKEN or not CERT or not KEY:
        sys.exit("OAF_MM_STUB_TOKEN, OAF_MM_STUB_CERT and OAF_MM_STUB_KEY are required")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Stub)  # noqa: S104 - published on one address only
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(CERT, KEY)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    sys.stderr.write(f"mattermost-stub: listening on {PORT}\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
