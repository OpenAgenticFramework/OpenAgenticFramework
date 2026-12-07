# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the packages suite: the hash-pinned packages, then the test.

`scripts/first_run.sh` runs this when `OAF_FIRSTRUN_SUITE=packages`, with e2e/first_run at /e2e,
e2e/agent_slice at /e2e-slice (the setup drive and helpers this suite reuses) and this directory at
/e2e-packages. `python3 -I` puts none of them on the import path, so they are added here.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-slice", "/e2e-packages"]
unittest.main(module=None, argv=["packages", "discover", "-s", "/e2e-packages", "-p", "test_packages.py", "-v"])
