# Mnn — <module name>

Copy this file to `Mnn-<name>.md` (two-digit number), keep every section in this order, and delete
these instructions. A contract is what lets a team build one module as a silo without reading another
module's code: if a builder of a calling module would have to ask what something means, the contract
is not done. Follow [`../rules.md`](../rules.md) exactly; this template does not repeat it.

A **full** contract has every section in full. A **draft** contract (modules first built in phases
4–5: M8, M14, and the later parts of M12 and M15; design 8) has every section, may list operations
without full request and response detail, and still names **every edge to another module**.

## Header

| | |
|---|---|
| **Module** | Mnn <name> (`area:<label>`, design 8.4) |
| **Status** | Full / Draft (phase 0, YYYY-MM-DD) |
| **Repository** | `oaf-…` (design 8.5); the contract itself lives in `oaf-kernel` |
| **Owning phase** | the phase that first builds it (design 8.1) |
| **Design sections** | 6.x, … |
| **ADRs implemented** | NNNN (what part), … |
| **Database schema** | `mnn_<name>` (ADR 0010 point 2) |
| **Rulings that bind this module** | every phase 0 ruling this contract cites, in ID order (`L…` the ledger, `R…` the contract round, `T…` the architecture document's fix round); their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7 |

**Depends on** — every operation this module calls on another module, one per line, as
`Mxx.operation_name` (internal operation) or `Mxx.operationId` (public endpoint), with what it is used
for. Every name must exist in the owner's contract, which is where an operation is defined once; if
the owner lacks it, add it there (internal interface and a contract test) rather than guessing. A name
written before the owner's contract exists may be marked **`(expected)`** while drafting; no marker may
remain once the set is cross-checked (see [`README.md`](README.md)).

- `M01.authorize` — every permission check.
- `M13.record_audit` — every change.
- `Mxx.some_operation` — why it is needed.

**Handed to** (optional) — a rule from this module's design section that belongs to another module,
named here so it is not dropped: "<rule> → Mxx, because …".

## 1. Owns

Tables and storage, by name, in the module's own schema (ADR 0010). For each table: its key (composite
`(tenant_id, id)` for tenant tables, ADR 0014), whether it is under tenant RLS, and anything a
reviewer must know (a definer function that writes it, an `ON DELETE RESTRICT` inside the module,
installation scope with no `tenant_id`). Name any object store prefix, file, volume or in-memory
cache. **Nothing another module owns appears here**; a dependency that must block deletion is modelled
inside the owning module (rules 13).

## 2. Internal interface

Python `Protocol` classes, async where there is I/O, using kernel types (`TenantContext`, `Actor`,
`ApiError`, `Page[T]`, `PageParams`, `Event`, `AuditEntry`). One docstring line per operation. **No
tenant parameter**: the tenant comes from the `TenantContext` and the database derives it (ADR 0014).

For each operation, a table row (or a line under it) gives what ADR 0020 point 2 requires:

| Operation | Callers (service identities) | Credential kinds accepted | Idempotency key | Errors |
|---|---|---|---|---|
| `do_thing` | `oaf-api` (in-process), `oaf-orchestrator` | `session`, `api_key`, `run` | yes (mutating) | `thing.not_found` |

Operations with no tenant (health, installation settings) are declared with **no** credential kind and
say so. List every `oaf.*` definer function the module adds or calls, by full signature, with the role
that may execute it.

## 3. Public API

One row per endpoint. Paths are `/v1/…` (rules 17). List endpoints take `limit` and `cursor` and
return `Page[T]` (rules 9).

| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |
|---|---|---|---|---|---|---|

No path parameter, query parameter or body field may name a tenant (rules 1; `buyer_id`,
`workspace_id` and any `*tenant*` name count) unless its `operationId` is on the explicit allowlist in
[`README.md`](README.md) (ruling R9); a new entry is added there, never passed because of a parameter's
name. Ids at the boundary are
`<prefix>_<hex>` and are checked with `parse_id` (rules 7); name each prefix this module mints.

## 4. Events

**Emitted** — `type` (`<module>.<noun>.<past_verb>`, rules 4), when it is emitted (inside the same
transaction as the change it describes, ADR 0015), and its `payload` fields with types.

**Consumed** — `type`, the emitting module, and what this module does on receipt.

## 5. Errors

Every code this module raises, as `<module_noun>.<reason>`, with HTTP status and its `en` and `es`
message (the messages go into the catalogues with the module's code; rules 5, 11). Kernel codes the
module raises without redefining (`auth.forbidden`, `request.validation`, …) are listed by name only.

| Code | Status | en | es |
|---|---|---|---|

## 6. The fake

How the in-memory fake behaves (design 8 point 3): what state it keeps, how it derives the tenant from
a `TenantContext`, what it returns for each operation, its clock, and **which errors it can be told to
raise** (by operation and code) so a caller can test its error paths. The fake ships in `oaf-kernel`
before the real module.

## 7. Contract tests

The list of test names (`test_<behaviour>`) that run against the fake, the in-process real module and
(for operations on the internal listener) the HTTP adapter (ADR 0020). One line each: what it proves.

## 8. Phase

What of this contract each phase delivers (design 9), so a phase plan can point at lines here.

## Open questions

Anything the design and the ADRs do not settle. State no behaviour they do not support; put it here
instead, with the options and who decides.

## Amendments

Everything this contract introduces that an ADR, design section 6.3 or the kernel does not yet say
(ruling R17): every new definer function by full signature, every new database role or `oaf` table,
every change to design 6.3's list and every ADR or kernel change, each pointing to its entry in the
README's *Amendments for Task 12* (A, B or C) by number. Task 12 consolidates them.
