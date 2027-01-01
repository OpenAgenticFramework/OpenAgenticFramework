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

from typing import Callable, Protocol

__all__ = ["COMPOSE_PROJECT_LABEL", "MANAGED_LABEL", "INSTALL_LABEL", "container_ids", "filters"]

# Mirrored from oaf-runner's docker backend. `test_phase3_exit_tools.py` reads them back out of
# that file and fails if they drift, so this is a checked copy rather than a comment asking
# somebody to keep two places in step.
COMPOSE_PROJECT_LABEL = "com.docker.compose.project"
MANAGED_LABEL = "org.openagenticframework.managed"
INSTALL_LABEL = "org.openagenticframework.install"
MANAGED_BY = "oaf-runner"


class _Docker(Protocol):
    def __call__(self, *args: str) -> str: ...


def filters(project: str) -> list[list[str]]:
    """The `docker ps` filter sets, one per population. Separate calls, not one `ps`: Docker ANDs
    repeated `--filter label=` arguments, so asking for both in a single call would return the
    containers that are in the stack *and* owned by the runner -- which is none of them."""
    return [
        [f"label={COMPOSE_PROJECT_LABEL}={project}"],
        [f"label={MANAGED_LABEL}={MANAGED_BY}", f"label={INSTALL_LABEL}={project}"],
    ]


def container_ids(docker: Callable[..., str], project: str) -> list[str]:
    """Every container id either population names, in a stable order and never twice.

    `docker` is a callable taking `docker`'s own arguments and returning stdout, so this is
    testable without a daemon."""
    seen: dict[str, None] = {}
    for flt in filters(project):
        args = ["ps", "-aq"]
        for one in flt:
            args += ["--filter", one]
        for cid in docker(*args).split():
            seen.setdefault(cid, None)
    return list(seen)
