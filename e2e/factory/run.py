# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the factory E2E: the hash-pinned packages, then the test.

`scripts/first_run.sh` runs this when `OAF_FIRSTRUN_SUITE=factory`, with e2e/first_run mounted at
/e2e (whose setup drive the test reuses), e2e/repo_slice at /e2e-repo (whose API helpers and box
probe client it reuses), and this directory at /e2e-factory. `python3 -I` puts none of them on the
import path, so all four places are added here, explicitly.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-repo", "/e2e-factory"]
unittest.main(module=None, argv=["factory", "discover", "-s", "/e2e-factory", "-p", "test_factory.py", "-v"])
