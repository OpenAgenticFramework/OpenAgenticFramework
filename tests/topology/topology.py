#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The separate-hosts topology (ruling T2, phase 2 Task 12): compose.yaml placed on four hosts.

Two commands, standard library only:

    topology.py render --hosts tests/topology/hosts.yaml --compose-json <config.json> \\
        --internal-subnet 172.28.N.0/24 --edge-subnet 172.28.M.0/24 --keys-dir <dir> \\
        --mesh-image <image> [--plain] [--host <name>]  > topology.json
    topology.py check --hosts tests/topology/hosts.yaml --topology topology.json

`render` reads the install exactly as Docker resolves it -- `docker compose -f compose.yaml config
--no-interpolate --format json`, so every `${...}` setting is kept for compose to fill at `up` --
and writes one compose document in which each host of hosts.yaml is a host of its own:

* **Its own networks and its own disk.** Each host gets its own internal network (and its own edge
  network when one of its services reaches outward), and no network is shared between two hosts
  except the underlay the hosts' gateways talk over. A host other than the install host gets its
  own copy of each volume its services read, named `<host>-<volume>`, holding only the files those
  services mount; `distribute`, the operator's step, copies them from the install host once its
  one-shots have finished (first-boot writes every host's service token there). A volume that the
  services of one such host mount and no other host does (the broker's spend journal) is that
  host's own disk, `<host>-<volume>`, mounted whole and never copied.
* **Addresses from the deployment** (ADR 0020 point 8). A setting that names a service on another
  host -- `http://orchestrator:9000`, `OAF_DATABASE_HOST: postgres`, `${OAF_RUNNER_ADDRESS}:9000`
  -- is that service's address on the dialler's own network: an import, `<service>-on-<host>`,
  which carries the service's name (or the fixed address the setting names) and forwards to the
  host's gateway.
* **An encrypting network between hosts** (ADR 0020 point 5, Gaps G23). Each host's gateway,
  `mesh-<host>`, is a WireGuard peer of every other; an import's traffic goes from the dialler's
  gateway over the tunnel to the owning host's gateway, which hands it to the service. With
  `--plain` (the negative control) the same gateways forward over the underlay with no tunnel, so
  the traffic between hosts is cleartext and the gate's encryption check must fail.

`check` reads a rendered document back and reports every way it would not be separate hosts: a
network or a volume two hosts share, a service on another host's network, and a dialled name that
does not resolve on the dialler's own networks. The gate runs it before `up`.

`--host <name>` emits one host's slice (its services, gateway and imports), the file an operator
would run on that host.
"""

from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import re
import sys
from pathlib import Path

WG_PORT = 51820
MESH_PORT_BASE = 20000
UID_FILES = "10001"


# --------------------------------------------------------------------------- hosts.yaml


def parse_hosts(text: str) -> dict:
    """The small YAML subset hosts.yaml is written in: nested maps by two-space indent, scalars and
    `[a, b]` flow lists. Anything else is refused rather than guessed."""
    root: dict = {}
    stack: list[tuple[int, dict]] = [(-1, root)]
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        key, sep, value = line.strip().partition(":")
        if not sep or not key or " " in key:
            raise ValueError(f"hosts.yaml line {n}: not `key: value`")
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            raise ValueError(f"hosts.yaml line {n}: bad indent")
        parent = stack[-1][1]
        value = value.strip()
        if not value:
            child: dict = {}
            parent[key] = child
            stack.append((indent, child))
        elif value.startswith("["):
            if not value.endswith("]"):
                raise ValueError(f"hosts.yaml line {n}: a flow list ends on its own line")
            parent[key] = [v.strip() for v in value[1:-1].split(",") if v.strip()]
        else:
            parent[key] = value
    return root


def load_hosts(path: str) -> dict:
    spec = parse_hosts(Path(path).read_text())
    hosts = spec.get("hosts")
    if not isinstance(hosts, dict) or not hosts:
        raise ValueError("hosts.yaml names no hosts")
    if spec.get("install") not in hosts:
        raise ValueError("hosts.yaml: `install` must name one of its hosts")
    if len(hosts) > 4:
        raise ValueError("hosts.yaml: at most four hosts (the address plan carves one /24)")
    seen: dict[str, str] = {}
    for host, body in hosts.items():
        if not re.fullmatch(r"[a-z][a-z0-9]*", host):
            raise ValueError(f"hosts.yaml: host name {host!r} is not lower-case letters and digits")
        for svc in body.get("services", []):
            if svc in seen:
                raise ValueError(f"hosts.yaml: {svc} is on both {seen[svc]} and {host}")
            seen[svc] = host
    spec["host_of"] = seen
    spec.setdefault("addresses", {})
    spec.setdefault("not_dialled", [])
    return spec


# --------------------------------------------------------------------------- references

_ADDRESS_VAR = re.compile(r"\$\{(?P<var>[A-Z_]+)(?::-[^}]*)?\}")
_URL_HOST = re.compile(r"(?:://|@)(?P<name>[a-z][a-z0-9-]*):(?P<port>\d+)")


def _env(svc: dict) -> dict[str, str]:
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict(e.split("=", 1) if "=" in e else (e, "") for e in env)
    return {k: ("" if v is None else str(v)) for k, v in env.items()}


def dialled(svc: dict, services: set[str], addresses: dict[str, str], skip: list[str]) -> set[tuple[str, int]]:
    """Every (service, port) this service's settings dial: URLs and `user@host:port` naming a
    service, `<X>_HOST` naming one with its `<X>_PORT`, and `${<address var>}:<port>`."""
    env = _env(svc)
    found: set[tuple[str, int]] = set()
    for key, value in env.items():
        if key in skip:
            continue
        for m in _URL_HOST.finditer(value):
            if m["name"] in services:
                found.add((m["name"], int(m["port"])))
        for m in re.finditer(r"\$\{(?P<var>[A-Z_]+)(?::-[^}]*)?\}:(?P<port>\d+)", value):
            if m["var"] in addresses:
                found.add((addresses[m["var"]], int(m["port"])))
        if key.endswith("_HOST") and value in services:
            port = env.get(key[: -len("_HOST")] + "_PORT", "")
            if not port.isdigit():
                raise ValueError(f"{key}={value} has no numeric {key[:-5]}_PORT beside it")
            found.add((value, int(port)))
    for part in svc.get("entrypoint") or []:
        for m in _URL_HOST.finditer(str(part)):
            if m["name"] in services:
                found.add((m["name"], int(m["port"])))
    return found


# --------------------------------------------------------------------------- the address plan


class Plan:
    """Subnets and fixed addresses, all carved from the two /24s the caller picked (inside
    172.28.0.0/16, so every one stays inside the runner's platform networks, ruling RA2)."""

    def __init__(self, hosts: list[str], install: str, internal: str, edge: str):
        inside = ipaddress.ip_network(internal, strict=True)
        outside = ipaddress.ip_network(edge, strict=True)
        if inside.prefixlen != 24 or outside.prefixlen != 24:
            raise ValueError("the internal and edge subnets are each a /24")
        self.order = [install] + [h for h in hosts if h != install]
        base = int(inside.network_address)
        self.internal: dict[str, ipaddress.IPv4Network] = {}
        for i, host in enumerate(self.order):
            if i == 0:
                self.internal[host] = ipaddress.ip_network(f"{ipaddress.ip_address(base)}/26")
            else:
                self.internal[host] = ipaddress.ip_network(f"{ipaddress.ip_address(base + 64 + 32 * (i - 1))}/27")
        self.underlay = ipaddress.ip_network(f"{ipaddress.ip_address(base + 160)}/27")
        self.overlay = ipaddress.ip_network(f"{ipaddress.ip_address(base + 192)}/27")
        ebase = int(outside.network_address)
        self.edge = {h: ipaddress.ip_network(f"{ipaddress.ip_address(ebase + 64 * i)}/26")
                     for i, h in enumerate(self.order)}
        self._next = {h: 2 for h in self.order}

    def static(self, host: str) -> str:
        """The next fixed address in the lower half of the host's internal network (the upper half
        is Docker's, `ip_range`, so a dynamic address can never take a fixed one)."""
        net = self.internal[host]
        n = self._next[host]
        if n >= net.num_addresses // 2:
            raise ValueError(f"host {host}: no fixed address left")
        self._next[host] = n + 1
        return str(net.network_address + n)

    def dynamic_range(self, net: ipaddress.IPv4Network) -> str:
        return str(list(net.subnets(prefixlen_diff=1))[1])

    def underlay_ip(self, host: str) -> str:
        return str(self.underlay.network_address + 2 + self.order.index(host))

    def overlay_ip(self, host: str) -> str:
        return str(self.overlay.network_address + 1 + self.order.index(host))


# --------------------------------------------------------------------------- render


def _sh(lines: list[str]) -> str:
    """A shell script as compose `configs.content`: `$` doubled so compose leaves it alone."""
    return "\n".join(lines).replace("$", "$$") + "\n"


def render(compose: dict, spec: dict, internal: str, edge: str, keys_dir: str, mesh_image: str,
           plain: bool = False, only: str | None = None) -> dict:
    doc = copy.deepcopy(compose)
    doc.pop("name", None)
    services: dict[str, dict] = doc["services"]
    host_of: dict[str, str] = spec["host_of"]
    install: str = spec["install"]
    addresses: dict[str, str] = spec["addresses"]
    hosts = list(spec["hosts"])

    unplaced = sorted(set(services) - set(host_of))
    unknown = sorted(set(host_of) - set(services))
    if unplaced or unknown:
        raise ValueError(f"hosts.yaml and compose.yaml disagree: not placed {unplaced}, not in compose {unknown}")
    for var, owner in addresses.items():
        if owner not in services:
            raise ValueError(f"addresses: {var} names {owner}, which compose.yaml does not run")

    plan = Plan(hosts, install, internal, edge)
    pubkeys = {}
    if not plain:
        for h in hosts:
            pub = Path(keys_dir, f"{h}.pub")
            pubkeys[h] = pub.read_text().strip() if pub.exists() else ""
            if not re.fullmatch(r"[A-Za-z0-9+/]{43}=", pubkeys[h]):
                raise ValueError(f"{pub}: not a WireGuard public key")

    # Who dials what across hosts.
    names = set(services)
    dials: dict[str, set[tuple[str, int]]] = {}
    for name, svc in services.items():
        if svc.get("network_mode") == "none":
            continue
        dials[name] = {(t, p) for t, p in dialled(svc, names, addresses, spec["not_dialled"])
                       if host_of[t] != host_of[name]}
    imports: dict[str, dict[str, set[int]]] = {h: {} for h in hosts}  # host -> target -> ports
    for name, targets in dials.items():
        for t, p in targets:
            imports[host_of[name]].setdefault(t, set()).add(p)
    # The settings each dialler crosses hosts with, for the gate's smoke: `http=<KEY>` (a URL) or
    # `pg=<PREFIX>` (a database `<PREFIX>_HOST` / `<PREFIX>_PORT` pair).
    crossing: dict[str, list[str]] = {}
    for name, svc in services.items():
        if name not in dials:
            continue
        env = _env(svc)
        found = []
        for key, value in env.items():
            if key in spec["not_dialled"]:
                continue
            one = {key: value}
            if key.endswith("_HOST"):
                one[key[: -len("_HOST")] + "_PORT"] = env.get(key[: -len("_HOST")] + "_PORT", "")
            far = [t for t, _ in dialled({"environment": one}, names, addresses, [])
                   if host_of[t] != host_of[name]]
            if not far:
                continue
            if key.endswith("_HOST"):
                found.append(f"pg={key[:-len('_HOST')]}" if far == ["postgres"] else f"tcp={key[:-len('_HOST')]}")
            elif key.endswith("_URL"):
                found.append(f"http={key}")
            else:
                raise ValueError(f"{name}: {key} crosses hosts but is neither a URL nor a _HOST")
        if found:
            crossing[name] = sorted(found)
    exports = sorted({(t, p) for per in imports.values() for t, ports in per.items() for p in ports})
    mesh_port = {tp: MESH_PORT_BASE + i for i, tp in enumerate(exports)}

    # Fixed addresses: each gateway, each address-variable owner, then each import.
    gateway_ip = {h: plan.static(h) for h in plan.order}
    owner_ip = {owner: plan.static(host_of[owner]) for owner in addresses.values()}
    import_ip = {(h, t): plan.static(h) for h in plan.order for t in sorted(imports[h])}

    def address_of(target: str, on_host: str) -> str:
        return owner_ip[target] if host_of[target] == on_host else import_ip[(on_host, target)]

    def resolve_vars(value: str, host: str) -> str:
        def sub(m: re.Match) -> str:
            var = m["var"]
            if var in addresses:
                return address_of(addresses[var], host)
            if var == "OAF_INTERNAL_SUBNET":
                return str(plan.internal[host])
            if var == "OAF_EDGE_SUBNET":
                return str(plan.edge[host])
            return m.group(0)
        return _ADDRESS_VAR.sub(sub, value)

    edge_hosts: set[str] = set()
    for name, svc in services.items():
        h = host_of[name]
        nets = svc.get("networks")
        if isinstance(nets, dict) and "edge" in nets:
            edge_hosts.add(h)

    # Which hosts mount each named volume, in any form. A volume only one host other than the
    # install host mounts is that host's own disk -- state it alone writes, such as the broker's
    # spend journal on the runner host -- so it is mounted whole and never copied. Any other whole
    # mount on such a host would be another host's disk, which the operator copies files out of.
    mounted_on: dict[str, set[str]] = {}
    for name, svc in services.items():
        for vol in svc.get("volumes") or []:
            if vol.get("type") == "volume":
                mounted_on.setdefault(vol["source"], set()).add(host_of[name])

    # Rewrite each service onto its host.
    copies: dict[str, set[tuple[str, str]]] = {h: set() for h in hosts}  # host -> (volume, file)
    own: dict[str, set[str]] = {h: set() for h in hosts}  # host -> volumes it alone mounts, whole
    for name, svc in services.items():
        h = host_of[name]
        env = svc.get("environment")
        if isinstance(env, dict):
            svc["environment"] = {k: (resolve_vars(str(v), h) if v is not None else v) for k, v in env.items()}
        nets = svc.get("networks")
        if isinstance(nets, dict):
            new = {}
            for net, conf in nets.items():
                if net not in ("internal", "edge"):
                    raise ValueError(f"{name}: network {net} is neither internal nor edge")
                conf = dict(conf or {})
                if "ipv4_address" in conf:
                    conf["ipv4_address"] = resolve_vars(str(conf["ipv4_address"]), h)
                    if not ipaddress.ip_address(conf["ipv4_address"]) in plan.internal[h]:
                        raise ValueError(f"{name}: fixed address {conf['ipv4_address']} is not on {h}")
                new[f"{h}-{net}"] = conf or None
            svc["networks"] = new
        if h != install:
            for vol in svc.get("volumes") or []:
                if vol.get("type") != "volume":
                    continue
                sub = (vol.get("volume") or {}).get("subpath")
                if not sub:
                    if mounted_on[vol["source"]] != {h}:
                        raise ValueError(f"{name} on {h} mounts volume {vol['source']} whole, and "
                                         f"{', '.join(sorted(mounted_on[vol['source']] - {h}))} "
                                         "mounts it too; the operator copies files, not a host's disk")
                    own[h].add(vol["source"])
                else:
                    copies[h].add((vol["source"], sub))
                vol["source"] = f"{h}-{vol['source']}"
        deps = svc.get("depends_on") or {}
        keep = {d: c for d, c in deps.items() if host_of[d] == h}
        if h != install:
            keep["distribute"] = {"condition": "service_completed_successfully", "required": True}
        mine = sorted({t for t, _ in dials.get(name, set())})
        if mine:
            keep[f"mesh-{h}"] = {"condition": "service_healthy", "required": True}
            for t in mine:
                keep[f"{t}-on-{h}"] = {"condition": "service_started", "required": True}
        if keep:
            svc["depends_on"] = keep
        else:
            svc.pop("depends_on", None)

    # The gateways.
    for h in plan.order:
        listen = plan.underlay_ip(h) if plain else plan.overlay_ip(h)
        lines = [
            "#!/bin/sh",
            f"# mesh-{h}: the gateway of host {h} ({'PLAIN, no tunnel: the negative control' if plain else 'WireGuard'}).",
            "set -eu",
            f"uif=$(ip -o -4 addr show | awk -v a=' {plan.underlay_ip(h)}/' 'index($0, a) {{print $2; exit}}')",
            '[ -n "$uif" ] || { echo "mesh: no underlay interface"; exit 1; }',
            # Everything this host sends or receives on the underlay, for the encryption check.
            'tcpdump -Z root -U -n -i "$uif" -s 128 -w /tmp/underlay.pcap ip 2>/tmp/tcpdump.log &',
        ]
        if not plain:
            lines += [
                "ip link add wg0 type wireguard",
                f"wg set wg0 private-key /run/mesh/key listen-port {WG_PORT}",
                *[f"wg set wg0 peer {pubkeys[o]} allowed-ips {plan.overlay_ip(o)}/32 "
                  f"endpoint {plan.underlay_ip(o)}:{WG_PORT} persistent-keepalive 10"
                  for o in plan.order if o != h],
                f"ip address add {plan.overlay_ip(h)}/{plan.overlay.prefixlen} dev wg0",
                "ip link set wg0 up",
            ]
        for (t, p) in exports:
            if host_of[t] == h:
                lines.append(f"socat TCP-LISTEN:{mesh_port[(t, p)]},bind={listen},fork,reuseaddr TCP:{t}:{p} &")
        for t in sorted(imports[h]):
            far = plan.underlay_ip(host_of[t]) if plain else plan.overlay_ip(host_of[t])
            for p in sorted(imports[h][t]):
                mp = mesh_port[(t, p)]
                lines.append(f"socat TCP-LISTEN:{mp},bind={gateway_ip[h]},fork,reuseaddr TCP:{far}:{mp} &")
        lines += [
            "sleep 1",
            "pgrep tcpdump >/dev/null || { cat /tmp/tcpdump.log; echo 'mesh: tcpdump did not start'; exit 1; }",
            f"echo 'mesh: host {h} up ({'plain underlay' if plain else 'wireguard'})'",
            "touch /tmp/ready",
            "wait",
        ]
        gw = {
            "image": mesh_image,
            "pull_policy": "never",
            "user": "0:0",
            "cap_drop": ["ALL"],
            # NET_ADMIN for the tunnel; NET_RAW, SETUID and SETGID for tcpdump (`-Z root` still calls
            # setgroups).
            "cap_add": ["NET_ADMIN", "NET_RAW", "SETUID", "SETGID"],
            "read_only": True,
            "tmpfs": ["/tmp:size=64m"],
            # The script inline: compose will not mount a `content` config into a read-only service.
            "entrypoint": ["sh", "-c", _sh(lines)],
            "networks": {f"{h}-internal": {"ipv4_address": gateway_ip[h]},
                         "underlay": {"ipv4_address": plan.underlay_ip(h)}},
            "healthcheck": {"test": ["CMD", "test", "-f", "/tmp/ready"], "interval": "2s",
                            "timeout": "2s", "retries": 30},
            "labels": {"org.openagenticframework.topology.host": h,
                       "org.openagenticframework.topology.role": "gateway"},
            "restart": "no",
        }
        if not plain:
            gw["volumes"] = [{"type": "bind", "source": str(Path(keys_dir, f"{h}.key")),
                              "target": "/run/mesh/key", "read_only": True}]
        services[f"mesh-{h}"] = gw

    # The imports: a service's name (or fixed address) on the dialler's network, forwarding to
    # the dialler's own gateway.
    for h in plan.order:
        for t in sorted(imports[h]):
            forwards = [f"socat TCP-LISTEN:{p},fork,reuseaddr TCP:{gateway_ip[h]}:{mesh_port[(t, p)]} &"
                        for p in sorted(imports[h][t])]
            services[f"{t}-on-{h}"] = {
                "image": mesh_image,
                "pull_policy": "never",
                "user": "65534:65534",
                "cap_drop": ["ALL"],
                "read_only": True,
                "entrypoint": ["sh", "-c", (" ".join(forwards) + " wait").replace("$", "$$")],
                "networks": {f"{h}-internal": {"ipv4_address": import_ip[(h, t)], "aliases": [t]}},
                "depends_on": {f"mesh-{h}": {"condition": "service_healthy", "required": True}},
                "labels": {"org.openagenticframework.topology.host": h,
                           "org.openagenticframework.topology.role": "import",
                           "org.openagenticframework.topology.target": t},
                "restart": "unless-stopped",
            }

    # A host's own volume holds every file of it that host's services mount: a file one of them
    # mounts by subpath is inside it, never copied in from the install host.
    for h in hosts:
        copies[h] = {(v, f) for v, f in copies[h] if v not in own[h]}

    # The operator's copy: each other host's files, from the install host's volumes.
    oneshots = [n for n, s in services.items()
                if host_of.get(n) == install and str(s.get("restart", "")) == "no"
                and n != "distribute"]
    pg_image = services["secrets-init"]["image"]
    script = ["set -eu"]
    mounts = []
    sources = sorted({v for per in copies.values() for v, _ in per})
    for v in sources:
        mounts.append({"type": "volume", "source": v, "target": f"/src/{v}", "read_only": True})
    for h in plan.order:
        for v in sorted({v for v, _ in copies[h]}):
            mounts.append({"type": "volume", "source": f"{h}-{v}", "target": f"/dst/{h}/{v}"})
            script.append(f"chown --reference=/src/{v} /dst/{h}/{v}; chmod --reference=/src/{v} /dst/{h}/{v}")
            for _, f in sorted(x for x in copies[h] if x[0] == v):
                script.append(f"cp -a /src/{v}/{f} /dst/{h}/{v}/{f}")
        if copies[h]:
            script.append(f"echo 'distribute: host {h} has its {len(copies[h])} file(s)'")
    services["distribute"] = {
        "image": pg_image,
        "user": "0:0",
        "network_mode": "none",
        "entrypoint": ["sh", "-c", "; ".join(script).replace("$", "$$")],
        "volumes": mounts,
        "depends_on": {n: {"condition": "service_completed_successfully", "required": True}
                       for n in sorted(oneshots)},
        "labels": {"org.openagenticframework.topology.role": "operator"},
        "restart": "no",
    }

    # Networks and volumes.
    networks = {}
    for h in plan.order:
        networks[f"{h}-internal"] = {
            "internal": True, "enable_ipv6": False,
            "ipam": {"config": [{"subnet": str(plan.internal[h]),
                                 "ip_range": plan.dynamic_range(plan.internal[h])}]},
            "labels": {"org.openagenticframework.topology.host": h}}
        if h in edge_hosts:
            networks[f"{h}-edge"] = {
                "enable_ipv6": False, "ipam": {"config": [{"subnet": str(plan.edge[h])}]},
                "labels": {"org.openagenticframework.topology.host": h}}
    networks["underlay"] = {
        "internal": True, "enable_ipv6": False,
        "ipam": {"config": [{"subnet": str(plan.underlay), "ip_range": plan.dynamic_range(plan.underlay)}]},
        "labels": {"org.openagenticframework.topology.role": "underlay"}}
    doc["networks"] = networks
    volumes = {v: {} for v in (doc.get("volumes") or {})}
    for h in plan.order:
        for v in sorted({v for v, _ in copies[h]} | own[h]):
            volumes[f"{h}-{v}"] = {}
    doc["volumes"] = volumes
    doc["x-topology"] = {
        "install": install, "plain": plain, "underlay": str(plan.underlay),
        "hosts": {h: {"internal": str(plan.internal[h]), "underlay": plan.underlay_ip(h),
                      "overlay": plan.overlay_ip(h), "gateway": gateway_ip[h],
                      "edge": str(plan.edge[h]) if h in edge_hosts else None}
                  for h in plan.order},
        "mesh_ports": {f"{t}:{p}": mp for (t, p), mp in mesh_port.items()},
        "dials": crossing,
    }
    if only is not None:
        doc = slice_host(doc, spec, only)
    return doc


def slice_host(doc: dict, spec: dict, host: str) -> dict:
    """One host's file: its services, gateway and imports, and what they use."""
    if host not in spec["hosts"]:
        raise ValueError(f"no host {host!r} in hosts.yaml")
    out = copy.deepcopy(doc)
    keep = {n for n, s in out["services"].items() if host_of(n, s, spec) == host}
    out["services"] = {n: s for n, s in out["services"].items() if n in keep}
    for s in out["services"].values():
        deps = s.get("depends_on")
        if deps:
            s["depends_on"] = {d: c for d, c in deps.items() if d in keep}
            if not s["depends_on"]:
                s.pop("depends_on")
    used_nets = {n for s in out["services"].values() for n in (s.get("networks") or {})}
    used_vols = {v.get("source") for s in out["services"].values() for v in s.get("volumes") or []
                 if v.get("type") == "volume"}
    out["networks"] = {n: c for n, c in out["networks"].items() if n in used_nets}
    out["volumes"] = {n: c for n, c in out["volumes"].items() if n in used_vols}
    used_cfg = {c["source"] for s in out["services"].values() for c in s.get("configs") or []}
    out["configs"] = {n: c for n, c in (out.get("configs") or {}).items() if n in used_cfg}
    return out


# --------------------------------------------------------------------------- check


def host_of(name: str, svc: dict, spec: dict) -> str | None:
    labels = svc.get("labels") or {}
    if labels.get("org.openagenticframework.topology.role") == "operator":
        return None
    return spec["host_of"].get(name) or labels.get("org.openagenticframework.topology.host")


def check(doc: dict, spec: dict) -> list[str]:
    """Every way this document is not separate hosts; empty when it is."""
    problems: list[str] = []
    services = doc.get("services") or {}
    where: dict[str, str | None] = {}
    for name, svc in services.items():
        h = host_of(name, svc, spec)
        role = (svc.get("labels") or {}).get("org.openagenticframework.topology.role")
        if h is None and role != "operator":
            problems.append(f"{name}: on no host")
        where[name] = h
    nets: dict[str, set] = {}
    vols: dict[str, set] = {}
    for name, svc in services.items():
        h = where[name]
        role = (svc.get("labels") or {}).get("org.openagenticframework.topology.role")
        if role == "operator":
            if svc.get("network_mode") != "none":
                problems.append(f"{name}: the operator's copy is on a network")
            continue
        for net in svc.get("networks") or {}:
            nets.setdefault(net, set()).add(h)
            if net == "underlay" and role != "gateway":
                problems.append(f"{name}: on the underlay, which only the hosts' gateways join")
            elif net != "underlay" and not net.startswith(f"{h}-"):
                problems.append(f"{name} (host {h}): on {net}, another host's network")
        for vol in svc.get("volumes") or []:
            if vol.get("type") == "volume":
                vols.setdefault(vol["source"], set()).add(h)
        if svc.get("network_mode") not in (None, "none"):
            problems.append(f"{name}: network_mode {svc['network_mode']} shares another namespace")
    for net, hs in sorted(nets.items()):
        if net != "underlay" and len(hs) > 1:
            problems.append(f"network {net} is shared by hosts {sorted(hs)}")
    for vol, hs in sorted(vols.items()):
        if len(hs) > 1:
            problems.append(f"volume {vol} is shared by hosts {sorted(hs)}")
    # Every dialled name resolves on the dialler's own networks: to a service or an alias there.
    on_net: dict[str, set[str]] = {}
    ips: dict[str, set[str]] = {}
    for name, svc in services.items():
        for net, conf in (svc.get("networks") or {}).items():
            on_net.setdefault(net, set()).add(name)
            for alias in (conf or {}).get("aliases") or []:
                on_net[net].add(alias)
            if (conf or {}).get("ipv4_address"):
                ips.setdefault(net, set()).add(conf["ipv4_address"])
    names = set(spec["host_of"])
    for name, svc in services.items():
        if name not in spec["host_of"] or svc.get("network_mode") == "none":
            continue
        reachable = set().union(*[on_net.get(n, set()) for n in svc.get("networks") or {}] or [set()])
        reach_ips = set().union(*[ips.get(n, set()) for n in svc.get("networks") or {}] or [set()])
        for key, value in _env(svc).items():
            if key in spec["not_dialled"]:
                continue
            for m in _URL_HOST.finditer(value):
                if m["name"] in names and m["name"] not in reachable:
                    problems.append(f"{name}: {key} dials {m['name']}, which is not on its host's networks")
            for m in re.finditer(r"://(\d+\.\d+\.\d+\.\d+):\d+", value):
                if m[1] not in reach_ips:
                    problems.append(f"{name}: {key} dials {m[1]}, which no service holds on its networks")
            if key.endswith("_HOST") and value in names and value not in reachable:
                problems.append(f"{name}: {key} names {value}, which is not on its host's networks")
    return problems


# --------------------------------------------------------------------------- CLI


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("--hosts", required=True)
    r.add_argument("--compose-json", required=True)
    r.add_argument("--internal-subnet", required=True)
    r.add_argument("--edge-subnet", required=True)
    r.add_argument("--keys-dir", required=True)
    r.add_argument("--mesh-image", required=True)
    r.add_argument("--plain", action="store_true")
    r.add_argument("--host")
    c = sub.add_parser("check")
    c.add_argument("--hosts", required=True)
    c.add_argument("--topology", required=True)
    args = ap.parse_args(argv)
    try:
        spec = load_hosts(args.hosts)
        if args.cmd == "render":
            compose = json.loads(Path(args.compose_json).read_text())
            doc = render(compose, spec, args.internal_subnet, args.edge_subnet, args.keys_dir,
                         args.mesh_image, plain=args.plain, only=args.host)
            json.dump(doc, sys.stdout, indent=1, sort_keys=True)
            sys.stdout.write("\n")
            return 0
        doc = json.loads(Path(args.topology).read_text())
        problems = check(doc, spec)
        for p in problems:
            print(f"topology: {p}")
        print(f"topology: {len(problems)} problem(s) in {len(doc.get('services') or {})} services")
        return 1 if problems else 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"topology: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
