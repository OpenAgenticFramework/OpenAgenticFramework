---
{
  "trigger": "api",
  "name": "Daily digest",
  "answers": [
    {
      "match": "time ?zone|madrid|cron|08:00|schedul|every (day|morning)",
      "text": "No schedule trigger: our news tool keeps the time, and every morning it starts this workflow through the API with the day's articles. So the workflow starts at an API trigger node, start."
    },
    {
      "match": "field|shape|article|look like|format|sample|source|input|trigger",
      "text": "The run starts at the API trigger node start, and its input is {\"items\": [...]}, one item per article, each with title (a string) and score (a number). Use the node ids I gave: start, by_score and summary."
    },
    {
      "match": "send|deliver|email|where|post",
      "text": "Nowhere outside: the summary step's one item with its line field is the result."
    }
  ],
  "tests": [
    {
      "name": "keeps the good ones, best first",
      "input": {"items": [{"title": "A", "score": 3}, {"title": "B", "score": 9}, {"title": "C", "score": 6}]},
      "node_id": "by_score",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.title": "B", "items.1.title": "C"}},
        {"type": "matches_schema", "schema": {"type": "object", "properties": {"items": {"type": "array", "maxItems": 2}}}}
      ]
    },
    {
      "name": "names the best and the count",
      "input": {"items": [{"title": "A", "score": 3}, {"title": "B", "score": 9}, {"title": "C", "score": 6}]},
      "node_id": "summary",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.line": "Top today: B (2 worth reading)"}}
      ]
    },
    {
      "name": "one article worth reading",
      "input": {"items": [{"title": "Only one", "score": 5}]},
      "node_id": "summary",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.line": "Top today: Only one (1 worth reading)"}}
      ]
    },
    {
      "name": "nothing worth reading writes no line",
      "input": {"items": [{"title": "Weak", "score": 1}]},
      "node_id": "start",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.title": "Weak"}}
      ],
      "absent_nodes": ["summary"]
    }
  ]
}
---
# Daily digest

Every morning our news tool sends this workflow the day's articles. Keep the ones scored 5 or more,
put the best first, and write one line that names the best article and says how many are worth
reading.

Details, so the tests can find the steps: the news tool starts each run through the API, so the
workflow starts at an API trigger node `start` (no schedule trigger: the news tool keeps the time).
The run's input is `{"items": [...]}`, and each article is one item with `title` and `score`. Keep
the good ones with a `data.filter` step and order them with a `data.sort` step named `by_score`,
which gives the kept articles, best first. The node `summary` gives one item with one
field, `line`, exactly in this form: `Top today: <title of the best> (<how many were kept> worth
reading)`. When no article is kept, there is no line at all. Check every expression, then build it,
test it and publish it.
