# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the diagnostic run: the hash-pinned packages, then the test.

`scripts/first_run.sh` runs this when `OAF_FIRSTRUN_SUITE=diagnostic`, with e2e/first_run mounted at
/e2e (whose setup drive the test reuses) and this directory at /e2e-diag. `python3 -I` puts neither
on the import path, so all three places are added here, explicitly.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-diag"]
unittest.main(module=None, argv=["diagnostic", "discover", "-s", "/e2e-diag", "-p", "test_diagnostic.py", "-v"])
