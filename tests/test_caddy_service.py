# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The bundled HTTPS front door: emitted only when `caddy` is pinned, published only under `tls`.

The front door is additive by construction. What these tests pin:

- **the gate.** `_service_caddy` is called only when release.yaml pins a `caddy` piece, so a
  release without one renders exactly the file it rendered before. The minimal manifest's
  `publishing == ["api", "ui"]` assertion in tests/test_release_manifest.py has no exclusion for
  profiled services, so an unconditional proxy would turn it red -- and would also mean a plain
  `docker compose up` bound host ports 80 and 443 on every install;
- **the shape the other gates demand**: `profiles: [tls]` so `check_topology.py`, which reads
  resolved `docker compose config` output, never sees it; `restart: unless-stopped` or
  `scripts/gen_install_services.py` refuses to classify it; `networks: [edge]` in the FLOW form,
  because tests/test_release_manifest.py asserts the block form belongs to exactly the runner and
  the broker;
- **the no-domain fallback** (the design's review focus 5): with `OAF_PUBLIC_DOMAIN` unset the site
  address is `localhost`, which Caddy signs with its own internal CA, so a local `tls` install
  serves HTTPS instead of looping on a certificate it can never get. **The fallback is `localhost`
  and not the empty string**: an empty site address is not a Caddyfile Caddy will load, so an empty
  default would turn a missing setting into a container that will not start -- the failure the
  fallback exists to prevent. Checked against `caddy validate` by hand, 2026-12-10;
- **the two published ports carry no bind variable**, deliberately: the proxy is the listener the
  install is reached through, and it is the port the isolation check can name once the api and the
  ui are on loopback behind it.

What they do NOT prove: that Caddy obtains a real certificate, or that the proxy routes a live
request. That needs a public name and port 80 from the internet; the worked example on the host is
where it is recorded.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gen = _load("gen_compose")

D = "sha256:" + "a" * 64
MINIMAL = f"""\
release: unreleased
pieces:
  postgres:
    version: 16
    image: postgres:16@{D}
    kernel: none
  api:
    version: 0.0.1
    image: ghcr.io/openagenticframework/oaf-api@{D}
    kernel: none
  ui:
    version: 0.0.1
    image: ghcr.io/openagenticframework/oaf-ui@{D}
    kernel: none
"""
CADDY = f"  caddy:\n    version: 2.10-alpine\n    image: caddy:2.10-alpine@{D}\n    kernel: none\n"


def manifest(text: str) -> dict:
    m = gen.parse_manifest(text)
    gen.check_pieces(m)
    return m


def service(text: str, name: str) -> str:
    """One service's own text. Written here rather than imported: the splitter in
    tests/test_release_manifest.py is that module's reading, and a shared helper would make one
    mistake two tests cannot see."""
    body = text.split("\nnetworks:")[0]
    blocks = re.split(r"""(?m)^  (?=["']?[A-Za-z0-9_][A-Za-z0-9_.-]*["']?:$)""", body)
    found = {b.split(":")[0].strip("\"'"): b for b in blocks[1:]}
    return found.get(name, "")


class WithTheProxyPinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = gen.render(manifest(MINIMAL + CADDY))
        cls.block = service(cls.text, "caddy")

    def test_the_splitter_found_the_service(self) -> None:
        # Without this, every assertion below passes on an empty string once the key moves.
        self.assertTrue(self.block.startswith("caddy:\n"), self.block[:80])
        self.assertIn("    image: caddy:2.10-alpine@", self.block)

    def test_caddy_is_profiled_and_publishes_eighty_and_four_four_three(self) -> None:
        self.assertIn("    profiles: [tls]", self.block)
        self.assertIn('      - "${OAF_HTTP_PORT:-80}:80"', self.block)
        self.assertIn('      - "${OAF_HTTPS_PORT:-443}:443"', self.block)
        self.assertIn("    restart: unless-stopped", self.block)
        self.assertIn("    networks: [edge]", self.block)

    def test_the_published_ports_take_no_bind_variable(self) -> None:
        published = re.findall(r'(?m)^      - "(.*)"$', self.block.split("\n    ports:\n")[1])
        self.assertEqual(published, ["${OAF_HTTP_PORT:-80}:80", "${OAF_HTTPS_PORT:-443}:443"])

    def test_with_no_domain_configured_the_proxy_uses_the_internal_ca(self) -> None:
        self.assertIn("${OAF_PUBLIC_DOMAIN:-localhost}", self.block)
        # The site address, as the Caddyfile's first line, is the whole mechanism: Caddy signs
        # `localhost` with its internal CA and asks ACME for anything else.
        self.assertEqual(gen._caddyfile_lines("${OAF_PUBLIC_DOMAIN:-localhost}")[0],
                         "${OAF_PUBLIC_DOMAIN:-localhost} '{'")

    def test_it_proxies_the_api_paths_to_api_and_everything_else_to_the_ui(self) -> None:
        lines = gen._caddyfile_lines("example.test")
        self.assertEqual(lines, ["example.test '{'",
                                 "reverse_proxy '/v1/*' api:8000",
                                 "reverse_proxy '/healthz' api:8000",
                                 "reverse_proxy '/readyz' api:8000",
                                 "reverse_proxy ui:80",
                                 "'}'"])
        # The catch-all is last: a Caddyfile matches in the order written, so a UI route above the
        # api ones would swallow /v1 and the browser would get HTML where it expects JSON.
        self.assertEqual(lines.index("reverse_proxy ui:80"), len(lines) - 2)

    def test_the_certificate_store_gets_a_named_volume(self) -> None:
        self.assertIn(f"      - {gen.CADDY_DATA_VOLUME}:/data", self.block)
        self.assertIn(f"\n  {gen.CADDY_DATA_VOLUME}:\n",
                      self.text.split("\nvolumes:\n")[1])

    def test_the_service_key_is_in_the_form_every_extractor_assumes(self) -> None:
        self.assertRegex(self.text, r"(?m)^  caddy:$")


class WithTheProxyNotPinned(unittest.TestCase):
    """The gate. A release that pins no `caddy` renders no proxy and no certificate volume."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = gen.render(manifest(MINIMAL))

    def test_nothing_about_the_proxy_is_emitted(self) -> None:
        self.assertEqual(service(self.text, "caddy"), "")
        self.assertNotIn("caddy", self.text)
        self.assertNotIn("tls", self.text.split("\nnetworks:")[0])

    def test_the_default_install_still_publishes_exactly_api_and_ui(self) -> None:
        body = self.text.split("\nnetworks:")[0]
        blocks = re.split(r"(?m)^  (?=[a-z][a-z0-9-]*:$)", body)
        publishing = sorted(b.split(":")[0] for b in blocks[1:] if "\n    ports:" in b)
        self.assertEqual(publishing, ["api", "ui"])


class TheCommittedInstall(unittest.TestCase):
    """The file an operator actually runs, not only what the generator can produce.

    tests/test_release_manifest.py asserts the exact set of profiled publishers over a RENDERED
    release, and the fixture it renders deliberately pins no `caddy` -- that is what keeps the
    minimal-manifest port rule a gate rather than a description. So the exact set with the proxy in
    it is asserted here instead, against the committed compose.yaml, and in the same exact form: a
    membership check would pass with an accidental third publisher beside it.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = (ROOT / "compose.yaml").read_text(encoding="utf-8")

    @staticmethod
    def _blocks(text: str) -> dict[str, str]:
        body = text.split("\nnetworks:")[0]
        blocks = re.split(r"""(?m)^  (?=["']?[A-Za-z0-9_][A-Za-z0-9_.-]*["']?:$)""", body)
        return {b.split(":")[0].strip("\"'"): b for b in blocks[1:]}

    @classmethod
    def _publishing(cls, text: str) -> tuple[list[str], dict[str, str]]:
        plain, profiled = [], {}
        for name, b in cls._blocks(text).items():
            if "\n    ports:" not in b:
                continue
            if "\n    profiles:" in b:
                profiled[name] = re.search(r"(?m)^    profiles: (.*)$", b).group(1)
            else:
                plain.append(name)
        return sorted(plain), profiled

    def test_only_api_and_ui_publish_by_default_and_exactly_two_profiles_add_a_listener(self) -> None:
        plain, profiled = self._publishing(self.text)
        self.assertEqual(plain, ["api", "ui"])
        self.assertEqual(profiled, {"triggers-smtp": "[inbound-email]", "caddy": "[tls]"})

    def test_a_third_profiled_publisher_would_be_reported(self) -> None:
        # The negative control: without it the exact comparison above could be reading nothing.
        planted = self.text.replace(
            '    command: ["oaf-worker"]',
            '    command: ["oaf-worker"]\n    profiles: [x]\n    ports:\n      - "9999:9999"', 1)
        self.assertNotEqual(planted, self.text)
        plain, profiled = self._publishing(planted)
        self.assertEqual(plain, ["api", "ui"])
        self.assertEqual(sorted(profiled), ["caddy", "triggers-smtp", "worker"])

    def test_the_proxy_is_in_the_committed_file_with_its_profile(self) -> None:
        caddy = self._blocks(self.text)["caddy"]
        self.assertIn("    profiles: [tls]", caddy)
        self.assertIn("    restart: unless-stopped", caddy)
        self.assertIn("    networks: [edge]", caddy)


if __name__ == "__main__":
    unittest.main()
