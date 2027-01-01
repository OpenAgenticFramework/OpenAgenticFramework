# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the phase 3 exit run's two helpers (glue#79): tests/exit/check_no_secret.py,
which exit line 3 rests on, and tests/exit/check_lines.py, which turns the suite's junit record
into exit lines. No stack. Run from the repository root:

    python3 -I -m unittest discover -s tests -v
"""

import base64
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tests" / "exit" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


secret_scan = _load("check_no_secret")
population = _load("scan_population")
lines = _load("check_lines")
once = _load("exactly_once")
TOKEN = "ghp-PLANTED-unit"


class CheckNoSecret(unittest.TestCase):
    def test_each_form_is_found(self) -> None:
        for name, form in secret_scan.forms(TOKEN).items():
            self.assertIn(name, secret_scan.scan({"log": f"x {form} y"}, [TOKEN])["log"])

    def test_basic_header_form(self) -> None:
        header = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        self.assertIn("basic:x-access-token", secret_scan.scan({"h": header}, [TOKEN])["h"])

    def test_clean_text_has_no_hit(self) -> None:
        self.assertEqual(secret_scan.scan({"log": "nothing secret here"}, [TOKEN]), {})

    def test_negative_control_reports_both_plants(self) -> None:
        self.assertEqual(set(secret_scan.planted_control(TOKEN)), {"planted log", "planted header"})

    def test_short_secret_refused(self) -> None:
        with self.assertRaises(ValueError):
            secret_scan.scan({"t": "abc"}, ["abc"])


class CheckLines(unittest.TestCase):
    def _run(self, cases: str) -> tuple[int, str]:
        import contextlib
        import io
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False) as f:
            f.write(f'<testsuites><testsuite>{cases}</testsuite></testsuites>')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lines.main(["check_lines.py", f.name])
        Path(f.name).unlink()
        return rc, out.getvalue()

    def test_all_passed_is_zero(self) -> None:
        cases = "".join(f'<testcase name="{t}"/>' for t in lines.LINES.values())
        rc, out = self._run(cases)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count(": PASS"), len(lines.LINES))

    def test_skipped_is_not_run_and_fails(self) -> None:
        tests = list(lines.LINES.values())
        cases = "".join(f'<testcase name="{t}"/>' for t in tests[1:])
        cases += f'<testcase name="{tests[0]}"><skipped message="NOT RUN: no key"/></testcase>'
        rc, out = self._run(cases)
        self.assertEqual(rc, 1)
        self.assertIn("NOT RUN -- NOT RUN: no key", out)

    def test_missing_test_is_not_run(self) -> None:
        rc, out = self._run("")
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("NOT RUN"), len(lines.LINES))

    def test_failure_fails(self) -> None:
        tests = list(lines.LINES.values())
        cases = "".join(f'<testcase name="{t}"/>' for t in tests[1:])
        cases += f'<testcase name="{tests[0]}"><failure message="boom"/></testcase>'
        rc, out = self._run(cases)
        self.assertEqual(rc, 1)
        self.assertIn("FAIL -- boom", out)

    def test_every_line_names_a_test_in_the_suite(self) -> None:
        # A line whose test was renamed or never written is NOT RUN on every pass: it fails the
        # run, but only after a full install. Caught here, with no stack.
        suite = (ROOT / "tests" / "integration" / "test_phase3_exit.py").read_text()
        missing = [t for t in lines.LINES.values() if f"\ndef {t}(" not in suite]
        self.assertEqual(missing, [])
        self.assertIn("orchestrator_killed_while_waiting_tool_runs_once", lines.LINES)


class ExactlyOnce(unittest.TestCase):
    """Check 8's verdict, including the shape a duplicated write really has at the forge."""

    ONE = {"completed calls": 1, "forge lookups": 1, "forge creations": 1, "pull requests": 1}
    SPENT = [("pact_1", "tool_approval", "approved", "git.open_pull_request", True)]

    def test_exactly_once_passes(self) -> None:
        self.assertIsNone(once.verdict(self.ONE, self.SPENT, "pact_1"))

    def test_asking_for_twice_fails_on_a_single_write(self) -> None:
        # The negative control: the same counts against WRITES = 2.
        self.assertIn("exactly 2 time(s)", once.verdict(self.ONE, self.SPENT, "pact_1", writes=2))

    def test_a_repeated_tool_fails_though_the_forge_holds_one_pull_request(self) -> None:
        # The tool returns the existing pull request on its second run: one creation, one pull
        # request, and two lookups. Counting only creations would pass this.
        twice = {**self.ONE, "forge lookups": 2, "completed calls": 2}
        self.assertIn("forge lookups", once.verdict(twice, self.SPENT, "pact_1"))
        self.assertIn("forge lookups", once.verdict({**self.ONE, "forge lookups": 2}, self.SPENT, "pact_1"))

    def test_a_write_that_never_ran_fails(self) -> None:
        never = dict.fromkeys(self.ONE, 0)
        self.assertIsNotNone(once.verdict(never, self.SPENT, "pact_1"))

    def test_an_unspent_or_extra_approval_fails(self) -> None:
        unspent = [self.SPENT[0][:4] + (False,)]
        self.assertIsNotNone(once.verdict(self.ONE, unspent, "pact_1"))
        extra = self.SPENT + [("pact_2", "unknown_outcome", "open", "git.open_pull_request", False)]
        self.assertIsNotNone(once.verdict(self.ONE, extra, "pact_1"))

    def test_a_missing_count_fails(self) -> None:
        partial = {k: v for k, v in self.ONE.items() if k != "forge lookups"}
        self.assertIn("not counted", once.verdict(partial, self.SPENT, "pact_1"))


