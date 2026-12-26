# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""No browser test on the host's network sees Docker's network changes (OpenAgenticFramework#137).

Chromium drops its waiting requests with ERR_NETWORK_CHANGED when an interface comes or goes, and
parallel installs add and remove them all the time. Each browser container therefore runs under a
profile that denies the netlink socket. This checks the profile and that every such run names it;
that Chromium then stays up is a property of the browser and needs a container to show.
"""

from __future__ import annotations

import json
import pathlib
import re
import socket
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROFILE = ROOT / "e2e" / "first_run" / "no-network-events.seccomp.json"
#: From `docker run` to the browser image, in shell and in a Python argument list.
RUN = re.compile(r'(?:docker run|"docker", "run")(?:(?!docker run|"docker", "run").)*?PLAYWRIGHT_IMAGE', re.S)


def browser_runs() -> dict[str, str]:
    found = {}
    for folder in ("scripts", "tests"):
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix not in (".sh", ".py") or path == pathlib.Path(__file__).resolve():
                continue
            for n, run in enumerate(RUN.findall(path.read_text(encoding="utf-8"))):
                if re.search(r'--network(?: |", ")host', run):
                    found[f"{path.relative_to(ROOT)}#{n}"] = run
    return found


class BrowserNetworkEvents(unittest.TestCase):
    def test_the_profile_denies_netlink_and_nothing_else(self) -> None:
        profile = json.loads(PROFILE.read_text(encoding="utf-8"))
        self.assertEqual(profile["defaultAction"], "SCMP_ACT_ALLOW")
        (rule,) = profile["syscalls"]
        self.assertEqual((rule["names"], rule["action"]), (["socket"], "SCMP_ACT_ERRNO"))
        self.assertEqual(rule["args"], [{"index": 0, "value": int(socket.AF_NETLINK), "op": "SCMP_CMP_EQ"}])

    def test_every_browser_on_the_host_network_runs_under_it(self) -> None:
        runs = browser_runs()
        files = {name.split("#")[0] for name in runs}
        self.assertLessEqual({"scripts/first_run.sh", "tests/topology/run.sh"}, files)
        self.assertGreaterEqual(len(files), 7, files)
        for name, run in runs.items():
            with self.subTest(run=name):
                if "${BROWSER_SECURITY[@]}" in run:
                    run = (ROOT / name.split("#")[0]).read_text(encoding="utf-8").split("BROWSER_SECURITY=(")[1]
                    run = run.split(")")[0]
                self.assertIn(PROFILE.name, run)
                self.assertIn("no-new-privileges", run)


if __name__ == "__main__":
    unittest.main()
