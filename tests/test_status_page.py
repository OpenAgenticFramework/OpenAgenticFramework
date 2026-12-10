# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The public status page's data (scripts/status_page.py).

    python3 -I -m unittest tests.test_status_page -v

Nothing here talks to GitHub: every test hands build_status a fake API backed by a dict of paths.
"""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import status_page as sp  # noqa: E402

ORG = "OpenAgenticFramework"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
ORDER = {"now": ["Agent and workflow control"], "next": ["Run on Kubernetes"]}


def repo(name, visibility="public", archived=False):
    return {"name": name, "visibility": visibility, "archived": archived,
            "html_url": f"https://github.com/{ORG}/{name}"}


def issue(number, title="t", labels=(), milestone=None, pr=False):
    item = {"number": number, "title": title, "html_url": f"https://x/{number}",
            "labels": [{"name": n} for n in labels],
            "milestone": {"title": milestone} if milestone else None}
    if pr:
        item["pull_request"] = {}
    return item


def pull(number, created="2026-12-01T00:00:00Z", updated="2026-12-09T00:00:00Z", merged=None,
         draft=False, title="p"):
    return {"number": number, "title": title, "html_url": f"https://x/pr/{number}", "labels": [],
            "created_at": created, "updated_at": updated, "merged_at": merged, "draft": draft}


class FakeApi:
    """Paths not listed answer with an empty list, as GitHub does for an empty repo; paths in
    `fail` raise ApiError."""

    def __init__(self, routes, fail=()):
        self.routes = routes
        self.fail = set(fail)
        self.calls = []

    def __call__(self, path, stop=None):
        self.calls.append(path)
        for prefix in self.fail:
            if path.startswith(prefix):
                raise sp.ApiError(f"403 on {path}", status=403)
        key = path.split("?")[0]
        if path in self.routes:
            return self.routes[path]
        if key in self.routes:
            return self.routes[key]
        if key.startswith("/search/"):
            return {"total_count": 0}
        if key.endswith("/releases/latest"):
            raise sp.ApiError("404", status=404)
        return []


def repos_route(*repos):
    return {f"/orgs/{ORG}/repos": list(repos)}


class BuildStatusTests(unittest.TestCase):
    def build(self, routes, fail=()):
        return sp.build_status(FakeApi(routes, fail), ORDER, NOW)

    def test_private_and_archived_repos_skipped(self):
        routes = repos_route(repo("oaf-api"), repo("secret", visibility="private"),
                             repo("old", archived=True), repo(".github"))
        api = FakeApi(routes)
        status = sp.build_status(api, ORDER, NOW)
        self.assertEqual([r["name"] for r in status["repos"]], ["oaf-api"])
        self.assertFalse(any("/secret/" in c or "/old/" in c or "/.github/" in c for c in api.calls))

    def test_prs_not_counted_as_issues(self):
        routes = repos_route(repo("oaf-api"))
        routes[f"/repos/{ORG}/oaf-api/issues"] = [issue(1), issue(2, pr=True)]
        status = self.build(routes)
        self.assertEqual(status["repos"][0]["open_issues"], 1)

    def test_unreadable_repo_is_reported(self):
        routes = repos_route(repo("oaf-api"), repo("oaf-ui"))
        status = self.build(routes, fail=[f"/repos/{ORG}/oaf-ui/"])
        self.assertEqual([r["name"] for r in status["repos"]], ["oaf-api"])
        self.assertEqual([u["repo"] for u in status["unreadable"]], ["oaf-ui"])
        self.assertIn("403", status["unreadable"][0]["error"])

    def test_milestones_merge_across_repos(self):
        routes = repos_route(repo("a"), repo("b"))
        routes[f"/repos/{ORG}/a/milestones"] = [
            {"title": "Run on Kubernetes", "open_issues": 2, "closed_issues": 1}]
        routes[f"/repos/{ORG}/b/milestones"] = [
            {"title": "Run on Kubernetes", "open_issues": 3, "closed_issues": 4}]
        status = self.build(routes)
        rows = [m for m in status["milestones"] if m["title"] == "Run on Kubernetes"]
        self.assertEqual(rows, [{"title": "Run on Kubernetes", "stage": "next", "open": 5,
                                 "closed": 5}])

    def test_milestone_stage_order(self):
        routes = repos_route(repo("a"))
        routes[f"/repos/{ORG}/a/milestones"] = [
            {"title": t, "open_issues": 1, "closed_issues": 0}
            for t in ["Backlog", "Run on Kubernetes", "Agent and workflow control", "Zeta"]]
        status = self.build(routes)
        self.assertEqual([(m["title"], m["stage"]) for m in status["milestones"]], [
            ("Agent and workflow control", "now"), ("Run on Kubernetes", "next"),
            ("Backlog", "later"), ("Zeta", "later")])

    def test_order_lists_a_milestone_no_repo_has(self):
        status = self.build(repos_route(repo("a")))
        self.assertEqual([(m["title"], m["open"]) for m in status["milestones"]],
                         [("Agent and workflow control", 0), ("Run on Kubernetes", 0)])

    def test_no_milestone_open_counts_issues_only(self):
        routes = repos_route(repo("a"))
        routes[f"/repos/{ORG}/a/issues"] = [issue(1), issue(2, milestone="Backlog"),
                                            issue(3, pr=True)]
        self.assertEqual(self.build(routes)["no_milestone_open"], 1)

    def test_blocked_is_p0_or_needs_human(self):
        routes = repos_route(repo("a"))
        routes[f"/repos/{ORG}/a/issues"] = [issue(1, labels=["P0"]), issue(2, labels=["P1"]),
                                            issue(3, labels=["needs:human"]),
                                            issue(4, labels=["P0"], pr=True)]
        status = self.build(routes)
        self.assertEqual([b["number"] for b in status["blocked"]], [1, 3])
        self.assertEqual(status["blocked"][0]["repo"], "a")
        self.assertEqual(status["blocked"][0]["labels"], ["P0"])

    def test_priority_is_p1_in_now_milestones(self):
        routes = repos_route(repo("a"))
        routes[f"/repos/{ORG}/a/issues"] = [
            issue(1, labels=["P1"], milestone="Agent and workflow control"),
            issue(2, labels=["P1"], milestone="Run on Kubernetes"),
            issue(3, labels=["P2"], milestone="Agent and workflow control"),
            issue(4, labels=["P1"])]
        status = self.build(routes)
        self.assertEqual([(p["number"], p["milestone"]) for p in status["priority"]],
                         [(1, "Agent and workflow control")])

    def test_paginates_link_header(self):
        pages = {"/x?page=1": ([1, 2], '<https://api.github.com/x?page=2>; rel="next"'),
                 "/x?page=2": ([3], None)}
        got = sp.collect_pages(lambda p: pages[p], "/x?page=1")
        self.assertEqual(got, [1, 2, 3])

    def test_paging_stops_when_told(self):
        pages = {"/x?page=1": ([1, 2], '<https://api.github.com/x?page=2>; rel="next"'),
                 "/x?page=2": ([3], None)}
        got = sp.collect_pages(lambda p: pages[p], "/x?page=1", stop=lambda items: 2 in items)
        self.assertEqual(got, [1, 2])

    def test_landed_window_seven_days(self):
        routes = repos_route(repo("a"))
        routes[f"/repos/{ORG}/a/pulls?state=closed&sort=updated&direction=desc&per_page=100"] = [
            pull(5, merged="2026-12-09T10:00:00Z", updated="2026-12-09T10:00:00Z"),
            pull(6, merged=None, updated="2026-12-08T10:00:00Z"),
            pull(7, merged="2026-12-02T10:00:00Z", updated="2026-12-04T10:00:00Z"),
            pull(8, merged="2026-12-05T10:00:00Z", updated="2026-12-05T10:00:00Z")]
        status = self.build(routes)
        self.assertEqual([p["number"] for p in status["landed"]], [5, 8])
        self.assertEqual(status["landed"][0]["merged_at"], "2026-12-09T10:00:00Z")

    def test_waiting_oldest_first_excludes_drafts(self):
        routes = repos_route(repo("a"))
        routes[f"/repos/{ORG}/a/pulls?state=open&per_page=100"] = [
            pull(1, created="2026-12-05T00:00:00Z"), pull(2, created="2026-12-01T00:00:00Z"),
            pull(3, created="2026-11-01T00:00:00Z", draft=True)]
        status = self.build(routes)
        self.assertEqual([p["number"] for p in status["waiting"]], [2, 1])
        self.assertEqual(status["repos"][0]["open_prs"], 3)

    def test_closed_issue_count_from_search(self):
        routes = repos_route(repo("a"))
        routes["/search/issues?q=repo:OpenAgenticFramework/a+is:issue+is:closed&per_page=1"] = {
            "total_count": 42}
        self.assertEqual(self.build(routes)["repos"][0]["closed_issues"], 42)

    def test_release_present_and_absent(self):
        routes = repos_route(repo("a"))
        self.assertIsNone(self.build(routes)["release"])
        routes[f"/repos/{ORG}/OpenAgenticFramework/releases/latest"] = {
            "tag_name": "v2026.12.8", "html_url": "https://r", "published_at": "2026-12-10T09:00:00Z"}
        self.assertEqual(self.build(routes)["release"],
                         {"tag": "v2026.12.8", "url": "https://r",
                          "published_at": "2026-12-10T09:00:00Z"})

    def test_release_error_is_not_reported_as_no_release(self):
        status = self.build(repos_route(repo("a")),
                            fail=[f"/repos/{ORG}/OpenAgenticFramework/releases"])
        self.assertIsNone(status["release"])
        self.assertEqual([u["repo"] for u in status["unreadable"]], ["latest release"])

    def test_closed_milestones_hidden(self):
        routes = repos_route(repo("a"), repo("b"))
        routes[f"/repos/{ORG}/a/milestones"] = [
            {"title": "Old", "state": "closed", "open_issues": 0, "closed_issues": 9},
            {"title": "Split", "state": "closed", "open_issues": 0, "closed_issues": 2}]
        routes[f"/repos/{ORG}/b/milestones"] = [
            {"title": "Split", "state": "open", "open_issues": 1, "closed_issues": 1}]
        rows = {m["title"]: m for m in self.build(routes)["milestones"]}
        self.assertNotIn("Old", rows)
        self.assertEqual((rows["Split"]["open"], rows["Split"]["closed"]), (1, 3))

    def test_repo_list_failure_raises(self):
        with self.assertRaises(sp.ApiError):
            self.build({}, fail=[f"/orgs/{ORG}/repos"])

    def test_generated_at(self):
        self.assertEqual(self.build(repos_route())["generated_at"], "2026-12-10T12:00:00Z")


if __name__ == "__main__":
    unittest.main()
