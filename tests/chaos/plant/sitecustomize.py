# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The chaos suite's negative control: an orchestrator that skips the operation ledger.

Mounted into the orchestrator's two processes ONLY by tests/chaos/plant.compose.yaml, which first_run.sh
adds only when `OAF_CHAOS_PLANT=skip_ledger`; the release's compose.yaml never names it. Python
imports `sitecustomize` at start-up from `PYTHONPATH`, so the pinned image runs unchanged code with
one method replaced in its own process.

The plant: `OperationLedgerService.begin_operation` still records what it records, but its answer
is never consulted -- a `reconcile` or `return_result` decision (the ledger saying "this call may
already have happened") becomes `proceed`. A resumed box then makes its in-flight effect again,
which is the double effect `chaos_kill_box_mid_step` must catch.
"""

import os

if os.environ.get("OAF_CHAOS_PLANT") == "skip_ledger":
    from oaf_orchestrator.ledger.service import OperationLedgerService

    _begin = OperationLedgerService.begin_operation

    async def _skip_ledger(self, ctx, intent):
        decision = await _begin(self, ctx, intent)
        if decision.action in ("reconcile", "return_result"):
            return decision.model_copy(update={"action": "proceed", "entry": None})
        return decision

    OperationLedgerService.begin_operation = _skip_ledger
    print("chaos plant: skip_ledger is ACTIVE in this process (negative control only)", flush=True)
