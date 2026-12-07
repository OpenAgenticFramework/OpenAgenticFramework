# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""RFC 6238 time-based one-time codes, from an `otpauth://totp/...` URI. Standard library only.

The first-run test (glue#69) enrols the operator in two-factor exactly as a person with an
authenticator app would: it reads the secret the setup screen shows and computes the code. It never
reaches into the server for a code, so a screen that showed the wrong secret fails the test.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

_ALGORITHMS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}


@dataclass(frozen=True)
class Totp:
    secret: bytes
    digits: int = 6
    period: int = 30
    algorithm: str = "SHA1"

    def at(self, unix_time: float) -> str:
        """The code for the period containing ``unix_time``."""
        counter = int(unix_time) // self.period
        mac = hmac.new(self.secret, struct.pack(">Q", counter), _ALGORITHMS[self.algorithm]).digest()
        offset = mac[-1] & 0x0F
        value = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
        return str(value % 10**self.digits).zfill(self.digits)

    def seconds_left(self, unix_time: float) -> float:
        return self.period - (unix_time % self.period)

    def step(self, unix_time: float) -> int:
        """The period counter for ``unix_time``: what the server's replay guard records."""
        return int(unix_time) // self.period

    def fresh(self, margin: float = 5.0, clock=time.time, sleep=time.sleep) -> str:
        """The current code, waiting for the next period when fewer than ``margin`` seconds remain,
        so the code is not stale by the time the server checks it."""
        return self.fresh_step(margin, clock, sleep)[0]

    def fresh_step(self, margin: float = 5.0, clock=time.time, sleep=time.sleep,
                   after: int | None = None) -> tuple[str, int]:
        """As :meth:`fresh`, with the period it is for, and never for a period at or before ``after``.

        The server spends a period once a code for it is admitted, and refuses that period's code
        again as a replay; a refusal counts as a wrong code toward its lock-out. So a caller that
        signs in more than once passes the period it last presented, and this waits for a later
        one rather than presenting it twice."""
        now = clock()
        if after is not None and self.step(now) <= after:
            sleep((after + 1) * self.period - now + 0.5)
            now = clock()
        left = self.seconds_left(now)
        if left < margin:
            sleep(left + 0.5)
            now = clock()
        return self.at(now), self.step(now)


def decode_secret(text: str) -> bytes:
    """A base32 secret as authenticator apps accept it: any case, spaces ignored, padding optional."""
    s = text.replace(" ", "").upper()
    if not s:
        raise ValueError("empty two-factor secret")
    return base64.b32decode(s + "=" * (-len(s) % 8))


def from_uri(uri: str) -> Totp:
    """Parse an ``otpauth://totp/...`` URI. Refuses anything else rather than guessing."""
    u = urlparse(uri)
    if u.scheme != "otpauth" or u.netloc != "totp":
        raise ValueError("not an otpauth://totp/ URI")
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    if "secret" not in q:
        raise ValueError("otpauth URI has no secret")
    algorithm = q.get("algorithm", "SHA1").upper()
    if algorithm not in _ALGORITHMS:
        raise ValueError(f"unsupported TOTP algorithm {algorithm!r}")
    return Totp(
        secret=decode_secret(q["secret"]),
        digits=int(q.get("digits", "6")),
        period=int(q.get("period", "30")),
        algorithm=algorithm,
    )
