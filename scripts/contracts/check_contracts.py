# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Consistency checks for docs/architecture/contracts.
Usage: python3 -I check_contracts.py <contracts-dir> [walkthrough.md]
The walkthrough defaults to <contracts-dir>/../../overview/README.md; check 8 reads it and FAILS when
it is not there, so the check cannot be skipped by leaving the argument off.
Exits non-zero and prints each failure. Each check prints its own count line."""
import re, sys, pathlib, collections

D = pathlib.Path(sys.argv[1])
W = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else D.parent.parent / "overview" / "README.md"
FILES = {f.name[:3]: f.read_text() for f in sorted(D.glob("M[0-9][0-9]-*.md"))}
README = (D / "README.md").read_text()
fails = collections.defaultdict(list)

def section(text, start_pat, end_pat=r"^## "):
    m = re.search(start_pat, text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    e = re.search(end_pat, rest, re.M)
    return rest[: e.start()] if e else rest

# ---- 1. no (expected)
for k, t in FILES.items():
    for i, line in enumerate(t.splitlines(), 1):
        if "(expected)" in line:
            fails["expected"].append(f"{k}:{i}")

# ---- 2. every Mxx.op resolves
names = {}
for k, t in FILES.items():
    s = set(re.findall(r"(?:async\s+)?def\s+(\w+)\s*\(", t))
    s |= set(re.findall(r"class\s+(\w+)", t))
    # operationIds: backticked camelCase in table rows that contain a /v1 path
    for line in t.splitlines():
        if line.startswith("|") and "/v1" in line:
            s |= set(re.findall(r"`([a-z]\w*)`", line))
        if line.startswith("|"):
            # internal operation names in the first column of operation tables
            first = line.split("|")[1] if line.count("|") > 2 else ""
            s |= set(re.findall(r"`(\w+)`", first))
    # model / type names like `ApprovalView(` or `RunScope.providers`
    s |= set(re.findall(r"`([A-Z]\w+)\(", t))
    # kernel protocols a module supplies, named as "`X` (kernel protocol"
    s |= set(re.findall(r"`(\w+)` \(kernel protocol", t))
    names[k] = s
ref_re = re.compile(r"\bM(\d\d)\.([A-Za-z_]\w*)")
for src, t in list(FILES.items()) + [("README", README)]:
    for i, line in enumerate(t.splitlines(), 1):
        for mod, op in ref_re.findall(line):
            key = f"M{mod}"
            if key not in names:
                fails["mref"].append(f"{src}:{i} M{mod}.{op} (no such module)")
            elif op not in names[key]:
                fails["mref"].append(f"{src}:{i} M{mod}.{op}")
# README index rows: "| Mxx | M01: `a`, `b`; M03: ..." resolve the bare names too
idx = section(README, r"^## Cross-module operation index")
for line in idx.splitlines():
    m = re.match(r"\| (M\d\d)[^|]*\| (.*) \|$", line)
    if not m:
        continue
    for part in re.split(r";\s*", m.group(2)):
        pm = re.match(r"(M\d\d)(?: and M\d\d)?:\s*(.*)", part.strip())
        if not pm:
            continue
        callee = pm.group(1)
        body = re.sub(r"\([^()]*\)", "", pm.group(2))   # drop parenthetical notes
        for op in re.findall(r"`([A-Za-z_][\w.]*)`", body):
            base = op.split(".")[0]
            if base not in names.get(callee, set()):
                fails["mref"].append(f"README index {m.group(1)} -> {callee}.{op}")

# ---- 3. consumed events emitted with matching payload
PREFIX = {"identity": "M01", "tenancy": "M02", "vault": "M03", "provider": "M04", "tools": "M05",
          "agents": "M06", "workflows": "M08", "run": "M09", "runner": "M10", "trigger": "M11",
          "observability": "M13", "templates": "M14", "assistant": "M15", "file": "M18"}
ev_re = re.compile(r"`((%s)\.[a-z_]+\.[a-z_]+)`" % "|".join(PREFIX))
emitted = {}
for k, t in FILES.items():
    ev = section(t, r"^## 4\. Events")
    emitted[k] = set(m[0] for m in ev_re.findall(ev))
    # slash forms `a.b.c` / `.d` and `a.b.c` / `a.b.d`
    for base, tail in re.findall(r"`((?:%s)\.[a-z_]+)\.[a-z_]+` / `\.([a-z_]+)`" % "|".join(PREFIX), ev):
        emitted[k].add(f"{base}.{tail}")
consumed_n = 0
for k, t in FILES.items():
    ev = section(t, r"^## 4\. Events")
    cons = section(ev, r"(?i)^#*\s*\**consumed", r"^## |^### (?!Consumed)|^\*\*Credential")
    if not cons:
        cons = section(ev, r"(?i)\*\*Consumed", r"^## ")
    for typ, pre in ev_re.findall(cons):
        owner = PREFIX[pre]
        if owner == k:
            continue
        consumed_n += 1
        if typ not in emitted.get(owner, set()):
            fails["events"].append(f"{k} consumes {typ}, not emitted by {owner}")
# payload fields consumers read (curated: field named in a consumer's text)
PAYLOAD = [("vault.secret.changed", "what"), ("vault.secret.deleted", "secret_id"),
           ("run.run.failed", "definition"), ("tenancy.tenant.deleted", "by"),
           ("tenancy.tenant.suspended", "by"), ("tools.connection.needs_attention", "connection_id"),
           ("file.tenant_purge.stalled", "attempts"), ("identity.broker_token.revoked", "run_id"),
           ("identity.api_key.revoked", "api_key_id"), ("trigger.watcher.stopped", "trigger_id"),
           ("provider.spend_limit.passed", None), ("vault.secret.mint_failed", "connection_id")]
for typ, field in PAYLOAD:
    owner = PREFIX[typ.split(".")[0]]
    ev = section(FILES[owner], r"^## 4\. Events")
    row = [l for l in ev.splitlines() if f"`{typ}`" in l]
    if not row:
        fails["payload"].append(f"{typ}: no emitter row in {owner}")
    elif field and not re.search(rf"\b{field}\b", (row[0].split("|")[2] if row[0].count("|") >= 3 else row[0]).split("—")[0]):
        fails["payload"].append(f"{typ}: field {field} not in {owner}'s payload")

# ---- 4. tenant-naming operationIds on the README allowlist
al = section(README, r"^## Tenant-naming operationId allowlist")
allow = set(re.findall(r"^\| `(\w+)` \| M\d\d", al, re.M))
tn_re = re.compile(r"\{buyer_id\}|\{workspace_id\}|\{tenant_id\}|admitted_tenants|tenants\[\]|tenants: \[ten_|\btenant_ids?\b")
checked = 0
for k, t in FILES.items():
    api = section(t, r"^## 3\. Public API")
    for line in api.splitlines():
        if not line.startswith("|") or "/v1" not in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        ops = [o for o in re.findall(r"`([a-z]+[A-Z]\w*)`", line)]
        req_part = " ".join(cells[:4])   # method, path, operationId, request
        if tn_re.search(req_part):
            checked += 1
            for op in ops[:1]:
                if op not in allow:
                    fails["allowlist"].append(f"{k}: {op} names a tenant, not allow-listed")
for op in allow:
    if not any(re.search(rf"`{op}`", t) for t in FILES.values()):
        fails["allowlist"].append(f"allowlist names {op}, defined in no contract")
hdr = re.search(r"take the (\w+)-entry allowlist", README)
words = {"twelve": 12, "thirteen": 13, "fourteen": 14}
if hdr and words.get(hdr.group(1)) != len(allow):
    fails["allowlist"].append(f"C24 says {hdr.group(1)}, list has {len(allow)}")

# ---- 5. README amendments list vs every Amendments section
def entries(letter):
    sec = section(README, rf"^### {letter}\. ", r"^### |^## |^\*\*Totals")
    if letter == "B":
        return [int(n) for n in re.findall(r"^(\d+)\. ", sec, re.M)], sec
    return [int(n) for n in re.findall(r"^\| (\d+) \|", sec, re.M)], sec
for L in "ABC":
    nums, sec = entries(L)
    if nums != list(range(1, len(nums) + 1)):
        fails["amend"].append(f"{L} not numbered 1..n: {nums[:5]}..")
    h = re.search(rf"^### {L}\. .*\((\d+)\)", README, re.M)
    if not h or int(h.group(1)) != len(nums):
        fails["amend"].append(f"{L} header count {h.group(1) if h else None} != {len(nums)}")
tot = re.search(r"\*\*Totals:\*\* (\d+) numbered definer entries.*?; 3\s+design.*?; (\d+) ADR", README, re.S)
nA, nC = len(entries("A")[0]), len(entries("C")[0])
if not tot or int(tot.group(1)) != nA or int(tot.group(2)) != nC:
    fails["amend"].append(f"Totals line disagrees with A={nA}, C={nC}")
cited = collections.defaultdict(set)
for k, t in FILES.items():
    am = section(t, r"^## Amendments")
    last = None
    if not am:
        fails["amend"].append(f"{k}: no Amendments section")
        continue
    for line in am.splitlines():
        m = re.match(r"- \*\*([ABC]):\*\*(.*)", line.strip())
        cur = m.group(1) if m else None
        if m:
            body = m.group(2)
        else:
            body = line
            cur = last
        last = cur
        if not cur:
            continue
        for a, b in re.findall(r"\b%s(\d+)(?:[–-]%s?(\d+))?" % (cur, cur), body):
            lo = int(a); hi = int(b) if b else lo
            for n in range(lo, hi + 1):
                cited[cur].add(n)
                if n > len(entries(cur)[0]):
                    fails["amend"].append(f"{k} cites {cur}{n}, README has {len(entries(cur)[0])}")
    last = None
for L in "BC":
    for n in entries(L)[0]:
        if n not in cited[L]:
            fails["amend"].append(f"{L}{n} cited by no contract")
for n in entries("A")[0]:
    if n not in cited["A"]:
        fails["amend"].append(f"A{n} cited by no contract")

# ---- 6. every definer named is in README A (and new ones name an owner/executable role)
asec = entries("A")[1]
purge_note = section(README, r"^Plus \*\*one `<schema>\.purge_tenant_rows", r"^Grant changes")
def_re = re.compile(r"`((?:oaf|m\d\d_[a-z]+)\.[a-z_]+)\(")
FAMILY = {"purge_tenant_rows", "read_outbox", "enqueue_event_job", "read_run_events", "on_tenant_lifecycle"}
named = set()
for t in list(FILES.values()):
    named |= set(def_re.findall(t))
for d in sorted(named):
    fn = d.split(".")[1]
    if f"`{d}(" in asec:
        continue
    if fn in FAMILY and (f"`<schema>.{fn}(" in asec or f"{fn}" in purge_note):
        continue
    # ADR-pending ones listed as already pending
    if d in {"oaf.current_tenant", "oaf.current_installations", "oaf.current_credential_kind",
             "oaf.mint_session", "oaf.mint_api_key", "oaf.enqueue_job", "oaf.dequeue_job",
             "oaf.mint_delegation", "oaf.buyer_health", "oaf.read_installation_secret",
             "oaf.enqueue_sweep_jobs", "oaf.enqueue_tenant_purge", "oaf.claim_tenant_purge",
             "oaf.complete_tenant_purge"}:
        continue
    fails["definers"].append(f"{d} not in README A")
NEW = [106, 107, 108, 3, 22, 39, 76, 77, 78, 80, 84, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104, 105, *range(111, 123)]
for n in NEW:
    row = [l for l in asec.splitlines() if l.startswith(f"| {n} |")]
    if not row or not re.search(r"own(?:er|ed)|executable", row[0]):
        fails["definers"].append(f"A{n}: no owner role or grant stated")

# ---- 7. every README A definer is defined by its semantic owner: named (schema-qualified, or as
#         `name(` under a schema heading) in the owner's own contract outside its Amendments note;
#         and every oaf.* one is also in M01 section 2's oaf table (Task 12)
# A definer's SIGNATURE, wherever it is written down. Three rounds of review found the same defect
# three times -- list A against M01's table, then list A against the dependency index, then M01's
# own first declaration against its later one -- and each was patched as its own comparison. They
# are one rule: a definer has one signature, and every place that spells it out must spell out the
# same one. That covers the two locations nobody has thought of yet, which the pairwise versions
# could not.
#
# Only TYPE signatures count. The contracts also write call sites, `delete_buyer_tenant(buyer_id)`
# and `dequeue_event_job('m12')`, which are illustrations and not declarations; measured over the
# corpus, comparing those too reports 42 names instead of 3, all of them prose.
#
# Whether a name may be spelt more than one way is settled below, by the authorised sets, and not
# by where the signatures sit. Two earlier readings lived here -- one line's signatures are one
# claim, then two list A entries are an overload -- and both are gone; the rule near `Declared
# definer signature sets` says why neither separated a deliberate overload from a stale spelling.
SIG_RE = re.compile(r"`((?:oaf|m\d\d_[a-z]+)\.[a-z_]+\([^)]*\))`")
SQL_TYPE = re.compile(r"^(?:uuid|text|int|integer|bigint|smallint|boolean|bool|jsonb|json|bytea|"
                      r"timestamptz|timestamp|numeric|inet|date|interval)(?:\[\])?$", re.I)
def type_sig(sig: str, *, zero_arg_ok: bool = False) -> str | None:
    """The signature as types, or None if this is a call site rather than a declaration.

    `foo()` names no types, so on its own it asserts nothing: in prose this corpus writes it as
    shorthand for the function, which is what made `create_file_key_for_link()` contradict the
    three-argument form it abbreviates. But zero-argument definers are real here, so ignoring it
    everywhere leaves their arity unguarded. `zero_arg_ok` is passed only for the cells where a
    contract DECLARES a function rather than mentioning it (see `declaring_cells`), and there
    `foo()` is read as the claim of no arguments that it is."""
    name, args = sig.split("(", 1)
    parts = [x.strip() for x in args.rstrip(")").split(",") if x.strip()]
    if not parts:
        return f"{name}()" if zero_arg_ok else None
    out = []
    for a in parts:
        t = a.split()[-1] if len(a.split()) > 1 else a   # drop p_-style parameter names
        if not SQL_TYPE.match(t):
            return None
        out.append(t.lower().replace("integer", "int"))
    return f"{name}({', '.join(out)})"

# PostgreSQL overloads two forms of one name on purpose: `oaf.check_setup_token(text)` and
# `(text, text)` are both live. Which names may be spelt more than one way is authorised as data
# further down, and nothing here infers it.

body = {k: re.split(r"^## Amendments", t, flags=re.M)[0] for k, t in FILES.items()}
m01_tab = section(FILES["M01"], r"^### Definer functions in `oaf`", r"^## |^### ")
m01_first_col = set()
for l in m01_tab.splitlines():
    if l.startswith("|") and l.count("|") > 2:
        m01_first_col |= set(def_re.findall(l.split("|")[1]))

# Where a bare `()` is a declaration rather than shorthand.
A_LINE0 = README[:README.index(asec)].count("\n") + 1
A_LINES = set(range(A_LINE0, A_LINE0 + asec.count("\n") + 1))
def table_columns(text: str) -> dict[int, str]:
    """Line number -> the first column heading of the table that line is a row of."""
    col: dict[int, str] = {}
    head = prev = None
    for i, line in enumerate(text.splitlines(), 1):
        if not line.lstrip().startswith("|"):
            head = prev = None
            continue
        if set(line) <= set("|-: ") and prev:           # the separator under a header row
            head = prev.split("|")[1].strip() if "|" in prev else None
        elif head:
            col[i] = head
        prev = line
    return col

DECLARING_TABLES = {"Function"}
def declaring_cells(mod: str, lineno: int, line: str, first_col: str | None) -> str:
    """The part of a line where `foo()` claims no arguments instead of abbreviating the function.

    Which TABLE a row belongs to is what says whether it declares; its position in the row does not.
    Measured over the corpus, first cells carrying a bare `()` sit under a `Function` header 37
    times and under `Call` or `Operation` 13 times, and those 13 are usage tables recording a
    definer the module calls -- M09's `oaf.enqueue_job()`, M11's `oaf.enqueue_due_schedules()` --
    declared elsewhere. Reading those as claims of no arguments is the defect this avoids.

    So two places declare: the first cell of a `Function` table, and the function cell of a numbered
    list A row. Everywhere else -- prose, bullets, headings, and every cell of a table that records
    calls -- `foo()` is shorthand and says nothing about arity. That separates
    `create_file_key_for_link()`, written in M03 prose and inside a list C row's description, from
    `dequeue_delivery_job()`, declared in M01's `Function` table and in list A row 190. A real
    declaration written only in a heading or a bullet is shorthand by this rule and its arity is
    unchecked; none is written that way today, and check 6 still requires the definer itself."""
    if not line.lstrip().startswith("|"):
        return ""
    cells = line.split("|")
    out = cells[1] if len(cells) > 1 and first_col in DECLARING_TABLES else ""
    if mod == "README" and lineno in A_LINES and len(cells) > 2 and re.match(r"^\| \d+ \| ", line):
        out += " " + cells[2]
    return out

# ---- the corpus-wide signature rule: one definer, one signature
#
# A name spelt more than one way FAILS unless a human has authorised the exact set, in README's
# "Declared definer signature sets". The checker reads that list as data and never reads prose to
# decide it. Three earlier readings inferred the exemption from how the corpus happened to be
# written -- overloads grouped on one line, two numbered list A entries both existing, an
# "overload of `X`" clause -- and each was defeated by a different way of writing English, the last
# by a row reading "no longer an overload of `X`", because a substring cannot see the negation in
# front of it. Prose is written by people who are not thinking about this parser. So line
# placement, list A membership and phrasing now have no authority to grant the exemption, and the
# comparison is per SIGNATURE rather than per line: two conflicting signatures written on one line
# are still two conflicting signatures.
#
# Its honest limit, also recorded in that section: a human can authorise a signature that is in fact
# stale, and a reference to the wrong form of a genuinely overloaded function passes while that form
# is authorised. This enforces consistency with declared intent; which functions exist is settled by
# the migrations. That is why the unit is the exact set and not a name-level "this name is
# overloaded", which would excuse every future misspelling of that name for good.
osec = section(README, r"^## Declared definer signature sets", r"^## ")
O_LINE0 = README[:README.index(osec)].count("\n") + 1
O_LINES = set(range(O_LINE0, O_LINE0 + osec.count("\n") + 1))
O_ITEM = re.compile(r"^`((?:oaf|m\d\d_[a-z]+)\.[a-z_]+\([^)]*\))`( \(superseded\))?$")
declared: dict[str, dict[str, bool]] = {}       # name -> {signature: is superseded}
for l in osec.splitlines():
    if not l.startswith("- "):
        continue
    parsed, bad = {}, False
    for item in l[2:].split(" + "):
        m = O_ITEM.match(item.strip())
        t = type_sig(m.group(1), zero_arg_ok=True) if m else None
        if not t or t in parsed:
            bad = True
            break
        parsed[t] = bool(m.group(2))
    set_names = {t.split("(")[0] for t in parsed}
    if bad or len(parsed) < 2 or len(set_names) != 1:
        fails["owner_def"].append(f"declared signature set is malformed: {l[:100]}")
    elif (n := set_names.pop()) in declared:
        fails["owner_def"].append(f"{n}: declared more than once in the signature sets")
    else:
        declared[n] = parsed

# Every signature written anywhere, by name. README's own declaration section is left out: it is
# the authority, not evidence of what the contracts say.
observed: dict[str, dict[str, list[str]]] = {}
declared_at: dict[str, list[str]] = {}          # signature -> where a contract DECLARES it
for mod, text in sorted({**FILES, "README": README}.items()):
    tcol = table_columns(text)
    for i, line in enumerate(text.splitlines(), 1):
        if mod == "README" and i in O_LINES:
            continue
        for raw in SIG_RE.findall(line):
            if (t := type_sig(raw)):
                observed.setdefault(t.split("(")[0], {}).setdefault(t, []).append(f"{mod}:{i}")
        for raw in SIG_RE.findall(declaring_cells(mod, i, line, tcol.get(i))):
            if (t := type_sig(raw, zero_arg_ok=True)):   # here `foo()` claims no arguments
                observed.setdefault(t.split("(")[0], {}).setdefault(t, []).append(f"{mod}:{i}")
                declared_at.setdefault(t, []).append(f"{mod}:{i}")

a_row_sig: set[str] = set()
for l in asec.splitlines():
    m = re.match(r"^\| (\d+) \| (.*?) \| [^|]* \| [^|]* \|$", l)
    if m:
        own = next((t for raw in SIG_RE.findall(m.group(2))[:1]
                    if (t := type_sig(raw, zero_arg_ok=True))), None)
        if own:
            a_row_sig.add(own)
a_row_names = {s.split("(")[0] for s in a_row_sig}

sig_multi = 0
for name in sorted(set(observed) | set(declared)):
    obs, dec = set(observed.get(name, {})), declared.get(name)
    if len(obs) > 1:
        sig_multi += 1
    if dec is None:
        if len(obs) > 1:
            spelt = "; ".join(f"{t} at {', '.join(observed[name][t][:2])}" for t in sorted(obs))
            fails["owner_def"].append(
                f"{name}: one definer, more than one signature, and no declared set authorises "
                f"them -- {spelt}")
        continue
    if len(obs) < 2:
        fails["owner_def"].append(
            f"{name}: declared as a signature set, but the corpus now spells it {len(obs)} way(s); "
            f"delete the declaration rather than leaving it to authorise the next misspelling")
        continue
    if obs != set(dec):
        extra, missing = sorted(obs - set(dec)), sorted(set(dec) - obs)
        fails["owner_def"].append(
            f"{name}: the signatures written do not match its declared set"
            + (f"; written but not authorised: {extra}" if extra else "")
            + (f"; authorised but written nowhere: {missing}" if missing else ""))
        continue
    # A form marked superseded must not still be DECLARED by a contract. This needs no list A
    # entry, which is what makes it the only check the marker gets on a name list A does not
    # carry: `oaf.mint_session` has no row at all, so before this a flipped marker -- the dead
    # form called live and the live one superseded -- passed in silence.
    #
    # Only this direction is sound. The converse, "a live form must be declared somewhere", would
    # fail on `oaf.check_setup_token(text, text)`, which is live and declared nowhere but list A.
    #
    # So this does NOT establish that a marker is right; absence of a declaration cannot, as that
    # same live overload shows. It catches a flip only where the form wrongly marked superseded is
    # declared somewhere. All three authorised sets today have exactly one declared form, so all
    # three are covered; a future set with NEITHER form declared and no list A entry would have its
    # markers unchecked again. Narrowing `declaring_cells` would widen this; reading prose would
    # not, for the reasons above the rule.
    for t, superseded in sorted(dec.items()):
        # A numbered list A row is itself a declaring cell, so a superseded form holding one would
        # be reported here AND by the list A rule below. Leave that one to the more specific
        # message: one violation, one diagnostic.
        if superseded and (sites := [s for s in declared_at.get(t, [])
                                     if not (s.startswith("README:")
                                             and int(s.split(":")[1]) in A_LINES)]):
            fails["owner_def"].append(
                f"{name}: {t} is declared superseded, but a contract still declares it at "
                f"{', '.join(sites[:2])}")
    if name in a_row_names:     # only where list A carries the name at all
        for t, superseded in sorted(dec.items()):
            if superseded and t in a_row_sig:
                fails["owner_def"].append(
                    f"{name}: {t} is declared superseded and still has its own list A entry")
            elif not superseded and t not in a_row_sig:
                fails["owner_def"].append(
                    f"{name}: {t} is declared live and has no list A entry of its own")
owner_checked = 0
for line in asec.splitlines():
    m = re.match(r"^\| (\d+) \| (.*?) \| ([^|]*) \| [^|]* \|$", line)
    if not m:
        continue
    n, fcell, ocell = m.group(1), m.group(2), m.group(3)
    owners = re.findall(r"M(\d\d)", ocell)
    fns = def_re.findall(fcell)
    if not owners or not fns:   # "each module" families are checked by check 6
        continue
    f = fns[0]; schema, fn = f.split(".")
    owner_checked += 1
    def defined(k):
        b = body.get(f"M{k}", "")
        return f"`{f}" in b or (f"`{fn}(" in b and f"`{schema}.`" in b)
    if not any(defined(o) for o in owners):
        fails["owner_def"].append(f"A{n} {f}: not defined in {', '.join('M'+o for o in owners)} (outside its Amendments note)")
    if schema == "oaf" and f not in m01_first_col:
        fails["owner_def"].append(f"A{n} {f}: oaf definer has no row in M01 section 2's oaf table")
# Counted honestly: the names spelt once have nothing to compare against, so they are reported as
# what they are (names seen) and not as coverage. The comparison happens only where a name is spelt
# more than one way, and every one of those must be authorised.
sig_sites = sum(len(v) for d in observed.values() for v in d.values())
print(f"README A definers checked against their owner's contract: {owner_checked}; "
      f"definer signatures read: {sig_sites} at {len(observed)} names, of which {sig_multi} "
      f"spelt more than one way against {len(declared)} declared sets; "
      f"problems: {len(fails['owner_def'])}")

# ---- 8. the walkthrough names only operations that exist, every arrow names one, and every
#         sequence diagram still renders (Task 43)
#         A definer is recognised by its parentheses, which is what tells `oaf.claim_run()` from a
#         table in the same schema; a module operation by its `Mxx.` prefix, resolved exactly as
#         check 2 resolves one. Floors, so a shrunken or unread walkthrough fails instead of passing
#         on an empty answer sheet. Today: 3 sequence diagrams, 58 message lines. A phase that adds
#         sequence 3 (P5-0) only raises them; a change that lowers one says why on its pull request.
MIN_DIAGRAMS, MIN_ARROWS = 3, 50
ARROW = re.compile(r"^\s*\w+\s*(?:-->>|->>|--\)|-\)|--x|-x|-->|->)\s*[+-]?\w+\s*:\s*(.+)$")
TOKEN = re.compile(r"\bM(\d\d)\.([A-Za-z_]\w*)|\b((?:oaf|m\d\d_[a-z]+)\.[a-z_]+)\(")

def operation(m):
    """(does it resolve, how to print it) for one operation name found in the walkthrough."""
    if m.group(3):
        return m.group(3) in named, f"{m.group(3)}()"
    mod, op = f"M{m.group(1)}", m.group(2)
    return op in names.get(mod, ()), f"{mod}.{op}"

wt_diagrams = wt_arrows = wt_names = 0
if not W.is_file():
    fails["walkthrough"].append(f"no walkthrough at {W}")
else:
    wt = W.read_text()
    # (a) every operation name in the file, in a diagram or in prose, resolves to a contract
    for i, line in enumerate(wt.splitlines(), 1):
        for m in TOKEN.finditer(line):
            wt_names += 1
            ok, shown = operation(m)
            if not ok:
                fails["walkthrough"].append(f"{W.name}:{i} {shown} is in no contract")
    # (b) every message line of every mermaid sequence diagram names at least one of them, and
    #     (c) no line of one carries a `;`, which mermaid lexes as the end of the statement: the
    #     text after it is read as a new one, and the diagram fails to render at all. A name check
    #     cannot see that — the names are all still correct in a diagram nobody can read — so it is
    #     asserted here, over every line and not only arrows, because a `Note over ...; ...` breaks
    #     a diagram exactly as a message does. Escape a needed one as `#59;`.
    for block in re.findall(r"^```mermaid$\n(.*?)^```$", wt, re.M | re.S):
        if not re.match(r"\s*sequenceDiagram\b", block):
            continue
        wt_diagrams += 1
        here = 0
        for line in block.splitlines():
            if ";" in line.split("%%")[0].replace("#59;", ""):
                fails["walkthrough"].append(
                    f"{W.name}: ';' ends the statement, so this diagram does not render; "
                    f"rewrite it or escape the ';' as '#59;': {line.strip()[:90]}")
            a = ARROW.match(line)
            if not a:
                continue
            here += 1
            wt_arrows += 1
            if not any(operation(m)[0] for m in TOKEN.finditer(a.group(1))):
                fails["walkthrough"].append(f"{W.name}: arrow names no operation: {line.strip()[:100]}")
        if not here:
            fails["walkthrough"].append(f"{W.name}: a sequence diagram with no message line")
if wt_diagrams < MIN_DIAGRAMS or wt_arrows < MIN_ARROWS:
    fails["walkthrough"].append(
        f"only {wt_diagrams} sequence diagrams and {wt_arrows} arrows read, expected at least "
        f"{MIN_DIAGRAMS} and {MIN_ARROWS}: the walkthrough shrank, moved, or was not parsed")
print(f"walkthrough: {wt_diagrams} sequence diagrams, {wt_arrows} arrows, {wt_names} operation names; "
      f"problems: {len(fails['walkthrough'])}")

# ---- 9. identity refusals: one code for "not yours" and "no such id" (OpenAgenticFramework#170)
#         A list of error codes is a vocabulary; what prevents an enumeration oracle is the mapping
#         from input to code, and a vocabulary cannot be wrong about a mapping it does not state.
#         So a contract that can refuse a target both ways declares, in one table, which **single**
#         code each operation answers for both -- and the two places that repeat it in the same file,
#         section 2's operation table and section 3's HTTP table, must name that code and no second
#         identity-refusal code. The difference between two of them *is* the leak: a caller able to
#         tell "no such id" from "not yours" enumerates ids it may not see, through an operation it
#         is allowed to call (measured on oaf-api#123). A rule stated in three places is half-fixed
#         when one moves, which is why this is read mechanically rather than by eye.
#         Floors, so a renamed heading, a moved table or an unparsed row fails instead of passing on
#         an empty answer sheet. Today: 1 mapping table (M02), 11 rows, 22 declared cells.
MIN_ID_TABLES, MIN_ID_ROWS, MIN_ID_CELLS = 1, 11, 20
CODE_RE = re.compile(r"`([a-z][a-z_]*\.[a-z_]+)`")
NAME_RE = re.compile(r"`([A-Za-z_][\w.]*)`")

def tables(text, header_pat):
    """Body cells of every markdown table whose header line matches, one list per table. A second
    table under the same header is returned too: reading only the first would leave every row of
    the second unchecked, which is the cheapest way to add a row this check never sees."""
    lines, found = text.splitlines(), []
    for i, line in enumerate(lines):
        if re.match(header_pat, line):
            out = []
            for l in lines[i + 2:]:
                if not l.startswith("|"):
                    break
                out.append([c.strip() for c in l.strip().strip("|").split("|")])
            found.append(out)
    return found

def paragraph(text, start_pat):
    """The one paragraph whose first line matches, to the next blank line ("" if absent)."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.match(start_pat, line):
            out = [line]
            for l in lines[i + 1:]:
                if not l.strip():
                    break
                out.append(l)
            return "\n".join(out)
    return ""

