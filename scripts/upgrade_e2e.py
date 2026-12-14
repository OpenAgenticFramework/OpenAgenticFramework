#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The in-place upgrade test (OpenAgenticFramework#607's Done-when): install release N, use it,
upgrade to N+1 with the next release's compose file, and prove the assistant still answers.

    python3 -I scripts/upgrade_e2e.py            # heavy: the runner host/the build host or the self-hosted runner

N is the release.yaml at ``OAF_UPGRADE_OLD_REF`` (default: v2026.12.4, the first public
release, whose images anyone can pull); N+1 is this checkout's. The pair must
cross both the ``box`` piece and an engine image (``scripts/check_upgrade_pins.py``), or the run is
NOT RUN: an upgrade that crossed neither proves nothing about #607.

**One platform root across both releases**, as a real release root is kept. No platform root key
exists yet (glue#77), so first-run E2E makes a throwaway one per run and throws it away, and a kept
test install can never be upgraded across a box change. Here one throwaway root is made in a private
directory (0700, the key file 0600, written by the container that makes it, never read into this
process), N's first run signs N's packages with it (``OAF_FIRSTRUN_PLATFORM_ROOT_KEY_FILE``; an N
whose first_run.sh predates that option gets tests/upgrade/first_run-root-key.patch, and a patch
that does not apply is NOT RUN), and N+1's packages are signed with it in N+1's engine image.

Lines, each PASS, FAIL <why> or NOT RUN <why>; anything but PASS fails the run:

1. ``N installed and used``: N's own first-run E2E (suite ``agent_slice``: setup to Home in a
   browser, the model stub as a provider, an agent published and run), kept up; then an assistant
   conversation whose run calls oaf/assistant's ``agents.list`` and answers with its result (the
   model stub's ``stub-assistant-tool`` script). A box that cannot load its package cannot answer.
2. ``upgrade``: N+1's ``bootstrap``, then ``docker compose up -d --wait`` from N+1's compose file on
   the same project, volumes and settings: migrations and the platform package step run, every
   service healthy. ``package.version_conflict`` lands here.
3. ``descriptor readers agree with the runner``: the engine descriptor ``api``, ``orchestrator`` and
   ``orchestrator-worker`` hold is N+1's, and the runner admits every image it names (#723).
4. ``data kept``: the admin signs in, and the agent and the conversation made on N are there.
5. ``a new conversation answers``: as in 1, on N+1's box and N+1's package.
6. ``the agent runs on the new engine``: a run of the agent published on N succeeds.

