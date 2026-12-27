# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""scripts/first_run.sh's image pulls (#48) and public address (#181), and what a kept first run
removes (#28). The shell parts are cut from the script and run under bash with a fake docker; the
browser test's method runs against a fake API. Only a real run shows the install itself."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "scripts" / "first_run.sh").read_text()


def function(name: str) -> str:
    m = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", SCRIPT, re.M | re.S)
    assert m, f"{name}() is no longer in first_run.sh"
    return m.group(0)


def bash(script: str, **env) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, cwd=ROOT, check=False,
                          env={"PATH": os.environ["PATH"], **env})


class Pulls(unittest.TestCase):
    def pull(self, fails: int, budget: int = 600, cost: int = 0) -> tuple[int, list[str], str]:
        """pull_image with a docker that fails ``fails`` times, each taking ``cost`` seconds of the
        script's clock. Returns the status, what was run (pulls with their bound, pauses), the output."""
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log"
            attempts = re.search(r"^PULL_ATTEMPTS=\d+$", SCRIPT, re.M).group(0)
            # The clock is a plain variable here: SECONDS loses its meaning once unset.
            r = bash(f'''set -u; unset SECONDS; SECONDS=0; LOG={log}; : > $LOG
bound() {{ echo "pull $1 $*" >> $LOG; [ "$(grep -c ^pull $LOG)" -gt {fails} ]; }}
sleep() {{ echo "sleep $1" >> $LOG; SECONDS=$((SECONDS + $1)); }}
tail() {{ command tail "$@"; SECONDS=$((SECONDS + {cost})); }}
TO=bound
{attempts}
{function("pull_image")}
pull_image reg/img@sha256:1 {budget}''')
            return r.returncode, log.read_text().splitlines(), r.stdout + r.stderr

    def test_a_first_failure_is_tried_again(self):
        rc, ran, out = self.pull(fails=1)
        self.assertEqual(rc, 0, out)
        self.assertEqual([line.split()[0] for line in ran], ["pull", "sleep", "pull"])

    def test_the_pause_grows_and_the_attempts_end(self):
        rc, ran, out = self.pull(fails=99)
        self.assertEqual(rc, 1)
        self.assertEqual([int(line.split()[1]) for line in ran if line.startswith("sleep")], [2, 4, 8, 16, 32, 32, 32])
        self.assertIn("gave up pulling reg/img@sha256:1 after 8 attempt(s)", out)

    def test_attempts_and_pauses_share_the_budget(self):
        rc, ran, out = self.pull(fails=99, budget=20)
        self.assertEqual(rc, 1, out)
        self.assertEqual([line.split()[1] for line in ran if line.startswith("pull")], ["20", "18", "14", "6"])

    def test_every_pull_of_the_script_goes_through_it(self):
        self.assertEqual(len(re.findall(r"docker pull\b.*-q", SCRIPT)), 1)
        self.assertRegex(SCRIPT, r'(?m)^ *pull_image "\$sign_image" 600 \|\| fail')
        self.assertRegex(SCRIPT, r'(?m)^ *pull_image "\$PLAYWRIGHT_IMAGE" 900 \|\| fail')


ADDRESSES = ("OAF_UI_ORIGIN", "OAF_ALLOWED_ORIGINS", "OAF_API_BASE_URL", "OAF_API_PUBLIC_ORIGIN")


class PublicAddress(unittest.TestCase):
    def addresses(self, host: str) -> subprocess.CompletedProcess:
        start = SCRIPT.index('PUBLIC_HOST="${OAF_FIRSTRUN_PUBLIC_HOST:-}"')
        check = SCRIPT[start:SCRIPT.index('KEEP="${OAF_FIRSTRUN_KEEP:-0}"', start)]
        urls = "\n".join(re.findall(r'^(?:UI|API)_URL=.*$', SCRIPT, re.M))
        return bash("set -u\n" 'fail() { echo "FAIL: $*"; exit 1; }\n' + check
                    + "KEEP=1 STUB_ADDR=127.0.0.1 OAF_BIND_ADDR=127.0.0.1 OAF_API_PORT=8001 OAF_UI_PORT=8081\n"
                    + function("pick_ports") + "pick_ports\n" + urls
                    + '\necho "UI_URL=$UI_URL"; echo "API_URL=$API_URL"\n'
                    + "env | grep -E '^OAF_(UI_ORIGIN|ALLOWED_ORIGINS|API_BASE_URL|API_PUBLIC_ORIGIN)=' || true",
                    OAF_FIRSTRUN_PUBLIC_HOST=host)

    def test_every_address_follows_the_option(self):
        r = self.addresses("oaf.example.test")
        got = dict(line.split("=", 1) for line in r.stdout.splitlines())
        ui, api = "http://oaf.example.test:8081", "http://oaf.example.test:8001"
        self.assertEqual(json.loads(got.pop("OAF_ALLOWED_ORIGINS")), [ui])
        self.assertEqual(got, {"UI_URL": ui, "API_URL": api, "OAF_UI_ORIGIN": ui, "OAF_API_BASE_URL": api,
                               "OAF_API_PUBLIC_ORIGIN": api})
        compose = (ROOT / "compose.yaml").read_text()
        for name in ADDRESSES:
            self.assertIn("${" + name + ":-", compose)

    def test_without_it_nothing_is_set(self):
        r = self.addresses("")
        self.assertEqual(r.stdout.splitlines(), ["UI_URL=http://localhost:8081", "API_URL=http://localhost:8001"])

    def test_anything_but_a_host_is_refused(self):
        for bad in ("http://a.test", "a.test:80", "a.test/x", "A.test", "0.0.0.0", "a b", 'a"b', "::1", "a\nb"):
            r = self.addresses(bad)
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("OAF_FIRSTRUN_PUBLIC_HOST is", r.stdout)


