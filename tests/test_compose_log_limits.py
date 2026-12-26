# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Every service in every compose file we ship caps its log (OpenAgenticFramework#172).

Docker's default log driver has no size cap, so one service without a limit can fill the host's
disk. The services are read from each file, so one added later is checked without a list to update.
"""

from __future__ import annotations

import pathlib
import re
import unittest

import test_release_manifest as release

ROOT = pathlib.Path(__file__).resolve().parents[1]
#: Test overlays, never part of an install.
NOT_SHIPPED = ("tests", "e2e")
SERVICE = re.compile(r"  [^\s#][^#]*:\s*(#.*)?")
CAP = re.compile(r'    logging: \{driver: json-file, options: \{max-size: "\d+m", max-file: "\d+"\}\}')


def shipped() -> dict[str, str]:
    """Every compose file in the repository outside the test folders, by path."""
    found = {}
    for path in [*ROOT.rglob("*.yaml"), *ROOT.rglob("*.yml")]:
        parts = path.relative_to(ROOT).parts
        if parts[0] in NOT_SHIPPED or "node_modules" in parts or any(p.startswith(".") for p in parts):
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"(?m)^services:", text):
            found[str(path.relative_to(ROOT))] = text
    return found


def caps(text: str) -> dict[str, int]:
    """How many log caps each service has."""
    out: dict[str, int] = {}
    inside, name = False, ""
    for line in text.splitlines():
        if re.match(r"[^\s#]", line):
            inside = line.startswith("services:")
        elif inside and SERVICE.fullmatch(line):
            name = line.split(":")[0].strip().strip("\"'")
            out[name] = 0
        elif inside and name and CAP.fullmatch(line):
            out[name] += 1
    return out


class LogLimits(unittest.TestCase):
    def test_every_service_we_ship_caps_its_log(self) -> None:
        files = shipped()
        self.assertIn("compose.yaml", files)
        # And a release that emits every service the generator knows, pinned today or not.
        files["a release with every piece"] = release.gen.render(release.manifest(release.EVERYTHING))
        for path, text in files.items():
            found = caps(text)
            self.assertIn("postgres", found, path)
            for name, count in found.items():
                with self.subTest(file=path, service=name):
                    self.assertEqual(count, 1)

    def test_a_service_without_a_cap_is_seen(self) -> None:
        text = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        planted = text.replace("\nnetworks:\n", "\n  added-later:\n    image: x\n\nnetworks:\n", 1)
        self.assertEqual([n for n, c in caps(planted).items() if c != 1], ["added-later"])


if __name__ == "__main__":
    unittest.main()
