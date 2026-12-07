# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Entry point inside the Playwright image: the hash-pinned packages from /tmp/pkgs, then the test.

`scripts/first_run.sh` installs `requirements.txt` into /tmp/pkgs and runs this with `python3 -I`,
which puts neither the script's directory nor the working directory on the import path; both
places this needs are added here, explicitly.
"""

import sys
import unittest

sys.path[:0] = ["/tmp/pkgs", "/e2e"]
unittest.main(module=None, argv=["first-run", "discover", "-s", "/e2e", "-p", "test_first_run.py", "-v"])
