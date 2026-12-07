# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image for the separate-hosts gate: the hash-pinned packages, then the test.

`tests/topology/run.sh` runs this with e2e/first_run mounted at /e2e (the setup drive), e2e/diagnostic
at /e2e-diag (the diagnostic run it reuses) and this directory at /e2e-topo. `python3 -I` puts none
on the import path, so all are added here, explicitly.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e", "/e2e-diag", "/e2e-topo"]
unittest.main(module=None, argv=["topology", "discover", "-s", "/e2e-topo", "-p", "test_topology.py", "-v"])
