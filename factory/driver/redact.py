# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""One redaction for every text the driver writes: logs, claim comments, issue comments, errors.

Nothing in the driver formats a credential into a text on purpose. This makes a future mistake, or
a value echoed back by a server, come out as ``[redacted]`` wherever it would have been written.
"""

from __future__ import annotations

from typing import Any

MASK = "[redacted]"


class Redactor:
    def __init__(self, secrets: tuple[str, ...]) -> None:
        # Longest first, so a secret that contains another is masked whole.
        self._secrets = tuple(sorted({s for s in secrets if s}, key=len, reverse=True))

    def text(self, value: str) -> str:
        for secret in self._secrets:
            if secret in value:
                value = value.replace(secret, MASK)
        return value

    def value(self, value: Any) -> Any:
        """Every string inside a JSON-shaped value, keys included."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.text(k) if isinstance(k, str) else k: self.value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.value(v) for v in value]
        return value
