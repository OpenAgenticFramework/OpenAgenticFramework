# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The assistant benchmark's checks and report (scripts/assistant_bench/).

    python3 -I -m unittest discover -s tests -v

Every pass check gets one planted input that must pass and one that must fail, so a check that
always says yes (or always no) cannot hide here. The live run is scripts/assistant_bench/run.py;
nothing in this file talks to a platform.
"""

import importlib.util
import json
import tempfile
import urllib.parse
import sys
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent / "scripts" / "assistant_bench"
sys.path.insert(0, str(BENCH))

import bench_api as bench  # noqa: E402
import bench_checks as checks  # noqa: E402
import bench_report as report  # noqa: E402
import bench_tasks as tasks  # noqa: E402

# The entry point, under a name of its own: "run" is also e2e/first_run's module.
_spec = importlib.util.spec_from_file_location("assistant_bench_run", BENCH / "run.py")
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)

PAGE = """<html><body><table class="infobox"><tr><td>not this</td></tr></table>
<table class="wikitable sortable"><tr><th>Name</th><th colspan="2">Place</th><th>Year</th></tr>
<tr><td>Brown</td><td>Providence</td><td>RI</td><td>1764</td></tr>
<tr><td rowspan="2">Columbia</td><td>New York</td><td>NY</td><td>1754</td></tr>
<tr><td>Manhattan</td><td>NY</td><td>1754<table><tr><td>nested</td></tr></table></td></tr>
<tr class="sortbottom"><td colspan="4">Total</td></tr></table></body></html>"""


class TableToCsv(unittest.TestCase):
    def test_the_page_table_shape_counts_spans_and_skips_header_footer_and_nested(self):
        self.assertEqual(checks.page_table_shape(PAGE), (3, 4))

    def test_a_page_with_no_table_is_refused(self):
        with self.assertRaises(ValueError):
            checks.page_table_shape("<p>no table</p>")

    GOOD = (b"Name,Place,State,Year\nBrown,Providence,RI,1764\nColumbia,New York,NY,1754\n"
            b"Columbia,Manhattan,NY,1754\n")

    def test_the_page_table_grid_carries_spans_and_drops_footnotes(self):
        t = checks.page_table(PAGE.replace("Brown<", "Brown<sup class=\"reference\">[3]</sup><"))
        self.assertEqual(t["header"], ["Name", "Place", "Place", "Year"])
        self.assertEqual(t["rows"][0], ["Brown", "Providence", "RI", "1764"])
        self.assertEqual(t["rows"][2], ["Columbia", "Manhattan", "NY", "1754"])  # the rowspan carried down

    def test_planted_pass_a_csv_of_the_same_shape_names_and_rows(self):
        ok, why = checks.check_csv_matches_table(self.GOOD, "ivy.csv", checks.page_table(PAGE))
        self.assertTrue(ok, why)

    def test_planted_fail_a_row_missing(self):
        raw = b"Name,Place,State,Year\nBrown,Providence,RI,1764\n"
        ok, why = checks.check_csv_matches_table(raw, "ivy.csv", checks.page_table(PAGE))
        self.assertFalse(ok)
        self.assertIn("1 data row", why)

    def test_planted_fail_right_shape_wrong_values(self):
        raw = self.GOOD.replace(b"Brown,Providence", b"Vassar,Poughkeepsie")
        ok, why = checks.check_csv_matches_table(raw, "ivy.csv", checks.page_table(PAGE))
        self.assertFalse(ok)
        self.assertIn("row 1", why)

    def test_planted_fail_right_shape_wrong_header(self):
        raw = self.GOOD.replace(b"Name,Place,State,Year", b"a,b,c,d")
        ok, why = checks.check_csv_matches_table(raw, "ivy.csv", checks.page_table(PAGE))
        self.assertFalse(ok)
        self.assertIn("header", why)

    def test_planted_fail_not_a_csv_file(self):
        self.assertFalse(checks.check_csv_matches_table(self.GOOD, "table.txt", checks.page_table(PAGE))[0])

    def test_quoted_commas_and_a_semicolon_dialect_count_right(self):
        self.assertEqual(checks.csv_shape(b'a,b\n"x, y",2\n\n'), (1, 2))
        self.assertEqual(checks.csv_shape(b"a;b;c\n1;2;3\n4;5;6\n"), (2, 3))


FEEDS = {k: v[1] for k, v in tasks.FEEDS.items()}


def feed_items():
    return [
        {"title": "A", "link": "https://example.com/a", "source": "Hacker News", "topic": "AI"},
        {"title": "B", "link": "https://www.bbc.co.uk/news/b", "source": "BBC", "topic": "business"},
        {"title": "C", "link": "https://arstechnica.com/c", "source": "ars", "topic": "science"},
    ]


class FeedsToOneJson(unittest.TestCase):
    def test_planted_pass_one_file_three_sources_four_fields(self):
        ok, why = checks.check_feed_export([("digest.json", json.dumps({"items": feed_items()}).encode())], FEEDS)
        self.assertTrue(ok, why)

    def test_planted_pass_and_fail_topics_outside_the_six(self):
        topics = tasks.FEED_TOPICS
        ok, why = checks.check_feed_export([("d.json", json.dumps(feed_items()).encode())], FEEDS, topics=topics)
        self.assertTrue(ok, why)
        items = feed_items()
        items[2]["topic"] = "Space"
        ok, why = checks.check_feed_export([("d.json", json.dumps(items).encode())], FEEDS, topics=topics)
        self.assertFalse(ok)
        self.assertIn("Space", why)

    def test_planted_fail_a_feed_absent(self):
        items = feed_items()[:2]
        ok, why = checks.check_feed_export([("digest.json", json.dumps(items).encode())], FEEDS)
        self.assertFalse(ok)
        self.assertIn("Ars Technica", why)

    def test_planted_fail_a_field_missing(self):
        items = feed_items()
        del items[1]["topic"]
        self.assertFalse(checks.check_feed_export([("d.json", json.dumps(items).encode())], FEEDS)[0])

    def test_planted_fail_one_file_per_feed_is_not_one_file(self):
        files = [(f"{i}.json", json.dumps([it]).encode()) for i, it in enumerate(feed_items())]
        ok, why = checks.check_feed_export(files, FEEDS)
        self.assertFalse(ok)
        self.assertIn("3 JSON file(s)", why)


class Documents(unittest.TestCase):
    def test_planted_pass_summary(self):
        doc = b"# Ada Lovelace\n- English mathematician\n- Worked with Babbage\n- Wrote notes\n- Analytical Engine\n- 1843\n"
        self.assertTrue(checks.check_summary_doc("s.md", doc, 3, 10, ("Lovelace",))[0])

    def test_planted_fail_summary_without_bullets(self):
        self.assertFalse(checks.check_summary_doc("s.md", b"Ada Lovelace was a mathematician.", 3, 10, ("Lovelace",))[0])

    def test_planted_fail_summary_about_something_else(self):
        doc = b"- a\n- b\n- c\n"
        self.assertFalse(checks.check_summary_doc("s.md", doc, 3, 10, ("Lovelace",))[0])

    def test_planted_pass_and_fail_digest_links(self):
        doc = "\n".join(f"- [s{i}](https://example.com/{i})" for i in range(5)).encode()
        self.assertTrue(checks.check_links_doc("d.md", doc, 5)[0])
        self.assertFalse(checks.check_links_doc("d.md", doc[: doc.index(b"\n")], 5)[0])

    def test_comment_links_do_not_count_as_stories(self):
        three = "\n".join(f"- [s{i}](https://example.com/{i}) ([comments](https://news.ycombinator.com/item?id={i}))"
                          for i in range(3)).encode()
        self.assertTrue(checks.check_links_doc("d.md", three, 5)[0])  # without the exclusion: six links
        self.assertFalse(checks.check_links_doc("d.md", three, 5, ("news.ycombinator.com",))[0])


class WebhookAnswers(unittest.TestCase):
    def test_planted_pass_order_total(self):
        total, count = checks.order_totals(tasks.ORDER)
        self.assertEqual((total, count), (33.74, 3))
        self.assertTrue(checks.check_order_answer(200, {"total": 33.74, "count": 3}, tasks.ORDER)[0])
        self.assertTrue(checks.check_order_answer(200, {"body": json.dumps({"total": "33.74", "count": 3})},
                                                  tasks.ORDER)[0])

    def test_planted_fail_order_total(self):
        self.assertFalse(checks.check_order_answer(200, {"total": 33.0, "count": 3}, tasks.ORDER)[0])
        self.assertFalse(checks.check_order_answer(202, {"run_id": "r"}, tasks.ORDER)[0])

    def test_planted_pass_and_fail_ages(self):
        today = date(2026, 12, 2)
        want = checks.ages(tasks.PEOPLE, today)
        self.assertEqual([n for n, _ in want], ["Bruno", "Divya", "Ana", "Chen"])
        good = {"people": [{"name": n, "age": a} for n, a in want]}
        self.assertTrue(checks.check_ages_answer(200, good, tasks.PEOPLE, today)[0])
        unsorted = {"people": list(reversed(good["people"]))}
        self.assertFalse(checks.check_ages_answer(200, unsorted, tasks.PEOPLE, today)[0])
        wrong = {"people": [{"name": n, "age": a + 5} for n, a in want]}
        self.assertFalse(checks.check_ages_answer(200, wrong, tasks.PEOPLE, today)[0])

    def test_planted_pass_and_fail_sentiment(self):
        self.assertTrue(checks.check_sentiment_answer(200, {"sentiment": "Positive"}, "positive")[0])
        self.assertFalse(checks.check_sentiment_answer(200, {"sentiment": "neutral"}, "positive")[0])


class Records(unittest.TestCase):
    def test_planted_pass_expense_record_nested(self):
        raw = json.dumps({"expense": {"Name": "Dana Reyes", "amount": "42.50", "reason": "x"}}).encode()
        self.assertTrue(checks.check_json_record("e.json", raw, {"amount": 42.5, "name": "Dana Reyes"})[0])

    def test_planted_pass_and_fail_expense_reason(self):
        good = json.dumps(tasks.EXPENSE).encode()
        self.assertTrue(checks.check_json_record("e.json", good, tasks.EXPENSE)[0])
        wrong = json.dumps(dict(tasks.EXPENSE, reason="Lunch")).encode()
        ok, why = checks.check_json_record("e.json", wrong, tasks.EXPENSE)
        self.assertFalse(ok)
        self.assertIn("reason", why)

    def test_planted_fail_expense_record(self):
        raw = json.dumps({"name": "Dana Reyes", "amount": 24.5}).encode()
        self.assertFalse(checks.check_json_record("e.json", raw, {"amount": 42.5, "name": "Dana Reyes"})[0])
        self.assertFalse(checks.check_json_record("e.json", b"not json", {"amount": 1})[0])

    def test_planted_pass_and_fail_category(self):
        self.assertTrue(checks.check_category_record("c.json", b'{"category": "Sales"}', {"support", "sales", "spam"})[0])
        self.assertFalse(checks.check_category_record("c.json", b'{"category": "urgent"}', {"support", "sales", "spam"})[0])

    def test_planted_pass_and_fail_invoice(self):
        good = {"answer": 'Done: ```json\n{"invoice_number": "INV-2041", "date": "2026-11-30", "total": 1234.50}\n```'}
        self.assertTrue(checks.check_invoice_answer(good, tasks.INVOICE)[0])
        self.assertTrue(checks.check_invoice_answer({"data": {"invoice_number": "INV-2041", "date": "2026-11-30",
                                                              "total": "1,234.50"}}, tasks.INVOICE)[0])
        self.assertFalse(checks.check_invoice_answer({"answer": "I cannot read PDF files."}, tasks.INVOICE)[0])
        bad = {"data": {"invoice_number": "INV-2041", "date": "2026-11-30", "total": 1200}}
        self.assertFalse(checks.check_invoice_answer(bad, tasks.INVOICE)[0])

    def test_the_planted_invoice_is_a_pdf_with_its_text_and_a_true_xref(self):
        raw = checks.make_pdf(tasks.INVOICE_LINES)
        self.assertTrue(raw.startswith(b"%PDF-1.4"))
        self.assertIn(b"(Invoice number: INV-2041) Tj", raw)
        xref = int(raw.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
        self.assertEqual(raw[xref:xref + 4], b"xref")
        first = int(raw[xref:].split(b"\n")[3][:10])
        self.assertEqual(raw[first:first + 7], b"1 0 obj")


class Graphs(unittest.TestCase):
    GRAPH = {"nodes": [{"id": "s", "kind": {"slug": "trigger.schedule"}, "settings": {"cron": "0 * * * *"}},
                       {"id": "c", "kind": {"slug": "data.code"}},
                       {"id": "f", "kind": {"slug": "output.artifact"}}],
             "edges": [{"from_node": "s", "to_node": "c"}, {"from_node": "c", "to_node": "f"}]}

    def test_planted_pass_and_fail_graph(self):
        self.assertTrue(checks.check_graph(self.GRAPH, ["data.code"], order=["trigger.schedule", "output.artifact"])[0])
        self.assertFalse(checks.check_graph(self.GRAPH, ["human.approval"])[0])
        self.assertFalse(checks.check_graph(self.GRAPH, [], order=["output.artifact", "data.code"])[0])
        self.assertFalse(checks.check_graph(self.GRAPH, [], any_of=[["output.write_file", "tool.call"]])[0])

    def test_planted_pass_and_fail_hourly(self):
        for good in ({"cron": "0 * * * *"}, {"every_minutes": 60}, {"interval_s": 3600}, "15 * * * *"):
            self.assertTrue(checks.check_hourly(good)[0], good)
        for bad in ({"cron": "0 8 * * *"}, {"every_minutes": 15}, {"daily_at": "08:00"}, {"interval_s": 300}, {},
                    {"cron": "75 * * * *"}):
            self.assertFalse(checks.check_hourly(bad)[0], bad)

    def test_planted_pass_and_fail_daily_at(self):
        for good in ({"daily_at": "08:00", "time_zone": "UTC"}, {"cron": "0 8 * * *"}, "0 8 * * *"):
            self.assertTrue(checks.check_daily_at(good, 8)[0], good)
        for bad in ({"daily_at": "09:00"}, {"cron": "0 * * * *"}, {"every_minutes": 1440},
                    {"cron": "30 8 * * *"}, {"daily_at": "08:30"},
                    {"cron": "0 8 * * 1-5"}, {"daily_at": "08:00", "time_zone": "Europe/Madrid"}):
            self.assertFalse(checks.check_daily_at(bad, 8)[0], bad)

    def test_planted_pass_and_fail_keyword_branch(self):
        slugs = {"w": "trigger.watcher", "if": "logic.if", "post": "output.webhook"}
        self.assertTrue(checks.check_branch({"w": "produced", "post": "produced"}, {"w": "produced", "post": "skipped"},
                                            slugs, {"output.webhook"})[0])
        self.assertFalse(checks.check_branch({"post": "produced"}, {"post": "produced"}, slugs, {"output.webhook"})[0])
        self.assertFalse(checks.check_branch({"post": "failed"}, {}, slugs, {"output.webhook"})[0])
        self.assertFalse(checks.check_branch({}, {}, {"w": "trigger.watcher"}, {"output.webhook"})[0])


class AgentRuns(unittest.TestCase):
    def test_planted_pass_and_fail_temperature(self):
        self.assertTrue(checks.check_temperature_answer({"answer": "Berlin is at 3.4 °C now."}, 4.0, 3)[0])
        self.assertTrue(checks.check_temperature_answer({"answer": "It is -2 degrees Celsius."}, None, 3)[0])
        self.assertFalse(checks.check_temperature_answer({"answer": "Berlin is at 19 °C now."}, 4.0, 3)[0])
        self.assertFalse(checks.check_temperature_answer({"answer": "It is cold."}, 4.0, 3)[0])

    def test_planted_pass_and_fail_multi_step(self):
        ev = [{"type": "run.tool_call.completed", "payload": {"tool_id": "http.get"}}] * 2
        self.assertTrue(checks.check_multi_step(ev, 2)[0])
        self.assertFalse(checks.check_multi_step(ev[:1] + [{"type": "run.tool_call.started"}], 2)[0])

    def test_agent_input_follows_the_agents_schema(self):
        self.assertEqual(bench.agent_input(None, "hi"), {"message": "hi"})
        schema = {"properties": {"note": {"type": "string"}, "page_url": {"type": "string"}}, "required": ["note"]}
        self.assertEqual(bench.agent_input(schema, "https://x.org/a"), {"page_url": "https://x.org/a"})
        self.assertEqual(bench.agent_input(schema, "Berlin"), {"note": "Berlin"})
        self.assertEqual(bench.agent_input({"properties": {"n": {"type": "integer"}}}, "x"), {"message": "x"})

    def test_a_form_is_filled_by_its_own_field_names(self):
        schema = {"properties": {"employee_name": {"type": "string"}, "expense_amount": {"type": "number"},
                                 "why": {"type": "string"}}}
        got = bench.fill_form(schema, dict(tasks.EXPENSE))
        self.assertEqual(got["employee_name"], "Dana Reyes")
        self.assertEqual(got["expense_amount"], 42.5)
        self.assertEqual(got["why"], tasks.EXPENSE["reason"])
        self.assertEqual(bench.fill_form(None, {"a": 1}), {"a": 1})


class Report(unittest.TestCase):
    def rows(self):
        a = report.Row(id="a", kind="agent", title="A", assistant_turns=3, approvals=2, wall_s=100,
                       input_tokens=1000, output_tokens=200, cost_usd=0.05).finish(True)
        b = report.Row(id="b", kind="workflow", title="B", wall_s=50, cost_usd=0.10).finish(False, "check: no file")
        c = report.Row(id="c", kind="workflow", title="C", reason="not run: setup")
        return [a, b, c]

    def test_the_score_counts_a_task_not_run_against_it(self):
        s = report.summary(self.rows())
        self.assertEqual((s["passed"], s["total"], s["score"], s["not_run"]), (1, 3, "1/3", 1))
        self.assertEqual(s["cost_usd"], 0.15)
        self.assertEqual(s["input_tokens"], 1000)

    def test_markdown_names_each_failing_task_and_why(self):
        md = report.to_markdown(self.rows(), {"model": "m", "provider": "p", "glue_sha": "abc"})
        self.assertIn("**Score: 1/3**", md)
        self.assertIn("- **b** (FAIL): check: no file", md)
        self.assertIn("- **c** (NOT RUN): not run: setup", md)
        self.assertEqual(md.count("\n| "), 4)  # the header and three rows

    def test_json_holds_every_row(self):
        doc = json.loads(report.to_json(self.rows(), {}))
        self.assertEqual([t["id"] for t in doc["tasks"]], ["a", "b", "c"])
        self.assertEqual(doc["summary"]["score"], "1/3")

    def test_redact_removes_secrets_longest_first(self):
        self.assertEqual(report.redact("k=sk-or-abcdef and sk-or", ["sk-or", "sk-or-abcdef"]),
                         "k=[redacted] and [redacted]")
        self.assertEqual(report.redact("abc", ["", "ab"]), "abc")  # too short to be a secret


class FakeConv:
    def __init__(self):
        self.said, self.ended, self.id = [], False, "asc_1"
        self.messages_sent = self.approvals = self.model_calls = self.tool_calls = self.human_answers = 0
        self.log = []

    def say(self, text):
        self.said.append(text)

    def end(self):
        self.ended = True

    def targets(self, kind):
        return ["wf_1"] if kind == "workflow" else []

    def assistant_turns(self):
        return 0


class FakeApi:
    """Triggers of wf_1 listed, and every call recorded."""

    def __init__(self):
        self.calls = []

    def pages(self, path, limit=200, max_pages=20):
        if path.startswith("/v1/triggers"):
            return [{"id": "trg_1", "enabled": True, "target": {"kind": "workflow", "id": "wf_1"}}]
        return []

    def call(self, method, path, body=None, headers=None):
        self.calls.append((method, path))
        return 200, {}


class SpendGuards(unittest.TestCase):
    """Both money guards fail CLOSED: what cannot be read stops the run, never waves it through."""

    def test_reserve_refuses_when_the_credit_cannot_be_read(self):
        for info in ({}, {"limit_remaining": None}, {"limit_remaining": True}, {"limit_remaining": "12"}, None):
            self.assertIn("could not be read", bench.reserve_refusal(info, 5.0), info)

    def test_reserve_refuses_under_and_allows_over(self):
        self.assertIn("under the $5.00 reserve", bench.reserve_refusal({"limit_remaining": 4.99}, 5.0))
        self.assertIsNone(bench.reserve_refusal({"limit_remaining": 5.01}, 5.0))

    def test_a_reserve_of_zero_is_off_on_purpose(self):
        self.assertIsNone(bench.reserve_refusal({}, 0))

    def test_budget_refuses_when_the_spend_cannot_be_read(self):
        self.assertIn("could not be read", bench.budget_refusal(None, 1.0, 3.0))
        self.assertIn("could not be read", bench.budget_refusal(1.0, None, 3.0))

    def test_budget_stops_at_the_cap(self):
        self.assertIn("spend cap", bench.budget_refusal(10.0, 13.0, 3.0))
        self.assertIsNone(bench.budget_refusal(10.0, 12.9, 3.0))
        self.assertIsNone(bench.budget_refusal(None, None, 0))

    def test_a_build_whose_spend_cannot_be_read_never_sends_the_request(self):
        conv = FakeConv()
        task = tasks.select("webhook_order_total")[0]
        with self.assertRaises(bench.Fail) as caught:
            bench.build(FakeApi(), task, conv, 60, 60, 1, spent=lambda: None, budget_usd=3.0)
        self.assertIn("not started", str(caught.exception))
        self.assertEqual(conv.said, [])
        self.assertTrue(conv.ended, "a refused build still ends its conversation")

    def test_a_provider_with_no_account_endpoint_reads_as_unknown(self):
        self.assertEqual(bench.provider_key("anthropic", "k"), {})
        self.assertIsNotNone(bench.reserve_refusal(bench.provider_key("anthropic", "k"), 5.0))


class TriggersOff(unittest.TestCase):
    def test_a_failed_build_still_turns_its_workflows_triggers_off(self):
        api, conv = TriggerApi(), FakeConv()
        task = tasks.select("rss_hourly_one_json")[0]
        saved = (bench.build, bench.Conversation, bench.provider_usage_usd, bench.platform_usage,
                 bench.admit_hosts, run.USAGE_SETTLE_S)

        def failing_build(*a, **k):
            raise bench.Fail("build: nothing published within 900 s")
        try:
            bench.build, bench.Conversation = failing_build, lambda *a, **k: conv
            bench.provider_usage_usd, bench.platform_usage = (lambda *a: 1.0), (lambda *a: {})
            bench.admit_hosts, run.USAGE_SETTLE_S = (lambda *a, **k: None), 0
            ctx = tasks.Ctx(api=api, tenant="t", model={})
            with tempfile.TemporaryDirectory() as out:
                row = run.run_task(ctx, task, "openrouter", "k", Path(out), [], 60, 60, 3.0)
        finally:
            (bench.build, bench.Conversation, bench.provider_usage_usd, bench.platform_usage,
             bench.admit_hosts, run.USAGE_SETTLE_S) = saved
        self.assertEqual(row.result, "FAIL")
        self.assertEqual(api.on, {"trg_1": False, "trg_2": False})
        self.assertEqual(row.evidence.get("triggers_disabled"), 1)
        self.assertNotIn("triggers_left_on", row.evidence)


class TriggerApi:
    """Triggers whose disable answers ``answer``, and which stay on when ``sticky``."""

    def __init__(self, answer=200, sticky=False, applies=None):
        self.answer, self.sticky, self.on = answer, sticky, {"trg_1": True, "trg_2": False}
        self.applies = (answer == 200 and not sticky) if applies is None else applies

    def pages(self, path, limit=200, max_pages=20):
        return [{"id": i, "enabled": on, "target": {"kind": "workflow", "id": "wf_1"}} for i, on in self.on.items()]

    def call(self, method, path, body=None, headers=None):
        tid = path.split("/")[3]
        if self.applies:
            self.on[tid] = False
        return self.answer, {}


class TriggersChecked(unittest.TestCase):
    def test_a_confirmed_disable_counts(self):
        self.assertEqual(bench.disable_triggers(TriggerApi(), "wf_1"), 1)

    def test_a_refused_disable_stops_with_the_trigger_named(self):
        with self.assertRaises(bench.TriggersLeftOn) as caught:
            bench.disable_triggers(TriggerApi(answer=500), "wf_1")
        self.assertIn("trg_1", str(caught.exception))
        self.assertIn("wf_1", str(caught.exception))

    def test_a_refusal_counts_even_when_the_list_then_reads_off(self):
        with self.assertRaises(bench.TriggersLeftOn) as caught:
            bench.disable_triggers(TriggerApi(answer=500, applies=True), "wf_1")
        self.assertIn("disable answered trg_1 (500", str(caught.exception))

    def test_a_disable_that_answered_ok_but_left_it_on_stops(self):
        with self.assertRaises(bench.TriggersLeftOn):
            bench.disable_triggers(TriggerApi(sticky=True), "wf_1")

    def test_the_row_carries_what_may_still_be_on(self):
        row = report.Row(id="x", kind="workflow", title="X")
        conv = FakeConv()
        run.stop_triggers(TriggerApi(answer=500), conv, row)
        self.assertIn("trg_1", row.evidence["triggers_left_on"])


class ScriptedConv(FakeConv):
    """A conversation whose run states are scripted look by look."""

    def __init__(self, states):
        super().__init__()
        self.states, self.looks, self.quiet_s, self.run_id = list(states), 0, 0.0, "run_a"

    def refresh_run(self):
        self.looks += 1
        return self.states.pop(0) if self.states else "waiting"

    def approve_open(self):
        return 0

    def targets(self, kind):
        return ["wf_1"]

    def new_assistant_texts(self):
        return []


class PublishedApi:
    def call(self, method, path, body=None, headers=None):
        return 200, {"published_version": 1}


class BuildEnds(unittest.TestCase):
    def setUp(self):
        self.saved = bench.LOOK_S
        bench.LOOK_S = 0

    def tearDown(self):
        bench.LOOK_S = self.saved

    def test_a_published_build_waits_for_the_assistant_to_finish_its_turn(self):
        conv = ScriptedConv(["running"] * 25 + ["waiting", "waiting"])
        task = tasks.select("webhook_order_total")[0]
        self.assertEqual(bench.build(PublishedApi(), task, conv, 600, 600, 1), ("wf_1", 1))
        self.assertEqual(conv.looks, 27)  # not before the second look that found it waiting
        self.assertTrue(conv.ended)

    def test_a_published_build_still_working_at_the_cap_keeps_its_answer_and_says_so(self):
        conv = ScriptedConv(["running"] * 10_000)
        task = tasks.select("webhook_order_total")[0]
        self.assertEqual(bench.build(PublishedApi(), task, conv, 0.05, 600, 1), ("wf_1", 1))
        self.assertIn("cap", conv.stopped_after_publish)


class PagedApi(bench.Api):
    """The real ``Api.pages`` over an in-memory install: listings filtered by their query and
    served in pages with cursors, as the platform does.

    The assistant run ``asst`` made agent ``agt``. ``agt`` has an unfinished test run ``r_test``
    (child ``r_child`` waiting, its grandchild ``r_grand`` waiting, and a FINISHED child
    ``r_done`` with an open card) and a finished run ``r_old`` with an open card. Plus ``noise``
    open cards in unrelated runs."""

    def __init__(self, noise=0):
        self.url = "http://bench.test"
        self.approved = []
        self.runs = [
            {"id": "asst", "status": "waiting"},
            {"id": "r_test", "status": "waiting", "agent_id": "agt"},
            {"id": "r_old", "status": "succeeded", "agent_id": "agt"},
            {"id": "r_child", "status": "waiting", "parent_run_id": "r_test"},
            {"id": "r_done", "status": "succeeded", "parent_run_id": "r_test"},
            {"id": "r_grand", "status": "waiting", "parent_run_id": "r_child"},
        ]
        self.actions = [{"id": f"pa_{r}", "kind": "tool_approval", "status": "open", "run_id": r}
                        for r in ("r_test", "r_child", "r_grand", "r_done", "r_old")]
        self.actions.append({"id": "pa_asst", "kind": "assistant_change", "status": "open", "run_id": "asst"})
        self.actions += [{"id": f"pa_noise{i}", "kind": "tool_approval", "status": "open", "run_id": f"r_x{i}"}
                         for i in range(noise)]

    def ok(self, method, path, body=None, expect=(200, 201, 202), headers=None):
        route, _, query = path.partition("?")
        q = dict(urllib.parse.parse_qsl(query))
        if route == "/v1/assistant/changes":
            items = [{"target_kind": "agent", "target_id": "agt"}]
        elif route == "/v1/runs":
            items = [r for r in self.runs if all(r.get(k) == v for k, v in q.items() if k not in ("limit", "cursor"))]
        elif route == "/v1/pending-actions":
            items = [a for a in self.actions if all(a.get(k) == v for k, v in q.items() if k not in ("limit", "cursor"))]
        else:
            items = []
        start, limit = int(q.get("cursor") or 0), int(q.get("limit") or 200)
        page = items[start:start + limit]
        return {"items": page, "next_cursor": str(start + limit) if start + limit < len(items) else None}

    def call(self, method, path, body=None, headers=None):
        if path.endswith("/approve"):
            aid = path.split("/")[3]
            self.approved.append(aid)
            for a in self.actions:
                if a["id"] == aid:
                    a["status"] = "approved"
        return 200, {}


def bare_conversation(api, run_id="asst"):
    conv = bench.Conversation.__new__(bench.Conversation)
    conv.api, conv.id, conv.run_id, conv.label = api, "asc_1", run_id, "t"
    conv.approved, conv.approvals, conv.log = [], 0, []
    return conv


class ChildCards(unittest.TestCase):
    def test_the_build_s_unfinished_runs_down_to_grandchildren_get_their_cards_answered(self):
        api = PagedApi()
        conv = bare_conversation(api)
        self.assertEqual(conv.card_runs(), {"asst", "r_test", "r_child", "r_grand"})
        self.assertEqual(conv.approve_open(), 4)
        self.assertEqual(sorted(api.approved), ["pa_asst", "pa_r_child", "pa_r_grand", "pa_r_test"])
        self.assertTrue(any("in run r_grand" in line for line in conv.log))

    def test_a_finished_child_s_open_card_and_a_finished_run_s_are_left_alone(self):
        api = PagedApi()
        bare_conversation(api).approve_open()
        self.assertNotIn("pa_r_done", api.approved)
        self.assertNotIn("pa_r_old", api.approved)

    def test_hundreds_of_unrelated_cards_do_not_hide_the_build_s(self):
        api = PagedApi(noise=600)  # more than the ten pages of 50 one listing may read, install-wide
        api.actions = api.actions[6:] + api.actions[:6]  # ours listed last
        self.assertEqual(bare_conversation(api).approve_open(), 4)
        self.assertFalse(any(a.startswith("pa_noise") for a in api.approved))

    def test_a_listing_too_long_to_read_whole_raises_rather_than_stopping_short(self):
        api = PagedApi()
        api.actions += [{"id": f"pa_many{i}", "kind": "tool_approval", "status": "open", "run_id": "r_test"}
                        for i in range(600)]
        with self.assertRaises(bench.Fail):
            bare_conversation(api).approve_open()

    def test_a_card_is_answered_once(self):
        api = PagedApi()
        conv = bare_conversation(api)
        conv.approve_open()
        self.assertEqual(conv.approve_open(), 0)

    def test_the_kept_events_reach_finished_grandchildren(self):
        api = PagedApi()
        api.runs[-1]["status"] = "failed"  # r_grand finished: still evidence
        self.assertEqual(bench.descendants(api, {"r_test"}, unfinished_only=False), {"r_child", "r_done", "r_grand"})
        self.assertEqual(bench.descendants(api, {"r_test"}, unfinished_only=True), {"r_child"})


class UsageApi:
    def __init__(self, status=200, rows=None):
        self.status, self.rows = status, rows if rows is not None else []

    def call(self, method, path, body=None, headers=None):
        return self.status, {"items": self.rows}


class InstallAccounting(unittest.TestCase):
    """The cap and the cost column read the install's own accounting, which no other user of the
    key moves; what cannot be read or priced leaves the cap unable to hold (fail closed)."""

    ROWS = [{"calls": 3, "input_tokens": 100, "output_tokens": 10, "unknown_usage_calls": 0, "estimated_spend": "0.75"},
            {"calls": 1, "input_tokens": 50, "output_tokens": 5, "unknown_usage_calls": 0, "estimated_spend": 0.25}]

    def test_install_spend_sums_the_window(self):
        self.assertEqual(bench.install_spend(UsageApi(rows=self.ROWS), "2026-12-03T00:00:00Z"), 1.0)

    def test_install_spend_is_unknown_when_unreadable(self):
        self.assertIsNone(bench.install_spend(UsageApi(status=500), "t"))
        self.assertIn("could not be read", bench.budget_refusal(bench.install_spend(UsageApi(status=500), "t"), 0.0, 3.0))

    def test_an_unpriced_call_is_charged_high_not_left_out_and_does_not_stop_the_cap(self):
        """The 4 Dec release-candidate run: a window with 2 calls the install could not price
        (no usage reported) read as "unknown" and stopped every build at once."""
        rows = [{"calls": 15, "input_tokens": 428214, "output_tokens": 6088, "unknown_usage_calls": 2,
                 "estimated_spend": "0.917308"}]
        got = bench.install_spend(UsageApi(rows=rows), "t")
        self.assertAlmostEqual(got, 0.917308 + 2 * 0.25, places=6)
        self.assertIsNone(bench.budget_refusal(0.0, got, 3.0))

    def test_an_unpriced_call_costs_a_fixed_amount_whatever_the_window_holds(self):
        dear = [{"calls": 3, "unknown_usage_calls": 1, "estimated_spend": "1.20"}]   # 0.60 a priced call
        self.assertAlmostEqual(bench.install_spend(UsageApi(rows=dear), "t"), 1.20 + 0.25, places=6)

    def test_adding_cheaper_priced_calls_never_lowers_a_reading(self):
        """A window only grows; so must its reading, or end minus start understates the build."""
        window = [{"calls": 2, "unknown_usage_calls": 1, "estimated_spend": "0.90"}]
        readings = [bench.install_spend(UsageApi(rows=window), "t")]
        for i in range(20):
            window = window + [{"calls": 1, "unknown_usage_calls": 0, "estimated_spend": "0.001"}]
            if i % 5 == 0:
                window = window + [{"calls": 1, "unknown_usage_calls": 1, "estimated_spend": "0"}]
            readings.append(bench.install_spend(UsageApi(rows=window), "t"))
        self.assertEqual(readings, sorted(readings))
        self.assertGreater(readings[-1] - readings[0], 0)

    def test_a_window_of_only_unpriced_calls_still_counts(self):
        rows = [{"calls": 2, "unknown_usage_calls": 2, "estimated_spend": "0"}]
        self.assertAlmostEqual(bench.install_spend(UsageApi(rows=rows), "t"), 0.50, places=6)
        row = report.Row(id="x", kind="agent", title="X")
        run.cost_row(row, bench.platform_usage(UsageApi(rows=rows), "a", "b"), None, None)
        self.assertEqual(row.cost_usd, 0.5)
        self.assertIn("2 call(s) with no usage", row.evidence["unpriced_calls"])

    def test_a_row_whose_spend_is_not_a_number_is_charged_not_free(self):
        good = {"calls": 1, "input_tokens": 5, "output_tokens": 1, "unknown_usage_calls": 0, "estimated_spend": "0.10"}
        for spend in ("n/a", "nan", "inf", [1]):
            with self.subTest(spend=spend):
                bad = {"calls": 3, "input_tokens": 7, "output_tokens": 2, "unknown_usage_calls": 1,
                       "estimated_spend": spend}
                usage = bench.platform_usage(UsageApi(rows=[good, bad]), "a", "b")
                self.assertEqual(usage, {"calls": 4, "input_tokens": 12, "output_tokens": 3,
                                         "estimated_spend": 0.10, "unknown_usage_calls": 3})
                self.assertAlmostEqual(bench.priced_spend(usage), 0.10 + 3 * 0.25, places=6)

    def test_a_malformed_integer_follows_the_same_policy(self):
        for field in ("calls", "input_tokens", "output_tokens", "unknown_usage_calls"):
            with self.subTest(field=field):
                row = {"calls": 2, "input_tokens": 7, "output_tokens": 2, "unknown_usage_calls": 0,
                       "estimated_spend": "0.10", field: "n/a"}
                usage = bench.platform_usage(UsageApi(rows=[row]), "a", "b")
                calls = 1 if field == "calls" else 2
                self.assertEqual((usage["calls"], usage["unknown_usage_calls"]), (calls, calls))
                self.assertAlmostEqual(bench.priced_spend(usage), 0.10 + calls * 0.25, places=6)

    def test_the_cost_column_is_the_install_s_and_the_key_delta_is_only_evidence(self):
        row = report.Row(id="x", kind="agent", title="X")
        run.cost_row(row, {"calls": 4, "input_tokens": 150, "output_tokens": 15, "estimated_spend": 1.0,
                           "unknown_usage_calls": 0}, 10.0, 13.5)
        self.assertEqual(row.cost_usd, 1.0)
        self.assertEqual((row.input_tokens, row.output_tokens), (150, 15))
        self.assertEqual(row.evidence["key_delta_usd_includes_other_users"], 3.5)

    def test_the_build_cap_reads_the_install_not_the_key(self):
        seen = {}
        saved = (bench.build, bench.Conversation, bench.provider_usage_usd, bench.platform_usage,
                 bench.install_spend, run.USAGE_SETTLE_S)

        def capture(api, task, conv, cap_s, stall_s, settle_s, spent=None, budget_usd=None):
            seen["spent"] = spent()
            raise bench.Fail("build: stop here")
        try:
            bench.build, bench.Conversation = capture, lambda *a, **k: FakeConv()
            bench.provider_usage_usd = lambda *a: 99.0  # the key: must not be what the cap reads
            bench.platform_usage = lambda *a: {}
            bench.install_spend = lambda api, since: 0.42
            run.USAGE_SETTLE_S = 0
            with tempfile.TemporaryDirectory() as out:
                run.run_task(tasks.Ctx(api=TriggerApi(), tenant="t", model={}), tasks.select("code_step_ages")[0],
                             "openrouter", "k", Path(out), [], 60, 60, 3.0)
        finally:
            (bench.build, bench.Conversation, bench.provider_usage_usd, bench.platform_usage,
             bench.install_spend, run.USAGE_SETTLE_S) = saved
        self.assertEqual(seen["spent"], 0.42)


class Teardown(unittest.TestCase):
    """An install that died before it wrote teardown.sh is still removed by its labels, the
    workflow box image included, and what docker still lists afterwards is reported."""

    def install(self, listing):
        inst = run.Install("oaf-smoke-bench-7")
        inst.owned = True
        inst.keep = Path(tempfile.mkdtemp()) / "never-written"
        inst.priv = Path(tempfile.mkdtemp())
        inst.calls = []

        def docker(args, timeout=120):
            inst.calls.append(args)
            if args[0] in ("ps", "network", "volume", "image") and args[1] in ("-aq", "ls"):
                return 0, listing(args)
            return 0, []
        inst.docker = docker
        return inst

    def test_the_early_failure_path_sweeps_every_label_and_the_image(self):
        removed: set = set()

        def listing(args):
            flt = args[-1]
            found = {("ps", "compose.project"): ["c1"], ("network", "compose.project"): ["n1"],
                     ("volume", "compose.project"): ["v1"], ("image", "firstrun-project"): ["img1"],
                     ("ps", "openagenticframework.install"): ["box1"]}
            ids = next((v for (kind, label), v in found.items() if kind == args[0] and label in flt), [])
            return [i for i in ids if i not in removed]
        inst = self.install(listing)
        orig = inst.docker

        def docker(args, timeout=120):
            out = orig(args, timeout)
            if args[0] in ("rm", "volume", "network", "image") and args[1] in ("-fv", "rm"):
                removed.update(a for a in args[2:] if not a.startswith("-"))
            return out
        inst.docker = docker
        left = inst.down()
        rms = [c for c in inst.calls if c[:2] in (["rm", "-fv"], ["volume", "rm"], ["network", "rm"], ["image", "rm"])]
        self.assertIn(["image", "rm", "-f", "img1"], rms)
        self.assertTrue(any(c[:2] == ["volume", "rm"] for c in rms))
        self.assertTrue(any(c[:2] == ["rm", "-fv"] and "box1" in c for c in rms))
        self.assertEqual(left, [])
        self.assertFalse(inst.priv.exists())

    def test_whatever_docker_still_lists_is_reported(self):
        inst = self.install(lambda args: ["stuck"] if "volume" in args else [])
        left = inst.down()
        self.assertTrue(any("volume ls" in why for why in left), left)


class Guards(unittest.TestCase):
    def test_only_a_new_bench_project_is_accepted(self):
        run.check_project("oaf-smoke-bench-12", [])
        for name, existing in (("oaf-smoke-tester", []), ("oaf-smoke-bench-12", ["c1"]), ("oaf-smoke-bench-1", None)):
            with self.assertRaises(bench.Fail):
                run.check_project(name, existing)

    def test_an_error_detail_is_scrubbed_before_it_is_cut(self):
        key = "sk-or-" + "x" * 64
        bench.SECRETS[:] = [key]
        try:
            out = {"error": {"code": "validation", "details": {"input": "a" * 220 + key}}}
            self.assertNotIn("xxxxxxxx", bench._code(out))
        finally:
            bench.SECRETS[:] = []

    def test_an_interrupt_is_not_swallowed_by_a_broad_except(self):
        self.assertFalse(issubclass(run.Interrupted, Exception))
        try:
            try:
                raise run.Interrupted("SIGTERM")
            except Exception:  # noqa: BLE001 -- the shape of save_events' and stop_triggers' guards
                self.fail("a broad except caught the interrupt")
        except run.Interrupted:
            pass

    def test_the_tester_is_never_benched(self):
        self.assertTrue(run.REFUSED_KEEP.search("/home/u/.oaf-firstrun/oaf-smoke-tester"))

    def test_twelve_tasks_with_unique_ids_and_both_owner_cases_first(self):
        ids = [t.id for t in tasks.TASKS]
        self.assertEqual(len(ids), 12)
        self.assertEqual(len(set(ids)), 12)
        self.assertEqual(ids[:2], ["csv_from_web_table", "rss_hourly_one_json"])
        self.assertTrue(all(t.kind in ("agent", "workflow") for t in tasks.TASKS))

    def test_select_refuses_an_unknown_task(self):
        self.assertEqual([t.id for t in tasks.select("daily_digest, code_step_ages")], ["daily_digest", "code_step_ages"])
        with self.assertRaises(ValueError):
            tasks.select("daily_digest,nope")


if __name__ == "__main__":
    unittest.main()
