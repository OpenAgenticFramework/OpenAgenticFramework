# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The chaos suite's harness (phase 2 Task 3c, OpenAgenticFramework#72; exit check E5).

Runs on the HOST, against the whole compose set of one throwaway install that
`scripts/first_run.sh` (`OAF_FIRSTRUN_SUITE=chaos`) brought up and set up through a real browser.
Never run it by hand against a stack you care about: it kills that stack's containers.

What it is handed, by environment (first_run.sh sets every one):

  OAF_CHAOS_HANDOFF     the 0600 file the setup wrote: `{api_key, provider_id}`; read once, deleted
  OAF_CHAOS_PROJECT     the compose project (the install id the runner labels its boxes with)
  OAF_CHAOS_COMPOSE     the compose file arguments, one per line (`-f`, path, ..., `--profile`, ...)
  OAF_CHAOS_API_URL / OAF_CHAOS_UI_URL / OAF_CHAOS_SINK_URL
  OAF_CHAOS_REPEAT      repetitions per scenario (default 10, the ticket's)
  OAF_CHAOS_SCENARIOS   comma-separated scenario names to run (default: all four)

**What is real.** Every service of the release's compose.yaml on its pinned digest, the real
diagnostic box image, the real runner and its sweeper, the broker, Postgres. The only stand-in is
the outside world: the diag-sink, whose per-key effect counter (`GET /sink/effects`) is what "a step
ran twice" is measured on.

**Reading the database.** The box and run checks read `m10_runner.boxes` as the Postgres superuser
through `docker exec ... psql` on the install's own database container, the way
e2e/exit_phase1/db_fixture.py does. A test reading another module's table is the test's own view,
not a platform path; nothing is written.

The API key is a bearer value: it goes in an `Authorization` header and nowhere else, and no message
here quotes a response body that could hold one.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

import pytest

SCENARIOS = (
    "chaos_kill_orchestrator_mid_step",
    "chaos_kill_box_mid_step",
    "chaos_drop_database_connection_30s",
    "chaos_restart_whole_platform_mid_run",
)

# The test's own services, which the platform restart must not kill: the sink holds the effect
# counter in memory, and it is the outside world, which does not restart with the platform.
TEST_SERVICES = frozenset({"diag-sink", "provider-stub", "mail-catcher"})

LABEL_MANAGED = "org.openagenticframework.managed=oaf-runner"
LABEL_INSTALL = "org.openagenticframework.install"
LABEL_RUN = "org.openagenticframework.run"

DIAGNOSTIC = {"kind": "diagnostic", "id": "diagnostic", "version": 1}
TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.exit(f"{name} is not set; the chaos suite runs only through scripts/first_run.sh "
                    "(OAF_FIRSTRUN_SUITE=chaos)", returncode=4)
    return value


def run_hex(run_id: str) -> str:
    """A run id in any of its forms (`run_<hex>`, a dashed uuid) as 32 lower-case hex."""
    return run_id.removeprefix("run_").replace("-", "").lower()


# --------------------------------------------------------------------------- collection


def pytest_collection_modifyitems(config, items):
    wanted = [s.strip() for s in os.environ.get("OAF_CHAOS_SCENARIOS", "").split(",") if s.strip()]
    unknown = sorted(set(wanted) - set(SCENARIOS))
    if unknown:
        raise pytest.UsageError(f"OAF_CHAOS_SCENARIOS names unknown scenarios {unknown}; known: {SCENARIOS}")
    if not wanted:
        return
    keep, drop = [], []
    for item in items:
        name = item.originalname if hasattr(item, "originalname") else item.name
        (keep if name.removeprefix("test_") in wanted else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def pytest_generate_tests(metafunc):
    if "rep" in metafunc.fixturenames:
        repeat = int(os.environ.get("OAF_CHAOS_REPEAT", "10"))
        if not 1 <= repeat <= 50:
            raise pytest.UsageError("OAF_CHAOS_REPEAT is 1-50")
        metafunc.parametrize("rep", range(1, repeat + 1), ids=lambda r: f"rep{r:02d}")


# --------------------------------------------------------------------------- the platform


@dataclass
class Platform:
    api_url: str
    ui_url: str
    sink_url: str
    project: str
    compose: list[str]
    api_key: str = field(repr=False)
    provider_id: str = ""

    # ------------------------------------------------------------------ API

    def api(self, method: str, path: str, body: object | None = None, timeout: float = 15) -> tuple[int, object]:
        """One API call with the suite's key. A connection failure is status 0 (the platform may be
        down on purpose); the caller decides what that means."""
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api_url + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.api_key}")
        req.add_header("Origin", self.ui_url)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError:
            return 0, None
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    @staticmethod
    def code(body: object) -> str:
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            return str(body["error"].get("code"))
        return ""

    def wait_ready(self, bound_s: float) -> None:
        """The public API answers `/readyz` 200 and an authenticated read, within the bound."""
        deadline = time.monotonic() + bound_s
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(self.api_url + "/readyz", timeout=3) as resp:
                    ready = resp.status == 200
            except OSError:
                ready = False
            if ready and self.api("GET", "/v1/tenant", timeout=5)[0] == 200:
                return
            time.sleep(1)
        raise AssertionError(f"the platform was not ready within {bound_s:g} s")

    def run_status(self, run_id: str) -> dict | None:
        status, run = self.api("GET", f"/v1/runs/{run_id}", timeout=5)
        return run if status == 200 and isinstance(run, dict) else None

    # ------------------------------------------------------------------ the sink

    def sink_effects(self) -> dict:
        try:
            with urllib.request.urlopen(self.sink_url + "/sink/effects", timeout=5) as resp:
                return json.loads(resp.read())
        except (OSError, ValueError) as exc:
            raise AssertionError(f"could not read the diag-sink's effect counter: {type(exc).__name__}") from None

    # ------------------------------------------------------------------ docker

    def docker(self, *args: str, timeout: float = 120, check: bool = True) -> str:
        done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        if check and done.returncode != 0:
            raise AssertionError(f"docker {args[0]} {args[1] if len(args) > 1 else ''} exited "
                                 f"{done.returncode}: {done.stderr.strip()[-300:]}")
        return done.stdout

    def dc(self, *args: str, timeout: float = 300, check: bool = True) -> str:
        return self.docker("compose", "-p", self.project, *self.compose, *args, timeout=timeout, check=check)

    def service_containers(self, *services: str) -> list[str]:
        """Every container of each named service, flattened; at least one each.

        A service stopped being one container when the run worker gained `replicas: 2`
        (glue#460). The callers here kill a set and start it again, which is right for any
        number -- but **zero stays an error**: `docker kill` with no argument fails, and a
        caller that silently killed nothing would read as a landed fault.
        """
        out = []
        for service in services:
            ids = self.docker("ps", "-aq", "--no-trunc",
                              "--filter", f"label=com.docker.compose.project={self.project}",
                              "--filter", f"label=com.docker.compose.service={service}").split()
            if not ids:
                raise AssertionError(f"no {service} container in {self.project}")
            out.extend(ids)
        return out

    def service_container_map(self, *services: str) -> dict[str, list[str]]:
        """The same, keyed by service, for a caller that must know which id is whose."""
        return {s: self.service_containers(s) for s in services}

    def platform_services(self) -> list[str]:
        """The install's running services: every running container of the project but the test's."""
        out = self.docker("ps", "--filter", f"label=com.docker.compose.project={self.project}",
                          "--format", '{{.Label "com.docker.compose.service"}}')
        return sorted({s for s in out.split() if s and s not in TEST_SERVICES})

    def boxes_on_daemon(self) -> list[dict]:
        """The docker backend's list: every container the runner labelled as this install's.
        `oaf_runner.backends.docker` selects on exactly these labels (`DockerBackend.is_mine`)."""
        out = self.docker("ps", "-a", "--no-trunc", "--filter", f"label={LABEL_MANAGED}",
                          "--filter", f"label={LABEL_INSTALL}={self.project}",
                          "--format", '{{.ID}}\t{{.Names}}\t{{.Label "' + LABEL_RUN + '"}}\t{{.State}}')
        rows = []
        for line in out.splitlines():
            cid, name, run, state = (line.split("\t") + ["", "", "", ""])[:4]
            rows.append({"id": cid, "name": name, "run": run_hex(run), "state": state})
        return rows

    def networks_on_daemon(self) -> list[dict]:
        out = self.docker("network", "ls", "--no-trunc", "--filter", f"label={LABEL_MANAGED}",
                          "--filter", f"label={LABEL_INSTALL}={self.project}",
                          "--format", '{{.ID}}\t{{.Name}}\t{{.Label "' + LABEL_RUN + '"}}')
        rows = []
        for line in out.splitlines():
            nid, name, run = (line.split("\t") + ["", "", ""])[:3]
            rows.append({"id": nid, "name": name, "run": run_hex(run)})
        return rows

    def box_rows(self) -> list[dict]:
        """`m10_runner.boxes`, read as the superuser on the install's own database container."""
        pg = self.service_containers("postgres")[0]
        sql = ("SELECT replace(run_id::text, '-', ''), status, backend_ref, coalesce(network_id, '') "
               "FROM m10_runner.boxes")
        out = self.docker("exec", "-i", pg, "psql", "-U", "postgres", "-d", "oaf", "-X", "-q", "-A", "-t",
                          "-F", "\t", "-v", "ON_ERROR_STOP=1", "-c", sql, timeout=30)
        rows = []
        for line in out.splitlines():
            if line.strip():
                run, status, ref, net = (line.split("\t") + ["", "", "", ""])[:4]
                rows.append({"run": run, "status": status, "ref": ref, "network": net})
        return rows


@pytest.fixture(scope="session")
def platform() -> Platform:
    handoff = _env("OAF_CHAOS_HANDOFF")
    try:
        with open(handoff) as f:
            data = json.load(f)
    finally:
        try:
            os.remove(handoff)
        except OSError:
            pass
    p = Platform(
        api_url=_env("OAF_CHAOS_API_URL").rstrip("/"),
        ui_url=_env("OAF_CHAOS_UI_URL").rstrip("/"),
        sink_url=_env("OAF_CHAOS_SINK_URL").rstrip("/"),
        project=_env("OAF_CHAOS_PROJECT"),
        compose=[a for a in _env("OAF_CHAOS_COMPOSE").splitlines() if a],
        api_key=data["api_key"],
        provider_id=data["provider_id"],
    )
    p.wait_ready(120)
    return p
