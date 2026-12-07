# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""A loopback OAF_BIND_ADDR needs OAF_RUNNER_CHECK_HOST_PORTS, and install.md says so (glue#729).

The isolation check (setup step 6) probes this host at the runner's own default gateway, on
`OAF_RUNNER_CHECK_HOST_PORTS`, and the runner must itself connect to that target before a refusal
from inside a box counts. compose.yaml defaults the probe port to the UI port and publishes the UI
on `OAF_BIND_ADDR`. So an operator who takes install.md's own offer of `OAF_BIND_ADDR=127.0.0.1`
gets a default probe target published on host loopback, which the runner refuses at its gateway
(measured on #729): the check cannot pass and setup cannot finish unless the operator names a port
some other service listens on at every address.

The answer chosen on #729 is documentation at the point of offering (#775). What these tests pin:

- the premise, from the committed compose.yaml: with `OAF_BIND_ADDR=127.0.0.1` and nothing else
  set, the UI is published on loopback AND the runner's probe port is that same UI port -- so the
  default target is one the runner cannot reach. If compose stops defaulting the probe port to a
  port it publishes on `OAF_BIND_ADDR` (for example because the runner derives a target of its
  own), this goes red and the doc has to be revisited rather than left saying something stale;
- the documented escape reaches the runner: an operator's `OAF_RUNNER_CHECK_HOST_PORTS` replaces
  the default whatever `OAF_BIND_ADDR` is;
- install.md's `OAF_BIND_ADDR` row -- the place `127.0.0.1` is offered -- says the setting is then
  required, says how to pick the port (one listened on at every address), gives an example that is
  the JSON list the runner parses, and links Check the runner. A control shows the row as it read
  before #775 fails this.

What they do NOT prove: that setup completes on a loopback install with the setting given. That
needs a full stack with a second listener on the host, and no gate runs one; the first-run harness
deliberately binds `0.0.0.0` (tests/test_first_run_bind.py).
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "compose.yaml"
INSTALL = ROOT / "docs" / "operations" / "install.md"
RUNNER_CHECK = ROOT / "docs" / "operations" / "runner-check.md"

# The innermost `${VAR}` / `${VAR:-default}` (no `$`, `{` or `}` inside the default), so nested
# expressions resolve from the inside out.
_INNERMOST = re.compile(r"\$\{(\w+)(?::-([^${}]*))?\}")


def interpolate(text: str, env: dict[str, str]) -> str:
    """compose's `${VAR:-default}` for the forms compose.yaml uses: unset or empty takes the default."""
    for _ in range(20):
        new = _INNERMOST.sub(lambda m: env.get(m.group(1)) or (m.group(2) or ""), text)
        if new == text:
            return new
        text = new
    raise AssertionError(f"interpolation did not settle: {text!r}")


def _ui_publish() -> str:
    m = re.search(r'^\s*- "(\$\{OAF_BIND_ADDR:-[^}]*\}:\$\{OAF_UI_PORT:-\d+\}:80)"\s*$', COMPOSE.read_text(), re.M)
    assert m, "compose.yaml no longer publishes the UI as ${OAF_BIND_ADDR:-...}:${OAF_UI_PORT:-...}:80"
    return m.group(1)


def _runner_host_ports() -> str:
    found = re.findall(r"^\s+OAF_RUNNER_CHECK_HOST_PORTS: '(.*)'\s*$", COMPOSE.read_text(), re.M)
    assert len(found) == 1, f"expected one OAF_RUNNER_CHECK_HOST_PORTS in compose.yaml, found {found}"
    return found[0]


def resolved(env: dict[str, str]) -> tuple[str, int, list[int]]:
    """(UI bind address, UI host port, runner probe ports) as compose would hand them over."""
    addr, port, _container = interpolate(_ui_publish(), env).rsplit(":", 2)
    return addr, int(port), json.loads(interpolate(_runner_host_ports(), env))


def bind_addr_row(text: str) -> str:
    rows = re.findall(r"^\| `OAF_BIND_ADDR` \|.*$", text, re.M)
    assert len(rows) == 1, f"expected one OAF_BIND_ADDR row in the settings table, found {len(rows)}"
    return rows[0]


def row_problems(row: str) -> list[str]:
    """What the OAF_BIND_ADDR row fails to tell an operator who takes the loopback option."""
    problems = []
    if "`127.0.0.1`" not in row:
        problems.append("does not offer 127.0.0.1 (the case this guards has moved; find it)")
    if "loopback" not in row.lower():
        problems.append("does not say a loopback address is the case that needs more")
    if "`OAF_RUNNER_CHECK_HOST_PORTS`" not in row:
        problems.append("does not name OAF_RUNNER_CHECK_HOST_PORTS")
    if "every address" not in row or "`0.0.0.0`" not in row:
        problems.append("does not say the port must be listened on at every address (0.0.0.0)")
    if "(runner-check.md)" not in row:
        problems.append("does not link Check the runner")
    example = re.search(r"such as `(\[[^`]*\])`", row)
    if not example:
        problems.append("gives no example value")
    else:
        try:
            value = json.loads(example.group(1))
            if not (isinstance(value, list) and value and all(isinstance(p, int) and 0 < p < 65536 for p in value)):
                problems.append(f"example {example.group(1)} is not a JSON list of ports")
        except ValueError:
            problems.append(f"example {example.group(1)} is not JSON")
    return problems


class TheLoopbackDefaultHasNoReachableProbePort(unittest.TestCase):
    def test_the_default_probe_port_is_the_ui_port_published_on_loopback(self):
        addr, ui_port, probe = resolved({"OAF_BIND_ADDR": "127.0.0.1"})
        self.assertEqual(addr, "127.0.0.1")
        self.assertEqual(probe, [ui_port], "the probe port no longer defaults to the UI port: revisit #729's doc")

    def test_it_follows_a_changed_ui_port(self):
        addr, ui_port, probe = resolved({"OAF_BIND_ADDR": "127.0.0.1", "OAF_UI_PORT": "18080"})
        self.assertEqual((addr, ui_port, probe), ("127.0.0.1", 18080, [18080]))

    def test_the_clean_install_publishes_on_every_address(self):
        """The contrast: with nothing set, the same default port is on 0.0.0.0, which the runner
        reaches at its gateway (#726), so only the loopback option needs the setting."""
        addr, ui_port, probe = resolved({})
        self.assertEqual((addr, probe), ("0.0.0.0", [ui_port]))

    def test_the_operators_setting_replaces_the_default(self):
        _addr, _ui, probe = resolved({"OAF_BIND_ADDR": "127.0.0.1", "OAF_RUNNER_CHECK_HOST_PORTS": "[22]"})
        self.assertEqual(probe, [22])

    def test_an_empty_setting_falls_back_to_the_default(self):
        _addr, ui_port, probe = resolved({"OAF_BIND_ADDR": "127.0.0.1", "OAF_RUNNER_CHECK_HOST_PORTS": ""})
        self.assertEqual(probe, [ui_port])


class InstallSaysSoWhereItOffersLoopback(unittest.TestCase):
    def test_the_bind_addr_row_says_what_a_loopback_bind_needs(self):
        self.assertEqual(row_problems(bind_addr_row(INSTALL.read_text())), [])

    def test_the_row_as_it_read_before_775_fails_this(self):
        """A control on the check above: the row offered 127.0.0.1 and said nothing more."""
        before = (
            "| `OAF_BIND_ADDR` | `0.0.0.0` | The host address the UI and API ports are published on. "
            "The default publishes them on every interface. Use `127.0.0.1` on a shared machine, or "
            "when a reverse proxy on the same host is the only way in. |"
        )
        problems = row_problems(before)
        self.assertIn("does not name OAF_RUNNER_CHECK_HOST_PORTS", problems)
        self.assertIn("gives no example value", problems)

    def test_check_the_runner_says_a_loopback_bind_cannot_pass_by_default(self):
        rows = [l.strip() for l in RUNNER_CHECK.read_text().splitlines() if l.strip().startswith("|") and "loopback" in l]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("cannot pass", rows[0])


if __name__ == "__main__":
    unittest.main()
