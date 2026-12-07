# ADR 0002 — Tool and extension package format (M5)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): rule 11's credential-free route kind is accepted and applied to ADR 0019 rule 1 (contracts C41); the
> extension trust policy (approved publishers, pinned roots, revocation lists) is M5's from phase 3 and
> M14 consumes it in phase 5 (C14). The four conditions below were checked against ADR 0018 as written:
> all four are met (ADR 0018, *ADR 0002's four requirements*).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31).** It was proposed **conditional on ADR 0018
(bundle manifest and signing) meeting these requirements**, which 0018 cites back to this ADR; the
architecture document checked each against 0018 as written, and each is met:

1. a **detached** signature over a **content digest**, never a signature stored inside what it signs;
2. **one verifier** for bundles and extension packages;
3. verification inside a box against a **trust root supplied by the runner**, not read from the
   package;
4. the **approved-publisher rule** of 6.12 decides which signers are trusted.

Each condition is checked by **the architecture review in Task 12**, against ADR 0018 as written
(done 2026-10-29: 1 — DSSE over the identity digest in a separate `<identity>.sig.json`; 2 — one
kernel verifier with a pinned `payloadType` per artifact type; 3 — the verifier takes the trust root
as input, mounted read-only by the runner in a box; 4 — chain to a pinned root plus operator approval of
the publisher).

Paper ADR, 2026-10-29, revised in fix round 1. No spike. **Amends ADR 0019**: a credential-free route kind (rule 11; accepted and applied
2026-10-29).

## Question

What is an **extension** — the code package that adds tools the platform does not ship — and how is it
built, signed, versioned, installed and run?

Context from the design and earlier ADRs:

- A tool is one typed operation: name, description, input schema, output schema, the connection kind
  it needs, and whether it is *read* or *write/act* (6.5).
- Tool sources are built-in tools, outside MCP servers, OpenAPI import and extensions (6.5). Only
  extensions are code the platform runs; the others are descriptions that platform-shipped code
  executes.
- Extension code runs **only inside boxes**, never in the API, orchestrator or any platform process;
  packages are signed and the signature is checked **on install and on every box start** (6.5).
- Tool schemas are versioned; a published agent pins the version it was published with (6.6, 6.15).
- *Write/act* calls go through the operation ledger: an idempotency key, and a **reconcile** check
  before any retry after an unknown outcome (6.10).
- A box has no route except through the broker (ADR 0019): it cannot reach PyPI, npm or any registry.

## Must satisfy

From design section 12, verbatim:

> Adding a tool needs no change to the core; packages are versioned

Design constraint from 6.5, verbatim:

> Tools from extension packages run **only inside boxes**, under the box's network policy and the
> credential broker; never in the API, orchestrator or any other platform process. Packages must be
> signed, and the signature is checked on install and on every box start.

## Options considered

1. **Python entry-point packages.** An extension is a wheel declaring tools under an entry-point group
   (for example `oaf.tools`); the box executor imports them. Dependencies: packaging tooling only
   (`uv` is MIT/Apache-2.0). Trade-offs: simple and typed, and the executor calls the tool in-process,
   so idempotency keys and reconcile checks are ordinary function arguments. But Python only; two
   extensions in one box can need conflicting versions of a library; and if the tool list comes from
   importing the code, the platform must run the code to learn its schemas — which it may not do
   outside a box.
2. **MCP servers as the only extension form.** An extension is an MCP server started inside the box
   (stdio transport), any language. Dependencies: an MCP client (the official Python SDK, `mcp`, MIT —
   licence believed correct). The protocol is open and widely adopted, and the platform already needs
   an MCP client for outside MCP servers. Trade-offs: MCP's tool annotations (read-only, destructive,
   idempotent) are **hints the server makes about itself**, not something the platform can trust for
   approval rules; MCP has no idea of a connection kind, an idempotency key or a reconcile check, so
   the ledger's rules would be conventions on top; the server reports its tools at run time, so a
   server could present a different schema than the one an agent pinned; and a server process per
   extension adds start-up time to every box.
3. **Both, under one manifest.** One package format whose **manifest** declares everything the platform
   relies on, with the code delivered either as a Python package or as an MCP server. Trade-offs: two
   runtimes to support in the box executor; in exchange, the trusted facts (schemas, read vs
   write/act, connection kind, reconcile, hosts) come from a signed file the platform reads without
   running code, and the MCP ecosystem is usable without trusting its self-description —
   **conditional** on each server letting its outbound base URLs be set (rule 11).

