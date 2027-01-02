# Contract consistency checks

Two scripts over `docs/architecture/contracts/` and the walkthrough that cites it
(`docs/overview/README.md`, sections 5 and 6), written during phase 0 and kept here so phase 1's CI
can run them (Ruling (2026-10-29) L62; the walkthrough check is P1-43).

| Script | What it does |
|---|---|
| `check_contracts.py` | Eleven checks: no `(expected)` name; every `Mxx.op` resolves to an operation its owner defines; every consumed event is emitted and its curated payload fields exist; every tenant-naming operation is on the 14-entry allowlist; the amendment lists are numbered and cited; every definer named is in list A with an owner role; every list A definer is defined in its semantic owner's contract, and every `oaf.*` one has a row in M01 section 2's `oaf` table; and (new in P1-43) the walkthrough's sequence diagrams name only operations that exist, every arrow names at least one, and no line of one carries a `;`, which would stop the diagram rendering; (new in OpenAgenticFramework#170) every contract that declares an identity-refusal mapping agrees with it in both of the tables that repeat it; every secondary read an on-behalf-of run is widened to is named, bound and admitted (OpenAgenticFramework#357); and (new in glue#57) no contract the module map calls **full** still calls itself draft or provisional, every full contract declares its kind at all, and no label line in a full contract's body marks a part of it draft. Prints one count line per check and `FAIL [...]` per problem; exits 1 on any problem. |
| `check_user_help.py` | The user help (P3-16): every page of `docs/user` in `en` and `es` with its "what you can do here" and limits sections; every relative link and heading anchor in `docs/user` and `docs/help` resolves; the platform's internal word for a workspace never appears; and every help topic has its `docs/help/<topic>.md` linking its pages in both languages. With `--ui <oaf-ui checkout>` it also reads `src/shell/help.ts` and `src/shell/nav.ts`: the screens' help links still point at `docs/help`, and every navigation id and literal `helpUrl("...")` topic is covered or listed as deferred. Its negative controls are in `tests/test_user_help_check.py`. |
| `plant_faults.py` | Copies the directory and the walkthrough once per known fault (50), plants it, runs `check_contracts.py` on the copies and counts the fault caught only when the check it targets reports it (`FAIL [<check>]`, from its `EXPECT` table). Defaults to `docs/architecture/contracts` and the walkthrough beside it. Exits 1 if any fault is missed. A check that misses a planted fault is broken, not passing. |

Run them from the repository root (`check_user_help.py` covers the user help, P3-16):

```bash
python3 -I scripts/contracts/check_contracts.py docs/architecture/contracts
python3 -I scripts/contracts/plant_faults.py docs/architecture/contracts
python3 -I scripts/contracts/check_user_help.py [--ui ../oaf-ui]
```

Expected on this branch: every count line ends in `0` problems, and `planted faults: 50 of 50 caught`.

**The walkthrough check** (check 8) reads `docs/overview/README.md`, which is not inside the contracts
directory: the path is the second argument, and defaults to `<contracts-dir>/../../overview/README.md`.
A missing file is a `FAIL`, never a skip, and the check also fails when it reads fewer sequence
diagrams or arrows than the floors in the script — so a walkthrough that was moved, truncated or not
parsed cannot pass as a walkthrough with nothing wrong in it. It covers every mermaid
`sequenceDiagram` in that file; a new sequence is checked the moment its diagram is added, and when
P5-0 adds sequence 3 the floors only need raising.

It also refuses a `;` anywhere in a sequence diagram. mermaid lexes one as the end of the statement,
so the text after it is read as a new statement and **the whole diagram fails to render** — while
every operation name in it is still correct, which is exactly what a name check cannot see. Rewrite
the sentence, or write the semicolon as `#59;`. Only sequence diagrams are affected: a flowchart may
separate statements with `;` and is left alone.

**The identity-refusal check** (check 9) reads, from every contract that has a
`### Identity refusals` subsection, the one table that maps each operation to the **single** error code
it answers for both "no such object exists" and "the object is not the caller's", and asserts that the
two places repeating that mapping in the same file — section 2's operation table and section 3's HTTP
table — name that code and **no second** one of the declared identity-refusal codes.

