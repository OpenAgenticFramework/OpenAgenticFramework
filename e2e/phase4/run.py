# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the phase 4 workflow suite's install
(test_phase4_setup.py).

`scripts/first_run.sh` runs this when `OAF_FIRSTRUN_SUITE=phase4`, with e2e/first_run at /e2e,
e2e/diagnostic at /e2e-diag (whose drive the setup reuses) and this directory at /e2e-phase4.
`python3 -I` puts none of them on the import path, so all are added here, explicitly.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-diag", "/e2e-phase4"]
unittest.main(module=None, argv=["phase4-setup", "discover", "-s", "/e2e-phase4", "-p", "test_phase4_setup.py", "-v"])