The earlier product's tool packaging was not reviewed here.

## Decision

**Option 3: one signed extension package — a manifest plus a self-contained payload — with two
runtimes, `python` (phase 3) and `mcp-stdio` (when M5 schedules it). The manifest, not the running
code, is the source of truth for every tool's contract.**

1. **Identity is a content digest; the signature sits beside it.** A package is a directory tree of
   `oaf-extension.json` (the manifest) and the payload. Its **identity** is the SHA-256 content digest
   of that tree, computed over the list of (path, file mode, file digest) entries, so it does not
   depend on how the tree is archived. To make it reproducible across umasks and platforms:
   - **file mode** is the executable bit only (`x` or `-`); a file with setuid, setgid or sticky set is
     refused, and other permission bits are ignored;
   - **paths** are relative, UTF-8 in Unicode NFC (a path not already in NFC is refused), with `/` as
     the separator, and no `.` or `..` segments;
   - **entries are sorted by the byte order** of their UTF-8 paths.
   **Only regular files are allowed:** symlinks, hardlinks, device files and any other entry type are
   refused at build, install and box start (ADR 0018 adopts the same extraction rules). The archive (`<name>-<version>.oafx`) is only transport. The **signature
   is a separate file** over the identity digest, in the format ADR 0018 chooses, carried beside the
   archive (`<identity>.sig`). Re-signing after a key rotation adds a new signature file and keeps the
   identity; a package may carry more than one valid signature. One verifier serves bundles and
   extensions.
2. **The manifest** holds: package name (namespaced by publisher, `publisher/name`), version (semver),
   manifest schema version, minimum platform version, runtime (`python` or `mcp-stdio`), supported box
   architectures, **the box image's Python version and ABI tag the wheelhouse was built for** (for
   example `cp312`, and the `manylinux` tag), and per tool: name, description, **tool schema version**, input and output JSON
   Schema, `read` or `write_act`, the connection kind it needs, whether it accepts an idempotency key,
   the name of its reconcile operation (or none), and the hosts it needs beyond its connection. M5
   reads all of this **without executing anything**.
3. **Self-contained payload.** Because the box cannot reach a registry, the payload carries every
   dependency: for `python`, a wheelhouse (the extension's wheel and all dependency wheels for each
   supported architecture, built for the declared Python version and ABI); for `mcp-stdio`, the
   server's files and its start command, built for the platform's box images. The executor refuses a
   package whose declared Python or ABI does not match the box image. The identity digest, and so the
   signature, covers every byte of code that will run.