class ScanPopulation(unittest.TestCase):
    """dotclaude#12: exit line 3 scanned `com.docker.compose.project` alone, and `oaf-runner`
    puts no compose label on a box -- so the one container a secret reaches was never read.
    These hold the population open; `ExitScanWiring` below holds the call sites to it."""

    PROJECT = "oaf-e2e-1"
    BOX = "boxbox"          # a box: runner-owned, no compose label
    SERVICE = "svcsvc"      # a stack service: compose label, not runner-owned

    def _docker(self, *, box: bool = True):
        """A fake `docker` that answers each filter set the way a real daemon would: the stack's
        services for the compose filter, the runner's own objects for the ownership filter."""
        self.calls: list[str] = []

        def docker(*args: str) -> str:
            joined = " ".join(args)
            self.calls.append(joined)
            if f"label={population.COMPOSE_PROJECT_LABEL}={self.PROJECT}" in joined:
                return f"{self.SERVICE}\n"
            if f"label={population.MANAGED_LABEL}=oaf-runner" in joined:
                return f"{self.BOX}\n" if box else ""
            raise AssertionError(f"unexpected docker call: {joined}")

        return docker

    def test_a_box_is_in_the_population(self) -> None:
        """The control. Before the fix this returned the service alone; a box carries no compose
        label, so scanning the compose project could not read it."""
        ids = population.container_ids(self._docker(), self.PROJECT)
        self.assertIn(self.BOX, ids, "a runner-owned box is not in the scan population")
        self.assertIn(self.SERVICE, ids, "the stack's own services left the population")

    def test_the_two_filters_are_separate_docker_calls(self) -> None:
        """Docker ANDs repeated `--filter label=`. Asking for the compose label and the ownership
        label in one call returns the containers carrying both, which is none of them -- so a
        single-call version of this helper would scan nothing and still look healthy."""
        population.container_ids(self._docker(), self.PROJECT)
        self.assertEqual(len(self.calls), 2, self.calls)
        for call in self.calls:
            both = (f"{population.COMPOSE_PROJECT_LABEL}={self.PROJECT}" in call
                    and f"{population.MANAGED_LABEL}=oaf-runner" in call)
            self.assertFalse(both, f"both populations asked for in one call: {call}")

    def test_the_ownership_filter_is_narrowed_to_this_install(self) -> None:
        """Without the install label the scan would read every box on a shared daemon, including
        another installation's."""
        population.container_ids(self._docker(), self.PROJECT)
        owned = [c for c in self.calls if f"label={population.MANAGED_LABEL}=oaf-runner" in c]
        self.assertEqual(len(owned), 1, self.calls)
        self.assertIn(f"label={population.INSTALL_LABEL}={self.PROJECT}", owned[0])

    def test_exited_containers_are_included(self) -> None:
        """A box is reaped seconds after it exits; `ps` without `-a` would be a race."""
        population.container_ids(self._docker(), self.PROJECT)
        for call in self.calls:
            self.assertTrue(call.startswith("ps -aq"), call)

    def test_a_container_in_both_populations_is_read_once(self) -> None:
        def docker(*args: str) -> str:
            return "same\n"
        self.assertEqual(population.container_ids(docker, self.PROJECT), ["same"])

    def test_no_boxes_still_returns_the_stack(self) -> None:
        ids = population.container_ids(self._docker(box=False), self.PROJECT)
        self.assertEqual(ids, [self.SERVICE])


