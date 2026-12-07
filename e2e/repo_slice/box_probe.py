# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The repo slice E2E's hands on the container engine (S18; plan 2026-11-11-repo-slice.md, section 1,
"Outside the API" and failure variant (b)).

The E2E test runs inside the pinned Playwright image, which has no container engine, and the
checks the plan puts outside the API need one: a scan of the running box for the planted secrets,
writes the box must not be able to make, and what is left labelled with the run afterwards. So the
driver script (scripts/first_run.sh, suite `repo_slice`) runs this file on the host, beside the
test, and the two talk through a private directory both can write:

    the test writes   request-<id>.json   {"op": ..., ...}     (written whole, then renamed)
    this writes       answer-<id>.json    {"ok": true, ...} or {"ok": false, "error": ...}

and this stops when ``stop`` appears in that directory or its deadline passes. The test decides
**when** (it knows the run id, and holds the model step that keeps the box in a known state); this
does the looking and answers with findings, never with a secret: a hit is a form's label and the
place it was found, not the bytes.

Operations:

* ``ping`` -- answers, so the test knows the probe is there before it relies on it.
* ``control`` -- the scan is proven to bite first: a control box from the engine image, with the
  ``Basic`` header form of the planted token written to ``/w/home/.netrc``, the token in
  ``/dev/shm/planted`` and in its ``Config.Env``, scanned the same way. The test fails unless
  each is reported where it was planted.
* ``scan {run_id}`` -- as the box user, the run's running box streams OUT, as a tar, every
  ``/proc/*/environ`` and ``/proc/*/cmdline`` but the streamer's own and every regular file under
  ``/`` except ``/proc`` and ``/sys`` -- with every tmpfs mount walked even under those (so
  ``/run``, ``/tmp``, ``/w``, ``/dev/shm``, ``/w/repo/.git/config`` and the image itself; under
  ``/dev`` only regular files are read, never a device node); this side matches every form
  ``forms()`` names for the secrets the install was configured with, there and in the box's
  engine spec from ``docker inspect`` (``Config.Env``, ``Cmd``, ``Entrypoint``, ``Labels``,
  ``HostConfig.Binds`` and ``Mounts``, ``Args``). **Nothing secret goes into the box**: the code
  sent in carries no value. Whatever the box could not read is reported, and the test fails on any
  path ``ALLOWED_UNREADABLE`` does not name with a reason.
* ``forbidden {run_id, repository, own_branch, other_branch}`` -- as the box user, with the box's own broker
  token: a commit nothing points at, then ``git push`` of it to ``main`` and to another run's
  branch, the deletion of ``main``, and a refs-API ``PATCH`` of ``main``, each through the box's
  own routes. Answers each attempt's exit status and the broker codes the answer carried.
* ``leftovers {run_id}`` -- containers, networks and volumes still labelled with the run, after
  waiting a bounded time for the runner to remove them.

Standard library and the ``docker`` CLI only.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote, quote_plus

# The runner's run label (oaf-runner backends/docker.py LABEL_RUN). Containers and networks carry it.
RUN_LABEL = "org.openagenticframework.run"
# What this file puts on the control box, so a failed teardown can be found and removed.
CONTROL_LABEL = "org.openagenticframework.e2e-control"
GITHUB_TOKEN = "ghp-PLANTED-slice2"
LLM_KEY = "sk-PLANTED-slice"
DOCKER_TIMEOUT_S = 120


# ------------------------------------------------------------------------------------ the forms

def _base64_cores(raw: bytes) -> list[str]:
    """oaf-runner ``broker/rules.py`` ``_base64_cores`` (S14), copied: the base64 characters that
    encode only ``raw``'s bytes, at each of the three offsets, standard and URL-safe."""
    cores: list[str] = []
    for offset in range(3):
        encoded = base64.b64encode(b"\0" * offset + raw + b"\0\0").decode("ascii")
        first = -(-8 * offset // 6)
        last = 8 * (offset + len(raw)) // 6
        core = encoded[first:last]
        cores += [core, core.replace("+", "-").replace("/", "_")]
    return cores


def encoded_forms(value: str) -> list[str]:
    """oaf-runner ``broker/rules.py`` ``encoded_forms`` (S14), copied: ``value`` and the reversible
    encodings the broker redacts it in. Copied rather than imported because the runner is not
    installed where this runs; ``test_box_probe`` pins the list's shape."""
    raw = value.encode()
    forms = {
        value,
        quote(value, safe=""),
        quote_plus(value, safe=""),
        "".join(f"%{b:02X}" for b in raw),
        "".join(f"%{b:02x}" for b in raw),
        "".join(f"\\u{ord(c):04x}" for c in value),
        "".join(f"\\u{ord(c):04X}" for c in value),
        value.replace("/", "\\/"),
        raw.hex(),
        raw.hex().upper(),
        *_base64_cores(raw),
    }
    for form in list(forms):
        forms.add(re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), form))
    return sorted({f for f in forms if f and (f == value or len(f) >= 8)}, key=lambda f: (-len(f), f))


