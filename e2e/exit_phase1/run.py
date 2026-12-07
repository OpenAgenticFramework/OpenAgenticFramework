# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the phase 1 exit run: the hash-pinned packages, then the test.

`scripts/first_run.sh` runs this when `OAF_FIRSTRUN_SUITE=exit_phase1` (set by tests/exit/phase1.sh),
with e2e/first_run mounted at /e2e (whose setup drive and helpers the test reuses) and this directory
at /e2e-exit. `python3 -I` puts neither on the import path, so all three places are added here.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-exit"]
unittest.main(module=None, argv=["exit-phase1", "discover", "-s", "/e2e-exit", "-p", "test_exit_phase1.py", "-v"])
