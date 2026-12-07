# ADR 0003 — Expression language for mappings (M8)
<!-- {% raw %} -->

## Status

**Implementation gate measured 2026-11-18 ([RESULTS.md](https://github.com/OpenAgenticFramework/oaf-kernel/blob/main/measurements/cel_candidates/RESULTS.md), oaf-kernel#34): `cel-expr-python==0.1.4` is chosen, evaluated in a killable worker pool (the fallback below, because the cost limit alone does not bound time), with `default(x, d)` written by the mapping panel as the optional form (no candidate supports custom macros). Conformance 1265 / 1271, golden set 169 / 169.** Rulings there: comprehensions over a map are refused (`expression.invalid`), so map order cannot change a retried result; the cost bound is the package's 10,000-iteration budget plus the wall clock; `oaf-kernel` carries the notices of the C++ code the wheel bundles (`THIRD_PARTY_NOTICES.md`).

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31), conditional on the Python implementation
passing the conformance and golden checks below when M8 is built in phase 4.** Fallback, from *What
this does not settle*: the next candidate CEL implementation in the listed order; if the cost limit
alone does not bound evaluation time, evaluation moves to a separate worker process that M9 kills at the
wall-clock limit. Phase 0, 2026-10-29; revised 2026-10-29 (fix round 1: number and text conversion, missing
fields, implementation candidates, preview and parse limits). Decided on paper, without a spike. One
condition (the Python implementation passing the conformance and golden checks, below) is confirmed
when M8 is built in phase 4.

## Question

Which language does a builder write in an edge mapping on the workflow canvas (6.8) — to pick a
field, rename, reshape, filter, compute a value or build a text from item fields — and how is it
evaluated so that it is safe inside a platform process and means the same thing everywhere?

Context from the design (6.8): data flows as a list of items, each a JSON object; each edge has a
mapping panel where the user picks fields from the last run's real output, renames, reshapes, "or
write[s] an expression". **M8 owns the expression language as a library (definition and evaluation)
in `oaf-kernel`; M9 calls it. Nobody else evaluates expressions.** M9 applies edge mappings in the
platform, not in the box — so the evaluator runs inside the orchestrator process, next to the
database credentials. Retries and resumption must be exact (ADR 0013), so the same expression on the
same item must give the same result on every attempt.

## Must satisfy

From design section 12, verbatim:

> Safe (no host access); readable for simple cases

And from 6.8, verbatim: "it must be safe to run (no access to the host) and readable to a
non-programmer for simple cases."

Read here as four checks: (1) an expression cannot reach files, network, processes, environment or
platform objects, and cannot run without bound; (2) the common cases — a field, a nested field, a
text built from fields, a comparison — read as plain words; (3) evaluation is deterministic; (4) one
implementation defines the semantics, so the preview a builder sees is the result a run produces.

## Options considered

| Option | Safety | Simple cases | Python implementation | Licence |
|---|---|---|---|---|
| **A. JSONata** | No host access by design, but user-defined functions and recursion make it Turing-complete; `$now()` and `$random()` are non-deterministic and would have to be removed | `customer.name`, `price * qty`, `"Hi " & name` — readable | The reference implementation is JavaScript. Python options are ports or bindings with a small user base; we are not confident any tracks the reference closely | MIT (reference) |
| **B. JMESPath** | Query-only, terminates | `customer.name` readable; filters need backtick literals (`` [?age > `30`] ``); no arithmetic or string building in the base spec | `jmespath` is mature (a long-standing AWS SDK dependency) | Apache-2.0 (spec and Python) |
| **C. Own `{{ item.field }}` template syntax with a safe evaluator** | As safe as we make it; every addition (arithmetic, conditionals, list functions) is new language design and new attack surface | Most readable for field picks | We write and maintain it | ours |
| **C′. Jinja2 sandboxed environment** | Python-specific sandbox with a history of published sandbox escapes; an escape here is code execution inside the orchestrator | Readable | Mature | BSD-3-Clause |
| **D. CEL (Common Expression Language)** | Designed for this: no I/O, no user-defined functions, no unbounded loops, guaranteed termination; cel-go adds static cost estimation (not part of the spec) | `item.customer.name`, `item.amount > 100`, `item.first + " " + item.last`, `has(item.vip) ? "VIP" : "standard"` — but no implicit conversions, so mixed numbers and number-in-text need M8's rules (Decision, points 4–5) | Three on PyPI (read 2026-10-29): `cel-python` (pure Python, used by Cloud Custodian; 0.5.0 released 2026-01-31; bundles `google-re2` since 0.4.0; also pulls in `lark`, `pendulum`, `jmespath`, `pyyaml`); `cel-expr-python` (0.1.3, repository `cel-expr/cel-python`, the CEL project's own Python runtime — young); `common-expression-language` (0.10.0, Python bindings to a Rust implementation) | Apache-2.0 (spec; `common-expression-language` by its PyPI classifier; `cel-python` and `cel-expr-python` reported Apache-2.0, not re-read from their licence files) |
| **E. JavaScript expressions** | Needs a JavaScript sandbox inside a platform process — the thing 6.5 forbids for extension code | Familiar to JavaScript users | n/a | n/a |

