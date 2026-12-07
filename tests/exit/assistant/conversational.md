---
{
  "name": "Support assistant",
  "chat": true,
  "answers": [
    {
      "match": "knowledge|text|information|hours",
      "text": "Use this text as its knowledge: 'The shop opens 9:00 to 18:00, Monday to Friday. Returns are accepted within 30 days with a receipt.'"
    },
    {
      "match": "language",
      "text": "Answer in the language the user writes in."
    },
    {
      "match": ".*",
      "text": "Be friendly and brief."
    }
  ],
  "tests": [
    {
      "name": "answers from knowledge in English",
      "input": {
        "message": "How many days do I have to return something?"
      },
      "assertions": [
        {
          "type": "contains",
          "path": "answer",
          "text": "30"
        }
      ]
    },
    {
      "name": "answers in the user's language",
      "input": {
        "message": "¿A qué hora abre la tienda?"
      },
      "assertions": [
        {
          "type": "contains",
          "path": "answer",
          "text": "9"
        }
      ]
    }
  ]
}
---
A support assistant that answers customers' questions from a typed knowledge text, in the user's
language.
