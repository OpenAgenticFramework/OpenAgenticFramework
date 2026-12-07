# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""``python3 -m factory.driver --settings <file> [--once]``, from the repository root.

Exit codes: 0 stopped (``--once`` done, or interrupted); 2 the settings file is unsafe or invalid;
3 another driver holds this repository's lock; 4 ``--once`` and the pass failed.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from .clients import GitHub, IncompleteList, Oaf
from .core import Driver
from .redact import Redactor
from .settings import LockHeld, RepositoryLock, SettingsError, load
from .web import HttpError, TransportError

log = logging.getLogger("oaf.factory.driver")


class Redact(logging.Filter):
    """The last line of defence: no log record ever carries the API key or the GitHub token.

    Nothing in the driver formats either into a message; this filter makes a future mistake
    print ``[redacted]`` instead of the value.
    """

    def __init__(self, secrets: tuple[str, ...]) -> None:
        super().__init__()
        self._redactor = Redactor(secrets)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        masked = self._redactor.text(message)
        if masked != message:
            record.msg, record.args = masked, None
        return True


def build(settings) -> Driver:
    return Driver(
        github=GitHub(settings.github_api_url, settings.github_token, settings.repository,
                      settings.http_timeout_s),
        oaf=Oaf(settings.oaf_url, settings.api_key, settings.http_timeout_s),
        repository=settings.repository,
        implementer=settings.implementer_agent_id,
        reviewer=settings.reviewer_agent_id,
        ui_url=settings.ui_url,
        secrets=settings.secrets(),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m factory.driver", description=__doc__.splitlines()[0])
    parser.add_argument("--settings", required=True, help="the 0600 JSON settings file")
    parser.add_argument("--once", action="store_true", help="one pass, then exit")
    args = parser.parse_args(argv)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        settings = load(args.settings)
    except SettingsError as exc:
        log.error("%s", exc)
        return 2
    handler.addFilter(Redact(settings.secrets()))
    try:
        with RepositoryLock(settings):
            driver = build(settings)
            log.info("driving %s every %ss", settings.repository, settings.poll_interval_s)
            while True:
                try:
                    driver.tick()
                except (HttpError, TransportError, IncompleteList) as exc:
                    log.warning("pass failed: %s", exc)
                    if args.once:
                        return 4
                if args.once:
                    return 0
                time.sleep(settings.poll_interval_s)
    except LockHeld as exc:
        log.error("%s", exc)
        return 3
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
