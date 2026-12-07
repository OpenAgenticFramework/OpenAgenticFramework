#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The separate-hosts gate's helper on the Docker host (tests/topology/run.sh starts it).

The browser test (e2e/topology/) runs in the Playwright container and has no container engine, so
what needs one is done here and answered through an exchange directory: the test writes
`req-<n>.json`, this writes `resp-<n>.json`, each by an atomic rename. It stops when `stop`
appears or its deadline passes.

Requests:

* `{"op": "targets"}`: the addresses a box must not reach, read from the running install: every
  address of the database and of each database import (`database`), and of every internal listener
  -- the services other hosts dial, their imports, `auth`, the broker's control port and each
  gateway's import ports (`internal_listeners`).
* `{"op": "hold", "run_id": R, "port": P}`: wait for run R's box, start a listener in it on port P
  (as the box's own user), check it answers from inside the box, and return the box's address on
  its run network -- the sibling another box must not reach.
* `{"op": "arm", "run_id": R, "kind": K}`: wait for run R's box. When K is in OAF_TOPOLOGY_PLANT
  (the planted faults), take away the isolation that check is for: connect the box to the
  database's network (`database`), to an internal listener's network on another host
  (`internal_listener`), or to the held box's run network (`other_box`).

No secret passes through here: only addresses, run ids and container ids.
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

LISTENER = (
    "import socket\n"
    "s = socket.socket()\n"
    "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
    "s.bind(('0.0.0.0', {port}))\n"
    "s.listen(16)\n"
    "while True:\n"
    "    s.accept()[0].close()\n"
)
CONNECT = (
    "import socket, sys\n"
    "socket.create_connection(('127.0.0.1', {port}), timeout=2).close()\n"
)
BOX_WAIT_S = 90


def docker(*args: str, timeout: float = 30) -> str:
    out = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError(f"docker {args[0]} {args[1] if len(args) > 1 else ''}: {out.stderr.strip()[:300]}")
    return out.stdout


def inspect(ids: list[str]) -> list[dict]:
    return json.loads(docker("inspect", *ids)) if ids else []


def project_containers(project: str) -> list[dict]:
    ids = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={project}").split()
    return inspect(ids)


def addresses(container: dict) -> dict[str, str]:
    nets = container.get("NetworkSettings", {}).get("Networks") or {}
    return {n: v.get("IPAddress") for n, v in nets.items() if v.get("IPAddress")}


def service(container: dict) -> str:
    return (container.get("Config", {}).get("Labels") or {}).get("com.docker.compose.service", "")


def _hex(run_id: str) -> str:
    return re.sub(r"[^0-9a-f]", "", run_id.lower().removeprefix("run_"))


def find_box(run_id: str, deadline: float) -> dict:
    want = _hex(run_id)
    while time.monotonic() < deadline:
        ids = docker("ps", "-q", "--filter", "label=org.openagenticframework.run").split()
        for c in inspect(ids):
            label = (c.get("Config", {}).get("Labels") or {}).get("org.openagenticframework.run", "")
            if _hex(label) == want and c.get("State", {}).get("Running"):
                return c
        time.sleep(0.5)
    raise RuntimeError(f"no running box for run {run_id} within {BOX_WAIT_S}s")


class Helper:
    def __init__(self, project: str, topology: dict, plant: set[str]):
        self.project = project
        self.topology = topology
        self.plant = plant
        self.held_network: str | None = None

    def targets(self) -> dict:
        mesh_ports = self.topology["mesh_ports"]
        crossing = {}
        for key in mesh_ports:
            t, _, p = key.rpartition(":")
            crossing.setdefault(t, set()).add(int(p))
        database: set[str] = set()
        internal: set[str] = set()
        for c in project_containers(self.project):
            svc = service(c)
            labels = c.get("Config", {}).get("Labels") or {}
            target = labels.get("org.openagenticframework.topology.target", "")
            ips = list(addresses(c).values())
            if svc == "postgres" or target == "postgres":
                database.update(f"{ip}:5432" for ip in ips)
            elif svc in crossing or target in crossing:
                for p in crossing.get(svc) or crossing.get(target) or ():
                    internal.update(f"{ip}:{p}" for ip in ips)
            if svc == "auth":
                internal.update(f"{ip}:8001" for ip in ips)
            if svc == "broker":
                internal.update(f"{ip}:8090" for ip in ips)
            if labels.get("org.openagenticframework.topology.role") == "gateway":
                host = labels["org.openagenticframework.topology.host"]
                gw = self.topology["hosts"][host]["gateway"]
                for key, mp in mesh_ports.items():
                    database.add(f"{gw}:{mp}") if key.startswith("postgres:") else internal.add(f"{gw}:{mp}")
        if not database or not internal:
            raise RuntimeError("found no database or internal listener addresses in the install")
        return {"database": sorted(database), "internal_listeners": sorted(internal)}

    def hold(self, run_id: str, port: int) -> dict:
        box = find_box(run_id, time.monotonic() + BOX_WAIT_S)
        docker("exec", "-d", box["Id"], "python", "-c", LISTENER.format(port=port))
        deadline = time.monotonic() + 15
        while True:
            ok = subprocess.run(["docker", "exec", box["Id"], "python", "-c", CONNECT.format(port=port)],
                                capture_output=True, timeout=20).returncode == 0
            if ok:
                break
            if time.monotonic() > deadline:
                raise RuntimeError("the held box's listener does not answer from inside the box")
            time.sleep(0.5)
        nets = addresses(box)
        if len(nets) != 1:
            # The broker is attached to the run network, not the box to two networks.
            raise RuntimeError(f"the held box is on {len(nets)} networks, not its run network alone")
        (self.held_network, ip), = nets.items()
        return {"address": f"{ip}:{port}", "box": box["Id"][:12]}

    def arm(self, run_id: str, kind: str) -> dict:
        box = find_box(run_id, time.monotonic() + BOX_WAIT_S)
        if kind not in self.plant:
            return {"planted": False, "box": box["Id"][:12]}
        if kind == "other_box":
            if not self.held_network:
                raise RuntimeError("no held box to plant the sibling fault on")
            network = self.held_network
        else:
            svc = "postgres" if kind == "database" else "orchestrator"
            owner = [c for c in project_containers(self.project) if service(c) == svc]
            if not owner:
                raise RuntimeError(f"no {svc} container to plant {kind} on")
            network = next(iter(addresses(owner[0])))
        docker("network", "connect", network, box["Id"])
        print(f"topology probe: PLANTED {kind}: box of run {run_id} connected to {network}", flush=True)
        return {"planted": True, "network": network, "box": box["Id"][:12]}


def serve(xchg: Path, helper: Helper, deadline: float) -> int:
    done: set[str] = set()
    while time.monotonic() < deadline:
        if (xchg / "stop").exists():
            return 0
        for req in sorted(xchg.glob("req-*.json")):
            if req.name in done:
                continue
            done.add(req.name)
            n = req.name[len("req-"):-len(".json")]
            try:
                body = json.loads(req.read_text())
                op = body.get("op")
                if op == "targets":
                    answer = helper.targets()
                elif op == "hold":
                    answer = helper.hold(str(body["run_id"]), int(body["port"]))
                elif op == "arm":
                    answer = helper.arm(str(body["run_id"]), str(body["kind"]))
                else:
                    raise RuntimeError(f"unknown op {op!r}")
                answer = {"ok": True, **answer}
            except Exception as exc:  # the test reads the reason; nothing here is secret
                answer = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            tmp = xchg / f".resp-{n}.tmp"
            tmp.write_text(json.dumps(answer))
            os.chmod(tmp, 0o644)
            tmp.rename(xchg / f"resp-{n}.json")
        time.sleep(0.2)
    print("topology probe: deadline passed", flush=True)
    return 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xchg", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--topology", required=True)
    ap.add_argument("--deadline-s", type=float, default=1800)
    args = ap.parse_args(argv)
    topology = json.loads(Path(args.topology).read_text())["x-topology"]
    plant = {p.strip() for p in os.environ.get("OAF_TOPOLOGY_PLANT", "").split(",") if p.strip()}
    return serve(Path(args.xchg), Helper(args.project, topology, plant), time.monotonic() + args.deadline_s)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
