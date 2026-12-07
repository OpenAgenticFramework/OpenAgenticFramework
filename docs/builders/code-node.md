# The code node

A **Code** step runs a little Python you write, on the items reaching it. Use it for the shapes an
expression cannot make: walking a nested structure, parsing a spreadsheet, building many items out
of one.

It is Python 3.12. Open the step and your code goes in **Source**; the panel's other setting is
**Time limit, in seconds**.

## The two shapes

Your code must define a function called `run`. Which one depends on **Runs**.

**Once per item** — called once for each item, and it may return one item, several, or none:

```python
def run(item: dict) -> dict | list[dict] | None:
    return {"id": item["id"], "total": item["price"] * item["qty"]}
```

Returning `None` drops that item. Returning a list turns one item into several:

```python
def run(item: dict) -> list[dict]:
    return [{"id": item["id"], "line": line} for line in item["lines"]]
```

**Once for all items** — called once, with the whole list, and it returns the whole list:

```python
def run(items: list[dict]) -> list[dict]:
    total = sum(i["amount"] for i in items)
    return [{**i, "share": i["amount"] / total} for i in items]
```

Anything else is an error for that step: *run(item) must return a dict, a list of dicts or None*, or
*run(items) must return a list of dicts*. So is a file with no `run` in it, and so is returning
something that is not JSON — a `set`, a `datetime`, a `Decimal`. Convert it yourself first.

## It cannot reach other services

**There is no network in a code step.** Not the internet, not your own machines, not the platform's
own API. A request to any of them fails.

This is not a setting. The code runs in its own container of the workflow box, with networking
switched off, as a user that owns nothing, on a read-only filesystem, with no capabilities and no
token of any kind. It is the one step in a workflow that runs code the platform did not write, and
it is sealed because of that.

To reach something outside, use the step built for it: **Call a tool**, **Send a webhook** or
**Send a message**. Those run in the box's other container, through an allowlist, with the
connection you chose.

## Files: the `oaf` helper

Items carry files by reference, never by content. `import oaf` gives you the two calls that turn a
reference into bytes and bytes into a reference. **That is the whole helper** — two functions, and
the step executor refuses anything else.

```python
import oaf


def run(item: dict) -> dict:
    data = oaf.read_file(item["invoice"])          # bytes
    ref = oaf.write_file("summary.txt", b"ok\n", "text/plain")
    return {"summary": ref}
```

| Call | What it does |
|---|---|
| `oaf.read_file(ref)` | the bytes of a file of this run, from an item's `{"$file": ...}` value. At most 100 MiB. |
| `oaf.write_file(name, data, content_type="application/octet-stream")` | stores `data` (bytes, at most 100 MiB) as a file of this run and returns its reference, `{"$file", "name", "content_type", "size"}`, to put in an item you return. |

Put the reference the second one returns into an output item; that is how the next step sees the
file.

## The packages you have

The whole Python standard library, and four packages installed in the image:

| Package | For |
|---|---|
| `python-dateutil` | dates people typed |
| `PyYAML` | reading and writing YAML |
| `openpyxl` | `.xlsx` spreadsheets |
| `pydantic` | checking a shape before you trust it |

**Nothing is installed while a workflow runs.** There is no `pip` here and no network to reach an
index with. The list is fixed by the version of the workflow image, and a published workflow records
which version it ran on, so the packages under it never change by themselves. Needing a fifth
package is a request for a new image, not something a workflow can do for itself.

## Limits

| Limit | Value |
|---|---|
| time per call | **Time limit, in seconds**: 30 by default, 300 at most |
| memory per call | 512 MiB |
| the largest file it may write | 100 MiB |
| processes and threads, across the whole code container | 128 |
| what one step may put out | 10 MB, as everywhere in a run |
| the code itself | 65,536 characters |
| `print` output kept per call | 64 KiB |
| a traceback kept | 32 KiB |

**Every call is a fresh process.** Nothing you set in one call reaches the next: no module-level
cache, no counter, no connection pool. Each call starts clean, so nothing you left behind can change
the next answer. The rest is up to your code: read a clock, a random number or a file and a retry
can still come out differently.

The time limit is wall-clock and it is enforced from outside, so a loop with no end is ended at the
limit rather than running on.

## What the log shows

`print` goes to the step's log, up to 64 KiB; past that the rest is dropped and the log says
`[log cut]`. A failure shows its traceback there too, with your code as `<code node>`, and the end
kept when it is long — the end is where the error is.

**Never print a secret.** The log is kept with the run and shown to anyone who may see it.

## How a failure is reported

| What happened | The step's error |
|---|---|
| your code raised | `code_error`, with the traceback |
| it ran past the time limit | `timeout` |
| it could not start another process or thread | `process_limit` |
| what it returned is over 10 MB | `output_too_large` |

Then the step's **If it fails** setting decides: **Stop the run**, **Continue with the next step**
or **Follow its error connection**.

## When not to use it

A code step is the slowest thing on a canvas and the hardest to read six months later. For picking
fields, renaming, filtering, sorting and building text, [an expression](expressions.md) in a
connection or in a **Filter**, **Sort** or **Set fields** step does the same job, shows you a
preview as you type, and is checked before the workflow is published.

## See also

- [Expressions](expressions.md) — the other way to shape data.
- [Node kinds](node-kinds.md) — every step, and which run in the box.
- [ADR 0004](../architecture/adr/0004-code-node-language.md) — how the sandbox is built.
