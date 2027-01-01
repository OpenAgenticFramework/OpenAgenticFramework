# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Which containers the phase 3 exit secret scan reads (dotclaude#12).

    from scan_population import container_ids
    for cid in container_ids(p.docker, p.project): ...

Exit line 3 scans what the platform kept of a run for a planted token. It used to enumerate
``label=com.docker.compose.project=<project>`` alone, which names the stack's own services and
**cannot name a box**: ``oaf-runner`` labels a box ``org.openagenticframework.managed=oaf-runner``
plus ``org.openagenticframework.install=<id>``, and names it ``oaf-box-run_<id>-...``. It sets no
compose label at all (``oaf-runner/src/oaf_runner/backends/docker.py``, ``_owner_labels`` and the
box's create body). So every green scan was a statement about the stack, and the one place a
secret reaches a model was outside the population.

**This is a population bug, not a timing one.** Widening any window does not fix it.

Two filters, neither a list of container kinds:

1. the compose project's own services, as before;
2. everything ``oaf-runner`` says it owns for this installation -- its ``MANAGED_LABEL``, which is
   how ``list_boxes`` and the sweeper find the runner's objects, narrowed to this install.

The second is deliberately not ``org.openagenticframework.run=<run_id>``. A run id would have to be
threaded to every caller and would silently miss any object the runner labels differently -- the
workspace-capture container, the workflow scratch and code pair. Asking the runner's own
ownership labels means a container family added later is in the population without anybody
remembering to add it here. ``install_id`` defaults to the compose project
(``oaf_runner/settings.py``), so on a test stack the two filters share one value.

Exited containers count: ``-a``. A box is reaped seconds after it exits, so a scan that only saw
the living would be a race, and the interesting box is usually the one that has gone.
"""

from __future__ import annotations

import subprocess
from typing import Callable

__all__ = ["COMPOSE_PROJECT_LABEL", "MANAGED_LABEL", "INSTALL_LABEL", "Gone",
           "container_ids", "container_name", "filters", "populations", "read_log"]

# Mirrored from oaf-runner's docker backend. `test_phase3_exit_tools.py` reads them back out of
# that file and fails if they drift, so this is a checked copy rather than a comment asking
# somebody to keep two places in step.
COMPOSE_PROJECT_LABEL = "com.docker.compose.project"
MANAGED_LABEL = "org.openagenticframework.managed"
INSTALL_LABEL = "org.openagenticframework.install"
MANAGED_BY = "oaf-runner"


def filters(project: str) -> list[list[str]]:
    """The `docker ps` filter sets, one per population. Separate calls, not one `ps`: Docker ANDs
    repeated `--filter label=` arguments, so asking for both in a single call would return the
    containers that are in the stack *and* owned by the runner -- which is none of them."""
    return [
        [f"label={COMPOSE_PROJECT_LABEL}={project}"],
        [f"label={MANAGED_LABEL}={MANAGED_BY}", f"label={INSTALL_LABEL}={project}"],
    ]


def populations(docker: Callable[..., str], project: str) -> tuple[list[str], list[str]]:
    """``(stack ids, runner-owned ids)``, from one pass of the two queries.

    Both are returned together because the caller needs the union to scan and the second list to
    say how many boxes it read, and asking twice would be two different moments: a box reaped in
    between would be scanned and then reported as absent, or a box started in between reported as
    scanned when it was not. One enumeration, one answer.

    `docker` is a callable taking `docker`'s own arguments and returning stdout, so this is
    testable without a daemon."""
    out: list[list[str]] = []
    for flt in filters(project):
        args = ["ps", "-aq"]
        for one in flt:
            args += ["--filter", one]
        out.append(docker(*args).split())
    return out[0], out[1]


def container_ids(docker: Callable[..., str], project: str) -> list[str]:
    """Every container id either population names, in a stable order and never twice."""
    seen: dict[str, None] = {}
    for group in populations(docker, project):
        for cid in group:
            seen.setdefault(cid, None)
    return list(seen)



class Gone(Exception):
    """The container was enumerated and then removed before it could be read."""


# Docker's wording for a container that is not there, from `inspect` and from `logs`. Matched on
# lowercased text so a casing change on either command does not turn a gone box into a hard error.
_GONE = ("no such object", "no such container")


def _gone(text: str) -> bool:
    low = text.lower()
    return any(word in low for word in _GONE)


def docker_logs(cid: str, timeout: float = 120) -> tuple[int, str]:
    """`(returncode, stdout + stderr)` for `docker logs`. **Both streams**: a container that logs
    to stderr -- most of them -- would otherwise be scanned as if it had said nothing."""
    done = subprocess.run(["docker", "logs", cid], capture_output=True, text=True, timeout=timeout)
    return done.returncode, done.stdout + done.stderr


def container_name(docker: Callable[..., str], cid: str) -> str:
    """The container's name, or ``Gone``. Separate from ``read_log`` so a caller can decide to
    skip a container **before** paying to read it: the forge stub holds the token by design, and
    folding the two together made a timeout on a deliberately excluded container fail the scan."""
    try:
        return docker("inspect", "--format", "{{.Name}}", cid).strip().lstrip("/")
    except Exception as exc:                      # Platform.docker raises AssertionError
        if _gone(str(exc)):
            raise Gone(cid) from None
        raise


def read_log(docker: Callable[..., str], cid: str,
             logs: Callable[[str], tuple[int, str]] = docker_logs) -> str:
    """The container's log text, or raise ``Gone``.

    The population now holds boxes, and a box is removed seconds after its run ends, so a
    container can disappear between the ``ps`` that listed it and the read that follows.

    The caller must not record that as an empty log. `docker logs` on a removed container exits
    non-zero and prints ``No such container`` to stderr, and the previous code ignored the exit
    code and stored that sentence as the container's log -- which scans clean. That turns *I could
    not read this* into *there was nothing in it*, the one reading a secret scan must never make.
    Compose services do not vanish mid-run, so this was unreachable until the population widened.

    Any other docker failure is a real fault and is raised, not swallowed."""
    code, text = logs(cid)
    if code != 0:
        if _gone(text):
            raise Gone(cid) from None
        raise AssertionError(f"docker logs {cid} exited {code}: {text.strip()[-300:]}")
    return text

# **A box reaped before `populations` runs is in neither list and is not scanned**, and nothing
# reports it missing: there is no record of a container that was already gone. Reading inside a
# live box, and keeping one alive long enough to do it, is OpenAgenticFramework#250. Until that
# lands, box coverage is whatever the sweeper has not yet taken, which is why the exit run prints
# the number it read instead of implying it read them all.
