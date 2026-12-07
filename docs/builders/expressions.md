# Expressions
<!-- {% raw %} -->

An expression works out a value from the data flowing through your workflow: a field, a field of a
field, a number, a comparison, or a line of text with fields in it. You write them in the connection
panel between two steps, and in the settings of steps like **If**, **Filter** and **Sort**.

Most of the time you do not write one at all: in **Mapped fields** you choose **Pick a field** and
the panel writes the expression for you. This page is for when you want more than a field.

> The language is CEL. You never need its name to use it, but if you search for help on a function
> this page does not list, that is the word to search for.

## The two forms

**A whole expression** keeps the type of its answer. `item.amount` is a number, `item.amount > 100`
is a yes-or-no, `item.tags` is a list.

**A text with holes** is ordinary text with `{{ ... }}` in it. Everything inside a hole is an
expression; everything outside is typed as it is. The answer is always text.

Every example on this page runs against this item:

```oaf-scope
item: {"id": 42, "customer": {"name": "Ada", "city": "Lima"}, "amount": 250, "qty": 3, "price": 12.5, "total": 7, "first": "Ada", "last": "Lovelace", "name": "  ada lovelace  ", "tags": ["new", "vip"], "emails": ["ada@example.com", "grace@example.com"], "note": null, "paid": true, "csv": "a,b,c", "when": "2026-03-04", "order_no": 9007199254740993}
vars: {"region": "eu"}
node: {"fetch": [{"ok": true}]}
```

A field, as the picker writes it:

```oaf-expression
expr: "{{ item.customer.name }}"
text: "Ada"
```

Two fields and some words around them:

```oaf-expression
expr: "Order {{ item.id }} for {{ item.customer.name }}"
text: "Order 42 for Ada"
```

The same thing as a whole expression, which is harder to read and needs the `+` signs:

```oaf-expression
expr: "item.first + \" \" + item.last"
value: "Ada Lovelace"
```

## What is in scope

| Name | What it holds |
|---|---|
| `item` | the item being worked on, in a step that runs **Once per item** |
| `items` | the whole list, in a step that runs **Once for all items** |
| `node.<step name>` | what an earlier step of this run put out |
| `run` | `run.id`, `run.workflow_version`, `run.started_at`, `run.trigger` |
| `vars` | the workflow's own settings |

```oaf-expression
expr: "node.fetch[0].ok"
value: true
```

```oaf-expression
expr: "vars.region"
value: "eu"
```

**There is no `now()`.** The time of a run is `run.started_at`, and it does not move while the run
goes on. That is what lets a step that failed be tried again and give exactly the same answer.

```oaf-expression
expr: "run.started_at"
value: "2026-03-04T09:30:00Z"
```

