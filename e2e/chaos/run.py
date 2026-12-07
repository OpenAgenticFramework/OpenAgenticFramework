# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the chaos suite's install (test_chaos_setup.py).

`scripts/first_run.sh` runs this when `OAF_FIRSTRUN_SUITE=chaos`, with e2e/first_run at /e2e,
e2e/diagnostic at /e2e-diag (whose drive and provider the setup reuses) and this directory at
/e2e-chaos. `python3 -I` puts none of them on the import path, so all are added here, explicitly.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-diag", "/e2e-chaos"]
unittest.main(module=None, argv=["chaos-setup", "discover", "-s", "/e2e-chaos", "-p", "test_chaos_setup.py", "-v"])