A conversation started on N is then sent a message and its outcome printed (``INFO``): it keeps the
package it started with (M15 section 2), so across a box change it is expected to stop with
``engine.setting_unsupported``, which the assistant now explains (oaf-ui#198).

The project is ``oaf-smoke-upg-<id>`` (``OAF_UPGRADE_PROJECT``, refused if it names anything
already); everything is torn down on every exit path, SIGTERM and SIGINT included, and a leftover
turns the run into a FAIL. Nothing here prints a key, a password or a token.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from gate_admin import Api, GateError, project_objects, read_admin, read_stack_env, scrubbed_tail  # noqa: E402

#: v2026.12.4, the first public release: its images stay in the public registry. An earlier one (349a1f4)
#: pinned an image that is not there, and every nightly stopped before the install.
OLD_REF = "d95de54"
PROJECT = re.compile(r"oaf-smoke-upg-[0-9]+(-[0-9]+)?")
PATCH = ROOT / "tests" / "upgrade" / "first_run-root-key.patch"
KEY_OPTION = "OAF_FIRSTRUN_PLATFORM_ROOT_KEY_FILE"
FIRST_RUN_TIMEOUT_S = 2700
UP_TIMEOUT_S = 900
ASSISTANT_BOUND_S = 300
RUN_BOUND_S = 240
OLD_CONVERSATION_BOUND_S = 180
TERMINAL = ("succeeded", "failed", "cancelled", "timed_out")
#: The model stub's assistant script (tests/fixtures/llm-stub/stub.py): one agents.list call, then
#: an answer that reads its result back.
ASSISTANT_MODEL = "stub-assistant-tool"
ASSISTANT_PREFIX = "ASSISTANT-TOOL-RAN: "
DESCRIPTOR_READERS = ("api", "orchestrator", "orchestrator-worker")
STUB_PROVIDER = "Stub"


class Interrupted(Exception):
    pass


class NotRun(Exception):
    """A precondition did not hold: the line cannot be judged."""


# ------------------------------------------------------------------------------- pure helpers


def check_project(name: str, existing: list[str] | None) -> None:
    if not PROJECT.fullmatch(name):
        raise NotRun(f"project '{name}' is not oaf-smoke-upg-<id>: refused, since it is torn down")
    if existing is None:
        raise NotRun(f"could not ask docker whether project '{name}' exists")
    if existing:
        raise NotRun(f"project '{name}' already has {len(existing)} object(s): refused")


def covers(output: str) -> set[str]:
    """What check_upgrade_pins.py says the pair crosses, from its last line ``covers: a, b``."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    if not lines or not lines[-1].startswith("covers: "):
        raise NotRun("check_upgrade_pins.py printed no covers line")
    words = {w.strip() for w in lines[-1][len("covers: "):].split(",")}
    return set() if words == {"nothing"} else words


def fingerprint(first_run_output: str) -> str:
    found = set(re.findall(r"^first-run: per-run platform root (sha256:[0-9a-f]{64}) ", first_run_output, re.M))
    if len(found) != 1:
        raise GateError(f"N's first run named {len(found)} per-run roots, not one")
    return found.pop()


def assistant_answer(turns: dict) -> str | None:
    """The last assistant turn's text in a page of ``/turns``, or None."""
    answer = None
    for turn in turns.get("items", []) if isinstance(turns, dict) else []:
        msg = turn.get("message") or {}
        if msg.get("role") == "assistant":
            text = " ".join(p.get("text", "") for p in msg.get("parts", []) if p.get("type") == "text")
            answer = text or answer
    return answer


def descriptor_images(descriptor: dict) -> set[str]:
    return {str(e["image_digest"]) for e in descriptor["engines"]}


def disagreement(held: dict[str, dict], admitted: set[str], released: dict) -> list[str]:
    """What is wrong with the descriptors the readers hold, against the runner and the release. The
    whole descriptor is compared, not only its images: a reader on the same images with an earlier
    entry's versions, settings or events is still on the earlier release's descriptor."""
    out = []
    for name, descriptor in sorted(held.items()):
        if descriptor != released:
            out.append(f"{name} holds a descriptor other than the release's")
        missing = descriptor_images(descriptor) - admitted
        if missing:
            out.append(f"{name} names {sorted(missing)}, which the runner does not admit")
    return out


def answer_problem(answer: str, names: list[str], need_names: bool) -> str | None:
    """Why the assistant's answer is not agents.list's actual result read back, or None.

    The model stub answers ``ASSISTANT-TOOL-RAN: <count> agent(s)``, and from
    OpenAgenticFramework#607 on ``: <names>`` after it. N's stub is N's own and may predate the names;
    after the upgrade the stub is this checkout's, so the names are required then."""
    want = f"{ASSISTANT_PREFIX}{len(names)} agent(s)"
    with_names = want + (f": {', '.join(sorted(names))}" if names else "")
    if answer == with_names or (not need_names and answer == want):
        return None
    return f"the assistant's answer is not agents.list's result ({with_names!r}): {answer[:120]!r}"


def release_with_root(text: str, root: str) -> str:
    out, n = re.subn(r"^platform_root_fingerprint: .*$", f"platform_root_fingerprint: {root}", text, flags=re.M)
    if n != 1:
        raise GateError("the release names its platform root other than once")
    return out


# ------------------------------------------------------------------------------- the run


def sh(argv: list[str], *, timeout: float, env: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd,
                              stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        raise GateError(f"{' '.join(argv[:3])} ran past {timeout:g}s") from None


def engine_image(release: Path) -> str:
    m = re.search(r"\n  engines-minimal:\n(?:    .*\n)*?    image: (\S+)", release.read_text())
    if not m:
        raise NotRun(f"{release} pins no engines-minimal image")
    return m.group(1)


def private_dir(project: str) -> Path:
    """This run's private directory (the root key, N's tree and first-run temporaries, N+1's
    packages): named for the project, under ``$OAF_UPGRADE_TMP`` (the workflow's runner temp) or the
    system's, so the workflow's backstop can remove it by the same name after a killed job."""
    return Path(os.environ.get("OAF_UPGRADE_TMP") or tempfile.gettempdir()) / f"oaf-upg-{project}"


class Upgrade:
    def __init__(self, project: str, old_ref: str) -> None:
        self.project, self.old_ref = project, old_ref
        self.priv = private_dir(project)
        self.made_priv = False
        self.keydir = self.priv / "key"
        self.key = self.keydir / "root.pem"
        self.old = self.priv / "old"
        self.keep_dir = Path.home() / ".oaf-firstrun" / project
        self.owned = False
        self.secrets: list[str] = []
        self.env: dict[str, str] = {}
        self.root = ""
        self.files: list[str] = []
        self._api: Api | None = None

    # -- docker compose on the kept project, from N+1's files
    def dc(self, *args: str, timeout: float = 300) -> subprocess.CompletedProcess[str]:
        return sh(["docker", "compose", "-p", self.project, "--project-directory", str(ROOT), *self.files, *args],
                  timeout=timeout, env={**os.environ, **self.env})

    def container(self, service: str) -> str:
        done = sh(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={self.project}",
                   "--filter", f"label=com.docker.compose.service={service}"], timeout=60)
        ids = done.stdout.split()
        if done.returncode != 0 or not ids:
            raise GateError(f"no running {service} container")
        return ids[0]

    def make_root(self, image: str) -> None:
        self.keydir.mkdir(mode=0o700)
        gen = ("import os\n"
               "from cryptography.hazmat.primitives import serialization as s\n"
               "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey\n"
               "raw = Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption())\n"
               "fd = os.open('/k/root.pem', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\n"
               "os.write(fd, raw); os.close(fd)\n")
        done = sh(["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges:true", "--user", f"{os.getuid()}:{os.getgid()}",
                   "-v", f"{self.keydir}:/k", "--entrypoint", "python", image, "-c", gen], timeout=300)
        if done.returncode != 0 or not self.key.is_file():
            raise NotRun(f"could not make the throwaway root: {scrubbed_tail(done.stderr, [])}")
        self.key.chmod(0o600)

    def take(self) -> None:
        """Every refusal that needs nothing made, then the claim, then the private directory. The
        claim is written only once this run is sure the project, its keep directory and its private
        directory are its own: the backstop removes exactly what is claimed."""
        if self.keep_dir.exists():
            raise NotRun(f"{self.keep_dir} already exists: refused")
        if self.priv.exists():
            raise NotRun(f"{self.priv} already exists: refused")
        claim(self.project)
        self.owned = True
        self.priv.mkdir(mode=0o700)
        self.made_priv = True

    def old_tree(self) -> None:
        self.old.mkdir()
        try:
            archive = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", self.old_ref],
                                     capture_output=True, timeout=120, check=False)
        except subprocess.TimeoutExpired:
            raise NotRun(f"git archive {self.old_ref} ran past 120s") from None
        if archive.returncode != 0:
            raise NotRun(f"git archive {self.old_ref} failed (is it in this clone's history?)")
        subprocess.run(["tar", "-x", "-C", str(self.old)], input=archive.stdout, timeout=120, check=True)

    def install_old(self) -> None:
        first_run = self.old / "scripts" / "first_run.sh"
        if KEY_OPTION not in first_run.read_text():
            done = sh(["git", "apply", str(PATCH)], timeout=60, cwd=self.old)
            if done.returncode != 0:
                raise NotRun(f"N's first_run.sh takes no root key and {PATCH.name} does not apply to it")
        env = {k: v for k, v in os.environ.items() if k != "CI" and not k.startswith("OAF_")}
        # N's first run keeps its stack, and with it the temporary directory its compose file and
        # packages live in: inside this run's private directory, so the teardown removes it too.
        (self.priv / "tmp").mkdir()
        env["TMPDIR"] = str(self.priv / "tmp")
        env.update(OAF_FIRSTRUN_KEEP="1", OAF_FIRSTRUN_PROJECT=self.project, OAF_FIRSTRUN_SUITE="agent_slice",
                   OAF_FIRSTRUN_WORKFLOW_BOX="skip", **{KEY_OPTION: str(self.key)})
        done = sh(["bash", "scripts/first_run.sh"], timeout=FIRST_RUN_TIMEOUT_S, env=env, cwd=self.old)
        if done.returncode != 0 or "first-run: PASS" not in done.stdout:
            raise GateError(f"N's first run exited {done.returncode}: {scrubbed_tail(done.stdout + done.stderr, self.secrets, 3)}")
        self.root = fingerprint(done.stdout)
        self.env = read_stack_env((self.keep_dir / "stack.env").read_text())
        self.admin = read_admin((self.keep_dir / "admin.txt").read_text())
        self.secrets += [self.admin["password"], self.admin["otpauth"]]

    def api(self) -> Api:
        """The admin, signed in afresh. One client for the whole run, so a step that signs in right
        after another never presents the TOTP period the last one spent (nightly 47347488727: the
        replay was refused, the retries locked the admin's codes, and the step failed)."""
        api = Api(self.env.get("OAF_API_PORT", ""), self.env.get("OAF_UI_PORT", ""))
        if self._api is not None and (self._api.base, self._api.origin) == (api.base, api.origin):
            api = self._api
        elif self._api is not None:
            api.spent_step = self._api.spent_step
        self._api = api
        deadline, last = time.monotonic() + 180, "not tried"
        while time.monotonic() < deadline:
            try:
                api.sign_in(self.admin)
                return api
            except GateError as exc:
                last = str(exc)
                time.sleep(3)
        raise GateError(f"the admin could not sign in: {last}")

    def ok(self, api: Api, method: str, path: str, body: object | None = None, expect=(200, 201, 202),
           headers: dict | None = None) -> dict:
        status, got = api.call(method, path, body, {"Origin": api.origin, **(headers or {})})
        if status not in expect:
            raise GateError(f"{method} {path}: {status} {api.code(got)}")
        return got

    def events(self, api: Api, run_id: str) -> list[dict]:
        """Every event of the run so far, page by page (an empty page is the end)."""
        out, after = [], None
        for _ in range(50):
            page = self.ok(api, "GET", f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else ""))
            items = page.get("items", [])
            if not items:
                return out
            out.extend(items)
            after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
        raise GateError(f"run {run_id}: more than 50 pages of events")

    def converse(self, api: Api, text: str, need_names: bool) -> tuple[str, str]:
        """A new build conversation, one message, and the assistant's answer once its run has called
        agents.list and answered with the result. Returns (conversation id, run id)."""
        conv = self.ok(api, "POST", "/v1/assistant/conversations", {"mode": "build_agent"})
        self.ok(api, "POST", f"/v1/assistant/conversations/{conv['id']}/messages", {"text": text})
        run_id, answer, called = conv.get("run_id"), None, False
        deadline = time.monotonic() + ASSISTANT_BOUND_S
        while time.monotonic() < deadline and not (called and answer):
            if not run_id:
                run_id = self.ok(api, "GET", f"/v1/assistant/conversations/{conv['id']}").get("run_id")
            if run_id:
                run = self.ok(api, "GET", f"/v1/runs/{run_id}")
                events = self.events(api, run_id)
                called = any(e.get("type") == "run.tool_call.completed"
                             and (e.get("payload") or {}).get("tool_id") == "agents.list" for e in events)
                if run.get("status") in TERMINAL and not called:
                    raise GateError(f"the assistant's run {run_id} ended {run.get('status')} ({run.get('status_reason')}) "
                                    "before calling agents.list")
            answer = assistant_answer(self.ok(api, "GET", f"/v1/assistant/conversations/{conv['id']}/turns?limit=200"))
            if not (called and answer):
                time.sleep(2)
        if not (called and answer):
            raise GateError(f"conversation {conv['id']} got no agents.list call and answer within {ASSISTANT_BOUND_S}s")
        names = [str(a.get("name")) for a in self.ok(api, "GET", "/v1/agents").get("items", [])]
        problem = answer_problem(answer, names, need_names)
        if problem:
            raise GateError(problem)
        return conv["id"], str(run_id)

    def use_old(self) -> str:
        api = self.api()
        providers = self.ok(api, "GET", "/v1/providers").get("items", [])
        agents = self.ok(api, "GET", "/v1/agents").get("items", [])
        # agent_slice's provider is "Stub", the model stub (e2e/agent_slice/test_agent_slice.py);
        # first run's own setup adds another for the provider-key step.
        stub = [p for p in providers if p.get("name") == STUB_PROVIDER]
        if len(stub) != 1 or len(agents) != 1:
            raise GateError(f"N's first run left {len(stub)} providers named {STUB_PROVIDER!r} and "
                            f"{len(agents)} agents, not one each")
        self.provider, self.agent = stub[0]["id"], agents[0]["id"]
        self.ok(api, "PUT", "/v1/model-defaults", {"assistant_model": {"provider_id": self.provider,
                                                                       "model_name": ASSISTANT_MODEL},
                                                   "fallback_order": []})
        self.conversation, run_id = self.converse(api, "Which agents do I have?", need_names=False)
        return f"agent {self.agent} published and run by N's first run; conversation {self.conversation} answered (run {run_id})"

    def sign_new(self, image: str) -> Path:
        out = self.priv / "pkg-new"
        out.mkdir()
        script = (
            "set -eu\n"
            "OAF_PLATFORM_ROOT_KEY=$(cat /run/oaf-root/key.pem); export OAF_PLATFORM_ROOT_KEY\n"
            "fp=$(python -m oaf_box.builtin.build fingerprint)\n"
            "python -m oaf_box.builtin.build release --out /out/builtin --arch x86_64 --root-fingerprint \"$fp\" >/dev/null\n"
            "python -m oaf_box.builtin.build release --package assistant --out /out/assistant --arch x86_64 --root-fingerprint \"$fp\" >/dev/null\n"
            "unset OAF_PLATFORM_ROOT_KEY\n"
            "echo \"$fp\"\n")
        done = sh(["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges:true", "--user", f"{os.getuid()}:{os.getgid()}",
                   "--tmpfs", "/tmp:rw,size=64m", "-e", "HOME=/tmp", "-v", f"{out}:/out",
                   "-v", f"{self.key}:/run/oaf-root/key.pem:ro", "--entrypoint", "sh", image, "-c", script],
                  timeout=600)
        if done.returncode != 0 or done.stdout.strip().splitlines()[-1:] != [self.root]:
            raise GateError(f"signing N+1's packages with N's root: {scrubbed_tail(done.stdout + done.stderr, [])}")
        for p in [out, *out.rglob("*")]:
            p.chmod(0o755 if p.is_dir() else 0o644)
        return out

    def upgrade(self) -> str:
        rel = self.priv / "new-release"
        rel.mkdir()
        (rel / "release.yaml").write_text(release_with_root((ROOT / "release.yaml").read_text(), self.root))
        shutil.copy(ROOT / "engines.json", rel / "engines.json")
        gen = sh([sys.executable, "-I", "scripts/gen_compose.py", str(rel / "release.yaml")], timeout=120, cwd=ROOT)
        if gen.returncode != 0:
            raise GateError(f"generating N+1's compose file: {gen.stderr.strip()[-200:]}")
        compose = self.priv / "compose.new.yaml"
        compose.write_text(gen.stdout)
        self.compose_text = gen.stdout
        packages = self.sign_new(engine_image(ROOT / "release.yaml"))
        self.env["OAF_E2E_PLATFORM_PACKAGES"] = str(packages)
        self.files = ["-f", str(compose), "-f", "e2e/first_run/compose.stub.yaml",
                      "-f", "tests/fixtures/llm-stub/compose.yaml", "-f", "tests/fixtures/platform-root/compose.yaml",
                      "--profile", "e2e"]
        boot = self.dc("run", "--rm", "--no-deps", "bootstrap", timeout=300)
        if boot.returncode != 0:
            raise GateError(f"N+1's bootstrap: {scrubbed_tail(boot.stdout + boot.stderr, self.secrets)}")
        up = self.dc("up", "-d", "--wait", "--wait-timeout", str(UP_TIMEOUT_S), timeout=UP_TIMEOUT_S + 120)
        if up.returncode != 0:
            logs = self.dc("logs", "--no-color", "--tail", "20", "migrate-api", timeout=60)
            refused = re.findall(r"refused: [a-z_.]+", logs.stdout)
            raise GateError(f"docker compose up from N+1: {refused[-1] if refused else scrubbed_tail(up.stdout + up.stderr, self.secrets)}")
        logs = self.dc("logs", "--no-color", "migrate-api", timeout=60).stdout
        stored = re.findall(r"platform install: (oaf/\S+ \S+) sha256:[0-9a-f]{12}[0-9a-f]* \((stored|already stored)\)", logs)
        return "every service healthy; platform install: " + (", ".join(f"{p} {s}" for p, s in stored) or "nothing reported")

    def descriptors(self) -> str:
        released = json.loads(re.search(r"^    content: '(.*)'$", self.compose_text, re.M).group(1))
        held = {}
        for name in DESCRIPTOR_READERS:
            done = sh(["docker", "exec", self.container(name), "cat", "/run/oaf/engines.json"], timeout=60)
            if done.returncode != 0:
                raise GateError(f"could not read {name}'s descriptor")
            held[name] = json.loads(done.stdout)
        done = sh(["docker", "inspect", "--format", "{{json .Config.Env}}", self.container("runner")], timeout=60)
        env = dict(e.split("=", 1) for e in json.loads(done.stdout))
        admitted = set(json.loads(env.get("OAF_ALLOWED_BOX_IMAGES", "[]")))
        wrong = disagreement(held, admitted, released)
        if wrong:
            raise GateError("; ".join(wrong))
        return f"{', '.join(DESCRIPTOR_READERS)} hold N+1's descriptor; the runner admits all {len(descriptor_images(released))} image(s)"

    def data_kept(self) -> str:
        api = self.api()
        self.ok(api, "GET", f"/v1/agents/{self.agent}")
        self.ok(api, "GET", f"/v1/assistant/conversations/{self.conversation}")
        return f"the admin signed in; agent {self.agent} and conversation {self.conversation} are there"

    def new_conversation(self) -> str:
        conv, run_id = self.converse(self.api(), "Which agents do I have now?", need_names=True)
        return f"conversation {conv} ran agents.list and answered (run {run_id})"

    def agent_run(self) -> str:
        api = self.api()
        agent = self.ok(api, "GET", f"/v1/agents/{self.agent}")
        version = agent.get("current_version")
        body = {"definition": {"kind": "agent", "id": self.agent, **({"version": version} if version else {})},
                "input": {"message": "What is 2+2?"}}
        run = self.ok(api, "POST", "/v1/runs", body, headers={"Idempotency-Key": str(uuid.uuid4())})
        deadline, state = time.monotonic() + RUN_BOUND_S, ""
        while time.monotonic() < deadline:
            got = self.ok(api, "GET", f"/v1/runs/{run['id']}")
            state = str(got.get("status"))
            if state in TERMINAL:
                break
            time.sleep(2)
        if state != "succeeded":
            raise GateError(f"the agent's run {run['id']} ended {state or 'nowhere'} ({got.get('status_reason')})")
        return f"run {run['id']} of agent {self.agent} succeeded"

    def old_conversation(self) -> str:
        api = self.api()
        path = f"/v1/assistant/conversations/{self.conversation}/turns?limit=200"
        before = len(self.ok(api, "GET", path).get("items", []))
        status, body = api.call("POST", f"/v1/assistant/conversations/{self.conversation}/messages",
                                {"text": "Are you still there?"}, {"Origin": api.origin})
        if status not in (200, 202):
            # Already closed: its run ended when the upgraded orchestrator took it up again.
            conv = self.ok(api, "GET", f"/v1/assistant/conversations/{self.conversation}")
            run = self.ok(api, "GET", f"/v1/runs/{conv.get('run_id')}") if conv.get("run_id") else {}
            return (f"sending to it answered {status} {api.code(body)}; its run ended "
                    f"{run.get('status')} ({run.get('status_reason')})")
        deadline = time.monotonic() + OLD_CONVERSATION_BOUND_S
        while time.monotonic() < deadline:
            conv = self.ok(api, "GET", f"/v1/assistant/conversations/{self.conversation}")
            if conv.get("state") == "closed":
                run = self.ok(api, "GET", f"/v1/runs/{conv.get('run_id')}")
                return f"closed; its run ended {run.get('status')} ({run.get('status_reason')})"
            # A reply is an assistant turn after the message just sent, never one from before it.
            new = self.ok(api, "GET", path).get("items", [])[before:]
            replies = [t for t in new if (t.get("message") or {}).get("role") == "assistant"]
            if replies:
                text = assistant_answer({"items": replies}) or ""
                return f"answered after the upgrade ({text[:60]!r})"
            time.sleep(3)
        return f"neither closed nor answered within {OLD_CONVERSATION_BOUND_S}s"

    def teardown(self) -> list[str]:
        """Remove everything of this run's project, whatever step it reached; best effort.

        Always by the project's name: first with the compose files of the upgrade, when it got that
        far, then by compose's own label for whatever is left -- containers, networks and volumes --
        and by the install label for the boxes and run networks its runner made. Nothing depends on
        N's first run having written its teardown script: it may have died before it did. Each step
        that fails or runs past its bound is reported and the rest still run; the private directory,
        which holds the root key, is removed last whatever happened before it."""
        left: list[str] = []

        def attempt(what: str, step) -> None:
            try:
                step()
            except Exception as exc:  # noqa: BLE001 -- best effort: report, then the next step
                left.append(f"{what}: {type(exc).__name__}: {str(exc)[:160]}")
                print(f"WARN teardown: {what}: {type(exc).__name__}", flush=True)

        try:
            if self.owned:
                if self.files:
                    attempt("compose down", lambda: self.dc("down", "-v", "--remove-orphans", "-t", "5", timeout=600))
                for label in (f"label=com.docker.compose.project={self.project}",
                              f"label=org.openagenticframework.install={self.project}"):
                    for kind, rm in ((["ps", "-aq"], ["rm", "-fv"]), (["network", "ls", "-q"], ["network", "rm"]),
                                     (["volume", "ls", "-q"], ["volume", "rm"])):
                        def remove(kind=kind, rm=rm, label=label) -> None:
                            found = sh(["docker", *kind, "--filter", label], timeout=60)
                            if found.returncode != 0:
                                raise GateError(f"docker {' '.join(kind)} exited {found.returncode}")
                            ids = found.stdout.split()
                            if ids:
                                sh(["docker", *rm, *ids], timeout=300)
                        attempt(f"docker {kind[0]} {label}", remove)

                def remaining() -> None:
                    objects = project_objects(self.project)
                    if objects is None:
                        raise GateError("could not list what is left of the project")
                    if objects:
                        raise GateError(f"{len(objects)} object(s) of {self.project} left")
                attempt("what is left", remaining)
                attempt("the keep directory", lambda: shutil.rmtree(self.keep_dir, ignore_errors=True))
        finally:
            if self.made_priv:
                shutil.rmtree(self.priv, ignore_errors=True)
                if self.priv.exists():
                    left.append(f"{self.priv} left")
        return left


