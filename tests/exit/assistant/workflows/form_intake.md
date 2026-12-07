---
{
  "trigger": "webhook",
  "name": "Form intake",
  "answers": [
    {
      "match": "field|shape|look like|format|sample|trigger|webhook|form|input|batch|several",
      "text": "The form posts each submission to the webhook on its own, and the JSON body it posts is the item: name, email and message, all strings. A test's input is that same body. Use the node ids I gave: start and record."
    },
    {
      "match": "store|save|where|keep|record|table|file",
      "text": "Nowhere outside: the record step's items are the record, with exactly name, email and subject."
    }
  ],
  "tests": [
    {
      "name": "tidies a submission",
      "input": {"name": "  Ana ", "email": " Ana@Example.COM ", "message": "Hi"},
      "node_id": "record",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.name": "Ana", "items.0.email": "ana@example.com", "items.0.subject": "Contact from Ana"}},
        {"type": "matches_schema", "schema": {"type": "object", "properties": {"items": {"type": "array", "maxItems": 1, "items": {"type": "object", "required": ["name", "email", "subject"], "properties": {"name": {}, "email": {}, "subject": {}}, "additionalProperties": false}}}}}
      ]
    },
    {
      "name": "drops an email with no @",
      "input": {"name": "Bo", "email": "bo.example.com", "message": "x"},
      "node_id": "start",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.name": "Bo", "items.0.email": "bo.example.com"}}
      ],
      "absent_nodes": ["record"]
    },
    {
      "name": "keeps an upper-case email, lowered",
      "input": {"name": "Cy", "email": "CY@x.org", "message": "y"},
      "node_id": "record",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.name": "Cy", "items.0.email": "cy@x.org", "items.0.subject": "Contact from Cy"}}
      ]
    }
  ]
}
---
# Form intake

When someone submits the contact form with a name, an email and a message, tidy the name and the
email (no spaces around them, the email in lower case), drop any submission whose email has no "@",
and keep a record of each one with the name, the email and the subject "Contact from" and the name.

Details, so the tests can find the steps: the form posts each submission on its own to a webhook
trigger node `start`, and the JSON body it posts, with `name`, `email` and `message`, is the one
item of that run. Drop a submission with a `data.filter` step. The last node, `record`, gives the kept submission with exactly three fields,
`name`, `email` and `subject`, and nothing else. Check every expression, then build it, test it and
publish it.