def load_e2e():
    """e2e/first_run/test_first_run.py with a stand-in Playwright, which this suite does not install."""
    pw, api = types.ModuleType("playwright"), types.ModuleType("playwright.sync_api")
    api.Page, api.expect, api.sync_playwright = object, mock.MagicMock(), mock.MagicMock()
    path = ROOT / "e2e" / "first_run" / "test_first_run.py"
    with mock.patch.dict(sys.modules, {"playwright": pw, "playwright.sync_api": api}), \
            mock.patch.object(sys, "path", list(sys.path)):
        spec = importlib.util.spec_from_file_location("first_run_under_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


class KeptInstall(unittest.TestCase):
    """The browser test's own method, its setup drive skipped, on an API as that drive leaves it."""

    def run_check(self, keep: bool, delete_status: int = 204):
        mod = load_e2e()
        t = mod.FirstRun("test_clean_install_reaches_home_through_setup_with_no_hand_edits")
        t.ui, t.link = "http://localhost:8080", "http://localhost:8080/setup#token"
        t.stub_host, t.stub_port = "192.0.2.7", 11434
        ours = {"target": "192.0.2.7", "port": 11434, "route_kinds": ["key_test"]}
        other = {"target": "192.0.2.7", "port": 443, "route_kinds": ["key_test"]}
        state = {"providers": [{"id": "prv_1", "name": "First-run provider stub"}], "entries": [ours, other]}

        def call(method, path, body=None):
            if path.startswith("/v1/providers"):
                if method == "DELETE":
                    if delete_status == 204:
                        state["providers"] = [p for p in state["providers"] if not path.endswith("/" + p["id"])]
                    return delete_status, None
                return 200, {"items": list(state["providers"])}
            if path == "/v1/operator/egress-allowlist":
                if method == "PUT":
                    state["entries"] = body["entries"]
                return 200, {"entries": list(state["entries"])}
            return 200, {"open": False}
        t._secrets = []
        t._api, t._drive = call, lambda page: None
        pages = mod.sync_playwright.return_value.__enter__.return_value.chromium.launch.return_value
        page = pages.new_context.return_value.new_page.return_value
        page.url = "http://localhost:8080/"
        env = {k: v for k, v in os.environ.items() if k != "OAF_FIRSTRUN_KEEP_DIR"}
        with mock.patch.dict(os.environ, {**env, **({"OAF_FIRSTRUN_KEEP_DIR": "/keep"} if keep else {})}, clear=True):
            t.test_clean_install_reaches_home_through_setup_with_no_hand_edits()
        return state, other, page

    def test_a_kept_install_ends_with_no_provider_and_only_other_allowlist_entries(self):
        state, other, page = self.run_check(keep=True)
        self.assertEqual(state, {"providers": [], "entries": [other]})
        page.reload.assert_called_once()
        page.get_by_role.assert_called_with("heading", name="Add a provider")

    def test_a_refused_delete_fails_the_run(self):
        with self.assertRaisesRegex(AssertionError, "DELETE the stub provider: 409"):
            self.run_check(keep=True, delete_status=409)

    def test_a_run_that_is_not_kept_removes_nothing(self):
        state, _, _ = self.run_check(keep=False)
        self.assertEqual((len(state["providers"]), len(state["entries"])), (1, 2))

    def test_the_stub_containers_go_too(self):
        self.assertRegex(SCRIPT, r'\[ "\$KEEP" = 1 \] && \[ "\$SUITE" = first_run \]; then\n(?:  #.*\n)*'
                                 r'  dc rm -sfv provider-stub mail-catcher')


if __name__ == "__main__":
    unittest.main()
