# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""JSON over HTTP for the driver: bounded timeouts, bounded bodies, no redirects, no secret in errors.

Both clients (GitHub and the OAF API) go through ``JsonHttp``. Each instance holds exactly one
base URL and one ``Authorization`` value, so a credential can only ever be sent to the host it was
configured for: a redirect is refused rather than followed, because ``urllib`` would otherwise
carry the header to wherever the ``Location`` points.

Errors carry the status and, when the body is a JSON error, its machine code -- never a header and
never the request, so an exception message is safe to log.
"""

from __future__ import annotations

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

ERROR_CODE = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)+")
MAX_BODY = 16 * 1024 * 1024  # a response larger than this is refused, not read into memory
_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


class TransportError(Exception):
    """The request did not produce an HTTP answer: a timeout, a refused connection, a reset."""


class HttpError(Exception):
    """An HTTP answer other than 2xx."""

    def __init__(self, method: str, path: str, status: int, code: str | None) -> None:
        super().__init__(f"{method} {path}: HTTP {status}" + (f" {code}" if code else ""))
        self.status = status
        self.code = code

    @property
    def transient(self) -> bool:
        """Worth trying again later: a server error, a rate limit or a request timeout."""
        return self.status >= 500 or self.status in (408, 429)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None  # the 3xx then surfaces as an HTTPError, which ``request`` turns into HttpError


@dataclass
class Response:
    status: int
    body: Any
    headers: dict[str, str] = field(default_factory=dict)


class JsonHttp:
    """One base URL, one credential, one timeout."""

    def __init__(self, base_url: str, authorization: str, timeout_s: float,
                 extra_headers: dict[str, str] | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._authorization = authorization
        self._timeout = timeout_s
        self._extra = dict(extra_headers or {})
        self._opener = urllib.request.build_opener(_NoRedirect())

    def __repr__(self) -> str:  # never show the credential, even in a traceback's locals
        return f"JsonHttp({self._base!r})"

    def request(self, method: str, path: str, body: Any = None,
                headers: dict[str, str] | None = None) -> Response:
        """``path`` is relative to the base, or an absolute URL on the same origin (a next link)."""
        url = self._url(path)
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", self._authorization)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "oaf-factory-driver")
        for name, value in {**self._extra, **(headers or {})}.items():
            req.add_header(name, value)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        shown = urllib.parse.urlsplit(url).path
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                raw = resp.read(MAX_BODY + 1)
                status, resp_headers = resp.status, {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read(64 * 1024)
            except (OSError, socket.timeout):
                raw = b""
            raise HttpError(method, shown, exc.code, _error_code(raw)) from None
        except (urllib.error.URLError, OSError, socket.timeout) as exc:
            reason = getattr(exc, "reason", exc)
            raise TransportError(f"{method} {shown}: {type(reason).__name__}") from None
        if len(raw) > MAX_BODY:
            raise TransportError(f"{method} {shown}: response larger than {MAX_BODY} bytes")
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            raise TransportError(f"{method} {shown}: the response is not JSON") from None
        return Response(status, parsed, resp_headers)

    def _url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            mine, theirs = urllib.parse.urlsplit(self._base), urllib.parse.urlsplit(path)
            if (theirs.scheme, theirs.netloc) != (mine.scheme, mine.netloc):
                # A next link pointing anywhere else would carry the credential there.
                raise TransportError("a pagination link points at another origin")
            return path
        return self._base + path


def next_link(headers: dict[str, str]) -> str | None:
    """The ``rel="next"`` URL of a GitHub ``Link`` header, if there is one."""
    match = _NEXT.search(headers.get("link", ""))
    return match.group(1) if match else None


def _error_code(raw: bytes) -> str | None:
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and "code" in err:
            # The OAF error envelope. A code is server text that reaches comments and logs, so only
            # the shape of a real code (``run.idempotency_conflict``) passes, at most 64 characters.
            code = err["code"]
            if isinstance(code, str) and len(code) <= 64 and ERROR_CODE.fullmatch(code):
                return code
            return "unknown"
    return None