`run.started_at` is text, in the form above. To get a date out of it, read it with `date_parse`
first (see [Dates](#dates)).

In a step set to **Once for all items** there is no `item`, only `items`, and the other way round:

```oaf-expression
items: [{"amount": 10}, {"amount": 20}, {"amount": 30}]
expr: "items.map(i, i.amount)"
value: [10.0, 20.0, 30.0]
```

```oaf-expression
items: [{"amount": 10}, {"amount": 20}]
expr: "{{ items.size() }} orders"
text: "2 orders"
```

## Numbers

Numbers from your data are decimal numbers, even when they look whole. So arithmetic between your
data and a number you type works the way you expect, and dividing never throws away the remainder:

```oaf-expression
expr: "item.qty * 2"
value: 6.0
```

```oaf-expression
expr: "item.total / 2"
value: 3.5
```

```oaf-expression
expr: "item.price * item.qty"
value: 37.5
```

```oaf-expression
expr: "item.amount > 100"
value: true
```

In a hole, a whole number is written without a trailing `.0`:

```oaf-expression
expr: "{{ item.total }}"
text: "7"
```

```oaf-expression
expr: "{{ item.price }}"
text: "12.5"
```

**Two numbers you type yourself are whole numbers, and dividing them throws the remainder away.**
This is the one place the rule above does not reach, because neither side came from your data:

```oaf-expression
expr: "2 / 4"
value: 0
```

Write `2.0 / 4` if you meant a half. A number from an item is never affected.

A very large whole number — over 9,007,199,254,740,992, which in practice means an id — is kept
exactly as it is:

```oaf-expression
expr: "{{ item.order_no }}"
text: "9007199254740993"
```

## What a hole does to each kind of value

| The value | In a hole |
|---|---|
| text | as it is |
| a whole number | `7`, never `7.0` |
| a decimal number | `12.5` |
| yes or no | `true` or `false` |
| empty | nothing at all |
| a list or a group | compact JSON |

```oaf-expression
expr: "{{ item.paid }}"
text: "true"
```

```oaf-expression
expr: "[{{ item.note }}]"
text: "[]"
```

```oaf-expression
expr: "{{ item.tags }}"
text: "[\"new\",\"vip\"]"
```

```oaf-expression
expr: "{{ item.customer }}"
text: "{\"city\":\"Lima\",\"name\":\"Ada\"}"
```

Adding a number to text does **not** work — that is what holes are for:

```oaf-expression
expr: "\"Order \" + item.id"
error: "expression.type_mismatch"
```

The panel shows this as *The expression combines values of types that don't fit together.*

## A field that is not there

Reading a field an item does not have is an error for that item. It is never quietly empty, because
quietly empty is how a workflow sends a thousand messages to nobody.

```oaf-expression
expr: "item.vip"
error: "expression.field_missing"
```

The panel shows *A field the expression reads is missing from the item.*, and the step then does
whatever its **If it fails** setting says.

When a field is *meant* to be missing sometimes, say so. In **Mapped fields**, turn on **Use a
default when missing** and type the **Default when missing**; the panel writes this for you:

```oaf-expression
expr: "item.?vip.orValue(\"standard\")"
value: "standard"
```

Or ask whether it is there:

```oaf-expression
expr: "has(item.vip) ? \"VIP\" : \"standard\""
value: "standard"
```

```oaf-expression
expr: "has(item.tags) && item.amount > 100"
value: true
```

One missing field spoils the whole text it is in, not just its own hole:

```oaf-expression
expr: "{{ item.id }} / {{ item.vip }}"
error: "expression.field_missing"
```

## The function library

These are added on top of what the language itself offers. **The form in the table is the form that
works** — only the first three accept both, as `trim(item.name)` or `item.name.trim()`. The other
four are written one way only.

| Function | Also written | What it does |
|---|---|---|
| `lower(text)` | `text.lower()` | lower case |
| `upper(text)` | `text.upper()` | upper case |
| `trim(text)` | `text.trim()` | drops spaces at both ends |
| `text.split(separator)` | — | cuts text into a list; the separator cannot be empty |
| `list.join(separator)` | `list.join()` | joins a list of texts; the separator may be left out |
| `date_parse(text, format)` | — | reads text as a date and time |
| `date_format(date, format)` | — | writes a date and time as text |

```oaf-expression
expr: "{{ item.name.trim().upper() }}"
text: "ADA LOVELACE"
```

```oaf-expression
expr: "{{ upper(trim(item.name)) }}"
text: "ADA LOVELACE"
```

```oaf-expression
expr: "item.emails.join(\", \")"
value: "ada@example.com, grace@example.com"
```

```oaf-expression
expr: "item.csv.split(\",\")"
value: ["a", "b", "c"]
```

The language itself also gives you, among others, `size()`, `startsWith`, `endsWith`, `contains`,
`matches` (a regular expression), `in`, `?:`, and over a **list**: `map`, `filter`, `exists`, `all`
and `exists_one`.

```oaf-expression
expr: "item.csv.split(\",\").size()"
value: 3
```

```oaf-expression
expr: "item.tags.exists(t, t == \"vip\")"
value: true
```

```oaf-expression
expr: "item.emails.filter(e, e.endsWith(\"@example.com\")).size()"
value: 2
```

```oaf-expression
expr: "item.customer.city.matches(\"^Li\")"
value: true
```

`map`, `filter`, `exists`, `all` and `exists_one` work on **lists only**. Over a group of named
fields they are refused, so that a retry can never come out in a different order:

```oaf-expression
item: {"counts": {"a": 1, "b": 2}}
expr: "item.counts.map(k, k)"
error: "expression.invalid"
```

Asking whether a name is in a group is fine:

```oaf-expression
item: {"counts": {"a": 1, "b": 2}}
expr: "\"a\" in item.counts && item.counts.size() == 2"
value: true
```

### Dates

Both date functions work in UTC and take the same format letters: `%Y` year, `%m` month, `%d` day,
`%H` hour, `%M` minute, `%S` second, `%f` microsecond, `%z` offset, `%j` day of the year, `%y`
two-digit year, and `%%` for a `%` sign. Nothing else is allowed, so a date reads the same on every
machine.

```oaf-expression
expr: "date_format(date_parse(item.when, \"%Y-%m-%d\"), \"%d/%m/%Y\")"
value: "04/03/2026"
```

```oaf-expression
expr: "date_format(date_parse(run.started_at, \"%Y-%m-%dT%H:%M:%SZ\"), \"%Y-%m-%d\")"
value: "2026-03-04"
```

Text that does not match the format is an error for that item:

```oaf-expression
expr: "date_parse(item.first, \"%Y-%m-%d\")"
error: "expression.type_mismatch"
```

## Where you write them

| Step | Setting | What it takes |
|---|---|---|
| **Set fields**, **Map fields** | **Fields** | one expression per field |
| **Filter** | **Keep items where** | a yes-or-no |
| **If** | **Condition** | a yes-or-no |
| **Switch** | **Cases** | a yes-or-no for each case, in order |
| **Sort** | **Sort by** | the value to sort on |
| **Aggregate** | **Value**, **Group by** | the value to add up, and what to group by |
| **Wait** | **Wait until**, **Event key** | a time, in RFC 3339 form — not a yes-or-no; a text |
| **Send a message** | **To**, **Subject**, **Body** | text, usually with holes |
| **Send a webhook** | **Address (URL)**, **Body** | text; one expression per field |
| **Agent** | **Conversation key** | text |
| **Stop with an error** | **Message** | text |
| **Call a tool** | **Arguments** | one expression per argument |
| **Approval**, **Form** | **Description**, **Deadline** | text with holes; a time |
| **Respond to webhook** | **Body** | one expression per field, or one whole expression |
| **Write a file**, **Save an artifact** | **Name**, **Content** | text with holes; the content |

A connection's panel is titled **Connection {from} ({from_port}) → {to} ({to_port})**. Without any
mapped fields it says **No mapping: items pass to the next step unchanged.**

## The preview

The panel works out the value for you while you type: **Preview of {name} for item {item}**. It is
the platform that works it out, with the same library a run uses, over **Data to map from** — the
last run, or a sample you pinned. Nothing is worked out in your browser, so what the preview shows
is what the run will do.

Until there is data to preview against, the panel says **Run the workflow once, or pin a sample of
{step}, to pick from real fields.** Previews are limited to 60 a minute for you and 600 a minute for
the whole workspace; past that you see **Too many previews. Wait a moment.**

## Limits

| Limit | Value |
|---|---|
| length of one expression | 4,096 characters |
| how deeply it may nest | 32 |
| work per evaluation | 100,000 units |
| time per evaluation | 100 ms |
| any text it builds | 1 MiB |
| any list it builds | 10,000 items |
| what a preview returns | 64 KiB |

Going past one of these is an ordinary step error, *The expression is too large or took too long.*

```oaf-expression
expr: "{{ item.name }}"
bounds: {"max_length": 8}
error: "expression.limit_exceeded"
```

## The errors you will see

| Code | What the panel says |
|---|---|
| `expression.syntax` | The expression has a mistake at the marked position. |
| `expression.field_missing` | A field the expression reads is missing from the item. |
| `expression.type_mismatch` | The expression combines values of types that don't fit together. |
| `expression.limit_exceeded` | The expression is too large or took too long. |
| `expression.invalid` | The expression uses something workflows don't allow here, such as a loop over a map. |

A name that is not one of the five in scope is a syntax mistake, and the message says which names
exist:

```oaf-expression
expr: "customer.name"
error: "expression.syntax"
```

## The version

The language has a version, and every published workflow version records the one it was published
with. That is why an old workflow keeps working exactly as it did when a function is added later. A
newer version is offered to you; it is never applied behind your back.

## See also

- [Node kinds](node-kinds.md) — every kind of step, and which settings take an expression.
- [The code node](code-node.md) — for the jobs an expression is not meant for.
- [ADR 0003](../architecture/adr/0003-expression-language.md) — why this language, and the rules
  above as the architecture states them.

<!-- {% endraw %} -->
