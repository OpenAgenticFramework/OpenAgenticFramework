# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The first-run harness publishes the install's ports where a clean install does (glue#756, #729).

The isolation check (setup step 6) probes the host at the runner's own gateway, on
`OAF_RUNNER_CHECK_HOST_PORTS`, which defaults to the UI port (#726). That port is reachable from
the gateway only when it is published on the wildcard address -- a port published on host loopback
is refused (measured on #729). A clean install publishes on `0.0.0.0`, so the default works there.

`scripts/first_run.sh` used to export `OAF_BIND_ADDR=127.0.0.1`. Every end-to-end job built on it
(First run, E2E repo slice, E2E factory, Chaos, the phase exits) then ran a configuration no clean
install has, the default probe port had nothing reachable behind it, and setup stopped at step 6.
A job named "a clean install reaches home with no hand edits" was testing a hand edit.

What these tests prove: the address the harness publishes on equals the default `compose.yaml`
publishes the UI on; the harness leaves the probe port to that default; and the ports it picks
are free on the address they will be published on (picking them on loopback and publishing on the
wildcard address can choose a port another address already holds). The bind assignment and
`pick_ports` are lifted out of the script by text and RUN under bash, with the python they start
recording every address it binds, so a change of shape fails here rather than reading as green.

What they do NOT prove: that the check passes on any particular host -- a host firewall that drops
the runner's connection (#730) defeats the default whatever this script does. Only a full
first-run stack shows that, and the loopback operator option (#729) is not covered here at all.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "first_run.sh"
COMPOSE = ROOT / "compose.yaml"

# Wraps the harness's own `python3 -I -c <code> <args>`: records each socket's bind address, ordered
# by the socket's file descriptor (so by creation order a..f, not by the order the binds are written
# in), then runs the real code unchanged.
SHIM = r'''
import json, socket, sys
assert sys.argv[1:3] == ["-I", "-c"], sys.argv
code, args = sys.argv[3], sys.argv[4:]
log, real_bind = [], socket.socket.bind
def bind(self, addr):
    log.append((self.fileno(), addr[0]))
    return real_bind(self, addr)
socket.socket.bind = bind
sys.argv = ["-c", *args]
try:
    exec(compile(code, "<pick_ports>", "exec"), {"__name__": "__main__"})
finally:
    with open(OUT, "w") as f:
        json.dump([a for _, a in sorted(log)], f)
'''


def _bind_assignments(text: str) -> list[str]:
    """Every value the script assigns to OAF_BIND_ADDR, export or not."""
    return re.findall(r"^\s*(?:export\s+)?OAF_BIND_ADDR=(\S+)\s*$", text, re.M)


def _compose_ui_default() -> str:
    """The address a clean install publishes the UI on, from the committed compose.yaml.

    `OAF_UI_BIND_ADDR` was added in front of `OAF_BIND_ADDR`, so the default this reads is the
    innermost one -- the value an install that sets neither variable gets. The old pattern's
    `[^}]+` could not span the inner `}`, so it matched nothing.
    """
    m = re.search(
        r'"\$\{OAF_UI_BIND_ADDR:-\$\{OAF_BIND_ADDR:-([^}]+)\}\}:\$\{OAF_UI_PORT:-8080\}:80"',
        COMPOSE.read_text())
    assert m, ("compose.yaml no longer publishes the UI as "
               "${OAF_UI_BIND_ADDR:-${OAF_BIND_ADDR:-...}}:${OAF_UI_PORT:-8080}:80")
    return m.group(1)


class TheHarnessPublishesWhereACleanInstallDoes(unittest.TestCase):
    #: The harness under test, and what each socket its pick_ports binds is for, in creation order:
    #: "bind" a compose publish on OAF_BIND_ADDR, "stub" the harness's own listener on STUB_ADDR.
    script = SCRIPT
    layout = ("bind", "bind", "stub", "stub", "stub", "bind")

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = cls.script.read_text(encoding="utf-8")
        values = _bind_assignments(cls.text)
        assert len(values) == 1, f"expected one OAF_BIND_ADDR assignment in {cls.script.name}, found {values}"
        cls.bind = values[0]
        fn = re.search(r"^pick_ports\(\) \{\n.*?^\}\n", cls.text, re.M | re.S)
        assert fn, f"pick_ports() is no longer in {cls.script.name}"
        cls.pick_ports = fn.group(0)

    def test_the_bind_address_is_the_clean_install_default(self) -> None:
        self.assertEqual(self.bind, _compose_ui_default())

    def test_the_harness_leaves_the_probe_port_to_the_install_default(self) -> None:
        """Naming a probe port in the harness would hide a broken default from every gate."""
        found = re.findall(r"^.*OAF_RUNNER_CHECK_HOST_PORTS\s*=.*$", self.text, re.M)
        self.assertEqual(found, [], f"{self.script.name} names the isolation check's probe port")
        self.assertIn("OAF_RUNNER_CHECK_HOST_PORTS", COMPOSE.read_text())  # the default it relies on

    def run_pick_ports(self, stub_addr: str) -> tuple[list[str], dict[str, str]]:
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "binds.json"
            shim = pathlib.Path(d) / "shim.py"
            shim.write_text(f"OUT = {str(out)!r}\n" + SHIM)
            script = (
                "set -u\n"
                'fail() { echo "FAIL: $*" >&2; exit 9; }\n'
                f'python3() {{ command python3 {shim} "$@"; }}\n'
                f"KEEP=0 STUB_ADDR={stub_addr}\n"
                f"export OAF_BIND_ADDR={self.bind}\n"
                + self.pick_ports
                + "pick_ports\n"
                "for v in OAF_API_PORT OAF_UI_PORT OAF_SMTP_PORT OAF_FIRSTRUN_STUB_PORT; do "
                'printf "%s=%s\\n" "$v" "${!v}"; done\n'
            )
            r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, cwd=ROOT, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            binds = json.loads(out.read_text())
        ports = dict(line.split("=", 1) for line in r.stdout.split())
        return binds, ports

    def test_published_ports_are_picked_on_the_address_they_are_published_on(self) -> None:
        """api, ui and smtp are the three compose publishes on OAF_BIND_ADDR; the three stubs are
        the harness's own listeners on STUB_ADDR. The stub address differs from the bind address
        here, so a pick that confused the two goes red."""
        binds, ports = self.run_pick_ports("127.0.0.1")
        self.assertEqual(len(binds), len(self.layout), binds)
        want = [self.bind if role == "bind" else "127.0.0.1" for role in self.layout]
        self.assertEqual(binds, want)
        for name in ("OAF_API_PORT", "OAF_UI_PORT", "OAF_SMTP_PORT", "OAF_FIRSTRUN_STUB_PORT"):
            self.assertTrue(ports[name].isdigit() and int(ports[name]) > 0, ports)


class TheTopologyGatePublishesWhereACleanInstallDoes(TheHarnessPublishesWhereACleanInstallDoes):
    """The separate-hosts gate (tests/topology/run.sh) is the same install on four hosts, and its
    browser test runs setup step 6 too. It kept OAF_BIND_ADDR=127.0.0.1 after #756 fixed
    first_run.sh, so the runner check found nothing behind the host probe port
    (`box_reached_host`) and setup stopped at step 6 (release gate run 47283740827)."""

    script = ROOT / "tests" / "topology" / "run.sh"
    # api, ui, model stub, diag-sink, smtp, then the front door's 80 and 443: the gate runs with
    # the `tls` profile, so `caddy` publishes two more host ports and both are picked free here.
    layout = ("bind", "bind", "stub", "stub", "bind", "bind", "bind")


if __name__ == "__main__":
    unittest.main()
