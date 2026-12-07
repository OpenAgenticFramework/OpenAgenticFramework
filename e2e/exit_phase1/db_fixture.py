# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The exit run's one database fixture, on the host (glue#36, exit line 5).

Line 5 is shown by a buyer's owner undoing its publisher's deletion and the publisher's admins
receiving the `buyer_restored` mail (ruling R39). The pinned api offers no operation that gives a
buyer an owner: `createBuyerTenant` mints an `admin` key, and an admin may neither invite an owner
nor promote anyone to one (`auth.role_too_high`). So the line makes the buyer's member through the
API -- the buyer's key invites them as `admin`, they sign up with that invitation and confirm the
mailed link -- and this fixture changes that one membership's role to `owner`, with the database
superuser, on the throwaway stack only. Everything after it is the install's own: the owner signs
in, the publisher deletes the buyer, the owner restores it, the event worker queues the mail and the
API sends it to the catcher.

The test runs inside the Playwright image, which has no container engine, so `scripts/first_run.sh`
(suite `exit_phase1`) runs this beside it and the two talk through a private directory, the same
protocol as `e2e/repo_slice/box_probe.py`:

    the test writes   request-<id>.json   {"op": ..., ...}     (written whole, then renamed)
    this writes       answer-<id>.json    {"ok": true, ...} or {"ok": false, "error": ...}

and this stops when `stop` appears there or its deadline passes.

Operations:

* `ping` -- answers, so the test knows the fixture is there before it relies on it.
* `promote_owner {tenant_id, email}` -- the one membership of the user with that email in that
  tenant, and only while its role is `admin`, becomes `owner`. Exactly one row must change, or it
  answers an error naming how many did.

Standard library and the `docker` CLI only. Values reach psql as variables (`:'name'`), never
spliced into the statement, and are checked against their formats first.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

TENANT_ID = re.compile(r"ten_([0-9a-f]{32})")
EMAIL = re.compile(r"[a-z0-9.+-]+@[a-z0-9.-]+\.test")
DOCKER_TIMEOUT_S = 60

PROMOTE = (
    "UPDATE oaf.memberships SET role = 'owner' "
    "WHERE tenant_id = :'tenant'::uuid AND role = 'admin' "
    "AND user_id = (SELECT id FROM m01_identity.users WHERE lower(email) = lower(:'email')) "
    "RETURNING id;"
)


def _postgres(project: str) -> str:
    out = subprocess.run(
        ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
         "--filter", "label=com.docker.compose.service=postgres"],
        capture_output=True, text=True, timeout=DOCKER_TIMEOUT_S, check=False,
    )
    ids = out.stdout.split()
    if out.returncode != 0 or len(ids) != 1:
        raise RuntimeError(f"expected one running postgres container in {project}, found {len(ids)}")
    return ids[0]


def op_promote_owner(req: dict, project: str) -> dict:
    m = TENANT_ID.fullmatch(str(req.get("tenant_id", "")))
    email = str(req.get("email", ""))
    if not m or not EMAIL.fullmatch(email):
        return {"ok": False, "error": "promote_owner takes a ten_<hex> tenant_id and an @*.test email"}
    done = subprocess.run(
        ["docker", "exec", "-i", _postgres(project), "psql", "-U", "postgres", "-d", "oaf", "-X", "-q",
         "-t", "-A", "-v", "ON_ERROR_STOP=1", "-v", f"tenant={m.group(1)}", "-v", f"email={email}"],
        input=PROMOTE, capture_output=True, text=True, timeout=DOCKER_TIMEOUT_S, check=False,
    )
    if done.returncode != 0:
        return {"ok": False, "error": f"psql exited {done.returncode}: {done.stderr.strip()[-300:]}"}
    rows = [r for r in done.stdout.split() if r]
    if len(rows) != 1:
        return {"ok": False, "error": f"{len(rows)} admin membership(s) of that user in that tenant changed, not 1"}
    return {"ok": True, "membership_uuid": rows[0]}


OPS = {
    "ping": lambda req, project: {"ok": True},
    "promote_owner": op_promote_owner,
}


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.rename(path)


def serve(xchg: Path, project: str, deadline_s: float) -> int:
    """Answer requests in `xchg` until `stop` appears or `deadline_s` passes; returns how many."""
    end = time.monotonic() + deadline_s
    answered = 0
    while time.monotonic() < end and not (xchg / "stop").exists():
        for req_path in sorted(xchg.glob("request-*.json")):
            rid = req_path.stem[len("request-"):]
            answer = xchg / f"answer-{rid}.json"
            try:
                req = json.loads(req_path.read_text())
                fn = OPS.get(str(req.get("op")))
                result = fn(req, project) if fn else {"ok": False, "error": f"unknown op {req.get('op')!r}"}
            except Exception as exc:  # the test is told, never left waiting
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            req_path.unlink(missing_ok=True)
            _write(answer, result)
            answered += 1
        time.sleep(0.5)
    return answered


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="db_fixture.py")
    parser.add_argument("--xchg", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--deadline-s", type=float, default=1800.0)
    args = parser.parse_args(argv)
    if not args.xchg.is_dir():
        print("db-fixture: --xchg is not a directory", file=sys.stderr)
        return 2
    serve(args.xchg, args.project, args.deadline_s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