JMESPath is safe and mature but cannot do the reshaping the mapping panel exists for (arithmetic,
text building). JSONata can, but is Turing-complete, its semantics live in a JavaScript reference that
Python ports chase, and two non-deterministic built-ins would have to be cut. A home-grown language
(C) starts readable and then grows a parser, operators and a function library that we must secure
alone; Jinja's sandbox (C′) is ruled out because a breakout lands in the orchestrator. JavaScript (E)
reopens the in-platform sandbox question for no gain.

## Decision

**CEL is the expression language. Text fields use `{{ … }}` holes whose contents are CEL.**

1. **One language.** A mapping value is either a whole CEL expression or a text with `{{ … }}`
   holes, each hole a CEL expression (`"Order {{ item.id }} for {{ item.customer.name }}"`). There
   is no second template language: the braces are only delimiters.
2. **What the field picker writes is the readable form.** Picking a field writes
   `{{ item.customer.name }}`, which is both what the user reads and valid CEL. Most mappings never
   go beyond this.
3. **Variables in scope**, all plain data: `item` (the current item), `items` (only for "once for all
   items" nodes), `node.<name>` (earlier nodes' outputs in this run), `run` (id, workflow version,
   `started_at`, trigger data) and `vars` (workflow settings). **No `now()`**; the time is
   `run.started_at`, fixed for the run, so a retried step evaluates identically.
