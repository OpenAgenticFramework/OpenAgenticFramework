# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The packages suite's refusal probe, run INSIDE the stack's `runner` container (oaf-kernel#185).

Done-when (2): a run asking for a package its version does not pin is refused, with the same
answer whether or not the package exists. A real box never asks for one -- the orchestrator builds
the spec from the same frozen pins `get_run_pins` reads -- so this makes the ask itself, the way
the runner's box start does: as service `runner` (this container's own token), under a live run's
own credential, against `api-internal`'s M05 `package_mounts` and M18
`get_installation_object_for_run`.

The run credential comes from claiming the run (`oaf.claim_run()`, on this container's own
`oaf_worker` login) while the fixture holds the orchestrator's worker stopped, so the claim is the
one queued run the test started and nothing else holds it. The claimed run is left to the reaper.

stdin: {"run_id": "run_...", "pinned": PIN, "unpinned": PIN, "absent": PIN}, a PIN being
{"package", "version", "identity_digest"}. Prints one JSON object of outcomes: codes, statuses and
counts only, never a credential, a handle's bytes or a token -- plus, for each refusal, the whole
error body the listener sent, less the fields in `PER_REQUEST`, so the test compares two refusals
in full rather than by code. Any exception that is not the client's `ApiError` from a response this
probe recorded is reported as such, and the test fails on it.
"""

import asyncio
import json
import sys

import httpx

from oaf_kernel.context import Actor, TenantContext
from oaf_kernel.contracts.m05_tools import PackageMountsRequest, ToolsInternalV1
from oaf_kernel.contracts.m09_orchestrator import PackagePin
from oaf_kernel.contracts.m18_files import FilesInternalV1, GetInstallationObjectForRun
from oaf_kernel.db import bind_credential, no_tenant_transaction
from oaf_kernel.errors import ApiError
from oaf_kernel.ids import from_uuid, new_id
from oaf_kernel.internal import internal_client
from pydantic import SecretStr
from sqlalchemy import text

from oaf_runner.app import _engine
from oaf_runner.settings import Settings


#: The error-body fields that differ per request by design and nothing else: dropped before two
#: refusals are compared. Every other field (code, message, message_key, details, and any field a
#: later release adds) is compared.
PER_REQUEST = ("request_id",)


class Recording(httpx.AsyncBaseTransport):
    """The client's transport, keeping the last response's status and body so a refusal can be
    reported whole: the kernel's client keeps only the code, the status and the details."""

    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()
        self.last: tuple[int, bytes] | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.last = None
        response = await self._inner.handle_async_request(request)
        body = await response.aread()
        await response.aclose()
        if response.headers.get("content-encoding"):
            raise RuntimeError("an encoded response body; the probe compares plain bodies only")
        self.last = (response.status_code, body)
        return httpx.Response(response.status_code, headers=response.headers, content=body,
                              request=request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def _outcome(exc: BaseException | None, recorded: Recording, **extra: object) -> dict:
    if exc is None:
        return {"ok": True, **extra}
    if not isinstance(exc, ApiError) or recorded.last is None:
        # Not a refusal the listener answered: a transport fault, a parse error, a bug here.
        return {"ok": False, "exception": type(exc).__name__}
    status, raw = recorded.last
    try:
        error = json.loads(raw)["error"]
    except (ValueError, KeyError, TypeError):
        return {"ok": False, "exception": "ApiError", "code": exc.code, "status": status,
                "body": None}
    body = {k: v for k, v in error.items() if k not in PER_REQUEST}
    return {"ok": False, "exception": "ApiError", "code": exc.code, "status": status, "body": body}


async def main() -> dict:
    ask = json.load(sys.stdin)
    settings = Settings()
    engine = _engine(settings)
    try:
        async with no_tenant_transaction(engine) as conn:
            row = (await conn.execute(text("SELECT * FROM oaf.claim_run()"))).one_or_none()
    finally:
        await engine.dispose()
    if row is None:
        return {"claimed": None}
    run_id = from_uuid(row.run_id, "run")
    if run_id != ask["run_id"]:
        return {"claimed": "another run"}  # never probe under a run the test did not start
    ctx = TenantContext(
        tenant_id=from_uuid(row.tenant_id, "ten"),
        actor=Actor(kind="run", id=run_id),
        credential="run",
        credential_hash=SecretStr(row.run_token_hash),
        source="system",
        request_id=new_id("req"),
    )
    token = settings.service_token()
    recorded = Recording()
    tools = internal_client(ToolsInternalV1, settings.api_internal_url, token, transport=recorded)
    files = internal_client(FilesInternalV1, settings.api_internal_url, token, transport=recorded)
    result: dict = {"claimed": "the test's run"}
    try:
        for label in ("pinned", "unpinned", "absent"):
            pin = PackagePin(**ask[label])
            try:
                with bind_credential(ctx):
                    answer = await tools.package_mounts(PackageMountsRequest(packages=[pin]))
                mounts = list(answer.mounts)
                result[f"mounts_{label}"] = _outcome(
                    None, recorded, mounts=len(mounts),
                    certificates=sum(len(m.certificate_objects) for m in mounts),
                    archive_is_identity=all(m.archive_object == pin.identity_digest for m in mounts))
            except Exception as exc:  # noqa: BLE001 - every outcome is reported, none raised
                result[f"mounts_{label}"] = _outcome(exc, recorded)
            try:
                with bind_credential(ctx):
                    chunk = await files.get_installation_object_for_run(GetInstallationObjectForRun(
                        package_digest=pin.identity_digest, kind="extension_archive",
                        identity_digest=pin.identity_digest, offset=0, length=1))
                result[f"archive_{label}"] = _outcome(None, recorded, size=chunk.size)
            except Exception as exc:  # noqa: BLE001
                result[f"archive_{label}"] = _outcome(exc, recorded)
    finally:
        await tools.aclose()
        await files.aclose()
        await recorded.aclose()
    return result


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main())))
