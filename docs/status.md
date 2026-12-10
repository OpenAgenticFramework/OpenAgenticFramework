---
title: Status and roadmap
nav_order: 1.5
---

# Status and roadmap

Where the project is today, built from the public repositories and refreshed every two hours.
**Now** is what we are working on, **Next** comes after it. The order lives in
[`.github/status-order.json`](https://github.com/OpenAgenticFramework/OpenAgenticFramework/blob/main/.github/status-order.json).

<div id="oaf-status"><p>Loading the latest status...</p></div>

<style>
#oaf-status .bar { margin: 4px 0 8px; background: #e5e5e5; border-radius: 3px; height: 10px; width: 100%; max-width: 320px; }
#oaf-status .bar > span { background: #2980b9; border-radius: 3px; display: block; height: 10px; }
#oaf-status .stale { color: #b94a48; font-weight: bold; }
#oaf-status .muted { color: #777; }
#oaf-status ul { margin-bottom: 1em; }
</style>

<script>
(function () {
  var DATA = "https://raw.githubusercontent.com/OpenAgenticFramework/OpenAgenticFramework/status-data/status.json";
  var REPOS = "https://github.com/OpenAgenticFramework";
  var STALE_HOURS = 6;
  var root = document.getElementById("oaf-status");

  // Every piece of text from the data goes in through textContent: issue and pull request titles
  // are written by anyone, so none of it is ever parsed as HTML.
  function el(tag, text, cls) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (cls) node.className = cls;
    return node;
  }
  function link(url, text) {
    var a = el("a", text);
    if (/^https:\/\/github\.com\//.test(url || "")) a.href = url;
    return a;
  }
  function ago(iso) {
    var mins = Math.round((Date.now() - Date.parse(iso)) / 60000);
    if (mins < 60) return mins + " min ago";
    var hours = Math.round(mins / 60);
    if (hours < 48) return hours + " h ago";
    return Math.round(hours / 24) + " days ago";
  }
  function day(iso) { return iso ? iso.slice(0, 10) : ""; }
  function section(title) { root.appendChild(el("h2", title)); }
  function itemList(items, extra, empty) {
    if (!items.length) { root.appendChild(el("p", empty, "muted")); return; }
    var ul = el("ul");
    items.forEach(function (it) {
      var li = el("li");
      li.appendChild(link(it.url, it.repo + "#" + it.number));
      li.appendChild(document.createTextNode(" " + it.title));
      var more = extra(it);
      if (more) li.appendChild(el("span", " (" + more + ")", "muted"));
      ul.appendChild(li);
    });
    root.appendChild(ul);
  }
  function milestoneRows(rows) {
    var ul = el("ul");
    rows.forEach(function (m) {
      var total = m.open + m.closed;
      var li = el("li");
      li.appendChild(el("strong", m.title));
      li.appendChild(document.createTextNode(": " + m.closed + " of " + total + " done, " + m.open + " open"));
      var bar = el("div", null, "bar");
      var fill = el("span");
      fill.style.width = (total ? Math.round(100 * m.closed / total) : 0) + "%";
      bar.appendChild(fill);
      li.appendChild(bar);
      ul.appendChild(li);
    });
    root.appendChild(ul);
  }

  function render(d) {
    root.textContent = "";
    var head = el("p");
    head.appendChild(document.createTextNode("Updated " + ago(d.generated_at) + " (" + d.generated_at + "). "));
    if ((Date.now() - Date.parse(d.generated_at)) / 3600000 > STALE_HOURS) {
      head.appendChild(el("span", "This data is stale: the refresh has not run for over " + STALE_HOURS + " hours.", "stale"));
    }
    root.appendChild(head);
    if (d.unreadable.length) {
      var warn = el("p", "Some repositories could not be read and are left out of every count below: " +
        d.unreadable.map(function (u) { return u.repo; }).join(", ") + ".", "stale");
      root.appendChild(warn);
    }

    ["now", "next", "later"].forEach(function (stage) {
      var rows = d.milestones.filter(function (m) { return m.stage === stage; });
      if (!rows.length) return;
      section({ now: "Now", next: "Next", later: "Later" }[stage]);
      milestoneRows(rows);
    });
    if (d.no_milestone_open) root.appendChild(el("p", d.no_milestone_open + " open issues have no milestone yet.", "muted"));

    section("Blocked");
    itemList(d.blocked, function (it) { return it.labels.join(", "); }, "Nothing is marked P0 or needs:human.");

    section("Top priority now");
    itemList(d.priority, function (it) { return it.milestone; }, "No P1 issues in the current milestones.");

    section("Just landed (last 7 days)");
    itemList(d.landed.slice(0, 25), function (it) { return "merged " + day(it.merged_at); }, "Nothing merged in the last 7 days.");
    if (d.landed.length > 25) root.appendChild(el("p", "and " + (d.landed.length - 25) + " more.", "muted"));

    section("Waiting for review");
    itemList(d.waiting, function (it) { return "opened " + day(it.created_at); }, "No pull requests are waiting.");

    section("Latest release");
    if (d.release) {
      var p = el("p");
      p.appendChild(link(d.release.url, d.release.tag));
      p.appendChild(document.createTextNode(", published " + day(d.release.published_at) + "."));
      root.appendChild(p);
    } else {
      root.appendChild(el("p", "No release published yet.", "muted"));
    }

    section("By repository");
    var table = el("table");
    var tr = el("tr");
    ["Repository", "Open issues", "Closed issues", "Open pull requests"].forEach(function (h) { tr.appendChild(el("th", h)); });
    table.appendChild(tr);
    d.repos.forEach(function (r) {
      var row = el("tr");
      var name = el("td");
      name.appendChild(link(r.url, r.name));
      row.appendChild(name);
      [r.open_issues, r.closed_issues, r.open_prs].forEach(function (n) { row.appendChild(el("td", n)); });
      table.appendChild(row);
    });
    root.appendChild(table);
  }

  fetch(DATA, { cache: "no-store" })
    .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(render)
    .catch(function () {
      root.textContent = "";
      var p = el("p", "Status data could not be loaded. The repositories are at ");
      p.appendChild(link(REPOS, REPOS));
      p.appendChild(document.createTextNode("."));
      root.appendChild(p);
    });
})();
</script>