def errors_by_name(rows, key_i, err_i, problems=None):
    """{operation or operationId: its Errors cell}, resolving an Errors cell of "same" to the row
    above it -- the HTTP tables write the repeat rather than the codes, and a check that read
    "same" as naming no code would pass every one of them. With `problems`, a list, it also records
    a row whose key is not backticked (so it would be read as no operation at all) and a second row
    for one name (the later one would silently replace the first)."""
    out, prev = {}, ""
    for cells in rows:
        if len(cells) <= max(key_i, err_i):
            continue
        err = cells[err_i]
        if err.lower().startswith("same"):
            err = prev
        prev = err
        names = NAME_RE.findall(cells[key_i])
        if problems is not None and not names:
            problems.append(f"a row whose key {cells[key_i] or '(blank)'!r} is not backticked")
        for name in names:
            if problems is not None and name in out:
                problems.append(f"two rows for {name}")
            out[name] = err
    return out

def id_codes(cell, vocab):
    """The identity-refusal codes a cell names, backticked or not: a bare code is still answered."""
    return {c for c in vocab if re.search(rf"(?<![\w.]){re.escape(c)}(?!\w)", cell)}

def bare_codes(cell, vocab):
    """Identity-refusal codes a cell names without backticks, which every other reader skips."""
    return id_codes(cell, vocab) - set(CODE_RE.findall(cell))

