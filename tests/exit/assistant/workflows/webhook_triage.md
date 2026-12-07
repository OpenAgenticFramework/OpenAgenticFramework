---
{
  "trigger": "webhook",
  "name": "Webhook triage",
  "answers": [
    {
      "match": "field|shape|payload|look like|format|sample|input|body|batch|several",
      "text": "The support form posts each request to the webhook on its own, and the JSON body it posts is the item, with two fields: text (a string) and priority (a string such as low, normal or high). A test's input is that same body. Use the node ids I gave: start, to_oncall and to_queue."
    },
    {
      "match": "outage|case|upper|lower",
      "text": "Match outage in any letter case. Priority high must match exactly."
    },
    {
      "match": "route|on-?call|queue|send|deliver",
      "text": "No outside system: the to_oncall and to_queue steps only set route and urgent on the item and keep text and priority."
    }
  ],
  "tests": [
    {
      "name": "an outage goes on call",
      "input": {"text": "Checkout OUTAGE in the EU", "priority": "low"},
      "node_id": "to_oncall",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.route": "oncall", "items.0.urgent": true}}
      ],
      "absent_nodes": ["to_queue"]
    },
    {
      "name": "an ordinary request goes to the queue",
      "input": {"text": "Please change my invoice address", "priority": "normal"},
      "node_id": "to_queue",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.route": "queue", "items.0.urgent": false}}
      ],
      "absent_nodes": ["to_oncall"]
    },
    {
      "name": "a high priority goes on call",
      "input": {"text": "Refund please", "priority": "high"},
      "node_id": "to_oncall",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.text": "Refund please", "items.0.priority": "high", "items.0.route": "oncall"}}
      ],
      "absent_nodes": ["to_queue"]
    },
    {
      "name": "a low priority with no outage goes to the queue",
      "input": {"text": "Hello", "priority": "low"},
      "node_id": "to_queue",
      "assertions": [
        {"type": "exact_fields", "fields": {"items.0.text": "Hello", "items.0.priority": "low", "items.0.route": "queue"}}
      ],
      "absent_nodes": ["to_oncall"]
    }
  ]
}
---
# Webhook triage

A support form posts every new request to a webhook. Mark a request urgent when its priority is
"high" or its text mentions an outage, in any letter case. Send urgent requests to the on-call
route and every other request to the queue.

Details, so the tests can find the steps: the form posts each request on its own to the webhook
trigger node `start`, and the JSON body it posts, with `text` and `priority`, is the one item of
that run. Decide with a `logic.if` step. Urgent requests leave through a node `to_oncall` that sets `route` to "oncall" and
`urgent` to true; every other request leaves through a node `to_queue` that sets `route` to "queue"
and `urgent` to false. Both keep the request's `text` and `priority`. Check every expression, then
build it, test it and publish it.
