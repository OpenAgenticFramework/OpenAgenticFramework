#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The release gate's restore drill and upgrade check (glue#146; ADR 0021 point 5, plan 6.15).

scripts/release_gate.sh calls this once per line. Each run brings up a throwaway stack of its own,
drives ONE oaf-admin command of the release's pinned api image against it, prints one line and
tears everything down:

    gate_admin.py drill   --api-image IMG --compose compose.yaml --project P
    gate_admin.py upgrade --api-image IMG --to VERSION --prev-compose FILE --prev-ref REF \
                          --new-compose compose.yaml --project P

  drill    the stack is THIS release's compose.yaml; `oaf-admin restore-drill` backs it up,
           restores the set into a throwaway database and key directory and checks both.
  upgrade  the stack is the PREVIOUS release, set up the way a person sets it up: the previous
           release's own first-run E2E (its scripts/first_run.sh, from `git archive <prev-ref>`,
           with OAF_FIRSTRUN_KEEP=1) drives the setup screens to Home and leaves the install
           running with setup FINISHED, and its admin's sign-in in the kept directory. Then, as the
           operator does, this release's `bootstrap` service runs from this release's compose file
           (--new-compose) on that project (`docker compose run --rm --no-deps bootstrap`). When
           the new file changes a network's address settings (glue#326's `ip_range` on `internal`),
           the install is first taken down, volumes kept, and bootstrap's dependencies started from
           the new file, so the network is recreated with nothing on it (glue#329). Bootstrap is
           additive and is what grants oaf_maint the owner-role memberships a release from 0.7.0
           needs on an older install (oaf-api#364). `upgrade-check` refuses until it has run and
           deliberately does not run it itself. Then this release's `oaf-admin upgrade-check --to
           VERSION --image IMG` dry-runs this release's migrations on a scratch copy of a fresh
           backup, and `oaf-admin upgrade --to VERSION` stops the install, backs it up, starts THIS
           release from --new-compose and registers, as oaf_maint, every service token the new
           release adds (oaf-api#439). Last, signed in as the previous release's admin, a
           header-key webhook trigger is created on the diagnostic target, fired through
           /v1/hooks with no platform credential, and its run must end `succeeded` -- which needs
           `triggers`, a service the previous release did not run, to have started with a
           registered token. Before and after, the release of secret assignments each database
           holds is read from its schema (`ASSIGNMENTS_PROBE`, OpenAgenticFramework#671) and the
           line names both; landing on an earlier one than it started from, or a release that
           cannot be read, is a FAIL.

The line is `PASS <label> ...`, `FAIL <label>: <why>` or `NOT RUN <label> (<why>)`, and the exit
status is 0 for PASS only. The labels contain "restore drill" and "upgrade", which is what
scripts/exit_checks.py `gate-result` reads for the phase 1 exit run's line 6.

**Where oaf-admin runs.** On the operator's side, never inside the install (ruled on oaf-api#134
from ADR 0010 point 7a: the operator's `oaf_maint` is supplied "at run time (prompt or an
environment variable of that one command)", outside every service's reach). The gate's operator is
a one-shot container of the pinned api image -- so the command is the release's own code, never a
local build -- on the host network, with what oaf-api's install harness (oaf-api#350) gives a host
operator:
  * Postgres through the maintenance override of ruling (c) on oaf-api#134: the database service
    recreated publishing its port on 127.0.0.1 only (plus a non-internal maintenance network,
    without which Docker publishes nothing for a service on an `internal: true` network alone),
    and recreated without it once the command is done -- checked both ways;
  * `pg_dump`/`pg_restore` as stand-ins that run the binaries of the stack's own pinned Postgres
    image, the password on stdin (the harness's shims, unchanged in substance);
  * the master-key volume and M3's service password copied by a one-shot READ-ONLY helper
    container into a private 0700 directory, made fresh for this one run;
  * the host's docker CLI and socket, which `upgrade-check` uses to run the new release's migrate
    step in a container of the target image, exactly as it does on a host.
`oaf_maint` comes from bootstrap's output, the one place it exists, and reaches oaf-admin as an
environment variable of that one container (`-e NAME`, never a value on any argv).

**What it creates is removed on every exit path**: the stack (`down -v`), every container this run
labelled or that sits on the stack's networks (the upgrade check's migrate container is named by
oaf-admin and carries no label of ours), and the private directory. SIGTERM and SIGINT are turned
into an exception so the same `finally` runs; afterwards the docker objects are listed again and a
leftover turns the line into a FAIL. SIGKILL cannot be caught: release_gate.sh's trap and the
workflow's cleanup step remove the project behind it.

Controls (for proving the line can fail; a control can never yield PASS):
  OAF_GATE_CONTROL=corrupt-dump   the pg_dump stand-in truncates the dump it wrote, so the backup
                                  set the drill restores is broken
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "scripts" / "gate_seed_vault.py"
sys.path.insert(0, str(ROOT / "e2e" / "first_run"))
from totp import from_uri  # noqa: E402  (the first-run E2E's own TOTP, standard library only)

#: The only projects this may bring up and tear down: the gate's own, suffixed per line. The
#: gate's project is oaf-smoke-gate-<pid>, oaf-smoke-gate-<run id>-<attempt> in the workflow, or
#: oaf-smoke-exit1gate-<pid> or oaf-smoke-exit2gate-<pid> under the phase 1 or phase 2 exit run. A kept stack (oaf-smoke-s20 and the like)
#: can never match, and a name with anything under it already is refused.
PROJECT = re.compile(r"oaf-smoke-(gate|exit1gate|exit2gate)-[0-9]+(-[0-9]+)?-(drill|upgrade)")
LABEL = "oaf.gate.project"
MAINT_LABEL = "oaf_maint password (shown once"
MAINT_SECRET = re.compile(r"[A-Za-z0-9_-]{43}")
#: The generated compose file's bootstrap service: the step an operator runs from the NEW release's
#: compose file on the install before `upgrade-check` (docs/operations/upgrade-rollback.md).
BOOTSTRAP_SERVICE = "bootstrap"
CONTROLS = ("corrupt-dump",)
UP_ATTEMPTS = 3
UP_TIMEOUT_S = 300
ONE_SHOT_DEADLINE_S = 600
COMMAND_TIMEOUT_S = 1800
#: The previous release's first-run E2E: stack up, setup driven to Home in a browser.
FIRST_RUN_TIMEOUT_S = 2400
#: After the upgrade: how long the new release's services get to answer the trigger API, and how
#: long the webhook's run gets to end.
AFTER_UPGRADE_DEADLINE_S = 180
RUN_DEADLINE_S = 120
#: oaf-triggers' header-key header (`oaf_triggers.webhooks.signature.HEADER_KEY`).
HOOK_KEY_HEADER = "OAF-Webhook-Key"
DIAGNOSTIC_TARGET = {"kind": "diagnostic", "id": "diagnostic", "version": 1}


class Interrupted(Exception):
    pass


class GateError(Exception):
    """A step failed; the message is the line's reason and carries nothing secret."""


# ------------------------------------------------------------------------------- pure helpers


def eval_project(name: str, existing: list[str] | None) -> tuple[bool, str]:
    if not PROJECT.fullmatch(name):
        return False, (f"project '{name}' is not the gate's own (oaf-smoke-gate-<id>-drill|upgrade or "
                       "oaf-smoke-exit1gate-<pid>-drill|upgrade, oaf-smoke-exit2gate-<pid>-drill|upgrade): refused, since it is torn down")
    if existing is None:
        return False, f"could not ask docker whether project '{name}' exists"
    if existing:
        return False, f"project '{name}' already has {len(existing)} object(s) ({', '.join(sorted(existing)[:3])}): refused"
    return True, f"project '{name}' is new"


def _version(text: str) -> tuple[int, ...] | None:
    """``X.Y.Z`` of a release.yaml api version: a tag's (``0.8.3``) or an untagged build's
    (``0.8.3+dde4e69``, where X.Y.Z is the highest tag the commit descends from). Build metadata
    does not order versions (SemVer 10), so ``0.8.3+<sha>`` is the same release line as 0.8.3 and
    later than 0.7.3."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(\+[0-9a-f]{7,40})?", text.strip())
    return tuple(int(x) for x in m.groups()[:3]) if m else None


#: An untagged build's version in release.yaml. Its image names no release: oaf-api's image
#: workflow labels a main build `org.opencontainers.image.version=main`, and `oaf-admin
#: upgrade-check --to` must name the image's own version label (it refuses `+` outright, and an
#: image whose label disagrees). So for such a pin the gate proves identity another way: the
#: image is pinned by digest, and its `org.opencontainers.image.revision` label must be the api
#: piece's `commit`. Then `--to` is the label the image carries.
BUILD_VERSION = re.compile(r"v?\d+\.\d+\.\d+\+[0-9a-f]{7,40}")
VERSION_LABEL = "org.opencontainers.image.version"
REVISION_LABEL = "org.opencontainers.image.revision"


def upgrade_to(version: str, image: str, commit: str | None) -> str:
    """The ``--to`` for ``upgrade-check``: ``version`` for a tagged pin; for an untagged build,
    the image's own version label, once its revision label is proven to be ``commit``."""
    if not BUILD_VERSION.fullmatch(version):
        return version
    if not commit:
        raise GateError(f"api version {version} is an untagged build and release.yaml names no commit")
    inspected = run(["docker", "image", "inspect", image], timeout=60)
    if inspected.returncode != 0:
        run(["docker", "pull", "--quiet", image], timeout=600, check=True)
        inspected = run(["docker", "image", "inspect", image], timeout=60, check=True)
    try:
        (body,) = json.loads(inspected.stdout)
        labels = (body.get("Config") or {}).get("Labels") or {}
    except (ValueError, TypeError, AttributeError):
        raise GateError(f"{image}: unreadable image inspection") from None
    revision = str(labels.get(REVISION_LABEL) or "")
    label = str(labels.get(VERSION_LABEL) or "")
    if revision != commit:
        raise GateError(f"{image} is revision {revision or 'unlabelled'}, not the pinned commit {commit}")
    if not label:
        raise GateError(f"{image} carries no {VERSION_LABEL} label")
    return label


def previous_pin(history: list[tuple[str, str | None]], current: str, head: str | None = None) -> str | None:
    """The commit whose ``release.yaml`` is the previous release of the one being gated.

    The newest entry of ``history`` that pinned a **different** oaf-api version from ``current``
    (the gated pin's ``pieces.api.version``). ``history`` is newest first, as ``(ref, api version
    or None)``: the release tags before HEAD (``release_tags``), or, when there is none, ``main``'s
    first-parent history of ``release.yaml`` (the rule of glue#36, from before releases were tagged).

    Only a version strictly *earlier* than ``current`` counts: a later one would test a downgrade,
    which is no upgrade check. The gated commit itself (``head``) is never chosen, whatever it pins.
    A commit whose manifest could not be read (``None``) is skipped. None when no commit
    qualifies, which the gate records as NOT RUN.
    """
    now = _version(current)
    if now is None:
        return None
    for commit, version in history:
        if head and commit == head:
            continue
        v = _version(version) if version else None
        if v is not None and v != now:
            # The newest different pin decides: a later one is a downgrade, never skipped past to
            # some older pin, so an out-of-order main shows up as NOT RUN rather than a quiet pick.
            return commit if v < now else None
    return None


#: A release tag: a release is a tag on main (docs/release-checklist.md).
RELEASE_TAG_GLOB = "v20*"


def release_tags(head: str) -> list[str]:
    """The release tags older than ``head``, newest version first.

    A tag counts when its commit is an ancestor of ``head`` and is not ``head`` itself: the
    commit being gated is never its own previous release. Empty when no tag qualifies, and then
    the previous release falls back to main's history (``previous_pin``).
    """
    listed = run(["git", "-C", str(ROOT), "tag", "--merged", head, "--sort=-v:refname", "--list",
                  RELEASE_TAG_GLOB], timeout=60, check=True).stdout.split()
    tags = []
    for tag in listed:
        commit = run(["git", "-C", str(ROOT), "rev-parse", "-q", "--verify", f"{tag}^{{commit}}"], timeout=60)
        if commit.returncode == 0 and commit.stdout.strip() != head:
            tags.append(tag)
    return tags


#: How far back ``main``'s history of release.yaml is read for the previous pin.
PIN_HISTORY_LIMIT = 200


def main_ref() -> str | None:
    """``origin/main`` when it exists here, else ``main``; None when neither does."""
    for ref in ("origin/main", "main"):
        if run(["git", "-C", str(ROOT), "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"], timeout=60).returncode == 0:
            return ref
    return None


def api_version_at(ref: str) -> str | None:
    """``pieces.api.version`` of ``release.yaml`` at ``ref``, or None when it cannot be read."""
    shown = run(["git", "-C", str(ROOT), "show", f"{ref}:release.yaml"], timeout=60)
    if shown.returncode != 0:
        return None
    sys.path.insert(0, str(ROOT / "scripts"))
    import gen_compose
    try:
        return str(gen_compose.parse_manifest(shown.stdout)["pieces"]["api"]["version"])
    except Exception:
        return None


#: The maintenance network the override adds. Postgres sits only on the install's `internal: true`
#: network, where Docker publishes no port (measured: `.NetworkSettings.Ports` is null there), so
#: the 127.0.0.1 publish needs one non-internal network for the length of the operator's work.
MAINT_NETWORK = "oaf-maintenance"


def maintenance_override(service: str, networks: list[str], host_port: int, container_port: str) -> str:
    """The maintenance override of ruling (c) on oaf-api#134: Postgres published on 127.0.0.1
    only, while the operator works. JSON, which compose reads as YAML."""
    return json.dumps({
        "services": {service: {
            "ports": [{"target": int(container_port), "published": str(host_port),
                       "host_ip": "127.0.0.1", "protocol": "tcp"}],
            "networks": {n: {} for n in [*networks, MAINT_NETWORK]},
        }},
        "networks": {MAINT_NETWORK: {"internal": False}},
    }, indent=2) + "\n"


def record_created(project: str) -> None:
    """Append ``project`` to $OAF_GATE_CREATED, once this run knows it created it. The workflow's
    cleanup backstop tears down only the projects listed there, never a name the guard refused."""
    path = os.environ.get("OAF_GATE_CREATED", "")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(project + "\n")


def parse_maint(log: str) -> str:
    """oaf_maint's password from bootstrap's output: the line after its one label."""
    lines = log.splitlines()
    at = [i for i, line in enumerate(lines) if MAINT_LABEL in line]
    if len(at) != 1:
        raise GateError(f"bootstrap printed the oaf_maint label {len(at)} times, not once")
    following = [line.strip() for line in lines[at[0] + 1:] if line.strip()]
    if not following or not MAINT_SECRET.fullmatch(following[0]):
        raise GateError("bootstrap's oaf_maint password could not be read after its label")
    return following[0]


def one_shots(config: dict) -> list[str]:
    """The install's database steps: the one-shots (restart "no") on a network. Bringing them up
    brings the database and secrets-init with them; a one-shot with no network (an image pull and
    self-test) touches no database and is left out."""
    services = config.get("services") or {}
    return sorted(n for n, body in services.items()
                  if str((body or {}).get("restart", "")) == "no" and (body or {}).get("networks"))


def vault_layout(config: dict) -> dict[str, str]:
    """Where M3's inputs are, read from the resolved compose file the way the harness reads them:
    the service declaring both OAF_MASTER_KEY_DIR and OAF_VAULT_SERVICE_PASSWORD_FILE, the volume
    behind each, and the database it names."""
    services = config.get("services") or {}
    volumes = config.get("volumes") or {}
    networks = config.get("networks") or {}
    found = []
    for name, body in services.items():
        env = (body or {}).get("environment") or {}
        if "OAF_MASTER_KEY_DIR" in env and "OAF_VAULT_SERVICE_PASSWORD_FILE" in env:
            found.append((name, body, env))
    if not found:
        raise GateError("no service declares OAF_MASTER_KEY_DIR and OAF_VAULT_SERVICE_PASSWORD_FILE")
    facts = {(e["OAF_MASTER_KEY_DIR"], e["OAF_VAULT_SERVICE_PASSWORD_FILE"], e.get("OAF_DATABASE_HOST"),
              str(e.get("OAF_DATABASE_PORT")), e.get("OAF_DATABASE_NAME")) for _, _, e in found}
    if len(facts) != 1:
        raise GateError(f"the vault services disagree about M3's inputs: {sorted(facts)}")
    key_dir, vault_pw, db_host, db_port, db_name = facts.pop()
    if not (db_host and db_name and db_port and db_port != "None"):
        raise GateError("the vault service names no database host, port or name")
    mounts = (found[0][1] or {}).get("volumes") or []

    def behind(target: str) -> tuple[str, str]:
        for m in mounts:
            if m.get("type") == "volume" and m.get("target") == target:
                return str(m["source"]), str((m.get("volume") or {}).get("subpath") or "")
        raise GateError(f"{found[0][0]} mounts no volume at {target}")

    keys_vol, keys_sub = behind(key_dir)
    if keys_sub:
        raise GateError(f"{found[0][0]} mounts part of a volume at {key_dir}, not a whole one")
    secrets_vol, vault_sub = behind(vault_pw)
    # M18's object store (oaf-api#400: backup, restore and the drill carry the objects). Optional:
    # a release before it has no OAF_FILES_DIR, and the commands then see an empty store.
    files_dir = str(found[0][2].get("OAF_FILES_DIR") or "")
    files_vol = behind(files_dir)[0] if files_dir else ""
    admin_vol = admin_sub = ""
    for body in services.values():
        for m in (body or {}).get("volumes") or []:
            sub = str((m.get("volume") or {}).get("subpath") or "")
            if m.get("type") == "volume" and sub == "bootstrap-admin.password":
                admin_vol, admin_sub = str(m["source"]), sub
    if not admin_vol:
        raise GateError("no service mounts bootstrap-admin.password, so the seed has no administrator")
    db = services.get(db_host) or {}
    if not db:
        raise GateError(f"the database service {db_host!r} is not in the compose file")
    db_net = sorted((db.get("networks") or {}).keys())
    if not db_net:
        raise GateError(f"{db_host} is on no network")

    def vol(key: str) -> str:
        return str((volumes.get(key) or {}).get("name") or key)

    return {
        "keys_volume": vol(keys_vol), "secrets_volume": vol(secrets_vol), "vault_pw_sub": vault_sub,
        "admin_volume": vol(admin_vol), "admin_sub": admin_sub, "db_service": db_host,
        "db_port": db_port, "db_name": db_name, "db_image": str(db.get("image") or ""),
        "network": str((networks.get(db_net[0]) or {}).get("name") or db_net[0]),
        "api_image": str(found[0][1].get("image") or ""),
        "files_volume": vol(files_vol) if files_vol else "",
    }


def admin_outcome(label: str, rc: int, out: str, err: str, success: str, secret_values: list[str],
                  control: str) -> tuple[str, str]:
    """The line from oaf-admin's exit status and output. A control never passes."""
    def scrub(text: str) -> str:
        for value in secret_values:
            if value:
                text = text.replace(value, "<redacted>")
        return text

    out, err = scrub(out), scrub(err)
    passed = rc == 0 and success in out
    if passed and control:
        return "FAIL", f"{label}: control {control} was planted and the command still passed"
    if passed:
        said = next((ln.strip() for ln in out.splitlines() if success in ln), "")
        return "PASS", f"{label} ({said})" + (f" [control {control}]" if control else "")
    why = [ln.strip() for ln in err.splitlines() if ln.strip()]
    if any(ln.startswith("Traceback") for ln in why):
        why = why[-1:]  # a crash: its last line is the exception, the frames are noise here
    detail = "; ".join(why[:4]) or (out.strip().splitlines() or ["no output"])[-1]
    return "FAIL", f"{label}: oaf-admin exited {rc}: {detail[:600]}" + (f" [control {control}]" if control else "")


def read_stack_env(text: str) -> dict[str, str]:
    """A kept first-run stack's settings (`stack.env`, `export NAME=value` lines, values quoted by
    bash's `printf %q`, which for these values -- ports, subnets, addresses -- is the bare value)."""
    out = {}
    for line in text.splitlines():
        m = re.fullmatch(r"export (OAF_[A-Z0-9_]+)=(.*)", line.strip())
        if m:
            out[m.group(1)] = m.group(2).strip("'\"")
    return out


def read_admin(text: str) -> dict[str, str]:
    """The kept first-run admin's sign-in (`admin.txt`): email, password and the otpauth URI."""
    out = {}
    for line in text.splitlines():
        for key in ("email", "password", "otpauth"):
            if line.startswith(f"{key}: "):
                out[key] = line.split(": ", 1)[1]
    missing = [k for k in ("email", "password", "otpauth") if not out.get(k)]
    if missing:
        raise GateError(f"the kept admin sign-in has no {', '.join(missing)}")
    return out


def first_run_passphrase(source: str) -> str:
    """The master-key backup passphrase the previous release's first-run E2E sealed its key under
    (its module constant PASSPHRASE): the one the operator's commands are given for that install."""
    m = re.search(r'^PASSPHRASE = "([^"\\]+)"$', source, re.M)
    if not m:
        raise GateError("the previous release's first-run E2E names no PASSPHRASE")
    return m.group(1)


def non_api_services(config: dict, api_image: str, db_service: str) -> list[str]:
    """The new release's services that do not run the api image, but the database: what
    `oaf-admin upgrade --non-api-service` must be told, read from the resolved compose file."""
    services = config.get("services") or {}
    return sorted(n for n, body in services.items()
                  if n != db_service and str((body or {}).get("image") or "") != api_image)


def new_bootstrap_argv(project: str, compose: Path, service: str = BOOTSTRAP_SERVICE) -> list[str]:
    """The new release's bootstrap on the previous release's project, as the operator runs it.

    `--no-deps`: the database is already up, and recreating it from the new file would move the
    address the operator's tools hold. `-T`: no terminal. The label lets the teardown's label sweep
    find the container if the run is cut off before `--rm` removes it."""
    return ["docker", "compose", "-p", project, "-f", str(compose), "run", "--rm", "--no-deps", "-T",
            "--label", f"{LABEL}={project}", service]


def upper_half(subnet: str) -> str:
    """The upper half of an IPv4 subnet, as scripts/lib/subnets.sh derives OAF_INTERNAL_IP_RANGE
    from OAF_INTERNAL_SUBNET (172.28.5.0/24 -> 172.28.5.128/25)."""
    net = ipaddress.ip_network(subnet, strict=True)
    return str(list(net.subnets(prefixlen_diff=1))[1])


def fixed_addresses(config: dict, network: str = "internal") -> list[str]:
    """Every fixed address a resolved compose file gives a service on one network (the runner's,
    the broker's, and any other `ipv4_address`)."""
    found = []
    for body in (config.get("services") or {}).values():
        nets = (body or {}).get("networks")
        if isinstance(nets, dict):
            addr = str(((nets.get(network) or {}) or {}).get("ipv4_address") or "")
            if addr:
                found.append(addr)
    return sorted(found)


def pick_ip_range(subnet: str, fixed: list[str]) -> str:
    """The half of `subnet` Docker may hand out: the upper half, as subnets.sh picks it, unless a
    fixed address lies in it; then the lower half, unless one lies there too. A range holding a
    fixed address would let Docker give that address to another container on a restart, which is
    what glue#326 exists to prevent, so with fixed addresses in both halves this refuses."""
    net = ipaddress.ip_network(subnet, strict=True)
    addrs = [ipaddress.ip_address(a) for a in fixed]
    lower, upper = list(net.subnets(prefixlen_diff=1))
    for half in (upper, lower):
        if not any(a in half for a in addrs):
            return str(half)
    raise GateError(f"the fixed addresses {', '.join(fixed)} lie in both halves of {subnet}, so no "
                    "OAF_INTERNAL_IP_RANGE can be derived: set OAF_INTERNAL_IP_RANGE to a range inside "
                    "the subnet that holds none of them")


def range_conflicts(config: dict) -> list[str]:
    """Fixed addresses a resolved compose file puts inside its own network's ip_range."""
    bad = []
    for key, body in sorted((config.get("networks") or {}).items()):
        ranges = [ipaddress.ip_network(c["ip_range"], strict=False)
                  for c in (((body or {}).get("ipam") or {}).get("config") or []) if c.get("ip_range")]
        bad += [f"{a} (in {key}'s ip_range {r})" for a in fixed_addresses(config, key)
                for r in ranges if ipaddress.ip_address(a) in r]
    return bad


def supply_ip_range(env: dict[str, str], fixed: list[str]) -> None:
    """A release from before glue#326 keeps no OAF_INTERNAL_IP_RANGE in its settings. The new file's
    default (172.28.0.128/25) lies outside any other subnet, so an operator who changed
    OAF_INTERNAL_SUBNET sets the range before running the new file
    (docs/operations/upgrade-rollback.md); so does the gate, whose stacks never use the default
    subnet. The range is the half of the subnet that holds none of `fixed` (`pick_ip_range`). The
    previous release's file ignores the setting. A range already set is kept."""
    if env.get("OAF_INTERNAL_SUBNET") and not env.get("OAF_INTERNAL_IP_RANGE"):
        env["OAF_INTERNAL_IP_RANGE"] = pick_ip_range(env["OAF_INTERNAL_SUBNET"], fixed)


def networks_to_move(config: dict, live: dict[str, list[dict] | None]) -> list[str]:
    """The networks of a resolved compose file whose address settings differ from the network of
    the same name that exists now (glue#329).

    A Docker network's IPAM settings are fixed when it is made, so a release that changes them (the
    `ip_range` glue#326 gave `internal`) makes Compose remove and recreate that network on its next
    command. Under `docker compose run --no-deps` that happens beneath the running install: the
    database is taken off the network, or the command fails with "container ... is not connected to
    network". `live` maps a network name to its `docker network inspect` IPAM.Config, or None when
    no such network exists (Compose makes it fresh: nothing to move). Only subnet and ip_range are
    compared: the gateway Docker picks is not part of the file."""
    moved = []
    for key, body in sorted((config.get("networks") or {}).items()):
        body = body or {}
        if body.get("external"):
            continue
        name = str(body.get("name") or key)
        want = {(str(c.get("subnet") or ""), str(c.get("ip_range") or ""))
                for c in ((body.get("ipam") or {}).get("config") or [])}
        have = live.get(name)
        if not want or have is None:
            continue
        if want != {(str(c.get("Subnet") or ""), str(c.get("IPRange") or "")) for c in have}:
            moved.append(name)
    return moved


#: What oaf-box's workflow image reads through BuildKit's SSH mount (its uv.lock's git source).
OAF_KERNEL_GIT = "https://github.com/OpenAgenticFramework/oaf-kernel.git"


def reads_oaf_kernel(credential: str, env: dict) -> bool:
    """Whether ``credential`` (an agent socket or a key file) reads oaf-kernel on its own.

    Asked as BuildKit's SSH mount uses it: an agent with no key file of this host behind it (the
    host's ssh would otherwise fall back to ~/.ssh and answer for a socket the build cannot use),
    a key file with nothing else offered.
    """
    probe = dict(env)
    if Path(credential).is_socket():
        probe.update(SSH_AUTH_SOCK=credential, GIT_SSH_COMMAND="ssh -o BatchMode=yes -o IdentityFile=none")
    else:
        probe.update(SSH_AUTH_SOCK="", GIT_SSH_COMMAND="ssh -o BatchMode=yes -o IdentitiesOnly=yes -i "
                     + shlex.quote(credential))
    return run(["git", "ls-remote", OAF_KERNEL_GIT, "HEAD"], timeout=60, env=probe).returncode == 0


def require_workflow_box_build(prev_tree: Path, env: dict, given: str | None = None) -> None:
    """Make the previous release's first run able to build its workflow box image, or refuse first.

    That first run is a kept install with CI unset, so a ``first_run.sh`` that knows
    ``OAF_FIRSTRUN_WORKFLOW_BOX`` (glue#506) builds the workflow box image for its per-run root, as a
    person's install does, with BuildKit's SSH mount. Skipping the build instead would upgrade an
    install with no data, code or tool nodes, which is not the previous release as a person runs it.
    Two things that build needs, each found missing by a gate run:

    * **buildx** (run 47272591085). Without it Docker falls back to the legacy builder, which has no
      ``--ssh``. A job-private ``DOCKER_CONFIG`` hides the host user's plugins unless they are
      linked in, as release-gate.yml does.
    * **An SSH credential that reads oaf-kernel** (run 47283740827). That first run takes
      ``OAF_FIRSTRUN_BUILD_SSH``, else ``SSH_AUTH_SOCK``, else ~/.ssh/id_ed25519. The runner's
      agent holds no key: its git fetch of oaf-box still worked, since the host's ssh falls back to
      the key file, but the build forwards only the agent, and ``uv sync`` could not read oaf-kernel.
      So the first of ``given`` (the gate's own ``OAF_FIRSTRUN_BUILD_SSH``), the agent and the key
      file that reads oaf-kernel as the build would is handed to it in ``env``.
    """
    first_run = prev_tree / "scripts" / "first_run.sh"
    try:
        builds = "OAF_FIRSTRUN_WORKFLOW_BOX" in first_run.read_text()
    except OSError:
        return  # no first run to ask: finish_previous_setup reports that itself
    if not builds:
        return
    done = run(["docker", "buildx", "version"], timeout=60, env=env)
    if done.returncode != 0:
        where = env.get("DOCKER_CONFIG") or "~/.docker"
        raise GateError("the previous release's first run builds the workflow box image for its per-run "
                        "root, which needs docker buildx, and this Docker CLI has none "
                        f"(DOCKER_CONFIG={where}: is cli-plugins in it? release-gate.yml links the "
                        "host user's)")
    candidates = [c for c in (given, env.get("SSH_AUTH_SOCK"),
                              str(Path(env.get("HOME") or "~").expanduser() / ".ssh" / "id_ed25519"))
                  if c and Path(c).exists()]
    for credential in dict.fromkeys(candidates):
        if reads_oaf_kernel(credential, env):
            env["OAF_FIRSTRUN_BUILD_SSH"] = credential
            return
    raise GateError("the previous release's first run builds the workflow box image, whose build reads "
                    "oaf-kernel over BuildKit's SSH mount, and no SSH credential here reads oaf-kernel "
                    f"on its own (tried: {', '.join(dict.fromkeys(candidates)) or 'none found'}); "
                    "set OAF_FIRSTRUN_BUILD_SSH to an agent socket or key file that does")


def previous_first_run_env(prev_tree: Path, environ: dict, project: str) -> dict:
    """The environment of the previous release's first run: that release as its customers run it.

    Kept (``OAF_FIRSTRUN_KEEP``) under this run's project, with CI unset (the E2E refuses to keep a
    stack under CI) and none of this job's own ``OAF_*`` settings. **On its own platform root**
    (``OAF_FIRSTRUN_PLATFORM_ROOT=release``) whenever its first run takes that option: by default a
    first run signs the platform packages with a per-run root and stores them, which no install of
    that release has when the release pins no root (all zeros: nothing installed). Release gate run
    47304022939 upgraded exactly that: a 27 Nov oaf/builtin built before oaf-box recorded released
    tool descriptors (released.json), whose http.get@1 and web.fetch@1 oaf-box later changed in
    place, so this release's install refused it and migrate-api exited 1 -- on packages no customer
    held. A previous release that pins a real root brings up its own signed packages this way, which
    is the upgrade its customers make. Its own root builds no workflow box image; a first run with
    no such option still gets ``require_workflow_box_build``'s checks.
    """
    env = {k: v for k, v in environ.items() if k != "CI" and not k.startswith("OAF_")}
    env.update(OAF_FIRSTRUN_KEEP="1", OAF_FIRSTRUN_PROJECT=project)
    try:
        text = (prev_tree / "scripts" / "first_run.sh").read_text()
    except OSError:
        return env  # no first run to ask: finish_previous_setup reports that itself
    if "OAF_FIRSTRUN_PLATFORM_ROOT" in text:
        env["OAF_FIRSTRUN_PLATFORM_ROOT"] = "release"
    else:
        require_workflow_box_build(prev_tree, env, environ.get("OAF_FIRSTRUN_BUILD_SSH"))
    return env


def scrubbed_tail(text: str, secret_values: list[str], lines: int = 2) -> str:
    """The last lines of a step's output for a FAIL line: every known secret and anything shaped like
    a generated password (bootstrap prints the ones it makes) replaced first."""
    for value in secret_values:
        if value:
            text = text.replace(value, "<redacted>")
    text = MAINT_SECRET.sub("<redacted>", text)
    tail = [ln.strip() for ln in text.splitlines() if ln.strip()][-lines:]
    return "; ".join(tail)[:300] or "no output"


#: How much of a failed command's stderr a GateError keeps, from its start and from its end.
STDERR_HEAD = 400
STDERR_TAIL = 400


def stderr_excerpt(text: str, secret_values: list[str] | None = None) -> str:
    """A failed command's stderr for a GateError (glue#783). Scrubbed as `scrubbed_tail` scrubs, and
    before anything is cut, so no secret survives in part. A line that repeats is said once, at its
    first place, with its count; what is left is kept whole when short, else its head and its tail
    with the cut stated. The tail alone (`[-300:]`) was four copies of Compose's "didn't complete
    successfully" sentence, and the cause printed before them was cut off by construction."""
    for value in secret_values or ():
        if value:
            text = text.replace(value, "<redacted>")
    text = MAINT_SECRET.sub("<redacted>", text)
    counts: dict[str, int] = {}
    for line in (ln.strip() for ln in text.splitlines()):
        if line:
            counts[line] = counts.get(line, 0) + 1
    said = "; ".join(line if n == 1 else f"{line} [x{n}]" for line, n in counts.items())
    if len(said) <= STDERR_HEAD + STDERR_TAIL:
        return said or "no output"
    cut = len(said) - STDERR_HEAD - STDERR_TAIL
    return f"{said[:STDERR_HEAD]} ...[{cut} characters cut]... {said[-STDERR_TAIL:]}"


def stand_in(tool: str, root: str, pg_image: str, project: str, control: str) -> str:
    """pg_dump, pg_restore or psql from the stack's own Postgres image (oaf-api#350's shims): the
    password on stdin, so never on an argv or in the container's recorded configuration."""
    script = (
        "#!/bin/sh\n"
        "set -eu\n"
        # The password is the first line in; the tool's own stdin follows it (psql reads SQL there).
        f"{{ printf '%s\\n' \"${{PGPASSWORD-}}\"; cat; }} | docker run --rm -i --network host --label {LABEL}={project} "
        f'--user "$(id -u):$(id -g)" -v {shlex.quote(root)}:{shlex.quote(root)} '
        "-e PGHOST -e PGPORT -e PGUSER -e PGDATABASE -e PGSERVICEFILE -e PGPASSFILE "
        f"--entrypoint sh {shlex.quote(pg_image)} "
        '-c \'IFS= read -r PGPASSWORD; export PGPASSWORD; exec "$0" "$@"\' '
        f'{tool} "$@"\n'
    )
    if tool == "pg_dump" and control == "corrupt-dump":
        # The planted break: the archive is cut to its first 4 KiB after pg_dump wrote it.
        script += ('for a in "$@"; do case "$a" in --file=*) f="${a#--file=}"; '
                   'head -c 4096 "$f" > "$f.cut" && mv "$f.cut" "$f";; esac; done\n')
    return script


# ------------------------------------------------------------------------------- docker side


def run(argv: list[str], *, timeout: float = 300, env: dict | None = None, stdin=None,
        check: bool = False) -> subprocess.CompletedProcess[str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env,
                              stdin=stdin if stdin is not None else subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        raise GateError(f"{' '.join(argv[:3])} ran past {timeout:g}s") from None
    except OSError as exc:
        raise GateError(f"{argv[0]} could not be run: {exc.strerror}") from None
    if check and done.returncode != 0:
        raise GateError(f"{' '.join(argv[:4])} exited {done.returncode}: {stderr_excerpt(done.stderr)}")
    return done


def project_objects(project: str) -> list[str] | None:
    found: list[str] = []
    for label in (f"com.docker.compose.project={project}", f"{LABEL}={project}"):
        for what in (["ps", "-a"], ["volume", "ls"], ["network", "ls"]):
            try:
                done = run(["docker", *what, "-q", "--filter", f"label={label}"], timeout=60)
            except GateError:
                return None
            if done.returncode != 0:
                return None
            found += [f"{what[0]} {x}" for x in done.stdout.split()]
    return sorted(set(found))


class Stack:
    """One throwaway stack of a compose file, and everything this run makes around it."""

    def __init__(self, compose: Path, project: str, control: str) -> None:
        self.compose, self.project, self.control = compose, project, control
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("OAF_", "PG"))}
        self.private: Path | None = None
        self.networks: list[str] = []
        self.secret_values: list[str] = []
        #: Set once the project is known to be new: nothing is torn down before that, so a refused
        #: name (a kept stack) is never touched.
        self.owned = False
        #: The maintenance override, while it is applied (and kept for the teardown's `down`).
        self.override: Path | None = None
        #: Other compose files run on this project (the new release's, for an upgrade). Each is
        #: torn down too: it may declare a volume or network the previous release's file does not.
        self.other_composes: list[Path] = []
        #: The previous release's tree and its kept first-run directory (upgrade only).
        self.prev_tree: Path | None = None
        #: The new release's file, once a network move (glue#329) started the database from it.
        #: Every later command that starts the database uses it: one from the previous file would
        #: change the network back with the database on it, and Compose reconnects a running
        #: container to a recreated network without its service name, so nothing reaches it.
        self.db_compose: Path | None = None
        self.keep_dir: Path | None = None

    def dc(self, *args: str, timeout: float = 300, override: bool = False,
           db: bool = False) -> subprocess.CompletedProcess[str]:
        files = ["-f", str(self.db_compose if db and self.db_compose is not None else self.compose)]
        if override and self.override is not None:
            files += ["-f", str(self.override)]
        return run(["docker", "compose", "-p", self.project, *files, *args], timeout=timeout, env=self.env)

    def _pick_subnets(self) -> None:
        done = run(["bash", "-c", '. scripts/lib/subnets.sh && pick_subnets && '
                    'printf "%s %s %s %s %s\\n" "$OAF_INTERNAL_SUBNET" "$OAF_EDGE_SUBNET" '
                    '"$OAF_RUNNER_ADDRESS" "$OAF_BROKER_ADDRESS" "$OAF_INTERNAL_IP_RANGE"'], timeout=60)
        parts = done.stdout.split()
        if done.returncode != 0 or len(parts) != 5:
            raise GateError("could not pick free subnets inside 172.28.0.0/16")
        for k, v in zip(("OAF_INTERNAL_SUBNET", "OAF_EDGE_SUBNET", "OAF_RUNNER_ADDRESS", "OAF_BROKER_ADDRESS",
                         "OAF_INTERNAL_IP_RANGE"), parts):
            self.env[k] = v

    def up(self) -> dict:
        # The name first, so a refused one never reaches docker at all; then whether it is new.
        ok, why = eval_project(self.project, [])
        if ok:
            ok, why = eval_project(self.project, project_objects(self.project))
        if not ok:
            raise GateError(why)
        self.owned = True
        record_created(self.project)
        # The runner reads the engine socket's group from the socket at start
        # (OpenAgenticFramework#518), so nothing here sets it, and a caller's value is dropped.
        self.env.pop("OAF_DOCKER_GID", None)
        self.env["OAF_BIND_ADDR"] = "127.0.0.1"
        self._pick_subnets()
        cfg = self.dc("config", "--format", "json", timeout=120)
        if cfg.returncode != 0:
            raise GateError(f"compose config: {stderr_excerpt(cfg.stderr, self.secret_values)}")
        config = json.loads(cfg.stdout)
        steps = one_shots(config)
        if not steps:
            raise GateError("the compose file has no one-shot steps to bring up")
        for attempt in range(1, UP_ATTEMPTS + 1):
            done = self.dc("up", "-d", *steps, timeout=UP_TIMEOUT_S)
            if done.returncode == 0:
                break
            clash = re.search(r"pool overlaps|overlaps with other|address already in use", done.stderr, re.I)
            if not clash or attempt == UP_ATTEMPTS:
                raise GateError(f"compose up: {stderr_excerpt(done.stderr, self.secret_values)}")
            self.dc("down", "-v", "--remove-orphans", timeout=120)
            self._pick_subnets()
        self._wait_one_shots(steps)
        self.config = json.loads(self.dc("config", "--format", "json", timeout=120).stdout)
        self.networks = [str(b.get("name") or k) for k, b in (self.config.get("networks") or {}).items()]
        self.networks.append(f"{self.project}_{MAINT_NETWORK}")
        return self.config

    def finish_previous_setup(self, prev_ref: str) -> tuple[dict, dict[str, str], str]:
        """The previous release, set up to Home by its own first-run E2E and left running.

        Returns the resolved compose config, the admin's sign-in and the backup passphrase. The
        E2E's OAF_FIRSTRUN_KEEP refuses under CI because a kept stack outlives the job; here this
        run owns the project (recorded before anything starts) and tears it down on every exit
        path, so CI is unset for that one process only.
        """
        ok, why = eval_project(self.project, [])
        if ok:
            ok, why = eval_project(self.project, project_objects(self.project))
        if not ok:
            raise GateError(why)
        self.owned = True
        record_created(self.project)
        self.keep_dir = Path.home() / ".oaf-firstrun" / self.project
        if self.keep_dir.exists():
            raise GateError(f"{self.keep_dir} already exists: refused")
        self.prev_tree = Path(tempfile.mkdtemp(prefix="oaf-gate-prev-"))
        archive = subprocess.run(["git", "-C", str(ROOT), "archive", prev_ref], capture_output=True,
                                 timeout=120, check=False)
        if archive.returncode != 0:
            raise GateError(f"git archive {prev_ref} failed")
        subprocess.run(["tar", "-x", "-C", str(self.prev_tree)], input=archive.stdout, timeout=120,
                       check=True)
        env = previous_first_run_env(self.prev_tree, dict(os.environ), self.project)
        try:
            done = subprocess.run(["bash", "scripts/first_run.sh"], cwd=self.prev_tree, env=env,
                                  capture_output=True, text=True, timeout=FIRST_RUN_TIMEOUT_S,
                                  stdin=subprocess.DEVNULL, check=False)
        except subprocess.TimeoutExpired:
            raise GateError(f"the previous release's first run ran past {FIRST_RUN_TIMEOUT_S}s") from None
        if done.returncode != 0 or "first-run: PASS" not in done.stdout:
            raise GateError(f"the previous release's first run ({prev_ref}) exited {done.returncode}: "
                            f"{scrubbed_tail(done.stdout + done.stderr, self.secret_values, 3)}")
        try:
            settings = read_stack_env((self.keep_dir / "stack.env").read_text())
            admin = read_admin((self.keep_dir / "admin.txt").read_text())
            passphrase = first_run_passphrase(
                (self.prev_tree / "e2e" / "first_run" / "test_first_run.py").read_text())
        except OSError as exc:
            raise GateError(f"the kept first run left no {Path(exc.filename or '').name}") from None
        self.secret_values += [admin["password"], admin["otpauth"]]
        self.env.update(settings)
        self.compose = self.prev_tree / "compose.yaml"
        cfg = self.dc("config", "--format", "json", timeout=120)
        if cfg.returncode != 0:
            raise GateError(f"compose config: {stderr_excerpt(cfg.stderr, self.secret_values)}")
        self.config = json.loads(cfg.stdout)
        # The install's fixed addresses, as its own file resolves them, decide the range.
        supply_ip_range(self.env, fixed_addresses(self.config))
        self.networks = [str(b.get("name") or k) for k, b in (self.config.get("networks") or {}).items()]
        self.networks.append(f"{self.project}_{MAINT_NETWORK}")
        return self.config, admin, passphrase

    def _wait_one_shots(self, steps: list[str]) -> None:
        deadline, polls = time.monotonic() + ONE_SHOT_DEADLINE_S, 0
        while time.monotonic() < deadline and polls < ONE_SHOT_DEADLINE_S // 2:
            polls += 1
            done = self.dc("ps", "-a", "--format", "json", timeout=60)
            if done.returncode == 0:
                text = done.stdout.strip()
                rows = json.loads(text) if text.startswith("[") else [json.loads(ln) for ln in text.splitlines() if ln.strip()]
                state = {r.get("Service"): (r.get("State"), r.get("ExitCode")) for r in rows}
                bad = [s for s in steps if state.get(s, ("", 0))[0] == "exited" and state[s][1] != 0]
                if bad:
                    raise GateError(f"one-shot step(s) {', '.join(bad)} exited non-zero")
                if all(state.get(s, ("", 0))[0] == "exited" for s in steps):
                    return
            time.sleep(2)
        raise GateError(f"the one-shot steps did not all finish within {ONE_SHOT_DEADLINE_S}s")

    def run_new_bootstrap(self, compose: Path, api_image: str) -> None:
        """The new release's `bootstrap` service on this (previous release's) project, before
        `upgrade-check`, exactly as the operator runs it. Refused unless that file's bootstrap runs
        the very api image being gated, so the step is the release's own code."""
        self.other_composes.append(compose)  # recorded first: the teardown downs it on every path
        cfg = run(["docker", "compose", "-p", self.project, "-f", str(compose), "config", "--format", "json"],
                  timeout=120, env=self.env)
        if cfg.returncode != 0:
            raise GateError(f"the new release's compose config: {stderr_excerpt(cfg.stderr, self.secret_values)}")
        services = json.loads(cfg.stdout).get("services") or {}
        body = services.get(BOOTSTRAP_SERVICE)
        if not body:
            raise GateError(f"the new release's compose file has no {BOOTSTRAP_SERVICE} service")
        if str(body.get("image") or "") != api_image:
            raise GateError(f"the new release's {BOOTSTRAP_SERVICE} runs {str(body.get('image') or 'no image')[:120]}, "
                            "not the api image being gated")
        new_config = json.loads(cfg.stdout)
        clash = range_conflicts(new_config)
        if clash:
            raise GateError(f"the new release's file puts fixed addresses inside the range Docker hands "
                            f"out: {', '.join(clash)}; set OAF_INTERNAL_IP_RANGE to a range that holds none")
        self.move_networks(compose, new_config, sorted(body.get("depends_on") or {}))
        done = run(new_bootstrap_argv(self.project, compose), timeout=ONE_SHOT_DEADLINE_S, env=self.env)
        if done.returncode != 0:
            raise GateError(f"the new release's {BOOTSTRAP_SERVICE} on the previous install exited "
                            f"{done.returncode}: {scrubbed_tail(done.stderr or done.stdout, self.secret_values)}")

    def live_ipam(self, config: dict) -> dict[str, list[dict] | None]:
        """`docker network inspect`'s IPAM.Config for each network the file declares (None: absent)."""
        live: dict[str, list[dict] | None] = {}
        for key, body in (config.get("networks") or {}).items():
            name = str((body or {}).get("name") or key)
            done = run(["docker", "network", "inspect", "-f", "{{json .IPAM.Config}}", name], timeout=60)
            live[name] = (json.loads(done.stdout.strip() or "null") or []) if done.returncode == 0 else None
        return live

    def move_networks(self, compose: Path, config: dict, deps: list[str]) -> None:
        """Before the new file's bootstrap: when that file changes a network's address settings,
        take the install down (containers and networks; never a volume) and start only bootstrap's
        dependencies from the new file, so Compose recreates the network with nothing attached.
        From then on the database is started from the new file only (`db_compose`): the
        maintenance override is applied and removed with it, and `oaf-admin upgrade` starts the
        new release on a network that already has its settings, so no network is recreated
        beneath a running container.
        The documented step for the same case (docs/operations/upgrade-rollback.md, glue#329)."""
        moved = networks_to_move(config, self.live_ipam(config))
        if not moved:
            return
        done = self.dc("down", "--remove-orphans", timeout=UP_TIMEOUT_S)
        if done.returncode != 0:
            raise GateError(f"taking the previous install down to move {', '.join(moved)}: "
                            f"{stderr_excerpt(done.stderr, self.secret_values)}")
        done = run(["docker", "compose", "-p", self.project, "-f", str(compose), "up", "-d", "--no-deps",
                    "--wait", *deps], timeout=UP_TIMEOUT_S, env=self.env)
        if done.returncode != 0:
            raise GateError(f"starting {', '.join(deps)} from the new release's file on the moved "
                            f"{', '.join(moved)}: {stderr_excerpt(done.stderr, self.secret_values)}")
        self.db_compose = compose
        still = networks_to_move(config, self.live_ipam(config))
        if still:
            raise GateError(f"{', '.join(still)} still has the previous release's address settings")

    def maint_password(self) -> str:
        done = self.dc("logs", "--no-color", "--no-log-prefix", "bootstrap", timeout=60)
        value = parse_maint(done.stdout)
        self.secret_values.append(value)
        return value

    def _published(self, service: str) -> tuple[str, list[dict]]:
        cid = self.dc("ps", "-q", service, timeout=60).stdout.strip()
        if not cid:
            raise GateError(f"{service} is not running")
        out = run(["docker", "inspect", "-f", "{{.Name}}|{{json .NetworkSettings.Ports}}", cid],
                  timeout=60, check=True).stdout.strip()
        name, _, ports = out.partition("|")
        bound = [b for v in (json.loads(ports) or {}).values() for b in (v or [])]
        return name.lstrip("/"), bound

    def open_maintenance(self, service: str, container_port: str) -> tuple[str, int]:
        """Apply the maintenance override (ruling (c), oaf-api#134): recreate the database service
        published on 127.0.0.1 only, wait until it is healthy, and prove the binding is loopback."""
        assert self.private is not None
        nets = sorted(((self.config.get("services") or {}).get(service) or {}).get("networks") or {})
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.override = self.private / "maintenance.override.yaml"
        self.override.write_text(maintenance_override(service, nets, port, container_port))
        done = self.dc("up", "-d", "--no-deps", service, timeout=UP_TIMEOUT_S, override=True, db=True)
        if done.returncode != 0:
            raise GateError(f"the maintenance override did not apply: {stderr_excerpt(done.stderr, self.secret_values)}")
        self._wait_healthy(service)
        name, bound = self._published(service)
        if not bound or any(b.get("HostIp") != "127.0.0.1" for b in bound):
            raise GateError(f"{service} under the maintenance override is published as {bound}, not on 127.0.0.1 only")
        return name, port

    def close_maintenance(self, service: str) -> None:
        """Remove the override: the database service again as compose.yaml has it, publishing nothing."""
        done = self.dc("up", "-d", "--no-deps", service, timeout=UP_TIMEOUT_S, db=True)
        if done.returncode != 0:
            raise GateError(f"removing the maintenance override failed: {stderr_excerpt(done.stderr, self.secret_values)}")
        self._wait_healthy(service)
        _, bound = self._published(service)
        if bound:
            raise GateError(f"{service} still publishes {bound} after the maintenance override was removed")

    def _wait_healthy(self, service: str) -> None:
        for _ in range(60):
            cid = self.dc("ps", "-q", service, timeout=60).stdout.strip()
            if cid:
                health = run(["docker", "inspect", "-f", "{{.State.Health.Status}}", cid], timeout=60).stdout.strip()
                if health == "healthy":
                    return
            time.sleep(2)
        raise GateError(f"{service} did not become healthy within 120s")

    def make_private(self) -> Path:
        self.private = Path(tempfile.mkdtemp(prefix="oaf-gate-"))
        self.private.chmod(0o700)
        return self.private

    def teardown(self) -> list[str]:
        """Remove everything; return what is still there (empty when clean)."""
        if not self.owned:
            return []
        for label in (f"{LABEL}={self.project}",):
            ids = run(["docker", "ps", "-aq", "--filter", f"label={label}"], timeout=60).stdout.split()
            if ids:
                run(["docker", "rm", "-f", *ids], timeout=120)
        for net in self.networks:
            ids = run(["docker", "ps", "-aq", "--filter", f"network={net}"], timeout=60).stdout.split()
            ours = []
            for cid in ids:
                proj = run(["docker", "inspect", "-f", '{{index .Config.Labels "com.docker.compose.project"}}', cid],
                           timeout=60).stdout.strip()
                if proj in ("", self.project):
                    ours.append(cid)
            if ours:
                run(["docker", "rm", "-f", *ours], timeout=120)
        self.dc("down", "-v", "--remove-orphans", timeout=180, override=True)
        for other in self.other_composes:
            run(["docker", "compose", "-p", self.project, "-f", str(other), "down", "-v", "--remove-orphans"],
                timeout=180, env=self.env)
        # Any network still labelled with this project: the previous release's first run adds
        # networks of its own overlay (its provider stub's), which no compose file above names.
        for net in run(["docker", "network", "ls", "-q", "--filter",
                        f"label=com.docker.compose.project={self.project}"], timeout=60).stdout.split():
            run(["docker", "network", "rm", net], timeout=60)
        # The maintenance network by name as well: if the override file is gone or never applied,
        # `down` with compose.yaml alone does not know it.
        maint_net = f"{self.project}_{MAINT_NETWORK}"
        if run(["docker", "network", "ls", "-q", "--filter", f"name=^{maint_net}$"], timeout=60).stdout.strip():
            run(["docker", "network", "rm", maint_net], timeout=60)
        left: list[str] = []
        for extra in (self.prev_tree, self.keep_dir):
            if extra is not None:
                shutil.rmtree(extra, ignore_errors=True)
                if extra.exists():
                    left.append(f"directory {extra}")
        if self.private is not None:
            shutil.rmtree(self.private, ignore_errors=True)
            if self.private.exists():
                left.append(f"directory {self.private}")
        objects = project_objects(self.project)
        if objects is None:
            left.append("docker could not be asked what is left")
        else:
            left += objects
        return left


def copy_operator_files(stack: Stack, layout: dict[str, str], root: Path) -> None:
    """The master-key volume, M3's service password and M18's object volume, by a one-shot
    READ-ONLY helper, into the run's private directory, owned by the operator's uid. Taken once,
    for exactly one command. The objects are what `oaf-admin backup` copies into the set and the
    drill restores and decrypts (oaf-api#400); a release with no object volume gets an empty
    store, which is what its own commands would see."""
    uid, gid = os.getuid(), os.getgid()
    files = ["-v", f"{layout['files_volume']}:/src/files:ro"] if layout.get("files_volume") else []
    run(["docker", "run", "--rm", "--network", "none", "--label", f"{LABEL}={stack.project}",
         "-v", f"{layout['keys_volume']}:/src/keys:ro", "-v", f"{layout['secrets_volume']}:/src/secrets:ro",
         *files, "-v", f"{root}:{root}", "--entrypoint", "sh", layout["db_image"], "-c",
         'set -eu; umask 077; mkdir "$1/keys" "$1/files"; cp -a /src/keys/. "$1/keys/"; '
         'if [ -d /src/files ]; then cp -a /src/files/. "$1/files/"; fi; '
         'cat "/src/secrets/$2" > "$1/vault-service.password"; '
         'chown -R "$3" "$1/keys" "$1/files" "$1/vault-service.password"; chmod 0700 "$1/keys" "$1/files"',
         "sh", str(root), layout["vault_pw_sub"], f"{uid}:{gid}"], timeout=120, check=True)


def seed_vault(stack: Stack, layout: dict[str, str], image: str, passphrase: str) -> str:
    env = dict(stack.env, OAF_GATE_PASSPHRASE=passphrase)
    mounts = []
    for vol, sub, dst in ((layout["admin_volume"], layout["admin_sub"], "admin.password"),
                          (layout["secrets_volume"], "oaf_app.password", "oaf_app.password"),
                          (layout["secrets_volume"], layout["vault_pw_sub"], "oaf_vault_service.password")):
        mounts += ["--mount", f"type=volume,src={vol},dst=/run/oaf/gate/{dst},volume-subpath={sub},readonly"]
    with SEED.open() as script:
        done = run(["docker", "run", "--rm", "-i", "--label", f"{LABEL}={stack.project}",
                    "--network", layout["network"], "--user", "0:0", *mounts,
                    "--mount", f"type=volume,src={layout['keys_volume']},dst=/run/oaf/master-keys",
                    "-e", "OAF_MASTER_KEY_DIR=/run/oaf/master-keys", "-e", "OAF_GATE_PASSPHRASE",
                    "-e", f"OAF_DATABASE_HOST={layout['db_service']}", "-e", f"OAF_DATABASE_PORT={layout['db_port']}",
                    "-e", f"OAF_DATABASE_NAME={layout['db_name']}",
                    image, "python", "-I", "-"], timeout=300, env=env, stdin=script)
    line = next((ln for ln in done.stdout.splitlines() if ln.startswith("seeded ")), "")
    if done.returncode != 0 or not line:
        tail = done.stderr.strip().splitlines()[-1:] or ["no output"]
        raise GateError(f"seeding the first master key with {image.split('@')[0]} failed: {tail[0][:300]}")
    return line.split()[1]


def docker_cli() -> str:
    found = shutil.which("docker")
    if not found:
        raise GateError("docker CLI not found")
    return os.path.realpath(found)


def image_path(image: str) -> str:
    done = run(["docker", "image", "inspect", "-f", "{{range .Config.Env}}{{println .}}{{end}}", image],
               timeout=120, check=True)
    for line in done.stdout.splitlines():
        if line.startswith("PATH="):
            return line[5:]
    return "/usr/local/bin:/usr/bin:/bin"


def compose_plugin() -> str:
    """The host's `docker compose` plugin binary, for `oaf-admin upgrade`, which drives the install
    through `docker compose` on the operator's side."""
    done = run(["docker", "info", "--format",
                '{{range .ClientInfo.Plugins}}{{if eq .Name "compose"}}{{.Path}}{{end}}{{end}}'], timeout=60)
    path = done.stdout.strip()
    if done.returncode != 0 or not path or not os.path.exists(path):
        raise GateError("the docker compose plugin was not found on this host")
    return os.path.realpath(path)


def oaf_admin(stack: Stack, layout: dict[str, str], image: str, root: Path, port: int, maint: str,
              passphrase: str, argv: list[str], compose_env: dict[str, str] | None = None
              ) -> subprocess.CompletedProcess[str]:
    """oaf-admin of the pinned api image as the operator runs it: credentials as environment
    variables of this one container, by name; nothing inherited from the gate's own environment.

    ``compose_env`` is for a command that drives the install through `docker compose`
    (`upgrade`): the install's own settings (ports, subnets, the socket's group), passed by name,
    and the host's compose plugin mounted read-only beside the docker CLI."""
    bindir = root / "bin"
    bindir.mkdir(mode=0o700, exist_ok=True)
    (root / "tmp").mkdir(mode=0o700, exist_ok=True)
    for tool in ("pg_dump", "pg_restore", "psql"):
        path = bindir / tool
        path.write_text(stand_in(tool, str(root), layout["db_image"], stack.project, stack.control))
        path.chmod(0o755)
    # The database through the maintenance override's loopback publish, as the operator reaches it.
    maint_url = f"postgresql://oaf_maint:{quote(maint, safe='')}@127.0.0.1:{port}/{layout['db_name']}"
    stack.secret_values += [maint_url, passphrase]
    env = dict(stack.env, OAF_MAINT_URL=maint_url, OAF_BACKUP_PASSPHRASE=passphrase)
    extra: list[str] = []
    for name, value in (compose_env or {}).items():
        env[name] = value
        extra += ["-e", name]
    if compose_env is not None:
        extra += ["-v", f"{compose_plugin()}:/usr/local/lib/docker/cli-plugins/docker-compose:ro"]
    sock = "/var/run/docker.sock"
    return run(["docker", "run", "--rm", "--label", f"{LABEL}={stack.project}", "--network", "host",
                "--user", f"{os.getuid()}:{os.getgid()}", "--group-add", str(os.stat(sock).st_gid),
                "-v", f"{sock}:{sock}", "-v", f"{docker_cli()}:/usr/local/bin/docker:ro", "-v", f"{root}:{root}",
                # TMPDIR in the private directory: restore hands pg_restore list files it writes
                # there, and the stand-ins see only that directory.
                "-e", f"HOME={root}", "-e", f"TMPDIR={root}/tmp", "-e", f"PATH={bindir}:{image_path(image)}",
                "-e", "OAF_MAINT_URL", "-e", "OAF_BACKUP_PASSPHRASE",
                "-e", "OAF_DATABASE_HOST=127.0.0.1", "-e", f"OAF_DATABASE_PORT={port}",
                "-e", f"OAF_DATABASE_NAME={layout['db_name']}",
                "-e", f"OAF_VAULT_SERVICE_PASSWORD_FILE={root}/vault-service.password",
                "-e", f"OAF_MASTER_KEY_DIR={root}/keys",
                "-e", f"OAF_FILES_DIR={root}/files", *extra,
                "--entrypoint", "oaf-admin", image, *argv, "--no-prompt"],
               timeout=COMMAND_TIMEOUT_S, env=env)


class Api:
    """The install's public API on its published loopback port, as the previous admin."""

    def __init__(self, port: str, ui_port: str) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.origin = f"http://localhost:{ui_port}"
        self.bearer: str | None = None
        # The TOTP period this client last presented. The server refuses a period's code a second
        # time (a replay, counted as a wrong code; five lock the user's codes for 15 minutes), so
        # every later sign-in through this client waits for a later period.
        self.spent_step: int | None = None
        self.clock, self.sleep = time.time, time.sleep

    def call(self, method: str, path: str, body: object | None = None,
             headers: dict[str, str] | None = None, auth: bool = True) -> tuple[int, dict]:
        import urllib.error
        import urllib.request
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if auth and self.bearer:
            req.add_header("Authorization", f"Bearer {self.bearer}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            return 0, {"error": {"code": f"unreachable ({type(exc).__name__})"}}
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {}
        return status, parsed if isinstance(parsed, dict) else {"body": parsed}

    @staticmethod
    def code(body: dict) -> str:
        err = body.get("error") if isinstance(body, dict) else None
        return str(err.get("code")) if isinstance(err, dict) else ""

    def sign_in(self, admin: dict[str, str]) -> None:
        """Password, then the second factor: the sign-in routes' own CSRF half (`X-OAF-Auth`)."""
        hdr = {"Origin": self.origin, "X-OAF-Auth": "1"}
        status, first = self.call("POST", "/v1/auth/login/password",
                                  {"email": admin["email"], "password": admin["password"]}, hdr, auth=False)
        if status >= 300:
            raise GateError(f"the previous admin's sign-in after the upgrade: {status} {self.code(first)}")
        if "access_token" not in first:
            code, step = from_uri(admin["otpauth"]).fresh_step(clock=self.clock, sleep=self.sleep,
                                                               after=self.spent_step)
            # Presented is spent, admitted or not: a code the server took but whose answer was
            # lost is not presented again either.
            self.spent_step = step
            status, first = self.call("POST", "/v1/auth/login/second-factor",
                                      {"attempt_id": first.get("attempt_id"), "code": code}, hdr, auth=False)
            if status >= 300 or "access_token" not in first:
                raise GateError(f"the previous admin's second factor after the upgrade: {status} {self.code(first)}")
        self.bearer = first["access_token"]


def webhook_after_upgrade(stack: Stack, admin: dict[str, str]) -> str:
    """A header-key webhook trigger on the diagnostic target, fired into a run that succeeds."""
    api = Api(stack.env.get("OAF_API_PORT", ""), stack.env.get("OAF_UI_PORT", ""))
    hdr = {"Origin": api.origin}
    deadline = time.monotonic() + AFTER_UPGRADE_DEADLINE_S
    status, created, last = 0, {}, "not tried"
    while time.monotonic() < deadline:
        try:
            api.sign_in(admin)
        except GateError as exc:
            last = str(exc)
            time.sleep(3)
            continue
        status, created = api.call("POST", "/v1/triggers",
                                   {"target": DIAGNOSTIC_TARGET, "webhook": {"auth_mode": "header_key"}}, hdr)
        if status == 201:
            break
        # 503 while `triggers` or its token registration settles; any other refusal is final.
        last = f"POST /v1/triggers: {status} {api.code(created)}"
        if status not in (0, 502, 503, 504):
            raise GateError(last)
        time.sleep(3)
    if status != 201:
        raise GateError(f"the trigger API did not answer within {AFTER_UPGRADE_DEADLINE_S}s: {last}")
    key = str(created.get("secret") or "")
    trigger = created.get("trigger") or {}
    path = urlsplit_path(str(trigger.get("url") or ""))
    if not key or not path.startswith("/v1/hooks/"):
        raise GateError("the created webhook trigger shows no key or no /v1/hooks/<token> address")
    stack.secret_values += [key, path.rsplit("/", 1)[-1]]
    status, wrong = api.call("POST", path, {"case": "wrong key"}, {HOOK_KEY_HEADER: key[::-1]}, auth=False)
    if (status, api.code(wrong)) != (401, "webhook.unauthenticated"):
        raise GateError(f"a wrong header key was answered {status} {api.code(wrong)}, not 401")
    status, accepted = api.call("POST", path, {"smoke": "after the upgrade"}, {HOOK_KEY_HEADER: key},
                                auth=False)
    run_id = str(accepted.get("run_id") or "")
    if status != 202 or not run_id:
        raise GateError(f"POST /v1/hooks/<token> with the key: {status} {api.code(accepted)}")
    end = time.monotonic() + RUN_DEADLINE_S
    state = ""
    while time.monotonic() < end:
        status, run_view = api.call("GET", f"/v1/runs/{run_id}", headers=hdr)
        state = str(run_view.get("status") or f"unreadable ({status} {api.code(run_view)})")
        if state in ("succeeded", "failed", "cancelled", "timed_out"):
            break
        time.sleep(1)
    if state != "succeeded":
        raise GateError(f"the webhook's run {run_id} ended {state or 'nowhere'} "
                        f"(error {str(run_view.get('error'))[:200]})")
    return f"header-key webhook trigger {trigger.get('id')} started run {run_id}, which succeeded"


def urlsplit_path(url: str) -> str:
    from urllib.parse import urlsplit
    return urlsplit(url).path


#: Which release of secret assignments a database holds (OpenAgenticFramework#671, M05 item 9), read
#: from the schema itself: 0 when ``m05_tools.connections`` has no ``assignment_required`` column
#: (before release 1, oaf-api#698), 1 while release 1's CHECK still keeps every row unrestricted, 2
#: once release 2 (oaf-api#710) has dropped it. A database without ``m05_tools.connections`` answers
#: ``missing``: the release cannot be read there, and that is a FAIL, never "before release 1".
ASSIGNMENTS_PROBE = (
    "SELECT CASE WHEN to_regclass('m05_tools.connections') IS NULL THEN 'missing' "
    "WHEN NOT EXISTS (SELECT 1 FROM information_schema.columns "
    "WHERE table_schema = 'm05_tools' AND table_name = 'connections' "
    "AND column_name = 'assignment_required') THEN '0' "
    "WHEN EXISTS (SELECT 1 FROM pg_constraint "
    "WHERE conrelid = to_regclass('m05_tools.connections') "
    "AND conname = 'connections_no_assignment_required_in_release_1') THEN '1' ELSE '2' END"
)
ASSIGNMENT_RELEASES = {0: "before release 1", 1: "release 1", 2: "release 2"}


def assignments_release(answer: str) -> int:
    """The probe's one line, or a GateError: anything but 0, 1 or 2 is not an answer, and a
    database without ``m05_tools.connections`` is one whose release cannot be read."""
    value = answer.strip()
    if value == "missing":
        raise GateError("cannot read the secret assignments release: m05_tools.connections does not exist")
    if value not in ("0", "1", "2"):
        raise GateError(f"the secret assignments probe answered {value[:40]!r}, not 0, 1 or 2")
    return int(value)


def assignments_crossed(before: int, after: int) -> str:
    """What the upgrade crossed in secret assignments (M05 item 9: "the release gate's upgrade check
    names both"), as read from the two schemas and nothing more: whether the API containers were
    stopped is the operator's step (the upgrade page), not something this line observed. An upgrade
    that lands on an earlier release than it started from is a FAIL."""
    if after < before:
        raise GateError(
            f"secret assignments went back from {ASSIGNMENT_RELEASES[before]} to {ASSIGNMENT_RELEASES[after]}"
        )
    return f"secret assignments schema {ASSIGNMENT_RELEASES[before]} -> {ASSIGNMENT_RELEASES[after]}"


def probe_assignments(stack: Stack, db_service: str) -> int:
    """The release of secret assignments the stack's database holds, asked of its Postgres over the
    container's own socket as the superuser (the image trusts a local socket)."""
    done = stack.dc("exec", "-T", db_service, "psql", "-U", "postgres", "-d", "oaf", "-Atc",
                    ASSIGNMENTS_PROBE, timeout=60)
    if done.returncode != 0:
        raise GateError(f"the secret assignments probe: {stderr_excerpt(done.stderr, stack.secret_values)}")
    return assignments_release(done.stdout)


def failed_one_shot_logs(stack: Stack, lines: int = 40) -> dict[str, str]:
    """The end of each service's log whose container exited non-zero, every known secret redacted.

    Read before the teardown, which removes the containers and their logs with them: a FAIL line
    that says only "migrate-api didn't complete successfully" (release gate run 47304022939) names
    the step and none of its cause."""
    done = stack.dc("ps", "-a", "--format", "json", timeout=60, override=True)
    if done.returncode != 0:
        return {}
    text = done.stdout.strip()
    try:
        rows = json.loads(text) if text.startswith("[") else [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    except ValueError:
        return {}
    failed = sorted({str(r.get("Service")) for r in rows
                     if r.get("State") == "exited" and r.get("ExitCode") not in (0, None)})
    out = {}
    for name in failed:
        logs = stack.dc("logs", "--no-color", "--no-log-prefix", "--tail", str(lines), name,
                        timeout=60, override=True)
        text = logs.stdout + logs.stderr
        for value in stack.secret_values:
            if value:
                text = text.replace(value, "<redacted>")
        text = MAINT_SECRET.sub("<redacted>", text)
        out[name] = "; ".join(ln.strip() for ln in text.splitlines() if ln.strip()) or "no output"
    return out


def upgrade_and_start(stack: Stack, layout: dict[str, str], ns: argparse.Namespace, root: Path,
                      port: int, maint: str, passphrase: str) -> subprocess.CompletedProcess[str]:
    """`oaf-admin upgrade`: stop, back up, start THIS release, register its new tokens.

    The compose files go into the private directory, the one host path the operator's container
    sees; the maintenance override is named on both sides so the database keeps its loopback
    publish while the command still needs it. The new release's images are pulled first on the
    host, which holds the registry login the operator's container does not."""
    prev_copy, new_copy = root / "previous.compose.yaml", root / "new.compose.yaml"
    shutil.copyfile(stack.compose, prev_copy)
    shutil.copyfile(ns.new_compose, new_copy)
    assert stack.override is not None
    new_cfg = run(["docker", "compose", "-p", stack.project, "-f", str(new_copy), "config", "--format", "json"],
                  timeout=120, env=stack.env)
    if new_cfg.returncode != 0:
        raise GateError(f"the new release's compose config: {stderr_excerpt(new_cfg.stderr, stack.secret_values)}")
    config = json.loads(new_cfg.stdout)
    for image in sorted({str((b or {}).get("image") or "") for b in (config.get("services") or {}).values()} - {""}):
        if run(["docker", "image", "inspect", image], timeout=60).returncode == 0:
            continue
        pulled = run(["docker", "pull", "-q", image], timeout=UP_TIMEOUT_S * 2, env=stack.env)
        if pulled.returncode != 0:
            raise GateError(f"pulling {image.split('@')[0]}: {stderr_excerpt(pulled.stderr, stack.secret_values)}")
    compose_env = {k: v for k, v in stack.env.items() if k.startswith("OAF_")}
    args = ["upgrade", "--to", ns.to, "--out", f"{root}/upgrade-run", "--project", stack.project,
            "--compose", str(prev_copy), "--compose", str(stack.override),
            "--to-compose", str(new_copy), "--to-compose", str(stack.override)]
    for name in non_api_services(config, ns.api_image, layout["db_service"]):
        args += ["--non-api-service", name]
    done = oaf_admin(stack, layout, ns.api_image, root, port, maint, passphrase, args, compose_env)
    # From here the install is the new release, whatever the outcome: later compose commands
    # (removing the override, the teardown) read its file.
    stack.compose = new_copy
    return done


# ------------------------------------------------------------------------------------- main


def _interrupt(signum, _frame):
    raise Interrupted(signal.Signals(signum).name)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gate_admin.py")
    sub = p.add_subparsers(dest="mode", required=True)
    d = sub.add_parser("drill")
    d.add_argument("--compose", type=Path, required=True)
    u = sub.add_parser("upgrade")
    u.add_argument("--prev-compose", type=Path, required=True)
    u.add_argument("--prev-ref", required=True)
    u.add_argument("--to", required=True)
    u.add_argument("--commit", default=None,
                   help="the api piece's commit, required when --to is an untagged build (X.Y.Z+<sha>)")
    u.add_argument("--new-compose", type=Path, required=True,
                   help="this release's compose file, whose bootstrap service runs on the previous install first")
    pr = sub.add_parser("prev-release", help="print the previous release: the newest release tag before HEAD "
                        "pinning an earlier oaf-api than CURRENT_API, else (no tag) the newest commit on main "
                        "that did, or why there is none")
    pr.add_argument("current_api")
    er = sub.add_parser("earlier", help="exit 0 when REF's release.yaml pins an oaf-api version before CURRENT_API")
    er.add_argument("ref")
    er.add_argument("current_api")
    for s in (d, u):
        s.add_argument("--api-image", required=True)
        s.add_argument("--project", required=True)
    ns = p.parse_args(argv)
    if ns.mode == "earlier":
        theirs = api_version_at(ns.ref)
        if theirs is None:
            print(f"{ns.ref} has no readable release.yaml")
            return 1
        if previous_pin([(ns.ref, theirs)], ns.current_api) is None:
            print(f"{ns.ref} pins oaf-api {theirs}, not one before {ns.current_api}")
            return 1
        print(theirs)
        return 0
    if ns.mode == "prev-release":
        # Exit 0 with the ref on stdout, or exit 1 with why there is none.
        head = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], timeout=60, check=True).stdout.strip()
        tags = release_tags(head)
        if tags:
            found = previous_pin([(t, api_version_at(t)) for t in tags], ns.current_api)
            if not found:
                print(f"no release tag before HEAD pins an oaf-api version earlier than {ns.current_api} "
                      f"(newest: {tags[0]})")
                return 1
            print(found)
            return 0
        ref = main_ref()
        if ref is None:
            print("neither origin/main nor main exists in this checkout")
            return 1
        commits = run(["git", "-C", str(ROOT), "log", "--first-parent", f"-n{PIN_HISTORY_LIMIT}", "--format=%H",
                       ref, "--", "release.yaml"], timeout=60, check=True).stdout.split()
        history = [(c, api_version_at(c)) for c in commits]
        found = previous_pin(history, ns.current_api, head)
        if not found:
            print(f"no commit on {ref} pins an oaf-api version earlier than {ns.current_api} "
                  f"({len(commits)} commit(s) of release.yaml read)")
            return 1
        print(found)
        return 0
    os.chdir(ROOT)
    control = os.environ.get("OAF_GATE_CONTROL", "")
    if ns.mode == "drill":
        label, compose, success = "restore drill", ns.compose, "restore drill passed"
    else:
        try:
            ns.to = upgrade_to(ns.to, ns.api_image, ns.commit)
        except GateError as exc:
            print(f"FAIL upgrade from the previous release ({ns.prev_ref} to {ns.to}): {exc}")
            return 1
        label = f"upgrade from the previous release ({ns.prev_ref} to {ns.to})"
        compose, success = ns.prev_compose, f"upgrade check to {ns.to} passed"
        upgraded = f"upgraded to {ns.to}"
    if control and control not in CONTROLS:
        print(f"FAIL {label}: unknown OAF_GATE_CONTROL {control!r}")
        return 1
    signal.signal(signal.SIGTERM, _interrupt)
    signal.signal(signal.SIGINT, _interrupt)
    stack = Stack(compose, ns.project, control)
    outcome, line = "FAIL", f"{label}: did not finish"
    left: list[str] = []
    try:
        try:
            if ns.mode == "upgrade":
                # The previous release with setup finished by a person's path: its first master
                # key, sealed under the E2E's passphrase, made at setup step 3.
                config, admin, passphrase = stack.finish_previous_setup(ns.prev_ref)
                layout = vault_layout(config)
                maint = stack.maint_password()
                stack.secret_values.append(passphrase)
                assignments_before = probe_assignments(stack, layout["db_service"])
            else:
                layout = vault_layout(stack.up())
                maint = stack.maint_password()
                passphrase = secrets.token_urlsafe(24)
                stack.secret_values.append(passphrase)
                # The stack's own api image plants the state the drill backs up.
                seed_vault(stack, layout, layout["api_image"], passphrase)
            if ns.mode == "upgrade":
                # The operator's first step of an upgrade (oaf-api#364): the new release's bootstrap
                # on the running previous install, before upgrade-check, which refuses until it has
                # run. After the seed, so it meets an install with data; before the operator's files
                # are copied, so they are the install's state after it.
                stack.run_new_bootstrap(ns.new_compose, ns.api_image)
            root = stack.make_private()
            copy_operator_files(stack, layout, root)
            db_name, port = stack.open_maintenance(layout["db_service"], layout["db_port"])
            if ns.mode == "drill":
                args = ["restore-drill", "--out", f"{root}/drill"]
            else:
                args = ["upgrade-check", "--to", ns.to, "--image", ns.api_image, "--out", f"{root}/upgrade",
                        "--network", layout["network"], "--secrets-volume", layout["secrets_volume"],
                        "--db-host", layout["db_service"], "--db-port", layout["db_port"],
                        "--postgres-container", db_name]
            done = oaf_admin(stack, layout, ns.api_image, root, port, maint, passphrase, args)
            outcome, line = admin_outcome(label, done.returncode, done.stdout, done.stderr, success,
                                          stack.secret_values, control)
            if ns.mode == "upgrade" and outcome == "PASS":
                done = upgrade_and_start(stack, layout, ns, root, port, maint, passphrase)
                outcome, said = admin_outcome(label, done.returncode, done.stdout, done.stderr, upgraded,
                                              stack.secret_values, control)
                if outcome == "PASS":
                    fired = webhook_after_upgrade(stack, admin)
                    crossed = assignments_crossed(
                        assignments_before, probe_assignments(stack, layout["db_service"])
                    )
                    line = f"{line}; {said.removeprefix(label).strip(' ()')}; {fired}; {crossed}"
                else:
                    line = said
                    # Printed whole to the gate's log; the FAIL line stays one line.
                    for name, tail in failed_one_shot_logs(stack).items():
                        print(f"gate-admin: upgrade: {name} exited non-zero; the end of its log: {tail}",
                              flush=True)
            try:
                stack.close_maintenance(layout["db_service"])
            except GateError as exc:
                outcome, line = "FAIL", f"{line}; and {exc}"
        except GateError as exc:
            outcome, line = "FAIL", f"{label}: {exc}"
        except Interrupted as exc:
            outcome, line = "FAIL", f"{label}: interrupted by {exc}"
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            left = stack.teardown()
        except GateError as exc:
            left = [str(exc)]
    if left:
        outcome, line = "FAIL", f"{line}; and the teardown left {len(left)} thing(s): {', '.join(left[:3])}"
    print(f"{outcome} {line}")
    return 0 if outcome == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
