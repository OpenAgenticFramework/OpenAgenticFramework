---
{
  "name": "Lead extractor",
  "answers": [
    {
      "match": "fields|schema|format",
      "text": "Exactly four fields: name, email, company, intent. Use null when a field is missing."
    },
    {
      "match": ".*",
      "text": "Answer with the JSON object only."
    }
  ],
  "tests": [
    {
      "name": "extracts the four fields",
      "input": {
        "message": "Hi, I am Ana Ruiz from Acme Corp (ana@acme.example). We want a demo next week."
      },
      "assertions": [
        {
          "type": "matches_schema",
          "schema": {
            "type": "object",
            "required": [
              "data"
            ],
            "properties": {
              "data": {
                "type": "object",
                "required": [
                  "name",
                  "email",
                  "company",
                  "intent"
                ],
                "properties": {
                  "name": {
                    "type": [
                      "string",
                      "null"
                    ]
                  },
                  "email": {
                    "type": [
                      "string",
                      "null"
                    ]
                  },
                  "company": {
                    "type": [
                      "string",
                      "null"
                    ]
                  },
                  "intent": {
                    "type": [
                      "string",
                      "null"
                    ]
                  }
                }
              }
            }
          }
        },
        {
          "type": "contains",
          "path": "data.email",
          "text": "ana@acme.example"
        }
      ]
    }
  ]
}
---
An agent that reads unstructured text (an email or a chat message) and answers with fixed-schema
JSON: name, email, company and intent.