id_tables = id_rows = id_cells = 0
for k, t in FILES.items():
    sec = section(t, r"^### Identity refusals\b", r"^## |^### ")
    if not sec:
        continue
    id_tables += 1
    vocab = set(CODE_RE.findall(paragraph(sec, r"^\*\*Identity-refusal codes:\*\*")))
    exempt = set(NAME_RE.findall(paragraph(sec, r"^\*\*Not an identity refusal")))
    errors_section = section(t, r"^## 5\. Errors")
    if not vocab:
        fails["identity"].append(f"{k}: no '**Identity-refusal codes:**' paragraph, so nothing names "
                                 f"the codes this check is about")
    for code in sorted(vocab):
        if not re.search(rf"^\| `{re.escape(code)}` \| \d+ \|", errors_section, re.M):
            fails["identity"].append(f"{k}: identity-refusal code {code} has no row in section 5")
    statuses = dict((c, int(s)) for c, s in re.findall(r"^\| `([a-z][a-z_]*\.[a-z_]+)` \| (\d+) \|",
                                                        errors_section, re.M))
    read = {}
    for where, header, key_i, err_i in (("section 2", r"^\| Operation \| Callers", 0, 4),
                                        ("section 3", r"^\| Method \| Path \| `operationId`", 2, 5)):
        found, problems = tables(t, header), []
        if len(found) > 1:
            fails["identity"].append(f"{k}: {len(found)} tables under {where}'s operation-table header; "
                                     f"there is one, so a second is a row added out of sight")
        read[where] = errors_by_name([row for rows in found for row in rows], key_i, err_i, problems)
        for problem in problems:
            fails["identity"].append(f"{k}: {where}'s table has {problem}")
    sec2, sec3 = read["section 2"], read["section 3"]
    if not sec2 or not sec3:
        fails["identity"].append(f"{k}: section 2's operation table ({len(sec2)} rows) or section 3's "
                                 f"HTTP table ({len(sec3)} rows) was not read")
        continue
    mapped = {"section 2": set(), "section 3": set()}
    mappings = tables(sec, r"^\| Operation \(section 2\) \|")
    if len(mappings) > 1:
        fails["identity"].append(f"{k}: {len(mappings)} mapping tables; the mapping is stated once")
    for cells in (row for rows in mappings for row in rows):
        if len(cells) < 3:
            continue
        codes = CODE_RE.findall(cells[2])
        outside = [c for c in codes if c not in vocab]
        if len(codes) != 1 or outside or bare_codes(cells[2], vocab):
            fails["identity"].append(
                f"{k}: the mapping row for {cells[0] or '(blank)'} names {codes or 'no code'}; it must "
                f"name exactly one identity-refusal code")
            continue
        code = codes[0]
        id_rows += 1
        status = re.search(r"\((\d{3})\)", cells[2])
        if not status or int(status.group(1)) != statuses.get(code):
            fails["identity"].append(
                f"{k}: the mapping row for {cells[0]} gives {code} "
                f"{'status ' + status.group(1) if status else 'no status'}; section 5 says "
                f"{statuses.get(code, 'nothing')}")
        for col, table, where in ((0, sec2, "section 2"), (1, sec3, "section 3")):
            if cells[col] in ("—", "-", ""):
                continue
            for name in NAME_RE.findall(cells[col]):
                if name not in table:
                    fails["identity"].append(f"{k}: the mapping names {name}, which has no row in "
                                             f"{where}'s table")
                    continue
                id_cells += 1
                mapped[where].add(name)
                found = id_codes(table[name], vocab)
                if found != {code}:
                    fails["identity"].append(
                        f"{k}: {where} gives {name} {sorted(found) or 'no identity-refusal code'}, the "
                        f"mapping says {code} and only {code}")
    # The sweep, so this is not patched one reported row at a time: a row that answers one of these
    # codes is either in the mapping table or declared not to be an identity refusal, with its reason.
    # An exemption skips the mapping, never the one-code rule: an exempt row answering two of these
    # codes still tells "no such id" from "not yours". And a code written without backticks is still
    # a code the operation answers.
    for table, where in ((sec2, "section 2"), (sec3, "section 3")):
        for name, err in sorted(table.items()):
            found = id_codes(err, vocab)
            if found and name not in mapped[where] | exempt:
                fails["identity"].append(
                    f"{k}: {where}'s {name} answers an identity-refusal code and is in neither the "
                    f"mapping table nor the exemptions")
            if len(found) > 1:
                fails["identity"].append(
                    f"{k}: {where}'s {name} names {sorted(found)}; a row names one identity-refusal "
                    f"code, never two, exempt or not")
            if bare_codes(err, vocab):
                fails["identity"].append(
                    f"{k}: {where}'s {name} writes {sorted(bare_codes(err, vocab))} without backticks")
