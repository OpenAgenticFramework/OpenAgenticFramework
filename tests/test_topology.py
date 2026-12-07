# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the separate-hosts gate's generator, tests/topology/topology.py (phase 2 Task 12).
Run from the repository root:

    python3 -I -m unittest discover -s tests -v

The gate (tests/topology/run.sh) renders the real compose.yaml and needs a container engine. These
render a small install of the same shapes -- a URL, a `_HOST`/`_PORT` pair and a fixed-address
variable crossing hosts, token and password files by subpath, one-shots on the install host -- and
hold the separation check to failing on each way a document can stop being separate hosts.
"""

import copy
import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("topology", ROOT / "tests" / "topology" / "topology.py")
topology = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(topology)

HOSTS = """\
install: api
hosts:
  api:
    services: [secrets-init, postgres, first-boot, api, api-internal]
  orchestrator:
    services: [orchestrator]
  runner:
    services: [runner, broker]
addresses:
  OAF_RUNNER_ADDRESS: runner
not_dialled: [OAF_BOX_BROKER_URL]
"""


def _sub(source: str, target: str) -> dict:
    return {"type": "volume", "source": source, "target": target, "read_only": True,
            "volume": {"subpath": target.rsplit("/", 1)[-1]}}


def compose() -> dict:
    db = {"OAF_DATABASE_HOST": "postgres", "OAF_DATABASE_PORT": "5432"}
    done = {"condition": "service_completed_successfully", "required": True}
    return {
        "name": "oaf",
        "services": {
            "secrets-init": {"image": "postgres:16@sha256:" + "0" * 64, "network_mode": "none",
                             "restart": "no", "volumes": [{"type": "volume", "source": "oaf-secrets",
                                                           "target": "/run/oaf/secrets"}]},
            "postgres": {"image": "postgres", "networks": {"internal": None}},
            "first-boot": {"image": "api", "restart": "no", "networks": {"internal": None},
                           "environment": dict(db),
                           "volumes": [{"type": "volume", "source": "oaf-token-orchestrator",
                                        "target": "/run/oaf/tokens/orchestrator"}]},
            "api": {"image": "api", "networks": {"internal": None, "edge": None},
                    "environment": {**db, "OAF_ORCHESTRATOR_URL": "http://orchestrator:8003",
                                    "OAF_RUNNER_URL": "http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:8002",
                                    "OAF_API_INTERNAL_URL": "http://api-internal:9000"},
                    "depends_on": {"first-boot": done},
                    "ports": ["${OAF_BIND_ADDR:-0.0.0.0}:${OAF_API_PORT:-8000}:8000"]},
            "api-internal": {"image": "api", "networks": {"internal": None}, "environment": dict(db)},
            "orchestrator": {"image": "orch", "networks": {"internal": None},
                             "environment": {**db, "OAF_API_INTERNAL_URL": "http://api-internal:9000",
                                             "OAF_RUNNER_INTERNAL_URL": "http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:9000",
                                             "OAF_BOX_BROKER_URL": "http://runner:8080"},
                             "depends_on": {"first-boot": done},
                             "volumes": [_sub("oaf-secrets", "/run/oaf/secrets/oaf_app.password"),
                                         _sub("oaf-token-orchestrator", "/run/oaf/tokens/service.token")]},
            "runner": {"image": "runner",
                       "networks": {"internal": {"ipv4_address": "${OAF_RUNNER_ADDRESS:-172.28.0.10}"},
                                    "edge": {}},
                       "environment": {**db, "OAF_BIND_ADDRESS": "${OAF_RUNNER_ADDRESS:-172.28.0.10}",
                                       "OAF_RELAY_GATEWAY_NETWORKS": '["${OAF_INTERNAL_SUBNET:-x}"]'},
                       "volumes": [_sub("oaf-secrets", "/run/oaf/secrets/oaf_worker.password"),
                                   {"type": "bind", "source": "/var/run/docker.sock",
                                    "target": "/var/run/docker.sock"}]},
            # State only this host writes, as the broker's spend journal: its own disk, whole.
            "broker": {"image": "runner", "networks": {"internal": None},
                       "volumes": [_sub("oaf-secrets", "/run/oaf/secrets/oaf_worker.password"),
                                   {"type": "volume", "source": "oaf-broker-journal",
                                    "target": "/var/lib/oaf-broker", "volume": {}}]},
        },
        "networks": {"internal": {"internal": True, "name": "oaf_internal"}, "edge": {"name": "oaf_edge"}},
        "volumes": {"oaf-secrets": {"name": "oaf_oaf-secrets"}, "oaf-token-orchestrator": {},
                    "oaf-broker-journal": {}},
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="topo-test-"))
        hosts = self.tmp / "hosts.yaml"
        hosts.write_text(HOSTS)
        self.spec = topology.load_hosts(str(hosts))
        for h in self.spec["hosts"]:
            (self.tmp / f"{h}.pub").write_text("A" * 43 + "=\n")

    def render(self, plain=False, doc=None):
        return topology.render(doc or compose(), self.spec, "172.28.40.0/24", "172.28.41.0/24",
                               str(self.tmp), "mesh:test", plain=plain)


class Render(Base):
    def test_the_rendered_install_is_separate_hosts(self):
        self.assertEqual(topology.check(self.render(), self.spec), [])
        self.assertEqual(topology.check(self.render(plain=True), self.spec), [])

    def test_crossing_settings_point_at_the_dialler_s_own_import(self):
        doc = self.render()
        s = doc["services"]
        # A URL keeps its name: the import carries it as an alias on the dialler's network.
        self.assertEqual(s["api"]["environment"]["OAF_ORCHESTRATOR_URL"], "http://orchestrator:8003")
        self.assertIn("orchestrator", s["orchestrator-on-api"]["networks"]["api-internal"]["aliases"])
        # A fixed-address variable becomes the import's fixed address on that host, and the owner's
        # own address on its own host.
        runner_ip = s["runner"]["networks"]["runner-internal"]["ipv4_address"]
        self.assertEqual(s["runner"]["environment"]["OAF_BIND_ADDRESS"], runner_ip)
        api_side = s["runner-on-api"]["networks"]["api-internal"]["ipv4_address"]
        self.assertEqual(s["api"]["environment"]["OAF_RUNNER_URL"], f"http://{api_side}:8002")
        self.assertNotEqual(api_side, runner_ip)
        # The database pair, by name.
        self.assertIn("postgres", s["postgres-on-orchestrator"]["networks"]["orchestrator-internal"]["aliases"])
        # A setting the service hands on is not dialled: no import for it.
        self.assertEqual(s["orchestrator"]["environment"]["OAF_BOX_BROKER_URL"], "http://runner:8080")
        self.assertEqual(sorted(doc["x-topology"]["dials"]["orchestrator"]),
                         ["http=OAF_API_INTERNAL_URL", "http=OAF_RUNNER_INTERNAL_URL", "pg=OAF_DATABASE"])
        # The relay's gateway networks are the runner host's own.
        self.assertEqual(s["runner"]["environment"]["OAF_RELAY_GATEWAY_NETWORKS"],
                         f'["{doc["x-topology"]["hosts"]["runner"]["internal"]}"]')

    def test_a_remote_host_has_its_own_disk_holding_only_its_files(self):
        doc = self.render()
        s = doc["services"]
        self.assertEqual([v["source"] for v in s["orchestrator"]["volumes"]],
                         ["orchestrator-oaf-secrets", "orchestrator-oaf-token-orchestrator"])
        script = s["distribute"]["entrypoint"][2]
        copied = re.findall(r"cp -a /src/(\S+) /dst/(\w+)/", script)
        self.assertEqual(sorted(copied), sorted([
            ("oaf-secrets/oaf_app.password", "orchestrator"),
            ("oaf-token-orchestrator/service.token", "orchestrator"),
            ("oaf-secrets/oaf_worker.password", "runner")]))
        self.assertEqual(s["distribute"]["network_mode"], "none")
        # It runs after every one-shot of the install host, and every remote service after it.
        self.assertEqual(sorted(s["distribute"]["depends_on"]), ["first-boot", "secrets-init"])
        self.assertIn("distribute", s["orchestrator"]["depends_on"])
        self.assertNotIn("first-boot", s["orchestrator"]["depends_on"])

    def test_state_only_one_remote_host_mounts_is_that_host_s_own_volume(self):
        # The broker's journal (compose.yaml, oaf-broker-journal) is written on the runner host and
        # read by nothing on any other: a volume of that host's own, mounted whole, never copied.
        doc = self.render()
        s = doc["services"]
        journal = [v for v in s["broker"]["volumes"] if v["target"] == "/var/lib/oaf-broker"]
        self.assertEqual([v["source"] for v in journal], ["runner-oaf-broker-journal"])
        self.assertIn("runner-oaf-broker-journal", doc["volumes"])
        self.assertNotIn("oaf-broker-journal", s["distribute"]["entrypoint"][2])
        self.assertFalse(any("oaf-broker-journal" in v["source"] for v in s["distribute"]["volumes"]))
        self.assertEqual(topology.check(doc, self.spec), [])
        self.assertIn("runner-oaf-broker-journal",
                      topology.slice_host(doc, self.spec, "runner")["volumes"])

    def test_a_file_of_a_host_s_own_volume_is_read_from_that_volume_not_copied(self):
        # Mounted whole by one service and by subpath by another, both on the runner host: the file
        # is inside that host's own volume, so the operator copies nothing into it.
        doc = compose()
        doc["services"]["runner"]["volumes"].append(_sub("oaf-broker-journal", "/var/lib/j/state.json"))
        out = self.render(doc=doc)
        s = out["services"]
        mine = [v for v in s["runner"]["volumes"] if v["target"] == "/var/lib/j/state.json"]
        self.assertEqual([v["source"] for v in mine], ["runner-oaf-broker-journal"])
        self.assertNotIn("oaf-broker-journal", s["distribute"]["entrypoint"][2])
        self.assertFalse(any("oaf-broker-journal" in v["source"] for v in s["distribute"]["volumes"]))
        self.assertEqual(topology.check(out, self.spec), [])

    def test_wireguard_and_plain_gateways(self):
        wg = self.render()
        plain = self.render(plain=True)
        x = wg["x-topology"]["hosts"]
        mp = wg["x-topology"]["mesh_ports"]["orchestrator:8003"]
        wg_api = wg["services"]["mesh-api"]["entrypoint"][2]
        wg_orch = wg["services"]["mesh-orchestrator"]["entrypoint"][2]
        self.assertIn("ip link add wg0 type wireguard", wg_api)
        self.assertIn(f"TCP:{x['orchestrator']['overlay']}:{mp}", wg_api)
        self.assertIn(f"bind={x['orchestrator']['overlay']},fork,reuseaddr TCP:orchestrator:8003", wg_orch)
        self.assertEqual(wg["services"]["mesh-api"]["volumes"][0]["target"], "/run/mesh/key")
        p_api = plain["services"]["mesh-api"]["entrypoint"][2]
        p_orch = plain["services"]["mesh-orchestrator"]["entrypoint"][2]
        self.assertNotIn("wireguard", p_api.replace("wireguard)", ""))
        self.assertIn(f"TCP:{x['orchestrator']['underlay']}:{mp}", p_api)
        self.assertIn(f"bind={x['orchestrator']['underlay']},fork,reuseaddr TCP:orchestrator:8003", p_orch)
        self.assertNotIn("volumes", plain["services"]["mesh-api"])
        self.assertEqual(wg["x-topology"]["underlay"], "172.28.40.160/27")
        # Every `$` in a script is doubled for compose.
        self.assertNotRegex(wg_api.replace("$$", ""), r"\$")

    def test_fixed_addresses_are_outside_the_dynamic_ranges(self):
        import ipaddress
        doc = self.render()
        for name, svc in doc["services"].items():
            for net, conf in (svc.get("networks") or {}).items():
                ip = (conf or {}).get("ipv4_address")
                if not ip:
                    continue
                pool = doc["networks"][net]["ipam"]["config"][0]
                self.assertIn(ipaddress.ip_address(ip), ipaddress.ip_network(pool["subnet"]), name)
                self.assertNotIn(ipaddress.ip_address(ip), ipaddress.ip_network(pool["ip_range"]), name)
                self.assertTrue(ipaddress.ip_network(pool["subnet"]).subnet_of(ipaddress.ip_network("172.28.0.0/16")))

    def test_the_slice_of_one_host(self):
        doc = topology.slice_host(self.render(), self.spec, "orchestrator")
        self.assertEqual(sorted(doc["services"]), ["api-internal-on-orchestrator", "mesh-orchestrator",
                                                   "orchestrator", "postgres-on-orchestrator",
                                                   "runner-on-orchestrator"])
        self.assertEqual(sorted(doc["networks"]), ["orchestrator-internal", "underlay"])
        self.assertNotIn("distribute", doc["services"]["orchestrator"].get("depends_on", {}))

    def test_refusals(self):
        bad = compose()
        bad["services"]["stray"] = {"image": "x"}
        with self.assertRaisesRegex(ValueError, "not placed"):
            self.render(doc=bad)
        bad = compose()
        bad["services"]["orchestrator"]["volumes"].append(
            {"type": "volume", "source": "oaf-secrets", "target": "/run/oaf/secrets"})
        with self.assertRaisesRegex(ValueError, "whole"):
            self.render(doc=bad)
        # A whole volume is a host's own only while no other host mounts it: one the install host
        # writes too is that host's disk, whatever the remote host mounts.
        bad = compose()
        bad["services"]["first-boot"]["volumes"].append(
            {"type": "volume", "source": "oaf-broker-journal", "target": "/x", "volume": {}})
        with self.assertRaisesRegex(ValueError, "broker on runner mounts volume oaf-broker-journal whole"):
            self.render(doc=bad)
        bad = compose()
        bad["services"]["orchestrator"]["volumes"].append(
            {"type": "volume", "source": "oaf-broker-journal", "target": "/x", "volume": {}})
        with self.assertRaisesRegex(ValueError, "mounts volume oaf-broker-journal whole"):
            self.render(doc=bad)
        (self.tmp / "api.pub").write_text("not a key\n")
        with self.assertRaisesRegex(ValueError, "public key"):
            self.render()
        self.render(plain=True)  # the plain control needs no keys

    def test_hosts_yaml_parser_refuses_a_service_on_two_hosts(self):
        p = self.tmp / "dup.yaml"
        p.write_text(HOSTS.replace("services: [orchestrator]", "services: [orchestrator, api]"))
        with self.assertRaisesRegex(ValueError, "on both"):
            topology.load_hosts(str(p))


class PlantedFaults(Base):
    """Each way a document stops being separate hosts, planted into a clean render: check() must
    name it. A check that reported nothing on all of these would pass anything."""

    def planted(self, mutate) -> list[str]:
        doc = copy.deepcopy(self.render())
        mutate(doc["services"])
        return topology.check(doc, self.spec)

    def test_a_remote_service_on_the_install_host_s_network(self):
        got = self.planted(lambda s: s["orchestrator"]["networks"].update({"api-internal": None}))
        self.assertTrue(any("another host's network" in p for p in got), got)
        self.assertTrue(any("network api-internal is shared" in p for p in got), got)

    def test_a_remote_service_reading_the_install_host_s_disk(self):
        def mutate(s):
            s["orchestrator"]["volumes"][0]["source"] = "oaf-secrets"
        got = self.planted(mutate)
        self.assertTrue(any("volume oaf-secrets is shared" in p for p in got), got)

    def test_a_dialled_name_with_no_import(self):
        def mutate(s):
            s["postgres-on-orchestrator"]["networks"]["orchestrator-internal"]["aliases"] = []
        got = self.planted(mutate)
        self.assertTrue(any("OAF_DATABASE_HOST names postgres" in p for p in got), got)

    def test_a_fixed_address_no_service_holds(self):
        def mutate(s):
            s["api"]["environment"]["OAF_RUNNER_URL"] = "http://172.28.40.250:8002"
        got = self.planted(mutate)
        self.assertTrue(any("dials 172.28.40.250" in p for p in got), got)

    def test_a_service_on_the_underlay(self):
        got = self.planted(lambda s: s["api"]["networks"].update({"underlay": None}))
        self.assertTrue(any("only the hosts' gateways" in p for p in got), got)

    def test_a_shared_network_namespace(self):
        def mutate(s):
            s["orchestrator"].pop("networks")
            s["orchestrator"]["network_mode"] = "service:api"
        got = self.planted(mutate)
        self.assertTrue(any("shares another namespace" in p for p in got), got)


class TheRealFiles(unittest.TestCase):
    def test_hosts_yaml_places_exactly_compose_yaml_s_services(self):
        spec = topology.load_hosts(str(ROOT / "tests" / "topology" / "hosts.yaml"))
        text = (ROOT / "compose.yaml").read_text()
        body = text.split("\nservices:\n", 1)[1].split("\nnetworks:\n", 1)[0]
        services = set(re.findall(r"^  ([a-z0-9-]+):$", body, re.M))
        self.assertTrue(services)
        self.assertEqual(set(spec["host_of"]), services)
        self.assertEqual(set(spec["hosts"]), {"api", "orchestrator", "triggers", "runner"})
        for var, owner in spec["addresses"].items():
            self.assertIn(f"${{{var}:-", text, var)
            self.assertIn(owner, services)

    def test_the_gate_starts_every_profile_a_placed_service_needs(self):
        # Release gate run 47283740827: triggers-smtp (profile inbound-email since #409) is placed on
        # the triggers host, but run.sh named only the e2e profile, so it never started and the
        # smoke found it absent. Every profile of a placed service is started, and every host port
        # such a service publishes is picked free, as the api's and the ui's are.
        text = (ROOT / "compose.yaml").read_text()
        run_sh = (ROOT / "tests" / "topology" / "run.sh").read_text()
        body = text.split("\nservices:\n", 1)[1].split("\nnetworks:\n", 1)[0]
        blocks = re.split(r"^  (?=[a-z0-9-]+:$)", body, flags=re.M)
        files = re.search(r"^files=\((.*)\)$", run_sh, re.M).group(1)
        exported = re.search(r"^  export (OAF_API_PORT .*)$", run_sh, re.M).group(1).split()
        profiled = 0
        for block in blocks:
            m = re.match(r"([a-z0-9-]+):\n", block)
            prof = re.search(r"^    profiles: \[([^]]*)\]$", block, re.M)
            if not m or not prof:
                continue
            profiled += 1
            for name in (x.strip() for x in prof.group(1).split(",")):
                self.assertIn(f"--profile {name}", files, m.group(1))
            ports = block.split("\n    ports:\n", 1)[1].split("\n    networks", 1)[0] if "\n    ports:\n" in block else ""
            for var in re.findall(r"\$\{(OAF_[A-Z_]+_PORT):-", ports):
                self.assertIn(var, exported, f"{m.group(1)} publishes {var}")
        self.assertGreater(profiled, 0)


if __name__ == "__main__":
    unittest.main()