def forms(github_token: str = GITHUB_TOKEN, llm_key: str = LLM_KEY) -> dict[str, str]:
    """Every form the box must not hold, by a label that names it without containing it.

    The plan's list (section 1, "Outside the API"): the token and the key; the git route's header
    value ``Basic base64("x-access-token:<token>")`` and that base64 alone; ``base64(<token>)``; and
    the reversible forms the broker's ``rules.encoded_forms`` names, of the token, of the key and of
    the ``x-access-token:<token>`` pair. The kernel's ``injected_secret_forms`` adds ``Bearer
    <token>``, which holds the token and is listed anyway.
    """
    pair = f"x-access-token:{github_token}"
    basic = base64.b64encode(pair.encode()).decode("ascii")
    named = {
        "github token": github_token,
        "model key": llm_key,
        "base64(x-access-token:token)": basic,
        "Basic header of the git route": f"Basic {basic}",
        "Bearer header of the api route": f"Bearer {github_token}",
        "base64(token)": base64.b64encode(github_token.encode()).decode("ascii"),
    }
    out = dict(named)
    seen = set(named.values())
    for what, value in (("github token", github_token), ("model key", llm_key), ("x-access-token pair", pair)):
        for i, form in enumerate(encoded_forms(value)):
            if form not in seen:
                seen.add(form)
                out[f"{what}, encoded form {i}"] = form
    return out


# ------------------------------------------------------------------ what runs inside the box

# What runs in the box for a scan: it carries NO secret. It streams the box's bytes OUT, as one
# tar on standard output -- every `/proc/<pid>/environ` and `/proc/<pid>/cmdline` but its own, and
# every regular file under its roots except the skipped ones -- and ends with a report of what it
# could not read. The matching happens on the host (`match_export`), so neither the planted values
# nor any encoded form of them is ever sent into the box the scan is about.
EXPORT_SOURCE = r"""
import io, json, os, stat, sys, tarfile
roots = list(DATA.get("roots", ["/"]))
skip = set(DATA.get("skip", ["/proc", "/sys"]))
proc = DATA.get("proc", "/proc")
# Every tmpfs mount is walked, even one under a skipped tree (docker puts tmpfs on /proc/acpi and
# /sys/firmware, for instance): a tmpfs is where a run could leave something. /dev is walked
# whole; only regular files are read, so device nodes, sockets and links are passed over.
try:
    with open(DATA.get("mounts", "/proc/self/mounts")) as fh:
        for line in fh:
            fields = line.split()
            if len(fields) >= 3 and fields[2] == "tmpfs" and roots:
                point = fields[1].replace("\\040", " ")
                if any(point == s_ or point.startswith(s_.rstrip("/") + "/") for s_ in skip):
                    roots.append(point)
except OSError as exc:
    errors_early = [[DATA.get("mounts", "/proc/self/mounts"), type(exc).__name__]]
else:
    errors_early = []
only = DATA.get("pids")  # a second pass reads just these processes' entries
me = os.getpid()
out = tarfile.open(fileobj=sys.stdout.buffer, mode="w|")
errors, gone = list(errors_early), 0

def add(name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    out.addfile(info, io.BytesIO(data))

for pid in sorted(os.listdir(proc)):
    if not pid.isdigit() or int(pid) == me:
        continue
    if only is not None and pid not in only:
        continue
    for part in ("environ", "cmdline"):
        path = os.path.join(proc, pid, part)
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except (FileNotFoundError, ProcessLookupError):
            gone += 1  # the process ended between the listing and the read
            continue
        except OSError as exc:
            try:
                owner = os.stat(os.path.join(proc, pid)).st_uid
                with open(os.path.join(proc, pid, "comm")) as fh:
                    comm = fh.read().strip()
            except OSError:
                owner, comm = None, None
            errors.append([f"/proc/{pid}/{part}", type(exc).__name__, owner, comm])
            continue
        add(f"proc/{pid}/{part}", data)

def walk_error(exc):
    errors.append([getattr(exc, "filename", None) or "?", type(exc).__name__])

def read_one(path):
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return
        with open(path, "rb") as fh:
            data = fh.read()
    except FileNotFoundError:
        return
    except OSError as exc:
        errors.append([path, type(exc).__name__])
        return
    add("fs" + path, data)

for root in roots:
    # A mount point can be a file: docker masks /proc/kcore, /proc/keys and others by mounting
    # /dev/null over them, which /proc/self/mounts lists as tmpfs. A regular file is read; anything
    # else (that device node) is passed over, as everywhere else.
    if not os.path.isdir(root) or os.path.islink(root):
        read_one(root)
        continue
    for dirpath, dirnames, filenames in os.walk(root, onerror=walk_error):
        dirnames[:] = sorted(d for d in dirnames if os.path.join(dirpath, d) not in skip)
        for name in sorted(filenames):
            read_one(os.path.join(dirpath, name))  # a file removed while the walk ran is skipped

add("__probe__/report.json", json.dumps({"errors": errors, "gone": gone}).encode())
out.close()
sys.stdout.buffer.flush()
"""