if id_tables < MIN_ID_TABLES or id_rows < MIN_ID_ROWS or id_cells < MIN_ID_CELLS:
    fails["identity"].append(
        f"only {id_tables} identity-refusal mapping tables, {id_rows} rows and {id_cells} declared "
        f"cells read, expected at least {MIN_ID_TABLES}, {MIN_ID_ROWS} and {MIN_ID_CELLS}: the section "
        f"was renamed, moved or not parsed")
print(f"identity refusals: {id_tables} mapping tables, {id_rows} rows, {id_cells} declared cells "
      f"checked; problems: {len(fails['identity'])}")

# ---- 11. a contract the module map calls full does not still say draft or provisional
#         A kind is a promise about what is written, and it is made in two places that drift apart:
#         the module map's Kind column and the contract's own header table. M12 carried
#         "full for phase 1, **draft** for phase 5" in both through phases 1 to 4 while every other
#         check passed the file, because a name check reads names and nothing in it asks whether the
#         text behind them was ever written. Marking a contract full is how a team is told it may
#         build against it, so the marking has to be the thing that is checked.
#         "draft" is also a domain word here -- an agent's draft, a workflow's draft -- and appears in
#         ordinary prose in M06, M08 and M15. So this reads DECLARATIONS and HEADINGS, never prose:
#           (a) the module map's Kind cell, which may not claim full and draft at once;
#           (b) a full module's own `Status`, `Kind` and `Owning phase` rows, in its header table;
#           (c) a full module's headings;
#           (d) a parenthesis in a full module that says "provisional" -- the shape an unsettled
#               operation name is written in ("OAuth endpoints (names provisional): ...").
#         A module the map calls draft and not full is exempt from (b) to (d): saying so is what the
#         column is for. A module that is full for one phase and draft for another fails (a), because
#         there is no such kind -- it is a draft contract until the draft half is written.
#         Floors, so a renamed column, a moved map or an unparsed row fails instead of passing on an
#         empty answer sheet. Today: 18 map rows, 17 of them full. The full floor is 16, one below
#         today's count and not the verdict: a floor that tracked the verdict would report a module
#         map that was read perfectly well as unparsed, on the one branch where a contract is still
#         a draft. What a floor is for is proving the map was read at all.
# Floors count DISTINCT modules, not rows: on a row count, duplicating one module's row hides
# another module's disappearance and the floor still passes. MIN_KIND_HEADERS is the third floor,
# for finding (b) below: a full contract with no Status, Kind or Owning phase row at all declared
# nothing, and a rule that only rejects a matching row says nothing about a missing one.
MIN_KIND_ROWS, MIN_KIND_FULL, MIN_KIND_HEADERS = 18, 16, 16
MAP_ROW = re.compile(r"^\| (M\d\d)[^|]*\| \[[^\]]+\]\([^)]+\) \|[^|]*\|[^|]*\| (.*?) \|\s*$", re.M)
DRAFTY = re.compile(r"\b(draft|provisional)\b", re.I)
FULLY = re.compile(r"\bfull\b", re.I)
HEADER_ROW = re.compile(r"^\| (?:\*\*)?(Status|Kind|Owning phase)(?:\*\*)? \| (.*?) \|\s*$")
PARENS = re.compile(r"\([^()]*\)")
# (e) a label line: a short phrase ending in a colon that introduces a section of the body. M12
# carried "Phase 5 (draft):" through this whole issue, and (b), (c) and (d) all walked past it: it
# is not a header row, not a markdown heading, and its parenthesis says draft rather than
# provisional. Measured across all 18 contracts, this pattern matches that line and nothing else.
LABEL = re.compile(r"^\s*\**[A-Z][^.`|]{0,60}\b(draft|provisional)\b[^.`|]{0,25}:\s*$", re.I)