class ExitScanWiring(unittest.TestCase):
    """The guards that stop the fix being undone. They live here, not in the exit suite, because
    a guard inside the file it guards is deleted by the same edit -- and this file is carried by
    the unit job, not the one that runs the exit suite."""

    EXIT = ROOT / "tests" / "integration" / "test_phase3_exit.py"

    def test_the_exit_suite_enumerates_no_containers_of_its_own(self) -> None:
        """Any `docker ps` in the exit suite that filters on the compose project is a second
        population that has not been fixed."""
        text = self.EXIT.read_text()
        stray = [ln.strip() for ln in text.splitlines()
                 if "ps" in ln and f"label={population.COMPOSE_PROJECT_LABEL}=" in ln]
        self.assertEqual(stray, [], "the exit suite enumerates containers without container_ids()")

    def test_the_summary_counts_the_ids_it_scanned_not_a_second_query(self) -> None:
        """A second `ps` after the scan would report a different set of containers from the one
        that was read."""
        text = self.EXIT.read_text()
        self.assertNotIn("owned_ids(", text, "the box count comes from a second enumeration")
        self.assertIn("stack, owned = populations(p.docker, p.project)", text)

    def test_the_exit_suite_uses_the_helper(self) -> None:
        text = self.EXIT.read_text()
        imported = [ln for ln in text.splitlines() if ln.startswith("from scan_population import ")]
        self.assertEqual(len(imported), 1, imported)
        self.assertIn("container_ids", imported[0])
        # Either helper is fine -- `populations` where the summary needs the split, plain
        # `container_ids` where only the union is read -- but both sites must come from here.
        sites = text.count("container_ids(p.docker, p.project)") + text.count("populations(p.docker, p.project)")
        self.assertEqual(sites, 2, f"{sites} scan site(s) take their population from scan_population, expected 2")

    def test_the_labels_match_the_other_copy_in_this_repository(self) -> None:
        """`oaf-runner` is the upstream for these strings and is not checked out by this repo's
        CI, so this cannot read it. What it can do is refuse to let the two in-repo copies drift:
        if one is corrected and the other is not, this fails and names both."""
        chaos = (ROOT / "tests" / "chaos" / "conftest.py").read_text()
        for const, spelling in (("LABEL_MANAGED", f"{population.MANAGED_LABEL}=oaf-runner"),
                                ("LABEL_INSTALL", population.INSTALL_LABEL)):
            self.assertIn(f'{const} = "{spelling}"', chaos,
                          f"tests/exit/scan_population.py and tests/chaos/conftest.py disagree "
                          f"about {const}; oaf-runner's backends/docker.py is the upstream")