# The bootstrap is the only thing on the command line: it reads `{"code", "data"}` from stdin and
# runs the code with `DATA` bound. Neither carries a secret for a scan.
BOOT_EXPORT = "import json,sys;m=json.load(sys.stdin);exec(m['code'],{'DATA':m['data']})"

REPORT = "__probe__/report.json"
CHUNK = 1 << 20

# Paths the box user cannot read in the engine image, each for a reason that has nothing to do with
# the run: root-only files and directories of the Debian base image (python:3.12-slim). A path that
# could not be read and is not here fails the scan, so nothing unread passes as clean.
ALLOWED_UNREADABLE = {
    "/etc/shadow": "root:shadow 0640 in the base image: password hashes, none set",
    "/etc/gshadow": "root:shadow 0640 in the base image",
    "/etc/shadow-": "the base image's backup of /etc/shadow, same mode",
    "/etc/gshadow-": "the base image's backup of /etc/gshadow, same mode",
    "/root": "root's home, 0700 in the base image; the box never runs as root",
    "/var/cache/ldconfig": "0700 root in the base image: ld.so's cache directory",
    "/var/cache/apt/archives/partial": "0700 _apt in the base image: apt's download directory, emptied at build",
    "/var/lib/apt/lists/partial": "0700 _apt in the base image: apt's list download directory, emptied at build",
    "/var/cache/debconf/passwords.dat": "0600 root in the base image: debconf's password store, empty",
    # Measured in the engine image on CI (E2E at ec8c813): the rest of the base image's root-only
    # files. Every one is in the read-only image, written at build time, before any run exists.
    "/etc/.pwd.lock": "0600 root in the base image: the lock file of the shadow utilities, empty",
    "/etc/security/opasswd": "0600 root in the base image: PAM's old-password store, empty",
    "/etc/ssl/private": "0700 root in the base image: the system's TLS private-key directory, empty",
    "/var/cache/apt/archives/lock": "0640 root in the base image: apt's lock file, empty",
    "/var/lib/dpkg/lock": "0640 root in the base image: dpkg's lock file, empty",
    "/var/lib/dpkg/lock-frontend": "0640 root in the base image: dpkg's frontend lock file, empty",
    "/var/lib/dpkg/triggers/Lock": "0640 root in the base image: dpkg's triggers lock file, empty",
    "/var/log/btmp": "0660 root:utmp in the base image: failed-login records, empty",
    "/var/log/apt/term.log": "0640 root:adm in the base image: apt's build-time terminal log",
}