The difference between two of them is the whole defect: a caller that can tell `tenant.not_found`/404
from `tenant.not_parent`/403 enumerates ids it may not see, through an operation it is allowed to call.
That was reachable on `oaf-api#123`, and the contract neither asked for it nor forbade it, because **a
list of error codes is a vocabulary and the oracle lives in the mapping** — which the contract did not
state, so there was nothing for a check to read. This check therefore reads a declared mapping, not a
set of codes, and it refuses an Errors cell that names two of them rather than trying to infer which
input produces which.

Three things make it a sweep rather than a patch of the two rows that were reported. It resolves an
Errors cell written as `same` to the row above, because the HTTP tables write the repeat and a check
that read `same` as naming nothing would pass every such row. It fails on any row in either table that
answers an identity-refusal code and appears in **neither** the mapping table nor the subsection's
`**Not an identity refusal:**` paragraph — so the next operation that can refuse both ways cannot be
added without choosing its code. And it carries floors (mapping tables, rows, declared cells read): a
renamed heading, a moved table or a deleted row fails the check instead of letting every remaining row
pass on an empty answer sheet, which is how a check whose failure mode is silence stops checking.
Raising the floors is the whole cost of adding a row.

It also refuses the shapes that would let a row slip past it unread. An exempt row skips the mapping,
never the one-code rule: it fails if it names two identity-refusal codes. A code written without
backticks still counts, and is reported. A second row for one operation, a row whose key is not
backticked, a second table under either table's header, or a second mapping table each fail, because
each would otherwise hide a row from every other assertion. And the status beside each mapped code
must be the one section 5 gives that code.

