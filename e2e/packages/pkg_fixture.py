# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The packages suite's host fixture (oaf-kernel#185), beside the browser test.

The test runs inside the Playwright image, which has no container engine, so `scripts/first_run.sh`
(suite `packages`) runs this on the host and the two talk through a private directory, the protocol
of `e2e/exit_phase1/db_fixture.py`:

    the test writes   request-<id>.json   {"op": ..., ...}     (written whole, then renamed)
    this writes       answer-<id>.json    {"ok": true, ...} or {"ok": false, "error": ...}

and this stops when `stop` appears there or its deadline passes.

Operations, each on this stack's own containers (found by its compose project label) and nothing
else:

* `ping` -- answers, so the test knows the fixture is there.
* `build {publisher, packages}` -- signs the suite's packages with `sign_kit.py` in a throwaway,
  networkless container of the release's api image, into `<xchg>/build/`, and answers what the kit
  printed (the root's fingerprint and each package's identity digest). The keys never leave it.
* `pause_worker` / `resume_worker` -- stop or start this stack's `orchestrator-worker`, so a run the
  test starts stays queued for `refusal` to claim.
* `refusal {run_id, pinned, unpinned, absent}` -- runs `refusal_probe.py` inside this stack's
  `runner` container and answers its outcomes.
* `box_start_log` -- the lines of this stack's `api-internal` log that record the runner's calls to
  `package_mounts` and `get_installation_object_for_run`, as status counts only.

Standard library and the `docker` CLI only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCKER_TIMEOUT_S = 120
PIN_FIELDS = ("package", "version", "identity_digest")
RUN_ID = re.compile(r"run_[0-9a-f]{32}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def _docker(args: list[str], *, stdin: str | None = None, timeout: float = DOCKER_TIMEOUT_S):
    return subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True,
                          timeout=timeout, check=False)


def _containers(project: str, service: str, *, running: bool = True) -> list[str]:
    """Every container of that service, in whatever order docker lists them; at least one.

    A service is not one container any more -- `orchestrator-worker` runs `replicas: 2` since
    glue#460 -- so the count is the caller's business. No order is promised: `docker ps` lists
    newest first, and nothing here should depend on which one comes back first.

    **Zero is a refusal**, because zero means the service is not there at all -- a broken install
    or a wrong project name, which is worth saying plainly rather than letting the caller discover
    it as `docker stop` complaining that it wants an argument.
    """
    args = ["ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
            "--filter", f"label=com.docker.compose.service={service}"]
    if not running:
        args.insert(1, "-a")
    out = _docker(args)
    ids = out.stdout.split()
    if out.returncode != 0 or not ids:
        raise RuntimeError(f"no {service} container in {project} "
                           f"(docker exited {out.returncode}, {len(ids)} ids)")
    return ids


def _container(project: str, service: str, *, running: bool = True) -> str:
    """The one container of a service that has exactly one.

    Kept strict on purpose: `runner` and `api-internal` are single, and a second one of either
    would be a surprise this fixture should fail on rather than pick from.
    """
    ids = _containers(project, service, running=running)
    if len(ids) != 1:
        raise RuntimeError(f"expected one {service} container in {project}, found {len(ids)}")
    return ids[0]


def op_build(req: dict, project: str, ctx: dict) -> dict:
    out = ctx["xchg"] / "build"
    out.mkdir(exist_ok=True)
    spec = {"publisher": str(req["publisher"]), "packages": list(req["packages"])}
    # As this host user, so what it writes is this fixture's to read and to remove.
    done = _docker(["run", "--rm", "-i", "--network", "none", "--entrypoint", "python",
                    "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
                    "-v", f"{HERE / 'sign_kit.py'}:/kit/sign_kit.py:ro", "-v", f"{out}:/out",
                    ctx["api_image"], "-I", "/kit/sign_kit.py", "/out"],
                   stdin=json.dumps(spec))
    if done.returncode != 0:
        return {"ok": False, "error": f"sign_kit exited {done.returncode}: {done.stderr.strip()[-400:]}"}
    return {"ok": True, **json.loads(done.stdout)}


