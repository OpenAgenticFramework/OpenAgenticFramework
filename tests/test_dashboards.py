# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The example operator dashboards may use only M13's metric names (OpenAgenticFramework#318, G47).
Run from the root:

    python3 -I -m unittest discover -s tests -v

Each test that plants a fault is a negative control: it must fail the check, or the check is broken.
"""

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_dashboards as cd  # noqa: E402

DASHBOARDS = ROOT / "docs" / "operations" / "dashboards"
M13 = ROOT / "docs" / "architecture" / "contracts" / "M13-observability.md"
# The three areas the issue names; one file each.
EXPECTED_FILES = {"runs.json", "runner-boxes.json", "platform-health.json"}


def panel(expr: str) -> dict:
    return {"type": "timeseries", "title": "planted", "targets": [{"refId": "A", "expr": expr}]}


def dashboard(*exprs: str) -> dict:
    return {"title": "planted", "panels": [panel(e) for e in exprs]}


class MetricList(unittest.TestCase):
    def test_reads_every_row_of_m13(self):
        metrics = cd.read_metrics(M13.read_text())
        self.assertGreaterEqual(len(metrics), cd.MIN_METRICS)
        self.assertEqual(metrics["oaf.runs.queue_depth"], ("gauge", ""))
        self.assertEqual(metrics["oaf.runs.queue_oldest_wait"], ("gauge", "s"))
        self.assertEqual(metrics["oaf.http.server.duration"], ("histogram", "ms"))
        self.assertEqual(metrics["oaf.files.bytes"], ("counter", "bytes"))

    def test_a_short_table_fails(self):
        with self.assertRaises(cd.CheckError):
            cd.read_metrics("### Metric names\n\n| Name | Kind, unit |\n|---|---|\n| `oaf.a` | gauge |\n")

    def test_an_unknown_kind_fails(self):
        text = M13.read_text().replace("| `oaf.boxes.lost` | counter |", "| `oaf.boxes.lost` | summary |")
        with self.assertRaises(cd.CheckError):
            cd.read_metrics(text)

    def test_prometheus_names(self):
        names = cd.prometheus_names(cd.read_metrics(M13.read_text()))
        for n in ("oaf_runs_queue_depth", "oaf_runs_queue_oldest_wait_seconds", "oaf_runs_ended_total",
                  "oaf_files_bytes_total", "oaf_http_server_duration_milliseconds_bucket",
                  "oaf_http_server_duration_milliseconds_count"):
            self.assertIn(n, names)
        # A gauge has no _total; a counter has no bare name.
        self.assertNotIn("oaf_runs_queue_depth_total", names)
        self.assertNotIn("oaf_runs_ended", names)


class Expressions(unittest.TestCase):
    def test_labels_and_grouping_are_not_metrics(self):
        got = cd.metrics_in(
            'histogram_quantile(0.95, sum by (le, oaf_status) '
            '(rate(oaf_boxes_start_duration_milliseconds_bucket{oaf_status!="ok"}[$__rate_interval])))'
        )
        self.assertEqual(got, {"oaf_boxes_start_duration_milliseconds_bucket"})

    def test_a_bare_identifier_is_a_metric(self):
        self.assertEqual(cd.metrics_in("sum(rate(http_requests_total[5m]))"), {"http_requests_total"})

    def test_name_matcher_is_refused(self):
        with self.assertRaises(cd.CheckError):
            cd.metrics_in('{__name__=~"oaf_.*"}')


class Shipped(unittest.TestCase):
    def setUp(self):
        self.allowed = cd.prometheus_names(cd.read_metrics(M13.read_text()))

    def test_one_dashboard_per_area(self):
        self.assertEqual({p.name for p in DASHBOARDS.glob("*.json")}, EXPECTED_FILES)

    def test_every_shipped_dashboard_passes(self):
        for path in sorted(DASHBOARDS.glob("*.json")):
            with self.subTest(path.name):
                used = cd.check_dashboard(json.loads(path.read_text()), self.allowed)
                self.assertTrue(used, f"{path.name} uses no metric")

    def test_the_script_passes_on_the_repository(self):
        r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "check_dashboards.py")],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 problems", r.stdout)

    def test_readme_exists(self):
        self.assertTrue((DASHBOARDS / "README.md").is_file())


class PlantedFaults(unittest.TestCase):
    """Each planted dashboard must fail."""

    def setUp(self):
        self.allowed = cd.prometheus_names(cd.read_metrics(M13.read_text()))

    def assertFails(self, dash):
        with self.assertRaises(cd.CheckError):
            cd.check_dashboard(dash, self.allowed)

    def test_invented_name(self):
        self.assertFails(dashboard("oaf_runs_queue_depth", "oaf_runner_capacity"))

    def test_name_from_outside_the_platform(self):
        self.assertFails(dashboard("up"))

    def test_wrong_suffix_for_kind(self):
        self.assertFails(dashboard("oaf_runs_queue_depth_total"))

    def test_bare_counter(self):
        self.assertFails(dashboard("rate(oaf_runs_ended[5m])"))

    def test_nested_in_a_row(self):
        dash = {"title": "x", "panels": [{"type": "row", "title": "r", "panels": [panel("oaf_made_up")]}]}
        self.assertFails(dash)

    def test_in_a_template_variable(self):
        dash = dashboard("oaf_runs_queue_depth")
        dash["templating"] = {"list": [{"name": "m", "type": "query", "query": "label_values(oaf_made_up, job)"}]}
        self.assertFails(dash)

    def test_target_without_expr(self):
        dash = dashboard("oaf_runs_queue_depth")
        dash["panels"][0]["targets"].append({"refId": "B", "rawSql": "select 1"})
        self.assertFails(dash)

    def test_panel_without_targets(self):
        dash = dashboard("oaf_runs_queue_depth")
        dash["panels"].append({"type": "timeseries", "title": "empty"})
        self.assertFails(dash)

    def test_planted_into_a_shipped_dashboard(self):
        for path in sorted(DASHBOARDS.glob("*.json")):
            with self.subTest(path.name):
                dash = copy.deepcopy(json.loads(path.read_text()))
                first = next(p for p in cd.walk_panels(dash["panels"]) if p.get("type") != "row")
                first["targets"][0]["expr"] = "oaf_tenant_purge_stalled"
                self.assertFails(dash)

    def test_script_exits_non_zero(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            Path(d, "bad.json").write_text(json.dumps(dashboard("oaf_made_up")))
            r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "check_dashboards.py"), d],
                               cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("oaf_made_up", r.stdout)

    def test_script_fails_on_an_empty_directory(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "check_dashboards.py"), d],
                               cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