kind_full = kind_headers = 0
seen_mods: set[str] = set()
for mod, kind in MAP_ROW.findall(section(README, r"^## Module map")):
    if mod in seen_mods:
        fails["kind"].append(f"the module map has {mod} twice; a duplicate row inflates the count "
                             f"that is supposed to prove every module is listed")
        continue
    seen_mods.add(mod)
    if mod not in FILES:
        fails["kind"].append(f"the module map's {mod} row names a file this check did not read")
        continue
    if not (FULLY.search(kind) or DRAFTY.search(kind)):
        fails["kind"].append(f"{mod}: the module map's Kind cell is {kind!r}, which says neither full "
                             f"nor draft nor provisional, so it promises nothing a reader can check")
        continue
    if FULLY.search(kind) and DRAFTY.search(kind):
        fails["kind"].append(f"{mod}: the module map calls it {kind!r} -- full and draft at once is "
                             f"not a kind; a contract with a draft half is a draft contract")
        continue
    if not FULLY.search(kind):
        continue                      # a draft contract is allowed to say it is one
    kind_full += 1
    t = FILES[mod]
    declared = 0
    for line in t.splitlines()[:30]:  # (b) the header table, where the kind is declared
        m = HEADER_ROW.match(line)
        if not m:
            continue
        declared += 1
        if DRAFTY.search(m.group(2)):
            fails["kind"].append(f"{mod}: the map calls it full, its header's {m.group(1)} row says "
                                 f"{m.group(2)!r}")
    if not declared:
        # Deleting the header rows must not be the way to pass this check. Rejecting only a row that
        # says the wrong thing makes silence the safest thing a contract can say, which is backwards.
        fails["kind"].append(f"{mod}: the map calls it full and its first 30 lines declare no Status, "
                             f"Kind or Owning phase row at all, so the contract itself claims nothing")
    kind_headers += 1 if declared else 0
    infence = False
    for i, line in enumerate(t.splitlines(), 1):
        if line.startswith("```"):
            infence = not infence
            continue
        if not infence and LABEL.match(line):                 # (e)
            fails["kind"].append(f"{mod}:{i}: the map calls it full, this label marks a part of the "
                                 f"body draft or provisional: {line.strip()[:80]}")
        if line.startswith("#") and DRAFTY.search(line):      # (c)
            fails["kind"].append(f"{mod}:{i}: the map calls it full, this heading is marked draft or "
                                 f"provisional: {line.strip()[:80]}")
        for par in PARENS.findall(line):                      # (d)
            if re.search(r"\bprovisional\b", par, re.I):
                fails["kind"].append(f"{mod}:{i}: the map calls it full and this names something "
                                     f"provisional: {par[:80]}")
