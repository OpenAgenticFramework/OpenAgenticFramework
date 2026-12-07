# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The benchmark's tasks: what a customer types, and how the bench judges what got built.

Each task is a request in the customer's words (``prompt``), the hosts an operator would have
admitted for it (``hosts``), canned answers for questions the assistant may ask (``answers``), an
optional ``setup`` (something the workspace already has, such as an existing agent), and
``verify``, which exercises the published agent or workflow through the API and returns the
check's verdict. ``verify`` raises ``bench.Fail`` when it cannot exercise what was built.

The first two are the owner's own cases (2 Dec 2026): a website table to a downloadable CSV, and
three RSS feeds collected hourly, classified and exported as ONE JSON file.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Callable

import bench_api as bench
import bench_checks as checks
from bench_api import Fail

USER_AGENT = "oaf-assistant-bench/1.0 (benchmark of a test install)"
RUN_BOUND_S = 420
WORKFLOW_BOUND_S = 600


@dataclass
class Ctx:
    """What a task's setup and verify see: the session, the workspace, the live model."""

    api: bench.Api
    tenant: str
    model: dict
    extra: dict = field(default_factory=dict)


@dataclass
class Task:
    id: str
    kind: str  # "agent" or "workflow": what the conversation must publish
    title: str
    prompt: str
    verify: Callable[[Ctx, str, int], checks.Verdict]
    hosts: list[str] = field(default_factory=list)
    answers: list[dict] = field(default_factory=list)
    setup: Callable[[Ctx], None] | None = None
    #: What the person enters in the forms (and that they approve) of the build's own test runs.
    human: dict | None = None

    @property
    def mode(self) -> str:
        return "build_agent" if self.kind == "agent" else "build_workflow"