4. **Install (platform side, M5).** Verify the signature and the trust policy (who may publish, from
   ADR 0018 and M14's approved-publisher rule); recompute the identity digest; validate the manifest;
   store the archive and its signatures through M18 by identity (ADR 0006, installation scope);
   register the tools. No code from the package is run.
5. **Box start (inside the box, `oaf-box` executor).** The runner mounts the archive read-only; before
   anything else runs in the box, the executor recomputes the identity digest and checks a signature
   over it against a trust root the runner supplies, then installs the payload offline into **one virtual environment per
   extension** (`uv` from the wheelhouse, no index). Runners may cache installed environments keyed by
   identity digest (6.10 allows caches).
6. **The manifest is checked against the code.** For `python`, the declared entry points must exist
   and match the manifest's tool names; for `mcp-stdio`, the server's `tools/list` must match the
   manifest's names and schemas exactly. A mismatch fails the box start with a clear error. The
   platform never adopts a schema or a permission from the running code.
7. **Versions are immutable and pinned.** `publisher/name@version` names one identity digest forever;
   a second upload with the same version and a different digest is refused. A published agent or
   workflow pins `(package, version, tool schema version)`, and **bundles and templates carry the same
   pins** (with the identity digest) for every extension tool they use (6.12). A newer version is offered in the UI, never applied
   silently (6.15).
8. **Ledger and approvals use the manifest.** `write_act` drives approval-by-default and the untrusted
   input rule (6.5); the idempotency key is passed as a reserved argument (Python) or a reserved
   `_meta` field (MCP); reconcile is another tool call to the named operation. A `write_act` tool with
   no reconcile operation is never retried after an unknown outcome (6.10).
9. **Built-in tools ship in the same format**, pre-installed in the `oaf-box` image and signed by the
   platform's own key, so the executor has one path for every tool.
10. **Outside MCP servers and OpenAPI imports are not packages.** They are imported descriptions with
    a schema snapshot taken at import and versioned the same way; platform-shipped generic tools
    (an MCP client, an HTTP caller) execute them inside the box through the broker.
11. **Network: extension code reaches the outside only through `/c/` routes.** Under ADR 0019 rule 6
    the broker accepts only `/c/<connection>/…`: no CONNECT, no absolute-form requests, and the box has
    no DNS. So code that calls a real hostname cannot reach it. The executor gives each tool the base
    URL of every route bound to it (environment and a small helper in the Python runtime), and **an
    extension must send its HTTP calls to those base URLs**. A `python` extension written for the
    platform does this by construction. An `mcp-stdio` server from the wider ecosystem works only if it
    lets its outbound base URLs be set (many accept an API base setting; not all do) — so the MCP
    ecosystem is usable server by server, not wholesale. A host declared in the manifest that needs no
    credential (a public API, a download site) needs a **credential-free route kind** on the broker:
    a `/c/<route>/` that forwards to one upstream base URL and injects nothing. That kind does not
    exist in ADR 0019; this ADR proposes it as an amendment to 0019 rule 1.

## How the decision meets each clause

| Clause | How | Evidence |
|---|---|---|
| Adding a tool needs no change to the core | A new tool is a new signed package (or an MCP / OpenAPI import): installed by M5 from its manifest, run by the generic executor (rules 2, 4, 5, 10) | design — not measured |
| Packages are versioned | Immutable `publisher/name@version` bound to one identity digest; per-tool schema versions; pins in published versions (rules 2, 7) | design |
| Extension code runs only inside boxes (6.5) | Install reads only the manifest and signature; code is installed and run only by the box executor (rules 4, 5) | design |
| Signed; checked on install and every box start (6.5) | Detached signature over the identity digest of manifest and payload, checked by M5 on install and by the executor at box start (rules 1, 4, 5) | design |
| Under the box's network policy and the broker (6.5) | Offline install; outbound calls only to `/c/` routes; declared hosts become credential-free routes, not open egress (rules 3, 11) | design; the route kind amends ADR 0019 |

## What this does not settle

- **The signature format and trust roots** — ADR 0018, under the four requirements in Status. If
  0018 chooses keyless signing, rule 1 follows it.
- **The credential-free route kind** (rule 11): an amendment to ADR 0019 rule 1, for M10 to accept and
  specify (how a route's upstream is approved, and whether builders or only operators may add one).
- **Which MCP servers can be used** (rule 11): only those whose outbound base URLs can be set. How the
  executor passes them (environment names per server) and whether M5 checks it at import are open.
- **Who may install extensions**: operator only, or tenant admins too, and which publishers are
  trusted by default. M14 and M2, with 6.12's curated-catalogue rule as the starting point.
- **When the `mcp-stdio` runtime ships**, and which languages its box image carries (Node, Python).
  M5 plans it; phase 3 needs only `python`.
- **Box start time** with several extensions installed from wheelhouses, cold and with the runner
  cache. Not measured; M5 measures it in phase 3.
- **Package size limits** and how large wheelhouses (native libraries) are handled.
- A tool that needs a native system package missing from the box image: refused for now; tenants
  cannot bring images in the first phases (6.10).

## Consequences

- **M5 / `oaf-kernel`:** the manifest schema (versioned), the tool descriptor, and the reserved names
  for the idempotency key; contract tests that install a signed sample package and refuse a tampered
  one.
- **M5 / `oaf-api`:** install, verify, register, version pinning, the "newer version exists" signal.
- **`oaf-box`:** the executor — identity digest and detached-signature check, Python/ABI check,
  offline install into per-extension environments, manifest-versus-code check, route base URLs handed
  to each tool, Python and (later) MCP runtimes. A box-image Python upgrade means rebuilt wheelhouses,
  so it is a platform version change announced to publishers.
- **M10:** mounts packages read-only; supplies the trust root; caches environments by identity; the
  credential-free route kind, if accepted (amends ADR 0019).
- **M18:** stores archives and signatures by identity in its installation scope (ADR 0006).
  **M14 / ADR 0018:** shared signer and verifier; bundles carry the extension pins.
- **M9:** reads `write_act`, idempotency and reconcile from the pinned manifest for the ledger.