kind_rows = len(seen_mods)
if kind_rows < MIN_KIND_ROWS or kind_full < MIN_KIND_FULL or kind_headers < MIN_KIND_HEADERS:
    fails["kind"].append(
        f"only {kind_rows} distinct module-map rows, {kind_full} full contracts and {kind_headers} "
        f"declared headers read, expected at least {MIN_KIND_ROWS}, {MIN_KIND_FULL} and "
        f"{MIN_KIND_HEADERS}: the module map was renamed, moved or not parsed")
print(f"contract kinds: {kind_rows} module-map rows, {kind_full} full contracts, "
      f"{kind_headers} declared headers checked; problems: {len(fails['kind'])}")

# ---- 10. secondary reads for an on-behalf-of run (OpenAgenticFramework#357, ruling R12 option A)
#         An on-behalf-of run is admitted to the operations in `allowed_operations`, and a publish or a
#         confirmation reads things that are not the call's target: the agent and sub-workflow versions a
#         publish pins, the draft a pending action renders. Option A is that the operation NAMES those
#         reads, so what is widened is written down per operation rather than decided by whichever module
#         happens to call whom. The widening is the risk, so it is read mechanically:
#         every named read is a read (`<area>.read`), every operation named exists in that contract, and
#         every one of them is admitted to an on-behalf-of run in one of its own tables. A write
#         smuggled into this column would be admitted to the assistant for its user, outside
#         `allowed_operations` and outside the one-approval-per-call gate -- which is the whole of R12.
#         The operation names are harvested from the contract with THIS section cut out: the table's own
#         first column is one of the places check 2 reads operation names from, so a name that exists
#         only here would otherwise be evidence of itself, and a typo in it would resolve.
#         M01 must also state the rule and name the declaration the modules fill in; a table nothing
#         admits is dead text, and that is a failure whose only symptom is silence.
#         Every row is BOUND to targets (round 1): its *Bound to* cell names exactly one value of
#         `OperationReads.bound_to`, read from M01's own class, so a row admitted on "any target the user
#         can see" has no way to be written, and a binding M01 does not define does not resolve.
#         M15's table names the workflow tools' own reads (getWorkflow, listNodeKinds, previewExpression,
#         checkExpression; the last two OpenAgenticFramework#367): each operation it
#         names must be in M15's tool-to-operation table, and the on-behalf-of admission is read from
#         the owning module's contract, since M15 owns none of them.
#         Floors, so a renamed heading, a moved table or an unparsed row fails instead of passing on an
#         empty answer sheet. Today: 4 tables (M06, M08, M09, M15), 10 rows, 13 named reads (listRecipes, #743).
MIN_SR_TABLES, MIN_SR_ROWS, MIN_SR_READS = 4, 10, 13
SR_HEAD = r"^### Secondary reads\b"
READ_RE = re.compile(r"^[a-z][a-z_]*\.read$")