4. **Numbers.** CEL has no implicit conversions: in standard CEL `item.price * item.qty` fails when one
   is a double and the other an int, and so does `item.total / 2` on a double. M8 fixes this in two
   parts. (a) **JSON numbers enter CEL as doubles** (CEL's own mapping for JSON values), except
   integers outside ±2^53, which enter as `int` so they stay exact (in practice, numeric ids).
   (b) **M8's library adds mixed int/double overloads** for `+ - * / %` and the comparisons, returning
   double, so integer literals written by a builder (`item.qty * 2`, `item.amount > 100`) work against
   JSON numbers. A builder therefore never sees truncating integer division on item data. `int(x)` and
   `double(x)` remain for explicit conversion.
5. **Text holes always produce text.** A `{{ … }}` hole converts its value to text: strings as they
   are; numbers in plain notation, with an integral double shown without `.0` (`3`, not `3.0`);
   `true`/`false`; `null` as empty text; lists and maps as compact JSON. So
   `"Order {{ item.id }}"` works whether `id` is a number or a string. A mapping value that is one
   whole expression (no holes) keeps its CEL type. Standard CEL `"Order " + item.id` still fails on a
   number — holes are the readable path and the picker writes them.
6. **Missing fields are errors, and defaults are explicit.** Reading a field the item does not have is
   an error for that item (`field "vip" not found in item 3`), handled by the node's on-error choice
   (6.8) — never a silent null. A builder who expects a field to be absent says so, with `has(item.vip)`
   or CEL's **optional field selection**: `item.?vip.orValue("standard")`. `default(x, fallback)`
   cannot be an ordinary function, because CEL evaluates the missing field — and errors — before the
   function is called; if the chosen implementation supports custom macros, M8 adds
   `default(item.vip, "standard")` as a macro that rewrites to the optional form; otherwise the mapping
   panel offers "use a default when missing" and writes the optional form for the builder. **Support
   for optional field selection is a pass/fail item in the phase 4 check.**
7. **A small, versioned function library** added by M8 on top of standard CEL (text: `lower`,
   `upper`, `trim`, `split`, `join`; dates: parse and format; lists: standard CEL macros `map`,
   `filter`, `exists`, `all`; the number overloads of point 4). Each function is pure. Adding one is an
   `oaf-kernel` release; removing or changing one — **or changing the CEL implementation underneath** —
   is a change of the expression language version, recorded with each published workflow version so an
   old version keeps evaluating as it did (6.15, published versions pinned).
8. **A golden set fixes the semantics.** `oaf-kernel` keeps a fixed set of expressions, inputs and
   expected outputs (or expected errors), covering every point above: mixed int/double arithmetic,
   division, text holes over each JSON type, large integers, missing fields with and without
   `has`/optional/`default`, regular expressions, and each bound. Any implementation, and any upgrade
   of it, must produce exactly these results before it ships.
9. **Bounds.** At parse time: a maximum expression length and a maximum nesting depth, checked before
   the implementation's parser sees the text. At evaluation: a cost limit (the implementation's cost
   tracking where it has one, otherwise a step counter in M8's wrapper), a wall-clock limit, a cap on
   the size of any string or list built, and RE2-semantics regular expressions only (no backtracking
   engine). Exceeding a bound is an ordinary node error with a plain message.
10. **Preview goes through the API.** The UI does not evaluate expressions. The mapping panel sends
   the expression and a **reference** to the data — run, node, item index, or a pinned sample — not the
   data itself. The M8 endpoint checks that the caller may see that run or pinned sample (M1, tenant
   from the credential, 8.2), loads the item, runs the same library M9 uses under the same bounds, and
   returns the result (size-capped) or a positioned error. It is rate-limited per user and per tenant.
   The UI may highlight syntax and offer completion from the item's field names; it never computes a
   value. So there is exactly one evaluator — the one 6.8 says "nobody else" may duplicate.

## How the decision meets each clause

- **"Safe (no host access)."** CEL has no statements, no I/O, no imports, no attribute access to
  host objects and no user-defined functions; the only names in scope are the plain-data variables
  in point 3, built from JSON. The language terminates by construction (macros iterate finite lists),
  and point 9 bounds expression size, nesting, cost, time, output size and regular expressions,
  so a hostile expression is at worst a node error. The library is called with values, never with
  live platform objects.
- **"Readable for simple cases."** The simple cases are field references and text with field holes,
  which the picker writes for the user: `{{ item.customer.name }}`, and holes turn any value into
  text (point 5). Arithmetic and comparisons on item numbers work as a non-programmer expects (point
  4). A missing field says which field and which item (point 6). Errors carry a position and a
  translated plain message (8.2).
- **Deterministic (from 6.8 and ADR 0013).** No clock, randomness or I/O; time comes from
  `run.started_at`. The language version is pinned per published workflow version.
- **Same semantics wherever evaluated.** There is one evaluator, in `oaf-kernel`; preview calls it
  through the API (point 10); the golden set (point 8) pins its behaviour across implementations and
  upgrades.

## What this does not settle

- **Which CEL implementation `oaf-kernel` wraps.** Candidates, in order: `cel-python` (pure Python,
  most used, but the heaviest dependency set), `common-expression-language` (Rust bindings) and
  `cel-expr-python` (the CEL project's runtime, still 0.1.x). Phase 4 runs, against each candidate in
  turn until one passes: the CEL spec's conformance tests; the golden set (point 8), including the
  mixed-type and text-hole cases; support for optional field selection and for registering the number
  overloads (and, if possible, a custom macro); enforcement of a cost limit and RE2; and evaluation time
  on a 10 MB item. The language decision stands whichever passes. **This is a condition, not an
  assumption.**
- **Enforcing the wall-clock limit.** An in-process evaluator cannot be pre-empted mid-call. If the
  cost limit alone does not bound time in the measurement above, the **last resort** is to evaluate in
  a separate worker process that M9 kills hard (SIGKILL) at the wall-clock limit, reusing a pool of
  such workers to keep latency down. That costs a process hop per evaluation and is decided with the
  measurement.
- The exact function library and its Spanish names (if any) — M8's phase 4 design.
- Whether "set fields" and "map/transform" nodes are thin wrappers over a mapping or separate node
  kinds — M8.
- Expressions in places other than edge mappings (if/switch conditions, filter nodes) use the same
  language; their UI is not designed here.

## Consequences

- **`oaf-kernel`:** gains the expression library (parse, check, evaluate, language version), owned by
  M8, with its conformance, golden-set and bounds tests. It takes one runtime dependency (the CEL
  implementation) and that implementation's own dependencies.
- **`oaf-orchestrator` (M9):** calls the library to apply edge mappings and branch conditions; never
  evaluates any other way.
- **`oaf-api` (M8):** exposes a preview/check endpoint (by reference, permission-checked,
  rate-limited, bounded) used by the mapping panel and the meta assistant (M15), so assistant-built
  workflows are checked by the same evaluator.
- **`oaf-ui` (M8's canvas screens):** syntax highlighting and completion only; no evaluator in the
  browser. A preview needs a round trip; the panel debounces it.
- **Workflow versions** record the expression language version they were published with.
- A future template importer should translate simple `{{ $json.x }}` references and flags the rest.

<!-- {% endraw %} -->
