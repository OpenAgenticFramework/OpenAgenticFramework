---
title: Builder guide
nav_order: 9
---

# Builder guide

For the person building a workflow on the canvas. Three reference pages, each in English and in
Spanish.

| Page | English | Español |
|---|---|---|
| Expressions | [expressions](expressions.md) | [expresiones](es/expressions.md) |
| Node kinds | [node-kinds](node-kinds.md) | [tipos de paso](es/node-kinds.md) |
| The code node | [code-node](code-node.md) | [el paso de código](es/code-node.md) |

Start with [Expressions](expressions.md) if you are picking fields and building text, and
[Node kinds](node-kinds.md) if you are looking for the step that does a particular job.

Day-to-day help for the screens themselves is in the [user help](../user/README.md).

## For maintainers

- **Every expression example on these pages is executable and is executed.** A fenced
  `oaf-expression` block carries the expression, its scope and the value or error it must produce;
  `scripts/check_doc_expressions.py` evaluates each one through `oaf_kernel.expressions`, the same
  library the orchestrator applies and the API previews with. From the repository root:

  ```bash
  uv run --project <oaf-kernel checkout> python scripts/check_doc_expressions.py docs/builders
  ```

  This repository pins no kernel version and depends on nothing, so the library comes from a
  checkout you name. With none, the check prints `NOT RUN` and fails rather than passing on an
  expression it could not evaluate. CI runs it with a fresh checkout of `oaf-kernel`'s `main`.

- The same check holds each Spanish page to **the same examples, in the same order**, as its English
  twin. Translate the prose; leave the expressions alone.

- Labels in bold are copied from the UI's catalogues (`oaf-ui/src/i18n/en.json` and `es.json`), and
  the node-kind tables from the catalogue in `oaf-kernel` (`src/oaf_kernel/workflows/node_kinds.py`).
  When one changes there, change it here.

- A page that holds expression holes is wrapped in Liquid `raw` tags, in an HTML comment, at the
  top and bottom — copy the first and last line of `expressions.md`. These pages are published
  through Jekyll, which reads a hole as its own syntax: without the wrapper every example renders
  empty on the site while looking perfect in the repository. The check fails a page that forgets it,
  and that is the one defect here no reader of the repository can see.