def declared_operations(text):
    """Operation names a contract declares, read as check 2 reads them, from the text with the
    Secondary reads section removed."""
    cut = re.sub(r"(?ms)^### Secondary reads\b.*?(?=^## |^### |\Z)", "", text)
    s = set(re.findall(r"(?:async\s+)?def\s+(\w+)\s*\(", cut))
    for line in cut.splitlines():
        if not line.startswith("|"):
            continue
        if "/v1" in line:
            s |= set(re.findall(r"`([a-z]\w*)`", line))
        if line.count("|") > 2:
            s |= set(re.findall(r"`(\w+)`", line.split("|")[1]))
    return s

def tool_table_operations(text):
    """Operation names in the second column of M15's tool-to-operation tables."""
    s = set()
    for rows in tables(text, r"^\| Tool or tool step"):
        for cells in rows:
            if len(cells) > 1:
                s |= set(re.findall(r"`([a-z]\w*)`", cells[1]))
    return s

def bindings(m01):
    """The values of `OperationReads.bound_to`, read from M01's class definition."""
    m = re.search(r"^class OperationReads\(.*?^    bound_to: Literal\[([^\]]*)\]", m01, re.M | re.S)
    return set(re.findall(r'"(\w+)"', m.group(1))) if m else set()

BOUND = bindings(FILES["M01"])
if not BOUND:
    fails["secondary"].append("M01's `class OperationReads(` declares no `bound_to: Literal[...]`, so no "
                              "secondary read is bound to a target and each would reach any the user sees")
