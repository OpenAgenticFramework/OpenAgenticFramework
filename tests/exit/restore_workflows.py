#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Phase 4 exit line 4: the restore drill with published workflows (glue#85, plan Task 9b).

Shown working, not described. On the host of a KEPT phase 4 install (stack A):

  1. on A, signed in as its admin: publish one workflow whose run needs no person
     (`trigger.webhook` header key, at once -> `agent.published` on the model stub), rotate its
     webhook key, fire it once and wait for `succeeded`; then note every published workflow (id,
     version) and every webhook trigger A holds;
  2. back A up with the install's own `oaf-admin backup`, and run `oaf-admin restore-drill` on it,
     in one maintenance session (docs/operations/backup-restore.md), closed again afterwards;
  3. restore that set onto a FRESH stack B (`<A>-restored`, the same compose files and profiles,
     new ports and subnets) exactly as "Restore onto a database-only install" says: `create`,
     `up -d bootstrap`, B's own new oaf_maint from bootstrap's log, an empty key directory and B's
     vault service password, `oaf-admin restore --from --project --compose` (which also runs B's
     first boot and registers B's own service tokens, oaf-api#593), the restored keys (and objects)
     copied onto B's volumes, the session closed, `up -d`;
  4. on B: sign in as A's admin, every workflow A had published is listed at the same version, every
     webhook trigger A had is there and enabled, a wrong key on the restored webhook is refused, and
     the SAME key fires the restored webhook into a run that ends `succeeded`.

The drill alone does not show the workflows run (it reports their tests as not run); step 4 does.

oaf-admin is the pinned api image's, from a one-shot container, through scripts/gate_admin.py's
operator harness (maintenance override, pg_dump/pg_restore stand-ins from the stack's own Postgres
image, a read-only copy of the key volume and vault password into a 0700 directory, oaf_maint from
bootstrap's output only, passed by name). A is never torn down or changed beyond the workflow, agent
and runs made here and its maintenance session (its Postgres container is recreated twice, as the
documented session does); B is always torn down with its volumes, on every path, SIGTERM included.

Run from the repository root:

    OAF_EXIT_KEEP_DIR=~/.oaf-firstrun/<A> OAF_EXIT_PROJECT=<A> python3 -I tests/exit/restore_workflows.py

  OAF_EXIT_KEEP_DIR   A's keep dir: admin.txt, stack.env, and compose.args (A's compose file
                      arguments, one per line). Without compose.args, the files are read from A's
                      own containers (compose's config_files label) with profiles e2e and
                      inbound-email.
  OAF_EXIT_PROJECT    A's compose project; B is `<A>-restored`, which must not exist yet.
  OAF_EXIT_BUDGET_S   the whole run's bound, default 1800.
  OAF_RESTORE_ADMIN_IMAGE  run the operator's oaf-admin from this image instead of the pinned api
                      image (a local build of a fix under test; printed; the stacks stay pinned)
  OAF_RESTORE_CONTROL a negative control, which can never PASS:
                        absent-workflow  B must also list a workflow id that was never on A
                        wrong-key        B's webhook is fired with a wrong key and must start a run

The last stdout line is `RESULT: PASS`, `RESULT: FAIL -- <why>` or `RESULT: NOT RUN -- <why>`; the
exit status is 0 for PASS only.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import gate_admin as g  # noqa: E402  (the release gate's operator harness)

A_PROJECT = re.compile(r"oaf-(firstrun|smoke)-[a-z0-9][a-z0-9-]*")
DEFAULT_PROFILES = ["--profile", "e2e", "--profile", "inbound-email"]
CONTROLS = ("absent-workflow", "wrong-key")
STUB_MODEL = "stub-1"
ENGINE = {"engine_id": "minimal", "version": "0.1.0"}
RUN_BOUND_S = 180
READY_BOUND_S = 420
TERMINAL = ("succeeded", "failed", "cancelled", "timed_out")
#: The platform's runner labels the boxes and networks it makes with the install (the project).
RUNNER_MANAGED = "org.openagenticframework.managed=oaf-runner"
RUNNER_INSTALL = "org.openagenticframework.install"


# Publish needs a completed passing test of the draft (M08 step 10b, OpenAgenticFramework#628), and
# the drill tests a restore, not the gate.
# So this publish says so and overrides, which M08 allows a caller under its own credential.
UNTESTED = {"override_failing_tests": {"reason": "restore drill: the graph is the fixture"}}


class NotRun(Exception):
    """A precondition of the line is missing: nothing was tried on B."""


def say(msg: str) -> None:
    print(f"restore-workflows: {msg}", flush=True)


# ----------------------------------------------------------------------------- the two stacks


class ComposeStack(g.Stack):
    """gate_admin's Stack over a list of compose arguments (files and profiles) instead of one file."""

    def __init__(self, args: list[str], project: str, env: dict[str, str]) -> None:
        super().__init__(Path("compose.yaml"), project, "")
        self.args = list(args)
        self.env = dict(env)

    def dc(self, *args: str, timeout: float = 300, override: bool = False,
           db: bool = False) -> subprocess.CompletedProcess[str]:
        files = list(self.args)
        if override and self.override is not None:
            files += ["-f", str(self.override)]
        return g.run(["docker", "compose", "-p", self.project, *files, *args], timeout=timeout, env=self.env)

    def resolve(self) -> dict:
        cfg = self.dc("config", "--format", "json", timeout=120)
        if cfg.returncode != 0:
            raise g.GateError(f"{self.project}: compose config: {cfg.stderr.strip()[-300:]}")
        self.config = json.loads(cfg.stdout)
        self.networks = [str(b.get("name") or k) for k, b in (self.config.get("networks") or {}).items()]
        self.networks.append(f"{self.project}_{g.MAINT_NETWORK}")
        return self.config

    def remove_maint_network(self) -> None:
        net = f"{self.project}_{g.MAINT_NETWORK}"
        if g.run(["docker", "network", "ls", "-q", "--filter", f"name=^{net}$"], timeout=60).stdout.strip():
            g.run(["docker", "network", "rm", net], timeout=60)


def docker_inspect(name: str) -> dict:
    done = g.run(["docker", "inspect", name], timeout=60)
    if done.returncode != 0:
        return {}
    try:
        return (json.loads(done.stdout) or [{}])[0]
    except ValueError:
        return {}


def a_container(project: str, service: str) -> dict:
    ids = g.run(["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}",
                 "--filter", f"label=com.docker.compose.service={service}"], timeout=60).stdout.split()
    return docker_inspect(ids[0]) if ids else {}


def compose_args_of(keep: Path, project: str) -> list[str]:
    """A's compose file arguments: compose.args, else what A's own containers were made from."""
    path = keep / "compose.args"
    if path.is_file():
        args = [ln.strip() for ln in path.read_text().splitlines() if ln.strip()]
        if args:
            return args
    body = a_container(project, "api")
    labels = (body.get("Config") or {}).get("Labels") or {}
    files = [f for f in str(labels.get("com.docker.compose.project.config_files") or "").split(",") if f]
    workdir = str(labels.get("com.docker.compose.project.working_dir") or "")
    if not files or not workdir:
        raise NotRun(f"no compose.args in {keep} and {project}'s api container names no compose files")
    args = ["--project-directory", workdir]
    for f in files:
        args += ["-f", f]
    return args + DEFAULT_PROFILES


def network_subnet(name: str) -> str:
    done = g.run(["docker", "network", "inspect", "-f", "{{range .IPAM.Config}}{{.Subnet}} {{end}}", name],
                 timeout=60)
    return (done.stdout.split() or [""])[0] if done.returncode == 0 else ""


def published_port(body: dict, container_port: str) -> str:
    ports = ((body.get("NetworkSettings") or {}).get("Ports") or {}).get(container_port) or []
    return str(ports[0].get("HostPort") or "") if ports else ""


def make_test_ca(addr: str) -> Path:
    """The Mattermost stub's TLS for B (its overlay needs it; A's went with A's first run): a CA for
    this run only and one certificate for the host's address, the way scripts/first_run.sh makes it."""
    t = Path(tempfile.mkdtemp(prefix="oaf-restore-tls-"))
    steps = [
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=oaf restore test CA",
         "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign",
         "-keyout", str(t / "ca.key"), "-out", str(t / "ca.pem")],
        ["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=mattermost-stub",
         "-keyout", str(t / "stub.key"), "-out", str(t / "stub.csr")],
    ]
    for argv in steps:
        g.run(argv, timeout=60, check=True)
    (t / "ext").write_text(f"subjectAltName=IP:{addr}\nextendedKeyUsage=serverAuth\n")
    g.run(["openssl", "x509", "-req", "-in", str(t / "stub.csr"), "-CA", str(t / "ca.pem"), "-CAkey", str(t / "ca.key"),
           "-CAcreateserial", "-days", "1", "-extfile", str(t / "ext"), "-out", str(t / "stub.pem")],
          timeout=60, check=True)
    for f in ("ca.key", "stub.csr", "ext", "ca.srl"):
        (t / f).unlink(missing_ok=True)
    t.chmod(0o755)
    for f in t.iterdir():
        f.chmod(0o644)
    return t


def env_of_a(keep: Path, project: str, tls: Path) -> dict[str, str]:
    """What A's compose files interpolate, as A was brought up: stack.env, plus what stack.env does
    not carry, read from A's own docker objects (the stub subnets, the SMTP port, the signed
    platform packages). Only A's database service is ever recreated from it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OAF_", "PG"))}
    env.update(g.read_stack_env((keep / "stack.env").read_text()))
    for var, net in (("OAF_FIRSTRUN_STUB_SUBNET", "provider-stub"), ("OAF_SLICE_STUB_SUBNET", "llm-stub")):
        subnet = network_subnet(f"{project}_{net}")
        if subnet:
            env[var] = subnet
    smtp = published_port(a_container(project, "triggers-smtp"), "2525/tcp")
    if not smtp:
        body = a_container(project, "triggers-smtp")
        ports = ((body.get("NetworkSettings") or {}).get("Ports") or {})
        smtp = next((str(v[0].get("HostPort")) for v in ports.values() if v), "")
    if smtp:
        env["OAF_SMTP_PORT"] = smtp
    for m in a_container(project, "migrate-api").get("Mounts") or []:
        if m.get("Destination") == "/usr/share/oaf/platform-packages":
            env["OAF_E2E_PLATFORM_PACKAGES"] = str(m.get("Source"))
    addr = env.get("OAF_SLICE_STUB_ADDR") or env.get("OAF_FIRSTRUN_STUB_ADDR") or ""
    env.update(OAF_P4_MM_TLS_DIR=str(tls), OAF_P4_MM_ADDR=addr)
    return env


def env_of_b(a_env: dict[str, str]) -> dict[str, str]:
    """A's settings with B's own ports and subnets: picked free, as scripts/first_run.sh picks them."""
    env = dict(a_env)
    addr = env.get("OAF_SLICE_STUB_ADDR") or env.get("OAF_FIRSTRUN_STUB_ADDR") or "127.0.0.1"
    socks = []
    for host in ("127.0.0.1", "127.0.0.1", "127.0.0.1", addr, addr):
        s = socket.socket()
        s.bind((host, 0))
        socks.append(s)
    api, ui, smtp, stub, slice_ = (str(s.getsockname()[1]) for s in socks)
    for s in socks:
        s.close()
    env.update(OAF_API_PORT=api, OAF_UI_PORT=ui, OAF_SMTP_PORT=smtp, OAF_FIRSTRUN_STUB_PORT=stub,
               OAF_SLICE_STUB_PORT=slice_)
    # B stands for the install restored at its same address, so its UI origin is A's: the gateway
    # admits the origins the restored database recorded (A's), and oaf-auth admits the configured
    # OAF_ALLOWED_ORIGINS, so both must name A's UI origin or a sign-in on B is refused
    # (auth.origin_refused) for a reason that is about this host running A and B side by side.
    if not env.get("OAF_ALLOWED_ORIGINS"):
        env["OAF_ALLOWED_ORIGINS"] = json.dumps([f"http://localhost:{a_env['OAF_UI_PORT']}"])
    done = g.run(["bash", "-c", ". scripts/lib/subnets.sh && pick_subnets && env"], timeout=120)
    picked = dict(ln.split("=", 1) for ln in done.stdout.splitlines()
                  if ln.startswith("OAF_") and "=" in ln)
    if done.returncode != 0 or "OAF_INTERNAL_SUBNET" not in picked:
        raise g.GateError("could not pick free subnets for B inside 172.28.0.0/16")
    env.update(picked)
    return env


# ----------------------------------------------------------------------------- the API


class Api(g.Api):
    def page_all(self, path: str) -> list[dict]:
        items, cursor, pages = [], "", 0
        while pages < 50:
            pages += 1
            sep = "&" if "?" in path else "?"
            status, body = self.call("GET", path + (f"{sep}cursor={cursor}" if cursor else ""),
                                     headers={"Origin": self.origin})
            if status != 200:
                raise g.GateError(f"GET {path}: {status} {self.code(body)}")
            items += body.get("items") or []
            cursor = str(body.get("next_cursor") or "")
            if not cursor:
                return items
        raise g.GateError(f"GET {path}: more than 50 pages")

    def ok(self, method: str, path: str, body: object | None = None, headers: dict | None = None,
           expect: tuple[int, ...] = (200, 201)) -> dict:
        status, out = self.call(method, path, body, {"Origin": self.origin, **(headers or {})})
        if status not in expect:
            raise g.GateError(f"{method} {path.split('?')[0]}: {status} {self.code(out)}")
        return out

    def wait_ready(self, bound_s: float) -> None:
        import urllib.request
        deadline, polls = time.monotonic() + bound_s, 0
        while time.monotonic() < deadline and polls < bound_s:
            polls += 1
            try:
                with urllib.request.urlopen(self.base + "/readyz", timeout=3) as resp:
                    if resp.status == 200:
                        return
            except OSError:
                pass
            time.sleep(2)
        raise g.GateError(f"{self.base}/readyz did not answer 200 within {bound_s:g}s")

    def sign_in_retrying(self, admin: dict[str, str], bound_s: float) -> None:
        deadline, last = time.monotonic() + bound_s, ""
        while time.monotonic() < deadline:
            try:
                self.sign_in(admin)
                return
            except g.GateError as exc:
                last = str(exc).replace(" after the upgrade", "")
            time.sleep(5)
        raise g.GateError(f"signing in as A's admin: {last}")

    def wait_forwarded(self, path: str, bound_s: float) -> None:
        """Until the service behind a forwarded route answers: `up -d` returns, and the api is
        ready, before every other service listens, and the gateway answers 503
        `platform.unavailable` while its upstream refuses the connection."""
        deadline, polls, last = time.monotonic() + bound_s, 0, ""
        while time.monotonic() < deadline and polls < bound_s:
            polls += 1
            status, body = self.call("GET", path, headers={"Origin": self.origin})
            if not (status == 503 and self.code(body) == "platform.unavailable"):
                return
            last = f"{status} {self.code(body)}"
            time.sleep(2)
        raise g.GateError(f"GET {path.split('?')[0]} still answered {last} after {bound_s:g}s")

    def wait_run(self, run_id: str, bound_s: float = RUN_BOUND_S) -> dict:
        deadline, view, polls = time.monotonic() + bound_s, {}, 0
        while time.monotonic() < deadline and polls < bound_s * 2:
            polls += 1
            status, view = self.call("GET", f"/v1/runs/{run_id}", headers={"Origin": self.origin})
            if status == 200 and view.get("status") in TERMINAL:
                return view
            time.sleep(1)
        return view


def published_workflows(api: Api) -> dict[str, int]:
    return {str(w["id"]): int(w.get("published_version") or 0) for w in api.page_all("/v1/workflows?limit=200")
            if w.get("published_version")}


def webhook_triggers(api: Api) -> dict[str, dict]:
    return {str(t["id"]): t for t in api.page_all("/v1/triggers?limit=200") if t.get("kind") == "webhook"}


def stub_provider(api: Api, stub_port: str) -> str:
    for p in api.page_all("/v1/providers?limit=200"):
        port = urlsplit(str(p.get("base_url") or "")).port
        if p.get("kind") == "openai_compatible" and str(port) == stub_port:
            return str(p["id"])
    raise NotRun(f"A has no openai_compatible provider on the model stub's port {stub_port}")


def publish_workflow(api: Api, provider_id: str) -> tuple[str, int, str, str, str]:
    """An agent on the model stub and a webhook -> agent workflow, published; its trigger's key."""
    tag = secrets.token_hex(3)
    agent = api.ok("POST", "/v1/agents", {"name": f"Restore drill agent {tag}"})
    drafted = api.ok("PATCH", f"/v1/agents/{agent['id']}", {
        "prompt": "You answer in one short sentence.",
        "model": {"provider_id": provider_id, "model_name": STUB_MODEL}, "engine": ENGINE,
    }, {"If-Match": f'"{agent["revision"]}"'})
    api.ok("POST", f"/v1/agents/{agent['id']}/publish", None, {"If-Match": f'"{drafted["revision"]}"'})

    def node(nid: str, slug: str, settings: dict, mode: str, x: int) -> dict:
        return {"id": nid, "kind": {"slug": slug, "version": 1}, "settings": settings, "mode": mode,
                "position": {"x": x, "y": 0}}

    graph = {
        "nodes": [node("hook", "trigger.webhook", {"auth_mode": "header_key", "response_mode": "at_once"},
                       "all_items", 0),
                  node("ask", "agent.published", {"agent_id": agent["id"]}, "per_item", 200)],
        "edges": [{"from_node": "hook", "from_port": "main", "to_node": "ask", "to_port": "main",
                   "mapping": {"fields": {"task": json.dumps("What is 2+2?")}}}],
    }
    created = api.ok("POST", "/v1/workflows", {"name": f"Restore drill {tag}", "graph": graph}, expect=(201,))
    wf = created.get("workflow", created)
    problems = created.get("problems") or wf.get("problems") or []
    if problems:
        raise g.GateError(f"the drill's workflow draft has graph problems: {problems}")
    published = api.ok("POST", f"/v1/workflows/{wf['id']}/publish", UNTESTED, {"If-Match": f'"{wf["revision"]}"'},
                       expect=(201,))
    version = published.get("version")
    version = version.get("version") if isinstance(version, dict) else version
    if not isinstance(version, int) or version < 1:
        raise g.GateError("publish answered no version")
    mine = [t for t in webhook_triggers(api).values() if (t.get("target") or {}).get("id") == wf["id"]]
    if len(mine) != 1:
        raise g.GateError(f"publish made {len(mine)} webhook trigger(s) for {wf['id']}, not 1")
    secret = str(api.ok("POST", f"/v1/triggers/{mine[0]['id']}/rotate-secret", {}).get("secret") or "")
    path = urlsplit(str(mine[0].get("url") or "")).path
    if not secret or not path.startswith("/v1/hooks/"):
        raise g.GateError("the drill's webhook trigger shows no key or no /v1/hooks/<token> address")
    return str(wf["id"]), version, str(mine[0]["id"]), path, secret


def fire(api: Api, path: str, key: str, where: str) -> tuple[str, dict]:
    """Fire the webhook (a 503 is retryable by contract: the start did not commit) and wait."""
    status, body = 0, {}
    for _ in range(4):
        status, body = api.call("POST", path, {"drill": where}, {g.HOOK_KEY_HEADER: key}, auth=False)
        if status != 503:
            break
        time.sleep(5)
    run_id = str(body.get("run_id") or "")
    if status != 202 or not run_id:
        raise g.GateError(f"firing the webhook on {where}: {status} {api.code(body)}, not 202 with a run id")
    return run_id, api.wait_run(run_id)


# ----------------------------------------------------------------------------- the operator's side


def copy_vault_password_only(stack: ComposeStack, layout: dict[str, str], root: Path) -> None:
    """Restore step 2: an EMPTY key directory and object store, and B's vault service password."""
    uid, gid = os.getuid(), os.getgid()
    g.run(["docker", "run", "--rm", "--network", "none", "--label", f"{g.LABEL}={stack.project}",
           "-v", f"{layout['secrets_volume']}:/src/secrets:ro", "-v", f"{root}:{root}",
           "--entrypoint", "sh", layout["db_image"], "-c",
           'set -eu; umask 077; mkdir "$1/keys" "$1/files"; cat "/src/secrets/$2" > "$1/vault-service.password"; '
           'chown -R "$3" "$1/keys" "$1/files" "$1/vault-service.password"; chmod 0700 "$1/keys" "$1/files"',
           "sh", str(root), layout["vault_pw_sub"], f"{uid}:{gid}"], timeout=120, check=True)


def put_restored_on_volumes(stack: ComposeStack, layout: dict[str, str], root: Path) -> tuple[int, int]:
    """Restore step 4: the restored key files onto B's master-key volume as the api reads them (uid
    10001, 0600), and the restored objects onto B's object volume (owned by 10001, as A's are)."""
    keys = sorted(p.name for p in (root / "keys").iterdir())
    objects = sum(1 for p in (root / "files").rglob("*") if p.is_file())
    if not keys:
        raise g.GateError("restore wrote no master-key file into the empty key directory")
    files = ["-v", f"{root}/files:/src/files:ro", "-v", f"{layout['files_volume']}:/dst/files"] \
        if layout.get("files_volume") else []
    g.run(["docker", "run", "--rm", "--network", "none", "--label", f"{g.LABEL}={stack.project}",
           "-v", f"{root}/keys:/src/keys:ro", "-v", f"{layout['keys_volume']}:/dst/keys", *files,
           "--entrypoint", "sh", "--user", "0:0", layout["db_image"], "-c",
           "set -eu; cp /src/keys/* /dst/keys/; chown 10001:10001 /dst/keys/*; chmod 0600 /dst/keys/*; "
           "if [ -d /src/files ]; then cp -a /src/files/. /dst/files/; chown -R 10001 /dst/files/.; "
           "chmod -R u+rwX,go-rwx /dst/files/.; fi"], timeout=300, check=True)
    return len(keys), objects


def admin_ok(stack: g.Stack, done: subprocess.CompletedProcess[str], success: str, label: str) -> str:
    outcome, line = g.admin_outcome(label, done.returncode, done.stdout, done.stderr, success,
                                    stack.secret_values, "")
    if outcome != "PASS":
        raise g.GateError(line)
    return line


def sweep_runner_objects(project: str) -> None:
    """Boxes and per-run networks B's runner made: not compose services, so `down` leaves them.
    Removed by the runner's labels for B's install only, as scripts/first_run.sh's cleanup does."""
    for what, rm in ((["ps", "-aq"], ["rm", "-f"]), (["network", "ls", "-q"], ["network", "rm"])):
        ids = g.run(["docker", *what, "--filter", f"label={RUNNER_MANAGED}",
                     "--filter", f"label={RUNNER_INSTALL}={project}"], timeout=60).stdout.split()
        if ids:
            g.run(["docker", *rm, *ids], timeout=120)


# ----------------------------------------------------------------------------- the line


def line(keep: Path, a_project: str, control: str, cleanup: list) -> str:
    b_project = f"{a_project}-restored"
    if not A_PROJECT.fullmatch(a_project):
        raise NotRun(f"OAF_EXIT_PROJECT {a_project!r} is not an oaf-firstrun-* or oaf-smoke-* project")
    for f in ("admin.txt", "stack.env"):
        if not (keep / f).is_file():
            raise NotRun(f"{keep} has no {f}")
    if not a_container(a_project, "api"):
        raise NotRun(f"{a_project} has no api container: A is not up")
    existing = g.project_objects(b_project)
    if existing is None:
        raise NotRun("docker could not be asked whether B exists")
    if existing:
        raise g.GateError(f"{b_project} already has {len(existing)} object(s); refused, since B is torn down")
    passphrase = g.first_run_passphrase((ROOT / "e2e" / "first_run" / "test_first_run.py").read_text())
    admin = g.read_admin((keep / "admin.txt").read_text())
    args = compose_args_of(keep, a_project)
    say(f"A {a_project}: compose {' '.join(args)}")

    settings = g.read_stack_env((keep / "stack.env").read_text())
    tls = make_test_ca(settings.get("OAF_SLICE_STUB_ADDR") or settings.get("OAF_FIRSTRUN_STUB_ADDR") or "127.0.0.1")
    cleanup.append(lambda: shutil.rmtree(tls, ignore_errors=True))
    a_env = env_of_a(keep, a_project, tls)
    a = ComposeStack(args, a_project, a_env)  # never owned: its teardown is a no-op
    a.secret_values += [admin["password"], admin["otpauth"], passphrase]

    # --- 1. on A: one published workflow, fired once
    api_a = Api(a_env["OAF_API_PORT"], a_env["OAF_UI_PORT"])
    api_a.wait_ready(120)
    api_a.sign_in_retrying(admin, 60)
    provider = stub_provider(api_a, a_env.get("OAF_SLICE_STUB_PORT", ""))
    wf_id, wf_version, trigger_id, hook_path, key = publish_workflow(api_a, provider)
    a.secret_values += [key, hook_path.rsplit("/", 1)[-1]]
    say(f"A: published workflow {wf_id} v{wf_version}, webhook trigger {trigger_id} (provider {provider})")
    run_a, view = fire(api_a, hook_path, key, "A")
    say(f"A: webhook started run {run_a}: {view.get('status')}")
    if view.get("status") != "succeeded":
        raise g.GateError(f"on A, before any backup, the drill's run {run_a} ended {view.get('status')} "
                          f"({str(view.get('status_reason'))[:200]})")
    a_workflows = published_workflows(api_a)
    a_hooks = webhook_triggers(api_a)
    say(f"A: {len(a_workflows)} published workflow(s): "
        + ", ".join(f"{k} v{v}" for k, v in sorted(a_workflows.items())))
    say(f"A: {len(a_hooks)} webhook trigger(s): " + ", ".join(sorted(a_hooks)))

    # --- 2. A's own backup, and the drill, in one maintenance session
    a_cfg = a.resolve()
    layout_a = g.vault_layout(a_cfg)
    api_image = layout_a["api_image"]
    # The operator's oaf-admin: the pinned api image, unless OAF_RESTORE_ADMIN_IMAGE names a local
    # build of a fix under test. The stacks themselves always run the pinned images.
    admin_image = os.environ.get("OAF_RESTORE_ADMIN_IMAGE") or api_image
    if admin_image != api_image:
        say(f"oaf-admin from OAF_RESTORE_ADMIN_IMAGE={admin_image} (NOT the pinned {api_image})")
    maint_a = a.maint_password()
    root_a = a.make_private()
    cleanup.append(lambda: shutil.rmtree(root_a, ignore_errors=True))
    g.copy_operator_files(a, layout_a, root_a)
    opened = {"a": False}

    def close_a() -> None:
        if opened["a"]:
            opened["a"] = False
            try:
                a.close_maintenance(layout_a["db_service"])
            finally:
                a.remove_maint_network()

    cleanup.append(close_a)
    _, port_a = a.open_maintenance(layout_a["db_service"], layout_a["db_port"])
    opened["a"] = True
    done = g.oaf_admin(a, layout_a, admin_image, root_a, port_a, maint_a, passphrase,
                       ["backup", "--out", f"{root_a}/backup"])
    said = admin_ok(a, done, "backup written to", "A's backup")
    say(f"A: {said}")
    manifest = json.loads((root_a / "backup" / "manifest.json").read_text())
    say(f"A: backup set {root_a}/backup, record {manifest.get('record_id') or manifest.get('record')}, "
        f"{(root_a / 'backup' / 'postgres.dump').stat().st_size} byte dump")
    done = g.oaf_admin(a, layout_a, admin_image, root_a, port_a, maint_a, passphrase,
                       ["restore-drill", "--out", f"{root_a}/drill"])
    drill = [ln.strip() for ln in (done.stdout or "").splitlines() if ln.strip()]
    for ln in drill[-12:]:
        say(f"A drill: {g.scrubbed_tail(ln, a.secret_values, 1)}")
    # The drill's verdict is reported and decides the line, but only after B: a failing drill must
    # not hide whether the restore itself works.
    drill_failed = ""
    if done.returncode != 0 or not any("restore drill passed" in ln for ln in drill):
        drill_failed = g.admin_outcome("A's restore drill", done.returncode, done.stdout, done.stderr,
                                       "restore drill passed", a.secret_values, "")[1]
        say(f"A drill FAILED: {drill_failed}")
    close_a()
    say("A: maintenance session closed (Postgres publishes nothing again)")

    # --- 3. a fresh B, database only, restored from that set
    b = ComposeStack(args, b_project, env_of_b(a_env))
    cleanup.append(lambda: sweep_runner_objects(b_project))
    cleanup.append(lambda: b.teardown() and None)
    b.owned = True  # from here every exit path tears B down with its volumes
    g.record_created(b_project)
    b.secret_values = list(a.secret_values)
    b_cfg = b.resolve()
    layout_b = g.vault_layout(b_cfg)
    if layout_b["api_image"] != api_image:
        raise g.GateError("B's api image is not A's")
    done = b.dc("create", timeout=g.UP_TIMEOUT_S * 2)
    if done.returncode != 0:
        raise g.GateError(f"B: compose create: {done.stderr.strip()[-300:]}")
    done = b.dc("up", "-d", "bootstrap", timeout=g.UP_TIMEOUT_S)
    if done.returncode != 0:
        raise g.GateError(f"B: compose up -d bootstrap: {done.stderr.strip()[-300:]}")
    b._wait_one_shots(["bootstrap"])
    maint_b = b.maint_password()
    say(f"B {b_project}: database only (bootstrap done), its own new oaf_maint read from bootstrap's log")
    root_b = b.make_private()
    copy_vault_password_only(b, layout_b, root_b)
    shutil.copytree(root_a / "backup", root_b / "set")
    # restore runs B's first boot and registers B's own service tokens (oaf-api#593), so it takes
    # B's compose project and file. The file is B's resolved config (absolute paths, profiles and
    # settings already applied), inside the private directory the operator's container can read.
    resolved = b.dc("config", timeout=120)
    if resolved.returncode != 0:
        raise g.GateError(f"B: compose config: {resolved.stderr.strip()[-300:]}")
    b_compose = root_b / "restore.compose.yaml"
    b_compose.write_text(resolved.stdout)
    b_compose.chmod(0o600)
    compose_env = {k: v for k, v in b.env.items() if k.startswith("OAF_")}
    _, port_b = b.open_maintenance(layout_b["db_service"], layout_b["db_port"])
    done = g.oaf_admin(b, layout_b, admin_image, root_b, port_b, maint_b, passphrase,
                       ["restore", "--from", f"{root_b}/set", "--project", b_project,
                        "--compose", str(b_compose)], compose_env)
    say(f"B: {admin_ok(b, done, 'restored ', 'restore onto B')}")
    nkeys, nobjects = put_restored_on_volumes(b, layout_b, root_b)
    say(f"B: {nkeys} master-key file(s) and {nobjects} object(s) put on B's volumes")
    b.close_maintenance(layout_b["db_service"])
    b.remove_maint_network()
    done = b.dc("up", "-d", timeout=g.UP_TIMEOUT_S * 2)
    if done.returncode != 0:
        failed = re.findall(r'service "([a-z0-9-]+)" didn\'t complete successfully', done.stderr)
        why = done.stderr.strip().splitlines()[-1:] or ["no output"]
        for svc in failed[:3]:
            logs = b.dc("logs", "--no-color", "--no-log-prefix", svc, timeout=60)
            tail = g.scrubbed_tail(logs.stdout + logs.stderr, b.secret_values, 8)
            say(f"B: {svc}'s log (last lines): {tail}")
            why.append(f"{svc}: {g.scrubbed_tail(logs.stdout + logs.stderr, b.secret_values, 2)}")
        raise g.GateError(f"B: compose up -d after the restore: {'; '.join(why)[:600]}")
    say(f"B: up (api on 127.0.0.1:{b.env['OAF_API_PORT']})")

    # --- 4. on B: the same workflows and triggers, and the restored webhook runs
    # The UI origins the gateway admits are recorded in the database (ADR 0009 point 4), so the
    # restored install records A's: B is reached on its own API port, from A's UI origin, as a
    # restore onto a new host at the install's same address is (env_of_b gives oaf-auth the same
    # origin). B's own UI port is only there because A is still running beside it on this host.
    api_b = Api(b.env["OAF_API_PORT"], a_env["OAF_UI_PORT"])
    api_b.wait_ready(READY_BOUND_S)
    try:
        api_b.sign_in_retrying(admin, 180)
    except g.GateError:
        # What B's api said about it, before the teardown takes its log away.
        logs = b.dc("logs", "--no-color", "--no-log-prefix", "api", timeout=60)
        said = [ln for ln in (logs.stdout + logs.stderr).splitlines()
                if re.search(r"origin|ERROR|Traceback|refused", ln, re.I)]
        say(f"B: api log on the refused sign-in: {g.scrubbed_tail(chr(10).join(said), b.secret_values, 8)}")
        raise
    say("B: signed in as A's admin")
    for forwarded in ("/v1/triggers?limit=1", "/v1/runs?limit=1"):
        api_b.wait_forwarded(forwarded, READY_BOUND_S)
    b_workflows = published_workflows(api_b)
    b_hooks = webhook_triggers(api_b)
    say(f"B: {len(b_workflows)} published workflow(s): "
        + ", ".join(f"{k} v{v}" for k, v in sorted(b_workflows.items())))
    say(f"B: {len(b_hooks)} webhook trigger(s): " + ", ".join(sorted(b_hooks)))
    expected = dict(a_workflows)
    if control == "absent-workflow":
        expected[f"wf_{secrets.token_hex(16)}"] = 1
    missing = sorted(f"{k} v{v} (B: {b_workflows.get(k, 'absent')})" for k, v in expected.items()
                     if b_workflows.get(k) != v)
    if missing:
        raise g.GateError(f"published workflow(s) of A not on B at the same version: {', '.join(missing)}")
    gone = sorted(t for t, body in a_hooks.items()
                  if t not in b_hooks or (b_hooks[t].get("target") or {}) != (body.get("target") or {})
                  or b_hooks[t].get("enabled") is not True)
    if gone:
        raise g.GateError(f"webhook trigger(s) of A missing, retargeted or disabled on B: {', '.join(gone)}")
    path_b = urlsplit(str(b_hooks[trigger_id].get("url") or "")).path
    if path_b != hook_path:
        raise g.GateError(f"the restored trigger {trigger_id} has another address on B")
    status, wrong = api_b.call("POST", hook_path, {"drill": "wrong key"}, {g.HOOK_KEY_HEADER: key[::-1]}, auth=False)
    if control != "wrong-key" and (status, api_b.code(wrong)) != (401, "webhook.unauthenticated"):
        raise g.GateError(f"B answered a wrong header key {status} {api_b.code(wrong)}, not 401")
    run_b, view = fire(api_b, hook_path, key[::-1] if control == "wrong-key" else key, "B")
    definition = view.get("definition") or {}
    say(f"B: restored webhook {trigger_id} started run {run_b} of {definition.get('id')} "
        f"v{definition.get('version')}: {view.get('status')}")
    if view.get("status") != "succeeded":
        raise g.GateError(f"on B the restored webhook's run {run_b} ended {view.get('status') or 'nowhere'} "
                          f"({str(view.get('status_reason'))[:200]})")
    if (definition.get("id"), definition.get("version")) != (wf_id, wf_version):
        raise g.GateError(f"B's run {run_b} is of {definition.get('id')} v{definition.get('version')}, "
                          f"not {wf_id} v{wf_version}")
    if control:
        raise g.GateError(f"control {control} was planted and the line still passed")
    if drill_failed:
        raise g.GateError(f"the restore onto B worked (run {run_b} of {wf_id} v{wf_version} succeeded there), "
                          f"but {drill_failed}")
    return (f"A's backup restored onto {b_project}: {len(a_workflows)} published workflow(s) at the same "
            f"versions, {len(a_hooks)} webhook trigger(s); run {run_b} of {wf_id} v{wf_version} succeeded on B")


def main() -> int:
    keep_s = os.environ.get("OAF_EXIT_KEEP_DIR", "")
    project = os.environ.get("OAF_EXIT_PROJECT", "")
    control = os.environ.get("OAF_RESTORE_CONTROL", "")
    try:
        budget = int(os.environ.get("OAF_EXIT_BUDGET_S", "1800"))
    except ValueError:
        budget = 0
    if not keep_s or not project:
        print("RESULT: NOT RUN -- set OAF_EXIT_KEEP_DIR and OAF_EXIT_PROJECT (the kept install)")
        return 1
    if budget <= 0:
        print("RESULT: FAIL -- OAF_EXIT_BUDGET_S is not a positive number of seconds")
        return 1
    if control and control not in CONTROLS:
        print(f"RESULT: FAIL -- unknown OAF_RESTORE_CONTROL {control!r}")
        return 1
    os.chdir(ROOT)
    started = time.monotonic()
    cleanup: list = []
    result = "FAIL -- did not finish"
    signal.signal(signal.SIGTERM, g._interrupt)
    signal.signal(signal.SIGINT, g._interrupt)
    signal.signal(signal.SIGALRM, g._interrupt)
    signal.alarm(budget)
    try:
        try:
            result = "PASS" if (said := line(Path(keep_s).expanduser(), project, control, cleanup)) else result
            say(said)
        except NotRun as exc:
            result = f"NOT RUN -- {exc}"
        except g.GateError as exc:
            result = f"FAIL -- {exc}"
        except g.Interrupted as exc:
            why = f"the {budget}s budget ran out" if str(exc) == "SIGALRM" else f"interrupted by {exc}"
            result = f"FAIL -- {why}"
        except Exception as exc:  # a crash is a FAIL with its type, never a silent PASS
            result = f"FAIL -- {type(exc).__name__}: {str(exc)[:300]}"
    finally:
        signal.alarm(0)
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM):
            signal.signal(sig, signal.SIG_IGN)
        problems = []
        for step in reversed(cleanup):
            try:
                step()
            except Exception as exc:
                problems.append(f"{type(exc).__name__}: {str(exc)[:200]}")
        b_project = f"{project}-restored"
        left = g.project_objects(b_project) if A_PROJECT.fullmatch(project) else []
        if left is None:
            problems.append("docker could not be asked what is left of B")
        elif left:
            problems.append(f"B left {len(left)} object(s): {', '.join(left[:3])}")
        if problems and result == "PASS":
            result = "FAIL -- cleanup: " + "; ".join(problems)
        elif problems:
            result += "; and cleanup: " + "; ".join(problems)
    say(f"took {time.monotonic() - started:.0f}s")
    print(f"RESULT: {result}")
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
