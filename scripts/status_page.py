# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Collect the data behind the public status page (docs/status.md).

Usage, from the repository root, with GITHUB_TOKEN set:

    python3 -I scripts/status_page.py --out status.json [--order .github/status-order.json]

Blocked means an open issue labelled P0 or needs:human; priority means an open P1 issue in one of
the milestones the order file marks "now".

Reads every public, non-archived repository in the organisation: milestones, open issues, open and
recently merged pull requests, closed issue counts, and the latest release of this repository.
A private or archived repository is never read. A repository the API refuses is listed under
`unreadable` and left out of the counts, so a partial count never reads as the total.

The workflow .github/workflows/status.yml runs this every two hours and pushes the result to the
`status-data` branch. Nothing here writes to the repository.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ORG = "OpenAgenticFramework"
RELEASE_REPO = "OpenAgenticFramework"
SKIP_REPOS = {".github"}
BLOCKING_LABELS = {"P0", "needs:human"}
PRIORITY_LABEL = "P1"
LANDED_DAYS = 7
API = "https://api.github.com"


class ApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def collect_pages(fetch, path, stop=None):
    """Follow `Link: rel="next"` from `path`. `fetch(path)` returns (items, link_header).
    `stop(items)` true on a page means no further pages are read."""
    items = []
    while path:
        page, link = fetch(path)
        items.extend(page)
        if stop and stop(page):
            break
        match = re.search(r'<([^>]+)>;\s*rel="next"', link or "")
        path = match.group(1).removeprefix(API) if match else None
    return items


class GitHub:
    """`api(path)` for build_status: parsed JSON, every page of a list."""

    def __init__(self, token):
        self.token = token

    def _get(self, path):
        request = urllib.request.Request(API + path, headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "oaf-status-page",
        })
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response), response.headers.get("Link")
        except urllib.error.HTTPError as exc:
            raise ApiError(f"HTTP {exc.code} on {path}", status=exc.code) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ApiError(f"{exc} on {path}") from exc

    def __call__(self, path, stop=None):
        data, link = self._get(path)
        if not isinstance(data, list):
            return data
        first = [True]

        def fetch(p):
            if first[0]:
                first[0] = False
                return data, link
            return self._get(p)

        return collect_pages(fetch, path, stop)


def _item(repo, raw):
    return {"repo": repo, "number": raw["number"], "title": raw["title"], "url": raw["html_url"],
            "labels": [label["name"] for label in raw.get("labels", [])]}


def _stamp(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_repo(api, name, cutoff):
    base = f"/repos/{ORG}/{name}"
    issues = [i for i in api(f"{base}/issues?state=open&per_page=100") if "pull_request" not in i]
    open_prs = api(f"{base}/pulls?state=open&per_page=100")
    closed_prs = api(f"{base}/pulls?state=closed&sort=updated&direction=desc&per_page=100",
                     stop=lambda page: bool(page) and page[-1]["updated_at"] < cutoff)
    milestones = api(f"{base}/milestones?state=all&per_page=100")
    closed = api(f"/search/issues?q=repo:{ORG}/{name}+is:issue+is:closed&per_page=1")
    return issues, open_prs, closed_prs, milestones, closed["total_count"]


def build_status(api, order, now):
    cutoff = _stamp(now - timedelta(days=LANDED_DAYS))
    repos = [r for r in api(f"/orgs/{ORG}/repos?type=public&per_page=100")
             if r.get("visibility") == "public" and not r.get("archived")
             and r["name"] not in SKIP_REPOS]
    repos.sort(key=lambda r: r["name"].lower())

    now_titles = set(order.get("now", []))
    out_repos, unreadable, blocked, landed, waiting, priority = [], [], [], [], [], []
    milestones, no_milestone = {}, 0
    for repo in repos:
        name = repo["name"]
        try:
            issues, open_prs, closed_prs, repo_milestones, closed_count = _read_repo(api, name, cutoff)
        except ApiError as exc:
            unreadable.append({"repo": name, "error": str(exc)})
            continue
        out_repos.append({"name": name, "url": repo["html_url"], "open_issues": len(issues),
                          "closed_issues": closed_count, "open_prs": len(open_prs)})
        for m in repo_milestones:
            row = milestones.setdefault(m["title"], {"open": 0, "closed": 0, "live": False})
            row["open"] += m["open_issues"]
            row["closed"] += m["closed_issues"]
            row["live"] |= m.get("state", "open") == "open"
        for i in issues:
            if not i.get("milestone"):
                no_milestone += 1
            labels = {label["name"] for label in i.get("labels", [])}
            if BLOCKING_LABELS & labels:
                blocked.append(_item(name, i))
            elif PRIORITY_LABEL in labels and (i.get("milestone") or {}).get("title") in now_titles:
                priority.append({**_item(name, i), "milestone": i["milestone"]["title"]})
        for p in closed_prs:
            if p.get("merged_at") and p["merged_at"] >= cutoff:
                landed.append({**_item(name, p), "merged_at": p["merged_at"]})
        for p in open_prs:
            if not p.get("draft"):
                waiting.append({**_item(name, p), "created_at": p["created_at"]})

    stages = {t: "now" for t in order.get("now", [])}
    stages.update({t: "next" for t in order.get("next", []) if t not in stages})
    # A milestone closed in every repository is finished history, not "later" work.
    milestones = {t: {"open": c["open"], "closed": c["closed"]}
                  for t, c in milestones.items() if c["live"] or t in stages}
    for title in stages:
        milestones.setdefault(title, {"open": 0, "closed": 0})
    listed = list(stages)
    rank = {"now": 0, "next": 1, "later": 2}
    rows = [{"title": t, "stage": stages.get(t, "later"), **c} for t, c in milestones.items()]
    rows.sort(key=lambda m: (rank[m["stage"]],
                             listed.index(m["title"]) if m["title"] in stages else 0,
                             m["title"].lower()))

    try:
        rel = api(f"/repos/{ORG}/{RELEASE_REPO}/releases/latest")
        release = {"tag": rel["tag_name"], "url": rel["html_url"],
                   "published_at": rel["published_at"]}
    except ApiError as exc:
        release = None
        if exc.status != 404:  # 404 is "no release yet"; anything else is "could not look"
            unreadable.append({"repo": "latest release", "error": str(exc)})

    landed.sort(key=lambda p: p["merged_at"], reverse=True)
    waiting.sort(key=lambda p: p["created_at"])
    return {"generated_at": _stamp(now), "org": ORG, "repos": out_repos, "unreadable": unreadable,
            "milestones": rows, "no_milestone_open": no_milestone, "blocked": blocked,
            "priority": priority, "landed": landed, "waiting": waiting, "release": release}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--order", default=".github/status-order.json")
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN is not set", file=sys.stderr)
        return 2
    order = json.loads(Path(args.order).read_text())
    status = build_status(GitHub(token), order, datetime.now(timezone.utc))
    Path(args.out).write_text(json.dumps(status, indent=1) + "\n")
    print(f"{len(status['repos'])} repos read, {len(status['unreadable'])} unreadable, "
          f"{len(status['blocked'])} blocked, {len(status['waiting'])} waiting")
    return 0


if __name__ == "__main__":
    sys.exit(main())