**The contract-kind check** (check 11, glue#57) reads the module map's Kind column, and for every
module it calls **full** also that contract's own `Status`, `Kind` and `Owning phase` header rows, its
headings, and any parenthesis naming something provisional. A kind cell that says full *and* draft
fails on its own: there is no such kind, and M12 carried "full for phase 1, draft for phase 5" from
phase 0 to phase 5 while every other check passed the file, because the others read names and none of
them asks whether the text behind a name was ever written.

**Check 7 compares signatures wherever they are written** (glue#57). Three review rounds found the
same defect three times — list A against M01's table, then list A against the dependency index,
then M01's own first declaration against a later one — and the first two were patched as separate
pairwise comparisons. They are one rule, and it is now written once: a definer has one signature,
and every place that spells it out must spell out the same one. That covers the places nobody has
thought of, which is what the pairwise versions kept failing to do.

Two things make it usable, and one of them took four attempts.

Only **type** signatures count, because the contracts also write call sites like
`delete_buyer_tenant(buyer_id)`: measured over the corpus, comparing those too reports 42 names
instead of 3, every one of them prose.

An empty argument list is read **by the table it is written in**. In prose
`create_file_key_for_link()` abbreviates the function, not a claim that it takes none, and reading
it as a claim made it contradict the three-argument form it stands for. But zero-argument definers
are real here, so ignoring `()` everywhere leaves their arity unguarded both ways: a real `foo()`
corrupted to `foo(uuid)` loses its correct declarations from the comparison, and an authoritative
`foo(uuid, text)` degraded to `foo()` disappears. So `()` is a claim of no arguments in the first
cell of a `Function` table and in the function cell of a numbered list A row, and shorthand
everywhere else. Position in the row is not the signal: measured, first cells holding a bare `()`
sit under a `Function` header 37 times and under `Call` or `Operation` 13 times, and those 13 are
usage tables naming a definer the module calls. None of those 13 has a typed declaration elsewhere,
so narrowing to declaring tables fixes no disagreement that exists today; it is a latent hazard with
a control in `tests/test_signature_check.py`, and it is recorded that way rather than as a bug fix.
A declaration written only in a heading or a bullet is shorthand by this rule and its arity goes
unchecked; none is written that way, and check 6 still requires the definer itself.

**A name spelt more than one way is authorised as DATA, in README's "Declared definer signature
sets", and this check never reads prose to decide it.** That is the fourth attempt, and the first
three are worth recording because each looked right and each was defeated by a different way of
writing English:

1. overloads read **per line** -- could not see an overload declared four places apart, and hid a
   disagreement written on one line
2. **two numbered list A entries** both existing -- a stale row left behind by an un-propagated
   amendment is indistinguishable from a deliberate second form, which converts the very defect the
   check exists to find into an exemption
3. an explicit **"overload of `X`" clause** -- satisfied by a row reading "no longer an overload of
   `X`", because a substring cannot see the negation in front of it

The pattern is the lesson. Prose is written by people who are not thinking about this parser, so
inferring intent from it kept losing, and the third patch was the signal to replace the mechanism
rather than write a fourth reading. Line placement, list A membership and phrasing now have no
authority to grant the exemption. The declaration names the **exact set** of typed signatures, each
optionally marked `(superseded)`, and the checker compares that set with what the corpus spells:
several spellings with no declaration fails, a set that does not match fails, and a declaration for
a name the corpus no longer spells two ways fails as stale. The comparison is per signature rather
than per line, so two conflicting signatures on one line are still two conflicting signatures;
measured, dropping the per-line reading surfaced `oaf.mint_api_key` and `oaf.mint_session`, and
reading those lines showed both are supersessions rather than overloads, which is why the list marks
liveness and not only membership.

**Its honest limit**, which belongs here and not buried: a human can authorise a signature that is
in fact stale, and a reference to the wrong form of a genuinely overloaded function passes while
that form is authorised. This enforces consistency with declared intent; which functions really
exist is settled by the migrations, not by Markdown. That is why the unit is the exact set and not a
name-level "this name is overloaded", which would excuse every future misspelling of that name.

Each rule is planted from the side that has to **fail**: an unauthorised second signature, prose
claiming and then denying an overload, a third form outside the authorised set, the declaration
deleted, a declaration authorising a signature written nowhere, and arity corrupted in both
directions. Every signature fault names the function it mutated in its expected diagnostic, so an
unrelated disagreement cannot satisfy it. The side that has to stay **quiet** cannot be planted,
because every fault `plant_faults.py` plants has to be caught, so it is asserted in
`tests/test_signature_check.py` beside the failure that bounds it. That file also keeps all three
defeated readings as regression tests, since the rule they defeated is what a future change is most
likely to drift back towards.

**What the signature rule does not cover.** A bare `()` outside a declaring cell asserts nothing, so
a function written only that way has no arity guard from this rule.
Every definer is still covered by check 6, which fails if its list A row goes, and by check 7, which
fails if its owner's contract stops naming it; what is not covered is the arity alone.

**What this rule does not cover**, because it was asked and is worth recording: the same family of
defect also appears in *enumerated sets*, such as A92's list of admitted event-job consumers, which
M01's table and list A both describe. There is no cheap general form for that one. Measured, exactly
**two** rows in the corpus have either side naming a module token and only **one** has both sides
enumerating, so a comparison rule would check a population of one and report the other as a
disagreement because one side enumerates and the other says "a fixed set, which gains `m12`". The
convention it would need — every such row enumerating in full — is a writing rule imposed on two
hundred rows to catch one. Fixed by hand, and named here so the next one is not patched silently.

Four things check 11 does that are easy to leave out, and each is a hole a review found in the first
draft of it. It rejects a full contract that declares **no** Status, Kind or Owning phase row at all,
not only one that declares the wrong thing: a rule that fires on a bad row and not a missing one
makes deleting the row the cheapest way to pass. Its floors count **distinct** modules, because on a
row count a duplicated row hides a module that went missing. And the three faults that test it name
the message they expect, not just the `kind` tag, because every one of them could also trip a floor,
and a planted fault caught by the wrong rule is a control that passes while the thing it guards is
broken.

It reads declarations and headings and **never prose**, which is the whole design of it. "Draft" is a
domain word in this repo — an agent's draft, a workflow's draft — and a word scan over M06, M08 and
M15 would report dozens of them. A check that cannot be trusted on those files is a check somebody
turns off.

When a contract edit moves an anchor a planted fault relies on, `plant_faults.py` stops with
`anchor missing`: update the anchor in its `faults` table rather than deleting the fault. When a
contract starts naming something in more places than it used to, widen the fault to `ALL` instead:
a fault that is planted and not caught reads exactly like a check that works (the
`owner-def-module` fault, glue#42).

An `EXPECT` entry may be `"<tag>"` or `("<tag>", "<substring>")`; the pair form requires the reported
line to contain that substring, for a fault the target check could report for more than one reason.
A fault's `old` and `new` may also be equal-length tuples, for a hole that only opens when more than
one line goes: `kind-no-declaration` has to remove two header rows, because removing one leaves the
other declaring the kind.