def claim(project: str) -> None:
    """Record that this run owns ``project``, once the guard found it new: the workflow's cleanup
    backstop removes a project only when it is named here ($OAF_UPGRADE_CREATED), so a refused name
    -- a previous run's leftovers, or somebody's stack -- is never touched by it."""
    path = os.environ.get("OAF_UPGRADE_CREATED", "")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(project + "\n")


def _interrupt(signum, _frame):
    raise Interrupted(signal.Signals(signum).name)


def main() -> int:
    signal.signal(signal.SIGTERM, _interrupt)
    signal.signal(signal.SIGINT, _interrupt)
    project = os.environ.get("OAF_UPGRADE_PROJECT") or f"oaf-smoke-upg-{os.getpid()}"
    old_ref = os.environ.get("OAF_UPGRADE_OLD_REF") or OLD_REF
    results: list[tuple[str, str, str]] = []
    run = None

    def line(state: str, name: str, why: str = "") -> None:
        results.append((state, name, why))
        print(f"{state} {name}" + (f": {why}" if why else ""), flush=True)

    steps = [("N installed and used", "use_old"), ("upgrade", "upgrade"),
             ("descriptor readers agree with the runner", "descriptors"), ("data kept", "data_kept"),
             ("a new conversation answers", "new_conversation"), ("the agent runs on the new engine", "agent_run")]
    try:
        check_project(project, project_objects(project))
        run = Upgrade(project, old_ref)
        run.take()
        run.old_tree()
        pins = sh([sys.executable, "-I", "scripts/check_upgrade_pins.py", str(run.old / "release.yaml"), "release.yaml"],
                  timeout=60, cwd=ROOT)
        crossed = covers(pins.stdout)
        if not {"box", "engines"} <= crossed:
            raise NotRun(f"{old_ref} to this checkout covers {', '.join(sorted(crossed)) or 'nothing'}, not box and engines")
        print(f"upgrade-e2e: {old_ref} -> this checkout, covers {', '.join(sorted(crossed))}; project {project}", flush=True)
        run.make_root(engine_image(run.old / "release.yaml"))
        run.install_old()
        for i, (name, step) in enumerate(steps):
            try:
                line("PASS", name, getattr(run, step)())
            except GateError as exc:
                line("FAIL", name, str(exc))
                for later, _ in steps[i + 1:]:
                    line("NOT RUN", later, f"after the FAIL of '{name}'")
                break
        else:
            print(f"INFO the conversation started on N, sent a message after the upgrade: {run.old_conversation()}", flush=True)
    except NotRun as exc:
        line("NOT RUN", "upgrade across box and engines", str(exc))
    except (GateError, Interrupted) as exc:
        line("FAIL", "N installed and used" if not results else "upgrade across box and engines", str(exc))
    finally:
        if run is not None:
            for why in run.teardown():
                line("FAIL", "teardown", why)
    ok = bool(results) and all(state == "PASS" for state, _, _ in results) and len(results) >= len(steps)
    print(f"upgrade-e2e: {'PASS' if ok else 'FAIL'}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
