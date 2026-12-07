# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The driver's settings file and its lock.

The settings file holds two credentials (the OAF API key and the driver's GitHub token), so it is
read only if nobody but its owner can read it: a regular file, not a symbolic link, owned by the
user running the driver, with no group or other permission bit set (``chmod 600``). The checks are
made on the open file descriptor, so the file cannot be swapped between the check and the read.

The lock makes "one driver per repository" true on one host: it is keyed by the repository,
``<lock dir>/<owner>__<name>.lock`` with the lock dir ``~/.oaf-factory/locks`` unless the settings
name another, so two settings files for one repository exclude each other wherever they live. It is
an advisory ``flock``: it does not reach another host, and the docs say a second host is unsupported.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

REPOSITORY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
AGENT_ID = re.compile(r"[a-z]{2,5}_[0-9a-f]{32}")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
MAX_SETTINGS = 64 * 1024

REQUIRED = {
    "oaf_url": str,
    "api_key": str,
    "implementer_agent_id": str,
    "reviewer_agent_id": str,
    "repository": str,
    "github_token": str,
}
OPTIONAL = {
    "ui_url": str,
    "github_api_url": str,
    "poll_interval_s": (int, float),
    "http_timeout_s": (int, float),
    "lock_dir": str,
}
DEFAULT_LOCK_DIR = "~/.oaf-factory/locks"


class SettingsError(Exception):
    """The settings file is unsafe or invalid. The message never contains a value from it."""


@dataclass(frozen=True)
class Settings:
    oaf_url: str
    api_key: str
    implementer_agent_id: str
    reviewer_agent_id: str
    repository: str
    github_token: str
    ui_url: str
    github_api_url: str = "https://api.github.com"
    poll_interval_s: float = 30.0
    http_timeout_s: float = 30.0
    path: Path = Path()
    lock_dir: Path = Path(DEFAULT_LOCK_DIR).expanduser()

    def __repr__(self) -> str:  # the dataclass default would print both credentials
        return f"Settings(repository={self.repository!r}, oaf_url={self.oaf_url!r})"

    def secrets(self) -> tuple[str, ...]:
        return (self.api_key, self.github_token)


def load(path: str | os.PathLike[str]) -> Settings:
    path = Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except OSError as exc:
        raise SettingsError(f"cannot open the settings file {path}: {exc.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise SettingsError(f"{path} is not a regular file")
        if info.st_uid != os.geteuid():
            raise SettingsError(f"{path} is not owned by the user running the driver")
        if info.st_mode & 0o077:
            raise SettingsError(
                f"{path} can be read or written by others (mode {stat.S_IMODE(info.st_mode):o}); "
                f"run: chmod 600 {path}")
        raw = os.read(fd, MAX_SETTINGS + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_SETTINGS:
        raise SettingsError(f"{path} is larger than {MAX_SETTINGS} bytes")
    try:
        data = json.loads(raw)
    except ValueError:
        raise SettingsError(f"{path} is not valid JSON") from None
    if not isinstance(data, dict):
        raise SettingsError(f"{path} must hold one JSON object")
    return _validate(data, path.resolve())


def _validate(data: dict, path: Path) -> Settings:
    unknown = sorted(set(data) - set(REQUIRED) - set(OPTIONAL))
    if unknown:
        raise SettingsError(f"unknown settings: {', '.join(unknown)}")
    for key, kind in REQUIRED.items():
        if key not in data:
            raise SettingsError(f"missing setting: {key}")
    for key, kind in {**REQUIRED, **OPTIONAL}.items():
        if key in data and (not isinstance(data[key], kind) or isinstance(data[key], bool)):
            raise SettingsError(f"setting {key} has the wrong type")
    for key in ("api_key", "github_token"):
        if not data[key] or any(c.isspace() for c in data[key]):
            raise SettingsError(f"setting {key} is empty or contains whitespace")
    if not REPOSITORY.fullmatch(data["repository"]):
        raise SettingsError("setting repository must be owner/name")
    for key in ("implementer_agent_id", "reviewer_agent_id"):
        if not AGENT_ID.fullmatch(data[key]):
            raise SettingsError(f"setting {key} is not an agent id")
    if data["implementer_agent_id"] == data["reviewer_agent_id"]:
        raise SettingsError("the implementer and the reviewer must be different agents")
    oaf_url = _base_url(data["oaf_url"], "oaf_url")
    ui_url = _base_url(data.get("ui_url", oaf_url), "ui_url")
    github_api_url = _base_url(data.get("github_api_url", "https://api.github.com"), "github_api_url")
    poll = float(data.get("poll_interval_s", 30))
    timeout = float(data.get("http_timeout_s", 30))
    if not 1 <= poll <= 3600:
        raise SettingsError("setting poll_interval_s must be between 1 and 3600")
    if not 0.1 <= timeout <= 120:
        raise SettingsError("setting http_timeout_s must be between 0.1 and 120")
    lock_dir = Path(data.get("lock_dir", DEFAULT_LOCK_DIR)).expanduser()
    if not lock_dir.is_absolute():
        raise SettingsError("setting lock_dir must be an absolute path (or start with ~)")
    return Settings(
        oaf_url=oaf_url, api_key=data["api_key"], implementer_agent_id=data["implementer_agent_id"],
        reviewer_agent_id=data["reviewer_agent_id"], repository=data["repository"],
        github_token=data["github_token"], ui_url=ui_url, github_api_url=github_api_url,
        poll_interval_s=poll, http_timeout_s=timeout, path=path, lock_dir=lock_dir)


def _base_url(value: str, key: str) -> str:
    """``https://…``, or ``http://`` to a loopback host only (the stack binds 127.0.0.1)."""
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SettingsError(f"setting {key} must be an http(s) URL")
    if parts.scheme == "http" and parts.hostname not in LOOPBACK:
        raise SettingsError(f"setting {key} may use http only for a loopback host; use https")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise SettingsError(f"setting {key} must not carry credentials, a query or a fragment")
    return value.rstrip("/")


class LockHeld(Exception):
    """Another driver holds this repository's lock."""


class RepositoryLock:
    """An exclusive, non-blocking ``flock`` on ``<lock dir>/<owner>__<name>.lock``, case-folded.

    Every driver on a host must use the same lock dir: a driver given another ``lock_dir`` takes
    another file and the lock no longer excludes it.
    """

    def __init__(self, settings: Settings) -> None:
        # GitHub names are case-insensitive: ``Owner/Repo`` and ``owner/repo`` are one repository and
        # must take one lock.
        owner, name = settings.repository.lower().split("/", 1)
        self.dir = settings.lock_dir
        self.path = self.dir / f"{owner}__{name}.lock"
        self._fd: int | None = None

    def __enter__(self) -> "RepositoryLock":
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise LockHeld(f"another driver holds {self.path}") from None
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        self._fd = fd
        return self

    def __exit__(self, *exc: object) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None