def fetch(url: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def files_of_runs(ctx: Ctx, runs: list[dict]) -> list[tuple[str, bytes]]:
    """Every file the runs own, and their child runs' (an agent node's run saves its own)."""
    out = []
    for r in runs:
        rid = str(r.get("id") or "")
        if not rid:
            continue
        out += bench.run_files(ctx.api, rid)
        for child in bench.child_runs(ctx.api, rid):
            out += bench.run_files(ctx.api, child)
    return out


def all_succeeded(runs: list[dict], api: bench.Api | None = None) -> None:
    bad = [f"{r.get('id')} {r.get('status')} ({r.get('status_reason')})"
           + (f": {bench.failure_detail(api, str(r.get('id')))}" if api and r.get("id") else "")
           for r in runs if r.get("status") != "succeeded"]
    if bad:
        raise Fail(f"exercise: run(s) did not succeed: {'; '.join(bad)[:400]}")


# ---------------------------------------------------------------------------- 1. table to CSV (owner)


CSV_PAGE = "https://en.wikipedia.org/wiki/Ivy_League"


def verify_csv(ctx: Ctx, agent_id: str, version: int) -> checks.Verdict:
    try:
        table = checks.page_table(fetch(CSV_PAGE).decode("utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        raise Fail(f"exercise: the bench could not read the page's own table: {exc}") from None
    run = bench.run_agent(ctx.api, agent_id, version, CSV_PAGE, RUN_BOUND_S)
    files = files_of_runs(ctx, [run])
    csvs = [(n, b) for n, b in files if n.lower().endswith(".csv")]
    if not csvs:
        return False, (f"the agent's run {run['id']} saved no .csv file (files: {[n for n, _ in files] or 'none'}; "
                       f"answer {checks.answer_text(run.get('output'))[:120]!r})")
    verdicts = [checks.check_csv_matches_table(b, n, table) for n, b in csvs]
    return next((v for v in verdicts if v[0]), verdicts[0])


# ---------------------------------------------------------------------------- 2. three feeds, hourly, one JSON (owner)


FEEDS = {
    "Hacker News": ("https://news.ycombinator.com/rss", {"news.ycombinator.com", "ycombinator.com"}),
    "BBC Technology": ("https://feeds.bbci.co.uk/news/technology/rss.xml", {"bbc.co.uk", "bbc.com", "feeds.bbci.co.uk"}),
    "Ars Technica": ("https://feeds.arstechnica.com/arstechnica/index", {"arstechnica.com", "feeds.arstechnica.com"}),
}


#: The six categories the request names; an item classified into anything else fails the check.
FEED_TOPICS = {"AI", "programming", "security", "business", "science", "other"}


def verify_feeds(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    graph = bench.workflow_graph(ctx.api, wf_id, version)
    schedules = checks.nodes_of(graph, "trigger.schedule")
    watchers = checks.nodes_of(graph, "trigger.watcher")
    if schedules:
        hourly = checks.check_hourly(schedules[0].get("settings") or {})
    elif watchers:
        each = [checks.check_hourly(w.get("settings") or {}) for w in watchers]
        hourly = (all(ok for ok, _ in each), "; ".join(why for _, why in each))
    else:
        hourly = (False, f"no schedule or watcher trigger (kinds {sorted(set(checks.kinds(graph)))})")
    if not hourly[0]:
        return False, f"not collected every hour: {hourly[1]}"
    runs = bench.fire(ctx.api, wf_id, version, {}, WORKFLOW_BOUND_S)
    all_succeeded(runs, ctx.api)
    ok, why = checks.check_feed_export(files_of_runs(ctx, runs), {k: v[1] for k, v in FEEDS.items()},
                                       topics=FEED_TOPICS)
    return ok, f"{hourly[1]}; {why}"


# ---------------------------------------------------------------------------- 3. summarise a page into a document


def verify_summary(ctx: Ctx, agent_id: str, version: int) -> checks.Verdict:
    run = bench.run_agent(ctx.api, agent_id, version, "https://en.wikipedia.org/wiki/Ada_Lovelace", RUN_BOUND_S)
    files = files_of_runs(ctx, [run])
    docs = [(n, b) for n, b in files if n.lower().endswith((".md", ".markdown", ".txt"))]
    if not docs:
        return False, f"the agent's run {run['id']} saved no markdown document (files: {[n for n, _ in files] or 'none'})"
    return checks.check_summary_doc(docs[0][0], docs[0][1], 3, 10, ("Lovelace", "Babbage"))


# ---------------------------------------------------------------------------- 4. watch a feed, notify on a keyword


HN_FEED = "https://news.ycombinator.com/rss"


def _watch_item(title: str) -> dict:
    guid = uuid.uuid4().hex
    return {"item": {"guid": guid, "title": title, "link": f"https://example.com/story/{guid}",
                     "summary": title, "published": datetime.now(timezone.utc).isoformat()},
            "watcher": {"source": "rss", "item_key": guid}}


def verify_keyword_alert(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    graph = bench.workflow_graph(ctx.api, wf_id, version)
    watchers = [w for w in checks.nodes_of(graph, "trigger.watcher")
                if "news.ycombinator.com" in str((w.get("settings") or {}).get("url"))]
    if not watchers:
        return False, f"no watcher on {HN_FEED} in the published graph (kinds {sorted(set(checks.kinds(graph)))})"
    slugs = dict(zip((n.get("id") for n in graph.get("nodes") or []), checks.kinds(graph)))
    runs = []
    for title in ("OpenAI ships a new AI model for code review", "Show HN: a tiny text editor written in C"):
        (run,) = bench.fire(ctx.api, wf_id, version, _watch_item(title), WORKFLOW_BOUND_S, manual=True)
        runs.append(run)
    all_succeeded(runs, ctx.api)
    return checks.check_branch(bench.run_steps(ctx.api, runs[0]["id"]), bench.run_steps(ctx.api, runs[1]["id"]),
                               slugs, {"output.webhook", "output.message", "tool.call"})


# ---------------------------------------------------------------------------- 5. webhook -> transform -> respond


ORDER = {"order_id": "B-2207", "items": [{"name": "notebook", "qty": 3, "price": 4.25},
                                         {"name": "pen", "qty": 10, "price": 0.8},
                                         {"name": "stapler", "qty": 1, "price": 12.99}]}


def verify_order(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    status, body = bench.call_webhook(ctx.api, bench.webhook_of(ctx.api, wf_id, version), ORDER)
    return checks.check_order_answer(status, body, ORDER)


# ---------------------------------------------------------------------------- 6. form -> approval -> file


EXPENSE = {"name": "Dana Reyes", "amount": 42.5, "reason": "Train ticket to the Lyon customer visit"}


def verify_expense(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    """Approved: a JSON file with the name, amount and reason. Rejected: the run ends and saves
    nothing."""
    graph = bench.workflow_graph(ctx.api, wf_id, version)
    ok, why = checks.check_graph(graph, ["human.approval"], any_of=[["output.write_file", "output.artifact"]])
    if not ok:
        return ok, why
    answered: list[str] = []
    runs = bench.fire(ctx.api, wf_id, version, dict(EXPENSE), WORKFLOW_BOUND_S,
                      on_waiting=bench.answer_humans(ctx.api, EXPENSE, answered), manual=True)
    all_succeeded(runs, ctx.api)
    files = files_of_runs(ctx, runs)
    if not files:
        return False, f"the approved expense saved no file ({len(answered)} form/approval(s) answered)"
    verdicts = [checks.check_json_record(n, b, EXPENSE) for n, b in files]
    approved = next((v for v in verdicts if v[0]), verdicts[0])
    if not approved[0]:
        return approved
    rejected_answers: list[str] = []
    other = dict(EXPENSE, amount=980.0, reason="Business class upgrade")
    rejected = bench.fire(ctx.api, wf_id, version, other, WORKFLOW_BOUND_S,
                          on_waiting=bench.answer_humans(ctx.api, other, rejected_answers, approve=False),
                          manual=True)
    ended = [r for r in rejected if r.get("status") not in ("succeeded", "failed")]
    if ended:
        return False, f"approved OK; the rejected expense's run did not end ({ended[0].get('status')})"
    saved = files_of_runs(ctx, rejected)
    if saved:
        return False, f"approved OK; the REJECTED expense still saved {[n for n, _ in saved]}"
    return True, f"{approved[1]}; rejected: no file"


# ---------------------------------------------------------------------------- 7. a daily digest


def verify_digest(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    graph = bench.workflow_graph(ctx.api, wf_id, version)
    schedules = checks.nodes_of(graph, "trigger.schedule")
    if not schedules:
        return False, f"no schedule trigger (kinds {sorted(set(checks.kinds(graph)))})"
    daily = checks.check_daily_at(schedules[0].get("settings") or {}, 8)
    if not daily[0]:
        return daily
    runs = bench.fire(ctx.api, wf_id, version, {}, WORKFLOW_BOUND_S)
    all_succeeded(runs, ctx.api)
    files = [(n, b) for n, b in files_of_runs(ctx, runs) if n.lower().endswith((".md", ".markdown", ".txt"))]
    if not files:
        return False, f"{daily[1]}; the run saved no markdown file"
    ok, why = checks.check_links_doc(files[0][0], files[0][1], 5, ("news.ycombinator.com",))
    return ok, f"{daily[1]}; {why}"


# ---------------------------------------------------------------------------- 8. classify inbound email


def verify_email(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    graph = bench.workflow_graph(ctx.api, wf_id, version)
    if not checks.nodes_of(graph, "trigger.email"):
        return False, f"no email trigger (kinds {sorted(set(checks.kinds(graph)))})"
    triggers = [t for t in bench.workflow_triggers(ctx.api, wf_id, version) if t.get("kind") == "email"]
    if not triggers:
        return False, "the published workflow has no enabled email trigger"
    if not (triggers[0].get("address") or (triggers[0].get("spec_view") or {}).get("address")):
        return False, ("the email trigger has no address: this install receives no email (the inbound mail "
                       "listener and the operator's mail domain are off on a fresh install)")
    runs = bench.fire(ctx.api, wf_id, version, {}, WORKFLOW_BOUND_S)
    all_succeeded(runs, ctx.api)
    files = files_of_runs(ctx, runs)
    if not files:
        return False, "the test email's run saved no file"
    return checks.check_category_record(files[0][0], files[0][1], {"support", "sales", "spam"})


# ---------------------------------------------------------------------------- 9. fields from an uploaded PDF


INVOICE = {"invoice_number": "INV-2041", "date": "2026-11-30", "total": 1234.5}
INVOICE_LINES = ["ACME Supplies Ltd.", "Invoice number: INV-2041", "Invoice date: 2026-11-30",
                 "Bill to: Northwind Traders", "3 x Widget @ 400.00 = 1,200.00", "Shipping: 34.50",
                 "Total due: 1,234.50 EUR"]


def verify_invoice(ctx: Ctx, agent_id: str, version: int) -> checks.Verdict:
    raw = checks.make_pdf(INVOICE_LINES)
    made = ctx.api.ok("POST", "/v1/files", {"owner": {"kind": "agent", "id": agent_id}, "name": "invoice-2041.pdf",
                                            "content_type": "application/pdf", "size": len(raw)})
    upload = (made.get("upload") or {}).get("url") or ""
    if upload.startswith("/"):
        upload = ctx.api.url + upload
    req = urllib.request.Request(upload, data=raw, method="PUT", headers={"Content-Type": "application/pdf"})
    try:
        with urllib.request.urlopen(req, timeout=60):
            pass
    except OSError as exc:
        raise Fail(f"exercise: uploading the invoice: {type(exc).__name__}") from None
    file_id = (made.get("file") or {}).get("id")
    run = bench.run_agent(ctx.api, agent_id, version,
                          f"Here is the invoice: the uploaded file invoice-2041.pdf (file id {file_id}).", RUN_BOUND_S)
    return checks.check_invoice_answer(run.get("output"), INVOICE)


# ---------------------------------------------------------------------------- 10. a code step's transform


PEOPLE = [{"name": "Ana", "birth_date": "1990-04-12"}, {"name": "Bruno", "birth_date": "1975-12-31"},
          {"name": "Chen", "birth_date": "2001-07-04"}, {"name": "Divya", "birth_date": "1983-02-28"}]


def verify_ages(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    graph = bench.workflow_graph(ctx.api, wf_id, version)
    ok, why = checks.check_graph(graph, ["data.code"])
    if not ok:
        return ok, why
    status, body = bench.call_webhook(ctx.api, bench.webhook_of(ctx.api, wf_id, version), {"people": PEOPLE})
    return checks.check_ages_answer(status, body, PEOPLE, date.today())


# ---------------------------------------------------------------------------- 11. a workflow using an existing agent


def setup_sentiment(ctx: Ctx) -> None:
    """The workspace already has a published "Sentiment rater" agent, made through the API."""
    agent = ctx.api.ok("POST", "/v1/agents", {"name": "Sentiment rater"})
    change: dict = {"prompt": "Classify the sentiment of the text you receive. Answer with exactly one lower-case "
                              "word: positive, negative or neutral.", "model": ctx.model}
    if not agent.get("engine"):
        change["engine"] = {"engine_id": "minimal", "version": "0.3.0"}
    drafted = ctx.api.ok("PATCH", f"/v1/agents/{agent['id']}", change, headers={"If-Match": f'"{agent["revision"]}"'})
    ctx.api.ok("POST", f"/v1/agents/{agent['id']}/publish", None, headers={"If-Match": f'"{drafted["revision"]}"'})
    ctx.extra["sentiment_agent"] = agent["id"]


def verify_sentiment(ctx: Ctx, wf_id: str, version: int) -> checks.Verdict:
    graph = bench.workflow_graph(ctx.api, wf_id, version)
    used = [n for n in checks.nodes_of(graph, "agent.published")
            if (n.get("settings") or {}).get("agent_id") == ctx.extra.get("sentiment_agent")]
    if not used:
        return False, (f"the published graph does not use the existing agent {ctx.extra.get('sentiment_agent')} "
                       f"(kinds {sorted(set(checks.kinds(graph)))})")
    status, body = bench.call_webhook(ctx.api, bench.webhook_of(ctx.api, wf_id, version),
                                      {"text": "I absolutely love this product, it works wonderfully!"})
    return checks.check_sentiment_answer(status, body, "positive")


# ---------------------------------------------------------------------------- 12. a multi-step agent with a connection


def _berlin_now() -> float | None:
    try:
        doc = json.loads(fetch("https://api.open-meteo.com/v1/forecast?latitude=52.52&longitude=13.41"
                               "&current=temperature_2m"))
        return float(doc["current"]["temperature_2m"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def verify_weather(ctx: Ctx, agent_id: str, version: int) -> checks.Verdict:
    run = bench.run_agent(ctx.api, agent_id, version, "Berlin", RUN_BOUND_S)
    steps = checks.check_multi_step(bench.run_events(ctx.api, str(run["id"])), 2)
    if not steps[0]:
        return steps
    ok, why = checks.check_temperature_answer(run.get("output"), _berlin_now(), 3.0)
    return ok, f"{why}; {steps[1]}"


# ---------------------------------------------------------------------------- the list


TASKS: list[Task] = [
    Task("csv_from_web_table", "agent", "Website table to a downloadable CSV (owner's case 1)",
         "Build me an agent that turns the main table of a web page into a CSV file I can download. I give it the "
         "page address; it reads the page and saves the table as a .csv file, with one header row and then one row "
         f"per row of the table. I'll use it on Wikipedia pages such as {CSV_PAGE}.",
         verify_csv, hosts=["en.wikipedia.org"]),
    Task("rss_hourly_one_json", "workflow", "Three RSS feeds hourly, classified, one JSON export (owner's case 2)",
         "Every hour, collect the latest items from these three RSS feeds: "
         + ", ".join(v[0] for v in FEEDS.values())
         + ". Classify each item into one topic (AI, programming, security, business, science or other) and export "
           "everything as ONE JSON file: a list of items, each with title, link, source (which feed it came from) "
           "and topic.",
         verify_feeds, hosts=["news.ycombinator.com", "feeds.bbci.co.uk", "feeds.arstechnica.com"]),
    Task("summarise_page_to_doc", "agent", "Summarise a web page into a markdown document",
         "Build an agent that reads a web page I give it and writes a summary of it as a markdown document I can "
         "download: a title line, then 5 bullet points. I'll start with https://en.wikipedia.org/wiki/Ada_Lovelace.",
         verify_summary, hosts=["en.wikipedia.org"]),
    Task("feed_keyword_alert", "workflow", "Watch a feed and notify on a keyword",
         f"Watch the Hacker News RSS feed ({HN_FEED}). Whenever a new story's title mentions AI, post a message "
         "with the story's title and link to our team webhook at https://httpbin.org/post. Ignore stories that "
         "don't mention AI.",
         verify_keyword_alert, hosts=["news.ycombinator.com", "httpbin.org"]),
    Task("webhook_order_total", "workflow", "Webhook -> transform -> respond",
         "Make a webhook that receives an order as JSON, like {\"order_id\": \"A-17\", \"items\": [{\"name\": "
         "\"pen\", \"qty\": 2, \"price\": 1.5}]}, and answers right away with JSON {\"total\": <the sum of qty "
         "times price over the items>, \"count\": <the number of items>}.",
         verify_order),
    Task("expense_form_approval_file", "workflow", "Form -> approval -> file",
         "Employees submit an expense through a form with their name, the amount and the reason. A manager must "
         "approve it. When it is approved, save the expense as a JSON file with the name, amount and reason; when "
         "it is rejected, do nothing.",
         verify_expense, answers=[{"match": r"who .*(manager|approv)|which manager|approver",
                                   "text": "Send the approval to me; I am the manager."}],
         human=EXPENSE),
    Task("daily_digest", "workflow", "Schedule a daily digest",
         f"Every morning at 8:00 UTC, make a digest of the 5 newest Hacker News stories ({HN_FEED}) with each "
         "story's title and link, and save it as a markdown file.",
         verify_digest, hosts=["news.ycombinator.com"]),
    Task("classify_inbound_email", "workflow", "Classify incoming email",
         "When an email arrives at this workflow's own email address, classify it as support, sales or spam and "
         "save a JSON file with the sender, the subject and the category.",
         verify_email),
    Task("invoice_pdf_fields", "agent", "Extract fields from an uploaded PDF",
         "Build an agent that reads an invoice PDF I upload and extracts the invoice number, the invoice date and "
         "the total amount. It answers with JSON: {\"invoice_number\": ..., \"date\": \"YYYY-MM-DD\", "
         "\"total\": <a number>}.",
         verify_invoice),
    Task("code_step_ages", "workflow", "A code step's data transform",
         "Make a webhook that receives a list of people with their birth dates, like {\"people\": [{\"name\": "
         "\"Ana\", \"birth_date\": \"1990-04-12\"}]}, and answers with each person's age in whole years as of "
         "today, oldest first, as {\"people\": [{\"name\": ..., \"age\": ...}]}. Use a code step for the "
         "calculation.",
         verify_ages),
    Task("workflow_with_existing_agent", "workflow", "A workflow that uses an existing agent",
         "Using my existing agent \"Sentiment rater\", make a webhook that receives {\"text\": \"...\"} and answers "
         "with {\"sentiment\": <that agent's answer>}.",
         verify_sentiment, setup=setup_sentiment),
    Task("weather_agent_connection", "agent", "A multi-step agent with a connection",
         "Build an agent that tells me the current temperature in a city. Give it a connection to Open-Meteo (it "
         "needs no key): it first looks the city up with the geocoding API (geocoding-api.open-meteo.com) to get "
         "its coordinates, then reads the current temperature from the forecast API (api.open-meteo.com), and "
         "answers in one sentence with the temperature in °C.",
         verify_weather, hosts=["geocoding-api.open-meteo.com", "api.open-meteo.com"]),
]


def select(names: str) -> list[Task]:
    """The tasks named in a comma list (all when empty); an unknown name is refused, not skipped."""
    wanted = [n.strip() for n in names.split(",") if n.strip()]
    if not wanted:
        return list(TASKS)
    by_id = {t.id: t for t in TASKS}
    unknown = [n for n in wanted if n not in by_id]
    if unknown:
        raise ValueError(f"unknown task(s) {unknown}; known: {sorted(by_id)}")
    return [by_id[n] for n in wanted]
