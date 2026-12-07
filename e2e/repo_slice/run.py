# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the repo slice: the hash-pinned packages, then the test.

`scripts/first_run.sh` runs this when `OAF_FIRSTRUN_SUITE=repo_slice`, with e2e/first_run mounted at
/e2e (whose setup drive the test reuses) and this directory at /e2e-repo. `python3 -I` puts neither on
the import path, so all three places are added here, explicitly.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-repo"]
unittest.main(module=None, argv=["repo-slice", "discover", "-s", "/e2e-repo", "-p", "test_repo_slice.py", "-v"])