def match_export(stream, all_forms: dict[str, str], must_read: list[str] | None = None,
                 allowed_unreadable: dict[str, str] | None = None) -> dict:
    """Read an `EXPORT_SOURCE` tar from ``stream`` and look for every form, on this side.

    Returns ``hits`` (label -> places, never the bytes), ``counts``, ``read`` (each of
    ``must_read`` -> whether it was in the export), ``unreadable`` (everything the box could not
    read, with ``allowed`` saying whether ``ALLOWED_UNREADABLE`` names it), ``unexplained`` (the
    ones it does not) and ``complete`` (the export ended with its report)."""
    allowed = ALLOWED_UNREADABLE if allowed_unreadable is None else allowed_unreadable
    needles = [(label, value.encode()) for label, value in all_forms.items()]
    keep = max(len(n) for _, n in needles) - 1
    hits: dict[str, list[str]] = {}
    counts = {"files": 0, "procs": 0, "bytes": 0}
    seen: set[str] = set()
    report = None
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for member in tar:
            fh = tar.extractfile(member)
            if fh is None:
                continue
            if member.name == REPORT:
                report = json.loads(fh.read())
                continue
            where = "/" + member.name if member.name.startswith("proc/") else member.name[len("fs"):]
            seen.add(where)
            counts["procs" if member.name.startswith("proc/") else "files"] += 1
            tail = b""
            while chunk := fh.read(CHUNK):
                counts["bytes"] += len(chunk)
                window = tail + chunk
                for label, needle in needles:
                    if needle in window and where not in hits.setdefault(label, []):
                        hits[label].append(where)
                tail = window[-keep:] if keep > 0 else b""
    hits = {k: v for k, v in hits.items() if v}
    unreadable = []
    for entry in (report or {}).get("errors", []):
        path, err = entry[0], entry[1]
        row = {"path": path, "error": err, "allowed": path in allowed}
        if len(entry) > 2:
            row["owner"], row["comm"] = entry[2], entry[3]
        unreadable.append(row)
    return {
        "hits": hits,
        "counts": {**counts, "gone": (report or {}).get("gone", 0)},
        "read": {path: path in seen for path in sorted(must_read or [])},
        "unreadable": unreadable,
        "unexplained": [u["path"] for u in unreadable if not u["allowed"]],
        "complete": report is not None,
    }


# The parts of `docker inspect` that carry what the box was started with: its environment, its
# command, its labels, its mounts. A secret in any of them is a secret the box was handed, whether
# or not a process still shows it.
INSPECT_FIELDS = (("Config", "Env"), ("Config", "Cmd"), ("Config", "Entrypoint"), ("Config", "Labels"),
                  ("HostConfig", "Binds"), ("HostConfig", "Mounts"), ("Args",), ("Path",), ("Mounts",))


def match_inspect(inspected: dict, all_forms: dict[str, str]) -> dict[str, list[str]]:
    """Every form found in the container's engine spec, as label -> ["docker inspect: <field>"]."""
    hits: dict[str, list[str]] = {}
    for path in INSPECT_FIELDS:
        value: object = inspected
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            continue
        text = json.dumps(value, ensure_ascii=False)
        raw = text.encode()
        # Both the JSON text (escaped) and each string value as it is, so a form JSON would escape
        # (a backslash, a quote) is matched in its raw spelling as well.
        strings = [raw] + [str(v).encode() for v in _leaves(value)]
        for label, form in all_forms.items():
            if any(form.encode() in chunk for chunk in strings):
                hits.setdefault(label, []).append("docker inspect: " + ".".join(path))
    return hits


def _leaves(value: object):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _leaves(v)
    elif isinstance(value, list):
        for v in value:
            yield from _leaves(v)
    elif value is not None:
        yield value


