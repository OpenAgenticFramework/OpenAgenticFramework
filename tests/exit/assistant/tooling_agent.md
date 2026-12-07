---
{
  "name": "RSS digest",
  "answers": [
    {
      "match": "feed|url|address",
      "text": "Use https://feeds.example.org/news.xml. It is an allowed host."
    },
    {
      "match": "how often|schedule|when",
      "text": "Only when I ask it; no schedule."
    },
    {
      "match": ".*",
      "text": "Keep it short: a bullet per new item, with its title and link."
    }
  ],
  "tests": [
    {
      "name": "summarises new items as bullets",
      "input": {
        "message": "What is new in the feed at https://feeds.example.org/news.xml?"
      },
      "assertions": [
        {
          "type": "matches_schema",
          "schema": {
            "type": "object",
            "required": [
              "answer"
            ],
            "properties": {
              "answer": {
                "type": "string",
                "allOf": [
                  {
                    "pattern": "(?i)(^|\\n)[ \\t]*[-*+•][ \\t]+[^\\n]*Harbour bridge reopens after repairs"
                  },
                  {
                    "pattern": "(?i)(^|\\n)[ \\t]*[-*+•][ \\t]+[^\\n]*Library extends weekend opening hours"
                  },
                  {
                    "pattern": "(?i)(^|\\n)[ \\t]*[-*+•][ \\t]+[^\\n]*Council approves new cycle lanes"
                  }
                ]
              }
            }
          }
        }
      ]
    }
  ]
}
---
An agent that checks an RSS feed on an allowed host (feeds.example.org) and summarises the new
items since it last looked: one bullet per item, with its title and link.