class ReadLog(unittest.TestCase):
    """A container that vanishes between the `ps` and the read must not be recorded as a clean
    empty log. `docker logs` on a removed container exits non-zero and prints `No such container`
    on stderr; the previous code ignored the exit code and stored that sentence as the log, which
    scans clean. Unreachable until boxes entered the population -- compose services do not vanish."""

    def test_a_readable_container_gives_its_name_and_both_streams(self) -> None:
        self.assertEqual(population.container_name(lambda *a: "/oaf-box-run_1-0-ab\n", "cid"),
                         "oaf-box-run_1-0-ab")
        self.assertEqual(population.read_log(lambda *a: "", "cid", logs=lambda cid: (0, "out+err")),
                         "out+err")

    def test_docker_logs_keeps_both_streams(self) -> None:
        """Most containers log to stderr. Reading stdout alone would make the scan blind to
        exactly the output it exists to read, and nothing else here would notice."""
        import subprocess as real

        class Done:
            returncode, stdout, stderr = 0, "on-stdout ", "on-stderr"

        seen = {}

        def fake(cmd, **kw):
            seen["cmd"], seen["kw"] = cmd, kw
            return Done()

        original = population.subprocess.run
        population.subprocess.run = fake
        try:
            code, text = population.docker_logs("cid")
        finally:
            population.subprocess.run = original
        self.assertEqual(code, 0)
        self.assertIn("on-stdout", text)
        self.assertIn("on-stderr", text, "docker logs dropped stderr, where most containers write")
        self.assertEqual(seen["cmd"], ["docker", "logs", "cid"])
        self.assertTrue(seen["kw"].get("capture_output"))
        self.assertIsNotNone(seen["kw"].get("timeout"), "an unbounded docker logs can hang the suite")

    def test_gone_at_inspect_raises_gone(self) -> None:
        def docker(*args: str) -> str:
            raise AssertionError("docker inspect exited 1: error: no such object: cid")
        with self.assertRaises(population.Gone):
            population.container_name(docker, "cid")

    def test_gone_at_logs_raises_gone_and_never_returns_the_error_text(self) -> None:
        with self.assertRaises(population.Gone):
            population.read_log(lambda *a: "", "cid",
                                logs=lambda cid: (1, "Error response from daemon: No such container: cid"))

    def test_a_real_docker_failure_is_not_swallowed_as_gone(self) -> None:
        """Only a missing container is Gone. Anything else is a fault and must be loud, or the
        scan would quietly skip a container it simply failed to read."""
        with self.assertRaises(AssertionError) as caught:
            population.read_log(lambda *a: "", "cid",
                                logs=lambda cid: (1, "permission denied while talking to the docker daemon"))
        self.assertNotIsInstance(caught.exception, population.Gone)
        self.assertIn("permission denied", str(caught.exception))

    def test_an_inspect_failure_that_is_not_gone_propagates(self) -> None:
        def docker(*args: str) -> str:
            raise AssertionError("docker inspect exited 1: permission denied")
        with self.assertRaises(AssertionError) as caught:
            population.container_name(docker, "cid")
        self.assertNotIsInstance(caught.exception, population.Gone)

    def test_naming_a_container_never_reads_its_log(self) -> None:
        """The forge stub holds the token by design and is skipped by name. If naming also read
        the log, a slow or failing read on a deliberately excluded container would fail the scan."""
        population.container_name(lambda *a: "/github-stub\n", "cid")

    def test_populations_returns_both_halves_from_one_pass(self) -> None:
        """The scan needs the union, and the summary needs the runner-owned count. Asking twice
        would be two moments: a box reaped in between is scanned and then reported absent, and a
        box started in between is reported as scanned when it was not."""
        calls = []

        def docker(*args):
            joined = " ".join(args)
            calls.append(joined)
            return "svc\n" if population.COMPOSE_PROJECT_LABEL in joined else "box\n"

        stack, owned = population.populations(docker, "proj")
        self.assertEqual((stack, owned), (["svc"], ["box"]))
        self.assertEqual(len(calls), 2, calls)
        self.assertNotIn(population.COMPOSE_PROJECT_LABEL, calls[1])
        self.assertIn(f"label={population.INSTALL_LABEL}=proj", calls[1])


class ExitScanHandlesGone(unittest.TestCase):
    """The call sites must record a vanished container, not drop it silently."""

    EXIT = ROOT / "tests" / "integration" / "test_phase3_exit.py"

    def test_both_sites_catch_gone_and_refuse_to_claim_a_clean_scan(self) -> None:
        text = self.EXIT.read_text()
        self.assertEqual(text.count("except Gone:"), 2, "a scan site does not handle a vanished container")
        self.assertEqual(text.count("assert not unread"), 2,
                         "a scan site treats containers it could not read as if they were clean")

    def test_a_skipped_container_is_named_before_it_is_read(self) -> None:
        """`container_name` must be called before the `github-stub` test, and `read_log` after it,
        or the excluded container is read anyway."""
        text = self.EXIT.read_text()
        for block in text.split("for cid in ")[1:]:
            head = block[:600]
            if "container_name" not in head:
                continue
            self.assertLess(head.index("container_name"), head.index("github-stub"),
                            "a scan site reads before it knows what it is reading")
            self.assertLess(head.index("github-stub"), head.index("read_log"),
                            "a scan site reads the log of a container it then discards")

    def test_no_site_reads_logs_without_checking_the_exit_code(self) -> None:
        """The defect in plain form: `docker logs` straight into the scanned texts."""
        text = self.EXIT.read_text()
        for line in text.splitlines():
            if '"docker", "logs"' in line or "'docker', 'logs'" in line:
                self.fail(f"a scan site shells out to docker logs without read_log: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