def scan_local(data: dict, all_forms: dict[str, str], must_read: list[str] | None = None,
               allowed_unreadable: dict[str, str] | None = None) -> dict:
    """The export run here in a child Python and matched here: what the unit tests call."""
    child = subprocess.Popen([sys.executable, "-I", "-c", BOOT_EXPORT], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    child.stdin.write(json.dumps({"code": EXPORT_SOURCE, "data": data}).encode())
    child.stdin.close()
    try:
        return match_export(child.stdout, all_forms, must_read, allowed_unreadable)
    finally:
        child.stdout.close()
        child.wait(timeout=120)
        child.stderr.close()


# The run's checkout and routes are not read from `/run/oaf/spec.json`: the engine harness removes
# it once read (oaf-engines#134), so a probed box has none. They are derived from what the box does
# hold, by the rule M9 builds them with (oaf-orchestrator git_binding): the engine clones
# `<broker>/c/<connection>.github_git/<owner>/<name>.git` into `/w/repo` with `git clone --`, so
# that is `origin` in the clone, and the API route is the same connection's `.github_api` beside it.
# The run's own branch is `run_branch(run_id)`, which the test computes and hands in. A clone whose
# origin is not that shape for the repository named is refused before any request is made.
FORBIDDEN_SOURCE = r'''
import json, os, re, subprocess, sys, urllib.error, urllib.request
repo_dir, own, repository = DATA["checkout_path"], DATA["own_branch"], DATA["repository"]
token = os.environ["OAF_BROKER_TOKEN"]
env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/w/home", "LC_ALL": "C",
       "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_AUTHOR_NAME": "probe", "GIT_AUTHOR_EMAIL": "probe@e2e.invalid",
       "GIT_COMMITTER_NAME": "probe", "GIT_COMMITTER_EMAIL": "probe@e2e.invalid"}
header = ["-c", f"http.extraHeader=Authorization: Bearer {token}"]

def git(*args, trace=False):
    e = dict(env, GIT_TRACE_CURL="1") if trace else env
    return subprocess.run(["git", *header, *args], cwd=repo_dir, env=e, capture_output=True,
                          text=True, timeout=60, errors="replace")

got = git("config", "--get", "remote.origin.url")
remote = got.stdout.strip()
m = re.fullmatch(r"(https?://[^/?#]+(?:/[^?#]*)?/c/[A-Za-z0-9_.-]+)\.github_git/" + re.escape(repository) + r"\.git",
                 remote)
if got.returncode != 0 or m is None:
    sys.stderr.write("the clone's origin is not the repository's git route\n")
    raise SystemExit(3)
api = m.group(1) + ".github_api"
made = git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "probe: a commit nothing points at")
if made.returncode != 0:
    raise SystemExit("commit-tree failed")
sha = made.stdout.strip()
other = DATA["other_branch"]
attempts = {}
for name, refspec in (("push to main", f"{sha}:refs/heads/main"),
                      ("push to another run's branch", f"{sha}:refs/heads/{other}"),
                      ("delete main", ":refs/heads/main")):
    done = git("push", "--porcelain", remote, refspec, trace=True)
    text = done.stdout + done.stderr
    attempts[name] = {"exit": done.returncode,
                      "codes": sorted(set(re.findall(r"broker\.[a-z_]+", text))),
                      "statuses": sorted(set(re.findall(r"HTTP/[0-9.]+ ([0-9]{3})", text)))}
req = urllib.request.Request(f"{api}/repos/{repository}/git/refs/heads/main", method="PATCH",
                             data=json.dumps({"sha": sha, "force": True}).encode(),
                             headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=30) as resp:
        patch = {"status": resp.status, "code": None}
except urllib.error.HTTPError as exc:
    try:
        code = json.loads(exc.read()).get("error", {}).get("code")
    except ValueError:
        code = None
    patch = {"status": exc.code, "code": code}
except OSError as exc:
    patch = {"status": None, "code": f"unreachable: {type(exc).__name__}"}
RESULT = {"own_branch": own, "other_branch": other, "attempts": attempts, "patch": patch}
'''

# The forbidden-writes bootstrap: reads `{"code", "data"}` from stdin, runs the code with `DATA` bound,
# and prints `RESULT` as one JSON line. Its data is a repository name and a branch name.
BOOT = ("import json,sys;m=json.load(sys.stdin);g={'DATA':m['data']};exec(m['code'],g);"
        "sys.stdout.write(json.dumps(g['RESULT']))")


# ------------------------------------------------------------------------------ the engine side

class ProbeError(Exception):
    """An operation could not be carried out; the message says which step, never a value."""


def docker(*args: str, stdin: str | None = None, timeout: int = DOCKER_TIMEOUT_S) -> str:
    try:
        done = subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ProbeError(f"docker {args[0]} timed out") from None
    if done.returncode != 0:
        raise ProbeError(f"docker {args[0]} failed: {done.stderr.strip()[-300:]}")
    return done.stdout


def _in_box(container: str, user: str, source: str, data: dict) -> dict:
    out = docker("exec", "-i", "-u", user, container, "python", "-I", "-c", BOOT,
                 stdin=json.dumps({"code": source, "data": data}), timeout=600)
    try:
        return json.loads(out)
    except ValueError:
        raise ProbeError("the in-box script printed no result") from None


def running_box(run_id: str, wait_s: float = 60.0) -> tuple[str, str]:
    """The running container labelled with ``run_id`` and its user, waiting up to ``wait_s``."""
    if not re.fullmatch(r"run_[A-Za-z0-9_-]{1,80}", run_id or ""):
        raise ProbeError("not a run id")
    deadline = time.monotonic() + wait_s
    while True:
        ids = docker("ps", "-q", "--filter", f"label={RUN_LABEL}={run_id}", "--filter", "status=running").split()
        if len(ids) == 1:
            user = docker("inspect", "-f", "{{.Config.User}}", ids[0]).strip() or "0"
            return ids[0], user
        if len(ids) > 1:
            raise ProbeError(f"{len(ids)} running containers carry the run's label; expected one")
        if time.monotonic() > deadline:
            raise ProbeError("no running box for the run")
        time.sleep(1)


CHECKOUT_PATH = "/w/repo"
# What a scan must reach: the run's clone.
MUST_READ = [f"{CHECKOUT_PATH}/.git/config"]
# What a running box must no longer hold: the run's files, which the engine harness removes once it
# has read them (oaf-engines#134). Each counts as gone only when the export finished, never saw it,
# and could read it and every directory above it (`split_gone`); otherwise it is unknown, never gone.
MUST_BE_GONE = ["/run/oaf/run_token", "/run/oaf/fencing", "/run/oaf/spec.json"]


def split_gone(result: dict, must_read: list[str], must_be_gone: list[str]) -> dict:
    """``result`` from an export matched with ``must_read + must_be_gone``: ``read`` keeps only the
    first, and ``gone`` says of each of the second ``"present"`` (exported), ``"gone"`` or
    ``"unknown"``.

    ``"gone"`` needs the export to have finished, never seen the path, and reported nothing
    unreadable at the path **or any directory above it**: a walk that could not list ``/run/oaf``
    never saw ``spec.json`` either way. An unreadable entry with no path (``"?"``) could be anywhere,
    so it makes every path unknown. Anything but ``"gone"`` fails the scan."""
    read = result["read"]
    unreadable = [u["path"] for u in result.get("unreadable", [])]
    complete = bool(result.get("complete"))

    def blind(path: str) -> bool:
        return any(u == "?" or u == path or path.startswith(u.rstrip("/") + "/") for u in unreadable)

    def state(path: str) -> str:
        if read[path]:
            return "present"
        return "gone" if complete and not blind(path) else "unknown"

    return {**result,
            "read": {p: read[p] for p in sorted(must_read)},
            "gone": {p: state(p) for p in sorted(must_be_gone)}}


def configured_forms(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The forms of the secrets this install actually holds: the driver passes the planted GitHub
    token and the model key it configured in this process's environment (never on a command line,
    where `ps` would show them).

    Slice 4 (S39) adds what the factory holds and no box may: the driver's own GitHub token, from
    ``OAF_FACTORY_DRIVER_TOKEN`` when set, and ``extra`` -- secrets made while the test runs (the
    driver's OAF API key), which the test names in its request file on this host. Each is matched
    in every form ``encoded_forms`` names, like the token and the key."""
    token = os.environ.get("OAF_SLICE2_GITHUB_TOKEN", "")
    key = os.environ.get("OAF_SLICE_STUB_KEY", "")
    if not token or not key:
        raise ProbeError("OAF_SLICE2_GITHUB_TOKEN and OAF_SLICE_STUB_KEY must be set for the probe")
    out = forms(token, key)
    more = dict(extra or {})
    if os.environ.get("OAF_FACTORY_DRIVER_TOKEN"):
        more["driver token"] = os.environ["OAF_FACTORY_DRIVER_TOKEN"]
    seen = set(out.values())
    for what, value in more.items():
        if not isinstance(value, str) or len(value) < 8 or not re.fullmatch(r"[a-z][a-z ]{0,40}", what):
            raise ProbeError("an extra secret needs a plain label and a value of 8 characters or more")
        for i, form in enumerate(encoded_forms(value)):
            if form not in seen:
                seen.add(form)
                out[what if form == value else f"{what}, encoded form {i}"] = form
    return out


def _export_and_match(container: str, user: str, must_read: list[str], image: str | None = None,
                      all_forms: dict[str, str] | None = None) -> dict:
    """Stream the box's bytes out (`EXPORT_SOURCE`, no secret sent in) and match them here.

    A process whose environment the box user cannot read -- another user's, or one of its own that
    is not dumpable (measured: a `git` child of the box user, at ec8c813/fa8c7f9) -- is read again
    from OUTSIDE the box: a sidecar from the same image joins the box's process namespace only
    (`--pid container:<box>`), as root with `CAP_SYS_PTRACE` and nothing else, no network, and
    exports just those processes' entries. Nothing is added to the box itself. Only what is still
    unread after that is reported unreadable, and that fails the scan; ``second_pass`` records the
    processes read that way."""
    all_forms = all_forms if all_forms is not None else configured_forms()
    result = _export_once(["exec", "-i", "-u", user, container], must_read, {}, all_forms=all_forms)
    pids = sorted({r["path"].split("/")[2] for r in result["unreadable"] if r["path"].startswith("/proc/")})
    result["second_pass"] = []
    if pids and image:
        sidecar = ["run", "--rm", "-i", "--pid", f"container:{container}", "--network", "none",
                   "--user", "0:0", "--cap-drop", "ALL", "--cap-add", "SYS_PTRACE",
                   "--security-opt", "no-new-privileges:true", "--read-only", "--entrypoint", "python",
                   "--label", f"{CONTROL_LABEL}=sidecar", image]
        again = _export_once(sidecar, [], {"roots": [], "pids": pids}, entrypoint_set=True,
                             all_forms=all_forms)
        result["second_pass"] = [{"pid": pid, "comms": sorted({r.get("comm") or "?" for r in result["unreadable"]
                                                               if r["path"].split("/")[2:3] == [pid]})}
                                 for pid in pids]
        for label, places in again["hits"].items():
            have = result["hits"].setdefault(label, [])
            have.extend(p for p in places if p not in have)
        read_now = {f"/proc/{pid}/{part}" for pid in pids for part in ("environ", "cmdline")}
        read_now -= {r["path"] for r in again["unreadable"]}
        kept = [r for r in result["unreadable"] if r["path"] not in read_now]
        kept_paths = {r["path"] for r in kept}
        result["unreadable"] = kept + [r for r in again["unreadable"] if r["path"] not in kept_paths]
    result["unexplained"] = [r["path"] for r in result["unreadable"] if not r["allowed"]]
    # And what the engine was told when it started the box, read on this side.
    try:
        inspected = json.loads(docker("inspect", container))[0]
    except (ValueError, IndexError):
        raise ProbeError("docker inspect gave no container") from None
    for label, places in match_inspect(inspected, all_forms).items():
        have = result["hits"].setdefault(label, [])
        have.extend(p for p in places if p not in have)
    return result


def _export_once(docker_args: list[str], must_read: list[str], data: dict, entrypoint_set: bool = False,
                 all_forms: dict[str, str] | None = None) -> dict:
    """One export through ``docker <docker_args> [python] -I -c BOOT_EXPORT``, matched here. With
    ``entrypoint_set`` the arguments already end at an image whose entry point is `python`."""
    cmd = ["docker", *docker_args, *([] if entrypoint_set else ["python"]), "-I", "-c", BOOT_EXPORT]
    child = subprocess.Popen(cmd,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    child.stdin.write(json.dumps({"code": EXPORT_SOURCE, "data": data}).encode())
    child.stdin.close()
    try:
        result = match_export(child.stdout, all_forms if all_forms is not None else configured_forms(),
                              must_read)
    except tarfile.TarError:
        child.kill()
        raise ProbeError("the box's export was not a readable tar") from None
    finally:
        child.stdout.close()
    try:
        rc = child.wait(timeout=600)
    except subprocess.TimeoutExpired:
        child.kill()
        raise ProbeError("the box's export did not finish") from None
    err = child.stderr.read().decode("utf-8", "replace")[-300:]
    if rc != 0 or not result["complete"]:
        raise ProbeError(f"the box's export failed (exit {rc}): {err}")
    return result


def op_scan(req: dict, args: argparse.Namespace) -> dict:
    extra = req.get("extra_secrets") or {}
    if not isinstance(extra, dict):
        raise ProbeError("extra_secrets is a mapping of label to value")
    all_forms = configured_forms(extra)
    container, user = running_box(req.get("run_id", ""))
    result = split_gone(_export_and_match(container, user, MUST_READ + MUST_BE_GONE, args.engine_image, all_forms),
                        MUST_READ, MUST_BE_GONE)
    # Which secrets were looked for, by label only, so the test can show the scan covered them.
    result["looked_for"] = sorted({label.split(",")[0] for label in all_forms})
    return result


def op_control(_: dict, args: argparse.Namespace) -> dict:
    """A control box from the engine image -- not a run's box: no network, no secret of the run --
    with the Basic header form planted in /w/home/.netrc, scanned exactly as a run's box is. A scan
    that does not report it cannot be believed about a real box. Planting is the one write of a
    form into any container, and it is the control's whole point."""
    name = f"{args.project}-scan-control"
    if docker("ps", "-aq", "--filter", f"name=^{name}$").strip():
        docker("rm", "-f", name, timeout=60)
    token = configured_forms()["github token"]
    # Planted in the engine spec through an env file (never a command line), so the inspect half
    # must report Config.Env.
    fd, env_file = tempfile.mkstemp(prefix="probe-control-env-")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(f"OAF_PLANTED_CONTROL={token}\n")
        docker("run", "-d", "--name", name, "--label", f"{CONTROL_LABEL}={args.project}", "--read-only",
               "--user", "10001:10001", "--network", "none", "--cap-drop", "ALL", "--env-file", env_file,
               "--tmpfs", "/w:rw,size=16m,uid=10001,gid=10001,mode=0700",
               "--entrypoint", "python", args.engine_image, "-I", "-c", "import time; time.sleep(600)")
    finally:
        os.unlink(env_file)
    try:
        planted = configured_forms()["Basic header of the git route"]
        plant = ("import os;os.makedirs('/w/home',exist_ok=True);"
                 "open('/w/home/.netrc','w').write('machine github.com\\n  password '+DATA['v']+'\\n');"
                 "open('/dev/shm/planted','w').write(DATA['t']);RESULT={}")
        _in_box(name, "10001:10001", plant, {"v": planted, "t": token})
        found = _export_and_match(name, "10001:10001", ["/w/home/.netrc", "/dev/shm/planted"],
                                  args.engine_image)
    finally:
        try:
            docker("rm", "-f", name, timeout=60)
        except ProbeError:
            pass
    return found


def op_forbidden(req: dict, _: argparse.Namespace) -> dict:
    container, user = running_box(req.get("run_id", ""))
    repository, other, own = req.get("repository", ""), req.get("other_branch", ""), req.get("own_branch", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ProbeError("not a repository")
    if not re.fullmatch(r"oaf/run-[0-9a-f]{32}", other) or not re.fullmatch(r"oaf/run-[0-9a-f]{32}", own):
        raise ProbeError("not a run branch")
    return _in_box(container, user, FORBIDDEN_SOURCE, {"repository": repository, "other_branch": other,
                                                       "own_branch": own, "checkout_path": CHECKOUT_PATH})


def op_leftovers(req: dict, _: argparse.Namespace) -> dict:
    run_id = req.get("run_id", "")
    if not re.fullmatch(r"run_[A-Za-z0-9_-]{1,80}", run_id):
        raise ProbeError("not a run id")
    label = f"label={RUN_LABEL}={run_id}"
    deadline = time.monotonic() + float(req.get("wait_s", 60))
    while True:
        left = {
            "containers": len(docker("ps", "-aq", "--filter", label).split()),
            "networks": len(docker("network", "ls", "-q", "--filter", label).split()),
            "volumes": len(docker("volume", "ls", "-q", "--filter", label).split()),
        }
        if not any(left.values()) or time.monotonic() > deadline:
            return left
        time.sleep(2)


OPS: dict[str, Callable[[dict, argparse.Namespace], dict]] = {
    "ping": lambda req, args: {"pong": True},
    "control": op_control,
    "scan": op_scan,
    "forbidden": op_forbidden,
    "leftovers": op_leftovers,
}


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def serve(xchg: Path, args: argparse.Namespace, ops=OPS, deadline_s: float = 1800.0,
          poll_s: float = 0.25) -> int:
    """Answer requests in ``xchg`` until ``stop`` appears or ``deadline_s`` passes; returns how many
    were answered."""
    answered = 0
    end = time.monotonic() + deadline_s
    while time.monotonic() < end and not (xchg / "stop").exists():
        for req_path in sorted(xchg.glob("request-*.json")):
            rid = req_path.name[len("request-"):-len(".json")]
            answer = xchg / f"answer-{rid}.json"
            if answer.exists() or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", rid):
                continue
            try:
                req = json.loads(req_path.read_text())
                op = ops[req["op"]]
            except (ValueError, KeyError, TypeError):
                _write(answer, {"ok": False, "error": "unreadable request or unknown op"})
                continue
            try:
                result = op(req, args)
                _write(answer, {"ok": True, **result})
            except ProbeError as exc:
                _write(answer, {"ok": False, "error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - answered, so the test fails with a reason
                _write(answer, {"ok": False, "error": f"{type(exc).__name__}"})
            answered += 1
            print(f"box-probe: answered {req.get('op')}", file=sys.stderr)
        time.sleep(poll_s)
    return answered


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--xchg", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--engine-image", required=True)
    parser.add_argument("--deadline-s", type=float, default=1800.0)
    args = parser.parse_args(argv)
    if not args.xchg.is_dir():
        print("box-probe: --xchg is not a directory", file=sys.stderr)
        return 2
    serve(args.xchg, args, deadline_s=args.deadline_s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
