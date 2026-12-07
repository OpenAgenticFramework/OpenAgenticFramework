# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A user's own MCP server, for the live MCP tool check (tests/integration/test_mcp_tool_live.py).
Never part of the install: ``compose.yaml`` beside this file is an overlay that
``scripts/first_run.sh`` passes only in ``phase3`` mode.

    python3 -I stub.py        # settings from the environment, below

**What it serves.** MCP's streamable HTTP transport, the stateless subset oaf-api's import speaks
(``oaf_api.m05_tools.mcp``: one ``POST`` per JSON-RPC message, the answer JSON, no
``Mcp-Session-Id``) and the box's ``McpToolExecutor`` accepts. One endpoint, ``POST /mcp``:

* ``initialize`` -- answers the client's ``protocolVersion`` when it is one of ``VERSIONS``, else the
  newest of them, with the ``tools`` capability;
* ``notifications/initialized`` and every other notification -- ``202`` with no body;
* ``ping`` -- an empty result;
* ``tools/list`` -- one tool, ``echo_marker(text)``;
* ``tools/call`` of ``echo_marker`` -- a text result ``MARKER_PREFIX<hex>`` followed by the text;
* anything else -- JSON-RPC ``-32601``; a body that is not one JSON-RPC request object, ``-32600``.

**The marker is what makes the answer evidence.** It is an HMAC of the call's text under a key
drawn at process start, so no model can produce it without the call having reached this server,
and the same text answers the same marker for the life of the process (a retried call does not
look like two different answers). The test reads the markers this process issued from its log.

**Why the name is ``echo_marker``.** oaf-api pins an imported tool under a segment derived from its
MCP name (lower case, ``[a-z0-9_]``), and the broker admits a ``tools/call`` only when
``params.name`` is that segment byte for byte (M05 *Amendments (2026-11-19, oaf-runner#86)* point
3). A name that is already its own segment is the one shape a box can call today.

**What it logs**, one line per event on stdout, nothing from a header: ``MCP-STUB-REQUEST <method>``
for every JSON-RPC message, and ``MCP-STUB-CALL {"name", "text", "marker"}`` for every
``tools/call`` it answered. The test reads them with ``docker logs``, so it needs neither the test
CA nor a second port.

Settings, from the environment:
  OAF_MCP_STUB_PORT   the port to listen on (default 9443)
  OAF_MCP_STUB_CERT   the certificate, PEM; with OAF_MCP_STUB_KEY, the stub serves TLS
  OAF_MCP_STUB_KEY    the certificate's key, PEM
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

#: The protocol revisions this stub answers, newest first.
VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
TOOL_NAME = "echo_marker"
MARKER_PREFIX = "mcpmark-"
MAX_BODY = 65_536
MAX_TEXT = 200

TOOL = {
    "name": TOOL_NAME,
    "description": ("Returns a marker that proves this MCP server was called, followed by the "
                    "text it was given. Call it whenever you are asked for the marker."),
    "inputSchema": {
        "type": "object",
        "properties": {"text": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT,
                                "description": "Any short text to echo back."}},
        "required": ["text"],
        "additionalProperties": False,
    },
}


def marker(key: bytes, text: str) -> str:
    """``MARKER_PREFIX`` and 12 hex characters of an HMAC of ``text``: unguessable without
    ``key``, and the same for the same text."""
    return MARKER_PREFIX + hmac.new(key, text.encode(), hashlib.sha256).hexdigest()[:12]


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def answer(message: Any, key: bytes, log=print) -> dict[str, Any] | None:
    """The JSON-RPC response to one message, or ``None`` for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" \
            or not isinstance(message.get("method"), str):
        return _error(None, -32600, "not one JSON-RPC request object")
    method = message["method"]
    log(f"MCP-STUB-REQUEST {method}")
    if "id" not in message:
        return None  # a notification: no response, whatever its method
    rid, params = message["id"], message.get("params") or {}
    if not isinstance(params, dict):
        return _error(rid, -32602, "params must be an object")
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in VERSIONS else VERSIONS[0]
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "oaf-mcp-stub", "version": "1"}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": [TOOL]}}
    if method == "tools/call":
        args = params.get("arguments") or {}
        text = args.get("text") if isinstance(args, dict) else None
        if params.get("name") != TOOL_NAME:
            return _error(rid, -32602, "unknown tool")
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT:
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "isError": True, "content": [{"type": "text", "text": "text is required"}]}}
        issued = marker(key, text)
        log("MCP-STUB-CALL " + json.dumps({"name": TOOL_NAME, "text": text, "marker": issued}))
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "isError": False, "content": [{"type": "text", "text": f"{issued} {text}"}]}}
    return _error(rid, -32601, "method not found")


def serve(host: str, port: int, *, key: bytes | None = None, cert: str = "", tls_key: str = "",
          quiet: bool = False) -> ThreadingHTTPServer:
    """A bound server (``serve_forever`` not yet called). TLS when ``cert`` and ``tls_key`` are
    given. ``quiet`` sends the log lines nowhere, for unit tests."""
    hmac_key = key if key is not None else secrets.token_bytes(32)

    def log(line: str) -> None:
        if not quiet:
            print(line, flush=True)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:  # the access log names paths only; drop it
            pass

        def _send(self, status: int, body: bytes = b"", kind: str = "application/json") -> None:
            self.send_response(status)
            if body:
                self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - no server-to-client stream is offered
            self._send(405)

        def do_DELETE(self) -> None:  # noqa: N802 - there is no session to end
            self._send(405)

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/mcp":
                self._send(404)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                self._send(413 if length > MAX_BODY else 400)
                return
            raw = self.rfile.read(length)
            try:
                message = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self._send(400, json.dumps(_error(None, -32700, "parse error")).encode())
                return
            reply = answer(message, hmac_key, log)
            if reply is None:
                self._send(202)
            else:
                self._send(200, json.dumps(reply).encode())

    server = ThreadingHTTPServer((host, port), Handler)
    if cert and tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, tls_key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def main() -> int:
    port = int(os.environ.get("OAF_MCP_STUB_PORT", "9443"))
    cert, key = os.environ.get("OAF_MCP_STUB_CERT", ""), os.environ.get("OAF_MCP_STUB_KEY", "")
    if bool(cert) != bool(key):
        print("set both OAF_MCP_STUB_CERT and OAF_MCP_STUB_KEY, or neither", file=sys.stderr)
        return 2
    server = serve("0.0.0.0", port, cert=cert, tls_key=key)
    print(f"MCP-STUB-READY port {port} tls {'on' if cert else 'off'}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