def _worker(project: str, verb: str) -> dict:
    """Apply `verb` to EVERY run worker, and say how many.

    `pause_worker` exists so a queued run is not claimed while the test looks at it. With two
    workers, stopping one leaves the other claiming it -- so this acts on all of them, and the
    count goes back in the answer, because "paused" is a different claim for one worker than for
    two and the suite's log should say which it got.
    """
    ids = _containers(project, "orchestrator-worker", running=False)
    done = _docker([verb, *ids])
    if done.returncode != 0:
        return {"ok": False,
                "error": f"docker {verb} on {len(ids)} worker(s) exited {done.returncode}: "
                         f"{done.stderr.strip()[-200:]}"}
    return {"ok": True, "workers": len(ids)}


def op_refusal(req: dict, project: str, ctx: dict) -> dict:
    if not RUN_ID.fullmatch(str(req.get("run_id", ""))):
        return {"ok": False, "error": "refusal takes a run_<hex> run_id"}
    ask = {"run_id": req["run_id"]}
    for label in ("pinned", "unpinned", "absent"):
        pin = {k: str(req[label][k]) for k in PIN_FIELDS}
        if not DIGEST.fullmatch(pin["identity_digest"]):
            return {"ok": False, "error": f"{label}: identity_digest is not sha256:<hex>"}
        ask[label] = pin
    runner = _container(project, "runner")
    copied = _docker(["cp", str(HERE / "refusal_probe.py"), f"{runner}:/tmp/refusal_probe.py"])
    if copied.returncode != 0:
        return {"ok": False, "error": f"docker cp exited {copied.returncode}"}
    done = _docker(["exec", "-i", runner, "python", "-I", "/tmp/refusal_probe.py"], stdin=json.dumps(ask))
    if done.returncode != 0:
        return {"ok": False, "error": f"the probe exited {done.returncode}: {done.stderr.strip()[-600:]}"}
    return {"ok": True, **json.loads(done.stdout.strip().splitlines()[-1])}


def op_box_start_log(req: dict, project: str, ctx: dict) -> dict:
    done = _docker(["logs", _container(project, "api-internal")])
    counts: dict[str, int] = {}
    for line in (done.stdout + done.stderr).splitlines():
        for op in ("package_mounts", "get_installation_object_for_run"):
            if f"/{op} " in line or f"/{op}\"" in line or line.rstrip().endswith(f"/{op}"):
                status = re.search(r'" (\d{3})\b', line)
                key = f"{op} {status.group(1) if status else '?'}"
                counts[key] = counts.get(key, 0) + 1
    return {"ok": True, "counts": counts}


OPS = {
    "ping": lambda req, project, ctx: {"ok": True},
    "build": op_build,
    "pause_worker": lambda req, project, ctx: _worker(project, "stop"),
    "resume_worker": lambda req, project, ctx: _worker(project, "start"),
    "refusal": op_refusal,
    "box_start_log": op_box_start_log,
}


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.rename(path)


def serve(xchg: Path, project: str, api_image: str, deadline_s: float) -> int:
    """Answer requests in `xchg` until `stop` appears or `deadline_s` passes; returns how many."""
    ctx = {"xchg": xchg, "api_image": api_image}
    end = time.monotonic() + deadline_s
    answered = 0
    while time.monotonic() < end and not (xchg / "stop").exists():
        for req_path in sorted(xchg.glob("request-*.json")):
            rid = req_path.stem[len("request-"):]
            answer = xchg / f"answer-{rid}.json"
            try:
                req = json.loads(req_path.read_text())
                fn = OPS.get(str(req.get("op")))
                result = fn(req, project, ctx) if fn else {"ok": False, "error": f"unknown op {req.get('op')!r}"}
            except Exception as exc:  # the test is told, never left waiting
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            req_path.unlink(missing_ok=True)
            _write(answer, result)
            answered += 1
        time.sleep(0.5)
    return answered


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pkg_fixture.py")
    parser.add_argument("--xchg", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--api-image", required=True)
    parser.add_argument("--deadline-s", type=float, default=1800.0)
    args = parser.parse_args(argv)
    if not args.xchg.is_dir():
        print("pkg-fixture: --xchg is not a directory", file=sys.stderr)
        return 2
    os.umask(0o022)
    serve(args.xchg, args.project, args.api_image, args.deadline_s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