sr_tables = sr_rows = sr_reads = 0
for k, t in FILES.items():
    sec = section(t, SR_HEAD, r"^## |^### ")
    if not sec:
        continue
    sr_tables += 1
    tool_owned = k == "M15"
    ops = tool_table_operations(t) if tool_owned else declared_operations(t)
    own = set(sec.splitlines())   # this table's own rows are not evidence about its own operations
    found = tables(sec, r"^\| Operation \| Secondary reads \|")
    if len(found) != 1:
        fails["secondary"].append(f"{k}: {len(found)} tables under the Secondary reads header; there is "
                                  f"one, so a second is a row added out of sight")
    for cells in (row for rows in found for row in rows):
        if len(cells) < 4:
            fails["secondary"].append(f"{k}: a Secondary reads row with {len(cells)} cells, not 4")
            continue
        named_ops = NAME_RE.findall(cells[0])
        reads = NAME_RE.findall(cells[1])
        if not named_ops:
            fails["secondary"].append(f"{k}: a Secondary reads row whose operation cell "
                                      f"{cells[0] or '(blank)'!r} names no backticked operation")
        if not reads:
            fails["secondary"].append(f"{k}: the Secondary reads row for {cells[0]} names no read; a "
                                      f"row that widens nothing does not belong in this table")
        bound = NAME_RE.findall(cells[2])
        if len(bound) != 1 or bound[0] not in BOUND:
            fails["secondary"].append(
                f"{k}: the Secondary reads row for {cells[0]} is bound to {cells[2] or '(blank)'!r}, not "
                f"exactly one of {sorted(BOUND)}: a read not bound to the served operation's target "
                f"reaches any target the user can see")
        if not cells[3].strip(" —-"):
            fails["secondary"].append(f"{k}: the Secondary reads row for {cells[0]} gives no reason; "
                                      f"what it reads them on is what makes the widening reviewable")
        sr_rows += 1
        for op in named_ops:
            if op not in ops:
                where = ("is in no row of its tool-to-operation table" if tool_owned
                         else "this contract declares nowhere else")
                fails["secondary"].append(f"{k}: the Secondary reads table names {op}, which {where}")
                continue
            # M15 owns none of the operations its tools call; the admission is in the owner's table.
            # Another contract's own Secondary reads table is not evidence either, so it is cut out.
            look_in = ([re.sub(r"(?ms)^### Secondary reads\b.*?(?=^## |^### |\Z)", "", v)
                        for j, v in FILES.items() if j != k] if tool_owned else [t])
            rows_naming = [l for text in look_in for l in text.splitlines()
                           if l.startswith("|") and l not in own
                           and re.search(rf"`{re.escape(op)}`", l)]
            if not any("on-behalf-of" in l for l in rows_naming):
                fails["secondary"].append(
                    f"{k}: {op} names secondary reads, but no table row of its own admits it to a "
                    f"`run (on-behalf-of)`: a read widened for a credential that cannot call it")
        for read in reads:
            sr_reads += 1
            if not READ_RE.match(read):
                fails["secondary"].append(
                    f"{k}: {cells[0]} names `{read}` as a secondary read; only a read ("
                    f"`<area>.read`) is admitted this way, never a write")
# M01 states the rule where `authorize` is decided and declares the shape where its models are; each
# is asserted in ITS OWN place, because a rule that is only in a model's docstring is not the rule
# `authorize` follows, and a model only named in prose is nothing the kernel can fill in.
m01_rule = section(FILES["M01"], r"^### How `authorize` decides", r"^## |^### ")
m01_models = section(FILES["M01"], r"^## 2\. Internal interface")
for want, where, text, why in (
        ("secondary reads", "step 1 of *How `authorize` decides*", m01_rule, "the rule that admits them"),
        ("pinned_child", "step 1 of *How `authorize` decides*", m01_rule,
         "that `pinned_child` does not apply to a named read")):
    if want not in text:
        fails["secondary"].append(f"M01 does not name {want!r} in {where}, so nothing states {why}")
# The model by its definition, not by its name appearing: a name is a substring of every longer one,
# and a rule that cites a shape no section 2 class defines is a rule the kernel cannot carry.
if not re.search(r"^class OperationReads\(", m01_models, re.M):
    fails["secondary"].append("M01 section 2 defines no `class OperationReads(`, so the secondary "
                              "reads these tables name are a declaration the owning modules cannot fill in")
if sr_tables < MIN_SR_TABLES or sr_rows < MIN_SR_ROWS or sr_reads < MIN_SR_READS:
    fails["secondary"].append(
        f"only {sr_tables} Secondary reads tables, {sr_rows} rows and {sr_reads} named reads read, "
        f"expected at least {MIN_SR_TABLES}, {MIN_SR_ROWS} and {MIN_SR_READS}: the section was renamed, "
        f"moved or not parsed")
print(f"secondary reads: {sr_tables} tables, {sr_rows} rows, {sr_reads} named reads checked; "
      f"problems: {len(fails['secondary'])}")

print(f"(expected): {len(fails['expected'])}")
print(f"Mxx.op unresolved: {len(fails['mref'])}")
print(f"consumed events checked: {consumed_n}; missing: {len(fails['events'])}; payload fields missing: {len(fails['payload'])}")
print(f"tenant-naming rows checked: {checked}; not allow-listed / other: {len(fails['allowlist'])}; allowlist size {len(allow)}")
print(f"amendment problems: {len(fails['amend'])} (A={nA}, C={nC})")
print(f"definer problems: {len(fails['definers'])} (definers named: {len(named)})")
bad = 0
for k, v in fails.items():
    for x in v:
        print(f"FAIL [{k}] {x}")
        bad += 1
sys.exit(1 if bad else 0)
