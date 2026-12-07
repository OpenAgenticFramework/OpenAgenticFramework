# ADR NNNN — <the decision, in a few words> (<owning module(s)>)

Copy this file to `NNNN-<short-name>.md`, keep every section, and delete these instructions. An ADR
whose "How the decision meets each clause" section is missing or incomplete is not done.

## Status

One of: **Proposed; to be accepted with the architecture document** (the form for every paper and
spike ADR in phase 0), **Accepted** (approved), **Accepted, conditional on …** (name each condition and who checks
it), **Needs a spike** (a clause cannot be shown met on paper; say which, and move it to the spike
list), **Superseded by ADR NNNN**.

Add the date, and for a spike ADR the evidence: the spike directory and the output files quoted.

## Question

The question in one or two sentences, then the context from the design that shapes the answer: the
design sections it rests on (by number), the decisions already made that it must fit (other ADRs, by
number), and anything a reader needs to judge the options. No options and no answer here.

## Must satisfy

The line for this question from design section 12, **verbatim**, as a quotation:

> <the exact text of the "Must satisfy" cell>

If section 12 has no row for this question, title the section **Design constraints** instead and quote
the design lines that bind the answer, each verbatim and with its section number. If a phase plan or
brief gives a measurable form of the clause, quote that too and say where it comes from.

## Options considered

Each option as a short paragraph or a row in a table, with:

- what it is, and the versions looked at;
- **the licence of each dependency it brings** (and whether it is compatible with the platform's
  Apache-2.0);
- **maintenance health** as far as it is known: who maintains it, how active, any change in licence
  or distribution;
- the real trade-offs against the clauses above, including what it adds to `docker compose up`.

Say plainly when a fact was not verified. Where an earlier product already solved the problem, say whether
its approach was reviewed and whether it is carried in; if it was not reviewed, say so rather than
guess.

## Decision

The choice, stated first in one bold sentence, then the rules that make it concrete, numbered so
other ADRs and contracts can cite them ("ADR 0006, rule 3").

## How the decision meets each clause

A table: each clause of the must-satisfy line (and each binding design constraint), how the decision
meets it, and the evidence (a measurement, a rule above, or "design — not measured"). A clause that
cannot be met here changes the Status to **Needs a spike**.

| Clause | How | Evidence |
|---|---|---|
| … | … | … |

## What this does not settle

The questions this ADR deliberately leaves open, each with the module, ADR or phase that owns it.
Include anything assumed but not verified, and anything measured only in part.

## Consequences

What each affected module (M1–M18) and repository (`oaf-…`) must now build, change or test because of
this decision, and what it costs: extra services, dependencies, operational work, performance.
