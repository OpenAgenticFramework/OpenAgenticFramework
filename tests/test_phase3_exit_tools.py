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
        self.assertEqual(population.read_log("cid", logs=lambda cid: (0, "out+err")), "out+err")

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
            population.read_log("cid",
                                logs=lambda cid: (1, "Error response from daemon: No such container: cid"))

    def test_a_real_docker_failure_is_not_swallowed_as_gone(self) -> None:
        """Only a missing container is Gone. Anything else is a fault and must be loud, or the
        scan would quietly skip a container it simply failed to read."""
        with self.assertRaises(AssertionError) as caught:
            population.read_log("cid",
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
        called = []
        original = population.subprocess.run
        population.subprocess.run = lambda *a, **k: called.append(a) or (_ for _ in ()).throw(
            AssertionError("the log was read while only the name was wanted"))
        try:
            self.assertEqual(population.container_name(lambda *a: "/github-stub\n", "cid"),
                             "github-stub")
        finally:
            population.subprocess.run = original
        self.assertEqual(called, [], "naming a container shelled out to docker")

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


class ReadContainerTexts(unittest.TestCase):
    """The scan loop itself, run with fakes. It used to be written twice inside an integration
    file that needs a docker stack, so the only guards possible were greps for its source -- and
    `except Gone: pass` passes a grep."""

    def _docker(self, stack, owned, names, gone=(), failing=()):
        def docker(*args):
            joined = " ".join(args)
            if joined.startswith("ps"):
                return " ".join(owned if population.MANAGED_LABEL in joined else stack)
            cid = args[-1]
            if cid in gone:
                raise AssertionError(f"docker inspect exited 1: error: no such object: {cid}")
            if cid in failing:
                raise AssertionError("docker inspect exited 1: permission denied")
            return "/" + names[cid]
        return docker

    def _logs(self, texts, gone=()):
        def logs(cid):
            if cid in gone:
                return 1, f"Error response from daemon: No such container: {cid}"
            return 0, texts.get(cid, "")
        return logs

    def test_it_reads_the_stack_and_the_boxes_and_counts_the_boxes(self) -> None:
        texts, unread, boxes = population.read_container_texts(
            self._docker(["s1"], ["b1"], {"s1": "api", "b1": "oaf-box-1"}),
            "proj", logs=self._logs({"s1": "api log", "b1": "box log"}))
        self.assertEqual(texts, {"logs api": "api log", "logs oaf-box-1": "box log"})
        self.assertEqual(unread, [])
        self.assertEqual(boxes, 1, "the runner-owned container was not counted")

    def test_a_container_gone_at_inspect_is_reported_not_recorded_clean(self) -> None:
        """The defect this whole change exists to close: an unreadable container must never
        arrive in the scanned texts as an empty, clean log."""
        texts, unread, _ = population.read_container_texts(
            self._docker(["s1"], ["b1"], {"s1": "api"}, gone=("b1",)),
            "proj", logs=self._logs({"s1": "api log"}))
        self.assertEqual(unread, ["b1"])
        self.assertNotIn("logs b1", texts)
        self.assertEqual(list(texts), ["logs api"])

    def test_a_container_gone_at_the_log_read_is_reported_not_recorded_clean(self) -> None:
        texts, unread, _ = population.read_container_texts(
            self._docker(["s1"], ["b1"], {"s1": "api", "b1": "oaf-box-1"}),
            "proj", logs=self._logs({"s1": "api log"}, gone=("b1",)))
        self.assertEqual(unread, ["b1"])
        self.assertNotIn("logs oaf-box-1", texts)
        self.assertNotIn("", texts.values())

    def test_a_skipped_container_is_never_read(self) -> None:
        read = []

        def logs(cid):
            read.append(cid)
            return 0, "text"

        texts, unread, _ = population.read_container_texts(
            self._docker(["s1", "s2"], [], {"s1": "github-stub", "s2": "api"}),
            "proj", skip=lambda name: "github-stub" in name, logs=logs)
        self.assertEqual(list(texts), ["logs api"])
        self.assertEqual(read, ["s2"], "the excluded container's log was read anyway")
        self.assertEqual(unread, [])

    def test_a_real_docker_fault_is_not_quietly_an_unread_container(self) -> None:
        """Only a missing container is Gone. A permissions fault must be loud, or the scan
        silently skips a container it merely failed to read."""
        with self.assertRaises(AssertionError) as caught:
            population.read_container_texts(
                self._docker(["s1"], [], {}, failing=("s1",)), "proj", logs=self._logs({}))
        self.assertNotIsInstance(caught.exception, population.Gone)
        self.assertIn("permission denied", str(caught.exception))

    def test_a_container_in_both_populations_is_read_once_and_counted_once(self) -> None:
        texts, _, boxes = population.read_container_texts(
            self._docker(["c1"], ["c1"], {"c1": "both"}), "proj", logs=self._logs({"c1": "x"}))
        self.assertEqual(list(texts), ["logs both"])
        self.assertEqual(boxes, 1)


class ExitScanWiring(unittest.TestCase):
    """The integration file must take its scan from the helper and refuse on unread containers.
    These are source checks, which is all that is possible over a file needing a docker stack --
    so they are deliberately narrow, and the behaviour above is where the loop is actually tested."""

    EXIT = ROOT / "tests" / "integration" / "test_phase3_exit.py"

    def test_both_sites_call_the_helper_and_neither_enumerates_its_own(self) -> None:
        text = self.EXIT.read_text()
        self.assertEqual(text.count("read_container_texts(p.docker, p.project"), 2,
                         "a scan site does not take its containers from the helper")
        self.assertNotIn('"ps", "-aq"', text, "a scan site enumerates containers of its own")
        self.assertNotIn("owned_ids(", text, "the box count comes from a second enumeration")

    def test_both_sites_refuse_rather_than_claim_a_clean_scan(self) -> None:
        text = self.EXIT.read_text()
        self.assertEqual(text.count("assert not unread"), 2,
                         "a scan site treats containers it could not read as if they were clean")

    def test_no_site_reads_a_log_behind_the_helper(self) -> None:
        """Either spelling loses something: a bare `docker logs` skips the exit-code check, and
        `p.docker("logs", ...)` returns stdout only, so stderr-logging containers scan as empty."""
        text = self.EXIT.read_text()
        for n, line in enumerate(text.splitlines(), 1):
            flat = line.replace("'", '"').replace(" ", "")
            if '"docker","logs"' in flat or 'p.docker("logs"' in flat:
                self.fail(f"line {n} reads a container log without the helper: {line.strip()}")

    def test_the_platform_helper_still_carries_dockers_stderr(self) -> None:
        """`Gone` is recognised by matching docker's own wording inside the AssertionError that
        `Platform.docker` raises. If that helper stops including stderr, every vanished container
        becomes a hard error instead, and nothing else here would notice."""
        src = (ROOT / "tests" / "integration" / "test_phase4_workflows.py").read_text()
        body = src[src.index("    def docker(self,"):]
        body = body[:body.index("\n    def ", 1)]
        self.assertIn("done.stderr", body,
                      "Platform.docker no longer reports docker's stderr, so Gone cannot match")
        self.assertIn("raise AssertionError", body)


if __name__ == "__main__":
    unittest.main()
